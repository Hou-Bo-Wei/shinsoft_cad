"""Tests for tol-driven chaining, endpoint snapping and tol validation."""

from __future__ import annotations

import math

import pytest

from shincad.sketch.errors import SketchError, SketchProfileError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import find_profiles, profile_to_face, sketch_to_faces


def _sketch() -> Sketch:
    return Sketch(SketchPlane.named("top"))


def _gap_rect(g: float) -> Sketch:
    """10 x 6 rectangle with a gap ``g`` between the bottom line and the right line."""
    s = _sketch()
    s.add_line_xy(0.0, 0.0, 10.0, 0.0)
    s.add_line_xy(10.0 + g, 0.0, 10.0, 6.0)
    s.add_line_xy(10.0, 6.0, 0.0, 6.0)
    s.add_line_xy(0.0, 6.0, 0.0, 0.0)
    return s


def _half_disc_with_gap(g: float) -> Sketch:
    """Half disc r=10 (area 50*pi) with a gap ``g`` on the diameter line.

    Arc endpoints must be equidistant from the center, so the gap is placed at
    the ``(20, 0)`` end of the diameter line; the arc keeps exact endpoints and
    the line's end is pulled back by ``g``.
    """
    s = _sketch()
    s.add_arc_3pt((20.0, 0.0), (10.0, 10.0), (0.0, 0.0))
    s.add_line_xy(0.0, 0.0, 20.0 - g, 0.0)
    return s


def _rounded_rect_with_gap(g: float) -> Sketch:
    """12 x 8 rounded rectangle (fillet r=2, area 80 + 4*pi) with a gap ``g``.

    The gap sits between the bottom line's right end ``(10 + g, 0)`` and the
    bottom-right fillet arc's start ``(10, 0)``.
    """
    s = _sketch()
    d = math.sqrt(2.0)  # r/sqrt(2) offset along the 45 deg fillet diagonals
    s.add_line_xy(2.0, 0.0, 10.0 + g, 0.0)  # bottom (gap on right end)
    s.add_line_xy(12.0, 6.0, 12.0, 2.0)  # right
    s.add_line_xy(10.0, 8.0, 2.0, 8.0)  # top
    s.add_line_xy(0.0, 2.0, 0.0, 6.0)  # left
    s.add_arc_3pt((10.0, 0.0), (10.0 + d, 2.0 - d), (12.0, 2.0))  # BR
    s.add_arc_3pt((12.0, 6.0), (10.0 + d, 6.0 + d), (10.0, 8.0))  # TR
    s.add_arc_3pt((2.0, 8.0), (2.0 - d, 6.0 + d), (0.0, 6.0))  # TL
    s.add_arc_3pt((0.0, 2.0), (2.0 - d, 2.0 - d), (2.0, 0.0))  # BL
    return s


def _rect_with_circle_hole(g: float) -> Sketch:
    """Gap rectangle plus a circular hole (circles have no endpoints to snap)."""
    s = _gap_rect(g)
    s.add_circle_xy(5.0, 3.0, 2.0)
    return s


BAD_TOLS = [None, "0.001", True, False, float("nan"), float("inf"), 0.0, -1e-6, 2.0]


class TestDefaultTolSmallGaps:
    @pytest.mark.parametrize("g", [3e-7, 5e-7, 9e-7])
    def test_gap_within_default_tol_builds_face(self, g: float) -> None:
        s = _gap_rect(g)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.open_entities == []
        face = sketch_to_faces(s)[0]
        assert face.isValid()
        assert face.Area() == pytest.approx(60.0, abs=1e-6)
        # bottom line is walked first, so the gap corner snaps to the ideal (10, 0)
        y0_xs = [v.X for edge in face.Edges() for v in edge.Vertices() if abs(v.Y) < 1e-9]
        assert max(y0_xs) == pytest.approx(10.0, abs=1e-9)

    def test_gap_larger_than_default_tol_raises(self) -> None:
        s = _gap_rect(5e-6)
        ps = find_profiles(s)
        assert ps.profiles == []
        assert ps.open_entities
        with pytest.raises(SketchProfileError, match="未頭尾相接"):
            sketch_to_faces(s)


class TestCustomTol:
    def test_large_tol_accepts_large_gap(self) -> None:
        s = _gap_rect(5e-4)
        ps = find_profiles(s, tol=1e-3)
        assert len(ps.profiles) == 1
        assert ps.open_entities == []
        face = sketch_to_faces(s, tol=1e-3)[0]
        assert face.isValid()
        assert face.Area() == pytest.approx(60.0, rel=1e-3)

    def test_gap_beyond_custom_tol_raises(self) -> None:
        s = _gap_rect(2e-3)
        with pytest.raises(SketchProfileError, match="未頭尾相接"):
            sketch_to_faces(s, tol=1e-3)


class TestArcEndpointSnap:
    def test_half_disc_arc_to_line_gap(self) -> None:
        s = _half_disc_with_gap(5e-7)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.open_entities == []
        face = sketch_to_faces(s)[0]
        assert face.isValid()
        assert face.Area() == pytest.approx(50.0 * math.pi, rel=1e-6)

    def test_rounded_rect_gap_snaps(self) -> None:
        s = _rounded_rect_with_gap(5e-7)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.open_entities == []
        face = sketch_to_faces(s)[0]
        assert face.isValid()
        assert face.Area() == pytest.approx(80.0 + 4.0 * math.pi, rel=1e-6)


class TestHoleFace:
    def test_gap_rect_with_circle_hole(self) -> None:
        s = _rect_with_circle_hole(5e-7)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        face = faces[0]
        assert face.isValid()
        assert face.Area() == pytest.approx(60.0 - 4.0 * math.pi, rel=1e-6)
        profile = find_profiles(s).profiles[0]
        assert len(profile.holes) == 1
        assert profile.holes[0].is_circle


class TestBadTolRaises:
    @pytest.mark.parametrize("bad", BAD_TOLS)
    @pytest.mark.parametrize("call", ["find", "face", "faces"])
    def test_bad_tol_raises_sketch_error(self, bad, call: str) -> None:
        s = _gap_rect(5e-7)
        if call == "find":
            with pytest.raises(SketchError, match="tol"):
                find_profiles(s, tol=bad)
        elif call == "face":
            profile = find_profiles(s).profiles[0]
            with pytest.raises(SketchError, match="tol"):
                profile_to_face(profile, s, tol=bad)
        else:
            with pytest.raises(SketchError, match="tol"):
                sketch_to_faces(s, tol=bad)