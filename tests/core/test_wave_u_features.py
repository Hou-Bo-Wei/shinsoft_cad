"""Wave U feature types: sheet_metal, base_flange, edge_flange, sketched_bend, flat pattern commands, DXF."""

from __future__ import annotations

import math

import pytest

from shincad.core.commands import default_registry
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.core.sheetmetal_commands import cached_flat_pattern, is_flat
from shincad.core.sheetmetal_features import SheetMetalError, flat_pattern_for_part, part_settings
from shincad.kernel import sheetmetal as sm
from shincad.kernel.references import edge_reference
from shincad.kernel.topology import list_edges
from shincad.kernel.volume import measure_volume
from shincad.llm.assistant_tools import build_toolset
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

T, R, K = 1.5, 2.0, 0.4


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


def _sheet(session, part_id, **over):
    return _ok(_add(session, part_id, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K, **over}))


def _rect_sketch(session, part_id, x=100.0, y=60.0, plane="top"):
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_rectangle(0, 0, x, y)
    return _ok(_add(session, part_id, "sketch", {"sketch": sketch.to_dict()}))


def _chain_sketch(session, part_id, points, plane="front"):
    sketch = Sketch(SketchPlane.named(plane))
    ids = [sketch.add_point(*p) for p in points]
    for a, b in zip(ids, ids[1:]):
        sketch.add_line(a, b)
    return _ok(_add(session, part_id, "sketch", {"sketch": sketch.to_dict()}))


def _plate(session, part_id):
    _sheet(session, part_id)
    sid = _rect_sketch(session, part_id)
    return _ok(_add(session, part_id, "base_flange", {"sketch": sid}))


def _edge_ref(part, **where):
    for e in list_edges(part.shape):
        c = dict(zip("xyz", e.center))
        if e.curve_type == "line" and all(abs(c[k] - v) < 1e-6 for k, v in where.items()):
            return {"kind": "edge", "selector": edge_reference(part.shape, e.index)}
    raise AssertionError(where)


def _flat_length(part) -> float:
    return max(flat_pattern_for_part(part).bounding_box)


# -- sheet_metal / base_flange ----------------------------------------------------------------------


def test_sheet_metal_feature_resolves_the_settings():
    session, part, pid = _session()
    fid = _sheet(session, pid, relief_ratio=0.8)
    assert part.resolved[fid] == {
        "thickness": T, "bend_radius": R, "k_factor": K, "relief_type": "rectangular", "relief_ratio": 0.8,
    }
    assert part_settings(part).relief_width == pytest.approx(0.8 * T)
    assert part.shape is None  # parameters only, no geometry


def test_sheet_metal_validates_its_numbers():
    session, _part, pid = _session()
    assert "K 係數" in _err(_add(session, pid, "sheet_metal", {"k_factor": 1.5}))
    assert "半徑" in _err(_add(session, pid, "sheet_metal", {"bend_radius": -1}))
    assert "thickness" in _err(_add(session, pid, "sheet_metal", {"thickness": 0}))


def test_base_flange_needs_sheet_parameters_and_only_comes_first():
    session, part, pid = _session()
    sid = _rect_sketch(session, pid)
    assert "鈑金" in _err(_add(session, pid, "base_flange", {"sketch": sid}))
    _sheet(session, pid)
    _ok(_add(session, pid, "base_flange", {"sketch": sid}))
    assert "只能是鈑金的第一個實體" in _err(_add(session, pid, "base_flange", {"sketch": sid}))


def test_base_flange_closed_profile_is_a_plate_of_the_sheet_thickness():
    session, part, pid = _session()
    _plate(session, pid)
    assert measure_volume(part.shape).value == pytest.approx(100 * 60 * T)
    box = part.shape.BoundingBox()
    assert (box.zmin, box.zmax) == (pytest.approx(0), pytest.approx(T))


def test_base_flange_flip_grows_the_plate_downwards_and_holes_stay_open():
    session, part, pid = _session()
    _sheet(session, pid)
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 50, 40)
    sketch.add_circle(sketch.add_point(25, 20), 5)
    sid = _ok(_add(session, pid, "sketch", {"sketch": sketch.to_dict()}))
    _ok(_add(session, pid, "base_flange", {"sketch": sid, "flip": True}))
    assert measure_volume(part.shape).value == pytest.approx((50 * 40 - math.pi * 25) * T, rel=1e-6)
    assert part.shape.BoundingBox().zmin == pytest.approx(-T)
    assert len(flat_pattern_for_part(part).outline[0].innerWires()) == 1


