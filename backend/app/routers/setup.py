"""섹터·카메라·구역·객체 설정 API (생성·목록·단건 조회·삭제)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from ..database import get_db
from ..models import Camera, Event, Sector, TargetObject, Zone
from ..schemas import (
    CameraCreate, CameraOut, ObjectCreate, ObjectOut, SectorCreate, SectorOut, ZoneCreate, ZoneOut,
)

router = APIRouter(prefix="/api", tags=["setup"])


def _get(db: Session, model, obj_id: int):
    obj = db.get(model, obj_id)
    if obj is None:
        raise HTTPException(404, f"{model.__tablename__[:-1]} {obj_id} not found")
    return obj


# --- sectors ---------------------------------------------------------------

@router.get("/sectors", response_model=list[SectorOut])
def list_sectors(db: Session = Depends(get_db)):
    return db.scalars(select(Sector).order_by(Sector.id)).all()


@router.post("/sectors", response_model=SectorOut, status_code=201)
def create_sector(body: SectorCreate, db: Session = Depends(get_db)):
    sector = Sector(**body.model_dump())
    db.add(sector)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "sector name already exists")
    return sector


@router.get("/sectors/{sector_id}", response_model=SectorOut)
def get_sector(sector_id: int, db: Session = Depends(get_db)):
    return _get(db, Sector, sector_id)


# --- cameras ---------------------------------------------------------------

@router.get("/cameras", response_model=list[CameraOut])
def list_cameras(sector_id: int | None = None, db: Session = Depends(get_db)):
    q = select(Camera).order_by(Camera.id)
    if sector_id is not None:
        q = q.where(Camera.sector_id == sector_id)
    return db.scalars(q).all()


@router.post("/cameras", response_model=CameraOut, status_code=201)
def create_camera(body: CameraCreate, db: Session = Depends(get_db)):
    _get(db, Sector, body.sector_id)
    cam = Camera(**body.model_dump())
    db.add(cam)
    db.commit()
    return cam


# --- zones -----------------------------------------------------------------

@router.get("/zones", response_model=list[ZoneOut])
def list_zones(sector_id: int | None = None, camera_id: int | None = None, db: Session = Depends(get_db)):
    q = select(Zone).options(selectinload(Zone.objects)).order_by(Zone.id)
    if sector_id is not None:
        q = q.where(Zone.sector_id == sector_id)
    if camera_id is not None:
        q = q.where(Zone.camera_id == camera_id)
    return db.scalars(q).all()


@router.post("/zones", response_model=ZoneOut, status_code=201)
def create_zone(body: ZoneCreate, db: Session = Depends(get_db)):
    _get(db, Sector, body.sector_id)
    cam = _get(db, Camera, body.camera_id)
    if cam.sector_id != body.sector_id:
        raise HTTPException(422, "camera does not belong to the sector")
    zone = Zone(**body.model_dump())
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return zone


@router.get("/zones/{zone_id}", response_model=ZoneOut)
def get_zone(zone_id: int, db: Session = Depends(get_db)):
    return _get(db, Zone, zone_id)


@router.delete("/zones/{zone_id}", status_code=204)
def delete_zone(zone_id: int, db: Session = Depends(get_db)):
    zone = _get(db, Zone, zone_id)
    if db.scalar(select(Event.id).where(Event.zone_id == zone_id).limit(1)) is not None:
        raise HTTPException(409, "zone has event history; cannot delete")
    for obj in zone.objects:
        db.delete(obj)
    db.delete(zone)
    db.commit()


# --- objects ---------------------------------------------------------------

@router.get("/objects", response_model=list[ObjectOut])
def list_objects(zone_id: int | None = None, db: Session = Depends(get_db)):
    q = select(TargetObject).order_by(TargetObject.id)
    if zone_id is not None:
        q = q.where(TargetObject.zone_id == zone_id)
    return db.scalars(q).all()


@router.post("/objects", response_model=ObjectOut, status_code=201)
def create_object(body: ObjectCreate, db: Session = Depends(get_db)):
    _get(db, Zone, body.zone_id)
    obj = TargetObject(**body.model_dump())
    db.add(obj)
    db.commit()
    return obj


@router.delete("/objects/{object_id}", status_code=204)
def delete_object(object_id: int, db: Session = Depends(get_db)):
    obj = _get(db, TargetObject, object_id)
    if db.scalar(select(Event.id).where(Event.object_id == object_id).limit(1)) is not None:
        raise HTTPException(409, "object has event history; cannot delete")
    db.delete(obj)
    db.commit()
