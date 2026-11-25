"""Missing-coverage selector tests (task 4-0 fix2b).

Seventeen gap groups around tolerance bands and message hygiene that the
main selector suites do not pin down: near/in_box relative-tolerance
frontier, extreme tie bands, angle-tolerance epsilon, side narrowing,
candidate laziness counters, index/type interplay, pick ordering under
expect, randomized oracles, plate-hole productivity and sanitizer texts.

All expected indices were checked against the live topology listings of
the fixture shapes; non-obvious ones carry comments."""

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


def _sf(shape, spec) -> list:
    return select_faces(shape, spec)


def _se(shape, spec) -> list:
    return select_edges(shape, spec)


@pytest.fixture(scope="module")
def box():
    return make_box(10.0, 20.0, 30.0)


@pytest.fixture(scope="module")
def hplate() -> cadquery.Shape:
    """10x20x5 plate with a centered through hole r=3 (7 faces / 15 edges)."""
    return cut(make_box(10.0, 20.0, 5.0), make_cylinder(3.0, 10.0, center=(5.0, 10.0, -2.0)))


@pytest.fixture(scope="module")
def lshape() -> cadquery.Shape:
    """L bracket 10x10x5 base plus 4x10x10 wall at the origin corner.

    Faces: 0 -X, 1 wall top +Z(40), 2 wall step +X(50, x=4), 3 base top +Z(60),
    4 +X(50, x=10), 5 +Y, 6 -Z, 7 -Y."""
    return fuse(make_box(10.0, 10.0, 5.0), make_box(4.0, 10.0, 10.0))


@pytest.fixture(scope="module")
def micro_tie() -> cadquery.Shape:
    """Two stacked cubes; the second is displaced by 1e-7 in y and sits 100 above.

    Face y-centers: f2 (small -Y) = 0.0 and f8 (big -Y) = 9.999999999999998e-08,
    so the default 1e-6 extreme tolerance merges both into one tie band while
    tol=1e-12 keeps only f2."""
    small = make_box(10.0, 10.0, 10.0)
    big = make_box(10.0, 10.0, 10.0).translate((0.0, 1e-7, 100.0))
    return cadquery.Compound.makeCompound([small, big])


@pytest.fixture(scope="module")
def boss() -> cadquery.Shape:
    """10-mm cube with a 0.4x2x2 boss on +X: 11 faces.

    Face x-centers: f0 0.0, f1..f4 5.0, f5 (cube +X) 10.0, f6..f9 (boss walls)
    10.2, f10 (boss top) 10.4."""
    return fuse(make_box(10.0, 10.0, 10.0), make_box(0.4, 2.0, 2.0).translate((10.0, 4.0, 4.0)))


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


# ---------------------------------------------------------------------------
# G1. near: relative tolerance holds exact-boundary candidates
# ---------------------------------------------------------------------------


class TestNearRelativeTolerance:
    def test_request_a_hair_below_exact_distance(self, box):
        # f2 center (5,0,15) is exactly 0.5 from the point; a request lower by
        # 5e-10 still holds through the _REL_TOL slack (threshold 0.5000000005)
        spec = {"filters": [{"near": {"point": [5.0, 0.0, 15.5], "dist": 0.4999999995}}]}
        assert _sf(box, spec) == [2]
        assert _sf(box, {**spec, "allow_empty": True}) == [2]

    def test_merge_band_stays_below_next_plain_distance(self, box):
        # distances from (0,10,15): f0 0.0, f1 10.0, f2/f3 11.18...
        # threshold = 9.9999995 + 1e-9 * 9.9999995 = 9.99999951 < 10.0: only f0
        assert _sf(box, {"filters": [{"near": {"point": [0.0, 10.0, 15.0], "dist": 9.9999995}}]}) == [0]


# ---------------------------------------------------------------------------
# G2. in_box: per-axis relative slack bands
# ---------------------------------------------------------------------------


