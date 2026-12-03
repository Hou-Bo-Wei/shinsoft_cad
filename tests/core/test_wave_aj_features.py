"""Wave AJ feature types: forming_tool (+ marks in the flat pattern), convert_to_sheet_metal, unfold / fold,
edge_flange_profile, miter corner reliefs, and the mold features (shrink, parting_line, shut_off, parting_surface,
tooling_split)."""

from __future__ import annotations

import math

import pytest

from shincad.core.commands import default_registry
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.core.sheetmetal_features import flat_pattern_for_part
from shincad.kernel import sheetmetal as sm
from shincad.kernel import surfaces as surf
from shincad.kernel.references import edge_reference, face_reference
from shincad.kernel.topology import list_edges, list_faces
from shincad.llm.assistant_tools import build_toolset
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

T, R, K = 1.5, 2.0, 0.4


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


def _sketch_rect(session, pid, plane, x0, y0, x1, y1):
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_rectangle(x0, y0, x1, y1)
    return _ok(_add(session, pid, "sketch", {"sketch": sketch.to_dict()}))


def _plate(session, pid, **sheet):
    _ok(_add(session, pid, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K, **sheet}))
    sid = _sketch_rect(session, pid, "top", 0, 0, 100, 60)
    return _ok(_add(session, pid, "base_flange", {"sketch": sid}))


def _edge_ref(part, **where):
    for e in list_edges(part.shape):
        c = dict(zip("xyz", e.center))
        if e.curve_type == "line" and all(abs(c[k] - v) < 1e-6 for k, v in where.items()):
            return {"kind": "edge", "selector": edge_reference(part.shape, e.index)}
    raise AssertionError(where)


def _face_ref(part, pick):
    for info in list_faces(part.shape):
        if pick(info):
            return {"kind": "face", "selector": face_reference(part.shape, info.index)}
    raise AssertionError("no such face")


def _top(part):
    return _face_ref(part, lambda i: i.surface_type == "plane" and i.normal[2] > 0.99 and abs(i.center[2] - T) < 1e-6)


# -- forming tools -------------------------------------------------------------------------------------------------------------


def test_forming_tools_are_added_to_the_sheet_and_marked_in_the_flat_pattern():
    session, part, pid = _session()
    _plate(session, pid)
    plate_volume = part.shape.Volume()
    _ok(_add(session, pid, "forming_tool", {"face": _top(part), "tool": "dimple", "position": [30, 30, T], "diameter": 10, "height": 3}))
    _ok(_add(session, pid, "forming_tool", {
        "face": _top(part), "tool": "louver", "position": [70, 30, T], "length": 20, "width": 8, "angle": 30, "rotation": 90}))
    assert part.shape.Volume() > plate_volume - 1.0 and len(part.shape.Solids()) == 1
    assert [f.name for f in part.features if f.type == "forming_tool"] == ["凸點1", "百葉窗1"]
    flat = flat_pattern_for_part(part)
    assert flat.bounding_box == pytest.approx((100.0, 60.0), abs=1e-6)  # not flattened: the sheet stays a plain plate
    assert flat.area == pytest.approx(6000.0, rel=1e-9)
    assert [m.tool for m in flat.marks] == ["dimple", "louver"]
    by_tool = {m.tool: m for m in flat.marks}
    assert by_tool["dimple"].center == pytest.approx((-20.0, 0.0), abs=1e-6)  # (30, 30) against the plate centre (50, 30)
    assert by_tool["louver"].center == pytest.approx((20.0, 0.0), abs=1e-6)
    xs = [p[0] for p in by_tool["dimple"].outline]
    assert max(xs) - min(xs) == pytest.approx(10.0, abs=0.2)
    assert len(flat.solid.Solids()) > 1  # the marks are drawn into the flat display


