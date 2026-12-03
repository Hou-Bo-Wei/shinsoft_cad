"""Wave AR sheet metal: custom forming tools from a part, edge flange profile positions."""

from __future__ import annotations

import math

import pytest

from shincad.core.commands import default_registry
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.core.sheetmetal_features import flat_pattern_for_part
from shincad.kernel.references import edge_reference, face_reference
from shincad.kernel.topology import list_edges, list_faces
from shincad.llm.assistant_tools import build_toolset
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

T, R, K = 1.5, 2.0, 0.4


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "plate"}).data["part_id"]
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


def _plate(session, pid):
    _ok(_add(session, pid, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K}))
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, 100, 60)
    sid = _ok(_add(session, pid, "sketch", {"sketch": sk.to_dict()}))
    return _ok(_add(session, pid, "base_flange", {"sketch": sid}))


def _top(part):
    for info in list_faces(part.shape):
        if info.surface_type == "plane" and info.normal[2] > 0.99 and abs(info.center[2] - T) < 1e-6:
            return {"kind": "face", "selector": face_reference(part.shape, info.index)}
    raise AssertionError("top")


def _tool_part(session, radius=5.0, height=4.0, z0=0.0):
    """A second part: a cylinder standing on the z = z0 plane, with a sketch on that plane as its locating sketch."""
    pid = session.execute("part_create", {"name": "tool"}).data["part_id"]
    part = session.document.get_part(pid)
    sk = Sketch(SketchPlane(origin=(0, 0, z0), x_dir=(1, 0, 0), y_dir=(0, 1, 0)))
    sk.add_circle_xy(0, 0, radius)
    sid = _ok(_add(session, pid, "sketch", {"sketch": sk.to_dict()}))
    _ok(_add(session, pid, "extrude", {"sketch": sid, "depth": height}))
    return pid, part, sid


def _dist(part, **where):
    return next(i for i in list_faces(part.shape) if all(abs(dict(zip("xyz", i.center))[k] - v) < 1e-6 for k, v in where.items()))


# -- custom forming tool -----------------------------------------------------------------------------------------


def test_custom_tool_from_a_part_forms_a_hollow_bump_of_the_sheet_thickness():
    session, part, pid = _session()
    _plate(session, pid)
    tool_id, tool, sketch_id = _tool_part(session)
    before = part.shape.Volume()
    result = session.execute("forming_tool_from_part", {
        "part_id": pid, "source_part_id": tool_id, "face": _top(part), "locating_sketch": sketch_id,
        "position": [30, 30, T],
    })
    assert result.ok and result.data["state"] == "ok", result.data
    # wall = body - inner body (shrunk by T, open below) and the sheet below the opening is gone
    expected = math.pi * (25 * 4 - (5 - T) ** 2 * (4 - T)) - math.pi * (5 - T) ** 2 * T
    assert part.shape.Volume() - before == pytest.approx(expected, rel=1e-6)
    box = part.shape.BoundingBox()
    assert box.zmax == pytest.approx(T + 4.0, abs=1e-6) and len(part.shape.Solids()) == 1
    feature = part.features[-1]
    assert feature.name == "自訂成形工具1" and feature.params["tool"] == "custom"


def test_custom_tool_with_a_removed_face_leaves_an_opening():
    session, part, pid = _session()
    _plate(session, pid)
    tool_id, tool, sketch_id = _tool_part(session)
    top_index = next(i.index for i in list_faces(tool.shape) if i.surface_type == "plane" and abs(i.center[2] - 4.0) < 1e-6)
    before = part.shape.Volume()
    _ok_result = session.execute("forming_tool_from_part", {
        "part_id": pid, "source_part_id": tool_id, "face": _top(part), "locating_sketch": sketch_id,
        "remove_face_indices": [top_index], "position": [30, 30, T],
    })
    assert _ok_result.data["state"] == "ok", _ok_result.data
    expected = math.pi * (25 * 4 - (5 - T) ** 2 * 4) - math.pi * (5 - T) ** 2 * T
    assert part.shape.Volume() - before == pytest.approx(expected, rel=1e-6)
    assert part.shape.isValid()


def test_custom_tool_follows_rotation_flip_and_the_flat_pattern_marks_it():
    session, part, pid = _session()
    _plate(session, pid)
    tool_id, tool, sketch_id = _tool_part(session)
    session.execute("forming_tool_from_part", {
        "part_id": pid, "source_part_id": tool_id, "face": _top(part), "locating_sketch": sketch_id, "position": [30, 30, T],
    })
    flat = flat_pattern_for_part(part)
    assert [m.tool for m in flat.marks] == ["custom"]
    mark = flat.marks[0]
    assert mark.label == "自訂成形工具" and mark.center == pytest.approx((-20.0, 0.0), abs=1e-6)
    xs = [p[0] for p in mark.outline]
    assert max(xs) - min(xs) == pytest.approx(10.0, abs=0.3)


