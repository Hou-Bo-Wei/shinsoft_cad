"""Tests for JSON-serializable semantic face/edge selectors (task 4-0).

All expected index values were probed against the actual topology listings of
the fixture shapes and are commented where non-obvious."""

import math
import time

import pytest

import cadquery

from shincad.kernel.booleans import cut, fuse
from shincad.kernel.errors import SelectorError
from shincad.kernel.primitives import make_box, make_cylinder, make_sphere
from shincad.kernel.selectors import select_edges, select_faces, validate_selector
from shincad.kernel.topology import list_edges, list_faces

import shincad.kernel.selectors as selectors_module


def _to_shape(result) -> cadquery.Shape:
    return result if isinstance(result, cadquery.Shape) else result.val()


@pytest.fixture(scope="module")
def box():
    return make_box(10.0, 20.0, 30.0)


@pytest.fixture(scope="module")
def cyl():
    return make_cylinder(5.0, 20.0)


@pytest.fixture(scope="module")
def sphere():
    return make_sphere(4.0)


@pytest.fixture(scope="module")
def cone():
    return cadquery.Solid.makeCone(6.0, 3.0, 10.0)


@pytest.fixture(scope="module")
def torus():
    return cadquery.Solid.makeTorus(6.0, 2.0)


@pytest.fixture(scope="module")
def hplate() -> cadquery.Shape:
    """10x20x5 plate with a centered through hole r=3.

    Faces: 0 -X(100), 1 -Y(50), 2 +Z annulus(171.73), 3 +Y(50),
    4 -Z annulus(171.73), 5 +X(100), 6 hole wall (cylinder r=3, axis +Z).
    Edges: 0..8 outer lines, 9/13 hole circles (top/bottom), 10..14 lines.
    Verified centers/lengths: e0..e3 at x=0, e4..e8 at y=0/z=5/x=10 loops,
    e14 is the hole seam line (faces=(6,))."""
    return cut(make_box(10.0, 20.0, 5.0), make_cylinder(3.0, 10.0, center=(5.0, 10.0, -2.0)))


@pytest.fixture(scope="module")
def lshape() -> cadquery.Shape:
    """L bracket 10x10x5 base plus 4x10x10 wall at the origin corner.

    Faces: 0 -X(100), 1 wall top +Z(40), 2 wall step +X(50), 3 base top +Z(60),
    4 +X(50), 5 +Y(70), 6 -Z(100), 7 -Y(70)."""
    return fuse(make_box(10.0, 10.0, 5.0), make_box(4.0, 10.0, 10.0))


@pytest.fixture(scope="module")
def dome():
    return _to_shape(
        cadquery.Workplane("XZ")
        .moveTo(0.0, 0.0)
        .lineTo(5.0, 0.0)
        .threePointArc((7.5, 3.0), (10.0, 0.0))
        .close()
        .revolve(360.0, (0, 0), (0, 1))
    )


@pytest.fixture(scope="module")
def chamfered():
    """12x8x10 box with all four >Z edges chamfered by 2.

    10 faces: 0 -X(64), 1 -Y(96), 2 slant(-X+Z, 16.97), 3 -Z(96), 4 +Y(96),
    5 +X(64), 6 slant(-Y+Z, 28.28), 7 top +Z(32), 8 slant(+Y+Z, 28.28),
    9 slant(+X+Z, 16.97)."""
    base = cadquery.Workplane("XY").box(12.0, 8.0, 10.0).val()
    return base.chamfer(2.0, None, base.edges(">Z"))


def _sf(shape, spec) -> list:
    return select_faces(shape, spec)


def _se(shape, spec) -> list:
    return select_edges(shape, spec)


# ---------------------------------------------------------------------------
# 1. face: type / normal / axis_parallel
# ---------------------------------------------------------------------------


class TestFaceTypeFilter:
    def test_box_all_planes(self, box):
        assert _sf(box, {"filters": [{"type": "plane"}]}) == [0, 1, 2, 3, 4, 5]

    def test_box_no_cylinder_allow_empty(self, box):
        assert _sf(box, {"filters": [{"type": "cylinder"}], "allow_empty": True}) == []

    def test_box_no_cylinder_raises_by_default(self, box):
        with pytest.raises(SelectorError, match="選取結果為空：經第 1 個篩選器（type）"):
            _sf(box, {"filters": [{"type": "cylinder"}]})

    def test_type_list_union(self, box):
        assert _sf(box, {"filters": [{"type": ["plane", "cylinder"]}]}) == [0, 1, 2, 3, 4, 5]

    def test_cylindrical_wall(self, cyl):
        assert _sf(cyl, {"filters": [{"type": "cylinder"}]}) == [0]

    def test_sphere_single_face(self, sphere):
        assert _sf(sphere, {"filters": [{"type": "sphere"}]}) == [0]

    def test_torus_single_face(self, torus):
        assert _sf(torus, {"filters": [{"type": "torus"}]}) == [0]

    def test_dome_torus_and_bottom_plane(self, dome):
        # dome: torus face 0 from the revolved arc + flat bottom plane face 1
        assert _sf(dome, {"filters": [{"type": "torus"}]}) == [0]
        assert _sf(dome, {"filters": [{"type": "plane"}]}) == [1]

    def test_unknown_type_rejected(self, box):
        with pytest.raises(SelectorError, match="未知類別"):
            _sf(box, {"filters": [{"type": "hyperbolic"}]})


class TestFaceNormalFilter:
    def test_each_signed_face(self, box):
        assert _sf(box, {"filters": [{"normal": {"dir": "+Z"}}]}) == [5]
        assert _sf(box, {"filters": [{"normal": {"dir": "-Z"}}]}) == [4]
        assert _sf(box, {"filters": [{"normal": {"dir": "-X"}}]}) == [0]
        assert _sf(box, {"filters": [{"normal": {"dir": [1, 0, 0]}}]}) == [1]
        assert _sf(box, {"filters": [{"normal": {"dir": "+Y", "angle_tol": 0}}]}) == [3]

    def test_opposite_normal_never_matched(self, box):
        assert _sf(box, {"filters": [{"normal": {"dir": "+X", "angle_tol": 30}}]}) == [1]
        assert _sf(box, {"filters": [{"normal": {"dir": "+X", "angle_tol": 89}}]}) == [1]
        assert 0 not in _sf(box, {"filters": [{"normal": {"dir": "+X", "angle_tol": 89}}]})

    def test_plane_normal_tolerance(self, box):
        assert _sf(box, {"filters": [{"normal": {"dir": "+X", "angle_tol": 0}}]}) == [1]
        # tol 90 folds in every plane except the two -X/+X... actually all except none:
        # every face normal is <= 90 deg from +X? No: -X face is exactly 180 -> excluded
        result = _sf(box, {"filters": [{"normal": {"dir": "+X", "angle_tol": 90}}]})
        assert result == [1, 2, 3, 4, 5]

    def test_hole_wall_has_no_normal(self, hplate):
        assert _sf(hplate, {"filters": [{"normal": {"dir": "+Z"}}]}) == [2]
        assert _sf(hplate, {"filters": [{"normal": {"dir": "-Z"}}]}) == [4]
        assert 6 not in _sf(hplate, {"filters": [{"normal": {"dir": "+Y"}}]})

    def test_zero_vector_rejected(self, box):
        with pytest.raises(SelectorError, match="零向量"):
            _sf(box, {"filters": [{"normal": {"dir": [0, 0, 0]}}]})


