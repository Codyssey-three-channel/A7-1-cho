"""구역 판정 로직 (순수 함수).

DB나 탐지기에 의존하지 않는다. 좌표는 모두 0~1 정규화 좌표다.

판정 상태 (공통 계약):
    normal / boundary_warning / violation_candidate / violation_confirmed /
    absence_candidate / inspection_unavailable

규칙:
    - 접지점 = 바운딩 박스 하단 중심 ((x1+x2)/2, y2)
    - 접지점과 폴리곤 경계 사이 거리가 margin 이하이면 안/밖과 무관하게 boundary_warning
    - KEEP_OUT: 대상 객체 접지점이 구역 안이면 violation_candidate
    - KEEP_IN: 대상 객체가 하나라도 구역 안이면 normal,
               대상 객체가 보이지만 모두 구역 밖이면 violation_candidate (정위치 이탈),
               대상 객체가 전혀 보이지 않으면 absence_candidate (부재)
    - 같은 구역·객체 위반 후보가 연속 confirm_count(기본 3)회 관측되면 violation_confirmed
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

Point = tuple[float, float]
BBox = tuple[float, float, float, float]

NORMAL = "normal"
BOUNDARY_WARNING = "boundary_warning"
VIOLATION_CANDIDATE = "violation_candidate"
VIOLATION_CONFIRMED = "violation_confirmed"
ABSENCE_CANDIDATE = "absence_candidate"
INSPECTION_UNAVAILABLE = "inspection_unavailable"

KEEP_IN = "KEEP_IN"
KEEP_OUT = "KEEP_OUT"

CANDIDATE_STATES = frozenset({VIOLATION_CANDIDATE, ABSENCE_CANDIDATE})

# 점검 전체 상태를 하나로 요약할 때의 우선순위 (클수록 심각)
SEVERITY = {
    NORMAL: 0,
    BOUNDARY_WARNING: 1,
    ABSENCE_CANDIDATE: 2,
    VIOLATION_CANDIDATE: 3,
    VIOLATION_CONFIRMED: 4,
    INSPECTION_UNAVAILABLE: 5,
}


# ---------------------------------------------------------------------------
# 기하
# ---------------------------------------------------------------------------

def ground_point(bbox: Sequence[float]) -> Point:
    """바운딩 박스 (x1, y1, x2, y2)의 하단 중심 좌표."""
    x1, y1, x2, y2 = bbox
    return ((x1 + x2) / 2.0, max(y1, y2))


def point_in_polygon(point: Sequence[float], polygon: Sequence[Sequence[float]]) -> bool:
    """레이 캐스팅 포함 판정. 경계 위의 점은 포함으로 본다."""
    if len(polygon) < 3:
        raise ValueError("polygon needs at least 3 points")
    if distance_to_boundary(point, polygon) < 1e-9:
        return True
    x, y = point
    inside = False
    n = len(polygon)
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[(i + 1) % n]
        if (yi > y) != (yj > y):
            x_cross = xi + (y - yi) * (xj - xi) / (yj - yi)
            if x < x_cross:
                inside = not inside
    return inside


def _point_segment_distance(p: Sequence[float], a: Sequence[float], b: Sequence[float]) -> float:
    px, py = p
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def distance_to_boundary(point: Sequence[float], polygon: Sequence[Sequence[float]]) -> float:
    """점에서 폴리곤 경계(변)까지의 최소 거리."""
    n = len(polygon)
    return min(_point_segment_distance(point, polygon[i], polygon[(i + 1) % n]) for i in range(n))


@dataclass(frozen=True)
class Placement:
    """접지점 하나의 구역 대비 위치."""

    inside: bool
    near_boundary: bool
    distance: float


def locate(point: Sequence[float], polygon: Sequence[Sequence[float]], margin: float) -> Placement:
    dist = distance_to_boundary(point, polygon)
    return Placement(
        inside=point_in_polygon(point, polygon),
        near_boundary=dist <= margin,
        distance=dist,
    )


# ---------------------------------------------------------------------------
# 구역 판정
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DetectionJudgment:
    index: int  # 입력 bbox 목록에서의 위치
    ground_point: Point
    placement: Placement
    status: str


@dataclass(frozen=True)
class ZoneJudgment:
    status: str
    reason: str
    detections: tuple[DetectionJudgment, ...]

    @property
    def is_candidate(self) -> bool:
        return self.status in CANDIDATE_STATES


def judge_detection(rule: str, placement: Placement) -> str:
    """탐지 한 건이 이 구역 규칙에 대해 어떤 상태인지."""
    if placement.near_boundary:
        return BOUNDARY_WARNING
    if rule == KEEP_OUT:
        return VIOLATION_CANDIDATE if placement.inside else NORMAL
    if rule == KEEP_IN:
        return NORMAL if placement.inside else VIOLATION_CANDIDATE
    raise ValueError(f"unknown rule: {rule}")


def judge_zone(
    rule: str,
    polygon: Sequence[Sequence[float]],
    bboxes: Iterable[Sequence[float]],
    margin: float = 0.02,
) -> ZoneJudgment:
    """한 구역·대상 객체 조합에 대한 판정.

    bboxes: 해당 대상 클래스로 탐지된 박스들 (신뢰도 필터 후).
    """
    if rule not in (KEEP_IN, KEEP_OUT):
        raise ValueError(f"unknown rule: {rule}")

    items = []
    for i, bbox in enumerate(bboxes):
        gp = ground_point(bbox)
        pl = locate(gp, polygon, margin)
        items.append(DetectionJudgment(i, gp, pl, judge_detection(rule, pl)))
    dets = tuple(items)
    statuses = {d.status for d in dets}

    if rule == KEEP_OUT:
        if VIOLATION_CANDIDATE in statuses:
            return ZoneJudgment(VIOLATION_CANDIDATE, "금지 구역 안에서 대상 객체 탐지", dets)
        if BOUNDARY_WARNING in statuses:
            return ZoneJudgment(BOUNDARY_WARNING, "금지 구역 경계 마진 안에서 탐지", dets)
        return ZoneJudgment(NORMAL, "금지 구역 안에 대상 객체 없음", dets)

    # KEEP_IN
    if not dets:
        return ZoneJudgment(ABSENCE_CANDIDATE, "지정 구역에 대상 객체가 보이지 않음", dets)
    if NORMAL in statuses:
        return ZoneJudgment(NORMAL, "대상 객체가 지정 구역 안에 있음", dets)
    if BOUNDARY_WARNING in statuses:
        return ZoneJudgment(BOUNDARY_WARNING, "대상 객체가 지정 구역 경계에 걸침", dets)
    return ZoneJudgment(VIOLATION_CANDIDATE, "대상 객체가 지정 구역 밖에 있음(정위치 이탈)", dets)


def worst_status(statuses: Iterable[str]) -> str:
    """여러 판정 중 가장 심각한 상태. 비어 있으면 normal."""
    return max(statuses, key=lambda s: SEVERITY.get(s, 0), default=NORMAL)


# ---------------------------------------------------------------------------
# 연속 관측 확정 규칙
# ---------------------------------------------------------------------------

def next_consecutive_count(prev_count: int, status: str) -> int:
    """후보가 이어지면 +1, 끊기면 0."""
    return prev_count + 1 if status in CANDIDATE_STATES else 0


def is_confirmed(consecutive_count: int, confirm_count: int = 3) -> bool:
    return consecutive_count >= confirm_count


def confirm_status(status: str, consecutive_count: int, confirm_count: int = 3) -> str:
    """연속 횟수를 반영한 최종 판정. 위반 후보만 확정으로 승격한다.

    부재 후보는 확정 상태가 계약에 없으므로 absence_candidate를 유지하고,
    이벤트 처리 상태(confirmed)로만 승격한다.
    """
    if status == VIOLATION_CANDIDATE and is_confirmed(consecutive_count, confirm_count):
        return VIOLATION_CONFIRMED
    return status


def is_provisional_alarm(status: str, risk: str) -> bool:
    """고위험 구역의 미확정 위반 후보는 잠정 알람."""
    return status == VIOLATION_CANDIDATE and risk == "high"


def run_sequence(statuses: Iterable[str], confirm_count: int = 3) -> list[str]:
    """판정 시퀀스에 확정 규칙을 적용한 결과 (테스트·시뮬레이션용)."""
    count = 0
    out = []
    for s in statuses:
        count = next_consecutive_count(count, s)
        out.append(confirm_status(s, count, confirm_count))
    return out