def test_base_flange_open_profile_makes_a_bent_part():
    session, part, pid = _session()
    _sheet(session, pid)
    sid = _chain_sketch(session, pid, [(0, 0), (40, 0), (40, 25)])
    _ok(_add(session, pid, "base_flange", {"sketch": sid, "depth": 30}))
    # one bend: a flat run of l1 - (R+T) or so on each side plus the sector
    flat = flat_pattern_for_part(part)
    assert len(flat.bends) == 1 and flat.bends[0].angle == pytest.approx(90.0)
    assert min(flat.bounding_box) == pytest.approx(30.0)
    # the sketch lines are the sheet face on the sketch side: the bend radius is R inside, R+T on the sketch face
    straight = 40 + 25 - 2 * (R + T)
    assert max(flat.bounding_box) == pytest.approx(straight + sm.bend_allowance(R, T, K, 90), abs=1e-6)


def test_base_flange_open_profile_options_and_errors():
    session, part, pid = _session()
    _sheet(session, pid)
    sid = _chain_sketch(session, pid, [(0, 0), (40, 0), (40, 25)])
    flipped = _ok(_add(session, pid, "base_flange", {"sketch": sid, "depth": 30, "flip": True, "mid_plane": True}))
    box = part.shape.BoundingBox()
    assert box.ymin == pytest.approx(-15) and box.ymax == pytest.approx(15)
    session.execute("feature_delete", {"part_id": pid, "feature_id": flipped})
    short = _chain_sketch(session, pid, [(0, 0), (3, 0), (3, 20)])
    assert "放不下" in _err(_add(session, pid, "base_flange", {"sketch": short}))
    branch = Sketch(SketchPlane.named("front"))
    a, b, c, d = (branch.add_point(*p) for p in [(0, 0), (20, 0), (20, 20), (20, -20)])
    branch.add_line(a, b), branch.add_line(b, c), branch.add_line(b, d)
    bid = _ok(_add(session, pid, "sketch", {"sketch": branch.to_dict()}))
    assert "分岔" in _err(_add(session, pid, "base_flange", {"sketch": bid}))


def test_thickness_and_k_factor_follow_the_part_parameters():
    session, part, pid = _session()
    session.execute("param_set", {"part_id": pid, "name": "t", "value": 1.5})
    session.execute("param_set", {"part_id": pid, "name": "kf", "value": 0.4})
    sheet = _ok(_add(session, pid, "sheet_metal", {"thickness": "t", "bend_radius": 2, "k_factor": "kf"}))
    sid = _chain_sketch(session, pid, [(0, 0), (40, 0), (40, 25)])
    _ok(_add(session, pid, "base_flange", {"sketch": sid, "depth": 10}))
    before = _flat_length(part)
    session.execute("param_set", {"part_id": pid, "name": "kf", "value": 0.5})
    assert _flat_length(part) - before == pytest.approx(math.pi / 2 * 0.1 * T, abs=1e-6)
    session.execute("param_set", {"part_id": pid, "name": "t", "value": 2.0})
    assert part.statuses[sheet].state == "ok"
    assert _flat_length(part) == pytest.approx(40 + 25 - 2 * (R + 2.0) + sm.bend_allowance(R, 2.0, 0.5, 90), abs=1e-6)


# -- edge flange --------------------------------------------------------------------------------------


def test_edge_flange_through_the_command_layer():
    session, part, pid = _session()
    _plate(session, pid)
    fid = _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20, "angle": 90}))
    assert part.statuses[fid].state == "ok"
    trim = R + T
    ba = sm.bend_allowance(R, T, K, 90)
    assert _flat_length(part) == pytest.approx(100 - trim + ba + (20 - trim), abs=1e-6)
    assert measure_volume(part.shape).value == pytest.approx(
        60 * T * (100 - trim + 20 - trim) + 60 * math.pi / 2 * T * (R + T / 2), rel=1e-6
    )


def test_edge_flange_reference_survives_a_plate_size_change():
    session, part, pid = _session()
    session.execute("param_set", {"part_id": pid, "name": "w", "value": 100})
    _sheet(session, pid)
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 100, 60)
    sid = _ok(_add(session, pid, "sketch", {"sketch": sketch.to_dict()}))
    _ok(_add(session, pid, "base_flange", {"sketch": sid}))
    fid = _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20}))
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"length": 30, "angle": 60}})
    assert part.statuses[fid].state == "ok"
    assert part.shape.BoundingBox().zmax > 25


def test_edge_flange_errors_are_reported_per_feature():
    session, part, pid = _session()
    _sheet(session, pid)
    assert "鈑金實體" in _err(_add(session, pid, "edge_flange", {"edge": {"kind": "edge", "selector": {}}, "length": 10}))
    sid = _rect_sketch(session, pid)
    _ok(_add(session, pid, "base_flange", {"sketch": sid}))
    ref = _edge_ref(part, x=100, z=T)
    assert "太短" in _err(_add(session, pid, "edge_flange", {"edge": ref, "length": 2}))
    assert "edge" in _err(_add(session, pid, "edge_flange", {"edge": {"kind": "face", "selector": {}}, "length": 10}))
    assert "失效" in _err(_add(session, pid, "edge_flange", {"edge": {"kind": "edge", "selector": {"filters": [{"type": "circle"}]}}, "length": 10}))


