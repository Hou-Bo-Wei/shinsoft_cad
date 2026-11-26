"""Tests for arc profile handling: near-full arcs, degenerate arcs and sector faces."""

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


def _near_full_arc(s: Sketch, cx: float = 0.0, cy: float = 0.0, r: float = 10.0):
    """Arc whose start/end share coordinates but have distinct points (≈ full circle)."""
    end = s.add_point(cx + r, cy)
    # 弄一個與起點完全同座標但 id 不同的終點：先建、再移動
    near_end = s.add_point(cx + r * 0.999, cy)
    start = s.add_point(cx + r, cy)
    s.move_point(near_end, cx + r, cy)
    center = s.add_point(cx, cy)
    arc = s.add_arc(center, start, near_end)
    return arc


def _sector(s: Sketch, cx: float, cy: float, r: float, a0: float, a1: float):
    """Fan-shaped sector: arc from a0 to a1 plus two radius lines."""
    center = s.add_point(cx, cy)
    pa = s.add_point(cx + r * math.cos(a0), cy + r * math.sin(a0))
    pb = s.add_point(cx + r * math.cos(a1), cy + r * math.sin(a1))
    arc = s.add_arc(center, pa, pb)
    s.add_line_xy(cx, cy, cx + r * math.cos(a0), cy + r * math.sin(a0))
    s.add_line_xy(cx + r * math.cos(a1), cy + r * math.sin(a1), cx, cy)
    return arc


class TestNearFullArc:
    def test_alone_is_full_circle_profile(self) -> None:
        s = _sketch()
        arc = _near_full_arc(s, 0.0, 0.0, 10.0)
        ps = find_profiles(s)
        assert ps.open_entities == []
        assert len(ps.profiles) == 1
        loop = ps.profiles[0].outer
        assert loop.is_circle is True
        assert loop.entity_ids == [arc]
        assert loop.area == pytest.approx(math.pi * 100.0)

    def test_face_area_and_valid(self) -> None:
        s = _sketch()
        _near_full_arc(s, 0.0, 0.0, 10.0)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(math.pi * 100.0, rel=1e-9)

    def test_with_dangling_line_reports_open(self) -> None:
        s = _sketch()
        _near_full_arc(s)
        s.add_line_xy(100.0, 100.0, 110.0, 100.0)
        ps = find_profiles(s)
        assert ps.open_entities == ["ln1"]
        with pytest.raises(SketchProfileError, match="未頭尾相接"):
            sketch_to_faces(s)

    def test_circle_hole_in_rectangle(self) -> None:
        s = _sketch()
        s.add_rectangle(0.0, 0.0, 20.0, 20.0)
        _near_full_arc(s, 10.0, 10.0, 4.0)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(400.0 - math.pi * 16.0, rel=1e-9)


class TestDegenerateArc:
    def test_near_zero_sweep_raises(self) -> None:
        s = _sketch()
        center = s.add_point(0.0, 0.0)
        start = s.add_point(100.0, 0.0)
        end = s.add_point(100.0 * math.cos(5e-9), 100.0 * math.sin(5e-9))
        s.add_arc(center, start, end)
        with pytest.raises(SketchProfileError, match="退化"):
            find_profiles(s)

    def test_big_radius_tiny_chord(self) -> None:
        # 半徑相對於弦長極大（r=1e6、弦長 5e-7）→ 掃過角 5e-13 → 幻影圓
        s = _sketch()
        center = s.add_point(0.0, 0.0)
        start = s.add_point(1e6, 0.0)
        end = s.add_point(1e6, 5e-7)
        s.add_arc(center, start, end)
        with pytest.raises(SketchProfileError, match="退化"):
            find_profiles(s)

    def test_error_mentions_arc_id(self) -> None:
        s = _sketch()
        center = s.add_point(0.0, 0.0)
        start = s.add_point(100.0, 0.0)
        end = s.add_point(100.0 * math.cos(5e-9), 100.0 * math.sin(5e-9))
        arc = s.add_arc(center, start, end)
        with pytest.raises(SketchProfileError) as info:
            find_profiles(s)
        message = str(info.value)
        assert arc in message
        assert "退化" in message

    def test_exact_full_circle_not_flagged(self) -> None:
        s = _sketch()
        s.add_circle_xy(0.0, 0.0, 5.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].outer.area == pytest.approx(math.pi * 25.0)