def test_marks_follow_the_forming_tool_onto_the_bottom_face_and_through_a_bend():
    session, part, pid = _session()
    _plate(session, pid)
    bottom = _face_ref(part, lambda i: i.surface_type == "plane" and i.normal[2] < -0.99)
    _ok(_add(session, pid, "forming_tool", {"face": bottom, "tool": "rib", "position": [40, 30, 0], "length": 24, "width": 8, "height": 2}))
    _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20}))
    flat = flat_pattern_for_part(part)
    assert len(flat.marks) == 1 and flat.marks[0].tool == "rib"
    assert len(flat.bends) == 1
    # the plate is 100 wide and the bend moves the flat pattern; the mark stays on the plate side of the bend
    assert flat.marks[0].center[0] < 50.0


def test_forming_tool_dxf_has_a_forming_layer(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    session, part, pid = _session()
    _plate(session, pid)
    _ok(_add(session, pid, "forming_tool", {"face": _top(part), "tool": "extruded_hole", "position": [30, 30, T], "diameter": 6, "height": 3}))
    path = tmp_path / "formed.dxf"
    result = session.execute("flat_pattern_export_dxf", {"part_id": pid, "path": str(path)})
    assert result.ok and result.data["forming_marks"] == 1
    msp = ezdxf.readfile(path).modelspace()
    forming = [e for e in msp if e.dxf.layer == "FORMING"]
    assert {e.dxftype() for e in forming} == {"LWPOLYLINE", "LINE", "TEXT"}
    assert [e.dxf.text for e in forming if e.dxftype() == "TEXT"] == ["抽牙孔"]
    info = session.execute("flat_pattern_info", {"part_id": pid})
    assert info.data["forming_marks"][0]["tool"] == "extruded_hole"


def test_forming_tool_errors_are_reported_on_the_feature():
    session, part, pid = _session()
    _plate(session, pid)
    assert "超出" in _err(_add(session, pid, "forming_tool", {"face": _top(part), "tool": "dimple", "position": [3, 30, T], "diameter": 10, "height": 3}))
    assert "半徑" in _err(_add(session, pid, "forming_tool", {"face": _top(part), "tool": "dimple", "diameter": 10, "height": 9}))
    refused = _add(session, pid, "forming_tool", {"face": _top(part), "tool": "sphere"})
    assert not refused.ok


def test_forming_tool_without_sheet_metal_parameters_asks_for_them():
    session, part, pid = _session()
    sid = _sketch_rect(session, pid, "top", 0, 0, 40, 40)
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": 2}))
    message = _err(_add(session, pid, "forming_tool", {"face": _top_of(part, 2.0), "tool": "dimple", "diameter": 6, "height": 2}))
    assert "鈑金" in message


def _top_of(part, z):
    return _face_ref(part, lambda i: i.surface_type == "plane" and i.normal[2] > 0.99 and abs(i.center[2] - z) < 1e-6)


# -- convert to sheet metal --------------------------------------------------------------------------------------------------


def _shelled_box(session, pid):
    sid = _sketch_rect(session, pid, "top", 0, 0, 80, 50)
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": 30}))
    part = session.document.parts[0]
    _ok(_add(session, pid, "shell", {"faces": [_top_of(part, 30.0)], "thickness": T}))
    return part


def test_convert_a_shelled_box_to_sheet_metal_and_flatten_it():
    session, part, pid = _session()
    _shelled_box(session, pid)
    _ok(_add(session, pid, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K}))
    bottom = _face_ref(part, lambda i: i.surface_type == "plane" and i.normal[2] < -0.99)
    _ok(_add(session, pid, "convert_to_sheet_metal", {"fixed_face": bottom}))
    assert part.features[-1].name == "轉換為鈑金1"
    flat = flat_pattern_for_part(part)
    assert len(flat.bends) == 4
    ba = sm.bend_allowance(R, T, K, 90)
    length, width = flat.bounding_box
    assert length == pytest.approx(80 + 2 * (30 - 2 * (R + T)) + 2 * ba, abs=1e-6)
    assert width == pytest.approx(50 + 2 * (30 - 2 * (R + T)) + 2 * ba, abs=1e-6)