class TestInBoxToleranceBands:
    def test_min_just_under_center_planes(self, box):
        # center x=0.0 vs min 1e-9: boundary 1e-9 - 1e-9*max(1,1e-9) = 0.0, kept
        spec = {"filters": [{"in_box": {"min": [1e-9, 1e-9, 1e-9], "max": [10.0, 20.0, 30.0]}}]}
        assert _sf(box, spec) == [0, 1, 2, 3, 4, 5]

    def test_min_smaller_than_bound_uses_absolute_floor(self, box):
        # min 5e-10: slack = 1e-9 * max(1.0, 5e-10) = 1e-9 swallows the whole gap
        spec = {"filters": [{"in_box": {"min": [5e-10, 5e-10, 5e-10], "max": [10.0, 20.0, 30.0]}}]}
        assert _sf(box, spec) == [0, 1, 2, 3, 4, 5]

    def test_max_just_below_center_kept_by_relative_slack(self, box):
        # f5 z=30.0 vs max 30-1.5e-8: slack 1e-9*30 = 3e-8 keeps it
        spec = {"filters": [{"in_box": {"min": [0.0, 0.0, 0.0], "max": [10.0, 20.0, 30.0 - 1.5e-8]}}]}
        assert _sf(box, spec) == [0, 1, 2, 3, 4, 5]


# ---------------------------------------------------------------------------
# G3. extreme: tie bands at and beyond the default tolerance
# ---------------------------------------------------------------------------


class TestExtremeTieBands:
    def test_micro_tie_merges_under_default_tolerance(self, micro_tie):
        # y-centers 0.0 (f2) and 9.999999999999998e-08 (f8): 1e-7 gap < 1e-6
        assert _sf(micro_tie, {"filters": [{"extreme": {"axis": "y", "end": "min"}}]}) == [2, 8]

    def test_micro_tie_splits_under_pinch_tolerance(self, micro_tie):
        spec = {"filters": [{"extreme": {"axis": "y", "end": "min", "tol": 1e-12}}]}
        assert _sf(micro_tie, spec) == [2]

    def test_micro_tie_zero_tolerance_same_winner(self, micro_tie):
        spec = {"filters": [{"extreme": {"axis": "y", "end": "min", "tol": 0.0}}]}
        assert _sf(micro_tie, spec) == [2]

    def test_boss_default_picks_only_top(self, boss):
        assert _sf(boss, {"filters": [{"extreme": {"axis": "x", "end": "max"}}]}) == [10]

    def test_boss_wide_tolerance_takes_all_far_faces(self, boss):
        # bound 10.4 - 1.0 = 9.4 reaches the cube +X face (10.0) and boss walls
        spec = {"filters": [{"extreme": {"axis": "x", "end": "max", "tol": 1.0}}]}
        assert _sf(boss, spec) == [5, 6, 7, 8, 9, 10]


# ---------------------------------------------------------------------------
# G4/G10. side: narrowing plays with earlier filters and negation
# ---------------------------------------------------------------------------


class TestSideFilterNarrowing:
    def test_in_box_then_side_right(self, lshape):
        in_box = {"in_box": {"min": [-1.0, -1.0, -1.0], "max": [9.0, 21.0, 31.0]}}
        assert _sf(lshape, {"filters": [in_box], "allow_empty": True}) == [0, 1, 2, 3, 5, 6, 7]
        # 4 (+X at x=10) is gone; only the wall step face 2 faces +X (x=4)
        assert _sf(lshape, {"filters": [in_box, {"side": "right"}], "allow_empty": True}) == [2]
        assert _sf(lshape, {"filters": [in_box, {"side": "right"}]}) == [2]

    def test_not_side_bottom_and_index_narrow(self, lshape):
        assert _sf(lshape, {"filters": [{"not": {"side": "bottom"}}]}) == [0, 1, 2, 3, 4, 5, 7]
        assert _sf(lshape, {"filters": [{"index": [1]}, {"not": {"side": "bottom"}}]}) == [1]


# ---------------------------------------------------------------------------
# G5/G6. angle tolerance: epsilon band around zero
# ---------------------------------------------------------------------------


