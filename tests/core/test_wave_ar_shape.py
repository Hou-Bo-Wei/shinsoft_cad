"""Wave AR shape features: wrap on cones and planes, flex radius errors, scale about a coordinate system, shrink = scale."""

from __future__ import annotations

import math

import pytest

from shincad.core.session import Session
from shincad.kernel import deform, mold
from shincad.kernel.references import face_reference
from shincad.kernel.topology import list_faces
from shincad.kernel.volume import measure_volume
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    return session, session.document.parts[0], part_id


def _add(session, part_id, type_name, params):
    return session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params})


def _ok(result):
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _err(result) -> str:
    assert result.ok, result.message
    assert result.data["state"] == "error", "expected the feature to fail"
    return result.data["message"]


def _sketch(session, part_id, sketch):
    return _ok(_add(session, part_id, "sketch", {"sketch": sketch.to_dict()}))


def _vol(part) -> float:
    return measure_volume(part.shape).value


def _top(z: float = 0.0) -> SketchPlane:
    return SketchPlane(origin=(0, 0, z), x_dir=(1, 0, 0), y_dir=(0, 1, 0))


def _face_ref(part, surface: str, pick=lambda info: True) -> dict:
    for info in list_faces(part.shape):
        if info.surface_type == surface and pick(info):
            return {"kind": "face", "selector": face_reference(part.shape, info.index)}
    raise AssertionError(surface)


def _box(dx=40.0, dy=40.0, dz=20.0):
    session, part, part_id = _session()
    sk = Sketch(_top())
    sk.add_rectangle(0, 0, dx, dy)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": dz}))
    return session, part, part_id


def _cone(big=30.0, small=10.0, height=40.0):
    """A truncated cone around Z: radius ``big`` at z=0, ``small`` at z=height (apex at height * big / (big - small))."""
    session, part, part_id = _session()
    sk = Sketch(SketchPlane.named("front"))
    sk.add_line_xy(0, 0, big, 0)
    sk.add_line_xy(big, 0, small, height)
    sk.add_line_xy(small, height, 0, height)
    sk.add_line_xy(0, height, 0, 0)
    sk.add_line_xy(0, -5, 0, height + 5, construction=True)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "revolve", {"sketch": sid}))
    return session, part, part_id


# -- wrap on cones and planes -----------------------------------------------------------------------------------


def test_wrap_emboss_on_a_planar_face_is_a_projection():
    session, part, part_id = _box()
    before = _vol(part)
    sk = Sketch(_top(20.0))
    sk.add_circle_xy(20, 20, 8)
    sid = _sketch(session, part_id, sk)
    top = _face_ref(part, "plane", lambda info: abs(info.center[2] - 20.0) < 1e-6)
    _ok(_add(session, part_id, "wrap", {"sketch": sid, "face": top, "mode": "emboss", "depth": 3}))
    assert _vol(part) - before == pytest.approx(math.pi * 64 * 3, rel=2e-3)
    assert part.shape.isValid() and len(part.shape.Solids()) == 1


def test_wrap_deboss_on_a_planar_face_projects_from_an_offset_sketch_plane():
    session, part, part_id = _box()
    before = _vol(part)
    sk = Sketch(_top(35.0))  # floats above the face: the projection runs along the face normal
    sk.add_rectangle(10, 10, 20, 18)
    sid = _sketch(session, part_id, sk)
    top = _face_ref(part, "plane", lambda info: abs(info.center[2] - 20.0) < 1e-6)
    _ok(_add(session, part_id, "wrap", {"sketch": sid, "face": top, "mode": "deboss", "depth": 2}))
    assert before - _vol(part) == pytest.approx(10 * 8 * 2, rel=1e-6)


def test_wrap_scribe_on_a_planar_face_splits_it():
    session, part, part_id = _box()
    before, faces = _vol(part), len(part.shape.Faces())
    sk = Sketch(_top(20.0))
    sk.add_rectangle(10, 10, 20, 18)
    sid = _sketch(session, part_id, sk)
    top = _face_ref(part, "plane", lambda info: abs(info.center[2] - 20.0) < 1e-6)
    _ok(_add(session, part_id, "wrap", {"sketch": sid, "face": top, "mode": "scribe"}))
    assert len(part.shape.Faces()) > faces
    assert _vol(part) == pytest.approx(before, rel=1e-9)


def test_wrap_on_a_plane_perpendicular_to_the_sketch_fails_clearly():
    session, part, part_id = _box()
    sk = Sketch(_top(0.0))
    sk.add_rectangle(10, 10, 20, 18)
    sid = _sketch(session, part_id, sk)
    side = _face_ref(part, "plane", lambda info: abs(info.center[0]) < 1e-6 and abs(info.center[2] - 10.0) < 1e-6)
    assert "垂直" in _err(_add(session, part_id, "wrap", {"sketch": sid, "face": side}))


def test_wrap_emboss_on_a_cone_keeps_the_developed_area():
    session, part, part_id = _cone()
    before = _vol(part)
    sk = Sketch(SketchPlane.named("front"))
    sk.add_rectangle(-5, 15, 5, 25)  # 10 x 10 mm in the developed plane
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "wrap", {"sketch": sid, "face": _face_ref(part, "cone"), "mode": "emboss", "depth": 2}))
    added = _vol(part) - before
    # area 100 * depth 2, scaled by the growth of the offset surface (1 + d * (k1 + k2) / 2 with k = cos(a) / rho)
    assert 200.0 < added < 200.0 * 1.12
    assert part.shape.isValid() and len(part.shape.Solids()) == 1


