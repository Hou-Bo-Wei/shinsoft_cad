"""Stream parsing: events, tool input validation, stop reasons, fallbacks and usage."""

from __future__ import annotations

import json

import pytest

from claude_fake_server import (
    ADD_TOOL,
    FakeClaude,
    block_events,
    claude_env,  # noqa: F401
    encode_events,
    json_reply,
    make_client,
    message_end,
    message_events,
    message_start,
    reply,
    sse,
    text_reply,
)
from shincad.llm import (
    ReasoningDelta,
    StreamDone,
    TextDelta,
    ToolCallDelta,
    Usage,
    tool_result_message,
    user_message,
)
from shincad.llm.errors import (
    LlmAuthError,
    LlmConnectionError,
    LlmError,
    LlmRateLimitError,
    LlmRefusalError,
    LlmRequestError,
    LlmResponseError,
    LlmServerError,
    LlmTimeoutError,
)

ASK = [user_message("算 1+2")]


def _tool(call_id: str = "toolu_1", **extra) -> dict:
    return {"type": "tool_use", "id": call_id, "name": "add_numbers", "input": {"a": 1, "b": 2}, **extra}


def _chat(*behaviors, **kwargs):
    with FakeClaude(*behaviors) as server:
        return make_client(server).chat(ASK, **kwargs)


def _stream(*behaviors) -> list:
    with FakeClaude(*behaviors) as server:
        return list(make_client(server).stream(ASK, tools=[ADD_TOOL]))


def test_stream_events_and_result() -> None:
    blocks = [
        {"type": "thinking", "thinking": "想一下要用什麼工具", "signature": "SIG"},
        {"type": "text", "text": "我來呼叫工具來計算。"},
        _tool(),
    ]
    events = _stream(reply(blocks, "tool_use"))
    assert "".join(e.text for e in events if isinstance(e, ReasoningDelta)) == "想一下要用什麼工具"
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == "我來呼叫工具來計算。"
    deltas = [e for e in events if isinstance(e, ToolCallDelta)]
    assert deltas and all((d.index, d.id, d.name) == (0, "toolu_1", "add_numbers") for d in deltas)
    assert json.loads("".join(d.arguments_fragment for d in deltas)) == {"a": 1, "b": 2}
    assert isinstance(events[-1], StreamDone)
    assert sum(isinstance(e, StreamDone) for e in events) == 1
    result = events[-1].result
    assert result.content == "我來呼叫工具來計算。"
    assert result.reasoning == "想一下要用什麼工具"
    assert result.finish_reason == "tool_calls"
    assert result.stop_reason == "tool_use"
    assert result.raw_model == "claude-sonnet-5-5"
    assert result.tool_calls[0].arguments == {"a": 1, "b": 2}
    assert result.tool_calls[0].arguments_error() is None
    assert result.content_blocks == blocks
    message = result.to_message()
    assert message["anthropic_content"] == blocks
    assert message["content"] == result.content
    assert message["tool_calls"][0]["id"] == "toolu_1"
    assert "reasoning_content" not in message
    json.dumps(message)


@pytest.mark.parametrize("stop,finish", [("end_turn", "stop"), ("stop_sequence", "stop")])
def test_normal_stop(stop: str, finish: str) -> None:
    result = _chat(reply([{"type": "text", "text": "3"}], stop))
    assert (result.finish_reason, result.stop_reason, result.content) == (finish, stop, "3")


@pytest.mark.parametrize(
    "stop,finish",
    [
        ("max_tokens", "length"),
        ("model_context_window_exceeded", "length"),
        ("pause_turn", "pause_turn"),
        ("compaction", "compaction"),
        ("some_future_reason", "some_future_reason"),
    ],
)
def test_other_stop_reasons(stop: str, finish: str) -> None:
    result = _chat(reply([{"type": "text", "text": "部分"}], stop))
    assert (result.finish_reason, result.stop_reason) == (finish, stop)


@pytest.mark.parametrize(
    "stop", ["max_tokens", "model_context_window_exceeded", "end_turn", "pause_turn", "mystery"]
)
def test_tool_calls_only_run_after_tool_use_stop(stop: str) -> None:
    result = _chat(reply([_tool()], stop))
    call = result.tool_calls[0]
    assert call.arguments_error() is not None
    with pytest.raises(LlmResponseError):
        call.arguments
    # The turn can still be answered with an error result and replayed.
    assert result.content_blocks == [_tool()]


def test_max_tokens_message_explains_truncation() -> None:
    result = _chat(reply([_tool()], "max_tokens"))
    assert "max_tokens" in result.tool_calls[0].arguments_error()


