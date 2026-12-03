"""Scripted fake-model scenarios: whole requests through the assistant loop, asserting the document.

A fake transport replays tool calls (no network, no API key). The GUI's tool set is lazy, so the
scenarios also show the ``more_tools`` handshake for the advanced categories.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import pytest
from assistant_fakes import (
    ScriptedClient,
    assert_valid_history,
    call,
    rect_sketch,
    text_reply,
    tool_results,
    tools_reply,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))
from assembly_helpers import find_face, make_part_file  # noqa: E402

from shincad.assembly.fileio import new_assembly_document  # noqa: E402
from shincad.assembly.library import library  # noqa: E402
from shincad.assembly.model import get_assembly  # noqa: E402
from shincad.core.session import Session  # noqa: E402
from shincad.kernel import references as refs  # noqa: E402
from shincad.kernel.topology import list_edges, list_faces  # noqa: E402
from shincad.llm import ModelingAssistant  # noqa: E402
from shincad.llm.assistant import ASSEMBLY_SYSTEM_PROMPT, SYSTEM_PROMPT  # noqa: E402
from shincad.llm.assistant_tools import build_toolset  # noqa: E402


@pytest.fixture(autouse=True)
def _material_library(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))


def _assistant(session: Session, client: ScriptedClient, *, assembly: bool = False) -> ModelingAssistant:
    """An assistant configured like the GUI's: lazy tool set and the document kind's prompt."""
    return ModelingAssistant(
        session,
        client,
        toolset=build_toolset(session.registry, include_assembly=assembly, lazy=True),
        system_prompt=ASSEMBLY_SYSTEM_PROMPT if assembly else SYSTEM_PROMPT,
    )


def _last_data(messages: list[dict[str, Any]]) -> dict[str, Any]:
    return tool_results(messages)[-1].get("data", {})


def _tool_names(request: dict[str, Any]) -> set[str]:
    return {t["function"]["name"] for t in request["tools"]}


def _part(session: Session):
    return session.document.parts[0]


def _run(session: Session, client: ScriptedClient, text: str, *, assembly: bool = False):
    assistant = _assistant(session, client, assembly=assembly)
    finished = assistant.run(text)
    assert finished.outcome == "done", finished
    assert not client.steps, "the script has unused steps"
    assert_valid_history(assistant.history)
    results = tool_results(assistant.history)
    assert all(not r["_is_error"] for r in results), [r for r in results if r["_is_error"]]
    return assistant, finished


# ------------------------------------------------------------------ bracket


def test_bracket_with_fillets_and_a_hole() -> None:
    session = Session()
    width, depth, thickness, radius, diameter = 80.0, 40.0, 10.0, 5.0, 8.0

    def vertical_fillets(messages, cancel):
        part = _part(session)
        edges = [
            {"kind": "edge", "selector": refs.edge_reference(part.shape, e.index)}
            for e in list_edges(part.shape)
            if abs(e.length - thickness) < 1e-6
        ]
        assert len(edges) == 4
        return tools_reply(call("feature_add__fillet", {"part_id": "part1", "params": {"edges": edges, "radius": radius}}))

    def drill(messages, cancel):
        part = _part(session)
        top = next(f for f in list_faces(part.shape) if f.normal and f.normal[2] > 0.9)
        face = {"kind": "face", "selector": refs.face_reference(part.shape, top.index)}
        params = {"face": face, "points": [[width / 2, depth / 2]], "diameter": diameter, "end": "through_all"}
        return tools_reply(call("feature_add__hole", {"part_id": "part1", "params": params}))

    client = ScriptedClient(
        tools_reply(call("part_create", {"name": "托架"})),
        tools_reply(
            call("feature_add__sketch", {"part_id": "part1", "params": {"sketch": rect_sketch(0, 0, width, depth)}}),
            call("feature_add__extrude", {"part_id": "part1", "params": {"sketch": "f1", "depth": thickness}}),
        ),
        vertical_fillets,
        drill,
        tools_reply(call("model_state", {})),
        text_reply("已建立 80×40×10 的托架，四個直角倒圓角 R5，中間打直徑 8 的通孔。"),
    )
    assistant, finished = _run(session, client, "做一個 80×40×10 的托架，四個角倒圓角 R5，中間打直徑 8 的孔")
    assert finished.changed
    expected = width * depth * thickness - 4 * (1 - math.pi / 4) * radius**2 * thickness - math.pi * (diameter / 2) ** 2 * thickness
    summary = _part(session).summary()
    assert summary["volume"] == pytest.approx(expected, rel=1e-4)
    assert [f.type for f in _part(session).features] == ["sketch", "extrude", "fillet", "hole"]
    # the first request only carries the core tools: no sheet metal, no simulation, no routing
    first = _tool_names(client.requests[0])
    assert {"feature_add__fillet", "feature_add__hole", "model_state", "more_tools"} <= first
    assert not first & {"feature_add__base_flange", "sim_run", "config_add", "route_create"}
    # one undo takes the whole request back
    session.undo()
    assert not session.document.parts or not session.document.parts[0].features


# ------------------------------------------------------------------ sheet metal


def _sheet_metal_script(session: Session, *, announce: bool) -> ScriptedClient:
    thickness, radius, k = 1.5, 2.0, 0.4

    def edge_flange(messages, cancel):
        part = _part(session)
        edge = next(
            e for e in list_edges(part.shape)
            if e.curve_type == "line" and abs(e.center[0] - 100) < 1e-6 and abs(e.center[2] - thickness) < 1e-6
        )
        ref = {"kind": "edge", "selector": refs.edge_reference(part.shape, edge.index)}
        return tools_reply(call("feature_add__edge_flange", {"part_id": "part1", "params": {"edge": ref, "length": 20}}))

    steps: list[Any] = [tools_reply(call("part_create", {"name": "L 型支架"}))]
    if announce:
        steps.append(tools_reply(call("more_tools", {"category": "sheet_metal"})))
    else:  # the model forgot: the call is refused once and the category is enabled for the retry
        steps.append(tools_reply(call("feature_add__sheet_metal", {"part_id": "part1", "params": {"thickness": 1}})))
    steps += [
        tools_reply(call("feature_add__sheet_metal", {
            "part_id": "part1", "params": {"thickness": thickness, "bend_radius": radius, "k_factor": k}})),
        tools_reply(call("feature_add__sketch", {"part_id": "part1", "params": {"sketch": rect_sketch(0, 0, 100, 60)}})),
        tools_reply(call("feature_add__base_flange", {"part_id": "part1", "params": {"sketch": "f2"}})),
        edge_flange,
        tools_reply(call("flat_pattern_info", {"part_id": "part1"})),
        text_reply("L 型鈑金支架完成，展平後約 118 × 60 mm。"),
    ]
    return ScriptedClient(*steps)


def test_sheet_metal_l_bracket_and_flat_pattern_info() -> None:
    session = Session()
    client = _sheet_metal_script(session, announce=True)
    assistant, _ = _run(session, client, "做一個 100×60、板厚 1.5 的 L 型鈑金支架，折邊 20，告訴我展平尺寸")
    part = _part(session)
    assert [f.type for f in part.features] == ["sheet_metal", "sketch", "base_flange", "edge_flange"]
    assert all(part.statuses[f.id].state == "ok" for f in part.features)
    info = tool_results(assistant.history)[-1]["data"]
    bend = 3.141592653589793 * (2.0 + 0.4 * 1.5) * 90 / 180
    assert info["width"] == pytest.approx(60.0)
    assert info["length"] == pytest.approx(100 - 3.5 + bend + 20 - 3.5, abs=1e-3)
    assert info["bends"][0]["angle"] == pytest.approx(90.0)
    # the sheet metal tools appear only after more_tools
    assert "feature_add__base_flange" not in _tool_names(client.requests[0])
    assert "feature_add__base_flange" not in _tool_names(client.requests[1])
    assert {"feature_add__base_flange", "flat_pattern_info"} <= _tool_names(client.requests[2])
    enabled = tool_results(assistant.history)[1]
    assert enabled["data"]["category"] == "sheet_metal" and "feature_add__edge_flange" in enabled["data"]["tools"]


def test_a_call_to_a_tool_of_a_disabled_category_enables_it_and_asks_for_a_retry() -> None:
    session = Session()
    assistant = _assistant(session, ScriptedClient())
    toolset = assistant.toolset
    from shincad.llm.assistant_tools import run_tool

    session.execute("part_create", {"name": "p"})
    assert not toolset.is_active("feature_add__sheet_metal")
    first = run_tool(session, toolset, "feature_add__sheet_metal", {"part_id": "part1", "params": {"thickness": 1}})
    assert not first.ok and "sheet_metal" in first.payload["error"] and "重新呼叫" in first.payload["error"]
    assert not _part(session).features  # nothing ran
    assert toolset.is_active("feature_add__sheet_metal")
    second = run_tool(session, toolset, "feature_add__sheet_metal", {"part_id": "part1", "params": {"thickness": 1}})
    assert second.ok, second.payload
    assistant.reset()  # a new conversation starts with the core tools again
    assert not toolset.is_active("feature_add__sheet_metal")


def test_the_scripted_sheet_metal_conversation_also_works_when_the_model_forgets_more_tools() -> None:
    session = Session()
    client = _sheet_metal_script(session, announce=False)
    assistant = _assistant(session, client)
    finished = assistant.run("做一個 L 型鈑金支架")
    assert finished.outcome == "done"
    results = tool_results(assistant.history)
    assert results[1]["_is_error"] and "尚未啟用" in results[1]["error"]
    assert [f.type for f in _part(session).features] == ["sheet_metal", "sketch", "base_flange", "edge_flange"]


# ------------------------------------------------------------------ assembly


def test_assembly_with_two_parts_and_a_mate(tmp_path) -> None:
    plate_path = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), holes=[(30, 20, 5)], name="板")
    pin_path = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 5, 30)], name="銷")
    plate_shape, _ = library.load(plate_path)
    pin_shape, _ = library.load(pin_path)
    hole = find_face(plate_shape, "cylinder")
    shaft = find_face(pin_shape, "cylinder")
    session = Session(new_assembly_document())

    def concentric(messages, cancel):
        ids = [r["data"]["component_id"] for r in tool_results(messages)[:2]]
        mate = {
            "type": "concentric",
            "refs": [
                {"kind": "face", "component": ids[0], "index": hole},
                {"kind": "face", "component": ids[1], "index": shaft},
            ],
        }
        return tools_reply(call("mate_add", mate))

    client = ScriptedClient(
        tools_reply(
            call("component_insert", {"path": str(plate_path)}),
            call("component_insert", {"path": str(pin_path)}),
        ),
        concentric,
        tools_reply(call("assembly_info", {}), call("model_state", {})),
        text_reply("已插入板與銷，並讓銷與孔同軸心。"),
    )
    assistant, finished = _run(session, client, "插入板和銷，銷放進板的孔裡", assembly=True)
    assert finished.changed
    assembly = get_assembly(session.document)
    assert [c.name for c in assembly.components] == ["plate-1", "pin-1"]
    assert assembly.components[0].fixed and not assembly.components[1].fixed
    assert [m.type for m in assembly.mates] == ["concentric"]
    info = tool_results(assistant.history)[-2]["data"]
    assert info["total_degrees_of_freedom"] == 2  # the pin can still slide and turn
    state = tool_results(assistant.history)[-1]
    assert [m["type"] for m in state["assembly"]["mates"]] == ["concentric"]
    # assembly tool set: core only (no routing, no motors, no part modelling)
    names = _tool_names(client.requests[0])
    assert {"component_insert", "mate_add", "assembly_info"} <= names
    assert not names & {"route_create", "motor_add", "feature_add__extrude", "asm_config_add"}


# ------------------------------------------------------------------ configuration


def test_adding_a_configuration_through_more_tools() -> None:
    session = Session()
    client = ScriptedClient(
        tools_reply(call("part_create", {"name": "板"})),
        tools_reply(call("feature_add__box", {"part_id": "part1", "params": {"dx": 40, "dy": 30, "dz": 10}})),
        tools_reply(call("more_tools", {"category": "configurations"})),
        tools_reply(call("config_add", {"part_id": "part1", "name": "薄板"})),
        tools_reply(call("config_set_value", {
            "part_id": "part1", "config": "薄板", "kind": "feature_param", "feature_id": "f1", "key": "dz", "value": 5})),
        tools_reply(call("config_activate", {"part_id": "part1", "name": "薄板"})),
        text_reply("已新增「薄板」組態，厚度 5 mm，並切換過去。"),
    )
    _run(session, client, "新增一個厚度 5 的薄板組態")
    part = _part(session)
    assert part.configs.names() == [part.configs.base.name, "薄板"]
    assert part.configs.active == "薄板"
    assert part.summary()["volume"] == pytest.approx(40 * 30 * 5, rel=1e-6)
    session.execute("config_activate", {"part_id": "part1", "name": part.configs.base.name})
    assert _part(session).summary()["volume"] == pytest.approx(40 * 30 * 10, rel=1e-6)


# ------------------------------------------------------------------ stress study


def test_coarse_stress_study_and_reading_the_results() -> None:
    session = Session()

    def end_face(x: float) -> dict[str, Any]:
        part = _part(session)
        for i, face in enumerate(part.shape.Faces()):
            if face.geomType() == "PLANE" and abs(face.Center().x - x) < 1e-6:
                return {"kind": "face", "selector": refs.face_reference(part.shape, i)}
        raise AssertionError(x)

    def fixture(messages, cancel):
        return tools_reply(call("sim_fixture_add", {"part_id": "part1", "faces": [end_face(0)], "name": "固定端"}))

    def load(messages, cancel):
        return tools_reply(call("sim_load_add", {
            "part_id": "part1", "type": "force", "faces": [end_face(60)], "magnitude": 200.0,
            "direction": {"mode": "vector", "vector": [0, 0, -1]}}))

    client = ScriptedClient(
        tools_reply(call("part_create", {"name": "懸臂樑"})),
        tools_reply(
            call("feature_add__sketch", {"part_id": "part1", "params": {"sketch": rect_sketch(0, 0, 60, 10)}}),
            call("feature_add__extrude", {"part_id": "part1", "params": {"sketch": "f1", "depth": 8}}),
            call("part_material_set", {"part_id": "part1", "name": "鋼 AISI 1020"}),
        ),
        tools_reply(call("more_tools", {"category": "simulation"})),
        tools_reply(call("sim_study_set", {"part_id": "part1", "mesh": "coarse", "cell_size": 2.0})),
        fixture,
        load,
        tools_reply(call("sim_run", {"part_id": "part1"})),
        tools_reply(call("sim_results", {"part_id": "part1"})),
        text_reply("懸臂樑在 200 N 下最大位移約 0.3 mm，安全係數大於 1。"),
    )
    assistant, _ = _run(session, client, "把這支 60×10×8 的懸臂樑一端固定、另一端施加 200 N 向下的力，粗網格跑一次應力分析")
    results = tool_results(assistant.history)
    run, read = results[-2]["data"], results[-1]["data"]
    delta = 200.0 * 60**3 / (3 * 205000.0 * (10 * 8**3 / 12))
    assert run["max_displacement"] == pytest.approx(delta, rel=0.1)
    assert run["converged"] and run["min_factor_of_safety"] > 1.0
    assert read["elements"] == run["elements"]
    state = session.execute("sim_study_get", {"part_id": "part1"}).data
    assert state["has_result"] and len(state["fixtures"]) == 1 and len(state["loads"]) == 1
    assert "sim_run" not in _tool_names(client.requests[0]) and "sim_run" in _tool_names(client.requests[4])


def test_every_scenario_request_stays_within_a_sane_tool_budget() -> None:
    for assembly in (False, True):
        lazy = json.dumps(build_toolset(include_assembly=assembly, lazy=True).tools, ensure_ascii=False)
        assert len(lazy) < 60_000
