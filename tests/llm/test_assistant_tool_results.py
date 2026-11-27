"""run_tool on documents that already have broken features, exact parameter
read-back, variant descriptions and replayable tool arguments."""

from __future__ import annotations

import json
import math

import pytest
from assistant_fakes import rect_sketch

from shincad.core.commands import default_registry
from shincad.core.session import Session
from shincad.llm.assistant_tools import MODEL_STATE_TOOL, ToolOutcome, build_toolset, run_tool
from shincad.llm.claude_messages import convert_messages
from shincad.llm.errors import LlmResponseError
from shincad.llm.types import ToolCall, assistant_message, tool_result_message, user_message

TOOLS = build_toolset()


def _run(session: Session, name: str, arguments: dict):
    return run_tool(session, TOOLS, name, arguments)


def _session_with_broken_box() -> Session:
    """A part whose feature f1 (a box of width ``w`` = -5) fails to rebuild."""
    session = Session()
    assert session.execute("part_create", {}).ok
    assert session.execute("param_set", {"part_id": "part1", "name": "w", "value": -5}).ok
    assert session.execute(
        "feature_add", {"part_id": "part1", "type": "box", "params": {"dx": "w", "dy": 10, "dz": 10}}
    ).ok
    assert session.document.parts[0].statuses["f1"].state == "error"
    session.begin_group("test")
    return session


# ------------------------------------------------------- already broken features


def test_an_old_error_does_not_take_back_an_unrelated_step_and_is_not_repeated() -> None:
    session = _session_with_broken_box()
    out = _run(session, "part_create", {"name": "B"})
    assert out.ok, out.payload
    assert [p.name for p in session.document.parts] == ["零件", "B"]
    assert "warnings" not in out.payload


def test_an_old_error_in_a_loaded_document_is_not_treated_as_new() -> None:
    session = _session_with_broken_box()
    session.document.load_state(session.document.to_dict())  # as after opening a file
    assert session.document.parts[0].statuses == {}
    out = _run(session, "document_rename", {"name": "改名"})
    assert out.ok, out.payload
    assert session.document.name == "改名"


def test_a_changed_error_is_reported_as_a_warning() -> None:
    session = _session_with_broken_box()
    out = _run(session, "param_set", {"part_id": "part1", "name": "w", "value": -7})
    assert out.ok, out.payload
    assert len(out.payload["warnings"]) == 1
    assert out.payload["warnings"][0].startswith("part1/f1: ") and "-7" in out.payload["warnings"][0]


@pytest.mark.parametrize("params", [{"dy": 20}, {"dx": -9}, {}], ids=["other-key", "new-error", "nothing"])
def test_editing_a_broken_feature_that_stays_broken_fails_and_is_taken_back(params) -> None:
    session = _session_with_broken_box()
    before = session.document.to_dict()
    out = _run(session, "feature_edit", {"part_id": "part1", "feature_id": "f1", "params": params})
    assert not out.ok, out.payload
    assert "part1/f1" in out.payload["error"] and "仍然" in out.payload["error"]
    assert "已自動復原" in out.payload["error"]
    assert session.document.to_dict() == before


def test_editing_a_broken_feature_without_a_group_says_it_was_not_undone() -> None:
    session = _session_with_broken_box()
    session.end_group()
    out = _run(session, "feature_edit", {"part_id": "part1", "feature_id": "f1", "params": {"dy": 20}})
    assert not out.ok and "未復原" in out.payload["error"]
    assert session.document.parts[0].features[0].params["dy"] == 20


def test_editing_that_fixes_a_broken_feature_succeeds() -> None:
    session = _session_with_broken_box()
    out = _run(session, "feature_edit", {"part_id": "part1", "feature_id": "f1", "params": {"dx": 4}})
    assert out.ok, out.payload
    assert "warnings" not in out.payload and out.payload["part_geometry"]["volume"] == 400


def test_renaming_a_broken_feature_is_allowed() -> None:
    session = _session_with_broken_box()
    out = _run(session, "feature_edit", {"part_id": "part1", "feature_id": "f1", "name": "壞的"})
    assert out.ok, out.payload
    assert session.document.parts[0].features[0].name == "壞的"


# ------------------------------------------------------------ exact read-back


def _arc_sketch() -> dict:
    radius = 7.0
    ends = {"s": 0.1, "e": 2.0}
    entities = [{"kind": "point", "id": "o", "x": 0, "y": 0}] + [
        {"kind": "point", "id": key, "x": radius * math.cos(a), "y": radius * math.sin(a)}
        for key, a in ends.items()
    ]
    entities += [
        {"kind": "arc", "id": "a1", "center": "o", "start": "s", "end": "e", "construction": False},
        {"kind": "line", "id": "l1", "p1": "e", "p2": "s", "construction": False},
    ]
    return {
        "version": 1,
        "name": "弧",
        "plane": {"name": "top"},
        "entities": entities,
        "constraints": [],
        "counters": {},
    }


def _tilted_sketch() -> dict:
    a, tilt = math.radians(37), 0.3
    data = rect_sketch(0, 0, 1, 1)
    data["plane"] = {
        "origin": [0.000123456, 0, 0],
        "x_dir": [math.cos(a), math.sin(a), 0],
        "y_dir": [-math.sin(a) * math.cos(tilt), math.cos(a) * math.cos(tilt), math.sin(tilt)],
    }
    return data


