"""Wave AI features: wrap (包覆), split line (分割線), scale (比例縮放) and flex (彎曲)."""

from __future__ import annotations

import math

import pytest

from shincad.core.session import Session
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


def _cylinder(radius=20.0, height=60.0):
    session, part, part_id = _session()
    sk = Sketch(_top())
    sk.add_circle_xy(0, 0, radius)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": height}))
    return session, part, part_id


def _box(dx=40.0, dy=40.0, dz=20.0):
    session, part, part_id = _session()
    sk = Sketch(_top())
    sk.add_rectangle(0, 0, dx, dy)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": dz}))
    return session, part, part_id


def _face_ref(part, surface: str, pick=lambda info: True) -> dict:
    for info in list_faces(part.shape):
        if info.surface_type == surface and pick(info):
            return {"kind": "face", "selector": face_reference(part.shape, info.index)}
    raise AssertionError(surface)


def _front_sketch(session, part_id, build):
    sk = Sketch(SketchPlane.named("front"))
    build(sk)
    return _sketch(session, part_id, sk)


# -- wrap -----------------------------------------------------------------------------------------------------


def test_wrap_emboss_adds_the_analytic_volume():
    session, part, part_id = _cylinder()
    before = _vol(part)
    sid = _front_sketch(session, part_id, lambda sk: sk.add_rectangle(-10, 25, 10, 35))
    _ok(_add(session, part_id, "wrap", {
        "sketch": sid, "face": _face_ref(part, "cylinder"), "mode": "emboss", "depth": 2,
    }))
    # 20 x 10 mm of the surface, 2 mm high on a radius-20 cylinder: area * h * (1 + h / 2R)
    assert _vol(part) - before == pytest.approx(20 * 10 * 2 * (1 + 2 / 40), rel=1e-5)


def test_wrap_deboss_removes_material():
    session, part, part_id = _cylinder()
    before = _vol(part)
    sid = _front_sketch(session, part_id, lambda sk: sk.add_rectangle(-10, 25, 10, 35))
    _ok(_add(session, part_id, "wrap", {
        "sketch": sid, "face": _face_ref(part, "cylinder"), "mode": "deboss", "depth": 2,
    }))
    assert before - _vol(part) == pytest.approx(20 * 10 * 2 * (1 - 2 / 40), rel=1e-5)


def test_wrap_circle_keeps_the_area_and_survives_a_rebuild():
    session, part, part_id = _cylinder()
    before = _vol(part)
    sid = _front_sketch(session, part_id, lambda sk: sk.add_circle_xy(0, 30, 8))
    fid = _ok(_add(session, part_id, "wrap", {"sketch": sid, "face": _face_ref(part, "cylinder"), "depth": 1.5}))
    expected = math.pi * 64 * 1.5 * (1 + 1.5 / 40)
    assert _vol(part) - before == pytest.approx(expected, rel=2e-3)
    session.execute("feature_edit", {"part_id": part_id, "feature_id": fid, "params": {"depth": 3}})
    assert part.statuses[fid].state == "ok"
    assert _vol(part) - before == pytest.approx(math.pi * 64 * 3 * (1 + 3 / 40), rel=2e-3)


def test_wrap_scribe_splits_the_face_without_changing_the_volume():
    session, part, part_id = _cylinder()
    before, faces = _vol(part), len(part.shape.Faces())
    sid = _front_sketch(session, part_id, lambda sk: sk.add_rectangle(-10, 25, 10, 35))
    _ok(_add(session, part_id, "wrap", {"sketch": sid, "face": _face_ref(part, "cylinder"), "mode": "scribe"}))
    assert len(part.shape.Faces()) > faces
    assert _vol(part) == pytest.approx(before, rel=1e-9)


def test_wrap_text_on_a_cylinder():
    session, part, part_id = _cylinder()
    before = _vol(part)
    sid = _front_sketch(session, part_id, lambda sk: sk.add_text_xy(-12, 26, "AB", height=8))
    _ok(_add(session, part_id, "wrap", {"sketch": sid, "face": _face_ref(part, "cylinder"), "depth": 1}))
    assert _vol(part) > before + 5


