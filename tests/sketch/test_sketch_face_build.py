"""profile_to_face validation branches, plane alignment, and chain-gap semantics."""

from __future__ import annotations

import math

import pytest

from shincad.sketch.errors import SketchProfileError
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import Loop, LoopSegment, Profile, find_profiles, profile_to_face


def _sketch() -> Sketch:
    return Sketch(SketchPlane.named("top"))


def _rect_profile(s: Sketch):
    s.add_rectangle(0.0, 0.0, 10.0, 6.0)
    return find_profiles(s).profiles[0]


def _normal(face) -> tuple[float, float, float]:
    n = face.normalAt()
    return (n.x, n.y, n.z)


def _plane_normal(sketch: Sketch) -> tuple[float, float, float]:
    return sketch.plane.normal


class TestInvalidFaceBranch:
    """Monkeypatched Face.makeFromWires exercises each defensive branch."""

    def test_invalid_face_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import cadquery as cq
        from shincad.sketch import profiles as prof

        s = _sketch()
        profile = _rect_profile(s)
        real = cq.Face.makeFromWires(
            cq.Wire.assembleEdges(
                [prof._edge_for(s, eid) for eid in profile.outer.entity_ids]
            ),
            [],
        )
        monkeypatch.setattr(
            cq.Face,
            "makeFromWires",
            staticmethod(lambda outer, holes=[]: real),
        )
        monkeypatch.setattr(cq.Face, "isValid", lambda self: False)
        with pytest.raises(SketchProfileError, match="建立的面無效"):
            profile_to_face(profile, s)

    def test_wrong_area_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import cadquery as cq
        from shincad.sketch import profiles as prof

        s = _sketch()
        profile = _rect_profile(s)
        real = cq.Face.makeFromWires(
            cq.Wire.assembleEdges(
                [prof._edge_for(s, eid) for eid in profile.outer.entity_ids]
            ),
            [],
        )
        monkeypatch.setattr(
            cq.Face,
            "makeFromWires",
            staticmethod(lambda outer, holes=[]: real),
        )
        monkeypatch.setattr(cq.Face, "Area", lambda self: 999.0)
        with pytest.raises(SketchProfileError, match="面積驗證失敗"):
            profile_to_face(profile, s)

    def test_occ_exception_wrapped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import cadquery as cq

        s = _sketch()
        profile = _rect_profile(s)

        def boom(outer, holes=[]):
            raise RuntimeError("OCC exploded")

        monkeypatch.setattr(cq.Face, "makeFromWires", staticmethod(boom))
        with pytest.raises(SketchProfileError, match="無法從輪廓建立面") as info:
            profile_to_face(profile, s)
        assert isinstance(info.value.__cause__, RuntimeError)


class TestConstructionEntityRejected:
    def test_construction_in_profile_outer(self) -> None:
        s = _sketch()
        s.add_circle_xy(0.0, 0.0, 3.0)
        circle_id = s.add_circle_xy(5.0, 0.0, 1.0, construction=True)[0]
        profile_of_circle = Profile(
            outer=Loop(segments=[LoopSegment(entity_id=circle_id, reversed=False)])
        )
        with pytest.raises(SketchProfileError, match="建構圖元"):
            profile_to_face(profile_of_circle, s)


