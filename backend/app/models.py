"""DB 모델.

시각은 모두 UTC naive datetime으로 저장한다(SQLite 호환). API 응답에서 UTC 표기를 붙인다.
PostgreSQL 전환 시 JSON 컬럼과 타입은 그대로 쓸 수 있다.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Sector(Base):
    __tablename__ = "sectors"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    cameras: Mapped[list[Camera]] = relationship(back_populates="sector")
    zones: Mapped[list[Zone]] = relationship(back_populates="sector")


class Camera(Base):
    __tablename__ = "cameras"

    id: Mapped[int] = mapped_column(primary_key=True)
    sector_id: Mapped[int] = mapped_column(ForeignKey("sectors.id"))
    name: Mapped[str] = mapped_column(String(100))
    # 점검 없음과 위반 없음을 구분하기 위한 상태: ok / unavailable / never
    status: Mapped[str] = mapped_column(String(20), default="never")
    last_inspected_at: Mapped[datetime | None] = mapped_column(DateTime, default=None)
    last_error: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    sector: Mapped[Sector] = relationship(back_populates="cameras")
    zones: Mapped[list[Zone]] = relationship(back_populates="camera")


class Zone(Base):
    __tablename__ = "zones"

    id: Mapped[int] = mapped_column(primary_key=True)
    sector_id: Mapped[int] = mapped_column(ForeignKey("sectors.id"))
    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id"))
    name: Mapped[str] = mapped_column(String(100))
    # [[x, y], ...] 점 4개, 0~1 정규화 좌표
    polygon: Mapped[list] = mapped_column(JSON)
    rule: Mapped[str] = mapped_column(String(10))  # KEEP_IN / KEEP_OUT
    risk: Mapped[str] = mapped_column(String(10), default="medium")  # low / medium / high
    manager: Mapped[str | None] = mapped_column(String(100), default=None)  # 담당자
    inspection_interval_sec: Mapped[int] = mapped_column(Integer, default=30)  # 점검 주기
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    sector: Mapped[Sector] = relationship(back_populates="zones")
    camera: Mapped[Camera] = relationship(back_populates="zones")
    objects: Mapped[list[TargetObject]] = relationship(back_populates="zone")


class TargetObject(Base):
    """구역별 감시 대상 객체 매핑."""

    __tablename__ = "objects"

    id: Mapped[int] = mapped_column(primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zones.id"))
    class_name: Mapped[str] = mapped_column(String(50))  # 탐지 클래스 (COCO 이름)
    display_name: Mapped[str | None] = mapped_column(String(100), default=None)  # 현장 품목명
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    zone: Mapped[Zone] = relationship(back_populates="objects")


class Inspection(Base):
    __tablename__ = "inspections"

    id: Mapped[int] = mapped_column(primary_key=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    sector_id: Mapped[int] = mapped_column(ForeignKey("sectors.id"))
    camera_id: Mapped[int] = mapped_column(ForeignKey("cameras.id"))
    source: Mapped[str] = mapped_column(String(20), default="image")  # image / video / seed
    frame_index: Mapped[int | None] = mapped_column(Integer, default=None)
    evidence_path: Mapped[str | None] = mapped_column(String(255), default=None)
    # 점검 전체 판정: normal / boundary_warning / violation_candidate /
    # violation_confirmed / absence_candidate / inspection_unavailable
    status: Mapped[str] = mapped_column(String(30))
    error: Mapped[str | None] = mapped_column(Text, default=None)
    detector_name: Mapped[str | None] = mapped_column(String(50), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    detections: Mapped[list[Detection]] = relationship(
        back_populates="inspection", cascade="all, delete-orphan"
    )


class Detection(Base):
    __tablename__ = "detections"

    id: Mapped[int] = mapped_column(primary_key=True)
    inspection_id: Mapped[int] = mapped_column(ForeignKey("inspections.id"), index=True)
    class_name: Mapped[str] = mapped_column(String(50))
    confidence: Mapped[float] = mapped_column(Float)
    bbox: Mapped[list] = mapped_column(JSON)  # [x1, y1, x2, y2] 정규화
    ground_point: Mapped[list] = mapped_column(JSON)  # [x, y] 정규화
    zone_id: Mapped[int | None] = mapped_column(ForeignKey("zones.id"), default=None)
    # 판정 상태 또는 below_threshold / unmapped
    judgment: Mapped[str] = mapped_column(String(30))

    inspection: Mapped[Inspection] = relationship(back_populates="detections")


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zones.id"), index=True)
    object_id: Mapped[int] = mapped_column(ForeignKey("objects.id"))
    sector_id: Mapped[int] = mapped_column(ForeignKey("sectors.id"))
    # 판정: violation_candidate / violation_confirmed / absence_candidate
    judgment: Mapped[str] = mapped_column(String(30))
    # 처리 상태: needs_check / in_use / confirmed / false_positive / action_done
    status: Mapped[str] = mapped_column(String(20), default="needs_check", index=True)
    provisional: Mapped[bool] = mapped_column(Boolean, default=False)  # 고위험 잠정 알람
    consecutive_count: Mapped[int] = mapped_column(Integer, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, default=None)
    first_inspection_id: Mapped[int | None] = mapped_column(ForeignKey("inspections.id"))
    last_inspection_id: Mapped[int | None] = mapped_column(ForeignKey("inspections.id"))
    # 조치 완료 후 후속 점검 결과: improved / recurred / None(아직 없음)
    follow_up: Mapped[str | None] = mapped_column(String(20), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    zone: Mapped[Zone] = relationship()
    target: Mapped[TargetObject] = relationship()
    last_inspection: Mapped[Inspection | None] = relationship(foreign_keys=[last_inspection_id])
    actions: Mapped[list[Action]] = relationship(
        back_populates="event", order_by="Action.created_at"
    )


class Action(Base):
    __tablename__ = "actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    # in_use / moving / misplaced / false_positive / unverifiable / action_done
    action_type: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    actor: Mapped[str | None] = mapped_column(String(100), default=None)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime, default=None)  # 유효시간
    status_before: Mapped[str] = mapped_column(String(20))
    status_after: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    event: Mapped[Event] = relationship(back_populates="actions")


class QueryLog(Base):
    """자연어 조회(Text-to-SQL) 실행 기록. 조회 허용 테이블에는 포함하지 않는다."""

    __tablename__ = "query_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    generated_sql: Mapped[str | None] = mapped_column(Text, default=None)
    mode: Mapped[str] = mapped_column(String(10))  # llm / mock
    # ok / rejected(안전장치 거부) / error(생성·실행 실패) / unsupported(모의 변환이 못 알아들음)
    status: Mapped[str] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(Text, default=None)
    row_count: Mapped[int | None] = mapped_column(Integer, default=None)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