def test_wrap_bore_embosses_toward_the_axis():
    session, part, part_id = _session()
    sk = Sketch(_top())
    sk.add_circle_xy(0, 0, 30)
    sk.add_circle_xy(0, 0, 20)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": 60}))
    before = _vol(part)
    bore = _face_ref(part, "cylinder", lambda info: abs(info.radius - 20) < 1e-6 if hasattr(info, "radius") else True)
    sid2 = _front_sketch(session, part_id, lambda s: s.add_rectangle(-6, 25, 6, 35))
    # the sketch origin is on the axis: it lands on the side of the plane normal, the same for the bore wall
    _ok(_add(session, part_id, "wrap", {"sketch": sid2, "face": bore, "mode": "emboss", "depth": 1}))
    assert _vol(part) > before


def test_wrap_errors_are_reported_in_chinese():
    session, part, part_id = _box()
    sid = _front_sketch(session, part_id, lambda sk: sk.add_rectangle(-1, 1, 1, 2))
    # a plane is wrappable since wave AR (projection); one at right angles to the sketch has no area to project
    bottom = _face_ref(part, "plane", lambda info: abs(info.center[2]) < 1e-6)
    msg = _err(_add(session, part_id, "wrap", {"sketch": sid, "face": bottom}))
    assert "垂直" in msg
    session, part, part_id = _cylinder()
    sid = _front_sketch(session, part_id, lambda sk: sk.add_rectangle(-1, 100, 1, 101))
    msg = _err(_add(session, part_id, "wrap", {"sketch": sid, "face": _face_ref(part, "cylinder"), "depth": 1}))
    assert "沒有" in msg or "沒" in msg
    sid = _front_sketch(session, part_id, lambda sk: sk.add_rectangle(-70, 10, 70, 20))
    msg = _err(_add(session, part_id, "wrap", {"sketch": sid, "face": _face_ref(part, "cylinder"), "depth": 1}))
    assert "圓周" in msg


# -- split line -----------------------------------------------------------------------------------------------


def _top_face(part):
    return _face_ref(part, "plane", lambda info: info.normal is not None and info.normal[2] > 0.99 and info.center[2] > 10)


def test_split_line_splits_the_chosen_face_only():
    session, part, part_id = _box()
    before, faces = _vol(part), len(part.shape.Faces())
    sk = Sketch(_top(30))
    sk.add_circle_xy(20, 20, 8)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "split_line", {"sketch": sid, "faces": [_top_face(part)], "direction": "reverse"}))
    assert len(part.shape.Faces()) == faces + 1  # the disc is a face of its own, the ring keeps the old one
    assert _vol(part) == pytest.approx(before, rel=1e-9)
    discs = [i for i in list_faces(part.shape) if i.surface_type == "plane" and abs(i.area - math.pi * 64) < 0.5]
    assert len(discs) == 1


def test_split_line_both_directions_splits_top_and_bottom():
    session, part, part_id = _box()
    faces = len(part.shape.Faces())
    sk = Sketch(_top(10))
    sk.add_circle_xy(20, 20, 8)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "split_line", {"sketch": sid, "direction": "both"}))
    assert len(part.shape.Faces()) == faces + 2


def test_split_line_with_an_open_sketch_line_cuts_a_face_in_two():
    session, part, part_id = _box()
    faces = len(part.shape.Faces())
    sk = Sketch(_top(30))
    sk.add_line_xy(20, -5, 20, 45)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "split_line", {"sketch": sid, "faces": [_top_face(part)], "direction": "reverse"}))
    assert len(part.shape.Faces()) == faces + 1


def test_split_line_missing_the_body_fails_clearly():
    session, part, part_id = _box()
    sk = Sketch(_top(30))
    sk.add_circle_xy(200, 200, 8)
    sid = _sketch(session, part_id, sk)
    msg = _err(_add(session, part_id, "split_line", {"sketch": sid, "direction": "reverse"}))
    assert "分割線" in msg


# -- scale ----------------------------------------------------------------------------------------------------


def test_scale_uniform_about_the_centroid():
    session, part, part_id = _box()
    center = part.shape.Center()
    _ok(_add(session, part_id, "scale", {"mode": "uniform", "factor": 2}))
    assert _vol(part) == pytest.approx(40 * 40 * 20 * 8, rel=1e-9)
    after = part.shape.Center()
    assert (after.x, after.y, after.z) == pytest.approx((center.x, center.y, center.z), abs=1e-9)


