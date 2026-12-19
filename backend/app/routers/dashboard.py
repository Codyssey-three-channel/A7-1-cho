"""대시보드와 보고서 집계 API.

점검 없음과 위반 없음을 구분한다.
    카메라 inspection_state: ok / stale(점검 주기 대비 오래됨) / unavailable(장애) / never(점검 이력 없음)
    섹터 status: inspection_unavailable / no_inspection / violation / warning / normal
"""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import judgment as J
from ..database import get_db
from ..models import Action, Camera, Event, Inspection, Sector, Zone, utcnow
from .inspections import evidence_url

router = APIRouter(prefix="/api", tags=["dashboard"])

OPEN = ("needs_check", "confirmed", "in_use")
UNRESOLVED = ("needs_check", "confirmed")
# 점검 주기의 3배 또는 이 값(초) 중 큰 값보다 오래되면 stale
STALE_MIN_SEC = int(os.getenv("A7_STALE_MIN_SEC", "3600"))


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


def _camera_state(cam: Camera, zones: list[Zone], now: datetime) -> str:
    if cam.status == "unavailable":
        return "unavailable"
    if cam.last_inspected_at is None:
        return "never"
    interval = min((z.inspection_interval_sec for z in zones), default=30)
    if now - cam.last_inspected_at > timedelta(seconds=max(3 * interval, STALE_MIN_SEC)):
        return "stale"
    return "ok"


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db)):
    now = utcnow()
    sectors = db.scalars(
        select(Sector).options(
            selectinload(Sector.cameras), selectinload(Sector.zones).selectinload(Zone.objects)
        ).order_by(Sector.id)
    ).all()
    open_events = db.scalars(select(Event).where(Event.status.in_(OPEN))).all()
    events_by_zone: dict[int, list[Event]] = defaultdict(list)
    for e in open_events:
        events_by_zone[e.zone_id].append(e)

    rows = []
    totals = Counter()
    for s in sectors:
        cams = []
        latest_by_cam: dict[int, Inspection] = {}
        for cam in s.cameras:
            cam_zones = [z for z in s.zones if z.camera_id == cam.id]
            latest = db.scalar(
                select(Inspection).where(Inspection.camera_id == cam.id)
                .order_by(Inspection.captured_at.desc(), Inspection.id.desc()).limit(1)
            )
            if latest is not None:
                latest_by_cam[cam.id] = latest
            cams.append({
                "id": cam.id,
                "name": cam.name,
                "status": cam.status,
                "inspection_state": _camera_state(cam, cam_zones, now),
                "last_inspected_at": _iso(cam.last_inspected_at),
                "last_error": cam.last_error,
                "zone_count": len(cam_zones),
                "latest_inspection": None if latest is None else {
                    "id": latest.id,
                    "captured_at": _iso(latest.captured_at),
                    "status": latest.status,
                    "evidence_url": evidence_url(latest.evidence_path),
                },
            })

        cam_state = {c["id"]: c["inspection_state"] for c in cams}
        zones = []
        for z in s.zones:
            evs = events_by_zone.get(z.id, [])
            state = cam_state.get(z.camera_id, "never")
            if state in ("unavailable", "stale", "never"):
                zstatus = J.INSPECTION_UNAVAILABLE if state != "never" else "no_inspection"
            else:
                statuses = [e.judgment for e in evs if e.status != "in_use"]
                latest = latest_by_cam.get(z.camera_id)
                if latest is not None:
                    statuses += [d.judgment for d in latest.detections if d.zone_id == z.id]
                zstatus = J.worst_status(s_ for s_ in statuses if s_ in J.SEVERITY)
            zones.append({
                "id": z.id,
                "name": z.name,
                "camera_id": z.camera_id,
                "rule": z.rule,
                "risk": z.risk,
                "manager": z.manager,
                "inspection_interval_sec": z.inspection_interval_sec,
                "objects": [{"id": o.id, "class_name": o.class_name, "display_name": o.display_name}
                            for o in z.objects],
                "status": zstatus,
                "unresolved_count": sum(e.status in UNRESOLVED for e in evs),
                "in_use_count": sum(e.status == "in_use" for e in evs),
                "provisional_count": sum(e.provisional for e in evs),
            })

        sector_events = [e for z in s.zones for e in events_by_zone.get(z.id, [])]
        unavailable = sum(c["inspection_state"] in ("unavailable", "stale") for c in cams)
        never = sum(c["inspection_state"] == "never" for c in cams)
        active = len(cams) - unavailable - never
        zone_statuses = [z["status"] for z in zones if z["status"] in J.SEVERITY
                         and z["status"] != J.INSPECTION_UNAVAILABLE]
        worst = J.worst_status(zone_statuses)
        if not cams or never == len(cams):
            status = "no_inspection"
        elif active == 0:
            status = "inspection_unavailable"  # 점검이 안 된 것. 위반 없음과 다르다.
        elif worst in (J.VIOLATION_CANDIDATE, J.VIOLATION_CONFIRMED):
            status = "violation"
        elif worst in (J.BOUNDARY_WARNING, J.ABSENCE_CANDIDATE):
            status = "warning"
        else:
            status = "normal"

        row = {
            "id": s.id,
            "name": s.name,
            "description": s.description,
            "status": status,
            "unresolved_count": sum(e.status in UNRESOLVED for e in sector_events),
            "in_use_count": sum(e.status == "in_use" for e in sector_events),
            "provisional_count": sum(e.provisional for e in sector_events),
            "camera_count": len(cams),
            "unavailable_camera_count": unavailable,
            "last_inspected_at": _iso(max((c.last_inspected_at for c in s.cameras if c.last_inspected_at),
                                          default=None)),
            "cameras": cams,
            "zones": zones,
        }
        rows.append(row)
        totals["unresolved_count"] += row["unresolved_count"]
        totals["provisional_count"] += row["provisional_count"]
        totals["in_use_count"] += row["in_use_count"]
        totals["unavailable_camera_count"] += unavailable
        totals[f"sectors_{status}"] += 1

    return {"generated_at": _iso(now), "totals": dict(totals), "sectors": rows}


