"""Regression tests for task 4-0 fix-round 2a: selectors.py hardening.

Discriminating cases were designed to fail on the pre-fix implementation
(large-int crashes in expect/pick/index, unbounded error echoes, direction
normalization collapse, exact-equality extreme picks, exponential DAG specs);
remaining tests pin adjacent behavior so the fixes stay narrow.

Expected index values follow the topology notes in test_selectors.py:
box faces 0,1 = ±X (600 mm^2), 2,3 = ±Y (300), 4,5 = ±Z (200), and
compound members keep listing order (member 1 = faces 0..5, member 2 = 6..11).
"""

import math
import random
import time

import pytest

import cadquery

from shincad.kernel.errors import SelectorError
from shincad.kernel.primitives import make_box, make_cylinder
from shincad.kernel.selectors import select_faces, validate_selector
from shincad.kernel.topology import list_faces


@pytest.fixture(scope="module")
def box():
    return make_box(10.0, 20.0, 30.0)


@pytest.fixture(scope="module")
def cyl():
    return make_cylinder(5.0, 20.0)


@pytest.fixture(scope="module")
def tiny_tie_faces():
    """Small box first, real box 1e-8 taller: 2e-7 mm^2 face-area gap.

    The gap sits inside the 6e-7 relative area tolerance (1e-9 * 600), so
    largest must treat faces 0/1 and 6/7 as tied and fall back to the lowest
    index. Exact-equality picking would return the first face whose value
    equals 600.0 exactly, i.e. face 6 of the second member."""
    small = make_box(10.0, 20.0, 29.99999999).translate((100.0, 0.0, 0.0))
    big = make_box(10.0, 20.0, 30.0)
    return cadquery.Compound.makeCompound([small, big])


@pytest.fixture(scope="module")
def distinct_faces():
    """Same layout as tiny_tie_faces but with a real 0.6 mm^2 area gap.

    Guards against over-merging: a real difference must never become a tie."""
    small = make_box(10.0, 20.0, 29.97)
    big = make_box(10.0, 20.0, 30.0).translate((100.0, 0.0, 0.0))
    return cadquery.Compound.makeCompound([small, big])


# ---------------------------------------------------------------------------
# 1. magnitude guards on counts / pick / index (bounded messages)
# ---------------------------------------------------------------------------


class TestMagnitudeGuards:
    def test_expect_min_huge_int_rejected_at_validation(self):
        with pytest.raises(SelectorError, match="數值過大") as info:
            validate_selector("face", {"filters": [], "expect": {"min": 10**400}})
        assert len(str(info.value)) < 200

    def test_expect_min_huge_int_rejected_at_runtime(self, box):
        with pytest.raises(SelectorError, match="數值過大"):
            select_faces(box, {"filters": [{"type": "plane"}], "expect": {"min": 10**400}})

    def test_expect_min_huge_negative_reports_too_large(self):
        with pytest.raises(SelectorError, match="數值過大") as info:
            validate_selector("face", {"filters": [], "expect": {"min": -(10**400)}})
        assert len(str(info.value)) < 200

    def test_expect_min_beyond_cap_rejected(self):
        # 10**10 is representable: pre-fix code accepted it at validation and
        # only failed later with the count-comparison message
        with pytest.raises(SelectorError, match="數值過大"):
            validate_selector("face", {"filters": [], "expect": {"min": 10**10}})

    def test_expect_min_float_negative_not_swallowed(self, box):
        # -2.0 is an integral float: pre-fix code returned int(-2.0) without
        # ever running the negativity check
        with pytest.raises(SelectorError, match="不可為負"):
            select_faces(box, {"filters": [{"type": "plane"}], "expect": {"min": -2.0}})

    def test_expect_max_float_negative_not_swallowed(self, box):
        with pytest.raises(SelectorError, match="不可為負"):
            select_faces(box, {"filters": [{"type": "plane"}], "expect": {"max": -2.0}})

    @pytest.mark.parametrize("value", [-0.0, 1.0, 2.0])
    def test_expect_integral_float_min_still_accepted(self, box, value):
        result = select_faces(box, {"filters": [{"type": "plane"}], "expect": {"min": value}})
        assert result == [0, 1, 2, 3, 4, 5]

    def test_pick_nth_huge_int_rejected_at_validation(self):
        with pytest.raises(SelectorError, match="數值過大"):
            validate_selector("face", {"filters": [], "pick": {"nth": 10**400}})

    def test_pick_nth_float_rejected(self):
        with pytest.raises(SelectorError, match="非負整數"):
            validate_selector("face", {"filters": [], "pick": {"nth": 2.0}})

    def test_pick_nth_negative_rejected(self):
        with pytest.raises(SelectorError, match="不可為負"):
            validate_selector("face", {"filters": [], "pick": {"nth": -1}})

    def test_index_huge_int_rejected_at_validation(self):
        with pytest.raises(SelectorError, match="數值過大"):
            validate_selector("face", {"filters": [{"index": [0, 10**400]}]})

    def test_index_negative_still_runtime_range_error(self, box):
        # negatives stay runtime-checked against the shape's real face count
        with pytest.raises(SelectorError, match="超出範圍"):
            select_faces(box, {"filters": [{"index": [-1]}]})

    def test_unrepresentable_huge_number_message_bounded(self):
        # 10**5000 has no float form and repr() hits CPython's int-string
        # limit; the fallback placeholder must keep the message valid
        with pytest.raises(SelectorError) as info:
            validate_selector("edge", {"filters": [{"length": {"min": 10**5000}}]})
        assert "必須是有限數值" in str(info.value)
        assert "無法顯示" in str(info.value)
        assert len(str(info.value)) < 200

    def test_pick_nth_huge_negative_rejected(self):
        with pytest.raises(SelectorError, match="數值過大") as info:
            validate_selector("face", {"filters": [], "pick": {"nth": -(10**400)}})
        assert len(str(info.value)) < 200

    def test_radius_huge_int_rejected(self):
        with pytest.raises(SelectorError, match="必須是有限數值"):
            validate_selector("face", {"filters": [{"radius": {"min": 10**400}}]})

    def test_near_dist_huge_int_rejected(self):
        with pytest.raises(SelectorError, match="必須是有限數值"):
            validate_selector("face", {"filters": [{"near": {"point": [0.0, 0.0, 0.0], "dist": 10**400}}]})

    def test_in_box_coordinate_huge_int_rejected(self):
        with pytest.raises(SelectorError, match="必須是有限數值"):
            validate_selector(
                "face",
                {"filters": [{"in_box": {"min": [10**400, 0.0, 0.0], "max": [11.0, 11.0, 11.0]}}]},
            )


