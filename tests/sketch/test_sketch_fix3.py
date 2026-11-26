"""Regression tests for profile detection fixes 3a: collinear subdivisions,
adjacent collinear segments, junction gap gluing, tangent arcs, overlap gates,
large offsets, extreme values, zero-length lines, construction holes."""

from __future__ import annotations

import math
import random

import pytest

from shincad.sketch import Sketch, SketchPlane, find_profiles, profile_to_face, sketch_to_faces
from shincad.sketch.errors import SketchError, SketchProfileError


def _sketch() -> Sketch:
    return Sketch(SketchPlane.named("top"))


def _poly_sketch(pts: list[tuple[float, float]]) -> Sketch:
    sk = _sketch()
    ids = [sk.add_point(*p) for p in pts]
    for i in range(len(ids)):
        sk.add_line(ids[i], ids[(i + 1) % len(ids)])
    return sk


def _shoelace(pts: list[tuple[float, float]]) -> float:
    """Polygon area after translating the first vertex to the origin."""
    ox, oy = pts[0]
    shifted = [(x - ox, y - oy) for x, y in pts]
    acc = 0.0
    for i in range(len(shifted)):
        x1, y1 = shifted[i]
        x2, y2 = shifted[(i + 1) % len(shifted)]
        acc += x1 * y2 - x2 * y1
    return abs(acc) / 2.0


def _collinear_pts(
    rng: random.Random, offset_x: float, offset_y: float, subdiv_ts: list[float]
) -> list[tuple[float, float]]:
    """Hexagon with one slanted edge subdivided into collinear interior points."""
    a = (rng.uniform(0.0, 100.0), rng.uniform(0.0, 100.0))
    b = (a[0] + rng.uniform(20.0, 60.0), a[1] + rng.uniform(10.0, 40.0))
    pts = [a]
    for t in subdiv_ts:
        pts.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
    pts.append(b)
    pts.append((b[0] - 5.0, b[1] + 40.0))
    pts.append((a[0] - 5.0, a[1] + 40.0))
    return [(x + offset_x, y + offset_y) for x, y in pts]


class TestCollinearEdgeSubdivisions:
    """H1: lerp points on one edge must not be treated as collinear overlaps."""

    def test_fixed_7_point_case(self) -> None:
        pts = [
            (3.4525830151341586, 24.273997354306765),
            (15.824937210695168, 29.621303887805936),
            (31.42664301583233, 36.3643296747232),
            (37.83029827439982, 39.13197656400316),
            (55.34875291730627, 46.703417333329995),
            (50.34875291730627, 86.70341733333),
            (-1.5474169848658414, 64.27399735430677),
        ]
        expected = _shoelace(pts)
        ps = find_profiles(_poly_sketch(pts))
        assert len(ps.profiles) == 1
        assert ps.open_entities == []
        assert ps.profiles[0].area == pytest.approx(expected, rel=1e-12)
        faces = sketch_to_faces(_poly_sketch(pts))
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(expected, rel=1e-6)

    def test_300_random_slanted_edge_subdivisions(self) -> None:
        rng = random.Random(1)
        for _ in range(300):
            pts = _collinear_pts(rng, 0.0, 0.0, sorted(rng.uniform(0.1, 0.9) for _ in range(3)))
            expected = _shoelace(pts)
            ps = find_profiles(_poly_sketch(pts))
            assert len(ps.profiles) == 1
            assert ps.profiles[0].area == pytest.approx(expected, rel=1e-12)

    def test_300_random_with_far_offsets(self) -> None:
        rng = random.Random(1)
        for _ in range(300):
            ox, oy = rng.uniform(-1e6, 1e6), rng.uniform(-1e6, 1e6)
            pts = _collinear_pts(rng, ox, oy, sorted(rng.uniform(0.1, 0.9) for _ in range(3)))
            expected = _shoelace(pts)
            ps = find_profiles(_poly_sketch(pts))
            assert len(ps.profiles) == 1
            assert ps.profiles[0].area == pytest.approx(expected, abs=1e-3)


