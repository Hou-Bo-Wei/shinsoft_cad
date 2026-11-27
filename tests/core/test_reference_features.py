"""Reference geometry feature types: ref_plane (基準面) and ref_axis (基準軸)."""

from __future__ import annotations

import pytest

from shincad.core.reference_features import describe_reference
from shincad.core.session import Session
from shincad.kernel.references import edge_reference, face_reference, vertex_reference
from shincad.kernel.topology import list_edges, list_faces
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane


def _part_with_block(width=40.0, depth=30.0, height=10.0):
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


def test_plane_offset_from_a_datum_plane_and_flip():
    session, part, pid, _ = _part_with_block()
    r = _add(session, pid, "ref_plane", {"base": {"kind": "datum", "name": "front"}, "offset": 30})
    assert r.ok and r.data["state"] == "ok"
    plane = part.resolved[r.data["feature_id"]]
    assert plane["kind"] == "plane"
    assert plane["origin"] == pytest.approx([0, -30, 0])  # the front plane's normal is -Y
    flipped = _add(session, pid, "ref_plane", {"base": {"kind": "datum", "name": "front"}, "offset": 30, "flip": True})
    assert part.resolved[flipped.data["feature_id"]]["origin"] == pytest.approx([0, 30, 0])
    assert part.shape is not None  # reference geometry never changes the solid


def test_plane_offset_from_a_face_follows_the_solid():
    session, part, pid, ex = _part_with_block()
    top = next(f.index for f in list_faces(part.shape) if f.normal and f.normal[2] > 0.9)
    ref = {"kind": "face", "selector": face_reference(part.shape, top)}
    r = _add(session, pid, "ref_plane", {"base": ref, "offset": 5})
    fid = r.data["feature_id"]
    assert part.resolved[fid]["origin"] == pytest.approx([0, 0, 15])
    session.execute("feature_edit", {"part_id": pid, "feature_id": ex, "params": {"depth": 20}})
    assert part.resolved[fid]["origin"] == pytest.approx([0, 0, 25])
    assert part.statuses[fid].state == "ok"


def test_plane_from_another_reference_plane():
    session, part, pid, _ = _part_with_block()
    first = _add(session, pid, "ref_plane", {"base": {"kind": "datum", "name": "top"}, "offset": 10}).data["feature_id"]
    second = _add(session, pid, "ref_plane", {"base": {"kind": "plane_feature", "feature": first}, "offset": 5})
    assert part.resolved[second.data["feature_id"]]["origin"] == pytest.approx([0, 0, 15])


def test_plane_errors_are_reported_per_feature():
    session, part, pid, _ = _part_with_block()
    cases = [
        ({"base": {"kind": "datum", "name": "nope"}, "offset": 5}, "未知的標準基準面"),
        ({"base": {"kind": "bogus"}, "offset": 5}, "kind"),
        ({"base": {"kind": "plane_feature", "feature": "f99"}, "offset": 5}, "找不到上游特徵"),
        ({"base": {"kind": "datum", "name": "top"}, "offset": -5}, "正數"),
        ({"base": {"kind": "face", "selector": {"filters": [{"type": "sphere"}]}}, "offset": 5}, "失效"),
    ]
    for params, text in cases:
        r = _add(session, pid, "ref_plane", params)
        assert r.ok
        assert r.data["state"] == "error" and text in r.data["message"], (params, r.data["message"])


def test_plane_feature_must_be_a_plane():
    session, part, pid, ex = _part_with_block()
    r = _add(session, pid, "ref_plane", {"base": {"kind": "plane_feature", "feature": ex}, "offset": 5})
    assert r.data["state"] == "error" and "不是基準面" in r.data["message"]