@pytest.mark.parametrize("data", [_arc_sketch(), _tilted_sketch()], ids=["arc", "tilted-plane"])
def test_full_parameters_can_be_written_back_unchanged(data: dict) -> None:
    session = Session()
    session.begin_group("test")
    _run(session, "part_create", {})
    added = _run(session, "feature_add__sketch", {"part_id": "part1", "params": {"sketch": data}})
    assert added.ok, added.payload
    stored = session.document.parts[0].features[0].params
    out = _run(session, MODEL_STATE_TOOL, {"part_id": "part1", "feature_id": "f1"})
    full = json.loads(out.to_json())["params"]
    assert full == stored
    full_copy = out.payload["params"]
    assert full_copy is not stored and full_copy["sketch"] is not stored["sketch"]
    edited = _run(session, "feature_edit", {"part_id": "part1", "feature_id": "f1", "params": full})
    assert edited.ok, edited.payload
    assert session.document.parts[0].features[0].params == stored


def test_full_parameters_keep_small_values() -> None:
    session = Session()
    session.begin_group("test")
    _run(session, "part_create", {})
    _run(session, "feature_add__box", {"part_id": "part1", "params": {"dx": 0.0004, "dy": 12.34567, "dz": 1}})
    full = _run(session, MODEL_STATE_TOOL, {"part_id": "part1", "feature_id": "f1"}).payload
    assert full["params"] == {"dx": 0.0004, "dy": 12.34567, "dz": 1}
    summary = _run(session, MODEL_STATE_TOOL, {"part_id": "part1"}).payload
    assert summary["features"][0]["params"] == {"dx": 0, "dy": 12.346, "dz": 1}


def test_model_state_description_tells_summary_and_exact_values_apart() -> None:
    tool = next(t for t in TOOLS.tools if t["function"]["name"] == MODEL_STATE_TOOL)
    text = tool["function"]["description"]
    assert "四捨五入" in text and "完整" in text and "feature_edit" in text


def test_a_tool_outcome_is_always_strict_json() -> None:
    odd = {"ok": False, "number": float("nan"), "other": object(), "text": "x\ud800"}
    text = ToolOutcome(False, odd).to_json()
    text.encode("utf-8")
    assert set(json.loads(text, parse_constant=pytest.fail)) == set(odd)


# -------------------------------------------------------- variant descriptions


def test_variant_tools_do_not_talk_about_the_type_argument() -> None:
    base = default_registry().get("feature_add")
    type_description = base.get_schema()["properties"]["type"]["description"]
    variants = [t for t in TOOLS.tools if t["function"]["name"].startswith("feature_add__")]
    assert variants
    for tool in variants:
        function = tool["function"]
        text = json.dumps(function, ensure_ascii=False)
        assert "type：" not in function["description"], function["name"]
        assert "type 固定" not in text and "見 enum" not in text and type_description not in text
        assert base.description not in function["description"]
        assert "type" not in function["parameters"]["properties"]
        assert "feature_id" in function["description"]


# --------------------------------------------------------- replayed arguments


BAD_ARGUMENTS = [
    '{"a": ',
    "[1, 2]",
    '{"a": NaN}',
    '{"a": Infinity}',
    '{"a": -Infinity}',
    '{"a": 1e999}',
    '{"a": [{"b": -1E+400}]}',
    '{"a": "x\ud800"}',
]


@pytest.mark.parametrize("text", BAD_ARGUMENTS)
def test_invalid_arguments_are_wrapped_when_replayed(text: str) -> None:
    message = assistant_message("", [ToolCall("t1", "f", text)])
    sent = message["tool_calls"][0]["function"]["arguments"]
    sent.encode("utf-8")

    def reject(name):
        raise AssertionError(name)

    value = json.loads(sent, parse_constant=reject)
    assert list(value) == ["INVALID_JSON"]
    assert value["INVALID_JSON"] == text.encode("utf-8", "replace").decode("utf-8")
    # the same input the Claude path would have produced
    _, converted = convert_messages(
        [user_message("x"), message, tool_result_message("t1", "r")], system_messages=True
    )
    assert converted[1]["content"][0]["input"] == value


@pytest.mark.parametrize("text", ['{"a": 1}', '{ "a" : [1.5, "中"] }', "{}", '{"a": 1e300}'])
def test_valid_arguments_are_replayed_byte_for_byte(text: str) -> None:
    message = assistant_message("", [ToolCall("t1", "f", text)])
    assert message["tool_calls"][0]["function"]["arguments"] == text


@pytest.mark.parametrize("text", ["", "  "])
def test_blank_arguments_are_replayed_as_an_empty_object(text: str) -> None:
    message = assistant_message("", [ToolCall("t1", "f", text)])
    assert message["tool_calls"][0]["function"]["arguments"] == "{}"


@pytest.mark.parametrize("text", ['{"a": NaN}', '{"a": Infinity}', '{"a": 1e999}', '{"a": [-1e999]}'])
def test_non_finite_numbers_make_a_call_invalid(text: str) -> None:
    call = ToolCall("t1", "f", text)
    assert call.arguments_error() is not None
    with pytest.raises(LlmResponseError, match="f"):
        call.arguments