class TestPlaneAlignment:
    """Face normal must match the sketch plane even for clockwise input."""

    @pytest.mark.parametrize("name", ["top", "front", "right"])
    def test_named_planes_cosw_rect(self, name: str) -> None:
        s = Sketch(SketchPlane.named(name))
        s.add_rectangle(0.0, 10.0, 10.0, 0.0)  # clockwise corners
        ps = find_profiles(s)
        assert len(ps.profiles) == 1
        face = profile_to_face(ps.profiles[0], s)
        assert face.isValid()
        assert face.Area() == pytest.approx(100.0, rel=1e-9)
        n = _normal(face)
        pn = _plane_normal(s)
        assert n[0] * pn[0] + n[1] * pn[1] + n[2] * pn[2] == pytest.approx(1.0, abs=1e-9)

    def test_custom_plane_rect(self) -> None:
        plane = SketchPlane(origin=(1.0, 2.0, 3.0), x_dir=(1.0, 0.0, 1.0), y_dir=(-1.0, 0.0, 1.0))
        s = Sketch(plane)
        s.add_rectangle(0.0, 0.0, 10.0, 6.0)
        face = profile_to_face(find_profiles(s).profiles[0], s)
        assert face.isValid()
        assert face.Area() == pytest.approx(60.0, rel=1e-9)
        n = _normal(face)
        pn = _plane_normal(s)
        assert n[0] * pn[0] + n[1] * pn[1] + n[2] * pn[2] == pytest.approx(1.0, abs=1e-9)

    def test_custom_plane_clockwise_rect(self) -> None:
        plane = SketchPlane(origin=(1.0, 2.0, 3.0), x_dir=(1.0, 0.0, 1.0), y_dir=(-1.0, 0.0, 1.0))
        s = Sketch(plane)
        s.add_rectangle(0.0, 10.0, 10.0, 0.0)
        face = profile_to_face(find_profiles(s).profiles[0], s)
        assert face.isValid()
        n = _normal(face)
        pn = _plane_normal(s)
        assert n[0] * pn[0] + n[1] * pn[1] + n[2] * pn[2] == pytest.approx(1.0, abs=1e-9)

    def test_front_plane_bbox_matches_to_3d(self) -> None:
        s = Sketch(SketchPlane.named("front"))
        s.add_rectangle(0.0, 6.0, 10.0, 0.0)  # clockwise, u in [0,10], v in [0,6]
        face = profile_to_face(find_profiles(s).profiles[0], s)
        bb = face.BoundingBox()
        pts = [s.plane.to_3d(x[0], x[1]) for x in ((0.0, 0.0), (10.0, 0.0), (10.0, 6.0), (0.0, 6.0))]
        assert bb.xmin == pytest.approx(min(p[0] for p in pts), abs=1e-9)
        assert bb.xmax == pytest.approx(max(p[0] for p in pts), abs=1e-9)
        assert bb.ymin == pytest.approx(min(p[1] for p in pts), abs=1e-9)
        assert bb.ymax == pytest.approx(max(p[1] for p in pts), abs=1e-9)
        assert bb.zmin == pytest.approx(min(p[2] for p in pts), abs=1e-9)
        assert bb.zmax == pytest.approx(max(p[2] for p in pts), abs=1e-9)


class TestLoopGapSemantics:
    """Gaps within tol glue loops; gaps beyond tol leave entities open."""

    @pytest.mark.parametrize("factor", [0.9, 1.0])
    def test_gap_within_tol_closes_loop(self, factor: float) -> None:
        tol = 1e-6
        gap = tol * factor
        s = _sketch()
        s.add_line_xy(0.0, 0.0, 10.0, 0.0)
        s.add_line_xy(10.0 + gap, 0.0, 10.0, 6.0)
        s.add_line_xy(10.0, 6.0, 0.0, 6.0)
        s.add_line_xy(0.0, 6.0, 0.0, 0.0)
        ps = find_profiles(s, tol)
        assert len(ps.profiles) == 1
        assert ps.profiles[0].area == pytest.approx(60.0 - 0.0, rel=1e-7)

    @pytest.mark.parametrize("factor", [1.1, 5.0])
    def test_gap_beyond_tol_stays_open(self, factor: float) -> None:
        tol = 1e-6
        gap = tol * factor
        s = _sketch()
        s.add_line_xy(0.0, 0.0, 10.0, 0.0)
        s.add_line_xy(10.0 + gap, 0.0, 10.0, 6.0)
        s.add_line_xy(10.0, 6.0, 0.0, 6.0)
        s.add_line_xy(0.0, 6.0, 0.0, 0.0)
        ps = find_profiles(s, tol)
        assert ps.profiles == []
        assert len(ps.open_entities) == 4

    def test_check_loop_chained_direct_call(self) -> None:
        from shincad.sketch.profiles import _Curve, _check_loop_chained

        curves = {
            "a": _Curve(entity_id="a", kind="line", a=(0.0, 0.0), b=(1.0, 0.0)),
            "b": _Curve(entity_id="b", kind="line", a=(1.0 + 5e-8, 0.0), b=(1.0, 1.0)),
            "c": _Curve(entity_id="c", kind="line", a=(1.0, 1.0), b=(0.0, 0.0)),
        }
        segments = [
            LoopSegment(entity_id="a", reversed=False),
            LoopSegment(entity_id="b", reversed=False),
            LoopSegment(entity_id="c", reversed=False),
        ]
        _check_loop_chained(curves, segments, 1e-6)
        with pytest.raises(SketchProfileError, match="未頭尾相接"):
            _check_loop_chained(curves, segments, 4e-8)