@pytest.mark.parametrize(
    "fragments",
    [
        ['{"a": 1, "b": '],
        ['{"a": "unterminated'],
        ['{"a": "he said "no""}'],
        ['{"a": 1} trailing'],
        ["[1, 2]"],
        ['"text"'],
        ["null"],
        ['{"a": NaN}'],
        ['{"a": Infinity}'],
        ['{"a": 1e999}'],
        ['{"a": -1e', '999}'],
        ["not json"],
        ["[" * 100000],
    ],
)
@pytest.mark.parametrize("stop", ["tool_use", "max_tokens"])
def test_invalid_tool_input_is_never_runnable(fragments: list, stop: str) -> None:
    raw = "".join(fragments)
    result = _chat(reply([_tool(_partial=fragments)], stop))
    call = result.tool_calls[0]
    assert call.arguments_error() is not None
    with pytest.raises(LlmResponseError):
        call.arguments
    assert call.arguments_json == raw
    assert result.content_blocks[0]["input"] == {"INVALID_JSON": raw}
    json.dumps(result.to_message())


@pytest.mark.parametrize("fragments", [[], ['{"a": 1'], ['{"a": 1}']])
def test_unterminated_tool_block_is_never_runnable(fragments: list) -> None:
    result = _chat(reply([_tool(_partial=fragments, _no_stop=True)], "tool_use"))
    assert result.tool_calls[0].arguments_error() is not None
    assert result.content_blocks[0]["input"] == {"INVALID_JSON": "".join(fragments)}


def test_non_finite_input_on_the_block_itself_is_never_runnable() -> None:
    start = _tool(input={"a": float("inf")})
    events = [
        message_start(),
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": start}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
    ]
    result = _chat(sse(events + message_end("tool_use")))
    assert result.tool_calls[0].arguments_error() is not None
    json.dumps(result.to_message(), allow_nan=False)


def test_finite_numbers_in_tool_input_still_run() -> None:
    result = _chat(reply([_tool(_partial=['{"a": 1e300, "b": -2.5e-3}'])], "tool_use"))
    assert result.tool_calls[0].arguments == {"a": 1e300, "b": -0.0025}


def test_empty_input_means_no_arguments() -> None:
    result = _chat(reply([_tool(input={})], "tool_use"))
    assert result.tool_calls[0].arguments == {}


def test_one_bad_call_does_not_poison_the_others() -> None:
    result = _chat(reply([_tool("toolu_1", _partial=["{bad"]), _tool("toolu_2")], "tool_use"))
    assert result.tool_calls[0].arguments_error() is not None
    assert result.tool_calls[1].arguments == {"a": 1, "b": 2}


def test_truncated_thinking_and_empty_text_are_not_replayed() -> None:
    blocks = [
        {"type": "text", "text": ""},
        {"type": "text", "text": "半句"},
        {"type": "thinking", "thinking": "想到一半", "signature": "", "_no_stop": True},
    ]
    result = _chat(reply(blocks, "max_tokens"))
    assert result.content_blocks == [{"type": "text", "text": "半句"}]
    assert result.reasoning == "想到一半"


def test_nothing_to_replay_gives_plain_message() -> None:
    result = _chat(reply([], "end_turn"))
    assert result.content == ""
    assert not result.content_blocks
    assert "anthropic_content" not in result.to_message()


def test_citations_are_accumulated() -> None:
    events = [message_start()]
    events += [
        ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "citations_delta", "citation": {"type": "char_location", "cited_text": "x"}}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "y"}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
    ]
    result = _chat(sse(events + message_end()))
    assert result.content_blocks[0]["citations"] == [{"type": "char_location", "cited_text": "x"}]


def test_unknown_events_and_deltas_are_ignored() -> None:
    events = message_events([{"type": "text", "text": "ok"}])
    events.insert(3, ("future_event", {"type": "future_event"}))
    events.insert(
        4,
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "future_delta"}}),
    )
    assert _chat(sse(events)).content == "ok"


# ------------------------------------------------------------------- refusals


@pytest.mark.parametrize(
    "category", ["cyber", "bio", "frontier_llm", "reasoning_extraction", "general_harms", "brand_new"]
)
def test_refusal_raises_with_category(category: str) -> None:
    details = {"type": "refusal", "category": category, "explanation": "Declined."}
    with pytest.raises(LlmRefusalError) as info:
        _chat(reply([{"type": "text", "text": "部分"}], "refusal", stop_details=details))
    assert info.value.category == category
    assert category in str(info.value)
    assert "拒絕" in str(info.value)
    assert isinstance(info.value, LlmResponseError)
    assert info.value.usage is not None and info.value.usage.completion_tokens == 7


@pytest.mark.parametrize("details", [None, {"type": "refusal", "category": None}])
def test_refusal_without_category(details) -> None:
    with pytest.raises(LlmRefusalError) as info:
        _chat(reply([], "refusal", stop_details=details))
    assert info.value.category is None
    assert "未分類" in str(info.value)


