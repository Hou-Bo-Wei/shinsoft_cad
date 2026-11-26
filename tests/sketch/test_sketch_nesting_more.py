"""Extended nesting cases: square islands, arc orientation, outside shapes, random batch."""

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


class TestSquareIslandInHole:
    """Layers: outer rect, circle hole, square island, deeper holes and islands."""

    def test_three_layers_island_without_hole(self) -> None:
        s = _sketch()
        s.add_rectangle(-5.0, -5.0, 5.0, 5.0)
        s.add_circle_xy(0.0, 0.0, 3.0)
        s.add_rectangle(-1.0, -1.0, 1.0, 1.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 2
        ring = next(p for p in ps.profiles if p.holes)
        island = next(p for p in ps.profiles if not p.holes)
        assert ring.outer.area == pytest.approx(100.0, rel=1e-9)
        assert len(ring.holes) == 1
        assert ring.holes[0].area == pytest.approx(9.0 * math.pi, rel=1e-9)
        assert ring.area == pytest.approx(100.0 - 9.0 * math.pi, rel=1e-9)
        assert island.outer.area == pytest.approx(4.0, rel=1e-9)
        assert island.area == pytest.approx(4.0, rel=1e-9)
        for p in ps.profiles:
            face = profile_to_face(p, s)
            assert face.isValid()
            assert face.Area() == pytest.approx(p.area, rel=1e-9)

    def test_four_layers_island_with_hole(self) -> None:
        s = _sketch()
        s.add_rectangle(-5.0, -5.0, 5.0, 5.0)
        s.add_circle_xy(0.0, 0.0, 3.0)
        s.add_rectangle(-1.0, -1.0, 1.0, 1.0)
        s.add_circle_xy(0.0, 0.0, 0.3)
        ps = find_profiles(s)
        assert len(ps.profiles) == 2
        island = next(p for p in ps.profiles if len(p.holes) == 1 and p.outer.area < 10.0)
        ring = next(p for p in ps.profiles if len(p.holes) == 1 and p.outer.area >= 10.0)
        assert island.outer.area == pytest.approx(4.0, rel=1e-9)
        assert island.holes[0].area == pytest.approx(0.09 * math.pi, rel=1e-9)
        assert island.area == pytest.approx(4.0 - 0.09 * math.pi, rel=1e-9)
        assert ring.holes[0].area == pytest.approx(9.0 * math.pi, rel=1e-9)
        assert ring.area == pytest.approx(100.0 - 9.0 * math.pi, rel=1e-9)
        for p in ps.profiles:
            face = profile_to_face(p, s)
            assert face.isValid()
            assert face.Area() == pytest.approx(p.area, rel=1e-9)

    def test_five_layers_three_profiles(self) -> None:
        s = _sketch()
        s.add_rectangle(-5.0, -5.0, 5.0, 5.0)
        s.add_circle_xy(0.0, 0.0, 3.0)
        s.add_rectangle(-1.0, -1.0, 1.0, 1.0)
        s.add_circle_xy(0.0, 0.0, 0.3)
        s.add_rectangle(-0.1, -0.1, 0.1, 0.1)
        ps = find_profiles(s)
        assert len(ps.profiles) == 3
        ring = next(p for p in ps.profiles if len(p.holes) == 1 and p.holes[0].area > 10.0)
        island = next(p for p in ps.profiles if len(p.holes) == 1 and p.holes[0].area <= 1.0)
        core = next(p for p in ps.profiles if not p.holes)
        assert island.outer.area == pytest.approx(4.0, rel=1e-9)
        assert island.holes[0].area == pytest.approx(0.09 * math.pi, rel=1e-9)
        assert island.area == pytest.approx(4.0 - 0.09 * math.pi, rel=1e-9)
        assert core.outer.area == pytest.approx(0.04, rel=1e-9)
        assert core.area == pytest.approx(0.04, rel=1e-9)
        assert ring.area == pytest.approx(100.0 - 9.0 * math.pi, rel=1e-9)
        for p in ps.profiles:
            face = profile_to_face(p, s)
            assert face.isValid()
            assert face.Area() == pytest.approx(p.area, rel=1e-9)


class TestSemicircleOrientation:
    """Half-disc (r=5) built in four different orders; every build finds the plate."""

    @pytest.mark.parametrize(
        "ccw,line_first,line_reversed",
        [(True, False, False), (False, False, False), (True, True, False), (True, False, True)],
    )
    def test_four_build_orders_two_holes(
        self, ccw: bool, line_first: bool, line_reversed: bool
    ) -> None:
        s = _sketch()
        if line_first:
            args = ((5.0, 0.0), (0.0, 5.0), (-5.0, 0.0)) if ccw else ((-5.0, 0.0), (0.0, 5.0), (5.0, 0.0))
            line = (-5.0, 0.0, 5.0, 0.0) if not line_reversed else (5.0, 0.0, -5.0, 0.0)
            s.add_line_xy(*line)
            s.add_arc_3pt(*args)
        else:
            args = ((-5.0, 0.0), (0.0, 5.0), (5.0, 0.0)) if ccw else ((5.0, 0.0), (0.0, 5.0), (-5.0, 0.0))
            line = (5.0, 0.0, -5.0, 0.0) if not line_reversed else (-5.0, 0.0, 5.0, 0.0)
            s.add_arc_3pt(*args)
            s.add_line_xy(*line)
        s.add_circle_xy(0.0, 2.0, 0.5)
        s.add_rectangle(-1.5, 0.3, 1.5, 1.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        profile = ps.profiles[0]
        assert len(profile.holes) == 2
        expected = 12.5 * math.pi - 0.25 * math.pi - 2.1
        assert profile.area == pytest.approx(expected, rel=1e-9)
        face = profile_to_face(profile, s)
        assert face.isValid()
        assert face.Area() == pytest.approx(expected, rel=1e-9)


class TestDisconnectedProfiles:
    """A shape placed outside the main contour is an independent profile."""

    def test_circle_beside_square(self) -> None:
        s = _sketch()
        s.add_rectangle(-5.0, -5.0, 5.0, 5.0)
        s.add_circle_xy(10.0, 0.0, 1.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 2
        assert all(not p.holes for p in ps.profiles)
        areas = sorted(p.area for p in ps.profiles)
        assert areas == pytest.approx(sorted([100.0, math.pi]), rel=1e-9)
        for p in ps.profiles:
            face = profile_to_face(p, s)
            assert face.isValid()
            assert face.Area() == pytest.approx(p.area, rel=1e-9)


class TestContactStillRaises:
    """Shapes that truly cross or touch, even at ~1e-10, must raise."""

    def test_circle_barely_crosses_rect_edge(self) -> None:
        s = _sketch()
        s.add_rectangle(-2.0, -1.0, 2.0, 1.0)
        s.add_circle_xy(0.0, 1.0 + 1e-10, 0.5)
        with pytest.raises(SketchProfileError, match="相交或接觸"):
            find_profiles(s)

    def test_adjacent_rects_share_edge(self) -> None:
        s = _sketch()
        s.add_rectangle(-2.0, -1.0, 0.0, 1.0)
        s.add_rectangle(0.0, -1.0, 2.0, 1.0)
        with pytest.raises(SketchProfileError):
            find_profiles(s)

    def test_circle_over_apex_of_arc_plate(self) -> None:
        s = _sketch()
        s.add_arc_3pt((-5.0, 0.0), (0.0, 5.0), (5.0, 0.0))
        s.add_line_xy(5.0, 0.0, -5.0, 0.0)
        s.add_circle_xy(0.0, 5.0, 1.0)
        with pytest.raises(SketchProfileError, match="相交或接觸"):
            find_profiles(s)


class TestTwoHundredHoles:
    """200-hole plate: find_profiles finishes in under 8 seconds with exact area."""

    def test_two_hundred_circle_holes(self) -> None:
        s = _sketch()
        s.add_rectangle(-50.0, -50.0, 50.0, 50.0)
        count = 0
        for row in range(20):
            offset = 2.0 if row % 2 else 0.0
            for col in range(10):
                s.add_circle_xy(-47.5 + 10.0 * col + offset, -47.5 + 5.0 * row, 2.0)
                count += 1
        assert count == 200
        start = time.perf_counter()
        ps = find_profiles(s)
        elapsed = time.perf_counter() - start
        assert len(ps.profiles) == 1
        assert len(ps.profiles[0].holes) == 200
        assert ps.profiles[0].area == pytest.approx(10000.0 - 800.0 * math.pi, rel=1e-9)
        assert elapsed < 8.0


class TestRandomMixedBatch:
    """Random outer circle/rect with disjoint holes and outside circles, seed 2025."""

    def test_random_batch_80_cases(self) -> None:
        rng = random.Random(2025)
        for case in range(80):
            s = _sketch()
            outer_circle = rng.random() < 0.5
            if outer_circle:
                R = rng.uniform(15.0, 40.0)
                s.add_circle_xy(0.0, 0.0, R)
                outer_area = math.pi * R * R

                def fits(cx, cy, half_ext, gap, R=R):
                    return math.hypot(cx, cy) + half_ext + gap <= R

                def clear_of_outer(px, py, r, m, R=R):
                    return math.hypot(px, py) >= R + r + m
            else:
                w = rng.uniform(15.0, 40.0)
                h = rng.uniform(15.0, 40.0)
                x0 = rng.uniform(-40.0, -15.0)
                y0 = rng.uniform(-40.0, -15.0)
                s.add_rectangle(x0, y0, x0 + w, y0 + h)
                outer_area = w * h

                def fits(cx, cy, half_ext, gap, x0=x0, y0=y0, w=w, h=h):
                    return (
                        cx - half_ext - gap >= x0
                        and cx + half_ext + gap <= x0 + w
                        and cy - half_ext - gap >= y0
                        and cy + half_ext + gap <= y0 + h
                    )

                def clear_of_outer(px, py, r, m, x0=x0, y0=y0, w=w, h=h):
                    return (
                        px + r <= x0 - m
                        or px - r >= x0 + w + m
                        or py + r <= y0 - m
                        or py - r >= y0 + h + m
                    )

            placed: list[tuple] = []
            for _ in range(rng.randint(1, 6)):
                if rng.random() < 0.5:
                    for _attempt in range(300):
                        gap = rng.uniform(0.05, 2.0)
                        r = rng.uniform(0.4, 2.5)
                        px = rng.uniform(-45.0, 45.0)
                        py = rng.uniform(-45.0, 45.0)
                        if not fits(px, py, 0.0, r + gap):
                            continue
                        if any(
                            math.hypot(px - q[1], py - q[2]) < r + q[3] + gap
                            for q in placed
                        ):
                            continue
                        s.add_circle_xy(px, py, r)
                        placed.append(("c", px, py, r))
                        break
                    else:
                        pytest.fail(f"case {case}: circle placement failed")
                else:
                    for _attempt in range(300):
                        gap = rng.uniform(0.05, 2.0)
                        hw = rng.uniform(0.4, 2.5)
                        hh = rng.uniform(0.4, 2.5)
                        px = rng.uniform(-45.0, 45.0)
                        py = rng.uniform(-45.0, 45.0)
                        if not fits(px, py, max(hw, hh), gap):
                            continue
                        clash = False
                        for q in placed:
                            if q[0] == "r":
                                qx, qy, qhw, qhh = q[1], q[2], q[3], q[4]
                                gx = max(qx - qhw, px - hw) - min(qx + qhw, px + hw)
                                gy = max(qy - qhh, py - hh) - min(qy + qhh, py + hh)
                                if math.hypot(max(gx, 0.0), max(gy, 0.0)) < gap:
                                    clash = True
                                    break
                            else:
                                qx, qy, qr = q[1], q[2], q[3]
                                dx = max(abs(px - qx) - hw, 0.0)
                                dy = max(abs(py - qy) - hh, 0.0)
                                if math.hypot(dx, dy) < qr + gap:
                                    clash = True
                                    break
                        if clash:
                            continue
                        s.add_rectangle(px - hw, py - hh, px + hw, py + hh)
                        placed.append(("r", px, py, hw, hh))
                        break
                    else:
                        pytest.fail(f"case {case}: rect placement failed")

            out_placed = 0
            outside: list[tuple] = []
            for _ in range(rng.randint(0, 2)):
                for _attempt in range(300):
                    r = rng.uniform(0.5, 2.0)
                    px = rng.uniform(-100.0, 100.0)
                    py = rng.uniform(-100.0, 100.0)
                    if not clear_of_outer(px, py, r, 0.5):
                        continue
                    if any(
                        math.hypot(px - q[1], py - q[2]) < r + q[3] + 0.5
                        for q in outside
                    ):
                        continue
                    s.add_circle_xy(px, py, r)
                    outside.append(("c", px, py, r))
                    out_placed += 1
                    break
                else:
                    pytest.fail(f"case {case}: outside circle placement failed")

            ps = find_profiles(s)
            expected_total = 1 + out_placed
            assert len(ps.profiles) == expected_total, f"case {case}"
            holey = [p for p in ps.profiles if p.holes]
            assert len(holey) == 1, f"case {case}"
            main = holey[0]
            assert len(main.holes) == len(placed), f"case {case}"
            hole_area = sum(
                math.pi * q[3] ** 2 if q[0] == "c" else 4.0 * q[3] * q[4] for q in placed
            )
            assert main.area == pytest.approx(outer_area - hole_area, rel=1e-9), f"case {case}"
            face = profile_to_face(main, s)
            assert face.isValid()
            assert face.Area() == pytest.approx(outer_area - hole_area, rel=1e-9), f"case {case}"
