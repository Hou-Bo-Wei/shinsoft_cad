"""Tests for ``shincad.llm.types``."""

from __future__ import annotations

import json

import pytest

from shincad.llm.errors import LlmResponseError
from shincad.llm.types import (
    ChatResult,
    ReasoningDelta,
    StreamDone,
    StreamEvent,
    TextDelta,
    ToolCall,
    ToolCallDelta,
    Usage,
    assistant_message,
    system_message,
    tool_result_message,
    user_message,
)


def test_tool_call_arguments_valid_object() -> None:
    call = ToolCall(id="c1", name="add", arguments_json='{"a": 1, "b": 2}')
    assert call.arguments == {"a": 1, "b": 2}
    assert call.arguments_error() is None


def test_tool_call_arguments_empty_string_means_empty_object() -> None:
    call = ToolCall(id="c1", name="add", arguments_json="")
    assert call.arguments == {}


def test_tool_call_arguments_bad_json() -> None:
    call = ToolCall(id="c1", name="add", arguments_json="{bad json")
    with pytest.raises(LlmResponseError, match="add"):
        call.arguments
    message = call.arguments_error()
    assert message is not None
    assert "add" in message
    assert "{bad json" in message


def test_tool_call_arguments_non_object() -> None:
    call = ToolCall(id="c1", name="add", arguments_json="[1, 2, 3]")
    with pytest.raises(LlmResponseError, match="JSON 物件"):
        call.arguments
    assert call.arguments_error() is not None


def test_usage_missing_fields_are_zero() -> None:
    assert Usage.from_dict(None) == Usage(0, 0, 0)
    assert Usage.from_dict({}) == Usage(0, 0, 0)
    assert Usage.from_dict({"prompt_tokens": 3, "completion_tokens": 5}) == Usage(3, 5, 8)
    assert Usage.from_dict({"total_tokens": 8}) == Usage(0, 0, 8)
    assert Usage.from_dict({"prompt_tokens": True, "completion_tokens": None}) == Usage(0, 0, 0)


def test_tool_result_message_json_not_escaped() -> None:
    message = tool_result_message("call-1", {"結果": "立方體"})
    assert message == {
        "role": "tool",
        "tool_call_id": "call-1",
        "content": json.dumps({"結果": "立方體"}, ensure_ascii=False),
    }
    assert "立方體" in message["content"]
    assert "\\u" not in message["content"]
    direct = tool_result_message("call-1", "純文字")
    assert direct["content"] == "純文字"


def test_chat_result_to_message() -> None:
    call = ToolCall(id="call-9", name="box", arguments_json='{"dx": 1}')
    result = ChatResult(content="好的", reasoning="暗中推理", tool_calls=[call])
    message = result.to_message()
    assert message == {
        "role": "assistant",
        "content": "好的",
        "tool_calls": [
            {
                "id": "call-9",
                "type": "function",
                "function": {"name": "box", "arguments": '{"dx": 1}'},
            }
        ],
    }
    assert "reasoning" not in message
    plain = ChatResult(content="hi").to_message()
    assert plain == {"role": "assistant", "content": "hi"}
    empty = ChatResult(content="", tool_calls=[call]).to_message()
    assert empty["tool_calls"] == message["tool_calls"]


def test_message_helpers() -> None:
    assert user_message("你好") == {"role": "user", "content": "你好"}
    assert system_message("規則") == {"role": "system", "content": "規則"}
    assistant = assistant_message("回覆")
    assert assistant == {"role": "assistant", "content": "回覆"}
    with_reasoning = assistant_message("回覆", reasoning="想的內容")
    assert with_reasoning["reasoning_content"] == "想的內容"
    call = ToolCall(id="c", name="n", arguments_json="{}")
    with_tools = assistant_message("做", [call])
    assert with_tools["tool_calls"][0]["function"]["name"] == "n"


def test_stream_event_alias_covers_all_event_types() -> None:
    events: list[StreamEvent] = [
        TextDelta("t"),
        ReasoningDelta("r"),
        ToolCallDelta(0, "c", "n", "{}"),
        StreamDone(ChatResult()),
    ]
    assert all(isinstance(ev, (TextDelta, ReasoningDelta, ToolCallDelta, StreamDone)) for ev in events)


@pytest.mark.parametrize(
    "arguments_json",
    [
        '{"a": ' + "9" * 5000 + "}",  # 不可解析的巨量參數
        '{"a":' * 2000 + "1" + "}" * 2000,  # 深度巢狀 > json 預設遞迴上限
    ],
)
def test_arguments_error_never_raises_on_malformed_input(arguments_json: str) -> None:
    call = ToolCall(id="c1", name="add", arguments_json=arguments_json)
    message = call.arguments_error()
    assert message is not None
    assert "add" in message