def test_edge_flange_uses_its_own_bend_radius_when_given():
    session, part, pid = _session()
    _plate(session, pid)
    _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20, "bend_radius": 5}))
    assert flat_pattern_for_part(part).bends[0].inner_radius == pytest.approx(5.0)


# -- sketched bend ------------------------------------------------------------------------------------


def _face_sketch(session, part, pid, p0, p1):
    """A sketch on the plate's top face holding one line between the world points p0 and p1."""
    from shincad.kernel.references import face_reference
    from shincad.kernel.topology import list_faces

    top = next(f for f in list_faces(part.shape) if f.normal == pytest.approx((0, 0, 1)))
    sketch = Sketch(SketchPlane.named("top"))
    sid = _ok(_add(session, pid, "sketch", {
        "sketch": sketch.to_dict(), "face_ref": {"kind": "face", "selector": face_reference(part.shape, top.index)},
    }))
    plane = part.resolved[sid]["plane"]
    o, xd, yd = plane["origin"], plane["x_dir"], plane["y_dir"]

    def uv(p):
        rel = [p[i] - o[i] for i in range(3)]
        return sum(a * b for a, b in zip(rel, xd)), sum(a * b for a, b in zip(rel, yd))

    sketch = Sketch(SketchPlane(tuple(o), tuple(xd), tuple(yd)))
    a, b = sketch.add_point(*uv(p0)), sketch.add_point(*uv(p1))
    sketch.add_line(a, b)
    _ok(session.execute("feature_edit", {"part_id": pid, "feature_id": sid, "params": {"sketch": sketch.to_dict()}}))
    return sid


def test_sketched_bend_folds_the_plate_and_keeps_the_developed_length():
    session, part, pid = _session()
    _plate(session, pid)
    sid = _face_sketch(session, part, pid, (40, 0, T), (40, 60, T))
    fid = _ok(_add(session, pid, "sketched_bend", {"sketch": sid, "angle": 90, "fixed_side": "left"}))
    assert part.statuses[fid].state == "ok"
    assert part.shape.BoundingBox().zmax > 55
    assert _flat_length(part) == pytest.approx(100.0, abs=1e-5)
    session.execute("feature_edit", {"part_id": pid, "feature_id": fid, "params": {"angle": 45}})
    assert flat_pattern_for_part(part).bends[0].angle == pytest.approx(45.0, abs=1e-5)
    assert _flat_length(part) == pytest.approx(100.0, abs=1e-5)


def test_sketched_bend_needs_exactly_one_line():
    session, part, pid = _session()
    _plate(session, pid)
    flat_sketch = _rect_sketch(session, pid, 10, 10)
    assert "一條" in _err(_add(session, pid, "sketched_bend", {"sketch": flat_sketch}))


# -- flat pattern commands / DXF -------------------------------------------------------------------------


def _bracket(session, part, pid):
    _plate(session, pid)
    _ok(_add(session, pid, "edge_flange", {"edge": _edge_ref(part, x=100, z=T), "length": 20}))


def test_flat_pattern_info_and_view_commands():
    session, part, pid = _session()
    _bracket(session, part, pid)
    info = session.execute("flat_pattern_info", {"part_id": pid})
    assert info.ok, info.message
    assert info.data["length"] == pytest.approx(100 - (R + T) + sm.bend_allowance(R, T, K, 90) + 20 - (R + T), abs=1e-3)
    assert info.data["width"] == pytest.approx(60.0)
    assert info.data["bends"][0]["angle"] == pytest.approx(90.0)
    assert info.data["bends"][0]["direction"] == "up"
    assert not is_flat(session.document)
    on = session.execute("flat_pattern_set", {"part_id": pid, "flat": True})
    assert on.ok and is_flat(session.document)
    assert not session.can_undo or session.undo_label != "展平／摺疊"  # a display state, not an undo step
    assert session.execute("flat_pattern_set", {"part_id": pid, "flat": False}).ok and not is_flat(session.document)
    first = cached_flat_pattern(part)
    assert cached_flat_pattern(part) is first  # cached until the solid is rebuilt


def test_flat_pattern_commands_fail_cleanly_for_a_part_without_sheet_metal():
    session, part, pid = _session()
    _ok(_add(session, pid, "box", {"dx": 10, "dy": 10, "dz": 10}))
    for name, params in (("flat_pattern_info", {}), ("flat_pattern_set", {"flat": True})):
        result = session.execute(name, {"part_id": pid, **params})
        assert not result.ok and "鈑金" in result.message
    assert not is_flat(session.document)
    with pytest.raises(SheetMetalError):
        flat_pattern_for_part(part)


