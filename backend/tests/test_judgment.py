import pytest

from app import judgment as J

SQUARE = [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]
SLANTED = [[0.1, 0.5], [0.5, 0.3], [0.9, 0.5], [0.5, 0.9]]  # 마름모


# --- 접지점 ---------------------------------------------------------------

def test_ground_point_is_bottom_center():
    assert J.ground_point((0.1, 0.2, 0.3, 0.6)) == pytest.approx((0.2, 0.6))


def test_ground_point_uses_lower_edge_even_if_swapped():
    assert J.ground_point((0.1, 0.6, 0.3, 0.2)) == pytest.approx((0.2, 0.6))


# --- 폴리곤 포함 / 경계 ------------------------------------------------------

@pytest.mark.parametrize("pt,expected", [
    ((0.5, 0.5), True),
    ((0.1, 0.5), False),
    ((0.9, 0.9), False),
    ((0.2, 0.5), True),   # 변 위 → 포함
    ((0.8, 0.8), True),   # 꼭짓점 → 포함
])
def test_point_in_square(pt, expected):
    assert J.point_in_polygon(pt, SQUARE) is expected


def test_point_in_non_axis_aligned_polygon():
    assert J.point_in_polygon((0.5, 0.5), SLANTED)
    assert not J.point_in_polygon((0.15, 0.35), SLANTED)


def test_distance_to_boundary():
    assert J.distance_to_boundary((0.5, 0.5), SQUARE) == pytest.approx(0.3)
    assert J.distance_to_boundary((0.5, 0.85), SQUARE) == pytest.approx(0.05)


def test_locate_near_boundary_inside_and_outside():
    inside = J.locate((0.5, 0.79), SQUARE, margin=0.02)
    outside = J.locate((0.5, 0.81), SQUARE, margin=0.02)
    far = J.locate((0.5, 0.5), SQUARE, margin=0.02)
    assert inside.inside and inside.near_boundary
    assert not outside.inside and outside.near_boundary
    assert far.inside and not far.near_boundary


def test_polygon_needs_three_points():
    with pytest.raises(ValueError):
        J.point_in_polygon((0.5, 0.5), [[0, 0], [1, 1]])


# --- KEEP_OUT -----------------------------------------------------------------

def test_keep_out_violation_candidate_when_ground_point_inside():
    # 박스 하단 중심 (0.5, 0.6) → 구역 안
    r = J.judge_zone(J.KEEP_OUT, SQUARE, [(0.4, 0.3, 0.6, 0.6)])
    assert r.status == J.VIOLATION_CANDIDATE
    assert r.is_candidate


def test_keep_out_uses_ground_point_not_box_overlap():
    # 박스 윗부분은 구역과 겹치지만 접지점(0.5, 0.9)은 밖 → 정상
    r = J.judge_zone(J.KEEP_OUT, SQUARE, [(0.4, 0.5, 0.6, 0.9)])
    assert r.status == J.NORMAL


def test_keep_out_boundary_warning_within_margin():
    r = J.judge_zone(J.KEEP_OUT, SQUARE, [(0.4, 0.5, 0.6, 0.81)], margin=0.02)
    assert r.status == J.BOUNDARY_WARNING


def test_keep_out_no_detection_is_normal():
    assert J.judge_zone(J.KEEP_OUT, SQUARE, []).status == J.NORMAL


def test_keep_out_violation_outranks_boundary():
    r = J.judge_zone(J.KEEP_OUT, SQUARE, [(0.4, 0.5, 0.6, 0.81), (0.4, 0.3, 0.6, 0.6)])
    assert r.status == J.VIOLATION_CANDIDATE
    assert [d.status for d in r.detections] == [J.BOUNDARY_WARNING, J.VIOLATION_CANDIDATE]


# --- KEEP_IN / 부재 ----------------------------------------------------------

def test_keep_in_absence_candidate_when_target_missing():
    r = J.judge_zone(J.KEEP_IN, SQUARE, [])
    assert r.status == J.ABSENCE_CANDIDATE
    assert r.is_candidate


def test_keep_in_normal_when_inside():
    assert J.judge_zone(J.KEEP_IN, SQUARE, [(0.4, 0.3, 0.6, 0.6)]).status == J.NORMAL


def test_keep_in_out_of_place_is_violation_candidate():
    r = J.judge_zone(J.KEEP_IN, SQUARE, [(0.85, 0.85, 0.95, 0.95)])
    assert r.status == J.VIOLATION_CANDIDATE


def test_keep_in_one_inside_is_enough():
    r = J.judge_zone(J.KEEP_IN, SQUARE, [(0.85, 0.85, 0.95, 0.95), (0.4, 0.3, 0.6, 0.6)])
    assert r.status == J.NORMAL


def test_keep_in_boundary_warning():
    r = J.judge_zone(J.KEEP_IN, SQUARE, [(0.4, 0.5, 0.6, 0.79)], margin=0.02)
    assert r.status == J.BOUNDARY_WARNING


def test_unknown_rule_rejected():
    with pytest.raises(ValueError):
        J.judge_zone("SOMETIMES", SQUARE, [])


# --- 연속 확정 규칙 ------------------------------------------------------------

def test_three_consecutive_candidates_confirm():
    seq = [J.VIOLATION_CANDIDATE] * 3
    assert J.run_sequence(seq) == [J.VIOLATION_CANDIDATE, J.VIOLATION_CANDIDATE, J.VIOLATION_CONFIRMED]


def test_break_in_sequence_resets_count():
    seq = [J.VIOLATION_CANDIDATE, J.VIOLATION_CANDIDATE, J.NORMAL,
           J.VIOLATION_CANDIDATE, J.VIOLATION_CANDIDATE, J.VIOLATION_CANDIDATE]
    out = J.run_sequence(seq)
    assert J.VIOLATION_CONFIRMED not in out[:5]
    assert out[5] == J.VIOLATION_CONFIRMED


def test_boundary_warning_breaks_sequence():
    seq = [J.VIOLATION_CANDIDATE, J.VIOLATION_CANDIDATE, J.BOUNDARY_WARNING, J.VIOLATION_CANDIDATE]
    assert J.VIOLATION_CONFIRMED not in J.run_sequence(seq)


def test_confirm_count_is_configurable():
    assert J.run_sequence([J.VIOLATION_CANDIDATE] * 2, confirm_count=2)[-1] == J.VIOLATION_CONFIRMED


def test_absence_is_not_promoted_to_violation_confirmed():
    out = J.run_sequence([J.ABSENCE_CANDIDATE] * 4)
    assert out == [J.ABSENCE_CANDIDATE] * 4
    assert J.next_consecutive_count(2, J.ABSENCE_CANDIDATE) == 3


def test_provisional_only_for_high_risk_candidates():
    assert J.is_provisional_alarm(J.VIOLATION_CANDIDATE, "high")
    assert not J.is_provisional_alarm(J.VIOLATION_CANDIDATE, "medium")
    assert not J.is_provisional_alarm(J.BOUNDARY_WARNING, "high")


def test_worst_status():
    assert J.worst_status([J.NORMAL, J.BOUNDARY_WARNING, J.VIOLATION_CANDIDATE]) == J.VIOLATION_CANDIDATE
    assert J.worst_status([]) == J.NORMAL