class TestAdjacentCollinearSegments:
    """H2: an adjacent pair lying on one line continues the outline, no overlap."""

    def test_300_short_middle_segment(self) -> None:
        rng = random.Random(1)
        for _ in range(300):
            a = (rng.uniform(-300.0, 300.0), rng.uniform(-300.0, 300.0))
            b = (a[0] + rng.uniform(20.0, 60.0), a[1] + rng.uniform(10.0, 40.0))
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            t = rng.uniform(0.2, 0.8)
            eps = 1e-4 * rng.uniform(0.2, 5.0) / length
            ts = [t, t + eps]
            pts = [a]
            for tt in ts:
                pts.append((a[0] + tt * (b[0] - a[0]), a[1] + tt * (b[1] - a[1])))
            pts.extend([b, (b[0] - 5.0, b[1] + 40.0), (a[0] - 5.0, a[1] + 40.0)])
            expected = _shoelace(pts)
            ps = find_profiles(_poly_sketch(pts))
            assert len(ps.profiles) == 1
            assert ps.profiles[0].area == pytest.approx(expected, rel=1e-9)

    def test_300_repro_adj_random_directions(self) -> None:
        rng = random.Random(7)

        def shuffled_poly(pts: list[tuple[float, float]]) -> Sketch:
            ids = []
            sk = _sketch()
            for p in pts:
                ids.append(sk.add_point(*p))
            for i in range(len(ids)):
                a, b = ids[i], ids[(i + 1) % len(ids)]
                pair = (a, b) if rng.random() < 0.5 else (b, a)
                sk.add_line(*pair)
            return sk

        for _ in range(300):
            a = (rng.uniform(-300.0, 300.0), rng.uniform(-300.0, 300.0))
            b = (a[0] + rng.uniform(20.0, 60.0), a[1] + rng.uniform(10.0, 40.0))
            t = rng.uniform(0.3, 0.9)
            p = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            s = 1e-4 * rng.uniform(0.3, 3.0) / length
            b2 = (p[0] + (b[0] - a[0]) * s, p[1] + (b[1] - a[1]) * s)
            pts = [a, p, b2, (b2[0] - 5.0, b2[1] + 40.0), (a[0] - 5.0, a[1] + 40.0)]
            expected = _shoelace(pts)
            ps = find_profiles(shuffled_poly(pts))
            assert len(ps.profiles) == 1
            assert ps.profiles[0].area == pytest.approx(expected, rel=1e-9)

    def test_true_foldback_still_rejected(self) -> None:
        pts = [(0.0, 0.0), (10.0, 2.0), (4.0, 0.8), (-5.0, 42.0), (-5.0, 40.0)]
        sk = _sketch()
        ids = [sk.add_point(*p) for p in pts]
        for i in range(len(ids)):
            sk.add_line(ids[i], ids[(i + 1) % len(ids)])
        with pytest.raises(SketchProfileError, match="共線重疊"):
            sketch_to_faces(sk)


class TestJunctionGapGluing:
    """M3: a <= tol gap at a junction is glued, not flagged as self-contact."""

    _A = (30.958458460114944, -25.713100229078382)
    _B = (28.41134257533641, -31.785921989411555)
    _C = (28.41134164365629, -31.78592165463975)
    _D = (37.71416128677087, -30.909888960991463)

    def test_repro_gap_opens_without_error(self) -> None:
        sk = _sketch()
        pa = sk.add_point(*self._A)
        pb = sk.add_point(*self._B)
        pc = sk.add_point(*self._C)
        pd = sk.add_point(*self._D)
        sk.add_line(pa, pb)
        sk.add_line(pc, pd)
        sk.add_line(pd, pa)
        expected = _shoelace([self._A, self._B, self._D])
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        # gluing the <= tol junction moves one endpoint by up to ~tol, so compare
        # with an absolute band instead of a tight rel
        assert ps.profiles[0].area == pytest.approx(expected, abs=3e-6)
        faces = sketch_to_faces(sk)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(ps.profiles[0].area, rel=1e-9)

    def test_gap_larger_than_tol_still_rejected(self) -> None:
        sk = _sketch()
        sk.add_line_xy(0.0, 0.0, 4.0, 0.0)
        sk.add_line_xy(4.0 + 2e-6, 0.0, 4.0, 4.0)
        sk.add_line_xy(4.0, 4.0, 0.0, 0.0)
        ps = find_profiles(sk)
        assert ps.profiles == []
        assert ps.open_entities


