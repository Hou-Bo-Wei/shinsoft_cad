"""Tests for sketch contour extraction: find_profiles and profile_to_face."""

from __future__ import annotations

import math

import pytest

from shincad.sketch.errors import SketchError, SketchProfileError
from shincad.sketch.model import Circle, Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import (
    Loop,
    LoopSegment,
    Profile,
    ProfileSet,
    find_profiles,
    profile_to_face,
    sketch_to_faces,
)


def _sketch() -> Sketch:
    return Sketch(SketchPlane.named("top"))


def _rect_with_circle_hole() -> Sketch:
    s = _sketch()
    s.add_rectangle(0.0, 0.0, 10.0, 6.0)
    s.add_circle_xy(5.0, 3.0, 2.0)
    return s


def _face_normal(face) -> tuple[float, float, float]:
    n = face.normalAt()
    return (n.x, n.y, n.z)


def _plane_normal(sketch: Sketch) -> tuple[float, float, float]:
    return sketch.plane.normal


class TestFindProfilesBasic:
    def test_single_rectangle(self) -> None:
        s = _sketch()
        rect = s.add_rectangle(0.0, 0.0, 10.0, 6.0)
        ps = find_profiles(s)
        assert isinstance(ps, ProfileSet)
        assert len(ps.profiles) == 1
        assert ps.open_entities == []
        profile = ps.profiles[0]
        assert profile.holes == []
        assert sorted(profile.outer.entity_ids) == sorted(
            [rect.bottom, rect.right, rect.top, rect.left]
        )
        assert profile.outer.area == pytest.approx(60.0)
        assert profile.area == pytest.approx(60.0)
        assert profile.outer.is_circle is False

    def test_rectangle_with_circle_hole(self) -> None:
        s = _rect_with_circle_hole()
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        profile = ps.profiles[0]
        assert len(profile.holes) == 1
        hole = profile.holes[0]
        assert hole.is_circle is True
        assert len(hole.entity_ids) == 1
        eid = hole.entity_ids[0]
        assert isinstance(s.get(eid), Circle)
        assert profile.area == pytest.approx(60.0 - math.pi * 4.0)

    def test_l_shape_manual_lines(self) -> None:
        s = _sketch()
        s.add_line_xy(0.0, 0.0, 10.0, 0.0)
        s.add_line_xy(10.0, 0.0, 10.0, 10.0)
        s.add_line_xy(10.0, 10.0, 6.0, 10.0)
        s.add_line_xy(6.0, 10.0, 6.0, 5.0)
        s.add_line_xy(6.0, 5.0, 0.0, 5.0)
        s.add_line_xy(0.0, 5.0, 0.0, 0.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].outer.area == pytest.approx(70.0)
        assert ps.profiles[0].holes == []
        assert ps.open_entities == []

    def test_two_separate_rectangles(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 4.0, 4.0)
        s.add_rectangle(10.0, 10.0, 14.0, 14.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 2
        areas = sorted(p.outer.area for p in ps.profiles)
        assert areas == pytest.approx([16.0, 16.0])
        assert all(p.holes == [] for p in ps.profiles)

    def test_island_in_loop(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 10.0, 10.0)
        s.add_rectangle(2.0, 2.0, 8.0, 8.0)
        s.add_rectangle(3.0, 3.0, 6.0, 7.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 2
        outer = next(p for p in ps.profiles if p.holes)
        island = next(p for p in ps.profiles if not p.holes)
        assert outer.outer.area == pytest.approx(100.0)
        assert len(outer.holes) == 1
        assert outer.holes[0].area == pytest.approx(36.0)
        assert island.outer.area == pytest.approx(12.0)
        assert island.holes == []
        assert outer.area == pytest.approx(64.0)

    def test_open_chain_goes_to_open_entities(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 10.0, 10.0)
        dangling = s.add_line_xy(10.0, 5.0, 14.0, 5.0)[0]
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].outer.area == pytest.approx(100.0)
        assert ps.open_entities == [dangling]

    def test_multiple_open_chains(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 10.0, 10.0)
        a = s.add_line_xy(15.0, 0.0, 16.0, 0.0)[0]
        b = s.add_line_xy(15.0, 3.0, 17.0, 3.0)[0]
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.open_entities == sorted([a, b])

    def test_construction_entities_ignored(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 10.0, 10.0)
        s.add_circle_xy(5.0, 5.0, 1.0, construction=True)
        s.add_line_xy(0.0, -5.0, 0.0, 15.0, construction=True)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].holes == []
        assert ps.profiles[0].outer.area == pytest.approx(100.0)

    def test_points_alone_produce_nothing(self) -> None:
        s = _sketch()
        s.add_point(1.0, 2.0)
        s.add_point(3.0, 4.0)
        ps = find_profiles(s)
        assert ps.profiles == []
        assert ps.open_entities == []


