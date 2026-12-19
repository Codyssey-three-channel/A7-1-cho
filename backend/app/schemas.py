from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator


def _utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


UTCDateTime = Annotated[datetime, PlainSerializer(_utc_iso, return_type=str)]

Rule = Literal["KEEP_IN", "KEEP_OUT"]
Risk = Literal["low", "medium", "high"]
ActionType = Literal["in_use", "moving", "misplaced", "false_positive", "unverifiable", "action_done"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- 섹터 / 카메라 ---------------------------------------------------------

class SectorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None


class SectorOut(ORM):
    id: int
    name: str
    description: str | None
    created_at: UTCDateTime


class CameraCreate(BaseModel):
    sector_id: int
    name: str = Field(min_length=1, max_length=100)


class CameraOut(ORM):
    id: int
    sector_id: int
    name: str
    status: str
    last_inspected_at: UTCDateTime | None
    last_error: str | None


# --- 구역 / 객체 -----------------------------------------------------------

class ZoneCreate(BaseModel):
    sector_id: int
    camera_id: int
    name: str = Field(min_length=1, max_length=100)
    polygon: list[list[float]] = Field(description="점 4개 [[x,y],...], 0~1 정규화")
    rule: Rule
    risk: Risk = "medium"
    manager: str | None = None
    inspection_interval_sec: int = Field(default=30, ge=1)

    @field_validator("polygon")
    @classmethod
    def _check_polygon(cls, v: list[list[float]]) -> list[list[float]]:
        if len(v) != 4:
            raise ValueError("polygon must have exactly 4 points")
        for p in v:
            if len(p) != 2 or not all(0.0 <= c <= 1.0 for c in p):
                raise ValueError("each point must be [x, y] within 0~1")
        return v


class ObjectCreate(BaseModel):
    zone_id: int
    class_name: str = Field(min_length=1, max_length=50)
    display_name: str | None = None


class ObjectOut(ORM):
    id: int
    zone_id: int
    class_name: str
    display_name: str | None


class ZoneOut(ORM):
    id: int
    sector_id: int
    camera_id: int
    name: str
    polygon: list[list[float]]
    rule: str
    risk: str
    manager: str | None
    inspection_interval_sec: int
    objects: list[ObjectOut] = []


# --- 점검 -----------------------------------------------------------------

class DetectionOut(ORM):
    id: int
    class_name: str
    confidence: float
    bbox: list[float]
    ground_point: list[float]
    zone_id: int | None
    judgment: str


class ZoneResultOut(BaseModel):
    zone_id: int
    object_id: int
    status: str
    reason: str
    event_id: int | None


class InspectionOut(ORM):
    id: int
    captured_at: UTCDateTime
    sector_id: int
    camera_id: int
    source: str
    frame_index: int | None
    status: str
    error: str | None
    detector_name: str | None
    evidence_url: str | None = None
    detections: list[DetectionOut] = []
    zone_results: list[ZoneResultOut] = []


class VideoInspectionOut(BaseModel):
    camera_id: int
    interval_sec: float
    fps: float
    total_frames: int
    processed_frames: int
    status_counts: dict[str, int]
    inspections: list[InspectionOut]


# --- 이벤트 / 조치 ----------------------------------------------------------

class ActionCreate(BaseModel):
    action_type: ActionType
    reason: str | None = Field(default=None, max_length=1000)
    actor: str | None = Field(default=None, max_length=100)
    valid_minutes: int | None = Field(default=None, ge=1, le=7 * 24 * 60, description="유효시간(분)")


class ActionOut(ORM):
    id: int
    event_id: int
    action_type: str
    reason: str | None
    actor: str | None
    valid_until: UTCDateTime | None
    status_before: str
    status_after: str
    created_at: UTCDateTime


class EventOut(BaseModel):
    id: int
    zone_id: int
    zone_name: str
    rule: str
    risk: str
    manager: str | None
    object_id: int
    class_name: str
    object_name: str | None
    sector_id: int
    sector_name: str
    judgment: str
    status: str
    provisional: bool
    consecutive_count: int
    first_seen_at: UTCDateTime
    last_seen_at: UTCDateTime
    confirmed_at: UTCDateTime | None
    last_inspection_id: int | None
    evidence_url: str | None
    follow_up: str | None
    actions: list[ActionOut]