def test_custom_tool_flipped_presses_to_the_other_side():
    session, part, pid = _session()
    _plate(session, pid)
    tool_id, tool, sketch_id = _tool_part(session)
    result = session.execute("forming_tool_from_part", {
        "part_id": pid, "source_part_id": tool_id, "face": _top(part), "locating_sketch": sketch_id,
        "position": [30, 30, T], "flip": True,
    })
    assert result.data["state"] == "ok", result.data
    box = part.shape.BoundingBox()
    assert box.zmin == pytest.approx(-4.0, abs=1e-6)  # the bump now stands 4 mm below the sheet bottom


def test_custom_tool_errors_are_clear():
    session, part, pid = _session()
    _plate(session, pid)
    # a body whose bottom is not on the locating plane
    tool_id, tool, sketch_id = _tool_part(session, z0=2.0)
    session.document.get_part(tool_id)
    floating = session.execute("forming_tool_from_part", {
        "part_id": pid, "source_part_id": tool_id, "face": _top(part), "position": [30, 30, T],
    })
    assert floating.data["state"] == "error" and "停止面" in floating.data["message"]
    assert not session.execute("forming_tool_from_part", {"part_id": pid, "source_part_id": pid, "face": _top(part)}).ok
    assert not session.execute("forming_tool_from_part", {"part_id": pid, "source_part_id": "nope", "face": _top(part)}).ok
    tool_id2, _, sketch_id2 = _tool_part(session)
    outside = session.execute("forming_tool_from_part", {
        "part_id": pid, "source_part_id": tool_id2, "face": _top(part), "locating_sketch": sketch_id2, "position": [2, 30, T],
    })
    assert outside.data["state"] == "error" and "超出" in outside.data["message"]
    assert not session.execute("forming_tool_from_part", {
        "part_id": pid, "source_part_id": tool_id2, "face": _top(part), "locating_sketch": "nope",
    }).ok


def test_custom_tool_survives_save_and_load(tmp_path):
    session, part, pid = _session()
    _plate(session, pid)
    tool_id, tool, sketch_id = _tool_part(session)
    session.execute("forming_tool_from_part", {
        "part_id": pid, "source_part_id": tool_id, "face": _top(part), "locating_sketch": sketch_id, "position": [30, 30, T],
    })
    volume = part.shape.Volume()
    path = tmp_path / "formed.shcad"
    save_document(session.document, path)
    loaded = load_document(path)
    again = loaded.get_part(pid)
    again.rebuild()
    assert again.shape.Volume() == pytest.approx(volume, rel=1e-9)


def test_the_assistant_gets_the_command_with_a_chinese_description():
    toolset = build_toolset(default_registry())
    tool = next(t for t in toolset.tools if t["function"]["name"] == "forming_tool_from_part")
    assert any("一" <= ch <= "鿿" for ch in tool["function"]["description"])
    for key, spec in tool["function"]["parameters"]["properties"].items():
        assert spec.get("description") or key in ("flip", "position"), key
    feature = next(t for t in toolset.tools if t["function"]["name"] == "feature_add__forming_tool")
    props = feature["function"]["parameters"]["properties"]["params"]["properties"]
    assert "custom" in props["tool"]["enum"] and all(spec.get("description") for spec in props.values())


# -- edge flange profile positions ---------------------------------------------------------------------------------


def _profile_sketch(session, pid):
    profile = Sketch(SketchPlane.named("right"))
    for a, b in (((10, 0), (50, 0)), ((50, 0), (40, 25)), ((40, 25), (20, 25)), ((20, 25), (10, 0))):
        profile.add_line_xy(*a, *b)
    return _ok(_add(session, pid, "sketch", {"sketch": profile.to_dict()}))


def _edge(part, **where):
    for e in list_edges(part.shape):
        c = dict(zip("xyz", e.center))
        if e.curve_type == "line" and all(abs(c[k] - v) < 1e-6 for k, v in where.items()):
            return {"kind": "edge", "selector": edge_reference(part.shape, e.index)}
    raise AssertionError(where)


@pytest.mark.parametrize(
    "position, xmax",
    [("material_inside", 100.0), ("material_outside", 100.0 + T), ("bend_outside", 100.0 + R + T)],
)
def test_edge_flange_profile_positions_move_the_flange_outward(position, xmax):
    session, part, pid = _session()
    _plate(session, pid)
    sid = _profile_sketch(session, pid)
    _ok(_add(session, pid, "edge_flange_profile", {
        "edge": _edge(part, x=100, z=T), "sketch": sid, "relief_type": "none", "position": position,
    }))
    box = part.shape.BoundingBox()
    assert part.shape.isValid() and len(part.shape.Solids()) == 1
    assert box.xmax == pytest.approx(xmax, abs=1e-6) and box.zmax == pytest.approx(25.0, abs=1e-6)
    assert len(flat_pattern_for_part(part).bends) == 1


def test_edge_flange_profile_rejects_an_unknown_position():
    session, part, pid = _session()
    _plate(session, pid)
    sid = _profile_sketch(session, pid)
    refused = _add(session, pid, "edge_flange_profile", {"edge": _edge(part, x=100, z=T), "sketch": sid, "position": "sideways"})
    assert not refused.ok or refused.data.get("state") == "error"
