"""Wave AE: thread data, tapped / pipe-tapped holes, cosmetic threads, modeled threads, merge/scope on sweep,
loft and hole. Volumes are compared with analytic values."""

from __future__ import annotations

import math

import pytest

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.core.thread_features import thread_marks
from shincad.kernel import thread_data
from shincad.kernel.references import edge_reference, face_reference
from shincad.kernel.topology import list_edges, list_faces
from shincad.kernel.volume import measure_volume
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

# -- helpers ------------------------------------------------------------------------------------


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    return session, session.document.parts[0], part_id


def _add(session, part_id, type_name, params, name=""):
    return session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params, "name": name})


def _ok(result):
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _err(result) -> str:
    assert result.ok, result.message
    assert result.data["state"] == "error", "expected the feature to fail"
    return result.data["message"]


def _vol(part) -> float:
    return measure_volume(part.shape).value


def _sketch(session, part_id, sketch):
    return _ok(_add(session, part_id, "sketch", {"sketch": sketch.to_dict()}))


def _block(width=40.0, depth=30.0, height=20.0):
    session, part, pid = _session()
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, width, depth)
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": height}))
    return session, part, pid


def _face_where(part, pick):
    for f in list_faces(part.shape):
        if pick(f):
            return {"kind": "face", "selector": face_reference(part.shape, f.index)}
    raise AssertionError("no such face")


def _top(part):
    return _face_where(part, lambda f: f.normal and f.normal[2] > 0.9)


def _boss(radius=3.0, height=20.0):
    """A plate with a cylindrical boss on top (an M6 stud)."""
    session, part, pid = _block(30, 30, 5)
    sk = Sketch(SketchPlane.named("top"))
    centre = sk.add_point(15, 15)
    sk.add_circle(centre, radius)
    sid = _sketch(session, pid, sk)
    # the sketch plane is z=0; extrude from the plate top via face sketch is not needed: build a tall boss from z=0
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": height}))
    return session, part, pid


# -- thread data --------------------------------------------------------------------------------


def test_metric_table_pitches_and_tap_drills():
    m6 = thread_data.metric_spec("M6")
    assert (m6.major, m6.pitch, m6.tap_drill, m6.designation) == (6.0, 1.0, 5.0, "M6x1.0")
    assert thread_data.metric_spec("M8", "fine").designation == "M8x1.0"
    assert thread_data.metric_spec("M10").designation == "M10x1.5"
    assert thread_data.metric_spec("M12", "fine").pitch == 1.25
    assert thread_data.metric_spec("M12", "fine").tap_drill == pytest.approx(10.75)
    assert thread_data.parse_size("M8x1").pitch == 1.0
    assert thread_data.parse_size("Rc1/4").tapered
    assert len(thread_data.METRIC_SIZES) == 16 and thread_data.METRIC_SIZES[0] == "M2" and thread_data.METRIC_SIZES[-1] == "M24"
    with pytest.raises(thread_data.ThreadError):
        thread_data.metric_spec("M7")


def test_minor_diameters_follow_iso():
    m10 = thread_data.metric_spec("M10")
    assert m10.minor_external == pytest.approx(10 - 1.2268 * 1.5, abs=0.01)  # d3
    assert m10.minor_internal == pytest.approx(10 - 1.0825 * 1.5, abs=0.01)  # D1 (close to the 8.5 tap drill)


# -- tapped holes -------------------------------------------------------------------------------


def test_tapped_hole_uses_the_tap_drill_diameter():
    session, part, pid = _block()
    before = _vol(part)
    _ok(_add(session, pid, "hole", {
        "face": _top(part), "points": [[20, 15]], "hole_type": "tapped", "thread_size": "M6",
        "end": "blind", "depth": 15, "thread_depth": 12,
    }))
    assert before - _vol(part) == pytest.approx(math.pi * 2.5 ** 2 * 15, rel=1e-6)  # Ø5.0 x 15


def test_tapped_hole_fine_series_and_override():
    session, part, pid = _block()
    before = _vol(part)
    _ok(_add(session, pid, "hole", {
        "face": _top(part), "points": [[20, 15]], "hole_type": "tapped", "thread_size": "M8",
        "thread_series": "fine", "end": "through_all",
    }))
    assert before - _vol(part) == pytest.approx(math.pi * 3.5 ** 2 * 20, rel=1e-6)  # M8x1 drills Ø7