# ---------------------------------------------------------------------------
# 2. string type truncation
# ---------------------------------------------------------------------------


class TestStringTypeTruncation:
    def test_huge_unknown_type_name_truncated(self):
        with pytest.raises(SelectorError, match="未知類別") as info:
            validate_selector("face", {"filters": [{"type": "p" * 10_000_000}]})
        assert len(str(info.value)) < 500


# ---------------------------------------------------------------------------
# 3. direction scaling: normalize without overflowing or collapsing
# ---------------------------------------------------------------------------


class TestDirectionScaling:
    def test_huge_scaled_vector_matches_plus_x(self, box):
        reference = select_faces(box, {"filters": [{"normal": {"dir": "+X"}}]})
        assert reference
        result = select_faces(box, {"filters": [{"normal": {"dir": [1e200, 0.0, 0.0]}}]})
        assert result == reference

    def test_tiny_scaled_vector_matches_plus_x(self, box):
        # 1e-13 sits below pre-fix 1e-12 cut-off and was rejected as a zero vector
        reference = select_faces(box, {"filters": [{"normal": {"dir": "+X"}}]})
        assert reference
        result = select_faces(box, {"filters": [{"normal": {"dir": [1e-13, 0.0, 0.0]}}]})
        assert result == reference

    def test_axis_parallel_huge_vector_no_zero_normalization(self, cyl):
        # pre-fix hypot overflow normalized [1.7e308]*3 to [0,0,0], which then
        # matched the cylinder's +Z axis; the scaled diagonal matches nothing
        with pytest.raises(SelectorError, match="為空"):
            select_faces(cyl, {"filters": [{"axis_parallel": {"dir": [1.7e308, 1.7e308, 1.7e308]}}]})

    def test_normal_huge_vector_no_zero_normalization(self, box):
        # pre-fix zero-normalized direction matched faces via atan2(0, 0)
        with pytest.raises(SelectorError, match="為空"):
            select_faces(box, {"filters": [{"normal": {"dir": [1.7e308, 1.7e308, 1.7e308]}}]})

    def test_huge_diagonal_allow_empty_matches_nothing(self, box):
        result = select_faces(
            box,
            {
                "filters": [{"normal": {"dir": [1e200, 1e200, 1e200]}}],
                "allow_empty": True,
            },
        )
        assert result == []

    @pytest.mark.parametrize("vector", [[0.0, 0.0, 0.0], [1e-310, 0.0, 0.0]])
    def test_zero_and_subnormal_direction_rejected(self, vector):
        with pytest.raises(SelectorError, match="零向量"):
            validate_selector("face", {"filters": [{"normal": {"dir": vector}}]})

    def test_near_point_huge_components_no_silent_mismatch(self, box):
        # face centers sit ~1.7e200 from a 1e200 point: math.dist stays finite,
        # so a generous 1e250 radius keeps every face (no naive all-keep/none
        # from an inf-distance), while a moderate radius keeps none
        result = select_faces(
            box, {"filters": [{"near": {"point": [1e200, 1e200, 1e200], "dist": 1e250}}]}
        )
        assert result == [0, 1, 2, 3, 4, 5]
        with pytest.raises(SelectorError, match="為空"):
            select_faces(box, {"filters": [{"near": {"point": [1e200, 0.0, 0.0], "dist": 5.0}}]})

    def test_in_box_huge_coordinates_no_silent_mismatch(self, box):
        # huge bounds only widen the kept set: a 1e200-wide box around the
        # origin corner must keep the faces near it, never silently all/none
        result = select_faces(
            box,
            {
                "filters": [
                    {
                        "in_box": {
                            "min": [-(10.0**200), -(10.0**200), -(10.0**200)],
                            "max": [10.0**200, 10.0**200, 10.0**200],
                        }
                    }
                ]
            },
        )
        assert result == [0, 1, 2, 3, 4, 5]


