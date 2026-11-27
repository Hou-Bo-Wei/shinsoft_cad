"""Tests for kernel.extrude.extrude_faces: pure geometry, no document logic."""

from __future__ import annotations

import math
import time

import pytest

from shincad.kernel.errors import KernelError
from shincad.kernel.extrude import extrude_faces
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import sketch_to_faces

TOL = 1e-6


def _rect_face(plane: str, x1: float, y1: float, x2: float, y2: float):
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_rectangle(x1, y1, x2, y2)
    return sketch_to_faces(sketch)


def _circle_face(plane: str, cx: float, cy: float, r: float):
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_circle_xy(cx, cy, r)
    return sketch_to_faces(sketch)


def _ring_faces(plane: str, cx: float, cy: float, r_out: float, r_in: float):
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_circle_xy(cx, cy, r_out)
    sketch.add_circle_xy(cx, cy, r_in)
    return sketch_to_faces(sketch)


class TestPlaneDirections:
    def test_top_plane_blind_grows_along_z(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 20.0)
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=5.0)
        bb = result.BoundingBox()
        assert math.isclose(result.Volume(), 10 * 20 * 5, rel_tol=TOL)
        assert math.isclose(bb.zmin, 0.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 5.0, abs_tol=TOL)

    def test_front_plane_blind_grows_along_minus_y(self) -> None:
        faces = _rect_face("front", 0.0, 0.0, 10.0, 6.0)
        result = extrude_faces(faces, (0.0, -1.0, 0.0), end="blind", depth=4.0)
        bb = result.BoundingBox()
        assert math.isclose(result.Volume(), 10 * 6 * 4, rel_tol=TOL)
        assert math.isclose(bb.ymin, -4.0, abs_tol=TOL)
        assert math.isclose(bb.ymax, 0.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 6.0, abs_tol=TOL)

    def test_right_plane_blind_grows_along_x(self) -> None:
        faces = _rect_face("right", 0.0, 0.0, 8.0, 4.0)
        result = extrude_faces(faces, (1.0, 0.0, 0.0), end="blind", depth=7.0)
        bb = result.BoundingBox()
        assert math.isclose(result.Volume(), 8 * 4 * 7, rel_tol=TOL)
        assert math.isclose(bb.xmax, 7.0, abs_tol=TOL)
        assert math.isclose(bb.xmin, 0.0, abs_tol=TOL)
        assert math.isclose(bb.ymax, 8.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 4.0, abs_tol=TOL)


class TestProfileKinds:
    def test_circle_becomes_cylinder(self) -> None:
        faces = _circle_face("top", 0.0, 0.0, 3.0)
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=10.0)
        assert math.isclose(result.Volume(), math.pi * 9 * 10, rel_tol=TOL)

    def test_ring_profile_is_hollow(self) -> None:
        faces = _ring_faces("top", 0.0, 0.0, 5.0, 2.0)
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=4.0)
        expected = math.pi * (25 - 4) * 4
        assert math.isclose(result.Volume(), expected, rel_tol=TOL)

    def test_two_separate_rects_make_two_solids(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 5.0, 5.0) + _rect_face(
            "top", 10.0, 0.0, 15.0, 5.0
        )
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=2.0)
        assert len(result.Solids()) == 2
        assert math.isclose(result.Volume(), 2 * 25 * 2, rel_tol=TOL)

    def test_two_overlapping_rects_fuse_to_one_solid(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0) + _rect_face(
            "top", 5.0, 0.0, 15.0, 10.0
        )
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=4.0)
        assert len(result.Solids()) == 1
        assert math.isclose(result.Volume(), 150 * 4, rel_tol=TOL)


