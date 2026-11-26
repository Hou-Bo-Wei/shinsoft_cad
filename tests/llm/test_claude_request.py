"""What ClaudeClient puts on the wire: parameters, tools, messages and history replay."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from claude_fake_server import (
    ADD_TOOL,
    FAKE_KEY,
    FALLBACK_BETA,
    FakeClaude,
    claude_env,  # noqa: F401
    make_client,
    reply,
    text_reply,
)
from shincad.llm import (
    assistant_message,
    system_message,
    tool_result_message,
    user_message,
)
from shincad.llm.errors import LlmRequestError


def _body(messages: list, **kwargs: Any) -> dict:
    config = kwargs.pop("config", {})
    with FakeClaude(text_reply()) as server:
        make_client(server, **config).chat(messages, **kwargs)
        return server.requests[0]["body"]


def _text(value: str) -> dict:
    return {"type": "text", "text": value}


def test_default_request_shape() -> None:
    with FakeClaude(text_reply()) as server:
        make_client(server).chat([user_message("你好")])
        request = server.requests[0]
    assert request["method"] == "POST"
    assert request["path"].split("?")[0] == "/v1/messages"
    assert request["headers"]["authorization"] == f"Bearer {FAKE_KEY}"
    assert "x-api-key" not in request["headers"]
    assert request["headers"]["anthropic-version"]
    assert request["headers"]["anthropic-beta"] == FALLBACK_BETA
    body = request["body"]
    assert body["model"] == "claude-sonnet-5-5"
    assert body["stream"] is True
    assert body["max_tokens"] == 64000
    assert body["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert body["output_config"] == {"effort": "medium"}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["fallbacks"] == "default"
    assert body["messages"] == [{"role": "user", "content": [_text("你好")]}]
    for forbidden in ("temperature", "top_p", "top_k", "tool_choice", "system", "tools"):
        assert forbidden not in body


def test_configured_model_effort_and_max_tokens() -> None:
    body = _body(
        [user_message("x")],
        config={"claude_model": "claude-opus-5-5", "effort": "xhigh", "claude_max_tokens": 1234},
    )
    assert body["model"] == "claude-opus-5-5"
    assert body["output_config"] == {"effort": "xhigh"}
    assert body["max_tokens"] == 1234


def test_gateway_only_settings_are_not_sent() -> None:
    with FakeClaude(text_reply()) as server:
        make_client(
            server,
            temperature=0.3,
            max_tokens=11,
            model="dev-code",
            extra_headers={"X-Gateway-Only": "yes"},
        ).chat([user_message("x")], temperature=0.9)
        request = server.requests[0]
    assert "temperature" not in request["body"]
    assert request["body"]["max_tokens"] == 64000
    assert request["body"]["model"] == "claude-sonnet-5-5"
    assert "x-gateway-only" not in request["headers"]


def test_per_call_overrides() -> None:
    body = _body([user_message("x")], max_tokens=50, model="claude-sonnet-4-6", timeout_read=30)
    assert body["max_tokens"] == 50
    assert body["model"] == "claude-sonnet-4-6"
    assert "fallbacks" not in body


def test_model_without_fallback_support_sends_no_fallback() -> None:
    with FakeClaude(text_reply()) as server:
        make_client(server, claude_model="claude-opus-4-8").chat([user_message("x")])
        request = server.requests[0]
    assert "fallbacks" not in request["body"]
    assert "anthropic-beta" not in request["headers"]
    assert request["body"]["thinking"]["type"] == "adaptive"


def test_legacy_model_gets_no_adaptive_thinking_or_effort() -> None:
    body = _body([user_message("x")], config={"claude_model": "claude-haiku-4-5-20251001"})
    assert "thinking" not in body
    assert "output_config" not in body
    assert "fallbacks" not in body


@pytest.mark.parametrize(
    "overrides",
    [{"max_tokens": 0}, {"max_tokens": 1.5}, {"max_tokens": True}, {"model": ""}, {"timeout_read": -1}],
)
def test_bad_overrides_fail_before_network(overrides: dict) -> None:
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmRequestError):
            make_client(server).chat([user_message("x")], **overrides)
        assert server.requests == []


def test_unknown_override_is_a_type_error() -> None:
    with FakeClaude(text_reply()) as server:
        with pytest.raises(TypeError):
            make_client(server).chat([user_message("x")], top_p=1)
        assert server.requests == []


def test_tools_are_converted_with_eager_streaming() -> None:
    body = _body([user_message("x")], tools=[ADD_TOOL, {"type": "function", "function": {"name": "undo"}}])
    assert body["tools"][0] == {
        "name": "add_numbers",
        "description": "Add two integers.",
        "input_schema": ADD_TOOL["function"]["parameters"],
        "eager_input_streaming": True,
    }
    # With no system prompt the static-prefix cache breakpoint sits on the last tool.
    assert body["tools"][1] == {
        "name": "undo",
        "input_schema": {"type": "object", "properties": {}},
        "eager_input_streaming": True,
        "cache_control": {"type": "ephemeral"},
    }


def test_tool_definitions_are_not_mutated() -> None:
    tools = [copy.deepcopy(ADD_TOOL)]
    _body([user_message("x")], tools=tools)
    assert tools == [ADD_TOOL]


@pytest.mark.parametrize(
    "tool",
    [{"type": "function"}, {"type": "function", "function": {}}, {"name": "x"}, "x"],
)
def test_malformed_tool_is_rejected_locally(tool: Any) -> None:
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmRequestError):
            make_client(server).chat([user_message("x")], tools=[tool])
        assert server.requests == []


@pytest.mark.parametrize("choice,sent", [(None, None), ("auto", None), ("none", {"type": "none"})])
def test_allowed_tool_choice(choice: Any, sent: Any) -> None:
    body = _body([user_message("x")], tools=[ADD_TOOL], tool_choice=choice)
    assert body.get("tool_choice") == sent


@pytest.mark.parametrize(
    "choice",
    ["required", "any", {"type": "function", "function": {"name": "add_numbers"}}, {"type": "any"}],
)
def test_forced_tool_choice_is_refused(choice: Any) -> None:
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmRequestError) as info:
            make_client(server).chat([user_message("x")], tools=[ADD_TOOL], tool_choice=choice)
        assert "tool_choice" in str(info.value)
        assert server.requests == []


def test_leading_system_messages_go_to_system_with_cache_breakpoint() -> None:
    body = _body(
        [system_message("你是 CAD 助手"), system_message("單位 mm"), user_message("hi")], tools=[ADD_TOOL]
    )
    assert body["system"] == [
        _text("你是 CAD 助手"),
        {**_text("單位 mm"), "cache_control": {"type": "ephemeral"}},
    ]
    assert "cache_control" not in body["tools"][0]
    assert [m["role"] for m in body["messages"]] == ["user"]


def test_later_system_message_stays_mid_conversation() -> None:
    body = _body(
        [
            system_message("base"),
            user_message("a"),
            assistant_message("b"),
            system_message("模式改變"),
            user_message("c"),
        ]
    )
    assert body["system"] == [{**_text("base"), "cache_control": {"type": "ephemeral"}}]
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user", "system"]
    assert body["messages"][-1]["content"] == [_text("模式改變")]


def test_later_system_message_becomes_reminder_where_unsupported() -> None:
    body = _body(
        [user_message("a"), assistant_message("b"), system_message("note"), user_message("c")],
        config={"claude_model": "claude-sonnet-4-6"},
    )
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][-1]["content"] == [
        _text("c"),
        _text("<system-reminder>\nnote\n</system-reminder>"),
    ]


def test_system_message_with_nowhere_to_go_is_rejected() -> None:
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmRequestError):
            make_client(server).chat([user_message("a"), assistant_message("b"), system_message("late")])
        assert server.requests == []


def test_all_tool_results_share_one_user_message() -> None:
    from shincad.llm import ToolCall

    calls = [ToolCall("toolu_1", "add_numbers", '{"a":1,"b":2}'), ToolCall("toolu_2", "add_numbers", '{"a":3,"b":4}')]
    body = _body(
        [
            user_message("算"),
            assistant_message(None, calls),
            tool_result_message("toolu_1", {"sum": 3}),
            system_message("harness note"),
            tool_result_message("toolu_2", ""),
            user_message("順便問一下"),
        ]
    )
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user", "system"]
    assert body["messages"][1]["content"] == [
        {"type": "tool_use", "id": "toolu_1", "name": "add_numbers", "input": {"a": 1, "b": 2}},
        {"type": "tool_use", "id": "toolu_2", "name": "add_numbers", "input": {"a": 3, "b": 4}},
    ]
    assert body["messages"][2]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": '{"sum": 3}'},
        {"type": "tool_result", "tool_use_id": "toolu_2"},
        _text("順便問一下"),
    ]


def test_tool_result_error_flag_is_forwarded() -> None:
    from shincad.llm import ToolCall

    message = tool_result_message("toolu_1", "失敗")
    message["is_error"] = True
    body = _body([user_message("x"), assistant_message("", [ToolCall("toolu_1", "f", "{}")]), message])
    assert body["messages"][2]["content"][0]["is_error"] is True


def test_history_from_the_gateway_is_made_valid() -> None:
    from shincad.llm import ToolCall

    first = ToolCall("call.0:x", "add_numbers", "not json")
    second = ToolCall("call.0:x", "add_numbers", "[1]")
    body = _body(
        [
            user_message("1"),
            assistant_message("", [first], reasoning="私下思考"),
            tool_result_message("call.0:x", "bad"),
            assistant_message("", [second]),
            tool_result_message("call.0:x", "bad again"),
        ]
    )
    uses = [body["messages"][i]["content"][0] for i in (1, 3)]
    results = [body["messages"][i]["content"][0] for i in (2, 4)]
    assert uses[0]["input"] == {"INVALID_JSON": "not json"}
    assert uses[1]["input"] == {"INVALID_JSON": "[1]"}
    assert uses[0]["id"] != uses[1]["id"]
    for use, result in zip(uses, results):
        assert result["tool_use_id"] == use["id"]
        assert all(c.isascii() and (c.isalnum() or c in "_-") for c in use["id"])
    assert "reasoning" not in json.dumps(body["messages"])
    assert "私下思考" not in json.dumps(body["messages"], ensure_ascii=False)


def test_text_part_lists_and_empty_assistant_turns() -> None:
    body = _body(
        [
            {"role": "user", "content": [{"type": "text", "text": "甲"}, {"type": "text", "text": "乙"}]},
            assistant_message(None),
            user_message("丙"),
        ]
    )
    assert body["messages"] == [
        {"role": "user", "content": [_text("甲"), _text("乙"), _text("丙")]}
    ]


@pytest.mark.parametrize(
    "message",
    [
        {"role": "developer", "content": "x"},
        {"role": "user", "content": [{"type": "audio"}]},
        {"role": "user", "content": 5},
        {"role": "tool", "content": "x"},
        {"role": "assistant", "content": "x", "anthropic_content": "nope"},
        "text",
    ],
)
def test_unsupported_messages_are_rejected_locally(message: Any) -> None:
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmRequestError):
            make_client(server).chat([message])
        assert server.requests == []


def test_empty_conversation_is_rejected_locally() -> None:
    with FakeClaude(text_reply()) as server:
        for messages in ([], [system_message("only")]):
            with pytest.raises(LlmRequestError):
                make_client(server).chat(messages)
        assert server.requests == []


def test_non_serializable_request_is_a_clean_error() -> None:
    from shincad.llm import LlmError

    with FakeClaude(text_reply()) as server:
        tool = {"type": "function", "function": {"name": "f", "parameters": {"type": object()}}}
        with pytest.raises(LlmError):
            make_client(server).chat([user_message("x")], tools=[tool])


THINKING_TURN = [
    {"type": "thinking", "thinking": "先看尺寸", "signature": "SIG==abc+/"},
    {"type": "redacted_thinking", "data": "ENCRYPTED"},
    {"type": "text", "text": "我來計算。"},
    {"type": "tool_use", "id": "toolu_A", "name": "add_numbers", "input": {"a": 1, "b": 2}},
    {"type": "thinking", "thinking": "", "signature": "SIG2"},
    {"type": "tool_use", "id": "toolu_B", "name": "add_numbers", "input": {"a": 3, "b": 4}},
]


def test_preserved_thinking_is_replayed_verbatim_and_history_is_append_only() -> None:
    with FakeClaude(reply(THINKING_TURN, "tool_use"), text_reply("完成"), text_reply("好")) as server:
        client = make_client(server)
        history: list = [system_message("sys"), user_message("算兩次")]
        first = client.chat(history, tools=[ADD_TOOL])
        assert first.content_blocks == THINKING_TURN
        history.append(json.loads(json.dumps(first.to_message())))  # survives saving to disk
        history += [tool_result_message("toolu_A", "3"), tool_result_message("toolu_B", "7")]
        before = copy.deepcopy(history)
        second = client.chat(history, tools=[ADD_TOOL])
        assert history == before  # the client never mutates the caller's history
        history += [second.to_message(), user_message("謝謝")]
        client.chat(history, tools=[ADD_TOOL])
        bodies = [request["body"] for request in server.requests]
    assert bodies[1]["messages"][1] == {"role": "assistant", "content": THINKING_TURN}
    assert [m["role"] for m in bodies[1]["messages"]] == ["user", "assistant", "user"]
    assert len(bodies[1]["messages"][2]["content"]) == 2
    assert bodies[2]["messages"][: len(bodies[1]["messages"])] == bodies[1]["messages"]
    assert bodies[2]["system"] == bodies[1]["system"] == bodies[0]["system"]
    assert bodies[2]["tools"] == bodies[0]["tools"]


def test_replay_prefers_raw_blocks_over_edited_text() -> None:
    message = assistant_message(
        "改過的文字", content_blocks=[{"type": "text", "text": "原文", "citations": None}]
    )
    body = _body([user_message("x"), message, user_message("y")])
    assert body["messages"][1]["content"] == [{"type": "text", "text": "原文", "citations": None}]


def test_history_with_fallback_block_keeps_beta_header_after_model_change() -> None:
    blocks = [
        {"type": "fallback", "from": {"model": "claude-sonnet-5-5"}, "to": {"model": "claude-sonnet-5"}},
        {"type": "text", "text": "ok"},
    ]
    message = assistant_message("ok", content_blocks=blocks)
    with FakeClaude(text_reply()) as server:
        make_client(server, claude_model="claude-opus-4-8").chat([user_message("x"), message, user_message("y")])
        request = server.requests[0]
    assert request["headers"]["anthropic-beta"] == FALLBACK_BETA
    assert "fallbacks" not in request["body"]
    assert request["body"]["messages"][1]["content"] == blocks
