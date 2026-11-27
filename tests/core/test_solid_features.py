"""fillet / chamfer / hole / shell / draft feature types: volumes against analytic values."""

from __future__ import annotations

import math

import pytest

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.kernel.references import edge_reference, face_reference
from shincad.kernel.topology import list_edges, list_faces
from shincad.kernel.volume import measure_volume
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

A, B, H = 40.0, 30.0, 20.0


def _block(width=A, depth=B, height=H):
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, width, depth)
    sk = session.execute(
        "feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}
    ).data["feature_id"]
    ex = session.execute(
        "feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sk, "depth": height}}
    ).data["feature_id"]
    return session, session.document.parts[0], part_id, ex


def _add(session, part_id, type_name, params):
    return session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params})


def _vol(part) -> float:
    return measure_volume(part.shape).value


def _faces(part, pick):
    return [f.index for f in list_faces(part.shape) if pick(f)]


def _fref(part, index):
    return {"kind": "face", "selector": face_reference(part.shape, index)}


def _eref(part, index):
    return {"kind": "edge", "selector": edge_reference(part.shape, index)}


def _top_face(part):
    return _faces(part, lambda f: f.normal and f.normal[2] > 0.9)[0]


def _top_edges(part, height=H):
    return [e.index for e in list_edges(part.shape) if abs(e.center[2] - height) < 1e-6]


def _long_top_edge(part):
    return next(e.index for e in list_edges(part.shape) if abs(e.center[2] - H) < 1e-6 and abs(e.length - A) < 1e-6)


def _state(session, result):
    assert result.ok, result.message
    return result.data["state"], result.data["message"]


# -- fillet ------------------------------------------------------------------------------------


def test_fillet_one_edge_volume():
    session, part, pid, _ = _block()
    r = _add(session, pid, "fillet", {"edges": [_eref(part, _long_top_edge(part))], "radius": 3})
    assert _state(session, r)[0] == "ok"
    assert _vol(part) == pytest.approx(A * B * H - (1 - math.pi / 4) * 9 * A, rel=1e-6)


def test_fillet_faces_equals_fillet_of_all_its_edges():
    s1, p1, pid1, _ = _block()
    s2, p2, pid2, _ = _block()
    _add(s1, pid1, "fillet", {"faces": [_fref(p1, _top_face(p1))], "radius": 2})
    _add(s2, pid2, "fillet", {"edges": [_eref(p2, i) for i in _top_edges(p2)], "radius": 2})
    assert p1.statuses[p1.features[-1].id].state == "ok"
    assert _vol(p1) == pytest.approx(_vol(p2), rel=1e-9)
    assert _vol(p1) < A * B * H


def test_fillet_tangent_chain_follows_a_rounded_outline():
    session, part, pid, _ = _block()
    vertical = [e.index for e in list_edges(part.shape) if abs(e.length - H) < 1e-6]
    r = _add(session, pid, "fillet", {"edges": [_eref(part, i) for i in vertical], "radius": 5})
    assert _state(session, r)[0] == "ok"
    rounded = _vol(part)
    # pick ONE top edge of the rounded block: the whole tangent top loop gets rounded
    one = next(e.index for e in list_edges(part.shape) if abs(e.center[2] - H) < 1e-6 and e.curve_type == "line")
    r = _add(session, pid, "fillet", {"edges": [_eref(part, one)], "radius": 2, "tangent_propagation": True})
    assert _state(session, r)[0] == "ok"
    perimeter = 2 * (A - 10) + 2 * (B - 10) + 2 * math.pi * 5
    assert rounded - _vol(part) == pytest.approx((1 - math.pi / 4) * 4 * perimeter, rel=0.05)


def test_fillet_radius_too_large_names_the_problem():
    session, part, pid, _ = _block()
    r = _add(session, pid, "fillet", {"edges": [_eref(part, _long_top_edge(part))], "radius": 50})
    assert r.ok and r.data["state"] == "error"
    assert "過大" in r.data["message"] and "最大約" in r.data["message"]