def test_tapped_hole_errors_are_reported():
    session, part, pid = _block()
    assert "thread_size" in _err(_add(session, pid, "hole", {
        "face": _top(part), "points": [[20, 15]], "hole_type": "tapped", "depth": 5}))
    assert "孔深" in _err(_add(session, pid, "hole", {
        "face": _top(part), "points": [[20, 15]], "hole_type": "tapped", "thread_size": "M6", "depth": 5, "thread_depth": 9}))


def test_pipe_tapped_hole_is_a_taper():
    session, part, pid = _block(50, 50, 30)
    before = _vol(part)
    _ok(_add(session, pid, "hole", {
        "face": _top(part), "points": [[25, 25]], "hole_type": "pipe_tapped", "pipe_size": "Rc1/4", "depth": 16,
    }))
    removed = before - _vol(part)
    r_top, r_bottom = 11.2 / 2, 11.2 / 2 - 16 / 32
    frustum = math.pi * 16 / 3 * (r_top ** 2 + r_top * r_bottom + r_bottom ** 2)
    assert removed == pytest.approx(frustum, rel=1e-3)
    assert "深度" in _err(_add(session, pid, "hole", {
        "face": _top(part), "points": [[25, 25]], "hole_type": "pipe_tapped", "pipe_size": "Rc1/4", "end": "through_all"}))


def test_tapped_hole_marks_for_display_and_drawing():
    session, part, pid = _block()
    _ok(_add(session, pid, "hole", {
        "face": _top(part), "points": [[10, 10], [30, 20]], "hole_type": "tapped", "thread_size": "M6",
        "end": "blind", "depth": 15, "thread_depth": 12,
    }))
    marks = thread_marks(part)
    assert len(marks) == 2
    for mark in marks:
        assert mark.internal and mark.major == 6.0 and mark.length == pytest.approx(12.0)
        assert mark.axis == pytest.approx((0, 0, -1))
        assert mark.origin[2] == pytest.approx(20.0)
        assert mark.label == "M6x1.0"
    assert sorted(round(m.origin[0]) for m in marks) == [10, 30]


def test_cosmetic_flag_off_hides_the_marks():
    session, part, pid = _block()
    _ok(_add(session, pid, "hole", {
        "face": _top(part), "points": [[10, 10]], "hole_type": "tapped", "thread_size": "M6", "depth": 10, "cosmetic": False,
    }))
    assert thread_marks(part) == []


# -- cosmetic thread ----------------------------------------------------------------------------


def _cyl_face(part):
    return _face_where(part, lambda f: f.surface_type == "cylinder")


def test_cosmetic_thread_on_a_stud_does_not_change_the_solid():
    session, part, pid = _boss()
    before = _vol(part)
    fid = _ok(_add(session, pid, "cosmetic_thread", {"target": _cyl_face(part), "end": "blind", "length": 8}))
    assert _vol(part) == pytest.approx(before)
    (mark,) = thread_marks(part)
    assert mark.feature_id == fid and not mark.internal
    assert mark.major == 6.0 and mark.length == 8.0 and mark.label == "M6x1.0-6g"  # size inferred from Ø6
    assert mark.minor == pytest.approx(6 - 2 * 0.6134, abs=1e-6)
    assert mark.origin[2] == pytest.approx(20.0) and mark.axis == pytest.approx((0, 0, -1))  # from the free end


def test_cosmetic_thread_inside_a_hole_is_internal():
    session, part, pid = _block()
    _ok(_add(session, pid, "hole", {"face": _top(part), "points": [[20, 15]], "diameter": 5, "depth": 15}))
    _ok(_add(session, pid, "cosmetic_thread", {"target": _cyl_face(part), "size": "M6", "end": "through_all"}))
    (mark,) = thread_marks(part)
    assert mark.internal and mark.length == pytest.approx(15.0) and mark.label == "M6x1.0-6H"
    assert mark.origin[2] == pytest.approx(20.0)


def test_cosmetic_thread_from_an_edge_starts_there():
    session, part, pid = _boss()
    edge = next(e for e in list_edges(part.shape) if abs(e.center[2] - 5.0) < 1e-6 and e.curve_type == "circle")
    ref = {"kind": "edge", "selector": edge_reference(part.shape, edge.index)}
    _ok(_add(session, pid, "cosmetic_thread", {"target": ref, "length": 5, "size": "M6", "thread_class": "6e"}))
    (mark,) = thread_marks(part)
    assert mark.origin[2] == pytest.approx(5.0) and mark.axis[2] > 0.9 and mark.label.endswith("-6e")


