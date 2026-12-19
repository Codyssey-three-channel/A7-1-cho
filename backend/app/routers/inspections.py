"""점검 API: 이미지 1장, 동영상 프레임 추출 점검, 점검 이력 조회."""

from __future__ import annotations

import tempfile
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import config
from ..database import get_db
from ..models import Camera, Inspection
from ..schemas import InspectionOut, VideoInspectionOut, ZoneResultOut
from ..services import InspectionOutcome, decode_image, load_detector, run_inspection

router = APIRouter(prefix="/api/inspections", tags=["inspections"])

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_VIDEO_BYTES = 500 * 1024 * 1024


def evidence_url(path: str | None) -> str | None:
    return f"/api/{path}" if path else None


def to_out(insp: Inspection, zone_results=None) -> InspectionOut:
    out = InspectionOut.model_validate(insp)
    out.evidence_url = evidence_url(insp.evidence_path)
    if zone_results:
        out.zone_results = [ZoneResultOut(**vars(z)) for z in zone_results]
    return out


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, "captured_at must be ISO 8601")
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _camera(db: Session, camera_id: int) -> Camera:
    cam = db.get(Camera, camera_id)
    if cam is None:
        raise HTTPException(404, f"camera {camera_id} not found")
    return cam


@router.post("", response_model=InspectionOut, status_code=201)
async def inspect_image(
    camera_id: int = Form(...),
    image: UploadFile = File(...),
    captured_at: str | None = Form(None, description="촬영 시각 ISO 8601, 없으면 현재"),
    db: Session = Depends(get_db),
):
    cam = _camera(db, camera_id)
    data = await image.read()
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "image too large")
    img = decode_image(data)  # 디코드 실패 시 점검 불가로 기록
    outcome: InspectionOutcome = run_inspection(
        db, cam, img, load_detector(), captured_at=_parse_time(captured_at), source="image"
    )
    db.commit()
    return to_out(outcome.inspection, outcome.zone_results)


@router.post("/video", response_model=VideoInspectionOut, status_code=201)
async def inspect_video(
    camera_id: int = Form(...),
    video: UploadFile = File(...),
    interval_sec: float = Form(1.0, gt=0, description="프레임 추출 간격(초). 시연 1, 운영 30"),
    start_time: str | None = Form(None, description="영상 시작 시각 ISO 8601, 없으면 현재 - 영상 길이"),
    max_frames: int = Form(config.VIDEO_MAX_FRAMES, ge=1, le=config.VIDEO_MAX_FRAMES),
    db: Session = Depends(get_db),
):
    cam = _camera(db, camera_id)
    suffix = Path(video.filename or "upload.mp4").suffix.lower() or ".mp4"
    if suffix not in {".mp4", ".avi", ".mov", ".mkv", ".webm", ".m4v"}:
        raise HTTPException(415, f"unsupported video type: {suffix}")
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=config.UPLOAD_DIR, suffix=suffix, delete=False,
                                     prefix=f"{uuid.uuid4().hex}_") as tmp:
        size = 0
        while chunk := await video.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_VIDEO_BYTES:
                tmp.close()
                Path(tmp.name).unlink(missing_ok=True)
                raise HTTPException(413, "video too large")
            tmp.write(chunk)
        tmp_path = Path(tmp.name)

    try:
        cap = cv2.VideoCapture(str(tmp_path))
        if not cap.isOpened():
            raise HTTPException(422, "cannot open video")
        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        if fps <= 0 or fps != fps:
            fps = 30.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        step = max(1, round(fps * interval_sec))
        start = _parse_time(start_time)
        if start is None:
            start = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=total / fps)

        detector = load_detector()  # 로드 실패 시 각 프레임이 inspection_unavailable로 기록됨
        outs: list[InspectionOut] = []
        idx = 0
        while len(outs) < max_frames:
            ok = cap.grab()
            if not ok:
                break
            if idx % step == 0:
                ok, frame = cap.retrieve()
                if ok:
                    outcome = run_inspection(
                        db, cam, frame, detector,
                        captured_at=start + timedelta(seconds=idx / fps),
                        source="video", frame_index=idx,
                    )
                    db.commit()  # 프레임 단위로 커밋해 중간 실패에도 앞 프레임 기록 유지
                    outs.append(to_out(outcome.inspection, outcome.zone_results))
            idx += 1
        cap.release()
    finally:
        tmp_path.unlink(missing_ok=True)

    if not outs:
        raise HTTPException(422, "no frames extracted from video")
    return VideoInspectionOut(
        camera_id=cam.id,
        interval_sec=interval_sec,
        fps=fps,
        total_frames=total,
        processed_frames=len(outs),
        status_counts=dict(Counter(o.status for o in outs)),
        inspections=outs,
    )


@router.get("", response_model=list[InspectionOut])
def list_inspections(
    sector_id: int | None = None,
    camera_id: int | None = None,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
):
    q = select(Inspection).options(selectinload(Inspection.detections)).order_by(
        Inspection.captured_at.desc(), Inspection.id.desc()
    )
    if sector_id is not None:
        q = q.where(Inspection.sector_id == sector_id)
    if camera_id is not None:
        q = q.where(Inspection.camera_id == camera_id)
    if status:
        q = q.where(Inspection.status == status)
    return [to_out(i) for i in db.scalars(q.limit(limit))]


@router.get("/{inspection_id}", response_model=InspectionOut)
def get_inspection(inspection_id: int, db: Session = Depends(get_db)):
    insp = db.get(Inspection, inspection_id)
    if insp is None:
        raise HTTPException(404, "inspection not found")
    return to_out(insp)