def test_fillet_needs_selection_and_a_solid():
    session, part, pid, _ = _block()
    r = _add(session, pid, "fillet", {"radius": 2})
    assert r.data["state"] == "error" and "至少選取" in r.data["message"]
    empty = Session()
    pid2 = empty.execute("part_create", {"name": "q"}).data["part_id"]
    r = _add(empty, pid2, "fillet", {"radius": 2, "edges": [{"kind": "edge", "selector": {}}]})
    assert r.data["state"] == "error" and "需要先有實體" in r.data["message"]


def test_fillet_rebuilds_after_upstream_edit_and_round_trips(tmp_path):
    session, part, pid, ex = _block()
    r = _add(session, pid, "fillet", {"edges": [_eref(part, _long_top_edge(part))], "radius": 3})
    fid = r.data["feature_id"]
    session.execute("feature_edit", {"part_id": pid, "feature_id": ex, "params": {"depth": 35}})
    assert part.statuses[fid].state == "ok"
    assert _vol(part) == pytest.approx(A * B * 35 - (1 - math.pi / 4) * 9 * A, rel=1e-6)
    path = tmp_path / "fillet.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    loaded.rebuild_all()
    again = loaded.parts[0]
    assert again.statuses[fid].state == "ok"
    assert _vol(again) == pytest.approx(_vol(part), rel=1e-9)


# -- chamfer -----------------------------------------------------------------------------------


def test_chamfer_symmetric_volume():
    session, part, pid, _ = _block()
    r = _add(session, pid, "chamfer", {"edges": [_eref(part, _long_top_edge(part))], "distance": 4})
    assert _state(session, r)[0] == "ok"
    assert _vol(part) == pytest.approx(A * B * H - 0.5 * 16 * A, rel=1e-9)


def test_chamfer_unequal_distances_flip_swaps_the_faces():
    session, part, pid, _ = _block()
    edge = _eref(part, _long_top_edge(part))
    r = _add(session, pid, "chamfer", {"edges": [edge], "distance": 6, "distance2": 2})
    assert _state(session, r)[0] == "ok"
    assert _vol(part) == pytest.approx(A * B * H - 0.5 * 6 * 2 * A, rel=1e-9)
    box = part.shape.BoundingBox()
    assert box.zmax == pytest.approx(H)

    def removed_on_top(flip: bool) -> float:
        s, p, pid2, _ = _block()
        _add(s, pid2, "chamfer", {"edges": [_eref(p, _long_top_edge(p))], "distance": 6, "distance2": 2, "flip": flip})
        top = max(f.area for f in list_faces(p.shape) if f.normal and f.normal[2] > 0.9)
        return A * B - top

    assert removed_on_top(False) != pytest.approx(removed_on_top(True))


def test_chamfer_angle_distance_volume():
    session, part, pid, _ = _block()
    r = _add(
        session,
        pid,
        "chamfer",
        {"edges": [_eref(part, _long_top_edge(part))], "mode": "angle_distance", "distance": 5, "angle": 30},
    )
    assert _state(session, r)[0] == "ok"
    leg = 5 * math.tan(math.radians(30))
    assert _vol(part) == pytest.approx(A * B * H - 0.5 * 5 * leg * A, rel=1e-9)


def test_chamfer_too_large_and_bad_angle():
    session, part, pid, _ = _block()
    edge = _eref(part, _long_top_edge(part))
    r = _add(session, pid, "chamfer", {"edges": [edge], "distance": 100})
    assert r.data["state"] == "error" and "過大" in r.data["message"]
    r = _add(session, pid, "chamfer", {"edges": [edge], "distance": 3, "mode": "angle_distance", "angle": 95})
    assert r.data["state"] == "error" and "角度" in r.data["message"]


# -- hole --------------------------------------------------------------------------------------


def _top_ref(part):
    return _fref(part, _top_face(part))


def test_simple_hole_blind_and_through_volumes():
    session, part, pid, _ = _block()
    r = _add(session, pid, "hole", {"face": _top_ref(part), "points": [[20, 15]], "diameter": 6, "depth": 8})
    assert _state(session, r)[0] == "ok"
    assert _vol(part) == pytest.approx(A * B * H - math.pi * 9 * 8, rel=1e-6)
    session2, part2, pid2, _ = _block()
    r = _add(session2, pid2, "hole", {"face": _top_ref(part2), "points": [[10, 10], [30, 20]], "diameter": 6, "end": "through_all"})
    assert _state(session2, r)[0] == "ok"
    assert _vol(part2) == pytest.approx(A * B * H - 2 * math.pi * 9 * H, rel=1e-6)