class TestFaceAxisParallelFilter:
    def test_cylindrical_wall_axis(self, cyl):
        assert _sf(cyl, {"filters": [{"axis_parallel": {"dir": "+Z"}}]}) == [0]

    def test_sign_insensitive(self, cyl):
        assert _sf(cyl, {"filters": [{"axis_parallel": {"dir": "-Z"}}]}) == [0]
        with pytest.raises(SelectorError, match="為空"):
            _sf(cyl, {"filters": [{"axis_parallel": {"dir": "+X", "angle_tol": 5}}]})

    def test_planes_and_sphere_have_no_axis(self, hplate, sphere):
        assert _sf(hplate, {"filters": [{"axis_parallel": {"dir": "+Z"}}]}) == [6]
        assert _sf(sphere, {"filters": [{"axis_parallel": {"dir": "+Z"}}], "allow_empty": True}) == []

    def test_cone_axis(self, cone):
        assert _sf(cone, {"filters": [{"axis_parallel": {"dir": "+Z"}}]}) == [0]

    def test_rotated_cylinder_axis_follows(self):
        rotated = make_cylinder(5.0, 20.0).rotate((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 90.0)
        assert _sf(rotated, {"filters": [{"axis_parallel": {"dir": "+Y"}}]}) == [0]
        assert (
            _sf(rotated, {"filters": [{"axis_parallel": {"dir": "+Z", "angle_tol": 10}}], "allow_empty": True})
            == []
        )


# ---------------------------------------------------------------------------
# 2. face: range filters
# ---------------------------------------------------------------------------


class TestFaceRangeFilters:
    def test_area_min_max(self, box):
        # box 10x20x30: +-Z faces 200, +-Y 300, +-X 600
        assert _sf(box, {"filters": [{"area": {"min": 150}}]}) == [0, 1, 2, 3, 4, 5]
        assert _sf(box, {"filters": [{"area": {"max": 250}}]}) == [4, 5]
        assert _sf(box, {"filters": [{"area": {"min": 250, "max": 350}}]}) == [2, 3]
        assert _sf(box, {"filters": [{"area": {"min": 600}}]}) == [0, 1]

    def test_area_exact_boundary_inclusive(self, box):
        assert _sf(box, {"filters": [{"area": {"min": 200, "max": 200}}]}) == [4, 5]

    def test_area_no_match(self, box):
        assert _sf(box, {"filters": [{"area": {"min": 1000}}], "allow_empty": True}) == []
        with pytest.raises(SelectorError, match="為空"):
            _sf(box, {"filters": [{"area": {"min": 1000}}]})

    def test_radius_on_cylindrical_wall(self, cyl):
        assert _sf(cyl, {"filters": [{"radius": {"min": 4, "max": 6}}]}) == [0]

    def test_radius_skips_planes_and_picks_hole(self, hplate):
        assert _sf(hplate, {"filters": [{"radius": {"min": 2, "max": 4}}]}) == [6]

    def test_radius_none_faces_excluded(self, box):
        assert _sf(box, {"filters": [{"radius": {"min": 0}}], "allow_empty": True}) == []

    def test_cone_face_reports_base_radius(self, cone):
        assert _sf(cone, {"filters": [{"radius": {"min": 5.5, "max": 6.5}}]}) == [0]
        # planes on the cone caps have no radius
        assert _sf(cone, {"filters": [{"radius": {"min": 2.5, "max": 3.5}}], "allow_empty": True}) == []


# ---------------------------------------------------------------------------
# 3. face: extreme / side
# ---------------------------------------------------------------------------


class TestFaceExtremeFilter:
    def test_extreme_by_center(self, box):
        assert _sf(box, {"filters": [{"extreme": {"axis": "z", "end": "max"}}]}) == [5]
        assert _sf(box, {"filters": [{"extreme": {"axis": "z", "end": "min"}}]}) == [4]
        assert _sf(box, {"filters": [{"extreme": {"axis": "x", "end": "min"}}]}) == [0]
        assert _sf(box, {"filters": [{"extreme": {"axis": "x", "end": "max"}}]}) == [1]

    def test_extreme_tol_widens_tie_band(self, box):
        assert _sf(box, {"filters": [{"extreme": {"axis": "x", "end": "max", "tol": 0.001}}]}) == [1]
        # face centers z=0 and z=30; tol >= 30 includes both
        assert _sf(box, {"filters": [{"extreme": {"axis": "z", "end": "max", "tol": 31}}]}) == [0, 1, 2, 3, 4, 5]

    def test_extreme_single_top_on_lshape(self, lshape):
        # only face 1 (wall top) reaches z=10
        assert _sf(lshape, {"filters": [{"extreme": {"axis": "z", "end": "max"}}]}) == [1]

    def test_extreme_on_edges(self, hplate):
        # edge centers at z=5: e1, e8 (top Y lines) + e6, e7 (top X lines) + e9 (top circle)
        assert _se(hplate, {"filters": [{"extreme": {"axis": "z", "end": "max", "tol": 0.001}}]}) == [1, 6, 7, 8, 9]
        # edge centers at z=0: e3, e12 (bottom Y lines) + e4, e10 (bottom X lines) + e13 (bottom circle)
        assert _se(hplate, {"filters": [{"extreme": {"axis": "z", "end": "min", "tol": 0.001}}]}) == [3, 4, 10, 12, 13]

    def test_extreme_bad_params(self, box):
        with pytest.raises(SelectorError, match="extreme.axis"):
            _sf(box, {"filters": [{"extreme": {"axis": "w", "end": "max"}}]})
        with pytest.raises(SelectorError, match="extreme.end"):
            _sf(box, {"filters": [{"extreme": {"axis": "z", "end": "sideways"}}]})

    def test_extreme_negative_tol_rejected(self, box):
        with pytest.raises(SelectorError, match="不可為負"):
            _sf(box, {"filters": [{"extreme": {"axis": "z", "end": "max", "tol": -1}}]})


class TestFaceSideFilter:
    def test_all_sides_of_box(self, box):
        expected = {
            "top": [5],
            "bottom": [4],
            "front": [2],
            "back": [3],
            "left": [0],
            "right": [1],
        }
        for side, want in expected.items():
            assert _sf(box, {"filters": [{"side": side}]}) == want, side

    def test_side_projection_picks_outermost(self, lshape):
        # two +Z planes: faces 1 (z=10) and 3 (z=5); outermost wins
        assert sorted(_sf(lshape, {"filters": [{"normal": {"dir": "+Z"}}]})) == [1, 3]
        assert _sf(lshape, {"filters": [{"side": "top"}]}) == [1]
        # two +X planes: face 2 (x=4) and face 4 (x=10); outermost is 4
        assert _sf(lshape, {"filters": [{"side": "right"}]}) == [4]

    def test_side_on_hplate(self, hplate):
        assert _sf(hplate, {"filters": [{"side": "front"}]}) == [1]
        assert _sf(hplate, {"filters": [{"side": "right"}]}) == [5]

    def test_side_without_planes(self, sphere):
        with pytest.raises(SelectorError, match="為空"):
            _sf(sphere, {"filters": [{"side": "top"}]})
        assert _sf(sphere, {"filters": [{"side": "top"}], "allow_empty": True}) == []

    def test_cyl_and_cone_caps(self, cyl, cone):
        assert _sf(cyl, {"filters": [{"side": "top"}]}) == [1]
        assert _sf(cyl, {"filters": [{"side": "bottom"}]}) == [2]
        assert _sf(cone, {"filters": [{"side": "top"}]}) == [1]
        assert _sf(cone, {"filters": [{"side": "bottom"}]}) == [2]

    def test_dome_bottom_is_only_plane(self, dome):
        assert _sf(dome, {"filters": [{"side": "bottom"}]}) == [1]
        assert _sf(dome, {"filters": [{"side": "top"}], "allow_empty": True}) == []

    def test_invalid_side_name(self, box):
        with pytest.raises(SelectorError, match="side 必須是"):
            _sf(box, {"filters": [{"side": "up"}]})

    def test_side_translation_invariance(self):
        shifted = make_box(10.0, 10.0, 10.0).translate((7.0, -3.0, 2.5))
        assert _sf(shifted, {"filters": [{"side": "front"}]}) == [2]
        assert _sf(shifted, {"filters": [{"side": "top"}]}) == [5]
        assert _sf(shifted, {"filters": [{"side": "right"}]}) == [1]

    def test_side_rotation_invariance_indices(self):
        rotated = make_box(10.0, 10.0, 10.0).rotate((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 90.0)
        expected = {
            "top": [5],
            "bottom": [4],
            "front": [0],
            "back": [1],
            "left": [3],
            "right": [2],
        }
        for side, want in expected.items():
            assert _sf(rotated, {"filters": [{"side": side}]}) == want, side
        # f2 is the +X-facing face after the 90-degree rotation
        assert _sf(rotated, {"filters": [{"normal": {"dir": "+X"}}]}) == [2]


# ---------------------------------------------------------------------------
# 4. face: near / in_box / index
# ---------------------------------------------------------------------------


class TestFaceNearInBoxIndex:
    def test_near_point(self, box):
        # point on face 5's plane at its center -> distance 0
        assert _sf(box, {"filters": [{"near": {"point": [5.0, 10.0, 30.0], "dist": 1.0}}]}) == [5]
        # nearest face center from the origin corner is f4 (5,10,0) at 11.18
        assert _sf(box, {"filters": [{"near": {"point": [0.0, 0.0, 0.0], "dist": 12.0}}]}) == [4]

    def test_near_boundary_inclusive(self, box):
        # distances from (0,10,15)=f0 center: f1/f2/f3 at 10, f4/f5 at 15.81
        assert _sf(box, {"filters": [{"near": {"point": [0.0, 10.0, 15.0], "dist": 5.0}}]}) == [0]
        assert _sf(box, {"filters": [{"near": {"point": [0.0, 10.0, 15.0], "dist": 14.9}}]}) == [0, 1, 2, 3]
        assert _sf(box, {"filters": [{"near": {"point": [0.0, 10.0, 15.0], "dist": 15.9}}]}) == [0, 1, 2, 3, 4, 5]

    def test_in_box_boundary_inclusive(self, box):
        # f4 center (5,10,0), f5 center (5,10,30); upper z=10 has rel-tol 1e-9*10
        assert _sf(box, {"filters": [{"in_box": {"min": [-1.0, -1.0, -1.0], "max": [11.0, 11.0, 10.0]}}]}) == [4]
        assert _sf(box, {"filters": [{"in_box": {"min": [-1.0, -1.0, -1.0], "max": [11.0, 11.0, 30.0]}}]}) == [0, 1, 2, 4, 5]

    def test_near_bad_params(self, box):
        with pytest.raises(SelectorError, match="point"):
            _sf(box, {"filters": [{"near": {"point": [0.0, 10.0], "dist": 5.0}}]})
        with pytest.raises(SelectorError, match="dist"):
            _sf(box, {"filters": [{"near": {"point": [0, 2, 3], "dist": -1}}]})

    def test_in_box(self, box):
        # face centers: f4 (5,10,0) and f5 (5,10,30) are inside x>0
        assert _sf(box, {"filters": [{"in_box": {"min": [-1, -1, -1], "max": [0.0, 21.0, 31.0]}}]}) == [0]
        assert _sf(box, {"filters": [{"in_box": {"min": [0, 0, 29], "max": [10, 20, 31]}}]}) == [5]
        # only f4's center (5,10,0) fits inside x<=11
        assert _sf(box, {"filters": [{"in_box": {"min": [-1, -1, -1], "max": [11, 11, 11]}}]}) == [4]
        assert _sf(box, {"filters": [{"in_box": {"min": [-1, -1, -1], "max": [11, 21, 31]}}]}) == [0, 1, 2, 3, 4, 5]

    def test_in_box_requires_both_bounds(self, box):
        with pytest.raises(SelectorError, match="min 與 max"):
            _sf(box, {"filters": [{"in_box": {"min": [0, 0, 0]}}]})

    def test_index_select_and_narrow(self, box):
        assert _sf(box, {"filters": [{"index": [2]}]}) == [2]
        assert _sf(box, {"filters": [{"index": [0, 4, 5]}]}) == [0, 4, 5]
        assert _sf(box, {"filters": [{"type": "plane"}, {"index": [4, 5]}]}) == [4, 5]

    def test_index_out_of_range(self, box):
        with pytest.raises(SelectorError, match="超出範圍"):
            _sf(box, {"filters": [{"index": [99]}]})
        with pytest.raises(SelectorError, match="超出範圍"):
            _sf(box, {"filters": [{"index": [-1]}]})


# ---------------------------------------------------------------------------
# 5. face: adjacent_to / not
# ---------------------------------------------------------------------------


class TestFaceAdjacentTo:
    def test_all_planes_adjacent_to_front(self, box):
        # front (2) shares edges with 0, 1, 4, 5 (not its opposite face 3)
        assert _sf(box, {"filters": [{"adjacent_to": {"filters": [{"side": "front"}]}}]}) == [0, 1, 4, 5]

    def test_adjacent_to_excludes_the_target(self, box):
        result = _sf(
            box,
            {
                "filters": [{"side": "front"}, {"adjacent_to": {"filters": [{"side": "front"}]}}],
                "allow_empty": True,
            },
        )
        assert result == []

    def test_hplate_top_adjacent_hole_wall(self, hplate):
        spec = {"filters": [{"side": "top"}, {"adjacent_to": {"filters": [{"type": "cylinder"}]}}]}
        assert _sf(hplate, spec) == [2]

    def test_adjacent_to_in_lshape(self, lshape):
        # neighbours of base top face 3 (edges e9..e12) -> faces 2, 4, 5, 7
        assert _sf(lshape, {"filters": [{"adjacent_to": {"filters": [{"index": [3]}]}}]}) == [2, 4, 5, 7]
        # neighbours of wall top face 1 -> 0, 2, 5, 7
        assert _sf(lshape, {"filters": [{"adjacent_to": {"filters": [{"side": "top"}]}}]}) == [0, 2, 5, 7]

    def test_nested_adjacent_to(self, box):
        spec = {"filters": [{"adjacent_to": {"filters": [{"adjacent_to": {"filters": [{"side": "front"}]}}]}}]}
        # neighbours of {0,1,4,5} minus those faces themselves -> 2, 3
        assert _sf(box, spec) == [2, 3]

    def test_chamfer_slants_adjacent_to_top(self, chamfered):
        assert _sf(chamfered, {"filters": [{"side": "top"}]}) == [7]
        assert _sf(chamfered, {"filters": [{"adjacent_to": {"filters": [{"side": "top"}]}}]}) == [2, 6, 8, 9]

    def test_adjacent_to_inner_allow_empty(self, box):
        # inner selector silently returns [] -> outer adjacent_to has nothing to anchor on
        spec = {"filters": [{"adjacent_to": {"filters": [{"type": "cylinder"}], "allow_empty": True}}]}
        with pytest.raises(SelectorError, match="為空"):
            _sf(box, spec)
        # with allow_empty at the top level the overall empty result is tolerated
        spec_top = {
            "filters": [{"adjacent_to": {"filters": [{"type": "cylinder"}], "allow_empty": True}}],
            "allow_empty": True,
        }
        assert _sf(box, spec_top) == []


class TestFaceNotFilter:
    def test_not_removes_filterset(self, box):
        assert _sf(box, {"filters": [{"type": "plane"}, {"not": {"side": "bottom"}}]}) == [0, 1, 2, 3, 5]

    def test_not_with_type(self, hplate):
        assert _sf(hplate, {"filters": [{"not": {"type": "cylinder"}}]}) == [0, 1, 2, 3, 4, 5]

    def test_not_of_index(self, box):
        assert _sf(box, {"filters": [{"type": "plane"}, {"not": {"index": [0, 1]}}]}) == [2, 3, 4, 5]

    def test_not_matching_nothing_keeps_all(self, box):
        assert _sf(box, {"filters": [{"not": {"type": "sphere"}}]}) == [0, 1, 2, 3, 4, 5]

    def test_not_requires_single_filter(self, box):
        with pytest.raises(SelectorError, match="一個鍵"):
            _sf(box, {"filters": [{"not": {"index": [0], "side": "top"}}]})


# ---------------------------------------------------------------------------
# 6. edge: type / direction / length / radius
# ---------------------------------------------------------------------------


class TestEdgeTypeAndDirection:
    def test_plate_lines_and_circles(self, hplate):
        assert _se(hplate, {"filters": [{"type": "line"}]}) == [0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 14]
        assert _se(hplate, {"filters": [{"type": "circle"}]}) == [9, 13]

    def test_lines_only_box(self, box):
        assert _se(box, {"filters": [{"type": "line"}]}) == list(range(12))

    def test_direction_vertical(self, hplate):
        assert _se(hplate, {"filters": [{"direction": {"dir": "vertical"}}]}) == [0, 2, 5, 11, 14]
        assert _se(hplate, {"filters": [{"direction": {"dir": [0, 0, 1]}}]}) == [0, 2, 5, 11, 14]

    def test_direction_horizontal(self, hplate):
        result = _se(hplate, {"filters": [{"direction": {"dir": "horizontal"}}]})
        assert sorted(result) == [1, 3, 4, 6, 7, 8, 10, 12]
        assert set(result).isdisjoint({0, 2, 5, 11, 14})
        assert set(result).isdisjoint({9, 13})

    def test_direction_matches_both_signs(self, box, hplate):
        assert _se(box, {"filters": [{"direction": {"dir": "+X"}}]}) == [8, 9, 10, 11]
        assert _se(box, {"filters": [{"direction": {"dir": "-X"}}]}) == [8, 9, 10, 11]
        # hplate: e1/e8 +Y, e3/e12 -Y all parallel to Y
        assert _se(hplate, {"filters": [{"direction": {"dir": [0, 1, 0]}}]}) == [1, 3, 8, 12]
        assert _se(hplate, {"filters": [{"direction": {"dir": [0, 1, 0], "angle_tol": 10}}]}) == [1, 3, 8, 12]
        assert _se(hplate, {"filters": [{"direction": {"dir": "+X"}}]}) == [4, 6, 7, 10]

    def test_direction_zero_tol_strict(self, box):
        assert _se(box, {"filters": [{"direction": {"dir": [0, 0, 1], "angle_tol": 0}}]}) == [0, 2, 4, 6]
        assert _se(box, {"filters": [{"direction": {"dir": "+Z"}}]}) == [0, 2, 4, 6]

    def test_direction_circles_have_none(self, cyl):
        # cylinder: 2 circle edges + 1 seam line
        assert _se(cyl, {"filters": [{"type": "circle"}]}) == [0, 2]
        assert _se(cyl, {"filters": [{"type": "line"}, {"direction": {"dir": "vertical"}}]}) == [1]

    def test_direction_bad_string(self, box):
        with pytest.raises(SelectorError, match="±X"):
            _se(box, {"filters": [{"direction": {"dir": "diagonal"}}]})


class TestEdgeRangeFilters:
    def test_length_bands_on_hplate(self, hplate):
        # lengths: verticals 5 (e0,2,5,11,14), Y lines 20 (e1,3,8,12),
        # X lines 10 (e4,6,7,10), circles 2*pi*3 (e9,13)
        assert _se(hplate, {"filters": [{"length": {"min": 15}}]}) == [1, 3, 8, 9, 12, 13]
        assert _se(hplate, {"filters": [{"length": {"max": 6}}]}) == [0, 2, 5, 11, 14]
        assert _se(hplate, {"filters": [{"length": {"min": 9, "max": 11}}]}) == [4, 6, 7, 10]
        assert _se(hplate, {"filters": [{"length": {"min": 19, "max": 21}}]}) == [1, 3, 8, 12]

    def test_length_circles_exact(self, hplate):
        circumference = 2.0 * math.pi * 3.0
        spec = {
            "filters": [{"type": "circle"}, {"length": {"min": circumference, "max": circumference}}],
        }
        assert _se(hplate, spec) == [9, 13]

    def test_length_from_box_table(self, box):
        assert _se(box, {"filters": [{"length": {"min": 25}}]}) == [0, 2, 4, 6]
        assert _se(box, {"filters": [{"length": {"min": 15, "max": 25}}]}) == [1, 3, 5, 7]
        assert _se(box, {"filters": [{"length": {"max": 15}}]}) == [8, 9, 10, 11]

    def test_radius_only_circles(self, hplate, box):
        assert _se(hplate, {"filters": [{"radius": {"min": 2, "max": 4}}]}) == [9, 13]
        assert _se(box, {"filters": [{"radius": {"min": 0}}], "allow_empty": True}) == []

    def test_cone_edges(self, cone):
        # e0 top circle r=3, e1 slope seam line, e2 bottom circle r=6
        assert _se(cone, {"filters": [{"type": "line"}]}) == [1]
        assert _se(cone, {"filters": [{"type": "circle"}, {"radius": {"min": 2.9, "max": 3.1}}]}) == [0]
        assert _se(cone, {"filters": [{"type": "circle"}, {"radius": {"min": 5.9, "max": 6.1}}]}) == [2]

    def test_torus_edge_circles(self, torus):
        circles = _se(torus, {"filters": [{"type": "circle"}]})
        assert circles == [0, 1]
        assert _se(torus, {"filters": [{"type": "circle"}, {"radius": {"min": 7.5, "max": 8.5}}]}) == [0]
        assert _se(torus, {"filters": [{"type": "circle"}, {"radius": {"min": 1.5, "max": 2.5}}]}) == [1]

    def test_sphere_seam_edge(self, sphere):
        # sphere seam edge: circle, r=4, length 4*pi, direction None
        assert _se(sphere, {"filters": [{"type": "circle"}]}) == [0]
        assert _se(sphere, {"filters": [{"direction": {"dir": "vertical"}}], "allow_empty": True}) == []
        assert _se(sphere, {"filters": [{"length": {"min": 25}}], "allow_empty": True}) == []


# ---------------------------------------------------------------------------
# 7. edge: on_face / between_faces
# ---------------------------------------------------------------------------


class TestEdgeOnFace:
    def test_on_face_hole_wall(self, hplate):
        spec = {"filters": [{"on_face": {"filters": [{"type": "cylinder"}]}}]}
        assert _se(hplate, spec) == [9, 13, 14]

    def test_on_face_top(self, hplate):
        # face 2 edges: e1 (x=0 y-line), e6, e7 (y=0/20 x-lines), e8 (x=10 y-line), e9 circle
        assert _se(hplate, {"filters": [{"on_face": {"filters": [{"side": "top"}]}}]}) == [1, 6, 7, 8, 9]

    def test_on_face_left_of_box(self, box):
        assert _se(box, {"filters": [{"on_face": {"filters": [{"index": [0]}]}}]}) == [0, 1, 2, 3]

    def test_on_face_front_of_box(self, box):
        assert _se(box, {"filters": [{"on_face": {"filters": [{"side": "front"}]}}]}) == [0, 4, 8, 9]

    def test_on_face_caps_of_cylinder(self, cyl):
        assert _se(cyl, {"filters": [{"on_face": {"filters": [{"side": "top"}]}}]}) == [0]
        assert _se(cyl, {"filters": [{"on_face": {"filters": [{"side": "bottom"}]}}]}) == [2]

    def test_on_face_cone_slope(self, cone):
        # every cone edge touches the sloped cone face 0
        assert _se(cone, {"filters": [{"on_face": {"filters": [{"type": "cone"}]}}]}) == [0, 1, 2]

    def test_on_face_lshape(self, lshape):
        assert _se(lshape, {"filters": [{"on_face": {"filters": [{"side": "top"}]}}]}) == [3, 4, 5, 6]
        assert _se(lshape, {"filters": [{"on_face": {"filters": [{"index": [3]}]}}]}) == [9, 10, 11, 12]


class TestEdgeBetweenFaces:
    def test_between_top_bottom_hplate_is_empty(self, hplate):
        spec = {
            "filters": [
                {"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"side": "bottom"}]}]},
            ],
            "allow_empty": True,
        }
        assert _se(hplate, spec) == []

    def test_between_top_and_hole(self, hplate):
        spec = {
            "filters": [
                {"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"type": "cylinder"}]}]},
            ],
        }
        assert _se(hplate, spec) == [9]

    def test_between_same_family_empty(self, hplate):
        spec = {
            "filters": [
                {"between_faces": [{"filters": [{"type": "cylinder"}]}, {"filters": [{"type": "cylinder"}]}]},
            ],
            "allow_empty": True,
        }
        # the seam edge e14 belongs to the hole wall alone; requiring two distinct
        # faces from the same filter result yields nothing (wall A vs wall B)
        assert _se(hplate, spec) == []

    def test_between_front_right_box(self, box):
        # only e4 (the vertical corner line at x=10? no: c=(10,0,15)) joins faces 1 and 2
        spec = {
            "filters": [
                {"between_faces": [{"filters": [{"side": "front"}]}, {"filters": [{"side": "right"}]}]},
            ],
        }
        result = _se(box, spec)
        assert result == [4]
        edges = list_edges(box)
        direct = {
            e.index for e in edges if {1, 2}.issubset(set(e.face_indices))
        }
        assert set(result) == direct

    def test_between_caps_of_cylinder_empty(self, cyl):
        spec = {
            "filters": [
                {"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"side": "bottom"}]}]},
            ],
            "allow_empty": True,
        }
        assert _se(cyl, spec) == []

    def test_between_top_and_wall_of_cylinder(self, cyl):
        spec = {
            "filters": [
                {"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"type": "cylinder"}]}]},
            ],
        }
        assert _se(cyl, spec) == [0]

    def test_between_extreme_combo_hplate(self, hplate):
        # e14 is the only line edge on the hole wall (circles excluded by type);
        # with it removed the filterset is empty -> needs top-level allow_empty
        spec = {
            "filters": [
                {"type": "line"},
                {"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"type": "cylinder"}]}]},
            ],
            "allow_empty": True,
        }
        assert _se(hplate, spec) == []


# ---------------------------------------------------------------------------
# 8. pick modes
# ---------------------------------------------------------------------------


class TestPickModes:
    def test_default_all_sorted(self, box):
        assert _sf(box, {"filters": [{"type": "plane"}]}) == [0, 1, 2, 3, 4, 5]

    def test_pick_first_and_last(self, box):
        assert _sf(box, {"filters": [{"type": "plane"}], "pick": "first"}) == [0]
        assert _sf(box, {"filters": [{"type": "plane"}], "pick": "last"}) == [5]

    def test_pick_largest_face_tie_lowest_index(self, box):
        # faces 0 and 1 both 600 mm^2 -> lowest index wins
        assert _sf(box, {"filters": [{"type": "plane"}], "pick": "largest"}) == [0]

    def test_pick_smallest_face_tie_lowest_index(self, box):
        assert _sf(box, {"filters": [{"type": "plane"}], "pick": "smallest"}) == [4]

    def test_pick_smallest_lshape(self, lshape):
        assert _sf(lshape, {"filters": [{"type": "plane"}], "pick": "smallest"}) == [1]
        assert _sf(lshape, {"filters": [{"type": "plane"}], "pick": "largest"}) == [0]

    def test_pick_nth(self, box):
        assert _sf(box, {"filters": [{"type": "plane"}], "pick": {"nth": 0}}) == [0]
        assert _sf(box, {"filters": [{"type": "plane"}], "pick": {"nth": 3}}) == [3]

    def test_pick_nth_out_of_range(self, box):
        with pytest.raises(SelectorError, match="pick.nth=6 超出範圍"):
            _sf(box, {"filters": [{"type": "plane"}], "pick": {"nth": 6}})

    def test_pick_largest_edge_by_length(self, hplate):
        assert _se(hplate, {"filters": [{"type": "line"}], "pick": "largest"}) == [1]
        assert _se(hplate, {"filters": [{"length": {"min": 19.9}}], "pick": "largest"}) == [1]

    def test_pick_largest_circle_edge(self, cyl):
        # both circles are 2*pi*5 -> tie broken by lowest index
        assert _se(cyl, {"filters": [{"type": "circle"}], "pick": "largest"}) == [0]
        assert _se(cyl, {"filters": [{"type": "line"}], "pick": "smallest"}) == [1]

    def test_pick_smallest_box_edge(self, box):
        assert _se(box, {"filters": [{"type": "line"}], "pick": "smallest"}) == [8]
        assert _se(box, {"filters": [{"type": "line"}], "pick": "largest"}) == [0]

    def test_pick_on_empty_raises(self, box):
        with pytest.raises(SelectorError, match="為空"):
            _sf(box, {"filters": [{"type": "cylinder"}], "pick": "first"})


# ---------------------------------------------------------------------------
# 9. expect / allow_empty
# ---------------------------------------------------------------------------


class TestExpectAndAllowEmpty:
    def test_expect_exact(self, box):
        assert _sf(box, {"filters": [{"type": "plane"}], "expect": {"min": 6, "max": 6}}) == [0, 1, 2, 3, 4, 5]
        assert _sf(box, {"filters": [{"side": "top"}], "expect": {"min": 1, "max": 1}}) == [5]

    def test_expect_min_fail(self, box):
        with pytest.raises(SelectorError, match="至少"):
            _sf(box, {"filters": [{"side": "top"}], "expect": {"min": 2}})

    def test_expect_max_fail(self, box):
        with pytest.raises(SelectorError, match="至多"):
            _sf(box, {"filters": [{"type": "plane"}], "expect": {"max": 5}})

    def test_expect_checked_after_pick(self, box):
        spec = {"filters": [{"type": "plane"}], "pick": "first", "expect": {"max": 1}}
        assert _sf(box, spec) == [0]
        spec = {"filters": [{"type": "plane"}], "pick": {"nth": 2}, "expect": {"max": 1}}
        assert _sf(box, spec) == [2]

    def test_expect_with_empty_result(self, box):
        with pytest.raises(SelectorError, match="至少"):
            _sf(box, {"filters": [{"type": "cylinder"}], "expect": {"min": 1}, "allow_empty": True})
        with pytest.raises(SelectorError, match="為空"):
            _sf(box, {"filters": [{"type": "cylinder"}], "expect": {"min": 1}})

    def test_expect_bad_values(self, box):
        with pytest.raises(SelectorError, match="不可為負"):
            _sf(box, {"filters": [{"side": "top"}], "expect": {"min": -1}})
        with pytest.raises(SelectorError, match="非負整數"):
            _sf(box, {"filters": [{"side": "top"}], "expect": {"max": "x"}})

    def test_allow_empty_still_returns_results(self, box):
        assert _sf(box, {"filters": [{"type": "plane"}], "allow_empty": True}) == [0, 1, 2, 3, 4, 5]


# ---------------------------------------------------------------------------
# 10. composed queries
# ---------------------------------------------------------------------------


class TestComposedQueries:
    def test_top_annulus_radius(self, hplate):
        # which annular face is on top: compare radius? planes have no radius, so
        # combine side + area to distinguish top (2) from bottom (4)
        spec = {"filters": [{"side": "top"}, {"area": {"min": 171, "max": 172}}]}
        assert _sf(hplate, spec) == [2]

    def test_circle_on_topface_only(self, hplate):
        spec = {"filters": [{"type": "circle"}, {"on_face": {"filters": [{"side": "top"}]}}]}
        assert _se(hplate, spec) == [9]

    def test_long_line_on_topface(self, hplate):
        # edges touching the top face with length >= 15: e1/e8 Y-lines (20) + e9 circle (18.85)
        spec = {"filters": [{"on_face": {"filters": [{"side": "top"}]}}, {"length": {"min": 15}}]}
        assert _se(hplate, spec) == [1, 8, 9]

    def test_planes_except_bottom(self, box):
        spec = {"filters": [{"type": "plane"}, {"not": {"side": "bottom"}}]}
        assert _sf(box, spec) == [0, 1, 2, 3, 5]

    def test_chamfer_slants_small_area(self, chamfered):
        spec = {"filters": [{"adjacent_to": {"filters": [{"side": "top"}]}}, {"area": {"max": 20}}]}
        # slants 2/9 are 16.97 mm^2, slants 6/8 are 28.28 mm^2 (excluded by max 20)
        assert _sf(chamfered, spec) == [2, 9]

    def test_lshape_wall_faces(self, lshape):
        spec = {"filters": [{"adjacent_to": {"filters": [{"index": [3]}]}}, {"normal": {"dir": "+X"}}]}
        assert _sf(lshape, spec) == [2, 4]

    def test_vertical_edges_of_box(self, box):
        spec = {"filters": [{"type": "line"}, {"direction": {"dir": "vertical"}}]}
        assert _se(box, spec) == [0, 2, 4, 6]

    def test_dome_bottom_only(self, dome):
        spec = {"filters": [{"type": "plane"}, {"side": "bottom"}], "expect": {"min": 1, "max": 1}}
        assert _sf(dome, spec) == [1]
        assert _sf(dome, spec) == [1]  # deterministic across calls


# ---------------------------------------------------------------------------
# 11. validate_selector / parameterized validation errors
# ---------------------------------------------------------------------------


def _deep_adjacent(n: int) -> dict:
    spec: dict = {"filters": [{"type": "plane"}]}
    for _ in range(n):
        spec = {"filters": [{"adjacent_to": spec}]}
    return spec


_VALIDATE_CASES = [
    pytest.param("solid", {"filters": []}, "kind", id="bad-kind"),
    pytest.param("face", None, "選取器", id="spec-not-dict"),
    pytest.param("face", {"filters": [], "when": "now"}, "未知的頂層鍵", id="unknown-top-key"),
    pytest.param("face", {"filters": 5}, "篩選器 list", id="filters-not-list"),
    pytest.param("face", {"filters": [3]}, "必須是 dict", id="filter-entry-not-dict"),
    pytest.param("face", {"filters": [{"side": "top", "index": [1]}]}, "一個鍵", id="two-keys"),
    pytest.param("face", {"filters": [{"sides": "top"}]}, "未知的篩選器", id="unknown-filter"),
    pytest.param("face", {"filters": [{"on_face": {"filters": []}}]}, "未知的篩選器", id="face-with-on_face"),
    pytest.param("edge", {"filters": [{"adjacent_to": {"filters": []}}]}, "未知的篩選器", id="edge-with-adjacent_to"),
    pytest.param("face", {"filters": [{"type": "hyperbolic"}]}, "未知類別", id="unknown-face-type"),
    pytest.param("face", {"filters": [{"type": ["plane", "xyz"]}]}, "未知類別", id="unknown-type-in-list"),
    pytest.param("face", {"filters": [{"type": 42}]}, "字串或字串 list", id="type-not-string"),
    pytest.param("edge", {"filters": [{"type": "line", "notok": 1}]}, "一個鍵", id="edge-filter-two-keys"),
    pytest.param("face", {"filters": [{"normal": 5}]}, "必須是 dict", id="normal-not-dict"),
    pytest.param("face", {"filters": [{"normal": {"angle_tol": 5}}]}, "缺少 dir", id="normal-missing-dir"),
    pytest.param("face", {"filters": [{"normal": {"dir": [0, 0, 0]}}]}, "零向量", id="zero-vector"),
    pytest.param("face", {"filters": [{"normal": {"dir": "UP"}}]}, "±X", id="bad-direction-string"),
    pytest.param("face", {"filters": [{"normal": {"dir": [1, 2]}}]}, "長度 3", id="direction-wrong-length"),
    pytest.param("face", {"filters": [{"normal": {"dir": "+Z", "angle_tol": 95}}]}, "0~90", id="angle-tol-too-big"),
    pytest.param("face", {"filters": [{"normal": {"dir": "+Z", "angle_tol": -2}}]}, "0~90", id="angle-tol-negative"),
    pytest.param("face", {"filters": [{"area": []}]}, "min/max", id="area-not-dict"),
    pytest.param("face", {"filters": [{"area": {}}, {"type": "plane"}]}, "min/max", id="area-empty"),
    pytest.param("face", {"filters": [{"area": {"minx": 1}}]}, "未知的鍵", id="area-unknown-key"),
    pytest.param("face", {"filters": [{"area": {"min": 300, "max": 200}}]}, "不可大於", id="area-min-gt-max"),
    pytest.param("face", {"filters": [{"area": {"min": -5}}]}, "不可為負", id="area-negative"),
    pytest.param("face", {"filters": [{"area": {"min": "big"}}]}, "有限數值", id="area-non-numeric"),
    pytest.param("face", {"filters": [{"extreme": {"axis": "w", "end": "max"}}]}, "extreme.axis", id="extreme-axis"),
    pytest.param("face", {"filters": [{"extreme": {"axis": "z", "end": "mid"}}]}, "extreme.end", id="extreme-end"),
    pytest.param("face", {"filters": [{"extreme": {"axis": "z", "end": "max", "tol": -1}}]}, "不可為負", id="extreme-tol-negative"),
    pytest.param("face", {"filters": [{"extreme": {"axis": "z", "end": "max", "mode": 1}}]}, "未知的鍵", id="extreme-unknown-key"),
    pytest.param("face", {"filters": [{"side": 7}]}, "side", id="side-not-string"),
    pytest.param("edge", {"filters": [{"side": "top"}]}, "未知的篩選器", id="edge-with-side"),
    pytest.param("face", {"filters": [{"near": {"dist": 1}}]}, "point 與 dist", id="near-missing-point"),
    pytest.param("face", {"filters": [{"near": {"point": [0, 0, 0], "dist": -1}}]}, "不可為負", id="near-negative-dist"),
    pytest.param("face", {"filters": [{"in_box": {"min": [0, 0, 0]}}]}, "min 與 max", id="in_box-missing-max"),
    pytest.param("face", {"filters": [{"in_box": {"min": [0, 0], "max": [1, 1, 1]}}]}, "長度 3", id="in_box-bad-min"),
    pytest.param("face", {"filters": [{"index": "3"}]}, "非空整數 list", id="index-not-list"),
    pytest.param("face", {"filters": [{"index": []}]}, "非空整數", id="index-empty"),
    pytest.param("face", {"filters": [{"index": [1.5]}]}, "非整數", id="index-float"),
    pytest.param("face", _deep_adjacent(9), "巢狀層數過深", id="nested-too-deep"),
    pytest.param("face", {"filters": [{"between_faces": ["a"]}]}, "未知的篩選器", id="face-with-between_faces"),
    pytest.param(
        "edge",
        {"filters": [{"between_faces": [{"filters": []}]}]},
        "兩個面選取器",
        id="between-not-pair",
    ),
    pytest.param("face", {"filters": [{"not": 7}]}, "篩選器 dict", id="not-not-dict"),
    pytest.param("face", {"filters": [{"not": {"type": "plane", "index": [0]}}]}, "一個鍵", id="not-two-keys"),
    pytest.param("face", {"filters": [], "pick": "biggest"}, "字串或", id="pick-bad-string"),
    pytest.param("face", {"filters": [], "pick": {"n": 1}}, "未知的鍵", id="pick-unknown-key"),
    pytest.param("face", {"filters": [], "pick": {"nth": 1.5}}, "非負整數", id="pick-nth-float"),
    pytest.param("face", {"filters": [], "pick": {"nth": -1}}, "不可為負", id="pick-nth-negative"),
    pytest.param("face", {"filters": [], "pick": None}, "字串或", id="pick-null"),
    pytest.param("face", {"filters": [], "expect": None}, "dict", id="expect-null"),
    pytest.param("face", {"filters": None}, "篩選器 list", id="filters-null"),
    pytest.param("face", {"filters": [], "allow_empty": None}, "必須是 bool", id="allow-empty-null"),
    pytest.param("face", {"filters": [{"extreme": {"axis": ["x"], "end": "max"}}]}, "extreme.axis", id="extreme-axis-unhashable"),
    pytest.param("face", {"filters": [{"extreme": {"axis": "z", "end": {"max": 1}}}]}, "extreme.end", id="extreme-end-dict"),
    pytest.param("face", {"filters": [{"side": ["top"]}]}, "side 必須是", id="side-list"),
    pytest.param("face", {"filters": [], "expect": {"min": 3.5}}, "非負整數", id="expect-float-min"),
    pytest.param("face", {"filters": [], "expect": {"min": True}}, "非負整數", id="expect-bool-min"),
    pytest.param("face", {"filters": [], "allow_empty": "yes"}, "必須是 bool", id="allow-empty-not-bool"),
    pytest.param("edge", {"filters": [{"direction": {"dir": "diagonal"}}]}, "±X", id="edge-direction-bad"),
    pytest.param("edge", {"filters": [{"direction": {"angle_tol": 5}}]}, "缺少 dir", id="edge-direction-missing-dir"),
    pytest.param("face", {"filters": [], "expect": {"min": 3, "max": 2}}, "不可大於", id="expect-min-gt-max"),
    pytest.param("face", {"filters": [], "pick": {"nth": -1.5}}, "非負整數", id="pick-nth-float-negative"),
    pytest.param("face", {"filters": [{"area": {"min": True}}]}, "有限數值", id="area-bool-min"),
    pytest.param("face", {"filters": [{"index": [True]}]}, "內含非整數", id="index-bool-entry"),
    pytest.param("face", {"filters": [{"normal": {"dir": "+Z", "angle_tol": True}}]}, "有限數值", id="angle-tol-bool"),
    pytest.param("face", {"filters": [{"normal": {"dir": "+Z", "angle_tol": -0.5}}]}, "0~90", id="angle-tol-negative-half"),
    pytest.param("edge", {"filters": [{"direction": {"dir": "+X", "angle_tol": -1}}]}, "0~90", id="edge-direction-angle-tol-negative"),
    pytest.param("edge", {"filters": [{"direction": {"dir": "+X", "angle_tol": 90.5}}]}, "0~90", id="edge-direction-angle-tol-too-big"),
    pytest.param("face", {"filters": [{"in_box": {"min": [0, 0, 0], "max": [1, 1, 1], "extra": 1}}]}, "未知的鍵", id="in-box-unknown-key"),
]


class TestValidateSelector:
    @pytest.mark.parametrize(("kind", "spec", "match"), _VALIDATE_CASES)
    def test_invalid_specs(self, kind, spec, match):
        with pytest.raises(SelectorError, match=match):
            validate_selector(kind, spec)

    def test_valid_specs_pass(self):
        validate_selector("face", {"filters": [{"side": "top"}]})
        validate_selector("face", {"filters": [{"type": ["plane", "cylinder"]}], "pick": "first"})
        validate_selector("face", {"filters": [], "pick": {"nth": 2}, "expect": {"min": 1}, "allow_empty": True})
        validate_selector("edge", {"filters": [{"direction": {"dir": "vertical"}}]})
        validate_selector("edge", {"filters": [{"between_faces": [{"filters": [{"side": "top"}]}, {"filters": [{"index": [2]}]}]}]})
        validate_selector("face", _deep_adjacent(8))
        validate_selector("face", {"filters": [{"near": {"point": (1.5, -2.0, 0.25), "dist": 1.0}}]})
        validate_selector("face", {"filters": [{"normal": {"dir": "+Z", "angle_tol": 90.0}}]})
        validate_selector("edge", {"filters": [{"direction": {"dir": "+X", "angle_tol": 90.0}}]})

    def test_evaluate_matches_validate_depth_limit(self, box):
        with pytest.raises(SelectorError, match="巢狀層數過深"):
            _sf(box, _deep_adjacent(9))


_RUNTIME_ERROR_CASES = [
    pytest.param({"filters": [{"index": [99]}]}, "超出範圍", "face-index-too-big"),
    pytest.param({"filters": [{"index": [-1]}]}, "超出範圍", "face-index-negative"),
    pytest.param({"filters": [{"type": "cylinder"}]}, "選取結果為空：經第 1 個篩選器（type）", "empty-result"),
    pytest.param({"filters": [{"index": [5]}, {"type": "cylinder"}]}, "選取結果為空：經第 2 個篩選器（type）", "empty-after-narrow"),
]


class TestRuntimeErrors:
    @pytest.mark.parametrize(("spec", "match", "case_id"), _RUNTIME_ERROR_CASES)
    def test_face_runtime(self, box, spec, match, case_id):
        with pytest.raises(SelectorError, match=match):
            select_faces(box, spec)

    def test_pick_nth_out_of_range_runtime(self, box):
        with pytest.raises(SelectorError, match="pick.nth=99 超出範圍"):
            select_faces(box, {"filters": [{"type": "plane"}], "pick": {"nth": 99}})


# ---------------------------------------------------------------------------
# 12. determinism / no mutation / performance
# ---------------------------------------------------------------------------


class TestRobustness:
    def test_deterministic_repeated_calls(self, hplate):
        spec = {"filters": [{"type": "plane"}, {"area": {"min": 60}}], "pick": "largest"}
        runs = [tuple(select_faces(hplate, spec)) for _ in range(3)]
        assert runs[0] == runs[1] == runs[2]
        edge_spec = {"filters": [{"type": "circle"}, {"on_face": {"filters": [{"side": "top"}]}}]}
        edge_runs = [tuple(select_edges(hplate, edge_spec)) for _ in range(3)]
        assert edge_runs[0] == edge_runs[1] == edge_runs[2]

    def test_selection_does_not_mutate_shape(self):
        plate = cut(make_box(10.0, 20.0, 5.0), make_cylinder(3.0, 10.0, center=(5.0, 10.0, -2.0)))
        faces_before = len(list_faces(plate))
        edges_before = len(list_edges(plate))
        volume_before = plate.Volume()
        select_faces(plate, {"filters": [{"side": "top"}]})
        select_edges(plate, {"filters": [{"direction": {"dir": "vertical"}}]})
        select_faces(plate, {"filters": [{"adjacent_to": {"filters": [{"type": "cylinder"}]}}]})
        assert len(list_faces(plate)) == faces_before
        assert len(list_edges(plate)) == edges_before
        assert plate.Volume() == pytest.approx(volume_before, rel=1e-12)

    def test_adjacent_to_performance_300_faces(self):
        boxes = [make_box(5.0, 5.0, 5.0) for _ in range(50)]
        compound = cadquery.Compound.makeCompound(boxes)
        assert len(list_faces(compound)) == 300
        start = time.perf_counter()
        result = select_faces(compound, {"filters": [{"adjacent_to": {"filters": [{"index": [0]}]}}]})
        elapsed = time.perf_counter() - start
        # box face 0 is -X; its opposite +X face never shares an edge with it
        assert result == [2, 3, 4, 5]
        assert elapsed < 3.0

    def test_topology_listings_called_once_per_run(self, monkeypatch, hplate):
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

        assert select_faces(hplate, {"filters": [{"side": "top"}]}) == [2]
        assert len(face_calls) == 1
        assert len(edge_calls) == 0

        face_calls.clear()
        edge_calls.clear()
        assert select_edges(hplate, {"filters": [{"type": "circle"}]}) == [9, 13]
        assert len(face_calls) == 0
        assert len(edge_calls) == 1

        face_calls.clear()
        edge_calls.clear()
        assert select_faces(hplate, {"filters": [{"adjacent_to": {"filters": [{"type": "cylinder"}]}}]}) == [2, 4]
        assert len(face_calls) == 1
        assert len(edge_calls) == 1
