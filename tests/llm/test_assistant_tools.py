"""Tool definitions generated from the command registry, model state and run_tool."""

from __future__ import annotations

import json
import re

import pytest
from assistant_fakes import circle_sketch, rect_sketch

from shincad.core.builtin_commands import register_builtin_commands
from shincad.core.commands import CommandRegistry, CommandSpec, default_registry
from shincad.core.features import get_feature_type, list_feature_types
from shincad.core.session import Session
from shincad.llm.assistant_tools import (
    MODEL_STATE_TOOL,
    build_toolset,
    run_tool,
    summarize_document,
)

CLAUDE_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def _tool(toolset, name):
    return next(t for t in toolset.tools if t["function"]["name"] == name)


def test_every_tool_name_is_valid_for_claude_and_maps_back_to_a_command() -> None:
    toolset = build_toolset()
    registry = default_registry()
    names = toolset.names()
    assert len(names) == len(set(names))
    for name in names:
        assert CLAUDE_NAME.fullmatch(name), name
        binding = toolset.binding(name)
        assert binding is not None and binding.name == name
        if name == MODEL_STATE_TOOL:
            assert binding.command is None
        else:
            registry.get(binding.command)
    for tool in toolset.tools:
        assert tool["type"] == "function"
        assert tool["function"]["parameters"]["type"] == "object"
        assert tool["function"]["description"]


def test_every_command_except_feature_add_is_one_tool_and_feature_add_has_one_per_type() -> None:
    toolset = build_toolset()
    names = set(toolset.names())
    for spec in default_registry().specs():
        if spec.feature_type_variants or spec.assembly_only or spec.drawing_only:
            assert spec.name not in names  # assembly and drawing commands are only offered to their own assistants
        elif spec.touches_files:
            assert spec.name not in names  # file commands (e.g. the flat pattern DXF export) are never offered
        else:
            assert spec.name in names
    type_names = {ft.name for ft in list_feature_types()}
    assert {"box", "cylinder", "sketch", "extrude"} <= type_names
    for type_name in type_names:
        binding = toolset.binding(f"feature_add__{type_name}")
        assert binding is not None
        assert binding.command == "feature_add"
        assert dict(binding.fixed) == {"type": type_name}


def test_variant_params_schema_is_the_feature_type_schema() -> None:
    toolset = build_toolset()
    for type_name in ("box", "sketch", "extrude"):
        params = _tool(toolset, f"feature_add__{type_name}")["function"]["parameters"]
        assert "type" not in params["properties"]
        assert "part_id" in params["required"] and "params" in params["required"]
        schema = dict(params["properties"]["params"])
        schema.pop("description")
        assert schema == get_feature_type(type_name).documented_schema()


def test_schemas_describe_units_planes_and_sketch_and_extrude_formats() -> None:
    toolset = build_toolset()
    text = json.dumps(toolset.tools, ensure_ascii=False)
    for needle in ("mm", "top", "front", "right", "法向 +Z", "through_all_both", "construction", "counters"):
        assert needle in text, needle
    extrude = _tool(toolset, "feature_add__extrude")["function"]["parameters"]["properties"]["params"]
    assert extrude["properties"]["end"]["enum"] == [
        "blind", "symmetric", "two_sided", "through_all", "through_all_both", "up_to",
    ]
    assert extrude["properties"]["mode"]["enum"] == ["add", "cut"]
    for key in ("depth", "depth2", "sketch", "end", "mode", "reverse"):
        assert extrude["properties"][key]["description"]
    sketch = _tool(toolset, "feature_add__sketch")["function"]["parameters"]["properties"]["params"]
    data = sketch["properties"]["sketch"]
    assert set(data["required"]) == {"version", "name", "plane", "entities", "constraints", "counters"}
    assert data["properties"]["entities"]["items"]["properties"]["kind"]["enum"] == ["point", "line", "circle", "arc", "spline", "ellipse", "text"]


