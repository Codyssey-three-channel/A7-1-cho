"""알람(이벤트) 목록과 담당자 조치 API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..database import get_db
from ..models import Event, Sector
from ..schemas import ActionCreate, ActionOut, EventOut
from ..services import TransitionError, apply_action
from .inspections import evidence_url

router = APIRouter(prefix="/api/events", tags=["events"])

EVENT_STATUSES = {"needs_check", "in_use", "confirmed", "false_positive", "action_done"}


def event_out(ev: Event, sector_names: dict[int, str]) -> EventOut:
    return EventOut(
        id=ev.id,
        zone_id=ev.zone_id,
        zone_name=ev.zone.name,
        rule=ev.zone.rule,
        risk=ev.zone.risk,
        manager=ev.zone.manager,
        object_id=ev.object_id,
        class_name=ev.target.class_name,
        object_name=ev.target.display_name,
        sector_id=ev.sector_id,
        sector_name=sector_names.get(ev.sector_id, ""),
        judgment=ev.judgment,
        status=ev.status,
        provisional=ev.provisional,
        consecutive_count=ev.consecutive_count,
        first_seen_at=ev.first_seen_at,
        last_seen_at=ev.last_seen_at,
        confirmed_at=ev.confirmed_at,
        last_inspection_id=ev.last_inspection_id,
        evidence_url=evidence_url(ev.last_inspection.evidence_path if ev.last_inspection else None),
        follow_up=ev.follow_up,
        actions=[ActionOut.model_validate(a) for a in ev.actions],
    )


def _sector_names(db: Session) -> dict[int, str]:
    return {s.id: s.name for s in db.scalars(select(Sector))}


@router.get("", response_model=list[EventOut])
def list_events(
    status: str | None = Query(None, description="쉼표로 여러 개: needs_check,confirmed"),
    sector_id: int | None = None,
    zone_id: int | None = None,
    provisional: bool | None = None,
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    q = (
        select(Event)
        .options(
            selectinload(Event.zone), selectinload(Event.target),
            selectinload(Event.actions), selectinload(Event.last_inspection),
        )
        .order_by(Event.last_seen_at.desc(), Event.id.desc())
    )
    if status:
        wanted = {s.strip() for s in status.split(",") if s.strip()}
        unknown = wanted - EVENT_STATUSES
        if unknown:
            raise HTTPException(422, f"unknown status: {', '.join(sorted(unknown))}")
        q = q.where(Event.status.in_(wanted))
    if sector_id is not None:
        q = q.where(Event.sector_id == sector_id)
    if zone_id is not None:
        q = q.where(Event.zone_id == zone_id)
    if provisional is not None:
        q = q.where(Event.provisional.is_(provisional))
    names = _sector_names(db)
    return [event_out(e, names) for e in db.scalars(q.limit(limit))]


@router.get("/{event_id}", response_model=EventOut)
def get_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.get(Event, event_id)
    if ev is None:
        raise HTTPException(404, "event not found")
    return event_out(ev, _sector_names(db))


@router.post("/{event_id}/actions", response_model=EventOut, status_code=201)
def create_action(event_id: int, body: ActionCreate, db: Session = Depends(get_db)):
    ev = db.get(Event, event_id)
    if ev is None:
        raise HTTPException(404, "event not found")
    try:
        apply_action(db, ev, body.action_type, body.reason, body.actor, body.valid_minutes)
    except TransitionError as exc:
        db.rollback()
        raise HTTPException(409, str(exc))
    db.commit()
    db.refresh(ev)
    return event_out(ev, _sector_names(db))