class TestEndConditions:
    def test_symmetric_splits_evenly(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="symmetric", depth=10.0)
        bb = result.BoundingBox()
        assert math.isclose(result.Volume(), 100 * 10, rel_tol=TOL)
        assert math.isclose(bb.zmin, -5.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 5.0, abs_tol=TOL)

    def test_two_sided_uses_depth_and_depth2(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        result = extrude_faces(
            faces,
            (0.0, 0.0, 1.0),
            end="two_sided",
            depth=3.0,
            depth2=2.0,
        )
        bb = result.BoundingBox()
        assert math.isclose(result.Volume(), 100 * 5, rel_tol=TOL)
        assert math.isclose(bb.zmin, -2.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 3.0, abs_tol=TOL)

    def test_reverse_flips_direction(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        result = extrude_faces(
            faces, (0.0, 0.0, 1.0), end="blind", depth=5.0, reverse=True
        )
        bb = result.BoundingBox()
        assert math.isclose(bb.zmax, 0.0, abs_tol=TOL)
        assert math.isclose(bb.zmin, -5.0, abs_tol=TOL)

    def test_two_sided_depth2_with_reverse(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        result = extrude_faces(
            faces,
            (0.0, 0.0, 1.0),
            end="two_sided",
            depth=1.0,
            depth2=2.0,
            reverse=True,
        )
        bb = result.BoundingBox()
        assert math.isclose(bb.zmin, -1.0, abs_tol=TOL)
        assert math.isclose(bb.zmax, 2.0, abs_tol=TOL)

    def test_through_all_clears_target(self) -> None:
        from shincad.kernel.primitives import make_box

        box = make_box(10.0, 10.0, 10.0)
        faces = _circle_face("top", 5.0, 5.0, 2.0)
        result = extrude_faces(
            faces,
            (0.0, 0.0, 1.0),
            end="through_all",
            target=box,
        )
        bb = result.BoundingBox()
        assert math.isclose(bb.zmax, 10.0, abs_tol=1e-7)
        assert math.isclose(bb.zmin, 0.0, abs_tol=1e-7)
        assert math.isclose(result.Volume(), math.pi * 4 * 10, rel_tol=TOL)

    def test_through_all_cut_clearance_extension(self) -> None:
        from shincad.kernel.primitives import make_box

        box = make_box(10.0, 10.0, 10.0)
        faces = _circle_face("top", 5.0, 5.0, 2.0)
        result = extrude_faces(
            faces,
            (0.0, 0.0, 1.0),
            end="through_all",
            target=box,
            through_clearance=5.0,
        )
        bb = result.BoundingBox()
        assert math.isclose(bb.zmax, 15.0, abs_tol=1e-7)
        assert math.isclose(bb.zmin, 0.0, abs_tol=1e-7)
        assert math.isclose(result.Volume(), math.pi * 4 * 15, rel_tol=TOL)

    def test_through_all_target_only_below_raises(self) -> None:
        from shincad.kernel.primitives import make_box

        box = make_box(10.0, 10.0, 10.0).translate((0.0, 0.0, -10.0))
        faces = _circle_face("top", 5.0, 5.0, 2.0)
        with pytest.raises(KernelError, match="反方向"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="through_all", target=box)

    def test_through_all_both_one_sided_target_is_covered(self) -> None:
        from shincad.kernel.primitives import make_box

        box = make_box(10.0, 10.0, 10.0).translate((0.0, 0.0, 5.0))
        faces = _circle_face("top", 5.0, 5.0, 2.0)
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="through_all_both", target=box)
        bb = result.BoundingBox()
        assert math.isclose(bb.zmax, 15.0, abs_tol=1e-7)
        assert math.isclose(bb.zmin, 0.0, abs_tol=1e-7)
        assert math.isclose(result.Volume(), math.pi * 4 * 15, rel_tol=TOL)

    def test_through_all_both_target_behind_only(self) -> None:
        from shincad.kernel.primitives import make_box

        box = make_box(10.0, 10.0, 10.0).translate((0.0, 0.0, -15.0))
        faces = _circle_face("top", 5.0, 5.0, 2.0)
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="through_all_both", target=box)
        bb = result.BoundingBox()
        assert math.isclose(bb.zmin, -15.0, abs_tol=1e-7)
        assert math.isclose(bb.zmax, 0.0, abs_tol=1e-7)
        assert math.isclose(result.Volume(), math.pi * 4 * 15, rel_tol=TOL)

    def test_through_all_both_spans_both_directions(self) -> None:
        from shincad.kernel.primitives import make_box

        box = make_box(10.0, 10.0, 10.0).translate((0.0, 0.0, -5.0))
        faces = _circle_face("top", 5.0, 5.0, 2.0)
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="through_all_both", target=box)
        bb = result.BoundingBox()
        assert math.isclose(bb.zmin, -5.0, abs_tol=1e-7)
        assert math.isclose(bb.zmax, 5.0, abs_tol=1e-7)
        assert math.isclose(result.Volume(), math.pi * 4 * 10, rel_tol=TOL)

    def test_through_all_requires_target(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="target"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="through_all")

    def test_through_all_sketch_plane_above_target_raises(self) -> None:
        from shincad.kernel.primitives import make_box

        plane = SketchPlane(origin=(0.0, 0.0, 10.0))
        sketch = Sketch(plane)
        sketch.add_circle_xy(5.0, 5.0, 2.0)
        faces = sketch_to_faces(sketch)
        box = make_box(10.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="反方向"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="through_all", target=box)