def test_refusal_with_tool_call_never_yields_a_result() -> None:
    seen: list = []
    with FakeClaude(reply([_tool()], "refusal")) as server:
        with pytest.raises(LlmRefusalError):
            for event in make_client(server).stream(ASK, tools=[ADD_TOOL]):
                seen.append(event)
    assert not any(isinstance(event, StreamDone) for event in seen)


# ------------------------------------------------------------------ fallbacks

_FALLBACK = {
    "type": "fallback",
    "from": {"model": "claude-sonnet-5-5"},
    "to": {"model": "claude-sonnet-5"},
    "trigger": {"type": "refusal", "category": "cyber"},
}


def test_mid_output_fallback_filters_blocks_before_the_boundary() -> None:
    blocks = [
        {"type": "thinking", "thinking": "舊思考", "signature": "OLD"},
        {"type": "redacted_thinking", "data": "OLD"},
        {"type": "text", "text": "前半。"},
        _tool("toolu_before"),
        {"type": "server_tool_use", "id": "srv_unpaired", "name": "web_search", "input": {"query": "x"}},
        {"type": "server_tool_use", "id": "srv_paired", "name": "web_search", "input": {"query": "y"}},
        {"type": "web_search_tool_result", "tool_use_id": "srv_paired", "content": []},
        {"type": "mystery_internal", "blob": "z"},
        _FALLBACK,
        {"type": "thinking", "thinking": "新思考", "signature": "NEW"},
        {"type": "text", "text": "後半。"},
        _tool("toolu_after"),
    ]
    result = _chat(reply(blocks, "tool_use"))
    assert result.content_blocks == [blocks[2], blocks[5], blocks[6], _FALLBACK, blocks[9], blocks[10], blocks[11]]
    assert [call.id for call in result.tool_calls] == ["toolu_after"]
    assert result.tool_calls[0].arguments == {"a": 1, "b": 2}
    assert result.content == "前半。後半。"
    assert result.raw_model == "claude-sonnet-5"


def test_several_fallbacks_filter_up_to_the_last_one() -> None:
    second = {"type": "fallback", "from": {"model": "claude-sonnet-5"}, "to": {"model": "claude-opus-4-8"}}
    blocks = [
        _FALLBACK,
        {"type": "thinking", "thinking": "中間", "signature": "MID"},
        _tool("toolu_mid"),
        second,
        {"type": "text", "text": "最後"},
    ]
    result = _chat(reply(blocks, "end_turn"))
    assert result.content_blocks == [_FALLBACK, second, blocks[4]]
    assert result.tool_calls == []
    assert result.raw_model == "claude-opus-4-8"


def test_fallback_replay_round_trip() -> None:
    blocks = [{"type": "thinking", "thinking": "t", "signature": "S"}, _FALLBACK, _tool("toolu_after")]
    with FakeClaude(reply(blocks, "tool_use"), text_reply()) as server:
        client = make_client(server)
        first = client.chat(ASK, tools=[ADD_TOOL])
        client.chat(ASK + [first.to_message(), tool_result_message("toolu_after", "3")], tools=[ADD_TOOL])
        replayed = server.requests[1]["body"]["messages"][1]["content"]
    assert replayed == [_FALLBACK, _tool("toolu_after")]


def test_refusal_after_fallback_still_raises() -> None:
    with pytest.raises(LlmRefusalError):
        _chat(reply([_FALLBACK], "refusal"))


# ---------------------------------------------------------------------- usage


def test_usage_includes_cache_counts() -> None:
    result = _chat(
        reply(
            [{"type": "text", "text": "x"}],
            start_usage={
                "input_tokens": 5,
                "cache_creation_input_tokens": 100,
                "cache_read_input_tokens": 1000,
                "output_tokens": 1,
            },
            end_usage={"output_tokens": 40},
        )
    )
    assert result.usage == Usage(1105, 40, 1145, cache_read_tokens=1000, cache_write_tokens=100)


def test_usage_from_message_delta_wins_and_nulls_are_ignored() -> None:
    result = _chat(
        reply(
            [{"type": "text", "text": "x"}],
            end_usage={
                "input_tokens": 12,
                "cache_creation_input_tokens": None,
                "cache_read_input_tokens": 3,
                "output_tokens": 9,
            },
        )
    )
    assert result.usage == Usage(15, 9, 24, cache_read_tokens=3, cache_write_tokens=0)