def test_convert_with_picked_edges_and_a_wrong_thickness():
    session, part, pid = _session()
    _shelled_box(session, pid)
    _ok(_add(session, pid, "sheet_metal", {"thickness": 3.0, "bend_radius": R, "k_factor": K}))
    bottom = _face_ref(part, lambda i: i.surface_type == "plane" and i.normal[2] < -0.99)
    assert "另一側" in _err(_add(session, pid, "convert_to_sheet_metal", {"fixed_face": bottom}))
    edge = _edge_ref(part, x=40, y=0, z=0)
    assert "另一側" in _err(_add(session, pid, "convert_to_sheet_metal", {"fixed_face": bottom, "bend_edges": [edge]}))


# -- unfold / fold ------------------------------------------------------------------------------------------------------------


def test_unfold_cut_across_the_bend_and_fold_back():
    session, part, pid = _session()
    _plate(session, pid, k_factor=0.5)
    flange = _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20}))
    original = part.shape.Volume()
    top = _top(part)
    unfold = _ok(_add(session, pid, "unfold", {"fixed_face": top}))
    flat = part.shape
    ba = sm.bend_allowance(R, T, 0.5, 90)
    assert flat.BoundingBox().xmax == pytest.approx(100 - (R + T) + ba + 20 - (R + T), abs=1e-6)
    assert flat.Volume() == pytest.approx(original, rel=1e-9)
    # a slot across the flat strip (1 mm wide, 10 mm long), as an ordinary extrude cut
    x0 = 100 - (R + T) + 1.0
    sid = _sketch_rect(session, pid, "top", x0, 20, x0 + 1.0, 30)
    _ok(_add(session, pid, "extrude", {"sketch": sid, "mode": "cut", "end": "through_all_both"}))
    assert flat.Volume() - part.shape.Volume() == pytest.approx(1.0 * 10.0 * T, rel=1e-6)
    fold = _ok(_add(session, pid, "fold", {"unfold": unfold}))
    assert part.features[-1].name == "摺疊1"
    dtheta = (math.pi / 2) / ba
    wedge = 0.5 * dtheta * ((R + T) ** 2 - R ** 2) * 10.0
    assert original - part.shape.Volume() == pytest.approx(wedge, rel=1e-6)
    assert len(part.shape.Solids()) == 1 and part.shape.BoundingBox().zmax == pytest.approx(20.0, abs=1e-6)
    assert flange and fold


def test_fold_requires_an_unfold_feature_and_unfold_reports_a_flat_part():
    session, part, pid = _session()
    _plate(session, pid)
    flange = _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20}))
    assert "展開特徵" in _err(_add(session, pid, "fold", {"unfold": flange}))
    session.execute("feature_delete", {"part_id": pid, "feature_id": flange})
    assert "沒有可以展開的彎折" in _err(_add(session, pid, "unfold", {"fixed_face": _top(part)}))


# -- custom profile flange ------------------------------------------------------------------------------------------------------


def test_edge_flange_profile_follows_the_sketch():
    session, part, pid = _session()
    _plate(session, pid)
    profile = Sketch(SketchPlane.named("right"))  # the YZ plane: (u, v) = (y, z)
    for a, b in (((10, 0), (50, 0)), ((50, 0), (40, 25)), ((40, 25), (20, 25)), ((20, 25), (10, 0))):
        profile.add_line_xy(*a, *b)
    sid = _ok(_add(session, pid, "sketch", {"sketch": profile.to_dict()}))
    before = part.shape.Volume()
    _ok(_add(session, pid, "edge_flange_profile", {"edge": _edge_ref(part, x=100, z=T), "sketch": sid, "relief_type": "none"}))
    assert part.features[-1].name == "自訂輪廓凸緣1"
    t_len = R + T
    bend = 40 * (math.pi / 2) * T * (R + T / 2)
    flat = T * ((40 * (25 - t_len)) - 0.4 * (25 ** 2 - t_len ** 2))
    assert part.shape.Volume() - before == pytest.approx(bend + flat - 40 * T * (R + T), rel=2e-5)
    assert len(flat_pattern_for_part(part).bends) == 1