def test_axis_from_an_edge_two_points_a_cylinder_and_two_planes():
    session, part, pid, ex = _part_with_block()
    shape = part.shape
    edge = next(e for e in list_edges(shape) if e.curve_type == "line" and abs(e.direction[2]) > 0.9)
    r = _add(session, pid, "ref_axis", {"mode": "edge", "edge": {"kind": "edge", "selector": edge_reference(shape, edge.index)}})
    axis = part.resolved[r.data["feature_id"]]
    assert axis["kind"] == "axis" and abs(axis["direction"][2]) == pytest.approx(1)

    vertices = shape.Vertices()
    a, b = vertices[0], vertices[1]
    points = [{"kind": "vertex", **vertex_reference(shape, 0)}, {"kind": "vertex", **vertex_reference(shape, 1)}]
    r = _add(session, pid, "ref_axis", {"mode": "points", "points": points})
    axis = part.resolved[r.data["feature_id"]]
    assert axis["origin"] == pytest.approx([a.X, a.Y, a.Z])
    r = _add(session, pid, "ref_axis", {"mode": "points", "points": [{"kind": "point", "xyz": [1, 2, 3]}] * 2})
    assert r.data["state"] == "error" and "重合" in r.data["message"]

    r = _add(
        session,
        pid,
        "ref_axis",
        {"mode": "planes", "planes": [{"kind": "datum", "name": "top"}, {"kind": "datum", "name": "right"}]},
    )
    axis = part.resolved[r.data["feature_id"]]
    assert abs(axis["direction"][1]) == pytest.approx(1)  # XY and YZ meet along Y
    r = _add(
        session,
        pid,
        "ref_axis",
        {"mode": "planes", "planes": [{"kind": "datum", "name": "top"}, {"kind": "datum", "name": "top"}]},
    )
    assert r.data["state"] == "error" and "平行" in r.data["message"]


def test_axis_of_a_cylindrical_face_and_use_of_an_axis_feature():
    session, part, pid, ex = _part_with_block()
    circle = Sketch(SketchPlane.named("top"))
    circle.add_circle_xy(10, 10, 4)
    sk = _add(session, pid, "sketch", {"sketch": circle.to_dict()}).data["feature_id"]
    _add(session, pid, "extrude", {"sketch": sk, "depth": 30, "mode": "add"})
    face = {"kind": "face", "selector": {"filters": [{"type": "cylinder"}], "pick": "largest"}}
    r = _add(session, pid, "ref_axis", {"mode": "surface", "face": face})
    axis = part.resolved[r.data["feature_id"]]
    assert axis["origin"][:2] == pytest.approx([10, 10]) and abs(axis["direction"][2]) == pytest.approx(1)
    again = _add(session, pid, "ref_axis", {"mode": "edge", "edge": {"kind": "axis_feature", "feature": r.data["feature_id"]}})
    assert part.resolved[again.data["feature_id"]]["origin"][:2] == pytest.approx([10, 10])
    wrong = _add(session, pid, "ref_axis", {"mode": "edge", "edge": {"kind": "axis_feature", "feature": ex}})
    assert wrong.data["state"] == "error" and "不是基準軸" in wrong.data["message"]


def test_axis_needs_the_field_of_its_mode():
    session, part, pid, _ = _part_with_block()
    r = _add(session, pid, "ref_axis", {"mode": "planes"})
    assert r.data["state"] == "error" and "planes" in r.data["message"]


def test_reference_features_survive_save_and_load(tmp_path):
    from shincad.core.fileio import load_document, save_document

    session, part, pid, _ = _part_with_block()
    fid = _add(session, pid, "ref_plane", {"base": {"kind": "datum", "name": "right"}, "offset": 12}).data["feature_id"]
    save_document(session.document, tmp_path / "a.shcad")
    loaded = load_document(tmp_path / "a.shcad")
    assert loaded.parts[0].resolved[fid]["origin"] == pytest.approx([12, 0, 0])


def test_tool_schemas_describe_the_references():
    from shincad.core.features import get_feature_type

    plane = get_feature_type("ref_plane")
    assert plane.label == "基準面" and not plane.produces_geometry
    assert "offset" in plane.schema["properties"] and plane.description
    for key, prop in plane.schema["properties"].items():
        assert prop["description"], key
    axis = get_feature_type("ref_axis")
    assert axis.label == "基準軸"
    for key, prop in axis.schema["properties"].items():
        assert prop["description"], key