def test_flat_pattern_export_dxf_reads_back(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    session, part, pid = _session()
    _bracket(session, part, pid)
    path = tmp_path / "flat.dxf"
    result = session.execute("flat_pattern_export_dxf", {"part_id": pid, "path": str(path)})
    assert result.ok, result.message
    doc = ezdxf.readfile(path)
    layers = {layer.dxf.name for layer in doc.layers}
    assert {"OUTLINE", "BEND", "BEND_NOTES"} <= layers
    msp = doc.modelspace()
    bend_lines = [e for e in msp.query("LINE") if e.dxf.layer == "BEND"]
    assert len(bend_lines) == 1
    notes = [e.dxf.text for e in msp.query("TEXT") if e.dxf.layer == "BEND_NOTES"]
    assert notes == ["上 90° R2"]
    outline = [e for e in msp if e.dxf.layer == "OUTLINE"]
    assert len(outline) == 4  # a rectangle: the flat pattern of the bracket
    xs = [p for e in outline for p in (e.dxf.start.x, e.dxf.end.x)]
    ys = [p for e in outline for p in (e.dxf.start.y, e.dxf.end.y)]
    length = 100 - (R + T) + sm.bend_allowance(R, T, K, 90) + 20 - (R + T)
    assert {round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3)} == {round(length, 3), 60.0}
    assert min(xs) == pytest.approx(0) and min(ys) == pytest.approx(0)
    # the bend line sits in the middle of the strip, parallel to the 60 mm side
    line = bend_lines[0]
    assert abs(line.dxf.start.distance(line.dxf.end) - 60.0) < 1e-6


def test_flat_pattern_export_dxf_keeps_holes_as_circles(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    session, part, pid = _session()
    _sheet(session, pid)
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 50, 40)
    sketch.add_circle(sketch.add_point(25, 20), 5)
    sid = _ok(_add(session, pid, "sketch", {"sketch": sketch.to_dict()}))
    _ok(_add(session, pid, "base_flange", {"sketch": sid}))
    path = tmp_path / "plate.dxf"
    assert session.execute("flat_pattern_export_dxf", {"part_id": pid, "path": str(path)}).ok
    circles = list(ezdxf.readfile(path).modelspace().query("CIRCLE"))
    assert len(circles) == 1 and circles[0].dxf.radius == pytest.approx(5.0)
    assert circles[0].dxf.layer == "OUTLINE"


# -- AI schemas / registry / file round trip -------------------------------------------------------------


def test_ai_tool_schemas_describe_every_sheet_metal_feature_in_chinese():
    toolset = build_toolset(default_registry())
    names = toolset.names()
    for name in ("sheet_metal", "base_flange", "edge_flange", "sketched_bend"):
        assert f"feature_add__{name}" in names
    assert "flat_pattern_info" in names and "flat_pattern_set" in names
    assert "flat_pattern_export_dxf" not in names  # touches files
    by_name = {t["function"]["name"]: t["function"] for t in toolset.tools}
    for name, keys in {
        "sheet_metal": ("thickness", "bend_radius", "k_factor", "relief_type", "relief_ratio"),
        "base_flange": ("sketch", "depth", "mid_plane", "reverse", "flip"),
        "edge_flange": ("edge", "angle", "length", "length_from", "position", "flip", "bend_radius"),
        "sketched_bend": ("sketch", "angle", "fixed_side", "position", "flip", "bend_radius"),
    }.items():
        function = by_name[f"feature_add__{name}"]
        assert function["description"]
        properties = function["parameters"]["properties"]["params"]["properties"]
        for key in keys:
            assert properties[key].get("description"), (name, key)


def test_sheet_metal_part_round_trips_through_a_file(tmp_path):
    session, part, pid = _session()
    _bracket(session, part, pid)
    volume = measure_volume(part.shape).value
    path = tmp_path / "bracket.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    loaded.rebuild_all()
    again = loaded.parts[0]
    assert [f.type for f in again.features] == ["sheet_metal", "sketch", "base_flange", "edge_flange"]
    assert measure_volume(again.shape).value == pytest.approx(volume)
    assert _flat_length(again) == pytest.approx(_flat_length(part))


def test_suppressing_the_sheet_metal_feature_breaks_the_flanges_with_a_clear_message():
    session, part, pid = _session()
    sheet = _sheet(session, pid)
    sid = _rect_sketch(session, pid)
    flange = _ok(_add(session, pid, "base_flange", {"sketch": sid}))
    session.execute("feature_suppress", {"part_id": pid, "feature_id": sheet, "suppressed": True})
    assert part.statuses[flange].state == "error"
    assert "鈑金" in part.statuses[flange].message
    assert part_settings(part) is None