class TestTiltedPlanes:
    @staticmethod
    def _tilted_face(a: float):
        y = a / math.sqrt(2.0)
        plane = SketchPlane(
            origin=(0.0, 0.0, 0.0), x_dir=(1.0, 0.0, 0.0), y_dir=(0.0, y, -y)
        )
        sketch = Sketch(plane)
        sketch.add_circle_xy(0.0, 0.0, 3.0)
        return sketch_to_faces(sketch)

    def test_blind_on_45_degree_plane_is_exact(self) -> None:
        a = 1.0 / math.sqrt(2.0)
        faces = self._tilted_face(a)
        result = extrude_faces(
            faces, (0.0, a, a), end="blind", depth=4.0
        )
        bb = result.BoundingBox()
        assert math.isclose(result.Volume(), math.pi * 9 * 4, rel_tol=TOL)
        assert math.isclose(bb.xmax, 3.0, abs_tol=1e-7)
        assert math.isclose(bb.xmin, -3.0, abs_tol=1e-7)
        assert math.isclose(bb.ymax, 7.0 / math.sqrt(2.0), abs_tol=1e-7)
        assert math.isclose(bb.ymin, -3.0 / math.sqrt(2.0), abs_tol=1e-7)
        assert math.isclose(bb.zmax, 7.0 / math.sqrt(2.0), abs_tol=1e-7)
        assert math.isclose(bb.zmin, -3.0 / math.sqrt(2.0), abs_tol=1e-7)

    def test_through_all_cuts_tilted_target_fully(self) -> None:
        from shincad.kernel.primitives import make_box

        a = 1.0 / math.sqrt(2.0)
        faces = self._tilted_face(a)
        target = make_box(10.0, 10.0, 10.0)
        result = extrude_faces(
            faces, (0.0, a, a), end="through_all", target=target
        )
        assert math.isclose(
            result.Volume(), math.pi * 9 * 10 * math.sqrt(2.0), rel_tol=TOL
        )
        bb = result.BoundingBox()
        assert math.isclose(bb.xmax, 3.0, abs_tol=1e-7)
        assert math.isclose(bb.xmin, -3.0, abs_tol=1e-7)


class TestHugeDepthValues:
    def test_blind_overflow_rejected(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="depth"):
            extrude_faces(
                faces, (0.0, 0.0, 1.0), end="blind", depth=10**400
            )

    def test_two_sided_depth2_overflow_rejected(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="depth2"):
            extrude_faces(
                faces,
                (0.0, 0.0, 1.0),
                end="two_sided",
                depth=1.0,
                depth2=10**400,
            )