def test_counterbore_and_countersink_volumes():
    session, part, pid, _ = _block()
    r = _add(
        session,
        pid,
        "hole",
        {"face": _top_ref(part), "points": [[20, 15]], "hole_type": "counterbore", "diameter": 6,
         "cbore_diameter": 11, "cbore_depth": 4, "depth": 12},
    )
    assert _state(session, r)[0] == "ok"
    removed = math.pi * 5.5**2 * 4 + math.pi * 3**2 * (12 - 4)
    assert _vol(part) == pytest.approx(A * B * H - removed, rel=1e-6)

    s2, p2, pid2, _ = _block()
    r = _add(
        s2,
        pid2,
        "hole",
        {"face": _top_ref(p2), "points": [[20, 15]], "hole_type": "countersink", "diameter": 6,
         "csk_diameter": 12, "csk_angle": 90, "depth": 10},
    )
    assert _state(s2, r)[0] == "ok"
    cone_h = (12 - 6) / 2  # 90 degree included angle
    cone = math.pi * cone_h / 3 * (6**2 + 6 * 3 + 3**2)
    removed = cone + math.pi * 9 * (10 - cone_h)
    assert _vol(p2) == pytest.approx(A * B * H - removed, rel=1e-6)


def test_hole_size_fills_the_diameters():
    session, part, pid, _ = _block()
    r = _add(
        session,
        pid,
        "hole",
        {"face": _top_ref(part), "points": [[10, 15], [30, 15]], "hole_type": "counterbore", "size": "M6", "depth": 12},
    )
    assert _state(session, r)[0] == "ok"
    removed = 2 * (math.pi * 5.5**2 * 6.5 + math.pi * 3.3**2 * (12 - 6.5))
    assert _vol(part) == pytest.approx(A * B * H - removed, rel=1e-6)


def test_hole_errors_are_in_chinese():
    session, part, pid, _ = _block()
    top = _top_ref(part)
    cases = [
        ({"face": top, "points": [[100, 15]], "diameter": 6, "depth": 5}, "不在所選的面上"),
        ({"face": top, "points": [[2, 15]], "diameter": 6, "depth": 5}, "超出"),
        ({"face": top, "points": [[20, 15]], "depth": 5}, "diameter"),
        ({"face": top, "points": [[20, 15]], "diameter": 6}, "depth"),
        ({"face": top, "points": [[20, 15]], "hole_type": "counterbore", "diameter": 6, "cbore_diameter": 4, "cbore_depth": 2, "depth": 5}, "必須大於孔徑"),
    ]
    for params, text in cases:
        r = _add(session, pid, "hole", params)
        assert r.data["state"] == "error" and text in r.data["message"], (params, r.data["message"])
    side = _fref(part, _faces(part, lambda f: f.normal and abs(f.normal[0]) > 0.9)[0])
    r = _add(session, pid, "hole", {"face": {"kind": "face", "selector": {"filters": [{"type": "cylinder"}]}}, "points": [[0, 0]], "diameter": 3, "depth": 3})
    assert r.data["state"] == "error"
    assert side  # a side face is a valid hole face too
    r = _add(session, pid, "hole", {"face": side, "points": [[15, 10]], "diameter": 4, "depth": 5})
    assert r.data["state"] == "ok"


def test_hole_follows_a_height_change():
    session, part, pid, ex = _block()
    r = _add(session, pid, "hole", {"face": _top_ref(part), "points": [[20, 15]], "diameter": 6, "end": "through_all"})
    fid = r.data["feature_id"]
    session.execute("feature_edit", {"part_id": pid, "feature_id": ex, "params": {"depth": 33}})
    assert part.statuses[fid].state == "ok"
    assert _vol(part) == pytest.approx(A * B * 33 - math.pi * 9 * 33, rel=1e-6)


# -- shell -------------------------------------------------------------------------------------