class TestFindProfilesErrors:
    def test_t_junction_raises(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 10.0, 10.0)
        s.add_line_xy(0.0, 10.0, 0.0, 15.0)
        with pytest.raises(SketchProfileError, match="分岔"):
            find_profiles(s)

    def test_self_intersecting_bowtie_raises(self) -> None:
        s = _sketch()
        s.add_line_xy(0.0, 0.0, 10.0, 2.0)
        s.add_line_xy(10.0, 2.0, 10.0, 0.0)
        s.add_line_xy(10.0, 0.0, 0.0, 8.0)
        s.add_line_xy(0.0, 8.0, 0.0, 0.0)
        with pytest.raises(SketchProfileError, match="自交"):
            find_profiles(s)

    def test_touching_loops_raise(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 10.0, 10.0)
        s.add_circle_xy(15.0, 5.0, 5.0)
        with pytest.raises(SketchProfileError, match="相交或接觸"):
            find_profiles(s)

    def test_intersecting_loops_raise(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 10.0, 10.0)
        s.add_rectangle(6.0, 6.0, 14.0, 14.0)
        with pytest.raises(SketchProfileError, match="相交或接觸"):
            find_profiles(s)

    def test_zero_area_loop_raises(self) -> None:
        s = _sketch()
        s.add_line_xy(0.0, 0.0, 4.0, 0.0)
        s.add_line_xy(4.0, 0.0, 0.0, 0.0)
        with pytest.raises(SketchProfileError, match="面積接近 0"):
            find_profiles(s)

    def test_bad_tol_raises(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 1.0, 1.0)
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            with pytest.raises(SketchError, match="tol"):
                find_profiles(s, tol=bad)

    def test_non_sketch_arg_raises(self) -> None:
        with pytest.raises(SketchError, match="Sketch"):
            find_profiles("not a sketch")  # type: ignore[arg-type]


class TestTolerance:
    def test_coincident_ends_not_sharing_point_ids(self) -> None:
        s = _sketch()
        l1 = s.add_line_xy(0.0, 0.0, 4.0, 0.0)[0]
        l2 = s.add_line_xy(4.0 + 1e-8, 1e-8, 4.0, 4.0)[0]
        l3 = s.add_line_xy(4.0, 4.0, 1e-8, 4.0)[0]
        l4 = s.add_line_xy(1e-8, 4.0, 0.0, 0.0)[0]
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        loop = ps.profiles[0].outer
        assert sorted(loop.entity_ids) == sorted([l1, l2, l3, l4])
        assert loop.area == pytest.approx(16.0, abs=1e-5)

    def test_gap_larger_than_tol_stays_open(self) -> None:
        s = _sketch()
        first = s.add_line_xy(0.0, 0.0, 4.0, 0.0)[0]
        second = s.add_line_xy(4.0 + 1e-3, 0.0, 4.0, 4.0)[0]
        ps = find_profiles(s)
        assert ps.profiles == []
        assert ps.open_entities == sorted([first, second])


