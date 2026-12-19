"""시드 데이터.

섹터 2개, 카메라 3대, 구역 3개, 객체 매핑, 지난 7일간의 점검·이벤트·조치 이력을 만든다.
과거 이력도 실제 점검 파이프라인(run_inspection)에 합성 이미지와 시나리오별 고정 탐지를 넣어 생성하므로
증거 이미지, 연속 확정, 잠정 알람, 후속 점검 결과가 실제 로직대로 쌓인다.

직접 실행: python -m app.seed --reset
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta

import cv2
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .database import Base, SessionLocal, engine
from .detector import DetectionResult, DetectorError, MockDetector
from .models import Camera, Event, Sector, TargetObject, Zone, utcnow
from .services import apply_action, run_inspection

W, H = 640, 360

D = DetectionResult
SCENARIOS: dict[str, list[DetectionResult]] = {
    # A라인: 자재 구역에 박스 정위치, 통로 비어 있음
    "A_clean": [D("suitcase", 0.83, (0.66, 0.62, 0.84, 0.88)), D("person", 0.90, (0.40, 0.15, 0.50, 0.58))],
    # A라인: 고위험 통로에 박스 (MockDetector 기본 샘플과 동일)
    "A_walkway": list(MockDetector.SAMPLES),
    # A라인: 자재 구역에 박스 없음 → 부재 후보
    "A_absent": [D("person", 0.88, (0.62, 0.20, 0.70, 0.66))],
    # B설비: 설비 주변 비어 있음
    "B_clean": [D("person", 0.91, (0.80, 0.25, 0.88, 0.75))],
    # B설비: 설비 주변에 의자 → 위반 후보(중위험, 잠정 알람 아님)
    "B_chair_in": [D("chair", 0.79, (0.42, 0.30, 0.55, 0.52)), D("person", 0.85, (0.80, 0.25, 0.88, 0.75))],
    # B설비: 의자가 설비 구역 경계에 걸침 → 경계 경고
    "B_boundary": [D("chair", 0.74, (0.60, 0.30, 0.75, 0.60))],
}


class FailingDetector:
    name = "mock"

    def detect(self, image):
        raise DetectorError("camera stream timeout (seed)")


def synthetic_frame(zones: list[Zone], dets: list[DetectionResult], seed: int) -> np.ndarray:
    """바닥 테이프와 물체 상자를 흉내 낸 합성 이미지 (BGR)."""
    rng = np.random.default_rng(seed)
    img = np.full((H, W, 3), (120, 125, 128), dtype=np.uint8)
    img = cv2.add(img, rng.integers(0, 12, size=img.shape, dtype=np.uint8))
    for z in zones:
        pts = np.array([[int(x * W), int(y * H)] for x, y in z.polygon], dtype=np.int32)
        cv2.polylines(img, [pts], True, (0, 215, 255), 4)  # 노란 바닥 테이프
    palette = {"suitcase": (40, 90, 150), "chair": (60, 60, 60), "person": (150, 110, 80), "bottle": (30, 150, 30)}
    for d in dets:
        x1, y1, x2, y2 = (int(d.bbox[0] * W), int(d.bbox[1] * H), int(d.bbox[2] * W), int(d.bbox[3] * H))
        cv2.rectangle(img, (x1 + 3, y1 + 3), (x2 - 3, y2 - 3), palette.get(d.class_name, (90, 90, 90)), -1)
    return img


def _setup(db: Session) -> dict[str, object]:
    sa = Sector(name="A라인 조립동", description="조립 라인 주통로와 자재 적치 구역")
    sb = Sector(name="B 설비동", description="프레스 설비 주변 안전 구역")
    db.add_all([sa, sb])
    db.flush()
    ca1 = Camera(sector_id=sa.id, name="CAM-A1 조립 통로")
    cb1 = Camera(sector_id=sb.id, name="CAM-B1 프레스 전면")
    cb2 = Camera(sector_id=sb.id, name="CAM-B2 프레스 후면")
    db.add_all([ca1, cb1, cb2])
    db.flush()
    z1 = Zone(sector_id=sa.id, camera_id=ca1.id, name="A 주통로", rule="KEEP_OUT", risk="high",
              manager="김현장", inspection_interval_sec=30,
              polygon=[[0.05, 0.55], [0.45, 0.55], [0.45, 0.95], [0.05, 0.95]])
    z2 = Zone(sector_id=sa.id, camera_id=ca1.id, name="A 자재 적치 구역", rule="KEEP_IN", risk="medium",
              manager="박자재", inspection_interval_sec=60,
              polygon=[[0.55, 0.50], [0.95, 0.50], [0.95, 0.95], [0.55, 0.95]])
    z3 = Zone(sector_id=sb.id, camera_id=cb1.id, name="B 프레스 설비 구역", rule="KEEP_OUT", risk="medium",
              manager="이설비", inspection_interval_sec=30,
              polygon=[[0.30, 0.20], [0.70, 0.20], [0.70, 0.60], [0.30, 0.60]])
    db.add_all([z1, z2, z3])
    db.flush()
    db.add_all([
        TargetObject(zone_id=z1.id, class_name="suitcase", display_name="부품 박스"),
        TargetObject(zone_id=z1.id, class_name="chair", display_name="운반 대차"),
        TargetObject(zone_id=z2.id, class_name="suitcase", display_name="부품 박스"),
        TargetObject(zone_id=z3.id, class_name="chair", display_name="작업 의자"),
        TargetObject(zone_id=z3.id, class_name="bottle", display_name="윤활유 통"),
    ])
    db.flush()
    return {"A": ca1, "B": cb1, "B2": cb2, "zones": {ca1.id: [z1, z2], cb1.id: [z3], cb2.id: []}}


def _inspect(db: Session, ctx: dict, cam_key: str, scenario: str, at: datetime, n: int = 1,
             step: timedelta = timedelta(seconds=30)) -> list[int]:
    cam: Camera = ctx[cam_key]
    dets = SCENARIOS.get(scenario, [])
    detector = FailingDetector() if scenario == "fail" else MockDetector(dets)
    ids = []
    for k in range(n):
        t = at + step * k
        frame = synthetic_frame(ctx["zones"][cam.id], dets, seed=int(t.timestamp()))
        out = run_inspection(db, cam, frame, detector, captured_at=t, source="seed")
        ids.extend(r.event_id for r in out.zone_results if r.event_id)
    db.flush()
    return ids


def _latest_event(db: Session, zone_name: str, status: str | None = None) -> Event:
    q = select(Event).join(Zone).where(Zone.name == zone_name)
    if status:
        q = q.where(Event.status == status)
    return db.scalar(q.order_by(Event.id.desc()))


def _act(db: Session, ev: Event, action: str, reason: str, actor: str, at: datetime, minutes: int | None = None):
    apply_action(db, ev, action, reason, actor, minutes, now=at)


def seed(db: Session) -> None:
    ctx = _setup(db)
    now = utcnow().replace(microsecond=0)
    day = lambda d, h, m=0: (now - timedelta(days=d)).replace(hour=h, minute=m, second=0)  # noqa: E731

    # 평상시 정상 점검 (일별 추이용)
    for d in range(6, 0, -1):
        for h in (1, 3, 5, 7):
            _inspect(db, ctx, "A", "A_clean", day(d, h))
            _inspect(db, ctx, "B", "B_clean", day(d, h, 5))
            _inspect(db, ctx, "B2", "B_clean", day(d, h, 10))

    # D-6: 고위험 통로에 박스 1회 관측(잠정 알람) → 담당자 회수 → 후속 점검 개선
    _inspect(db, ctx, "A", "A_walkway", day(6, 2))
    _act(db, _latest_event(db, "A 주통로"), "action_done", "통로 박스 자재 구역으로 회수", "김현장", day(6, 2, 10))
    _inspect(db, ctx, "A", "A_clean", day(6, 2, 20))

    # D-5: 설비 구역에 의자 3회 연속 → 확정 → 조치 완료
    _inspect(db, ctx, "B", "B_chair_in", day(5, 4), n=3)
    _act(db, _latest_event(db, "B 프레스 설비 구역"), "misplaced", "작업 종료 후 의자 방치", "이설비", day(5, 4, 5))
    _act(db, _latest_event(db, "B 프레스 설비 구역"), "action_done", "의자 지정 위치로 이동", "이설비", day(5, 4, 20))
    _inspect(db, ctx, "B", "B_clean", day(5, 4, 30))

    # D-4: 통로 박스 3회 연속 → 확정. 사용 중 처리 후 조치 완료 (반복 위반)
    _inspect(db, ctx, "A", "A_walkway", day(4, 6), n=3)
    _act(db, _latest_event(db, "A 주통로"), "in_use", "라인 투입 대기 자재", "김현장", day(4, 6, 2), minutes=20)
    _act(db, _latest_event(db, "A 주통로"), "action_done", "투입 완료, 통로 정리", "김현장", day(4, 6, 25))
    _inspect(db, ctx, "A", "A_clean", day(4, 6, 30))

    # D-3: 자재 구역 박스 부재 2회 → 오탐(작업자 가림)
    _inspect(db, ctx, "A", "A_absent", day(3, 2), n=2)
    _act(db, _latest_event(db, "A 자재 적치 구역"), "false_positive", "작업자가 카메라 시야를 가림", "박자재", day(3, 2, 10))
    _inspect(db, ctx, "A", "A_clean", day(3, 2, 15))

    # D-2: 설비 구역 의자 1회 → 확인 불가 처리. D-1: 다시 2회 관측 (미해결로 남음)
    _inspect(db, ctx, "B", "B_chair_in", day(2, 6))
    _act(db, _latest_event(db, "B 프레스 설비 구역"), "unverifiable", "현장 순회 전이라 확인 못함", "이설비", day(2, 6, 10))
    _inspect(db, ctx, "B", "B_clean", day(2, 6, 30))
    _inspect(db, ctx, "B", "B_chair_in", day(1, 6), n=2)

    # 오늘: 통로 박스 재발 2회 (잠정 알람, 미확정), 설비 경계 경고, 후면 카메라 장애
    _inspect(db, ctx, "A", "A_walkway", now - timedelta(minutes=3), n=2, step=timedelta(minutes=1))
    _inspect(db, ctx, "B", "B_boundary", now - timedelta(minutes=2))
    _inspect(db, ctx, "B2", "fail", now - timedelta(minutes=1))
    db.commit()


def init_db(reset: bool = False) -> bool:
    """테이블 생성, 비어 있으면 시드. 시드했으면 True."""
    config.ensure_dirs()
    if reset:
        Base.metadata.drop_all(engine)
        for f in config.EVIDENCE_DIR.glob("*.jpg"):
            f.unlink()
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.scalar(select(Sector.id).limit(1)) is not None:
            return False
        seed(db)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DB 생성과 시드 데이터 입력")
    parser.add_argument("--reset", action="store_true", help="기존 테이블과 증거 이미지를 지우고 다시 시드")
    args = parser.parse_args()
    print("seeded" if init_db(reset=args.reset) else "already seeded")
