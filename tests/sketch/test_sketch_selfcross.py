"""Tests for adjacent-segment self-intersection checks in sketch loop validation.

Error cases (E*) must raise SketchProfileError with 「自交」 from find_profiles;
valid cases (V*) must find exactly one profile with the expected area and
succed at sketch_to_faces.
"""

from __future__ import annotations

import math
import random

import pytest

from shincad.sketch.errors import SketchProfileError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import find_profiles, sketch_to_faces


def _sketch() -> Sketch:
    return Sketch(SketchPlane.named("top"))


def _ln(s: Sketch, x1: float, y1: float, x2: float, y2: float) -> str:
    return s.add_line_xy(x1, y1, x2, y2)[0]


def _arc_polar(
    s: Sketch, cx: float, cy: float, r: float, deg0: float, sweep_deg: float
) -> str:
    a0 = math.radians(deg0)
    a1 = a0 + math.radians(sweep_deg)
    cid = s.add_point(cx, cy)
    st = s.add_point(cx + r * math.cos(a0), cy + r * math.sin(a0))
    en = s.add_point(cx + r * math.cos(a1), cy + r * math.sin(a1))
    return s.add_arc(cid, st, en)[0]


# ---------------------------------------------------------------- error cases


class TestAdjacentSelfCrossErrors:
    def test_e1_arc_270_crosses_chords(self) -> None:
        # 270 deg arc bulging left, then a long vertical chord and a return
        # line that cross the arc away from both junctions.
        s = _sketch()
        _arc_polar(s, 0.0, 0.0, 1.0, 0.0, 270.0)
        _ln(s, 0.0, -1.0, 0.0, 3.0)
        _ln(s, 0.0, 3.0, 1.0, 0.0)
        with pytest.raises(SketchProfileError, match="自交"):
            find_profiles(s)

    def test_e2_line_folds_back_collinear(self) -> None:
        # line doubles back over its own start segment (1 mm collinear overlap),
        # then a small arc closes the loop back at (0,0)
        s = _sketch()
        _ln(s, 0.0, 0.0, 2.0, 0.0)
        _ln(s, 2.0, 0.0, 1.0, 0.0)
        s.add_arc_3pt((1.0, 0.0), (0.5, -0.05), (0.0, 0.0))
        with pytest.raises(SketchProfileError, match="自交"):
            find_profiles(s)

    def test_e3_two_arcs_cross_away_from_junction(self) -> None:
        # circle r=1 at (0,0) and circle r=sqrt(1.36) at (0.6,0) cross at (0,1)
        # (the junction) and at (0,-1) (away from junction -> error)
        s = _sketch()
        _arc_polar(s, 0.0, 0.0, 1.0, -100.0, 190.0)
        r2 = math.sqrt(1.36)
        a0c = math.degrees(math.atan2(1.0, -0.6))
        sweep2 = (260.0 - a0c) % 360.0
        _arc_polar(s, 0.6, 0.0, r2, a0c, sweep2)
        _ln(
            s,
            0.3974931658793158, -1.1484733266969755,
            -0.1736481776669303, -0.984807753012208,
        )
        with pytest.raises(SketchProfileError, match="自交"):
            find_profiles(s)

    def test_e4_line_crosses_arc_not_at_junction(self) -> None:
        # quarter arc (2,0)->(0,2); long line (0,2)->(3,-1) crosses the arc
        # again at (2,0), which is NOT a junction of that adjacent pair
        s = _sketch()
        _arc_polar(s, 0.0, 0.0, 2.0, 0.0, 90.0)
        _ln(s, 0.0, 2.0, 3.0, -1.0)
        _ln(s, 3.0, -1.0, 2.0, 0.0)
        with pytest.raises(SketchProfileError, match="自交"):
            find_profiles(s)

    def test_e5_concentric_same_radius_sweep_overlap(self) -> None:
        # two concentric same-radius arcs sharing junction at 90 deg; second
        # arc sweeps around past 0 deg overlapping the first arc's span
        s = _sketch()
        _arc_polar(s, 0.0, 0.0, 1.0, 0.0, 90.0)
        _arc_polar(s, 0.0, 0.0, 1.0, 90.0, 300.0)
        _ln(s, 0.8660254, 0.5, 1.0, 0.0)
        with pytest.raises(SketchProfileError, match="自交"):
            find_profiles(s)


# ---------------------------------------------------------------- valid cases


