"""점검 파이프라인과 이벤트 상태 관리.

탐지 → 구역 판정(judgment) → 탐지·점검 기록 → 이벤트 생성/갱신 → 증거 이미지 저장.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import cv2
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from . import config, evidence, judgment as J
from .detector import DetectionResult, Detector, DetectorError
from .models import Action, Camera, Detection, Event, Inspection, Zone, utcnow

OPEN_STATUSES = ("needs_check", "confirmed", "in_use")
CLOSED_STATUSES = ("false_positive", "action_done")

# 담당자 처리 종류 → 이벤트 상태
ACTION_TO_STATUS = {
    "in_use": "in_use",  # 사용 중
    "moving": "in_use",  # 이동 작업 중 (사용 중 예외로 취급)
    "misplaced": "confirmed",  # 정위치 이탈 확인
    "false_positive": "false_positive",  # 오탐
    "unverifiable": "needs_check",  # 확인 불가 → 계속 확인 필요
    "action_done": "action_done",  # 조치 완료
}
DEFAULT_IN_USE_MINUTES = 30


class TransitionError(ValueError):
    pass


@dataclass
class ZoneOutcome:
    zone_id: int
    object_id: int
    status: str
    reason: str
    event_id: int | None


@dataclass
class InspectionOutcome:
    inspection: Inspection
    zone_results: list[ZoneOutcome]


def decode_image(data: bytes) -> np.ndarray | None:
    arr = np.frombuffer(data, dtype=np.uint8)
    if arr.size == 0:
        return None
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def _camera_zones(db: Session, camera: Camera) -> list[Zone]:
    return list(
        db.scalars(
            select(Zone).where(Zone.camera_id == camera.id).options(selectinload(Zone.objects))
        )
    )


def _open_event(db: Session, zone_id: int, object_id: int) -> Event | None:
    return db.scalar(
        select(Event)
        .where(Event.zone_id == zone_id, Event.object_id == object_id, Event.status.in_(OPEN_STATUSES))
        .order_by(Event.id.desc())
    )


def _last_closed_event(db: Session, zone_id: int, object_id: int) -> Event | None:
    return db.scalar(
        select(Event)
        .where(
            Event.zone_id == zone_id,
            Event.object_id == object_id,
            Event.status == "action_done",
            Event.follow_up.is_(None),
        )
        .order_by(Event.id.desc())
    )


def _update_events(
    db: Session, zone: Zone, object_id: int, zj: J.ZoneJudgment, inspection: Inspection
) -> tuple[str, Event | None]:
    """구역·객체 판정 하나를 이벤트에 반영. (최종 판정, 이벤트) 반환."""
    ev = _open_event(db, zone.id, object_id)

    # 조치 완료 후 첫 후속 점검 결과 기록
    done = _last_closed_event(db, zone.id, object_id)
    if done is not None and ev is None:
        done.follow_up = "recurred" if zj.is_candidate else "improved"

    if not zj.is_candidate:
        if ev is not None:
            # 연속이 끊김: 카운트만 초기화하고 이벤트는 담당자 처리를 위해 열어 둔다
            ev.consecutive_count = J.next_consecutive_count(ev.consecutive_count, zj.status)
        return zj.status, ev

    if ev is None:
        count = J.next_consecutive_count(0, zj.status)
        final = J.confirm_status(zj.status, count, config.CONFIRM_COUNT)
        ev = Event(
            zone_id=zone.id,
            object_id=object_id,
            sector_id=zone.sector_id,
            judgment=final,
            status="confirmed" if J.is_confirmed(count, config.CONFIRM_COUNT) else "needs_check",
            provisional=J.is_provisional_alarm(final, zone.risk),
            consecutive_count=count,
            first_seen_at=inspection.captured_at,
            last_seen_at=inspection.captured_at,
            first_inspection_id=inspection.id,
            last_inspection_id=inspection.id,
        )
        db.add(ev)
        db.flush()
        return final, ev

    # 기존 열린 이벤트 갱신
    if ev.status == "in_use":
        valid_until = _latest_valid_until(ev)
        if valid_until is not None and valid_until < inspection.captured_at:
            ev.status = "needs_check"  # 사용 중 유효시간 만료 → 다시 확인 필요
    ev.consecutive_count = J.next_consecutive_count(ev.consecutive_count, zj.status)
    final = J.confirm_status(zj.status, ev.consecutive_count, config.CONFIRM_COUNT)
    if ev.judgment != J.VIOLATION_CONFIRMED:  # 한 번 확정된 판정은 내리지 않는다
        ev.judgment = final
    if J.is_confirmed(ev.consecutive_count, config.CONFIRM_COUNT):
        if ev.status == "needs_check":
            ev.status = "confirmed"
        if ev.confirmed_at is None:
            ev.confirmed_at = inspection.captured_at
        ev.provisional = False  # 확정되면 잠정 표시 해제
    ev.last_seen_at = inspection.captured_at
    ev.last_inspection_id = inspection.id
    return final, ev


def _latest_valid_until(ev: Event) -> datetime | None:
    for a in reversed(ev.actions):
        if a.valid_until is not None:
            return a.valid_until
    return None


class UnavailableDetector:
    """탐지기 로드 실패 시 대신 쓰는 자리표시자. detect()는 항상 DetectorError.

    run_inspection이 이를 잡아 해당 점검을 inspection_unavailable로 기록하므로
    점검 요청 자체는 정상 응답(201)이 된다.
    """

    def __init__(self, name: str, error: str) -> None:
        self.name = name
        self.error = error

    def detect(self, image: np.ndarray) -> list[DetectionResult]:
        raise DetectorError(self.error)


def load_detector() -> Detector:
    """get_detector()를 호출하되 로드 실패(DetectorError)면 UnavailableDetector를 돌려준다."""
    from .detector import _selected_name, get_detector

    try:
        return get_detector()
    except DetectorError as exc:
        try:
            name = _selected_name()
        except Exception:
            name = "unknown"
        return UnavailableDetector(name, f"detector load failed: {exc}")


def run_inspection(
    db: Session,
    camera: Camera,
    image: np.ndarray | None,
    detector: Detector,
    captured_at: datetime | None = None,
    source: str = "image",
    frame_index: int | None = None,
) -> InspectionOutcome:
    """이미지 한 장(또는 프레임 하나) 점검. 커밋은 호출자가 한다."""
    now = utcnow()
    captured_at = captured_at or now
    zones = _camera_zones(db, camera)

    insp = Inspection(
        captured_at=captured_at,
        sector_id=camera.sector_id,
        camera_id=camera.id,
        source=source,
        frame_index=frame_index,
        detector_name=getattr(detector, "name", type(detector).__name__),
        status=J.NORMAL,
    )
    db.add(insp)
    db.flush()

    # 1) 탐지
    try:
        if image is None:
            raise DetectorError("image could not be decoded")
        results: list[DetectionResult] = detector.detect(image)
    except Exception as exc:  # 탐지기 장애는 모두 점검 불가로 기록
        insp.status = J.INSPECTION_UNAVAILABLE
        insp.error = f"{type(exc).__name__}: {exc}"[:500]
        camera.status = "unavailable"
        camera.last_error = insp.error
        camera.last_inspected_at = captured_at
        if image is not None:
            zone_draw = [{"name": z.name, "rule": z.rule, "polygon": z.polygon} for z in zones]
            _save_evidence(insp, image, zone_draw, [], header=f"#{insp.id} INSPECTION UNAVAILABLE")
        return InspectionOutcome(insp, [])

    # 2) 탐지 기록 (신뢰도 미달도 기록)
    rows: list[Detection] = []
    for r in results:
        rows.append(
            Detection(
                inspection_id=insp.id,
                class_name=r.class_name,
                confidence=float(r.confidence),
                bbox=[float(v) for v in r.bbox],
                ground_point=list(J.ground_point(r.bbox)),
                judgment="below_threshold" if r.confidence < config.MIN_CONFIDENCE else "unmapped",
            )
        )

    # 3) 구역·객체별 판정 → 이벤트
    zone_results: list[ZoneOutcome] = []
    zone_status: dict[int, list[str]] = {}
    for zone in zones:
        for obj in zone.objects:
            idx = [
                i for i, row in enumerate(rows)
                if row.class_name == obj.class_name and row.judgment != "below_threshold"
            ]
            zj = J.judge_zone(zone.rule, zone.polygon, [rows[i].bbox for i in idx], config.BOUNDARY_MARGIN)
            final, ev = _update_events(db, zone, obj.id, zj, insp)
            zone_results.append(ZoneOutcome(zone.id, obj.id, final, zj.reason, ev.id if ev else None))
            zone_status.setdefault(zone.id, []).append(final)
            for dj in zj.detections:
                row = rows[idx[dj.index]]
                status = dj.status
                if status == J.VIOLATION_CANDIDATE:
                    status = final if final == J.VIOLATION_CONFIRMED else status
                if row.judgment == "unmapped" or J.SEVERITY[status] > J.SEVERITY.get(row.judgment, -1):
                    row.judgment = status
                    row.zone_id = zone.id

    db.add_all(rows)
    insp.status = J.worst_status(zr.status for zr in zone_results)
    camera.status = "ok"
    camera.last_error = None
    camera.last_inspected_at = captured_at

    zone_draw = [
        {"name": z.name, "rule": z.rule, "polygon": z.polygon, "status": J.worst_status(zone_status.get(z.id, []))}
        for z in zones
    ]
    det_draw = [
        {"class_name": r.class_name, "confidence": r.confidence, "bbox": r.bbox,
         "ground_point": r.ground_point, "judgment": r.judgment}
        for r in rows
    ]
    _save_evidence(insp, image, zone_draw, det_draw, header=f"#{insp.id} camera {camera.id} {captured_at:%Y-%m-%d %H:%M:%S}Z {insp.status}")
    db.flush()
    return InspectionOutcome(insp, zone_results)


def _save_evidence(insp: Inspection, image: np.ndarray, zones: list[dict], dets: list[dict], header: str) -> None:
    rel = f"evidence/{insp.id:06d}.jpg"
    try:
        evidence.save(evidence.render(image, zones, dets, header), config.DATA_DIR / rel)
        insp.evidence_path = rel
    except Exception as exc:  # 증거 저장 실패가 점검 자체를 막지는 않는다
        insp.error = (insp.error or "") + f" evidence save failed: {exc}"


def apply_action(
    db: Session,
    event: Event,
    action_type: str,
    reason: str | None,
    actor: str | None,
    valid_minutes: int | None,
    now: datetime | None = None,
) -> Action:
    """담당자 처리 기록. now는 시드 데이터에서 과거 시각을 넣을 때만 쓴다."""
    if action_type not in ACTION_TO_STATUS:
        raise TransitionError(f"unknown action_type: {action_type}")
    if event.status in CLOSED_STATUSES:
        raise TransitionError(f"event already closed ({event.status})")
    now = now or utcnow()
    new_status = ACTION_TO_STATUS[action_type]
    valid_until = None
    if new_status == "in_use":
        valid_until = now + timedelta(minutes=valid_minutes or DEFAULT_IN_USE_MINUTES)
    elif valid_minutes:
        valid_until = now + timedelta(minutes=valid_minutes)

    action = Action(
        event_id=event.id,
        action_type=action_type,
        reason=reason,
        actor=actor,
        valid_until=valid_until,
        status_before=event.status,
        status_after=new_status,
        created_at=now,
    )
    event.status = new_status
    if new_status in ("confirmed", "false_positive", "action_done"):
        event.provisional = False
    if action_type == "misplaced" and event.judgment == J.VIOLATION_CANDIDATE:
        event.judgment = J.VIOLATION_CONFIRMED  # 담당자 확인으로 확정
        event.confirmed_at = event.confirmed_at or now
    db.add(action)
    db.flush()
    return action