class TestInternallyTangentArcs:
    """M4: internally tangent circles sharing the outline must not be contact errors."""

    def test_tangent_arc_chain_8_variants(self) -> None:
        c1 = (-7.0, 0.0)
        c2 = (0.0, 0.0)

        def polar(c: tuple[float, float], r: float, deg: float) -> tuple[float, float]:
            return (c[0] + r * math.cos(math.radians(deg)), c[1] + r * math.sin(math.radians(deg)))

        def transform(p: tuple[float, float], k: int, mirror: bool) -> tuple[float, float]:
            x, y = p
            if mirror:
                x = -x
            for _ in range(k):
                x, y = -y, x
            return (x, y)

        for k in range(4):
            for mirror in (False, True):
                sk = _sketch()
                a = sk.add_point(*transform(polar(c1, 3.0, 90.0), k, mirror))
                b = sk.add_point(*transform(polar(c1, 3.0, 270.0), k, mirror))
                cpt = sk.add_point(*transform(polar(c2, 10.0, 0.0), k, mirror))
                d = sk.add_point(*transform(polar(c2, 10.0, 90.0), k, mirror))
                p1 = sk.add_point(*transform(c1, k, mirror))
                p2 = sk.add_point(*transform(c2, k, mirror))
                if mirror:
                    sk.add_arc(p1, b, a)
                    sk.add_line(b, cpt)
                    sk.add_arc(p2, d, cpt)
                    sk.add_line(d, a)
                else:
                    sk.add_arc(p1, a, b)
                    sk.add_line(b, cpt)
                    sk.add_arc(p2, cpt, d)
                    sk.add_line(d, a)
                ps = find_profiles(sk)
                assert len(ps.profiles) == 1, f"k={k} mirror={mirror}"
                assert ps.open_entities == [], f"k={k} mirror={mirror}"


class TestConcentricArcOverlapGate:
    """M5: the concentric arc overlap gate scales with tol, not a fixed 1e-9 rad."""

    def test_two_half_circles_tiny_overlap_build_face(self) -> None:
        eps = 5e-8
        r = 5.0
        arc1_end = (r * math.cos(math.pi + eps), r * math.sin(math.pi + eps))
        arc2_start = (r * math.cos(math.pi - eps), r * math.sin(math.pi - eps))
        sk = _sketch()
        p_a = sk.add_point(r, 0.0)
        p_b = sk.add_point(*arc1_end)
        p_c = sk.add_point(*arc2_start)
        center = sk.add_point(0.0, 0.0)
        sk.add_arc(center, p_a, p_b)
        sk.add_arc(center, p_c, p_a)
        faces = sketch_to_faces(sk)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(math.pi * r * r, rel=1e-9)


class TestFaceAreaToleranceScaling:
    """M6: the face area check scales with the profile extent, so slightly open
    rectangles with gaps at all corners still verify against the OCC area."""

    @staticmethod
    def _rect_gap_pts(width: float, height: float, gap: float) -> list[tuple[float, float]]:
        """CCW rectangle whose every edge START is pushed out along the outer
        normal by gap, leaving per-corner gaps of exactly gap."""
        segs = [
            ((0.0, 0.0), (width, 0.0), (0.0, -1.0)),
            ((width, 0.0), (width, height), (1.0, 0.0)),
            ((width, height), (0.0, height), (0.0, 1.0)),
            ((0.0, height), (0.0, 0.0), (-1.0, 0.0)),
        ]
        pts: list[tuple[float, float]] = []
        for start, end, normal in segs:
            pts.append((start[0] + normal[0] * gap, start[1] + normal[1] * gap))
            pts.append(end)
        return pts

    def _assert_rect_gap_ok(self, width: float, height: float, tol: float) -> None:
        gap = 0.9 * tol
        sk = _sketch()
        for a, b in zip(self._rect_gap_pts(width, height, gap)[::2], self._rect_gap_pts(width, height, gap)[1::2]):
            pa = sk.add_point(*a)
            pb = sk.add_point(*b)
            sk.add_line(pa, pb)
        faces = sketch_to_faces(sk, tol)
        assert len(faces) == 1
        assert faces[0].isValid()
        expected = width * height + width * gap / 2.0
        assert faces[0].Area() == pytest.approx(expected, rel=1e-3)

    @pytest.mark.parametrize(
        "width,height,tol",
        [(5000.0, 0.01, 1e-6), (2000.0, 0.05, 1e-6), (500.0, 0.1, 1e-6), (100000.0, 0.1, 1e-6), (73.0, 24.0, 1e-3)],
    )
    def test_gapped_rectangles_build_faces(self, width: float, height: float, tol: float) -> None:
        self._assert_rect_gap_ok(width, height, tol)

    def test_half_circle_junction_gap_area(self) -> None:
        """Mutation (e) killer: arc chain with an unresolved sub-tol junction gap."""
        r = 100.0
        tol = 1e-3
        gap = 0.9 * tol
        theta = (gap / 2.0) / r
        sk = _sketch()
        pa0 = sk.add_point(-r, 0.0)
        pc = sk.add_point(0.0, 0.0)
        pa1 = sk.add_point(r * math.cos(theta), r * math.sin(theta))
        pb0 = sk.add_point(r * math.cos(theta), -r * math.sin(theta))
        sk.add_arc(pc, pa0, pa1)
        sk.add_arc(pc, pb0, pa0)
        faces = sketch_to_faces(sk, tol)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(math.pi * r * r, rel=1e-9)