# -- miter flange corner reliefs ------------------------------------------------------------------------------------------------


def test_miter_flange_corner_relief_types_and_the_ratio():
    session, part, pid = _session()
    _plate(session, pid)
    edges = [_edge_ref(part, x=100, z=T), _edge_ref(part, y=60, z=T)]
    fid = _ok(_add(session, pid, "miter_flange", {"edges": edges, "length": 20, "gap": 0.1}))
    plain = part.shape.Volume()
    volumes = {}
    for kind in ("circular", "square", "obround", "tear"):
        session.execute("feature_edit", {"part_id": pid, "feature_id": fid,
                                         "params": {"corner_relief": kind, "corner_relief_size": 3}})
        assert part.statuses[fid].state == "ok", part.statuses[fid].message
        volumes[kind] = part.shape.Volume()
        assert volumes[kind] < plain - 1e-3
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid,
                                     "params": {"corner_relief": "obround", "corner_relief_size": 0, "corner_relief_ratio": 2}})
    assert part.shape.Volume() == pytest.approx(volumes["obround"], rel=1e-9)  # 2 x 1.5 mm = 3 mm


# -- mold tools -------------------------------------------------------------------------------------------------------------------


def _cup(session, pid):
    sketch = Sketch(SketchPlane.named("front"))
    points = [(0, 0), (20, 0), (25, 30), (22, 30), (17, 3), (0, 3)]
    for a, b in zip(points, points[1:] + points[:1]):
        sketch.add_line_xy(*a, *b)
    sketch.add_line_xy(0, -5, 0, 35, construction=True)
    sid = _ok(_add(session, pid, "sketch", {"sketch": sketch.to_dict()}))
    _ok(_add(session, pid, "revolve", {"sketch": sid}))
    return session.document.parts[0]


def test_shrink_scales_the_part():
    session, part, pid = _session()
    _cup(session, pid)
    before = part.shape.Volume()
    _ok(_add(session, pid, "shrink", {"percent": 1.0}))
    assert part.features[-1].name == "縮水率1"
    assert part.shape.Volume() == pytest.approx(before * 1.01 ** 3, rel=1e-9)
    assert "0 與 50" in _err(_add(session, pid, "shrink", {"percent": 80}))


def test_parting_line_surface_and_tooling_split_of_a_cup():
    session, part, pid = _session()
    _cup(session, pid)
    solids_before = part.shape.Volume()
    line = _ok(_add(session, pid, "parting_line", {}))
    data = part.resolved[line]
    assert data["length"] == pytest.approx(2 * math.pi * 25, rel=1e-6) and len(data["edges"]) == 1
    assert data["faces"] == {"positive": 3, "negative": 2, "neutral": 0, "straddle": 0}
    _ok(_add(session, pid, "parting_surface", {"parting_line": line, "distance": 30}))
    assert len(surf.list_surface_bodies(part.shape)) == 1
    assert surf.list_surface_bodies(part.shape)[0].area == pytest.approx(math.pi * (55 ** 2 - 25 ** 2), rel=1e-6)
    split = _ok(_add(session, pid, "tooling_split", {"parting_line": line, "margin": 10, "separation": 15}))
    assert part.features[-1].name == "模具分割1"
    solids = part.shape.Solids()
    assert len(solids) == 3  # the part, the cavity and the core
    volumes = sorted(s.Volume() for s in solids)
    block = 70.0 * 70.0 * (30 + 20)
    assert volumes[0] == pytest.approx(solids_before, rel=1e-9)  # the part is kept
    assert volumes[1] + volumes[2] == pytest.approx(block - solids_before, rel=1e-6)
    assert split