def test_cosmetic_thread_errors():
    session, part, pid = _boss()
    assert "超過" in _err(_add(session, pid, "cosmetic_thread", {"target": _cyl_face(part), "length": 99}))
    assert "length" in _err(_add(session, pid, "cosmetic_thread", {"target": _cyl_face(part)}))
    plane = _top(part)
    assert "圓柱" in _err(_add(session, pid, "cosmetic_thread", {"target": plane, "length": 3, "size": "M6"}))


def test_cosmetic_thread_survives_save_and_load(tmp_path):
    session, part, pid = _boss()
    _ok(_add(session, pid, "cosmetic_thread", {"target": _cyl_face(part), "length": 8}))
    path = tmp_path / "t.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    again = loaded.parts[0]
    assert len(thread_marks(again)) == 1


# -- modeled thread -----------------------------------------------------------------------------


def test_external_thread_cut_volume_is_plausible():
    session, part, pid = _boss()
    before = _vol(part)
    _ok(_add(session, pid, "thread", {"target": _cyl_face(part), "size": "M6", "end": "blind", "length": 8}))
    removed = before - _vol(part)
    # groove area (7/8 P wide at the surface, 0.6134 P deep, 30 degree flanks) x helix length at the centroid
    p, h = 1.0, 0.6134
    tip = 0.875 * p - 2 * h * math.tan(math.radians(30))
    area = (0.875 * p + tip) / 2 * h
    centroid = 3.0 - h * (0.875 * p + 2 * tip) / (3 * (0.875 * p + tip))
    expected = area * 2 * math.pi * centroid * 8 / p
    assert removed == pytest.approx(expected, rel=0.35)
    assert 20 < removed < 80
    assert part.shape.isValid()


def test_internal_thread_in_a_tap_drill_hole():
    session, part, pid = _block()
    _ok(_add(session, pid, "hole", {"face": _top(part), "points": [[20, 15]], "hole_type": "tapped", "thread_size": "M6", "end": "through_all"}))
    before = _vol(part)
    _ok(_add(session, pid, "thread", {"target": _cyl_face(part), "size": "M6", "end": "through_all"}))
    removed = before - _vol(part)
    assert 25 < removed < 90  # the groove is cut out of the Ø5 wall up to the M6 major diameter
    assert part.shape.isValid()


def test_thread_ridge_add_on_a_core_cylinder():
    session, part, pid = _boss(radius=3.0 - 0.6134)
    before = _vol(part)
    _ok(_add(session, pid, "thread", {"target": _cyl_face(part), "size": "M6", "mode": "add", "end": "blind", "length": 8}))
    assert 15 < _vol(part) - before < 70
    assert part.shape.isValid()


def test_left_hand_thread_builds_and_pipe_threads_are_refused():
    session, part, pid = _boss()
    _ok(_add(session, pid, "thread", {"target": _cyl_face(part), "size": "M6", "length": 6, "left_hand": True}))
    assert "錐管" in _err(_add(session, pid, "thread", {"target": _cyl_face(part), "size": "Rc1/4", "length": 6}))


# -- merge / scope on sweep, loft and hole -------------------------------------------------------


def _two_bodies():
    """Two separate blocks (the second one added with merge=false)."""
    session, part, pid = _block(20, 20, 10)
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(40, 0, 60, 20)
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": 10, "merge": False}))
    assert len(part.shape.Solids()) == 2
    return session, part, pid


def test_sweep_and_loft_accept_merge_and_scope():
    from shincad.sketch.sweep_features import _LOFT_SCHEMA, _SWEEP_SCHEMA

    for schema in (_SWEEP_SCHEMA, _LOFT_SCHEMA):
        assert {"merge", "scope", "scope_bodies"} <= set(schema["properties"])


def _overlapping_sweep(merge: bool):
    session, part, pid = _block(20, 20, 10)
    profile = Sketch(SketchPlane.named("front"))
    profile.add_rectangle(10, 0, 14, 4)
    pid_profile = _sketch(session, pid, profile)
    path = Sketch(SketchPlane.named("top"))
    a, b = path.add_point(12, 0), path.add_point(12, 30)
    path.add_line(a, b)
    pid_path = _sketch(session, pid, path)
    _ok(_add(session, pid, "sweep", {"profile": pid_profile, "path": pid_path, "merge": merge}))
    return part


def test_sweep_with_merge_false_makes_a_separate_body():
    separate, merged = _overlapping_sweep(False), _overlapping_sweep(True)
    assert len(merged.shape.Solids()) == 1
    assert len(separate.shape.Solids()) == 2
    assert _vol(separate) == pytest.approx(20 * 20 * 10 + 4 * 4 * 30, rel=1e-6)  # overlapping bodies are not fused
    assert _vol(merged) < _vol(separate)