class TestArcsAndCircles:
    def test_circle_alone_is_one_profile(self) -> None:
        s = _sketch()
        cid = s.add_circle_xy(0.0, 0.0, 3.0)[0]
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        loop = ps.profiles[0].outer
        assert loop.is_circle is True
        assert loop.entity_ids == [cid]
        assert loop.area == pytest.approx(math.pi * 9.0)

    def test_rectangle_bounded_by_two_arcs(self) -> None:
        s = _sketch()
        bottom = s.add_line_xy(0.0, 0.0, 4.0, 0.0)[0]
        right_arc = s.add_arc_3pt((4.0, 0.0), (5.0, 1.0), (4.0, 2.0))[0]
        top = s.add_line_xy(4.0, 2.0, 0.0, 2.0)[0]
        left_arc = s.add_arc_3pt((0.0, 2.0), (-1.0, 1.0), (0.0, 0.0))[0]
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        loop = ps.profiles[0].outer
        assert loop.is_circle is False
        assert sorted(loop.entity_ids) == sorted([bottom, top, right_arc, left_arc])
        assert loop.area == pytest.approx(8.0 + math.pi)
        assert ps.open_entities == []

    def test_two_circles_nested(self) -> None:
        s = _sketch()
        s.add_circle_xy(0.0, 0.0, 5.0)
        s.add_circle_xy(0.0, 0.0, 1.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        outer = ps.profiles[0].outer
        assert outer.area == pytest.approx(math.pi * 25.0)
        assert len(ps.profiles[0].holes) == 1
        assert ps.profiles[0].holes[0].is_circle is True
        assert ps.profiles[0].area == pytest.approx(math.pi * 24.0)

    def test_touching_circles_raise(self) -> None:
        s = _sketch()
        s.add_circle_xy(0.0, 0.0, 3.0)
        s.add_circle_xy(6.0, 0.0, 3.0)
        with pytest.raises(SketchProfileError, match="相交或接觸"):
            find_profiles(s)

    def test_circle_circle_distance_ignores_center_as_endpoint(self) -> None:
        from shincad.sketch.profiles import _Curve, _arc_arc_distance

        two_pi = 2.0 * math.pi

        def circle_curve(cx: float, cy: float, r: float) -> _Curve:
            return _Curve(
                entity_id="x",
                kind="arc",
                a=(cx, cy),
                b=(cx, cy),
                center=(cx, cy),
                radius=r,
                a0=0.0,
                sweep=two_pi,
            )

        # R50 at origin and r10 at (10,0): the r10 circle's center (10,0) used to
        # be fed as an endpoint of the R50 "curve" and falsely reported contact.
        assert _arc_arc_distance(circle_curve(0.0, 0.0, 50.0), circle_curve(10.0, 0.0, 10.0)) == pytest.approx(30.0, abs=1e-9)
        assert _arc_arc_distance(circle_curve(0.0, 0.0, 1.0), circle_curve(10.0, 0.0, 1.0)) == pytest.approx(8.0, abs=1e-9)
        # nested concentric circles remain separable, and rim contact still reads ~0
        assert _arc_arc_distance(circle_curve(0.0, 0.0, 50.0), circle_curve(0.0, 0.0, 10.0)) == pytest.approx(40.0, abs=1e-9)
        assert _arc_arc_distance(circle_curve(0.0, 0.0, 3.0), circle_curve(6.0, 0.0, 3.0)) == pytest.approx(0.0, abs=1e-9)
        assert _arc_arc_distance(circle_curve(0.0, 0.0, 5.0), circle_curve(4.0, 0.0, 1.0)) == pytest.approx(0.0, abs=1e-9)

    def test_separate_circle_inside_bigger_circle_is_hole(self) -> None:
        s = _sketch()
        s.add_circle_xy(0.0, 0.0, 50.0)
        s.add_circle_xy(10.0, 0.0, 10.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].holes[0].is_circle is True
        assert ps.profiles[0].area == pytest.approx(math.pi * (50.0**2 - 10.0**2))


class TestProfilesFace:
    def test_rectangle_face_valid_and_normal(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 10.0, 6.0)
        ps = find_profiles(s)
        face = profile_to_face(ps.profiles[0], s)
        assert face.isValid()
        assert face.Area() == pytest.approx(60.0)
        assert _face_normal(face) == pytest.approx(_plane_normal(s))

    def test_hole_face_area(self) -> None:
        s = _rect_with_circle_hole()
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert faces[0].Area() == pytest.approx(60.0 - math.pi * 4.0)
        assert faces[0].isValid()

    def test_front_plane_face_normal(self) -> None:
        s = Sketch(SketchPlane.named("front"))
        s.add_rectangle(0.0, 0.0, 5.0, 5.0)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert _face_normal(faces[0]) == pytest.approx(_plane_normal(s))

    def test_right_plane_face_normal(self) -> None:
        s = Sketch(SketchPlane.named("right"))
        s.add_rectangle(0.0, 0.0, 5.0, 5.0)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert _face_normal(faces[0]) == pytest.approx(_plane_normal(s))

    def test_profile_order_and_is_circle(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 2.0, 2.0)
        s.add_circle_xy(10.0, 0.0, 1.0)
        s.add_circle_xy(20.0, 0.0, 1.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 3
        assert ps.profiles[0].outer.is_circle is False
        assert [p.outer.is_circle for p in ps.profiles] == [False, True, True]
        circles = [s.get(p.outer.entity_ids[0]) for p in ps.profiles if p.outer.is_circle]
        centers = [s.get(c.center).x for c in circles]
        assert centers == pytest.approx([10.0, 20.0])

    def test_sketch_to_faces_number(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 4.0, 4.0)
        s.add_rectangle(10.0, 0.0, 14.0, 4.0)
        s.add_circle_xy(20.0, 2.0, 1.0)
        faces = sketch_to_faces(s)
        assert len(faces) == 3
        assert all(f.isValid() for f in faces)

    def test_profile_to_face_rejects_construction(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 10.0, 10.0, construction=True)
        ps = find_profiles(s)
        assert ps.profiles == []
        circle_id = s.add_circle_xy(5.0, 5.0, 2.0, construction=True)[0]
        profile = Profile(outer=Loop(segments=[LoopSegment(entity_id=circle_id, reversed=False)]))
        with pytest.raises(SketchProfileError, match="建構圖元"):
            profile_to_face(profile, s)


def _segment_endpoint(curve_entity, sketch: Sketch, reversed_flag: bool, which: str):
    if curve_entity.kind == "line":
        p = sketch.get(curve_entity.p2 if which == "end" else curve_entity.p1)
    else:
        p = sketch.get(curve_entity.end if which == "end" else curve_entity.start)
    return (p.x, p.y)


def _seg_points(sketch: Sketch, segment: LoopSegment) -> tuple[tuple[float, float], tuple[float, float]]:
    entity = sketch.get(segment.entity_id)
    if segment.reversed:
        return (
            _segment_endpoint(entity, sketch, True, "end"),
            _segment_endpoint(entity, sketch, True, "start"),
        )
    return (
        _segment_endpoint(entity, sketch, True, "start"),
        _segment_endpoint(entity, sketch, True, "end"),
    )


class TestClockwiseLoops:
    def _assert_loop_chained(self, sketch: Sketch, loop: Loop, tol: float = 1e-6) -> None:
        segments = loop.segments
        count = len(segments)
        assert count >= 2 or loop.is_circle
        for i in range(count):
            nxt = (i + 1) % count
            end = self._seg_point(sketch, segments[i], "end")
            start = self._seg_point(sketch, segments[nxt], "start")
            assert math.hypot(end[0] - start[0], end[1] - start[1]) <= tol

    def _seg_point(self, sketch: Sketch, segment: LoopSegment, which: str) -> tuple[float, float]:
        entity = sketch.get(segment.entity_id)
        if entity.kind == "line":
            start_id = entity.p2 if segment.reversed else entity.p1
            end_id = entity.p1 if segment.reversed else entity.p2
        elif entity.kind == "circle":
            return (sketch.get(entity.center).x, sketch.get(entity.center).y)
        else:
            start_id = entity.end if segment.reversed else entity.start
            end_id = entity.start if segment.reversed else entity.end
        pt = sketch.get(start_id if which == "start" else end_id)
        return (pt.x, pt.y)

    def test_clockwise_rectangle_normalized(self) -> None:
        s = _sketch()
        s.add_line_xy(0.0, 0.0, 0.0, 4.0)
        s.add_line_xy(0.0, 4.0, 4.0, 4.0)
        s.add_line_xy(4.0, 4.0, 4.0, 0.0)
        s.add_line_xy(4.0, 0.0, 0.0, 0.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        outer = ps.profiles[0].outer
        assert outer.area == pytest.approx(16.0, rel=1e-9)
        self._assert_loop_chained(s, outer)

    def test_clockwise_l_shape_normalized(self) -> None:
        s = _sketch()
        s.add_line_xy(0.0, 0.0, 0.0, 6.0)
        s.add_line_xy(0.0, 6.0, 4.0, 6.0)
        s.add_line_xy(4.0, 6.0, 4.0, 4.0)
        s.add_line_xy(4.0, 4.0, 10.0, 4.0)
        s.add_line_xy(10.0, 4.0, 10.0, 0.0)
        s.add_line_xy(10.0, 0.0, 0.0, 0.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        profile = ps.profiles[0]
        assert profile.outer.area == pytest.approx(48.0)
        assert profile.area == pytest.approx(48.0)
        faces = sketch_to_faces(s)
        assert len(faces) == 1 and faces[0].isValid()
        self._assert_loop_chained(s, profile.outer)

    def test_clockwise_rectangle_face_valid(self) -> None:
        s = _sketch()
        s.add_line_xy(0.0, 0.0, 0.0, 4.0)
        s.add_line_xy(0.0, 4.0, 4.0, 4.0)
        s.add_line_xy(4.0, 4.0, 4.0, 0.0)
        s.add_line_xy(4.0, 0.0, 0.0, 0.0)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(16.0)

    def _rounded_rect_hole_helpers(self) -> Sketch:
        s = _sketch()
        r = 5.0
        m = r * math.cos(math.pi / 4.0)
        s.add_line_xy(r, 0.0, 40.0 - r, 0.0)
        s.add_arc_3pt((40.0 - r, 0.0), (40.0 - r + m, r - m), (40.0, r))
        s.add_line_xy(40.0, r, 40.0, 30.0 - r)
        s.add_arc_3pt((40.0, 30.0 - r), (40.0 - r + m, 30.0 - r + m), (40.0 - r, 30.0))
        s.add_line_xy(40.0 - r, 30.0, r, 30.0)
        s.add_arc_3pt((r, 30.0), (r - m, 30.0 - r + m), (0.0, 30.0 - r))
        s.add_line_xy(0.0, 30.0 - r, 0.0, r)
        s.add_arc_3pt((0.0, r), (r - m, r - m), (r, 0.0))
        return s

    def test_rounded_rect_with_big_hole_shuffled_100(self) -> None:
        import random

        hole_r = 0.9 * 15.0
        rect_area = 40.0 * 30.0 - (4.0 - math.pi) * 25.0
        expected_area = rect_area - math.pi * hole_r * hole_r
        r = 5.0
        m = r * math.cos(math.pi / 4.0)
        elements: list[tuple[str, tuple]] = [
                ("line", (r, 0.0, 40.0 - r, 0.0)),
                ("arc", ((40.0 - r, 0.0), (40.0 - r + m, r - m), (40.0, r))),
                ("line", (40.0, r, 40.0, 30.0 - r)),
                ("arc", ((40.0, 30.0 - r), (40.0 - r + m, 30.0 - r + m), (40.0 - r, 30.0))),
                ("line", (40.0 - r, 30.0, r, 30.0)),
                ("arc", ((r, 30.0), (r - m, 30.0 - r + m), (0.0, 30.0 - r))),
                ("line", (0.0, 30.0 - r, 0.0, r)),
                ("arc", ((0.0, r), (r - m, r - m), (r, 0.0))),
                ("circle", (20.0, 15.0, hole_r)),
        ]
        for seed in range(100):
            s = _sketch()
            order = list(range(len(elements)))
            random.Random(seed).shuffle(order)
            for idx in order:
                kind, args = elements[idx]
                if kind == "line":
                    s.add_line_xy(*args)
                elif kind == "arc":
                    a, mid, b = args
                    s.add_arc_3pt(a, mid, b)
                else:
                    s.add_circle_xy(*args)
            ps = find_profiles(s)
            assert len(ps.profiles) == 1, f"seed {seed}"
            profile = ps.profiles[0]
            assert len(profile.holes) == 1, f"seed {seed}"
            assert profile.area == pytest.approx(expected_area, rel=1e-9), f"seed {seed}"
            faces = sketch_to_faces(s)
            assert len(faces) == 1 and faces[0].isValid(), f"seed {seed}"
            for loop in [profile.outer, *profile.holes]:
                self._assert_loop_chained(s, loop)


class TestPerformance:
    def test_200_segments_plus_10_circles_under_5s(self) -> None:
        import time

        s = _sketch()
        pts = [s.add_point(float(i), 0.0) for i in range(201)]
        for p1, p2 in zip(pts, pts[1:]):
            s.add_line(p1, p2)
        right_top = s.add_point(200.0, 60.0)
        left_top = s.add_point(0.0, 60.0)
        s.add_line(pts[-1], right_top)
        s.add_line(right_top, left_top)
        s.add_line(left_top, pts[0])
        for k in range(10):
            s.add_circle_xy(float(k) * 300.0, 100.0, 5.0)
        start = time.perf_counter()
        ps = find_profiles(s)
        elapsed = time.perf_counter() - start
        assert len(ps.profiles) == 11
        polygon = next(p for p in ps.profiles if not p.outer.is_circle)
        assert polygon.outer.area == pytest.approx(12000.0)
        assert elapsed < 5.0