PERIODS = {"daily": (timedelta(days=1), timedelta(hours=1)),
           "weekly": (timedelta(days=7), timedelta(days=1)),
           "monthly": (timedelta(days=30), timedelta(days=1))}


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 3) if den else None


@router.get("/reports")
def report(
    period: Literal["daily", "weekly", "monthly"] = Query("daily"),
    sector_id: int | None = None,
    db: Session = Depends(get_db),
):
    span, bucket = PERIODS[period]
    end = utcnow()
    start = end - span

    iq = select(Inspection).where(Inspection.captured_at >= start, Inspection.captured_at <= end)
    eq = (select(Event).where(Event.first_seen_at >= start, Event.first_seen_at <= end)
          .options(selectinload(Event.zone), selectinload(Event.target), selectinload(Event.actions)))
    if sector_id is not None:
        iq = iq.where(Inspection.sector_id == sector_id)
        eq = eq.where(Event.sector_id == sector_id)
    inspections = db.scalars(iq).all()
    events = db.scalars(eq).all()
    sectors = {s.id: s.name for s in db.scalars(select(Sector))}
    action_q = select(Action).where(Action.created_at >= start, Action.created_at <= end)
    actions_in_period = db.scalars(action_q).all()

    actioned = [e for e in events if e.actions]
    resolved = [e for e in events if e.status in ("action_done", "false_positive")]
    fp = [e for e in events if e.status == "false_positive"]

    # 반복 위반: 같은 구역·객체에서 기간 내 2건 이상 (오탐 제외)
    groups: dict[tuple[int, int], list[Event]] = defaultdict(list)
    for e in events:
        if e.status != "false_positive":
            groups[(e.zone_id, e.object_id)].append(e)
    repeats = sorted(
        (
            {
                "zone_id": zid,
                "zone_name": evs[0].zone.name,
                "sector_id": evs[0].sector_id,
                "sector_name": sectors.get(evs[0].sector_id, ""),
                "risk": evs[0].zone.risk,
                "object_id": oid,
                "class_name": evs[0].target.class_name,
                "object_name": evs[0].target.display_name,
                "count": len(evs),
                "last_seen_at": _iso(max(e.last_seen_at for e in evs)),
            }
            for (zid, oid), evs in groups.items() if len(evs) >= 2
        ),
        key=lambda r: (-r["count"], r["zone_id"]),
    )

    by_sector = []
    for sid, name in sectors.items():
        if sector_id is not None and sid != sector_id:
            continue
        evs = [e for e in events if e.sector_id == sid]
        ins = [i for i in inspections if i.sector_id == sid]
        by_sector.append({
            "sector_id": sid,
            "sector_name": name,
            "inspections": len(ins),
            "unavailable_inspections": sum(i.status == J.INSPECTION_UNAVAILABLE for i in ins),
            "events": len(evs),
            "unresolved": sum(e.status in UNRESOLVED for e in evs),
            "action_rate": _rate(sum(bool(e.actions) for e in evs), len(evs)),
        })

    # 추이: daily는 시간 단위, weekly/monthly는 일 단위
    n = int(span / bucket)
    trend = []
    for k in range(n):
        b0 = start + bucket * k
        b1 = b0 + bucket
        trend.append({
            "start": _iso(b0),
            "inspections": sum(b0 <= i.captured_at < b1 for i in inspections),
            "events": sum(b0 <= e.first_seen_at < b1 for e in events),
            "resolved": sum(b0 <= e.first_seen_at < b1 for e in resolved),
        })

    return {
        "period": period,
        "start": _iso(start),
        "end": _iso(end),
        "sector_id": sector_id,
        "inspections": {
            "total": len(inspections),
            "unavailable": sum(i.status == J.INSPECTION_UNAVAILABLE for i in inspections),
            "by_status": dict(Counter(i.status for i in inspections)),
        },
        "events": {
            "total": len(events),
            "by_judgment": dict(Counter(e.judgment for e in events)),
            "by_status": dict(Counter(e.status for e in events)),
            "provisional": sum(e.provisional for e in events),
            "high_risk": sum(e.zone.risk == "high" for e in events),
        },
        "actions": {
            "total": len(actions_in_period),
            "by_type": dict(Counter(a.action_type for a in actions_in_period)),
        },
        # 조치율: 기간 내 발생 이벤트 중 담당자 처리 기록이 1건 이상 있는 비율
        "action_rate": _rate(len(actioned), len(events)),
        # 종결률: 조치 완료 또는 오탐으로 닫힌 비율
        "resolution_rate": _rate(len(resolved), len(events)),
        "false_positive_rate": _rate(len(fp), len(events)),
        "follow_up": dict(Counter(e.follow_up for e in events if e.follow_up)),
        "repeat_violations": repeats,
        "by_sector": by_sector,
        "trend": trend,
    }