def test_describe_reference_texts():
    assert describe_reference({"kind": "datum", "name": "front"}) == "前視基準面"
    assert describe_reference({"kind": "plane_feature", "feature": "f3"}, lambda i: "基準面1") == "基準面1"
    box_top = {"kind": "face", "selector": {"filters": [{"type": "plane"}, {"normal": {"dir": [0, 0, 1]}}]}}
    assert describe_reference(box_top) == "面（法向 +Z）"
    assert describe_reference({"kind": "vertex", "near": [1, 2, 3]}) == "點（1, 2, 3）"
    assert describe_reference(None) == "（未選取）"


def test_plane_at_an_angle_about_an_axis():
    session, part, pid, _ = _part_with_block()
    base = {"kind": "datum", "name": "top"}
    axis = {"kind": "datum_axis", "name": "x"}
    r = _add(session, pid, "ref_plane", {"mode": "angle", "base": base, "axis": axis, "angle": 90})
    fid = r.data["feature_id"]
    assert r.data["state"] == "ok", r.data
    frame = part.resolved[fid]
    from shincad.kernel.references import PlaneFrame

    normal = PlaneFrame(tuple(frame["origin"]), tuple(frame["x_dir"]), tuple(frame["y_dir"])).normal
    assert normal == pytest.approx((0, -1, 0))
    flipped = _add(session, pid, "ref_plane", {"mode": "angle", "base": base, "axis": axis, "angle": 90, "flip": True})
    f2 = part.resolved[flipped.data["feature_id"]]
    assert PlaneFrame(tuple(f2["origin"]), tuple(f2["x_dir"]), tuple(f2["y_dir"])).normal == pytest.approx((0, 1, 0))


def test_angle_plane_about_a_block_edge_follows_the_block():
    session, part, pid, ex = _part_with_block()
    shape = part.shape
    edge = next(
        e for e in list_edges(shape)
        if e.curve_type == "line" and abs(e.direction[0]) > 0.9 and e.center[1] == pytest.approx(0) and e.center[2] == pytest.approx(10)
    )
    ref = {"kind": "edge", "selector": edge_reference(shape, edge.index)}
    top = next(f.index for f in list_faces(shape) if f.normal and f.normal[2] > 0.9)
    r = _add(
        session, pid, "ref_plane",
        {"mode": "angle", "base": {"kind": "face", "selector": face_reference(shape, top)}, "axis": ref, "angle": 30},
    )
    fid = r.data["feature_id"]
    assert r.data["state"] == "ok", r.data
    assert part.resolved[fid]["origin"][2] == pytest.approx(10)
    session.execute("feature_edit", {"part_id": pid, "feature_id": ex, "params": {"depth": 25}})
    assert part.statuses[fid].state == "ok"
    assert part.resolved[fid]["origin"][2] == pytest.approx(25)


def test_plane_mode_errors():
    session, part, pid, _ = _part_with_block()
    base = {"kind": "datum", "name": "top"}
    cases = [
        ({"base": base}, "必須提供 offset"),
        ({"mode": "angle", "base": base, "angle": 10}, "必須提供 axis"),
        ({"mode": "angle", "base": base, "axis": {"kind": "datum_axis", "name": "x"}}, "必須提供 angle"),
        ({"mode": "angle", "base": base, "axis": {"kind": "datum_axis", "name": "z"}, "angle": 10}, "平行"),
        ({"mode": "angle", "base": base, "axis": {"kind": "datum_axis", "name": "q"}, "angle": 10}, "x、y 或 z"),
    ]
    for params, text in cases:
        r = _add(session, pid, "ref_plane", params)
        assert r.data["state"] == "error" and text in r.data["message"], (params, r.data["message"])
