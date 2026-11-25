"""Supplementary selector tests (task 4-0 fix1): chained/edge filters,
extreme ties, tiny tilts, self-referential direction, rotation tables,
validation message edge cases, laziness and large-shape performance.

Every expected index was re-probed against the current implementation
(build/probe_fix1_more2.py) and topological listings."""

import math
import random
import time

import pytest

import cadquery

from shincad.kernel.booleans import cut, fuse
from shincad.kernel.errors import SelectorError
from shincad.kernel.primitives import make_box, make_cylinder
from shincad.kernel.selectors import select_edges, select_faces, validate_selector
from shincad.kernel.topology import list_edges, list_faces

import shincad.kernel.selectors as selectors_module


def _to_shape(result) -> cadquery.Shape:
    return result if isinstance(result, cadquery.Shape) else result.val()


@pytest.fixture(scope="module")
def box():
    return make_box(10.0, 20.0, 30.0)


@pytest.fixture(scope="module")
def unit_box():
    return make_box(10.0, 10.0, 10.0)


@pytest.fixture(scope="module")
def lshape() -> cadquery.Shape:
    """Same L bracket as test_selectors.py: 10x10x5 base + 4x10x10 wall."""
    return fuse(make_box(10.0, 10.0, 5.0), make_box(4.0, 10.0, 10.0))


@pytest.fixture(scope="module")
def tie_compound():
    """Two stacked boxes differing by 1.5 micron in height (extreme tie)."""
    b1 = make_box(10.0, 10.0, 5.0)
    b2 = make_box(10.0, 10.0, 5.0015)
    return cadquery.Compound.makeCompound([b2, b1])


@pytest.fixture(scope="module")
def plate14():
    """100x100x10 plate with a 14x14 grid of h2 holes (202 faces / 600 edges)."""
    pts = [(x * 7.0 - 45.5, y * 7.0 - 45.5) for x in range(14) for y in range(14)]
    return (
        cadquery.Workplane("XY")
        .box(100.0, 100.0, 10.0)
        .faces(">Z")
        .workplane()
        .pushPoints(pts)
        .hole(2.0)
        .val()
    )


def _sf(shape, spec) -> list:
    return select_faces(shape, spec)


def _se(shape, spec) -> list:
    return select_edges(shape, spec)


def _deep_adjacent(depth: int) -> dict:
    spec = {"filters": [{"type": "plane"}]}
    for _ in range(depth):
        spec = {"filters": [{"adjacent_to": {"filters": [spec]}}]}
    return spec


# ---------------------------------------------------------------------------
# 1. chained / negated extreme filters
# ---------------------------------------------------------------------------


class TestFaceExtremeChained:
    def test_not_index_then_extreme_z_max(self, lshape):
        # excluding wall top face 1 lets face 2 (z=7.5) win the max-z contest
        assert _sf(lshape, {"filters": [{"not": {"index": [1]}}, {"extreme": {"axis": "z", "end": "max"}}]}) == [2]

    def test_single_not_extreme(self, lshape):
        assert _sf(lshape, {"filters": [{"not": {"extreme": {"axis": "z", "end": "max"}}}]}) == [0, 2, 3, 4, 5, 6, 7]


class TestExtremeTieTolerance:
    def test_default_tolerance_picks_single_winner(self, tie_compound):
        # faces differ by 0.0015 -> above the 1e-6 tolerance: one winner
        assert _sf(tie_compound, {"filters": [{"extreme": {"axis": "z", "end": "max"}}]}) == [5]

    def test_large_tolerance_treats_as_tie(self, tie_compound):
        assert _sf(tie_compound, {"filters": [{"extreme": {"axis": "z", "end": "max", "tol": 0.01}}]}) == [5, 11]


# ---------------------------------------------------------------------------
# 2. tiny rotation: normal / direction must use atan2-based angle
# ---------------------------------------------------------------------------


class TestNormalTinyTilt:
    def test_acos_would_reject_atol_zero(self):
        theta = math.degrees(1.3e-8)  # acos(1 - 1.7e-16) clamps to 0, atan2 does not
        rotated = make_box(10.0, 20.0, 30.0).rotate((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), theta)
        assert _sf(rotated, {"filters": [{"normal": {"dir": "+Z", "angle_tol": 0}}]}) == [5]


class TestEdgeDirectionSelfRef:
    def test_own_direction_atol_zero_always_matches(self):
        rng = random.Random(99)
        for _ in range(50):
            ax = (rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1))
            length = math.sqrt(sum(c * c for c in ax))
            ax = tuple(c / length for c in ax)
            angle = rng.uniform(5.0, 175.0)
            rot = make_cylinder(5.0, 20.0).rotate((0.0, 0.0, 0.0), ax, angle)
            seam = list_edges(rot)[1]
            result = _se(rot, {"filters": [{"direction": {"dir": list(seam.direction), "angle_tol": 0}}]})
            assert 1 in result