def test_selectors_are_only_offered_by_the_reference_consuming_tools() -> None:
    # Only features that resolve face/edge references (reference geometry and
    # sketches on faces) may mention selectors; no other tool pretends to.
    toolset = build_toolset()
    consumers = {
        "feature_add__ref_plane", "feature_add__ref_axis", "feature_add__sketch", "feature_edit",
        # dress-up features and revolve/extrude end conditions resolve face and edge references too
        "feature_add__fillet", "feature_add__chamfer", "feature_add__hole", "feature_add__shell",
        "feature_add__draft", "feature_add__revolve", "feature_add__extrude",
        # patterns and mirrors take direction, axis and plane references
        "feature_add__linear_pattern", "feature_add__circular_pattern", "feature_add__mirror",
        # curve-driven patterns take edge references; loft end tangency takes faces
        "feature_add__curve_pattern", "feature_add__loft",
            # routing points take a face / edge / vertex source
            "feature_add__cpoint", "feature_add__rpoint",
            # an edge flange takes the sheet's end edge
            "feature_add__edge_flange", "feature_add__miter_flange", "feature_add__hem", "feature_add__closed_corner",
        # a dome stands on a planar face
        "feature_add__dome",
        # wave AB: direct editing picks faces, moving bodies / splitting take an axis or plane reference
        "feature_add__move_face", "feature_add__offset_face", "feature_add__delete_face",
        "feature_add__move_body", "feature_add__split_body",
        # wave AD: surfaces take face / edge references (offset, fill, extend, delete faces, planar from edges, trim tool)
        "feature_add__offset_surface", "feature_add__fill_surface", "feature_add__extend_surface",
        "feature_add__delete_surface_faces", "feature_add__planar_surface", "feature_add__trim_surface",
        # wave AC: trimming members and gussets take face references
        "feature_add__weld_trim", "feature_add__gusset",
        # wave AE: threads and 取代面 take face / edge references
        "feature_add__cosmetic_thread", "feature_add__thread", "feature_add__replace_face", "part_appearance_set",
        # wave AJ: forming tools, convert / unfold take faces and edges; the custom flange takes an edge; mold tools take edges
        "feature_add__forming_tool", "feature_add__convert_to_sheet_metal", "feature_add__unfold",
        "feature_add__edge_flange_profile", "feature_add__shut_off", "feature_add__parting_line", "feature_add__parting_surface",
        # wave AI: wrap stands on a cylindrical face; split line may be limited to chosen faces
        "feature_add__wrap", "feature_add__split_line",
        # wave AN: the stress study's fixtures and loads stand on faces
        "sim_fixture_add", "sim_load_add",
        "feature_add__mate_reference",
        # wave AR: scale about a coordinate system takes a plane reference; the custom forming tool names a face
        "feature_add__scale", "forming_tool_from_part",
    }
    for tool in toolset.tools:
        name = tool["function"]["name"]
        text = json.dumps(tool, ensure_ascii=False).lower()
        if name in consumers or name.startswith("feature_edit"):
            continue
        assert "selector" not in text, name
    ref_plane = json.dumps(_tool(toolset, "feature_add__ref_plane"), ensure_ascii=False)
    assert "selector" in ref_plane and "offset" in ref_plane


def test_file_commands_are_never_exposed() -> None:
    registry = CommandRegistry()
    register_builtin_commands(registry)
    registry.register(
        CommandSpec(
            name="file_save",
            description="存檔",
            label="存檔",
            schema={"type": "object", "properties": {"path": {"type": "string"}}},
            handler=lambda document, params: None,
            touches_files=True,
        )
    )
    assert "file_save" not in build_toolset(registry).names()
    assert "file_save" not in [t["function"]["name"] for t in registry.tool_schemas()]


def test_name_collision_with_model_state_is_rejected() -> None:
    registry = CommandRegistry()
    registry.register(
        CommandSpec(
            name="model_state",
            description="x",
            label="x",
            schema={"type": "object", "properties": {}},
            handler=lambda document, params: None,
        )
    )
    with pytest.raises(ValueError, match="duplicate"):
        build_toolset(registry)


def test_tool_list_is_deterministic() -> None:
    assert json.dumps(build_toolset().tools, sort_keys=True) == json.dumps(build_toolset().tools, sort_keys=True)


# ------------------------------------------------------------------ run_tool


@pytest.fixture
def session() -> Session:
    session = Session()
    session.begin_group("test")
    return session


def test_run_tool_builds_a_box_with_a_hole(session: Session) -> None:
    toolset = build_toolset()
    assert run_tool(session, toolset, "part_create", {"name": "方塊"}).payload["data"] == {"part_id": "part1"}
    assert run_tool(session, toolset, "feature_add__sketch", {"part_id": "part1", "params": {"sketch": rect_sketch(0, 0, 100, 60)}}).ok
    out = run_tool(session, toolset, "feature_add__extrude", {"part_id": "part1", "params": {"sketch": "f1", "depth": 40}})
    assert out.ok and out.payload["part_geometry"]["volume"] == 240000
    assert run_tool(session, toolset, "feature_add__sketch", {"part_id": "part1", "params": {"sketch": circle_sketch(50, 30, 10)}}).ok
    out = run_tool(
        session,
        toolset,
        "feature_add__extrude",
        {"part_id": "part1", "params": {"sketch": "f3", "mode": "cut", "end": "through_all_both"}},
    )
    assert out.ok
    geometry = out.payload["part_geometry"]
    assert geometry["volume"] == pytest.approx(240000 - 3.14159265 * 100 * 40, rel=1e-4)
    assert geometry["bbox_min"] == [0, 0, 0] and geometry["bbox_max"] == [100, 60, 40]
    assert "summary" not in out.payload.get("data", {})