def test_scale_about_the_origin_moves_the_body():
    session, part, part_id = _box()
    _ok(_add(session, part_id, "scale", {"factor": 0.5, "center": "origin"}))
    box = part.shape.BoundingBox()
    assert (box.xmax, box.ymax, box.zmax) == pytest.approx((20.0, 20.0, 10.0))


def test_scale_per_axis_and_about_a_point():
    session, part, part_id = _box()
    _ok(_add(session, part_id, "scale", {
        "mode": "per_axis", "factor_x": 2, "factor_y": 1, "factor_z": 0.5, "center": "point", "point": [0, 0, 0],
    }))
    box = part.shape.BoundingBox()
    assert (box.xmax, box.ymax, box.zmax) == pytest.approx((80.0, 40.0, 10.0))
    assert _vol(part) == pytest.approx(40 * 40 * 20, rel=1e-9)


def test_scale_accepts_parameter_expressions_and_rejects_bad_values():
    session, part, part_id = _box()
    session.execute("param_set", {"part_id": part_id, "name": "k", "value": 3})
    _ok(_add(session, part_id, "scale", {"factor": "k - 1"}))
    assert _vol(part) == pytest.approx(40 * 40 * 20 * 8, rel=1e-9)
    session, part, part_id = _box()
    assert "factor" in _err(_add(session, part_id, "scale", {"factor": -2}))


# -- flex -----------------------------------------------------------------------------------------------------


def _bar():
    session, part, part_id = _session()
    sk = Sketch(_top())
    sk.add_rectangle(-10, -5, 10, 5)
    sid = _sketch(session, part_id, sk)
    _ok(_add(session, part_id, "extrude", {"sketch": sid, "depth": 100}))
    return session, part, part_id


def test_flex_bends_a_bar_through_ninety_degrees():
    session, part, part_id = _bar()
    before = _vol(part)
    _ok(_add(session, part_id, "flex", {"axis": "z", "bend_axis": "x", "start": 30, "end": 70, "angle": 90}))
    shape = part.shape
    assert shape.isValid() and len(shape.Solids()) == 1
    assert _vol(part) == pytest.approx(before, rel=5e-3)
    box = shape.BoundingBox()
    rho = 40 / math.radians(90)
    # the tip goes sideways: 30 mm of straight bar after the arc
    assert box.xmax == pytest.approx(rho + 30, abs=0.05)
    assert box.zmax == pytest.approx(30 + rho + 10, abs=0.05)
    assert box.xmin == pytest.approx(-10, abs=1e-6)


def test_flex_negative_angle_bends_the_other_way_and_keeps_the_part_before_the_zone():
    session, part, part_id = _bar()
    _ok(_add(session, part_id, "flex", {"start": 30, "end": 70, "angle": -45}))
    box = part.shape.BoundingBox()
    assert box.xmax == pytest.approx(10, abs=1e-6)
    assert box.xmin < -20
    low = part.shape.BoundingBox()
    assert low.zmin == pytest.approx(0, abs=1e-6)


def test_flex_defaults_to_the_whole_body_and_validates_input():
    session, part, part_id = _bar()
    _ok(_add(session, part_id, "flex", {"angle": 30}))
    assert part.shape.isValid()
    session, part, part_id = _bar()
    assert "bend_axis" in _err(_add(session, part_id, "flex", {"axis": "z", "bend_axis": "z"}))
    session, part, part_id = _bar()
    assert "彎曲" in _err(_add(session, part_id, "flex", {"start": 40, "end": 30}))
    session, part, part_id = _bar()
    assert "彎曲" in _err(_add(session, part_id, "flex", {"angle": 0}))
    # a bend radius far below the thickness of the part cannot be built
    session, part, part_id = _bar()
    assert "彎曲" in _err(_add(session, part_id, "flex", {"start": 40, "end": 41, "angle": 270}))


def test_features_need_a_solid():
    session, part, part_id = _session()
    for kind, params in (("scale", {"factor": 2}), ("flex", {"angle": 30})):
        assert "實體" in _err(_add(session, part_id, kind, params))
