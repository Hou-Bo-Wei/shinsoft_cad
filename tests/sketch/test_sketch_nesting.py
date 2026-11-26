"""Exact geometric nesting tests for find_profiles: hole/island decisions.

These cases would be misjudged by sampling-based interior probes (the old
implementation); they require the exact anchor + analytic ray-parity nesting.
"""

from __future__ import annotations

import math
import random
import time

import pytest

from shincad.sketch.errors import SketchProfileError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import find_profiles, profile_to_face


def _sketch() -> Sketch:
    return Sketch(SketchPlane.named("top"))


class TestTightNesting:
    """Circle hole almost touching the outer contour (gap far below sampling eps)."""

    @pytest.mark.parametrize("radius", [4.99999, 4.9999999])
    def test_circle_hole_near_rect_edge(self, radius: float) -> None:
        s = _sketch()
        s.add_rectangle(-5.0, -5.0, 5.0, 5.0)
        s.add_circle_xy(0.0, 0.0, radius)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert len(ps.profiles[0].holes) == 1
        assert ps.profiles[0].area == pytest.approx(100.0 - math.pi * radius**2, rel=1e-9)

    def test_concentric_circles_gap_1e_minus_6(self) -> None:
        s = _sketch()
        s.add_circle_xy(0.0, 0.0, 5.0)
        s.add_circle_xy(0.0, 0.0, 4.999999)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert len(ps.profiles[0].holes) == 1
        assert ps.profiles[0].area == pytest.approx(math.pi * 25.0 - math.pi * 4.999999**2, rel=1e-9)


class TestNearlyCoincidentRect:
    """Rect hole offset 1e-6 from the outer rect on every side."""

    def test_rect_hole_offset_1e_minus_6(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 2.0, 2.0)
        s.add_rectangle(1e-6, 1e-6, 2.0 - 1e-6, 2.0 - 1e-6)
        ps = find_profiles(s, 1e-9)
        assert len(ps.profiles) == 1
        assert len(ps.profiles[0].holes) == 1
        expected = 4.0 - (2.0 - 2e-6) ** 2
        assert ps.profiles[0].area == pytest.approx(expected, rel=1e-9)


class TestSemicircleHoles:
    """Half-disc outer contour with a circle hole hugging either boundary."""

    @pytest.mark.parametrize("hole_y", [1.000001, 3.999999])
    def test_semiscircle_with_circle_hole(self, hole_y: float) -> None:
        s = _sketch()
        s.add_arc_3pt((-5.0, 0.0), (0.0, 5.0), (5.0, 0.0))
        s.add_line_xy(5.0, 0.0, -5.0, 0.0)
        s.add_circle_xy(0.0, hole_y, 1.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert len(ps.profiles[0].holes) == 1
        assert ps.profiles[0].outer.area == pytest.approx(12.5 * math.pi, rel=1e-9)
        assert ps.profiles[0].area == pytest.approx(12.5 * math.pi - math.pi, rel=1e-9)


class TestContactRaises:
    """Tangent or overlapping contours must raise, including exact tangency."""

    @pytest.mark.parametrize(
        "case",
        [
            "circle_tangent_rect",
            "circles_external_tangent",
            "circles_overlapping",
        ],
    )
    def test_contact_raises(self, case: str) -> None:
        s = _sketch()
        if case == "circle_tangent_rect":
            s.add_rectangle(-5.0, -5.0, 5.0, 5.0)
            s.add_circle_xy(4.0, 0.0, 1.0)
        elif case == "circles_external_tangent":
            s.add_circle_xy(0.0, 0.0, 2.0)
            s.add_circle_xy(5.0, 0.0, 3.0)
        else:
            s.add_circle_xy(0.0, 0.0, 2.0)
            s.add_circle_xy(3.0, 0.0, 2.0)
        with pytest.raises(SketchProfileError, match="相交或接觸"):
            find_profiles(s)


class TestIslandWithCircle:
    """Circle rim nested inside a circle hole becomes an island profile."""

    def test_circle_island_in_circle_hole(self) -> None:
        s = _sketch()
        s.add_rectangle(-5.0, -5.0, 5.0, 5.0)
        s.add_circle_xy(0.0, 0.0, 3.0)
        s.add_circle_xy(0.0, 0.0, 1.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 2
        ring = next(p for p in ps.profiles if p.holes)
        island = next(p for p in ps.profiles if not p.holes)
        assert ring.outer.area == pytest.approx(100.0, rel=1e-9)
        assert len(ring.holes) == 1
        assert ring.holes[0].area == pytest.approx(9.0 * math.pi, rel=1e-9)
        assert ring.area == pytest.approx(100.0 - 9.0 * math.pi, rel=1e-9)
        assert island.outer.area == pytest.approx(math.pi, rel=1e-9)
        assert island.outer.is_circle
        assert len(island.outer.segments) == 1


class TestFiftyHoles:
    """50-hole plate: exact areas and find_profiles time budget."""

    def test_fifty_circle_holes(self) -> None:
        s = _sketch()
        s.add_rectangle(-25.0, -25.0, 25.0, 25.0)
        for row in range(5):
            for col in range(10):
                s.add_circle_xy(-22.5 + 5.0 * col, -20.0 + 10.0 * row, 1.0)
        t0 = time.perf_counter()
        ps = find_profiles(s)
        elapsed = time.perf_counter() - t0
        assert elapsed < 3.0
        assert len(ps.profiles) == 1
        assert len(ps.profiles[0].holes) == 50
        assert ps.profiles[0].area == pytest.approx(2500.0 - 50.0 * math.pi, rel=1e-9)


class TestRandomBatch:
    """Random rectangles with nested circles: area parity with CadQuery faces."""

    def test_random_batch_80(self) -> None:
        rng = random.Random(99)
        for case in range(80):
            s = _sketch()
            w = rng.uniform(8.0, 30.0)
            h = rng.uniform(8.0, 30.0)
            s.add_rectangle(0.0, 0.0, w, h)
            n = rng.randint(1, 4)
            placed: list[tuple[float, float, float]] = []
            for _ in range(n):
                r = rng.uniform(0.3, 1.2)
                for _attempt in range(200):
                    cx = rng.uniform(r + 1e-3, w - r - 1e-3)
                    cy = rng.uniform(r + 1e-3, h - r - 1e-3)
                    if all(
                        math.hypot(cx - px, cy - py) >= r + pr + 0.1
                        for px, py, pr in placed
                    ):
                        placed.append((cx, cy, r))
                        s.add_circle_xy(cx, cy, r)
                        break
                else:
                    pytest.fail(f"case {case}: no circle placement after 200 attempts")
            expected = w * h - sum(math.pi * r * r for _, _, r in placed)
            ps = find_profiles(s)
            assert len(ps.profiles) == 1, f"case {case}"
            profile = ps.profiles[0]
            assert len(profile.holes) == len(placed), f"case {case}"
            assert profile.area == pytest.approx(expected, rel=1e-9), f"case {case}"
            face = profile_to_face(profile, s)
            assert face.Area() == pytest.approx(expected, rel=1e-9), f"case {case}"