class TestMicroDepths:
    def test_two_sided_micro_backward_depth(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        result = extrude_faces(
            faces,
            (0.0, 0.0, 1.0),
            end="two_sided",
            depth=1.0,
            depth2=2e-7,
        )
        bb = result.BoundingBox()
        assert math.isclose(bb.zmax, 1.0, abs_tol=1e-7)
        assert bb.zmin < -1.4e-7
        assert math.isclose(result.Volume(), 100 * (1.0 + 2e-7), rel_tol=1e-6)

    def test_two_sided_symmetric_micro_depth(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        result = extrude_faces(
            faces,
            (0.0, 0.0, 1.0),
            end="two_sided",
            depth=3e-7,
            depth2=3e-7,
        )
        assert math.isclose(result.Volume(), 100 * 3e-7 * 2, rel_tol=1e-6)


class TestManyProfilesPerformance:
    @staticmethod
    def _grid_faces():
        sketch = Sketch(SketchPlane.named("top"))
        for i in range(20):
            for j in range(20):
                sketch.add_circle_xy((i + 0.5) * 3.0, (j + 0.5) * 3.0, 1.0)
        return sketch_to_faces(sketch)

    def test_blind_many_profiles_under_ten_seconds(self) -> None:
        faces = self._grid_faces()
        start = time.perf_counter()
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=1.0)
        elapsed = time.perf_counter() - start
        assert elapsed < 10.0
        assert math.isclose(result.Volume(), 400 * math.pi, rel_tol=1e-5)
        assert len(result.Solids()) == 400

    def test_symmetric_many_profiles_under_ten_seconds(self) -> None:
        faces = self._grid_faces()
        start = time.perf_counter()
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="symmetric", depth=1.0)
        elapsed = time.perf_counter() - start
        assert elapsed < 10.0
        assert math.isclose(result.Volume(), 400 * math.pi, rel_tol=1e-5)
        assert len(result.Solids()) == 400


class TestOverlappingSeparateFacesFuse:
    def test_overlapping_circles_fuse_to_one_solid(self) -> None:
        faces = _circle_face("top", 0.0, 0.0, 3.0) + _circle_face(
            "top", 3.0, 0.0, 3.0
        )
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=1.0)
        assert len(result.Solids()) == 1
        lens = 6.0 * math.pi - 4.5 * math.sqrt(3.0)
        expected = 12.0 * math.pi + 4.5 * math.sqrt(3.0)
        assert math.isclose(result.Volume(), expected, rel_tol=1e-5)


class TestIntersectionVolume:
    def test_disjoint_shapes_have_no_intersection(self) -> None:
        from shincad.kernel.extrude import intersection_volume
        from shincad.kernel.primitives import make_box

        a = make_box(10.0, 10.0, 10.0)
        b = make_box(10.0, 10.0, 10.0).translate((20.0, 0.0, 0.0))
        assert intersection_volume(a, b) <= 1e-9

    def test_overlapping_boxes_share_volume(self) -> None:
        from shincad.kernel.extrude import intersection_volume
        from shincad.kernel.primitives import make_box

        a = make_box(10.0, 10.0, 10.0)
        b = make_box(10.0, 10.0, 10.0).translate((5.0, 5.0, 5.0))
        assert math.isclose(intersection_volume(a, b), 125.0, rel_tol=1e-7)

    def test_touching_boxes_have_no_intersection(self) -> None:
        from shincad.kernel.extrude import intersection_volume
        from shincad.kernel.primitives import make_box

        a = make_box(10.0, 10.0, 10.0)
        b = make_box(10.0, 10.0, 10.0).translate((10.0, 0.0, 0.0))
        assert intersection_volume(a, b) <= 1e-9