class TestLargeOffsetAreas:
    """L7: loop area must subtract with a shifted origin, so coordinates at 1e6/1e9
    still give exact rectangle areas instead of precision-loss garbage."""

    def test_unit_rectangle_at_1e6(self) -> None:
        sk = _sketch()
        sk.add_rectangle(1e6, 1e6, 1e6 + 1.0, 1e6 + 1.0)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].outer.area == pytest.approx(1.0, rel=1e-12)
        faces = sketch_to_faces(sk)
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(1.0, rel=1e-9)

    def test_10x10_at_1e9_preserves_area(self) -> None:
        sk = _sketch()
        sk.add_rectangle(1e9, 1e9, 1e9 + 10.0, 1e9 + 10.0)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].outer.area == pytest.approx(100.0, rel=1e-9)
        faces = sketch_to_faces(sk)
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(100.0, rel=1e-6)


class TestExtremeValueErrors:
    """L8: huge tol / coordinates overflow into SketchError and SketchProfileError."""

    def test_huge_tol_rejected(self) -> None:
        sk = _sketch()
        sk.add_rectangle(0.0, 0.0, 1.0, 1.0)
        with pytest.raises(SketchError, match="tol"):
            find_profiles(sk, 10**400)

    def test_huge_circle_area_overflow_gives_profile_error(self) -> None:
        sk = _sketch()
        sk.add_circle_xy(0.0, 0.0, 1e200)
        with pytest.raises(SketchProfileError, match="數值過大"):
            find_profiles(sk)

    def test_profile_to_face_rejects_none(self) -> None:
        sk = _sketch()
        sk.add_rectangle(0.0, 0.0, 10.0, 6.0)
        with pytest.raises(SketchError, match="Profile"):
            profile_to_face(None, sk)  # type: ignore[arg-type]


class TestZeroLengthLines:
    """L9: zero-length lines contribute nothing and must vanish from open_entities."""

    def test_zero_length_line_dropped(self) -> None:
        sk = _sketch()
        sk.add_rectangle(0.0, 0.0, 10.0, 6.0)
        p1 = sk.add_point(3.0, 3.0)
        p2 = sk.add_point(3.0, 3.0)
        sk.add_line(p1, p2)
        faces = sketch_to_faces(sk)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(60.0, rel=1e-9)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert ps.open_entities == []


class TestConstructionHoleRejected:
    """L10: a hole that became construction must make profile_to_face fail loudly."""

    def test_construction_circle_hole_raises(self) -> None:
        sk = _sketch()
        sk.add_rectangle(0.0, 0.0, 10.0, 6.0)
        circle_id, _ = sk.add_circle_xy(5.0, 3.0, 2.0)
        ps = find_profiles(sk)
        assert len(ps.profiles) == 1
        assert len(ps.profiles[0].holes) == 1
        sk.set_construction(circle_id, True)
        with pytest.raises(SketchProfileError, match="建構圖元"):
            profile_to_face(ps.profiles[0], sk)