class TestDirectionNormalization:
    def test_scaled_direction_vector(self, box):
        assert _sf(box, {"filters": [{"normal": {"dir": [0.0, 0.0, 5.0]}}]}) == [5]
        # verticals [0,2,4,6] are the 30-long edges
        assert _se(box, {"filters": [{"direction": {"dir": [0, 0, 5]}}]}) == [0, 2, 4, 6]


class TestEdgeVerticalTolerance:
    def test_tilted_five_degrees(self, unit_box):
        rotated = unit_box.rotate((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 5.0)
        with pytest.raises(SelectorError, match="為空"):
            _se(rotated, {"filters": [{"direction": {"dir": "vertical"}}]})
        result = _se(rotated, {"filters": [{"direction": {"dir": "vertical", "angle_tol": 6}}]})
        assert result == [0, 2, 4, 6]


# ---------------------------------------------------------------------------
# 3. edge near / on_face saturation / between symmetric
# ---------------------------------------------------------------------------


class TestEdgeNear:
    def test_near_top_center(self, box):
        # e9/e10 lie on z=30 x-direction lines at y=0/20: both within 6 of the top center
        assert _se(box, {"filters": [{"near": {"point": [5.0, 10.0, 30.0], "dist": 6.0}}]}) == [1, 5]
        with pytest.raises(SelectorError, match="為空"):
            _se(box, {"filters": [{"near": {"point": [5.0, 10.0, 30.0], "dist": 4.0}}]})


class TestEdgeOnFaceAllSides:
    def test_every_face_selection_saturates_edges(self, box):
        spec = {"filters": [{"on_face": {"filters": [{"side": "top"}]}}]}
        results = [_se(box, {"filters": [{"on_face": {"filters": [{"side": s}]}}]}) for s in ("top", "bottom", "front", "back", "left", "right")]
        # each face carries 4 edges; the six selections together cover all 12
        assert all(len(r) == 4 for r in results)
        assert set().union(*[set(r) for r in results]) == set(range(12))


class TestEdgeBetweenSymmetric:
    def test_between_top_hole_both_orders(self, box):
        spec_a = {"filters": [{"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"side": "right"}]}]}]}
        spec_b = {"filters": [{"between_faces": [{"filters": [{"side": "right"}]}, {"filters": [{"side": "top"}]}]}]}
        assert _se(box, spec_a) == _se(box, spec_b)


# ---------------------------------------------------------------------------
# 4. side filter under rotations (atan2 mapping table)
# ---------------------------------------------------------------------------


class TestFaceSideRotations:
    _TABLE = {
        (1.0, 0.0, 0.0, 90.0): {"top": [3], "bottom": [2], "front": [5], "back": [4], "left": [0], "right": [1]},
        (-1.0, 0.0, 0.0, -90.0): {"top": [3], "bottom": [2], "front": [5], "back": [4], "left": [0], "right": [1]},
        (0.0, 1.0, 0.0, 90.0): {"top": [0], "bottom": [1], "front": [2], "back": [3], "left": [4], "right": [5]},
        (0.0, -1.0, 0.0, -90.0): {"top": [0], "bottom": [1], "front": [2], "back": [3], "left": [4], "right": [5]},
    }

    def test_rotated_side_map(self, unit_box):
        for axis, table in self._TABLE.items():
            rotated = unit_box.rotate((0.0, 0.0, 0.0), axis[:3], axis[3])
            for side, expected in table.items():
                assert _sf(rotated, {"filters": [{"side": side}]}) == expected, (axis, side)


# ---------------------------------------------------------------------------
# 5. validation extras: non-finite numbers, bool coercion, nesting overflow
# ---------------------------------------------------------------------------


class TestNonFiniteNumbers:
    def test_nan_inf_direction_rejected(self, box):
        with pytest.raises(SelectorError, match="必須是有限數值"):
            _sf(box, {"filters": [{"normal": {"dir": [float("nan"), 0.0, 0.0]}}]})
        with pytest.raises(SelectorError, match="必須是有限數值"):
            _sf(box, {"filters": [{"normal": {"dir": [float("inf"), 0.0, 0.0]}}]})

    def test_huge_overflow_number_rejected(self, box):
        with pytest.raises(SelectorError, match="必須是有限數值"):
            _sf(box, {"filters": [{"area": {"min": 10**400}}]})
        with pytest.raises(SelectorError, match="必須是有限數值"):
            validate_selector("face", {"filters": [{"area": {"min": 10**400}}]})

    def test_max_finite_float_accepted(self):
        validate_selector("face", {"filters": [{"area": {"min": 1e308}}]})

    def test_bool_is_not_number_for_range_min(self):
        with pytest.raises(SelectorError, match="必須是有限數值"):
            validate_selector("edge", {"filters": [{"length": {"min": True}}]})


class TestExpectEdgeCases:
    def test_float_min_accepted(self, box):
        assert _sf(box, {"filters": [{"side": "top"}], "expect": {"min": 1.0}}) == [5]
        with pytest.raises(SelectorError, match="至少.*2"):
            _sf(box, {"filters": [{"side": "top"}], "expect": {"min": 2.0}})

    def test_negative_zero_min_accepted(self, box):
        assert _sf(box, {"filters": [], "expect": {"min": -0.0}}) == [0, 1, 2, 3, 4, 5]
        with pytest.raises(SelectorError, match="至多.*5"):
            _sf(box, {"filters": [{"type": "plane"}], "expect": {"max": 5.0}})

    def test_number_overflow_message_is_bounded(self):
        with pytest.raises(SelectorError) as info:
            validate_selector("face", {"filters": [{"area": {"min": 10**400}}]})
        assert len(str(info.value)) < 200


class TestDeepNestingOverflow:
    def test_five_thousand_not_levels_message_bounded(self, box):
        deep = {"type": "plane"}
        for _ in range(5000):
            deep = {"not": deep}
        with pytest.raises(SelectorError, match="巢狀層數過深") as info:
            _sf(box, {"filters": [deep]})
        assert len(str(info.value)) < 200

    def test_five_thousand_invalid_levels_still_dashboard_error(self):
        deep = {"filters": [{"when": "now"}]}
        for _ in range(5000):
            deep = {"filters": [{"not": {"filters": [deep]}}]}
        with pytest.raises(SelectorError, match="未知的篩選器") as info:
            validate_selector("face", deep)
        assert len(str(info.value)) < 200

    def test_mixed_unknown_top_keys_echoed(self):
        with pytest.raises(SelectorError, match="when"):
            validate_selector("face", {"filters": [], "when": "now", 5: "x"})


# ---------------------------------------------------------------------------
# 6. context laziness: faces-only specs never materialize edge listings
# ---------------------------------------------------------------------------


class TestContextLaziness:
    def test_multi_face_filter_lists_faces_once(self, monkeypatch, box):
        face_calls = []
        edge_calls = []

        def counting_faces(shape):
            face_calls.append(1)
            return list_faces(shape)

        def counting_edges(shape):
            edge_calls.append(1)
            return list_edges(shape)

        monkeypatch.setattr(selectors_module, "list_faces", counting_faces)
        monkeypatch.setattr(selectors_module, "list_edges", counting_edges)

        assert _sf(box, {"filters": [{"type": "plane"}, {"side": "top"}]}) == [5]
        assert len(face_calls) == 1
        assert len(edge_calls) == 0


# ---------------------------------------------------------------------------
# 7. large plate performance (202 faces / 600 edges)
# ---------------------------------------------------------------------------


class TestPlate14Performance:
    def test_face_count_matches_expectation(self, plate14):
        assert len(list_faces(plate14)) == 202
        assert len(list_edges(plate14)) == 600

    def test_side_top(self, plate14):
        start = time.perf_counter()
        result = _sf(plate14, {"filters": [{"side": "top"}]})
        elapsed = time.perf_counter() - start
        assert result == [2]
        assert elapsed < 1.5

    def test_adjacent_to_cylinder(self, plate14):
        start = time.perf_counter()
        result = _sf(plate14, {"filters": [{"side": "top"}, {"adjacent_to": {"filters": [{"type": "cylinder"}]}}]})
        elapsed = time.perf_counter() - start
        assert result == [2]
        assert elapsed < 1.5


# ---------------------------------------------------------------------------
# 8. validation extras previously untested: dict pick variants
# ---------------------------------------------------------------------------


class TestValidateExtras:
    @pytest.mark.parametrize(
        ("spec", "match"),
        [
            ({"filters": [{"near": {"point": [0.0, 0.0], "dist": 5.0}}]}, "point"),
            ({"filters": [{"index": ["1"]}]}, "非整數"),
            ({"filters": [{"adjacent_to": {"filters": [{"type": "plane"}]}}]}, None),
        ],
    )
    def test_misc_validation(self, spec, match):
        if match is None:
            validate_selector("face", spec)
        else:
            with pytest.raises(SelectorError, match=match):
                validate_selector("face", spec)