class TestInvalidInput:
    def test_unknown_end(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="未知的 end"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="bogus", depth=1.0)

    def test_depth_missing(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="必須提供 depth"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="blind")

    def test_depth_zero_negative_and_nan(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with pytest.raises(KernelError, match="depth"):
                extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=bad)
        for bad in (0.0, -1.0, float("nan")):
            with pytest.raises(KernelError, match="depth2"):
                extrude_faces(
                    faces, (0.0, 0.0, 1.0), end="two_sided", depth=1.0, depth2=bad
                )

    def test_depth_over_limit(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="範圍"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=2e6)

    def test_depth_bool_rejected(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="depth"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=True)

    def test_empty_faces_rejected(self) -> None:
        with pytest.raises(KernelError, match="至少需要一個"):
            extrude_faces([], (0.0, 0.0, 1.0), end="blind", depth=1.0)

    def test_through_all_coplanar_target_raises(self) -> None:
        from shincad.kernel.primitives import make_box

        box = make_box(4.0, 4.0, 10.0)
        faces = _rect_face("top", 0.0, 0.0, 2.0, 2.0)
        upper = Sketch(SketchPlane(origin=(0.0, 0.0, 3.0)))
        upper.add_rectangle(0.0, 0.0, 2.0, 2.0)
        faces = faces + sketch_to_faces(upper)
        with pytest.raises(KernelError, match="共面"):
            extrude_faces(
                faces, (0.0, 0.0, 1.0), end="through_all", target=box
            )

    def test_non_face_entry_rejected(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="cadquery.Face"):
            extrude_faces([faces[0], "junk"], (0.0, 0.0, 1.0), end="blind", depth=1.0)

    def test_zero_direction_rejected(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="零向量"):
            extrude_faces(faces, (0.0, 0.0, 0.0), end="blind", depth=1.0)

    def test_wrong_direction_arity_rejected(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="三個數值"):
            extrude_faces(faces, (0.0, 1.0), end="blind", depth=1.0)

    def test_nan_direction_rejected(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="分量"):
            extrude_faces(faces, (0.0, float("nan"), 1.0), end="blind", depth=1.0)

    def test_reverse_not_bool_rejected(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="reverse"):
            extrude_faces(
                faces, (0.0, 0.0, 1.0), end="blind", depth=1.0, reverse="yes"
            )

    def test_faces_not_a_list_rejected(self) -> None:
        with pytest.raises(KernelError, match="面的清單"):
            extrude_faces("nope", (0.0, 0.0, 1.0), end="blind", depth=1.0)

    def test_target_not_shape_rejected(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="target"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="through_all", target="box")

    def test_two_sided_requires_depth2(self) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="depth"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="two_sided", depth=1.0)

    def test_through_clearance_invalid_rejected(self) -> None:
        from shincad.kernel.primitives import make_box

        box = make_box(10.0, 10.0, 10.0)
        faces = _circle_face("top", 5.0, 5.0, 2.0)
        for bad in (-1.0, True, "x", float("nan")):
            with pytest.raises(KernelError, match="through_clearance"):
                extrude_faces(
                    faces,
                    (0.0, 0.0, 1.0),
                    end="through_all",
                    target=box,
                    through_clearance=bad,
                )


class TestBehindTolerance:
    """A target reaching at most 1e-6 past the sketch plane counts as behind it."""

    @staticmethod
    def _extrude(above: float):
        from shincad.kernel.primitives import make_box

        box = make_box(10.0, 10.0, 10.0).translate((0.0, 0.0, -10.0 + above))
        faces = _circle_face("top", 5.0, 5.0, 2.0)
        return extrude_faces(faces, (0.0, 0.0, 1.0), end="through_all", target=box)

    @pytest.mark.parametrize("above", [1e-9, 5e-7])
    def test_within_tolerance_is_behind(self, above: float) -> None:
        with pytest.raises(KernelError, match="反方向"):
            self._extrude(above)

    def test_just_past_tolerance_is_reached(self) -> None:
        result = self._extrude(2e-6)
        assert math.isclose(result.BoundingBox().zmax, 2e-6, abs_tol=5e-7)
        assert math.isclose(result.Volume(), math.pi * 4 * 2e-6, rel_tol=1e-3)


class TestSmallDisjointSolids:
    """Real solids must survive however large their neighbours are."""

    @pytest.mark.parametrize(
        ("half", "radius", "depth"),
        [(1000.0, 0.02, 200.0), (200.0, 0.005, 20.0), (500.0, 0.05, 0.5), (5000.0, 0.5, 10.0)],
    )
    def test_tiny_pin_next_to_a_huge_profile(self, half, radius, depth) -> None:
        faces = _rect_face("top", -half, -half, half, half) + _circle_face(
            "top", 3.0 * half, 0.0, radius
        )
        result = extrude_faces(faces, (0.0, 0.0, 1.0), end="blind", depth=depth)
        volumes = sorted(solid.Volume() for solid in result.Solids())
        assert len(volumes) == 2
        assert math.isclose(volumes[0], math.pi * radius**2 * depth, rel_tol=1e-6)

    def test_keep_small_solids_drops_only_below_the_absolute_floor(self) -> None:
        from shincad.kernel.booleans import cut, fuse
        from shincad.kernel.primitives import make_box

        big = make_box(1000.0, 1000.0, 100.0)
        small = make_box(0.1, 0.1, 1.0).translate((2000.0, 0.0, 0.0))
        dust = make_box(5e-4, 5e-4, 5e-4).translate((3000.0, 0.0, 0.0))
        fused = fuse(big, small.fuse(dust), keep_small_solids=True)
        assert len(fused.Solids()) == 2
        tool = make_box(10.0, 10.0, 10.0)
        assert len(cut(fused, tool, keep_small_solids=True).Solids()) == 2
        # the default stays relative to the largest solid
        assert len(fuse(big, small).Solids()) == 1