class TestAngleToleranceEpsilon:
    def test_rotated_face_exact_direction_within_epsilon(self, box):
        rotated = box.rotate((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 90.0)
        # f1 (originally +X) now faces +Y with a ~6e-15 deg float residue that
        # only the epsilon absorbs; angle_tol=0 must not reject it
        assert _sf(rotated, {"filters": [{"normal": {"dir": "+Y", "angle_tol": 0}}]}) == [1]

    def test_tilt_above_tol_band_rejected(self, box):
        rotated = box.rotate((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 8e-4)
        spec = {"filters": [{"normal": {"dir": "+X", "angle_tol": 5e-4}}], "allow_empty": True}
        assert _sf(rotated, spec) == []


class TestSideDirectionAngleTolerance:
    def test_rot3_side_front_finds_nothing(self, box):
        rotated = box.rotate((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 3.0)
        spec = {"filters": [{"side": "front"}], "allow_empty": True}
        assert _sf(rotated, spec) == []
        with pytest.raises(SelectorError, match="經第 1 個篩選器（side）"):
            _sf(rotated, {"filters": [{"side": "front"}]})

    def test_rot5_edges_direction_vertical_and_z_empty(self, box):
        rotated = box.rotate((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 5.0)
        assert _se(rotated, {"filters": [{"direction": {"dir": "+Z"}}], "allow_empty": True}) == []
        assert _se(rotated, {"filters": [{"direction": {"dir": "vertical"}}], "allow_empty": True}) == []


# ---------------------------------------------------------------------------
# G7. laziness: topology listings materialize exactly once per run
# ---------------------------------------------------------------------------


class TestCandidateLaziness:
    @staticmethod
    def _patch_counters(monkeypatch, face_calls, edge_calls):
        real_faces = selectors_module.list_faces
        real_edges = selectors_module.list_edges

        def counting_faces(shape):
            face_calls.append(1)
            return real_faces(shape)

        def counting_edges(shape):
            edge_calls.append(1)
            return real_edges(shape)

        monkeypatch.setattr(selectors_module, "list_faces", counting_faces)
        monkeypatch.setattr(selectors_module, "list_edges", counting_edges)

    def test_edge_spec_lists_faces_and_edges_once(self, monkeypatch, hplate):
        face_calls: list[int] = []
        edge_calls: list[int] = []
        self._patch_counters(monkeypatch, face_calls, edge_calls)
        spec = {
            "filters": [
                {"index": [9]},
                {"on_face": {"filters": [{"type": "cylinder"}]}},
                {"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"type": "cylinder"}]}]},
            ]
        }
        assert _se(hplate, spec) == [9]
        assert len(face_calls) == 1
        assert len(edge_calls) == 1

    def test_face_only_spec_never_touches_edges(self, monkeypatch, box):
        face_calls: list[int] = []
        edge_calls: list[int] = []
        self._patch_counters(monkeypatch, face_calls, edge_calls)
        assert _sf(box, {"filters": [{"extreme": {"axis": "x", "end": "max"}}]}) == [1]
        assert len(face_calls) == 1
        assert len(edge_calls) == 0

    def test_faces_property_reused_across_index_filters(self, monkeypatch, box):
        face_calls: list[int] = []
        edge_calls: list[int] = []
        self._patch_counters(monkeypatch, face_calls, edge_calls)
        spec = {"filters": [{"index": [0]}, {"index": [1]}], "allow_empty": True}
        assert _sf(box, spec) == []
        assert len(face_calls) == 1
        assert len(edge_calls) == 0


# ---------------------------------------------------------------------------
# G8. index interplay with other filters (edges included)
# ---------------------------------------------------------------------------


class TestEdgeIndexInterplay:
    def test_type_then_index_cross_cancel(self, hplate):
        # e9 is the top hole circle: requiring line cancels it
        spec = {"filters": [{"type": "line"}, {"index": [9]}], "allow_empty": True}
        assert _se(hplate, spec) == []

    def test_face_side_then_dead_index_reports_second_stage(self, hplate):
        spec = {"filters": [{"side": "top"}, {"index": [0]}]}
        with pytest.raises(SelectorError, match="經第 2 個篩選器（index）"):
            _sf(hplate, spec)

    def test_edge_index_pick(self, hplate):
        assert _se(hplate, {"filters": [{"index": [12]}]}) == [12]

    def test_edge_index_negative_out_of_range(self, hplate):
        with pytest.raises(SelectorError, match=r"編號 \[-1\] 超出範圍 \[0, 14\]"):
            _se(hplate, {"filters": [{"index": [-1]}]})

    def test_edge_index_bool_rejected(self, hplate):
        with pytest.raises(SelectorError, match="內含非整數：True"):
            _se(hplate, {"filters": [{"index": [True]}]})

    def test_edge_index_empty_rejected(self, hplate):
        with pytest.raises(SelectorError, match="必須是非空整數 list"):
            _se(hplate, {"filters": [{"index": []}]})


# ---------------------------------------------------------------------------
# G9. type list behaves as a union
# ---------------------------------------------------------------------------


class TestTypeListUnion:
    def test_faces_plane_or_cylinder(self, hplate):
        assert _sf(hplate, {"filters": [{"type": ["plane", "cylinder"]}]}) == [0, 1, 2, 3, 4, 5, 6]

    def test_edges_line_or_circle(self, hplate):
        assert _se(hplate, {"filters": [{"type": ["line", "circle"]}]}) == list(range(15))


# ---------------------------------------------------------------------------
# G11. pick order and expect-after-pick
# ---------------------------------------------------------------------------


class TestPickOrderAndExpect:
    def test_first_and_last(self, box):
        base = {"filters": [{"type": "plane"}]}
        assert _sf(box, {**base, "pick": "first"}) == [0]
        assert _sf(box, {**base, "pick": "last"}) == [5]

    def test_expect_min_checked_after_pick(self, box):
        spec = {"filters": [{"type": "plane"}], "pick": "first", "expect": {"min": 2}}
        with pytest.raises(SelectorError, match="期望至少選到 2 個結果，實際為 1 個"):
            _sf(box, spec)


# ---------------------------------------------------------------------------
# G12. randomized shape oracle (largest / smallest / extreme x)
# ---------------------------------------------------------------------------


class TestFaceOracleRandomShapes:
    def test_largest_smallest_and_extreme_x_oracle(self):
        rng = random.Random(21)
        for _ in range(50):
            w, h, d = (rng.uniform(20.0, 40.0) for _ in range(3))
            shp = make_box(w, h, d)
            axis = (rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0))
            length = math.sqrt(sum(c * c for c in axis))
            axis = tuple(c / length for c in axis)
            shp = shp.rotate((0.0, 0.0, 0.0), axis, rng.uniform(-180.0, 180.0))
            shp = shp.translate(
                (rng.uniform(-50.0, 50.0), rng.uniform(-50.0, 50.0), rng.uniform(-50.0, 50.0))
            )
            faces = list_faces(shp)
            areas = [f.area for f in faces]
            # tolerance-aware oracle: mirrored faces may differ by float rounding
            tol = 1e-9 * max(1.0, abs(max(areas)))
            largest = next(i for i, a in enumerate(areas) if a >= max(areas) - tol)
            smallest = next(i for i, a in enumerate(areas) if a <= min(areas) + tol)
            assert select_faces(shp, {"pick": "largest"}) == [largest]
            assert select_faces(shp, {"pick": "smallest"}) == [smallest]
            xbest = max(f.center[0] for f in faces)
            band = sorted(f.index for f in faces if f.center[0] >= xbest - 1e-6)
            assert select_faces(shp, {"filters": [{"extreme": {"axis": "x", "end": "max"}}]}) == band


# ---------------------------------------------------------------------------
# G13. in_box inverted bounds contract and copy determinism
# ---------------------------------------------------------------------------


class TestInBoxMinMaxAndCopyDeterminism:
    def test_inverted_bounds_allow_empty_returns_nothing(self, box):
        # documented contract: min > max is not rejected, it selects nothing
        spec = {"filters": [{"in_box": {"min": [6.0, 0.0, 0.0], "max": [4.0, 20.0, 30.0]}}]}
        assert _sf(box, {**spec, "allow_empty": True}) == []

    def test_inverted_bounds_raise_without_allow_empty(self, box):
        spec = {"filters": [{"in_box": {"min": [6.0, 0.0, 0.0], "max": [4.0, 20.0, 30.0]}}]}
        with pytest.raises(SelectorError, match="選取結果為空：經第 1 個篩選器（in_box）"):
            _sf(box, spec)

    def test_translated_copy_behaves_identically(self, box):
        shifted = box.translate((0.0, 0.0, 0.0))
        assert _sf(shifted, {"filters": [{"side": "top"}]}) == [5]
        assert _sf(shifted, {"filters": [{"side": "top"}]}) == _sf(box, {"filters": [{"side": "top"}]})


# ---------------------------------------------------------------------------
# G14. plate-with-holes productivity and same-selection guard
# ---------------------------------------------------------------------------


class TestPlate14Productivity:
    def test_between_top_and_cylinder_counts_hole_circles(self, plate14):
        # one shared circle edge between each hole wall and the top annulus
        # (14x14 holes = 196 edges)
        spec = {
            "filters": [
                {"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"type": "cylinder"}]}]}
            ]
        }
        start = time.perf_counter()
        result = _se(plate14, spec)
        elapsed = time.perf_counter() - start
        assert len(result) == 196
        assert elapsed < 0.5

    def test_between_same_selection_is_empty(self, hplate):
        spec = {
            "filters": [
                {"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"side": "top"}]}]}
            ],
            "allow_empty": True,
        }
        assert _se(hplate, spec) == []


# ---------------------------------------------------------------------------
# G15. message hygiene: placeholders, key order, truncation
# ---------------------------------------------------------------------------


class TestMessageHygiene:
    def test_unrepresentable_value_gets_placeholder(self):
        evil = type("Evil", (), {"__repr__": lambda self: (_ for _ in ()).throw(RuntimeError("boom"))})()
        with pytest.raises(SelectorError, match="內含非整數：<無法顯示>"):
            validate_selector("edge", {"filters": [{"index": [evil]}]})

    def test_unknown_keys_rendered_sorted(self):
        with pytest.raises(SelectorError, match="'aa'、'zz'"):
            validate_selector("face", {"filters": [], "expect": {"min": 1, "aa": 3, "zz": 2}})

    def test_huge_value_truncated(self):
        with pytest.raises(SelectorError) as info:
            validate_selector("face", {"filters": [{"type": "q" * 10000}]})
        message = str(info.value)
        assert "未知類別" in message
        assert len(message) < 500


# ---------------------------------------------------------------------------
# G16. angle_tol orientation bounds (0~90 inclusive)
# ---------------------------------------------------------------------------


class TestAngleTolOrientationBounds:
    def test_bool_tol_not_a_number(self):
        with pytest.raises(SelectorError, match="必須是有限數值"):
            validate_selector("face", {"filters": [{"normal": {"dir": "+Z", "angle_tol": True}}]})

    def test_rejects_outside_zero_to_ninety(self):
        with pytest.raises(SelectorError, match="0~90"):
            validate_selector("face", {"filters": [{"normal": {"dir": "+Z", "angle_tol": -0.5}}]})
        with pytest.raises(SelectorError, match="0~90"):
            validate_selector("face", {"filters": [{"normal": {"dir": "+Z", "angle_tol": 90.5}}]})

    def test_ninety_is_inclusive_and_evaluates(self, box):
        validate_selector("face", {"filters": [{"normal": {"dir": "+Z", "angle_tol": 90.0}}]})
        validate_selector("edge", {"filters": [{"direction": {"dir": "+Z", "angle_tol": 90.0}}]})
        # only the 180-degree opposite face is excluded
        assert _sf(box, {"filters": [{"normal": {"dir": "+Z", "angle_tol": 90.0}}]}) == [0, 1, 2, 3, 5]


# ---------------------------------------------------------------------------
# G17. expect min/max ordering validation
# ---------------------------------------------------------------------------


class TestExpectMinMaxOrderValidation:
    def test_min_greater_than_max_rejected(self):
        with pytest.raises(SelectorError, match="min（3）不可大於 max（1）"):
            validate_selector("face", {"filters": [], "expect": {"min": 3, "max": 1}})