def test_run_tool_failures(session: Session) -> None:
    toolset = build_toolset()
    unknown = run_tool(session, toolset, "fillet", {})
    assert not unknown.ok and "fillet" in unknown.payload["error"]
    assert not run_tool(session, toolset, "part_create", ["x"]).ok
    failed = run_tool(session, toolset, "part_rename", {"part_id": "nope", "name": "x"})
    assert not failed.ok and "nope" in failed.payload["error"]
    fixed = run_tool(session, toolset, "feature_add__box", {"part_id": "part1", "type": "cylinder", "params": {}})
    assert not fixed.ok and "type" in fixed.payload["error"]
    bad_param = run_tool(session, toolset, "feature_add__box", {"part_id": "nope", "params": {"dx": 1}})
    assert not bad_param.ok


def test_a_step_that_breaks_the_rebuild_is_taken_back(session: Session) -> None:
    toolset = build_toolset()
    run_tool(session, toolset, "part_create", {})
    run_tool(session, toolset, "feature_add__box", {"part_id": "part1", "params": {"dx": 10, "dy": 10, "dz": 10}})
    before = session.document.to_dict()
    out = run_tool(
        session,
        toolset,
        "feature_add__cylinder",
        {"part_id": "part1", "params": {"radius": 1, "height": 1, "x": 500, "mode": "add"}},
    )
    assert out.ok  # a disjoint body is fine
    session.revert_in_group(before)
    missed = run_tool(
        session,
        toolset,
        "feature_add__extrude",
        {"part_id": "part1", "params": {"sketch": "f99", "depth": 5}},
    )
    assert not missed.ok and "已自動復原" in missed.payload["error"] and "f99" in missed.payload["error"]
    assert session.document.to_dict() == before
    session.end_group()
    session.undo()
    assert session.document.parts == []


def test_breaking_an_existing_feature_through_a_param_is_taken_back(session: Session) -> None:
    toolset = build_toolset()
    run_tool(session, toolset, "part_create", {})
    run_tool(session, toolset, "param_set", {"part_id": "part1", "name": "w", "value": 10})
    run_tool(session, toolset, "feature_add__box", {"part_id": "part1", "params": {"dx": "w", "dy": 10, "dz": 10}})
    out = run_tool(session, toolset, "param_set", {"part_id": "part1", "name": "w", "value": -5})
    assert not out.ok and "f1" in out.payload["error"]
    assert session.document.parts[0].params.raw("w") == 10


def test_model_state_tool_and_summary(session: Session) -> None:
    toolset = build_toolset()
    assert run_tool(session, toolset, MODEL_STATE_TOOL, {}).payload == {"document": "未命名", "parts": []}
    run_tool(session, toolset, "part_create", {"name": "A"})
    run_tool(session, toolset, "feature_add__sketch", {"part_id": "part1", "params": {"sketch": rect_sketch(0, 0, 10, 20)}})
    run_tool(session, toolset, "feature_add__extrude", {"part_id": "part1", "params": {"sketch": "f1", "depth": 5}})
    summary = summarize_document(session.document)
    part = summary["parts"][0]
    assert part["geometry"] == {"solids": 1, "volume": 1000, "bbox_min": [0, 0, 0], "bbox_max": [10, 20, 5], "size": [10, 20, 5]}
    assert [f["state"] for f in part["features"]] == ["ok", "ok"]
    # long sketch data is shortened in the summary but complete on request
    assert part["features"][0]["params"]["sketch"]["entities"] == "<8 項>"
    full = run_tool(session, toolset, MODEL_STATE_TOOL, {"part_id": "part1", "feature_id": "f1"}).payload
    assert len(full["params"]["sketch"]["entities"]) == 8
    assert len(json.dumps(summary, ensure_ascii=False)) < 700
    assert not run_tool(session, toolset, MODEL_STATE_TOOL, {"feature_id": "f1"}).ok
    assert not run_tool(session, toolset, MODEL_STATE_TOOL, {"part_id": "zz"}).ok
    assert not run_tool(session, toolset, MODEL_STATE_TOOL, {"part_id": "part1", "feature_id": "zz"}).ok


def test_summary_reports_rebuild_errors() -> None:
    from shincad.core.document import Document
    from shincad.core.features import Feature

    document = Document()
    part = document.add_part("A")
    part.features.append(Feature("f1", "extrude", "拉伸1", {"sketch": "missing", "depth": 3}))
    part.rebuild()
    feature = summarize_document(document)["parts"][0]["features"][0]
    assert feature["state"] == "error" and "missing" in feature["error"]