class TestTargetRangeIgnoresTriangulation:
    @staticmethod
    def _meshed_sphere():
        import cadquery

        sphere = cadquery.Solid.makeSphere(
            10.0, angleDegrees1=-90, angleDegrees2=90, angleDegrees3=360
        )
        sphere.tessellate(2.0, 1.0)
        return sphere

    def test_through_all_stops_at_the_true_surface(self) -> None:
        faces = _circle_face("top", 0.0, 0.0, 1.0)
        result = extrude_faces(
            faces, (0.0, 0.0, 1.0), end="through_all", target=self._meshed_sphere()
        )
        assert math.isclose(result.BoundingBox().zmax, 10.0, abs_tol=1e-6)

    def test_range_matches_the_untessellated_shape(self) -> None:
        import cadquery

        from shincad.kernel.extrude import _target_range

        direction = tuple(c / math.sqrt(1.13) for c in (1.0, 0.3, 0.2))
        origin = cadquery.Vector(0.0, 0.0, 0.0)
        cylinder = cadquery.Solid.makeCylinder(10.0, 20.0)
        fresh = _target_range(cylinder, origin, direction)
        cylinder.tessellate(3.0, 1.0)
        meshed = _target_range(cylinder, origin, direction)
        assert meshed == pytest.approx(fresh, abs=1e-6)


class TestIntersectionFailure:
    def test_occ_failure_raises_instead_of_reporting_zero(self, monkeypatch) -> None:
        import cadquery

        from shincad.kernel.extrude import intersection_volume
        from shincad.kernel.primitives import make_box

        def boom(self, *args, **kwargs):
            raise RuntimeError("intersect exploded in OCC")

        a = make_box(10.0, 10.0, 10.0)
        monkeypatch.setattr(cadquery.Shape, "intersect", boom)
        with pytest.raises(KernelError, match="intersect exploded"):
            intersection_volume(a, a)

    def test_unmeasurable_result_raises(self, monkeypatch) -> None:
        import cadquery

        from shincad.kernel.extrude import intersection_volume
        from shincad.kernel.primitives import make_box

        import shincad.kernel.volume as volume_module

        a = make_box(10.0, 10.0, 10.0)
        monkeypatch.setattr(volume_module, "_integrate", lambda shape: float("nan"))
        with pytest.raises(KernelError, match="體積"):
            intersection_volume(a, a)


class TestHugeAndUnprintableNumbers:
    # 10**5000 additionally exceeds Python's int-to-str limit used by repr()
    @pytest.mark.parametrize(
        "huge", [10**400, 10**5000, -(10**5000)], ids=["1e400", "1e5000", "-1e5000"]
    )
    def test_direction_component(self, huge: int) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="分量"):
            extrude_faces(faces, (0, 0, huge), end="blind", depth=1.0)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"end": "blind", "depth": 10**5000},
            {"end": "two_sided", "depth": 1.0, "depth2": 10**5000},
            {"end": "blind", "depth": 1.0, "reverse": 10**5000},
            {"end": 10**5000, "depth": 1.0},
        ],
        ids=["depth", "depth2", "reverse", "end"],
    )
    def test_other_arguments(self, kwargs: dict) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError):
            extrude_faces(faces, (0.0, 0.0, 1.0), **kwargs)

    def test_through_clearance_and_short_direction(self) -> None:
        from shincad.kernel.primitives import make_box

        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        with pytest.raises(KernelError, match="through_clearance"):
            extrude_faces(
                faces,
                (0.0, 0.0, 1.0),
                end="through_all",
                target=make_box(10.0, 10.0, 10.0),
                through_clearance=10**5000,
            )
        with pytest.raises(KernelError, match="三個數值"):
            extrude_faces(faces, (10**5000, 0), end="blind", depth=1.0)

    @pytest.mark.parametrize("length", [1e200, 1.7e308])
    def test_enormous_finite_direction_still_normalises(self, length: float) -> None:
        faces = _rect_face("top", 0.0, 0.0, 10.0, 10.0)
        result = extrude_faces(faces, (0.0, 0.0, length), end="blind", depth=3.0)
        assert math.isclose(result.BoundingBox().zmax, 3.0, abs_tol=1e-7)
        assert math.isclose(result.Volume(), 300.0, rel_tol=TOL)