def test_wrap_deboss_and_scribe_on_a_cone():
    session, part, part_id = _cone()
    before = _vol(part)
    sk = Sketch(SketchPlane.named("front"))
    sk.add_circle_xy(0, 20, 4)
    sid = _sketch(session, part_id, sk)
    cone = _face_ref(part, "cone")
    fid = _ok(_add(session, part_id, "wrap", {"sketch": sid, "face": cone, "mode": "deboss", "depth": 1}))
    removed = before - _vol(part)
    assert math.pi * 16 * 1 * 0.85 < removed < math.pi * 16 * 1 * 1.01
    session.execute("feature_edit", {"part_id": part_id, "feature_id": fid, "params": {"mode": "scribe"}})
    assert part.statuses[fid].state == "ok", part.statuses[fid].message
    assert _vol(part) == pytest.approx(before, rel=1e-9)


def test_wrap_scribe_on_a_cone_splits_the_cone_face():
    session, part, part_id = _cone()
    faces = len(part.shape.Faces())
    sk = Sketch(SketchPlane.named("front"))
    sk.add_circle_xy(0, 20, 4)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "wrap", {"sketch": sid, "face": _face_ref(part, "cone"), "mode": "scribe"}))
    assert len(part.shape.Faces()) > faces


def test_wrap_on_a_cone_rejects_a_pattern_past_the_apex():
    session, part, part_id = _cone()
    sk = Sketch(SketchPlane.named("front"))
    sk.add_rectangle(-5, 50, 5, 70)  # reaches beyond the apex (the origin is 53 mm of slant from it)
    sid = _sketch(session, part_id, sk)
    msg = _err(_add(session, part_id, "wrap", {"sketch": sid, "face": _face_ref(part, "cone"), "depth": 1}))
    assert "頂點" in msg


# -- flex radius message ----------------------------------------------------------------------------------------


def _bar():
    session, part, part_id = _session()
    sk = Sketch(_top())
    sk.add_rectangle(-10, -5, 10, 5)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": 100}))
    return session, part, part_id


def test_flex_radius_smaller_than_the_thickness_explains_the_numbers():
    session, part, part_id = _bar()
    msg = _err(_add(session, part_id, "flex", {"start": 40, "end": 41, "angle": 270, "bend_axis": "x", "neutral": 0}))
    assert "彎曲半徑" in msg and "0.21" in msg and "加長" in msg
    assert "10.00" in msg  # the material on the inside of the bend
    # the suggested length does bend
    min_len = math.radians(270) * 10
    session, part, part_id = _bar()
    _ok(_add(session, part_id, "flex", {"start": 30, "end": 30 + min_len * 1.3, "angle": 270, "bend_axis": "x", "neutral": 0}))


def test_flex_moving_the_neutral_layer_to_the_inside_allows_a_tight_bend():
    session, part, part_id = _bar()
    msg = deform._radius_check(part.shape.BoundingBox(), 0, 40, 60, 0.0, 90)
    assert msg  # a hint, no error
    with pytest.raises(Exception, match="彎曲半徑"):
        deform._radius_check(part.shape.BoundingBox(), 0, 40, 45, 0.0, 90)


# -- scale ------------------------------------------------------------------------------------------------------


def test_scale_about_a_rotated_coordinate_system_stretches_along_its_axes():
    session, part, part_id = _box(40, 40, 20)
    plane = _ok(_add(session, part_id, "ref_plane", {
        "mode": "angle", "base": {"kind": "datum", "name": "front"},
        "axis": {"kind": "datum_axis", "name": "z"}, "angle": 45,
    }))
    _ok(_add(session, part_id, "scale", {
        "mode": "per_axis", "factor_x": 1, "factor_y": 2, "factor_z": 1,
        "center": "csys", "csys": {"kind": "plane_feature", "feature": plane},
    }))
    assert part.shape.isValid()
    assert _vol(part) == pytest.approx(40 * 40 * 20 * 2, rel=1e-4)
    # the box is stretched along the frame's Y axis, which lies at 45 degrees in the XY plane: the bounding box grows in both x and y
    box = part.shape.BoundingBox()
    assert box.xlen > 45 and box.ylen > 45 and box.zlen == pytest.approx(20, abs=1e-6)


def test_scale_csys_needs_a_reference():
    session, part, part_id = _box()
    assert "csys" in _err(_add(session, part_id, "scale", {"mode": "per_axis", "factor_x": 2, "center": "csys"}))


def test_scale_with_the_global_frame_matches_the_plain_axes():
    session, part, part_id = _box(40, 40, 20)
    _ok(_add(session, part_id, "scale", {
        "mode": "per_axis", "factor_x": 2, "factor_y": 1, "factor_z": 1,
        "center": "csys", "csys": {"kind": "datum", "name": "top"},
    }))
    box = part.shape.BoundingBox()
    assert box.xlen == pytest.approx(80, abs=1e-6) and box.ylen == pytest.approx(40, abs=1e-6)


def test_shrink_and_scale_share_the_kernel_routine():
    session, part, part_id = _box(40, 40, 20)
    fid = _ok(_add(session, part_id, "shrink", {"percent": 2, "center": "origin"}))
    shrunk = part.shape.BoundingBox()
    session2, part2, part_id2 = _box(40, 40, 20)
    _ok(_add(session2, part_id2, "scale", {"factor": 1.02, "center": "origin"}))
    scaled = part2.shape.BoundingBox()
    assert (shrunk.xmax, shrunk.ymax, shrunk.zmax) == pytest.approx((scaled.xmax, scaled.ymax, scaled.zmax))
    assert mold.scale_shape.__module__ == "shincad.kernel.mold"
    assert fid