def test_shell_inward_and_outward():
    session, part, pid, _ = _block()
    r = _add(session, pid, "shell", {"faces": [_top_ref(part)], "thickness": 2})
    assert _state(session, r)[0] == "ok"
    assert _vol(part) == pytest.approx(A * B * H - (A - 4) * (B - 4) * (H - 2), rel=1e-6)
    assert part.shape.BoundingBox().xlen == pytest.approx(A)

    s2, p2, pid2, _ = _block()
    r = _add(s2, pid2, "shell", {"faces": [_top_ref(p2)], "thickness": 2, "outward": True})
    assert _state(s2, r)[0] == "ok"
    assert p2.shape.BoundingBox().xlen == pytest.approx(A + 4)


def test_shell_errors():
    session, part, pid, _ = _block()
    r = _add(session, pid, "shell", {"faces": [_top_ref(part)], "thickness": 20})
    assert r.data["state"] == "error" and "薄殼失敗" in r.data["message"]
    r = _add(session, pid, "shell", {"faces": [], "thickness": 2})
    assert not r.ok or r.data["state"] == "error"


# -- draft -------------------------------------------------------------------------------------


def _side_faces(part):
    return _faces(part, lambda f: f.normal and abs(f.normal[2]) < 0.1)


def test_draft_side_faces_volume_and_direction():
    session, part, pid, _ = _block()
    bottom = _faces(part, lambda f: f.normal and f.normal[2] < -0.9)[0]
    params = {"neutral": _fref(part, bottom), "faces": [_fref(part, i) for i in _side_faces(part)], "angle": 3}
    r = _add(session, pid, "draft", params)
    assert _state(session, r)[0] == "ok"
    t = math.tan(math.radians(3))
    expected = A * B * H - (A + B) * t * H**2 + 4.0 / 3.0 * t * t * H**3
    assert _vol(part) == pytest.approx(expected, rel=1e-6)
    # outward normal of the bottom is -Z: the section grows downwards (wider at the bottom)
    top_area = max(f.area for f in list_faces(part.shape) if f.normal and f.normal[2] > 0.9)
    assert top_area < A * B


def test_draft_flip_and_datum_neutral_plane():
    session, part, pid, _ = _block()
    params = {
        "neutral": {"kind": "datum", "name": "top"},
        "faces": [_fref(part, i) for i in _side_faces(part)],
        "angle": 3,
    }
    r = _add(session, pid, "draft", params)
    assert _state(session, r)[0] == "ok"
    # the top datum plane has normal +Z: the section grows upwards (wider at the top)
    top_area = max(f.area for f in list_faces(part.shape) if f.normal and f.normal[2] > 0.9)
    assert top_area > A * B
    s2, p2, pid2, _ = _block()
    r = _add(s2, pid2, "draft", {**params, "faces": [_fref(p2, i) for i in _side_faces(p2)], "flip": True})
    assert _state(s2, r)[0] == "ok"
    top_area2 = max(f.area for f in list_faces(p2.shape) if f.normal and f.normal[2] > 0.9)
    assert top_area2 < A * B


def test_draft_errors_and_rebuild():
    session, part, pid, ex = _block()
    bottom = _faces(part, lambda f: f.normal and f.normal[2] < -0.9)[0]
    top = _top_face(part)
    r = _add(session, pid, "draft", {"neutral": _fref(part, bottom), "faces": [_fref(part, top)], "angle": 3})
    assert r.data["state"] == "error" and "平行" in r.data["message"]
    r = _add(session, pid, "draft", {"neutral": _fref(part, bottom), "faces": [_fref(part, i) for i in _side_faces(part)], "angle": 120})
    assert r.data["state"] == "error"
    good = _add(session, pid, "draft", {"neutral": _fref(part, bottom), "faces": [_fref(part, i) for i in _side_faces(part)], "angle": 3})
    fid = good.data["feature_id"]
    session.execute("feature_edit", {"part_id": pid, "feature_id": ex, "params": {"depth": 30}})
    assert part.statuses[fid].state == "ok"
    t = math.tan(math.radians(3))
    assert _vol(part) == pytest.approx(A * B * 30 - (A + B) * t * 900 + 4.0 / 3.0 * t * t * 27000, rel=1e-6)


def test_schemas_are_documented_in_chinese():
    from shincad.core.features import get_feature_type

    for name in ("fillet", "chamfer", "hole", "shell", "draft"):
        feature_type = get_feature_type(name)
        assert feature_type.description
        for key, prop in feature_type.schema["properties"].items():
            if key not in ("tangent_propagation",):
                assert prop.get("description"), (name, key)