class TestAdjacentSelfCrossValid:
    def test_v1_rounded_rectangle(self) -> None:
        # rounded rectangle W=4 H=2 r=0.5, 8 entities chained around
        s = _sketch()
        _arc_polar(s, 1.5, -0.5, 0.5, 270.0, 90.0)  # BR: (1.5,-1) -> (2,-0.5)
        _ln(s, 2.0, -0.5, 2.0, 0.5)  # right edge up
        _arc_polar(s, 1.5, 0.5, 0.5, 0.0, 90.0)  # TR: (2,0.5) -> (1.5,1)
        _ln(s, 1.5, 1.0, -1.5, 1.0)  # top edge left
        _arc_polar(s, -1.5, 0.5, 0.5, 90.0, 90.0)  # TL: (-1.5,1) -> (-2,0.5)
        _ln(s, -2.0, 0.5, -2.0, -0.5)  # left edge down
        _arc_polar(s, -1.5, -0.5, 0.5, 180.0, 90.0)  # BL: (-2,-0.5) -> (-1.5,-1)
        _ln(s, -1.5, -1.0, 1.5, -1.0)  # bottom edge right
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(7.785398163, rel=1e-6)
        faces = sketch_to_faces(s)
        assert len(faces) == 1

    def test_v2_half_circle(self) -> None:
        s = _sketch()
        _arc_polar(s, 0.0, 0.0, 1.0, 180.0, 180.0)
        _ln(s, 1.0, 0.0, -1.0, 0.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(math.pi / 2.0, rel=1e-6)
        faces = sketch_to_faces(s)
        assert len(faces) == 1

    def test_v3_quarter_sector(self) -> None:
        s = _sketch()
        _arc_polar(s, 0.0, 0.0, 1.0, 0.0, 90.0)
        _ln(s, 0.0, 1.0, 0.0, 0.0)
        _ln(s, 0.0, 0.0, 1.0, 0.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(math.pi / 4.0, rel=1e-6)
        faces = sketch_to_faces(s)
        assert len(faces) == 1

    def test_v4_slot(self) -> None:
        # slot: two half circles connected by tangent lines
        s = _sketch()
        _arc_polar(s, 2.0, 0.0, 1.0, 270.0, 180.0)  # (2,-1)->(2,1) via (3,0)
        _ln(s, 2.0, 1.0, -2.0, 1.0)
        _arc_polar(s, -2.0, 0.0, 1.0, 90.0, 180.0)  # (-2,1)->(-2,-1) via (-3,0)
        _ln(s, -2.0, -1.0, 2.0, -1.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(11.141592654, rel=1e-6)
        faces = sketch_to_faces(s)
        assert len(faces) == 1

    def test_v5_angle_10deg(self) -> None:
        # flat triangular wedge, both arms from origin: base arc not needed
        a = math.radians(10.0)
        s = _sketch()
        _ln(s, 0.0, 0.0, 10.0, 0.0)
        _ln(s, 10.0 * math.cos(a), 10.0 * math.sin(a), 0.0, 0.0)
        _ln(s, 10.0, 0.0, 10.0 * math.cos(a), 10.0 * math.sin(a))
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(8.682408883, rel=1e-6)
        faces = sketch_to_faces(s)
        assert len(faces) == 1

    def test_v6_angle_170deg(self) -> None:
        # 170 deg obtuse wedge; acute angle at origin between the two arms
        a = math.radians(170.0)
        s = _sketch()
        _ln(s, 0.0, 0.0, 10.0, 0.0)
        _ln(s, 10.0 * math.cos(a), 10.0 * math.sin(a), 0.0, 0.0)
        _ln(s, 10.0, 0.0, 10.0 * math.cos(a), 10.0 * math.sin(a))
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(8.682408883, rel=1e-6)
        faces = sketch_to_faces(s)
        assert len(faces) == 1

    def test_v7_arc_and_chord_90deg(self) -> None:
        s = _sketch()
        _arc_polar(s, 0.0, 0.0, 2.0, 0.0, 90.0)
        _ln(s, 0.0, 2.0, 2.0, 0.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(1.141592654, rel=1e-6)
        faces = sketch_to_faces(s)
        assert len(faces) == 1


# ---------------------------------------------------------- random close-loop


class TestRandomClosedProfiles:
    def test_random_arc_line_loops(self) -> None:
        rng = random.Random(12345)
        for _ in range(120):
            s = _sketch()
            cx, cy = rng.uniform(-20, 20), rng.uniform(-20, 20)
            r = rng.uniform(1.0, 10.0)
            a0 = rng.uniform(0.0, 360.0)
            sweep = rng.uniform(10.0, 350.0)
            a1 = a0 + sweep
            p0 = (cx + r * math.cos(math.radians(a0)), cy + r * math.sin(math.radians(a0)))
            p1 = (cx + r * math.cos(math.radians(a1)), cy + r * math.sin(math.radians(a1)))
            mid_sweep = a0 + sweep * 0.5
            pm = (
                cx + r * math.cos(math.radians(mid_sweep)),
                cy + r * math.sin(math.radians(mid_sweep)),
            )
            s.add_arc_3pt(p0, pm, p1)
            far_x, far_y = rng.uniform(-30, 30), rng.uniform(-30, 30)
            _ln(s, p1[0], p1[1], far_x, far_y)
            _ln(s, far_x, far_y, p0[0], p0[1])
            try:
                ps = find_profiles(s)
            except SketchProfileError:
                continue
            faces = sketch_to_faces(s)
            assert len(faces) >= 1
            if ps.profiles:
                area = ps.profiles[0].area
                f_area = faces[0].Area()
                assert f_area == pytest.approx(area, rel=1e-6)
