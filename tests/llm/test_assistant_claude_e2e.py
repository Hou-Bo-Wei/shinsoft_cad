"""End to end: ModelingAssistant + real ClaudeClient + the fake Claude server on 127.0.0.1."""

from __future__ import annotations

import pytest
from assistant_fakes import assert_valid_history, circle_sketch, rect_sketch
from claude_fake_server import FakeClaude, api_error, claude_env, make_client, reply  # noqa: F401

from shincad.core.session import Session
from shincad.llm import ModelingAssistant, TokenUsage, ToolFinished

HOLE_VOLUME = 100 * 60 * 40 - 3.141592653589793 * 10**2 * 40


def _tool(call_id: str, name: str, arguments: dict) -> dict:
    return {"type": "tool_use", "id": call_id, "name": name, "input": arguments}


def _usage(read: int = 0, write: int = 0) -> dict:
    return {"input_tokens": 50, "cache_read_input_tokens": read, "cache_creation_input_tokens": write, "output_tokens": 1}


SCRIPT = [
    reply(
        [
            {"type": "thinking", "thinking": "先建立零件。", "signature": "sig-1"},
            {"type": "text", "text": "好的，開始建模。"},
            _tool("toolu_01", "part_create", {"name": "方塊"}),
        ],
        "tool_use",
        start_usage=_usage(write=3000),
        end_usage={"output_tokens": 40},
    ),
    reply(
        [
            _tool("toolu_02", "feature_add__sketch", {"part_id": "part1", "params": {"sketch": rect_sketch(0, 0, 100, 60)}}),
            _tool("toolu_03", "feature_add__extrude", {"part_id": "part1", "params": {"sketch": "f1", "depth": 40}}),
        ],
        "tool_use",
        start_usage=_usage(read=3000, write=200),
        end_usage={"output_tokens": 300},
    ),
    reply(
        [
            _tool("toolu_04", "feature_add__sketch", {"part_id": "part1", "params": {"sketch": circle_sketch(50, 30, 10)}}),
            _tool(
                "toolu_05",
                "feature_add__extrude",
                {"part_id": "part1", "params": {"sketch": "f3", "mode": "cut", "end": "through_all_both"}},
            ),
        ],
        "tool_use",
        start_usage=_usage(read=3200, write=300),
        end_usage={"output_tokens": 200},
    ),
    reply(
        [_tool("toolu_06", "model_state", {"part_id": "part1"})],
        "tool_use",
        start_usage=_usage(read=3500, write=300),
        end_usage={"output_tokens": 20},
    ),
    reply(
        [{"type": "text", "text": "完成：100×60×40 方塊，中央直徑 20 通孔，體積約 227434 mm³。"}],
        "end_turn",
        start_usage=_usage(read=3800, write=100),
        end_usage={"output_tokens": 60},
    ),
]


def test_box_with_through_hole_via_fake_claude() -> None:
    session = Session()
    with FakeClaude(*SCRIPT) as server:
        assistant = ModelingAssistant(session, make_client(server, effort="low"))
        events: list = []
        finished = assistant.run("做一個 100×60×40 的方塊，正中央打一個直徑 20 的通孔", events.append)
        requests = list(server.requests)

    assert finished.outcome == "done", finished.error
    assert finished.steps == 5 and len(requests) == 5
    summary = session.document.parts[0].summary()
    assert summary["volume"] == pytest.approx(HOLE_VOLUME, rel=1e-5)
    assert summary["bbox"]["min"] == pytest.approx([0, 0, 0], abs=1e-6)
    assert summary["bbox"]["max"] == pytest.approx([100, 60, 40], abs=1e-6)
    assert all(e.ok for e in events if isinstance(e, ToolFinished))
    assert "通孔" in finished.text

    # fixed prefix: same tools and system in every request, messages only grow
    bodies = [r["body"] for r in requests]
    for body in bodies:
        assert body["tools"] == bodies[0]["tools"]
        assert body["system"] == bodies[0]["system"]
        assert "繁體中文" in body["system"][0]["text"]
    for earlier, later in zip(bodies, bodies[1:]):
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]
    names = [tool["name"] for tool in bodies[0]["tools"]]
    assert "feature_add__extrude" in names and "model_state" in names
    # the signed thinking block is replayed verbatim
    replayed = bodies[1]["messages"][1]["content"]
    assert replayed[0] == {"type": "thinking", "thinking": "先建立零件。", "signature": "sig-1"}
    # every tool_use got its tool_result, none of them an error
    results = [
        block
        for message in bodies[-1]["messages"]
        if message["role"] == "user" and isinstance(message["content"], list)
        for block in message["content"]
        if block["type"] == "tool_result"
    ]
    assert [b["tool_use_id"] for b in results] == [f"toolu_0{i}" for i in range(1, 7)]
    assert not any(b.get("is_error") for b in results)

    # token usage including cache, per request and per conversation
    expected = TokenUsage(
        model_calls=5,
        prompt_tokens=5 * 50 + (3000 + 3200 + 3500 + 3800) + (3000 + 200 + 300 + 300 + 100),
        completion_tokens=40 + 300 + 200 + 20 + 60,
        cache_read_tokens=3000 + 3200 + 3500 + 3800,
        cache_write_tokens=3000 + 200 + 300 + 300 + 100,
    )
    assert finished.usage == expected and assistant.usage == expected

    assert_valid_history(assistant.history)
    assert session.undo() and session.document.parts == []


def test_server_error_mid_request_keeps_the_applied_step_and_history_valid() -> None:
    session = Session()
    with FakeClaude(
        reply([_tool("toolu_01", "part_create", {})], "tool_use"),
        api_error(400, "invalid_request_error", "bad request"),
        reply([{"type": "text", "text": "好"}], "end_turn"),
    ) as server:
        assistant = ModelingAssistant(session, make_client(server))
        failed = assistant.run("做方塊")
        assert failed.outcome == "error" and failed.changed
        assert len(session.document.parts) == 1
        again = assistant.run("繼續")
        assert again.outcome == "done"
        last = server.requests[-1]["body"]["messages"]
    assert_valid_history(assistant.history)
    # the tool result and both user turns share one Claude user message
    kinds = [block["type"] for block in last[-1]["content"]]
    assert kinds[0] == "tool_result" and kinds.count("text") == 1
    assert "系統註記" in last[-1]["content"][-1]["text"]
    assert session.history() == ["AI：做方塊"]


def test_refusal_from_claude_ends_the_request() -> None:
    session = Session()
    with FakeClaude(
        reply([], "refusal", stop_details={"category": "cyber"}),
        reply([{"type": "text", "text": "好"}], "end_turn"),
    ) as server:
        assistant = ModelingAssistant(session, make_client(server))
        refused = assistant.run("做方塊")
        assert refused.outcome == "refused" and refused.usage.model_calls == 1
        assert refused.usage.prompt_tokens == 10
        assert assistant.run("換個說法").outcome == "done"
    assert_valid_history(assistant.history)