class TestThroughAllWholeFaceOnPlane:
    @staticmethod
    def _tilted_face(cx: float, angle: float, half: float = 1.0):
        plane = SketchPlane(
            origin=(cx, 0.0, 0.0),
            x_dir=(math.cos(angle), 0.0, math.sin(angle)),
            y_dir=(0.0, 1.0, 0.0),
        )
        sketch = Sketch(plane)
        sketch.add_rectangle(-half, -half, half, half)
        return sketch_to_faces(sketch)[0]

    @staticmethod
    def _body():
        from shincad.kernel.primitives import make_box

        return make_box(40.0, 40.0, 10.0).translate((-20.0, -20.0, 0.0))

    @pytest.mark.parametrize("end", ["through_all", "through_all_both"])
    @pytest.mark.parametrize("angle", [0.5, 1e-5])
    def test_single_tilted_face_centred_on_the_plane(self, end, angle) -> None:
        with pytest.raises(KernelError, match="共面"):
            extrude_faces(
                [self._tilted_face(0.0, angle)],
                (0.0, 0.0, 1.0),
                end=end,
                target=self._body(),
            )

    def test_tilted_second_face_centred_on_the_plane(self) -> None:
        faces = _rect_face("top", -1.0, -1.0, 1.0, 1.0) + [self._tilted_face(8.0, 0.5)]
        with pytest.raises(KernelError, match="第 2 個"):
            extrude_faces(faces, (0.0, 0.0, 1.0), end="through_all", target=self._body())

    def test_blind_still_accepts_a_tilted_face(self) -> None:
        result = extrude_faces(
            [self._tilted_face(0.0, 0.5)], (0.0, 0.0, 1.0), end="blind", depth=2.0
        )
        assert result.isValid()

    @pytest.mark.parametrize("scale", [1.0, 1e3, 1e5])
    @pytest.mark.parametrize("offset", [0.0, 1e6])
    def test_coplanar_faces_on_tilted_far_planes_are_accepted(self, scale, offset) -> None:
        import cadquery

        x_dir = (2.0 / 3.0, 2.0 / 3.0, 1.0 / 3.0)
        y_dir = (-2.0 / 3.0, 1.0 / 3.0, 2.0 / 3.0)
        plane = SketchPlane(
            origin=(offset, -offset, 0.5 * offset), x_dir=x_dir, y_dir=y_dir
        )
        sketch = Sketch(plane)
        sketch.add_circle_xy(-3.0 * scale, 0.0, scale)
        sketch.add_rectangle(2.0 * scale, -scale, 4.0 * scale, scale)
        centre = sketch.add_point(0.0, 4.0 * scale)
        start = sketch.add_point(scale, 4.0 * scale)
        stop = sketch.add_point(-scale, 4.0 * scale)
        sketch.add_arc(centre, start, stop)
        sketch.add_line(stop, start)
        faces = sketch_to_faces(sketch)
        normal = plane.normal
        centre_3d = [plane.origin[i] + 5.0 * scale * normal[i] for i in range(3)]
        target = cadquery.Solid.makeSphere(
            scale,
            cadquery.Vector(*centre_3d),
            angleDegrees1=-90,
            angleDegrees2=90,
            angleDegrees3=360,
        )
        result = extrude_faces(faces, normal, end="through_all", target=target)
        assert len(result.Solids()) == 3