# ---------------------------------------------------------------------------
# 4. largest/smallest near ties
# ---------------------------------------------------------------------------


class TestLargestSmallestTies:
    def test_near_tie_largest_prefers_lowest_index(self, tiny_tie_faces):
        assert select_faces(tiny_tie_faces, {"pick": "largest"}) == [0]

    def test_distinct_areas_never_merged(self, distinct_faces):
        assert select_faces(distinct_faces, {"pick": "largest"}) == [6]

    def test_random_rotated_boxes_agree_with_listing_oracle(self):
        rng = random.Random(11)
        for _ in range(40):
            w, h, d = (rng.uniform(20.0, 40.0) for _ in range(3))
            shp = make_box(w, h, d)
            axis = (rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0))
            length = math.sqrt(sum(c * c for c in axis))
            axis = tuple(c / length for c in axis)
            shp = shp.rotate((0.0, 0.0, 0.0), axis, rng.uniform(-180.0, 180.0))
            shp = shp.translate(
                (
                    rng.uniform(-50.0, 50.0),
                    rng.uniform(-50.0, 50.0),
                    rng.uniform(-50.0, 50.0),
                )
            )
            faces = list_faces(shp)
            areas = [f.area for f in faces]
            # tolerance-aware oracle: mirrored faces can differ by float
            # rounding only, so ties within the selector's relative tolerance
            # resolve to the lowest index exactly like the implementation
            tol = 1e-9 * max(1.0, abs(max(areas)))
            largest = next(i for i, a in enumerate(areas) if a >= max(areas) - tol)
            smallest = next(i for i, a in enumerate(areas) if a <= min(areas) + tol)
            assert select_faces(shp, {"pick": "largest"}) == [largest]
            assert select_faces(shp, {"pick": "smallest"}) == [smallest]


# ---------------------------------------------------------------------------
# 5. unknown-key echo hygiene
# ---------------------------------------------------------------------------


class TestUnknownKeyEcho:
    def test_area_unknown_keys_exclude_declared_ones(self):
        with pytest.raises(SelectorError) as info:
            validate_selector("face", {"filters": [{"area": {"min": 1, "bogus": 2}}]})
        message = str(info.value)
        assert "'bogus'" in message
        assert "'min'" not in message

    def test_expect_unknown_keys_exclude_declared_ones(self):
        with pytest.raises(SelectorError) as info:
            validate_selector("face", {"filters": [], "expect": {"min": 1, "w": 2}})
        message = str(info.value)
        assert "'w'" in message
        assert "'min'" not in message

    def test_nth_out_of_range_message_without_particle(self, box):
        with pytest.raises(SelectorError, match="pick.nth=50 超出範圍") as info:
            select_faces(box, {"filters": [{"type": "plane"}], "pick": {"nth": 50}})
        assert "的 pick" not in str(info.value)


# ---------------------------------------------------------------------------
# 6. node budget against exponential shared-dict specs
# ---------------------------------------------------------------------------


def _dag(fan: int, depth: int) -> dict:
    # child dicts are shared references: construction stays linear but each
    # fan entry re-walks the same subtree, multiplying logical node visits
    spec: dict = {"filters": [{"type": "plane"}]}
    for _ in range(depth):
        spec = {"filters": [{"adjacent_to": spec} for _ in range(fan)]}
    return spec


class TestDagNodeBudget:
    def test_fan_80_depth_2_rejected_as_too_complex(self):
        start = time.perf_counter()
        with pytest.raises(SelectorError, match="過於複雜") as info:
            validate_selector("face", _dag(80, 2))
        elapsed = time.perf_counter() - start
        assert len(str(info.value)) < 200
        assert elapsed < 2.0

    def test_fan_3_depth_8_rejected_as_too_complex(self, box):
        # nesting stays within the 8-level limit while total node visits
        # explode: pre-fix code ran the spec and failed with 為空 instead
        with pytest.raises(SelectorError, match="過於複雜"):
            select_faces(box, _dag(3, 8))

    def test_deep_nesting_depth_error_precedes_budget(self):
        # structural nesting errors must not be swallowed by the node budget
        start = time.perf_counter()
        with pytest.raises(SelectorError, match="巢狀層數過深"):
            validate_selector("face", _dag(2, 9))
        assert time.perf_counter() - start < 3.0