class TestOrdinaryArcs:
    def test_half_circle_with_diameter(self) -> None:
        s = _sketch()
        sector = _sector(s, 0.0, 0.0, 5.0, 0.0, math.pi)
        assert sector
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.open_entities == []
        assert ps.profiles[0].outer.is_circle is False
        assert ps.profiles[0].outer.area == pytest.approx(math.pi * 25.0 / 2.0, rel=1e-9)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(math.pi * 25.0 / 2.0, rel=1e-9)

    def test_quarter_fan(self) -> None:
        s = _sketch()
        _sector(s, 0.0, 0.0, 10.0, 0.0, 0.5 * math.pi)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        expected = 0.5 * 100.0 * 0.5 * math.pi
        assert ps.profiles[0].outer.area == pytest.approx(expected, rel=1e-9)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(expected, rel=1e-9)

    def test_270_degree_fan(self) -> None:
        s = _sketch()
        _sector(s, 2.0, 3.0, 4.0, 0.0, 1.5 * math.pi)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        expected = 0.5 * 16.0 * 1.5 * math.pi
        assert ps.profiles[0].outer.area == pytest.approx(expected, rel=1e-9)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(expected, rel=1e-9)

    def test_reversed_3pt_arc_same_shape(self) -> None:
        # 同一扇形：三點弧以相反順序輸入（先終點後起點）→ 相同幾何弧 → 相同面積
        cx, cy, r = 2.0, 3.0, 4.0
        a0 = 0.0
        sweep = 1.5 * math.pi

        def _build(start_first: bool) -> Sketch:
            s = _sketch()
            def p(angle: float) -> tuple[float, float]:
                return (cx + r * math.cos(angle), cy + r * math.sin(angle))
            if start_first:
                s.add_arc_3pt(p(a0), p(a0 + sweep / 2), p(a0 + sweep))
            else:
                s.add_arc_3pt(p(a0 + sweep), p(a0 + sweep / 2), p(a0))
            s.add_line_xy(cx, cy, *p(a0))
            s.add_line_xy(*p(a0 + sweep), cx, cy)
            return s

        s_ccw = _build(True)
        s_cw = _build(False)
        ps_ccw = find_profiles(s_ccw)
        ps_cw = find_profiles(s_cw)
        assert len(ps_cw.profiles) == 1
        assert ps_cw.profiles[0].outer.area == pytest.approx(
            ps_ccw.profiles[0].outer.area, rel=1e-9
        )
        faces = sketch_to_faces(s_cw)
        assert len(faces) == 1
        assert faces[0].isValid()

    def test_3pt_arc_half_circle(self) -> None:
        s = _sketch()
        s.add_arc_3pt((5.0, 0.0), (0.0, 5.0), (-5.0, 0.0))
        s.add_line_xy(5.0, 0.0, -5.0, 0.0)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].outer.area == pytest.approx(math.pi * 25.0 / 2.0, rel=1e-9)


class TestArcOnCustomPlane:
    def test_sector_area_and_3d_vertices(self) -> None:
        plane = SketchPlane(
            origin=(1.0, 2.0, 3.0), x_dir=(0.0, 0.0, 1.0), y_dir=(0.0, -1.0, 0.0)
        )
        s = Sketch(plane)
        r = 5.0
        sweep = 1.2
        _sector(s, 0.0, 0.0, r, 0.0, sweep)
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        expected = 0.5 * r * r * sweep
        assert ps.profiles[0].outer.area == pytest.approx(expected, rel=1e-9)
        faces = sketch_to_faces(s)
        assert len(faces) == 1
        assert faces[0].isValid()
        assert faces[0].Area() == pytest.approx(expected, rel=1e-9)
        normal = faces[0].normalAt()
        assert (normal.x, normal.y, normal.z) == pytest.approx(plane.normal, abs=1e-9)
        # 弧端點的 3D 位置：起點 (r, 0) 與終點 (r cos, r sin) 經平面轉換
        start3 = plane.to_3d(r, 0.0)
        end3 = plane.to_3d(r * math.cos(sweep), r * math.sin(sweep))
        vertices = [v for f in faces for v in self._face_vertices(f)]
        assert any(v == pytest.approx(start3, abs=1e-9) for v in vertices)
        assert any(v == pytest.approx(end3, abs=1e-9) for v in vertices)

    @staticmethod
    def _face_vertices(face):
        out = []
        for vertex in face.Vertices():
            out.append((vertex.X, vertex.Y, vertex.Z))
        return out


class TestRandomSectors:
    def test_random_batch_60(self) -> None:
        rng = random.Random(2024)
        for index in range(60):
            cx = rng.uniform(-50.0, 50.0)
            cy = rng.uniform(-50.0, 50.0)
            r = rng.uniform(1.0, 30.0)
            a0 = rng.uniform(0.0, 2.0 * math.pi)
            sweep = rng.uniform(0.3, 1.8 * math.pi)
            a1 = a0 + sweep
            s = _sketch()
            _sector(s, cx, cy, r, a0, a1)
            ps = find_profiles(s)
            assert len(ps.profiles) == 1, f"index {index}"
            assert ps.open_entities == [], f"index {index}"
            expected = 0.5 * r * r * sweep
            assert ps.profiles[0].outer.area == pytest.approx(expected, rel=1e-6), (
                f"index {index}"
            )
            faces = sketch_to_faces(s)
            assert len(faces) == 1 and faces[0].isValid(), f"index {index}"
            assert faces[0].Area() == pytest.approx(expected, rel=1e-6), f"index {index}"