def test_tooling_split_from_a_block_sketch_and_without_the_part():
    session, part, pid = _session()
    _cup(session, pid)
    line = _ok(_add(session, pid, "parting_line", {}))
    block = _sketch_rect(session, pid, "top", -40, -40, 40, 40)
    _ok(_add(session, pid, "tooling_split", {"parting_line": line, "sketch": block, "upper_height": 40, "lower_height": 20, "keep_part": False}))
    solids = part.shape.Solids()
    assert len(solids) == 2
    cup_volume = _cup_volume()
    assert sum(s.Volume() for s in solids) == pytest.approx(80 * 80 * 60 - cup_volume, rel=1e-6)
    tops = sorted(s.BoundingBox().zmax for s in solids)
    assert tops == pytest.approx([30.0, 40.0], abs=1e-6)  # cavity up to the parting plane, core above it


def _cup_volume() -> float:
    session, part, pid = _session()
    _cup(session, pid)
    return part.shape.Volume()


def test_tooling_split_errors():
    session, part, pid = _session()
    _cup(session, pid)
    line = _ok(_add(session, pid, "parting_line", {}))
    small = _sketch_rect(session, pid, "top", -10, -10, 10, 10)
    assert "圍住" in _err(_add(session, pid, "tooling_split", {"parting_line": line, "sketch": small}))
    assert "找不到" in _err(_add(session, pid, "tooling_split", {"parting_line": "nope"}))


def test_parting_line_errors_on_a_part_without_draft():
    session, part, pid = _session()
    sid = _sketch_rect(session, pid, "top", 0, 0, 30, 30)
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": 10}))
    assert "拔模" in _err(_add(session, pid, "parting_line", {}))
    line = _ok(_add(session, pid, "parting_line", {"neutral": "negative"}))
    assert len(part.resolved[line]["edges"]) == 4


def test_shut_off_adds_a_surface_body_over_the_through_hole():
    session, part, pid = _session()
    sid = _sketch_rect(session, pid, "top", 0, 0, 40, 40)
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": 5}))
    hole = Sketch(SketchPlane.named("top"))
    hole.add_circle_xy(20, 20, 5)
    hid = _ok(_add(session, pid, "sketch", {"sketch": hole.to_dict()}))
    _ok(_add(session, pid, "extrude", {"sketch": hid, "mode": "cut", "end": "through_all_both"}))
    volume = part.shape.Solids()[0].Volume()
    _ok(_add(session, pid, "shut_off", {}))
    bodies = surf.list_surface_bodies(part.shape)
    assert len(bodies) == 1 and bodies[0].area == pytest.approx(math.pi * 25, rel=1e-6)
    assert part.shape.Solids()[0].Volume() == pytest.approx(volume, rel=1e-9)
    assert "貫穿孔" in _err(_add(session, pid, "shut_off", {"pull_direction": [1, 0, 0]}))


# -- AI tools and files -------------------------------------------------------------------------------------------------------------


def test_ai_tools_exist_and_are_described_in_chinese():
    toolset = build_toolset(default_registry())
    for name in ("forming_tool", "convert_to_sheet_metal", "unfold", "fold", "edge_flange_profile",
                 "shrink", "parting_line", "shut_off", "parting_surface", "tooling_split"):
        tool = next(t for t in toolset.tools if t["function"]["name"] == f"feature_add__{name}")
        assert any("一" <= ch <= "鿿" for ch in tool["function"]["description"]), name
        params = tool["function"]["parameters"]["properties"]["params"]
        for key, spec in params["properties"].items():
            assert spec.get("description"), f"{name}.{key} has no description"


def test_new_features_round_trip_through_the_file(tmp_path):
    session, part, pid = _session()
    _plate(session, pid)
    _ok(_add(session, pid, "forming_tool", {"face": _top(part), "tool": "rib", "position": [30, 30, T], "length": 24, "width": 8, "height": 2}))
    unfold = _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20}))
    volume = part.shape.Volume()
    path = tmp_path / "formed.shcad"
    save_document(session.document, path)
    again = load_document(path).parts[0]
    assert [f.type for f in again.features][-2:] == ["forming_tool", "edge_flange"]
    assert again.shape.Volume() == pytest.approx(volume, rel=1e-9)
    assert all(again.statuses[f.id].state == "ok" for f in again.features)
    assert len(flat_pattern_for_part(again).marks) == 1
    assert unfold