def test_sweep_cut_with_scope_selected_only_cuts_that_body():
    session, part, pid = _two_bodies()
    from shincad.kernel.bodies import body_reference, list_bodies

    infos = list_bodies(part.shape)
    first = min(infos, key=lambda b: b.center[0])
    profile = Sketch(SketchPlane.named("front"))
    profile.add_rectangle(-5, 8, 65, 12)  # a notch along both bodies' tops
    pid_profile = _sketch(session, pid, profile)
    path = Sketch(SketchPlane.named("top"))
    a, b = path.add_point(0, 0), path.add_point(0, 20)
    path.add_line(a, b)
    pid_path = _sketch(session, pid, path)
    before = _vol(part)
    scope = [body_reference(part.shape, first.index)]
    _ok(_add(session, pid, "sweep", {"profile": pid_profile, "path": pid_path, "mode": "cut", "scope": "selected", "scope_bodies": scope}))
    assert len(part.shape.Solids()) == 2
    # only the first block (x 0..20) loses its top 2 mm: 20 x 2 x 20
    assert before - _vol(part) == pytest.approx(20 * 2 * 20, rel=1e-6)
    second = max(list_bodies(part.shape), key=lambda b: b.center[0])
    assert second.volume == pytest.approx(20 * 20 * 10, rel=1e-6)  # untouched


def test_hole_scope_selected_leaves_the_other_body_alone():
    session, part, pid = _two_bodies()
    from shincad.kernel.bodies import body_reference, list_bodies

    second = max(list_bodies(part.shape), key=lambda b: b.center[0])
    face = _face_where(part, lambda f: f.normal and f.normal[2] > 0.9 and f.center[0] > 30)
    before = _vol(part)
    scope = [body_reference(part.shape, second.index)]
    _ok(_add(session, pid, "hole", {
        "face": face, "points": [[50, 10]], "diameter": 4, "depth": 6, "scope": "selected", "scope_bodies": scope,
    }))
    assert before - _vol(part) == pytest.approx(math.pi * 4 * 6, rel=1e-6)


# -- replace face and delete-and-fill ------------------------------------------------------------


def _taller_neighbour():
    session, part, pid = _block(20, 20, 10)
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(40, 0, 60, 20)
    sid = _sketch(session, pid, sk)
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": 14, "merge": False}))
    return session, part, pid


def test_replace_face_moves_the_top_onto_the_face_of_another_body():
    session, part, pid = _taller_neighbour()
    mine = _face_where(part, lambda f: f.normal and f.normal[2] > 0.9 and abs(f.center[2] - 10) < 1e-6)
    tool = _face_where(part, lambda f: f.normal and f.normal[2] > 0.9 and abs(f.center[2] - 14) < 1e-6)
    _ok(_add(session, pid, "replace_face", {"faces": [mine], "tool": tool}))
    assert _vol(part) == pytest.approx(20 * 20 * 14 + 20 * 20 * 14, rel=1e-6)
    assert len(part.shape.Solids()) == 2


def test_replace_face_with_a_reference_plane_and_its_errors():
    session, part, pid = _block(20, 20, 10)
    plane = _ok(_add(session, pid, "ref_plane", {"base": {"kind": "datum", "name": "top"}, "offset": 6}))
    _ok(_add(session, pid, "replace_face", {"faces": [_top(part)], "tool": {"kind": "plane_feature", "feature": plane}}))
    assert _vol(part) == pytest.approx(20 * 20 * 6, rel=1e-6)
    # the top is already on the plane now: nothing left to replace
    assert "沒有改變" in _err(_add(session, pid, "replace_face", {"faces": [_top(part)], "tool": {"kind": "plane_feature", "feature": plane}}))
    assert not _add(session, pid, "replace_face", {"faces": [], "tool": _top(part)}).ok


def test_delete_face_fill_mode_closes_a_hole():
    session, part, pid = _block()
    _ok(_add(session, pid, "hole", {"face": _top(part), "points": [[20, 15]], "diameter": 8, "end": "through_all"}))
    wall = _cyl_face(part)
    _ok(_add(session, pid, "delete_face", {"faces": [wall], "mode": "fill"}))
    assert _vol(part) == pytest.approx(40 * 30 * 20, rel=1e-5)
    assert not [f for f in list_faces(part.shape) if f.surface_type == "cylinder"]