def test_usage_sums_all_attempts_after_a_fallback() -> None:
    iterations = [
        {"type": "message", "model": "claude-sonnet-5-5", "input_tokens": 100, "output_tokens": 20,
         "cache_creation_input_tokens": 1, "cache_read_input_tokens": 2},
        {"type": "fallback_message", "model": "claude-sonnet-5", "input_tokens": 120, "output_tokens": 30,
         "cache_creation_input_tokens": 3, "cache_read_input_tokens": 4},
    ]
    result = _chat(reply([_FALLBACK, {"type": "text", "text": "x"}], end_usage={"output_tokens": 30, "iterations": iterations}))
    assert result.usage == Usage(230, 50, 280, cache_read_tokens=6, cache_write_tokens=4)


def test_existing_usage_construction_still_works() -> None:
    assert Usage(3, 5, 8) == Usage.from_dict({"prompt_tokens": 3, "completion_tokens": 5})
    assert Usage(3, 5, 8).cache_read_tokens == 0


# ------------------------------------------------------------- broken streams


def test_missing_message_stop_is_a_broken_stream() -> None:
    events = message_events([{"type": "text", "text": "半途"}])[:-1]
    with pytest.raises(LlmConnectionError):
        _chat(sse(events))


def test_empty_body_is_a_broken_stream() -> None:
    with pytest.raises(LlmConnectionError):
        _chat(sse([]))


def test_message_stop_without_stop_reason_is_an_error() -> None:
    with pytest.raises(LlmResponseError):
        _chat(reply([{"type": "text", "text": "x"}], None))


def test_tool_use_stop_without_a_tool_call_is_an_error() -> None:
    with pytest.raises(LlmResponseError):
        _chat(reply([{"type": "text", "text": "x"}], "tool_use"))


def test_non_event_stream_reply_is_an_error() -> None:
    with pytest.raises(LlmResponseError):
        _chat(json_reply({"hello": "world"}))


@pytest.mark.parametrize(
    "events",
    [
        [("content_block_delta", {"type": "content_block_delta", "index": 3, "delta": {"type": "text_delta", "text": "x"}})],
        [("content_block_start", {"type": "content_block_start", "index": 0})],
        [("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "t", "name": "", "input": {}}})] + message_end("tool_use"),
        message_end("end_turn"),
    ],
)
def test_malformed_events_are_clean_errors(events: list) -> None:
    prefix = [] if events and events[0][0] == "message_delta" else [message_start()]
    with pytest.raises(LlmResponseError):
        _chat(sse(prefix + events))


def _raw_stream(body: bytes):
    def behavior(handler, fake) -> None:
        handler.send_response_only(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(body)

    return behavior


@pytest.mark.parametrize(
    "extra",
    [
        b"retry: 3000\n\n",
        b"retry: 3000\r\n\r\n",
        b"id: 7\n\n",
        b"data:\n\n",
        b": keep-alive\n\n",
        b"event: content_block_delta\n\n",
        b"event: future_event\nretry: 5\n\n",
    ],
)
def test_events_without_data_are_skipped(extra: bytes) -> None:
    events = message_events([{"type": "text", "text": "ok"}])
    body = b"".join(extra + encode_events([event]) for event in events)
    assert _chat(_raw_stream(body)).content == "ok"


def test_error_event_without_data_is_not_skipped() -> None:
    events = message_events([{"type": "text", "text": "ok"}])
    body = encode_events(events[:1]) + b"event: error\n\n" + encode_events(events[1:])
    with pytest.raises(LlmError):
        _chat(_raw_stream(body))


def test_garbage_event_data_is_a_clean_error() -> None:
    def behavior(handler, fake) -> None:
        handler.send_response_only(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(b"event: message_start\ndata: {oops\n\n")

    with pytest.raises(LlmResponseError):
        _chat(behavior)


def test_connection_dropped_mid_chunk() -> None:
    def behavior(handler, fake) -> None:
        handler.send_response_only(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(b"400\r\nevent: ping\n")

    with pytest.raises(LlmConnectionError):
        _chat(behavior)


@pytest.mark.parametrize(
    "error_type,expected",
    [
        ("overloaded_error", LlmServerError),
        ("api_error", LlmServerError),
        ("rate_limit_error", LlmRateLimitError),
        ("authentication_error", LlmAuthError),
        ("permission_error", LlmAuthError),
        ("invalid_request_error", LlmRequestError),
        ("request_too_large", LlmRequestError),
        ("timeout_error", LlmTimeoutError),
        ("novel_error", LlmServerError),
    ],
)
def test_in_stream_error_events(error_type: str, expected: type) -> None:
    events = [message_start()] + block_events(0, {"type": "text", "text": "部分", "_no_stop": True})
    events.append(("error", {"type": "error", "error": {"type": error_type, "message": "server says no"}}))
    with FakeClaude(sse(events)) as server:
        with pytest.raises(expected) as info:
            make_client(server, max_retries=2).chat(ASK)
        assert len(server.requests) == 1  # a started stream is not retried
    assert isinstance(info.value, LlmError)
    assert "server says no" in str(info.value)
