"""Stream semantics: abnormal replies, in-stream errors, interrupted streams, tool-call edge cases."""

from __future__ import annotations

import json
from typing import Any

import pytest

import shincad.llm.client as client_mod
from shincad.llm.client import LlmClient, _SSE_DONE
from shincad.llm.errors import (
    LlmAuthError,
    LlmConnectionError,
    LlmRateLimitError,
    LlmRequestError,
    LlmResponseError,
    LlmServerError,
)
from shincad.llm.types import ReasoningDelta, StreamDone, TextDelta, ToolCallDelta
from test_llm_stream import (  # noqa: F401  (fake is a pytest fixture)
    SECRET,
    FakeStreamServer,
    _StreamHandler,
    collect,
    done_event,
    event_json,
    fake,
    sse_lines,
    text_event,
)

MSG = [{"role": "user", "content": "hi"}]


def raw_reply(status: int, body: bytes, content_type: str | None = "application/json", headers: dict | None = None):
    def behavior(h: _StreamHandler) -> None:
        h.send_response(status)
        if content_type:
            h.send_header("Content-Type", content_type)
        for name, value in (headers or {}).items():
            h.send_header(name, value)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        if body:
            h.wfile.write(body)

    return behavior


def stream_all(fake: FakeStreamServer, **config: Any) -> list[Any]:
    return list(LlmClient(fake.config(**config)).stream(MSG))


def chat_completion_json(content: str = "你好", **extra: Any) -> bytes:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    message.update(extra)
    body = {
        "model": "m",
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
    }
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


# ------------------------------------------------------------- abnormal 2xx replies
def test_json_body_instead_of_stream_is_delivered_as_one_result(fake: FakeStreamServer) -> None:
    fake.respond(raw_reply(200, chat_completion_json("你好")))
    events = stream_all(fake)
    content, _, _, done = collect(events)
    assert content == "你好"
    assert done is not None and done.result.content == "你好"
    assert done.result.usage is not None and done.result.usage.total_tokens == 7
    assert [type(e) for e in events] == [TextDelta, StreamDone]


def test_json_body_with_tool_calls_is_delivered_with_deltas(fake: FakeStreamServer) -> None:
    calls = [{"id": "c1", "type": "function", "function": {"name": "add", "arguments": '{"a": 1}'}}]
    fake.respond(raw_reply(200, chat_completion_json("", tool_calls=calls)))
    events = stream_all(fake)
    _, _, deltas, done = collect(events)
    assert [d.name for d in deltas] == ["add"]
    assert done is not None and done.result.tool_calls[0].arguments == {"a": 1}


@pytest.mark.parametrize(
    ("body", "content_type", "match"),
    [
        (b"<html>proxy login</html>", "text/html", "不是事件串流"),
        (b"", "application/json", "不是事件串流"),
        (b'{"hello": "world"}', "application/json", "choices"),
    ],
    ids=["html", "empty-json", "json-not-chat-completion"],
)
def test_non_stream_bodies_raise_response_error(
    fake: FakeStreamServer, body: bytes, content_type: str, match: str
) -> None:
    fake.respond(raw_reply(200, body, content_type))
    with pytest.raises(LlmResponseError, match=match):
        stream_all(fake)


def test_json_error_body_with_status_200_is_converted(fake: FakeStreamServer) -> None:
    body = json.dumps({"error": {"message": "model overloaded", "code": 503}}).encode("utf-8")
    fake.respond(raw_reply(200, body))
    with pytest.raises(LlmServerError, match="model overloaded"):
        stream_all(fake)


def test_status_without_stream_body_raises(fake: FakeStreamServer) -> None:
    fake.respond(raw_reply(204, b"", None))
    with pytest.raises(LlmResponseError, match="HTTP 204"):
        stream_all(fake)
    assert len(fake.requests) == 1


def test_stream_302_with_location_is_request_error(fake: FakeStreamServer) -> None:
    fake.respond(raw_reply(302, b"", None, {"Location": "http://127.0.0.1:1/x"}))
    with pytest.raises(LlmRequestError, match="重新導向"):
        stream_all(fake)
    assert len(fake.requests) == 1


def test_empty_event_stream_raises(fake: FakeStreamServer) -> None:
    fake.respond(lambda h: h._chunk_out([]))
    with pytest.raises(LlmResponseError, match="沒有任何事件"):
        stream_all(fake)


def test_terminator_only_stream_raises(fake: FakeStreamServer) -> None:
    fake.respond(lambda h: h._chunk_out(sse_lines([done_event()])))
    with pytest.raises(LlmResponseError, match="沒有任何事件"):
        stream_all(fake)


# ------------------------------------------------------------------ in-stream errors
@pytest.mark.parametrize(
    ("code", "exc_type"),
    [(401, LlmAuthError), (429, LlmRateLimitError), (400, LlmRequestError), (500, LlmServerError), (None, LlmServerError)],
)
def test_error_event_maps_to_matching_exception(fake: FakeStreamServer, code: Any, exc_type: type) -> None:
    error: dict[str, Any] = {"message": "boom from server"}
    if code is not None:
        error["code"] = code
    chunks = sse_lines([text_event("partial"), event_json({"error": error})])
    fake.respond(lambda h: h._chunk_out(chunks))
    with pytest.raises(exc_type, match="boom from server"):
        stream_all(fake)
    assert len(fake.requests) == 1


def test_error_event_never_leaks_api_key(fake: FakeStreamServer) -> None:
    chunks = sse_lines([event_json({"error": {"message": f"bad credentials {SECRET}"}})])
    fake.respond(lambda h: h._chunk_out(chunks))
    with pytest.raises(LlmServerError) as info:
        stream_all(fake)
    assert SECRET not in str(info.value)
    assert SECRET not in repr(info.value)
    assert "***" in str(info.value)


def test_error_event_alongside_choices_is_not_an_error(fake: FakeStreamServer) -> None:
    payload = event_json(
        {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}], "error": None}
    )
    fake.respond(lambda h: h._chunk_out(sse_lines([payload, done_event()])))
    content, _, _, done = collect(stream_all(fake))
    assert content == "ok" and done is not None


# --------------------------------------------------------------- interrupted streams
def test_eof_without_terminator_or_finish_reason_is_an_interruption(fake: FakeStreamServer) -> None:
    fake.respond(lambda h: h._chunk_out(sse_lines([text_event("hello")])))
    with pytest.raises(LlmConnectionError, match="串流中斷"):
        stream_all(fake, max_retries=1)
    assert len(fake.requests) == 1  # data was already received: no retry


def test_eof_without_terminator_but_with_finish_reason_is_complete(fake: FakeStreamServer) -> None:
    payload = event_json({"choices": [{"delta": {"content": "hi"}, "finish_reason": "length"}]})
    fake.respond(lambda h: h._chunk_out(sse_lines([payload])))
    _, _, _, done = collect(stream_all(fake))
    assert done is not None
    assert done.result.content == "hi"
    assert done.result.finish_reason == "length"


def test_interruption_message_counts_reasoning_and_tool_arguments(fake: FakeStreamServer) -> None:
    reasoning = event_json({"choices": [{"delta": {"reasoning_content": "想想"}, "finish_reason": None}]})
    call = event_json(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "id": "c", "function": {"name": "f", "arguments": "{}"}}
                        ]
                    },
                    "finish_reason": None,
                }
            ]
        }
    )

    def drop(h: _StreamHandler) -> None:
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("Transfer-Encoding", "chunked")
        h.end_headers()
        for line in sse_lines([reasoning, call]):
            h.write_chunk(line)
        h.close_connection = True
        h.connection.close()

    fake.respond(drop)
    with pytest.raises(LlmConnectionError, match="已收到 4 字"):
        stream_all(fake)


# -------------------------------------------------------------------- event contents
def test_usage_in_same_event_as_choices_is_kept(fake: FakeStreamServer) -> None:
    payload = event_json(
        {
            "choices": [{"delta": {"content": "x"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
        }
    )
    fake.respond(lambda h: h._chunk_out(sse_lines([payload, done_event()])))
    _, _, _, done = collect(stream_all(fake))
    assert done is not None and done.result.usage is not None
    assert done.result.usage.total_tokens == 3


def _call_fragment(call_id: str | None, name: str | None, args: str, index: int | None = None) -> bytes:
    call: dict[str, Any] = {"function": {"arguments": args}}
    if name is not None:
        call["function"]["name"] = name
    if call_id is not None:
        call["id"] = call_id
    if index is not None:
        call["index"] = index
    return event_json({"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": None}]})


def _finish(reason: str) -> bytes:
    return event_json({"choices": [{"delta": {}, "finish_reason": reason}]})


def test_tool_calls_without_index_use_id_to_split_and_continue(fake: FakeStreamServer) -> None:
    payloads = [
        _call_fragment("a", "add", '{"x"'),
        _call_fragment(None, None, ": 1}"),
        _call_fragment("b", "sub", '{"y": 2}'),
        _finish("tool_calls"),
        done_event(),
    ]
    fake.respond(lambda h: h._chunk_out(sse_lines(payloads, eol=b"\n\n")))
    _, _, _, done = collect(stream_all(fake))
    assert done is not None
    calls = done.result.tool_calls
    assert [(c.id, c.name) for c in calls] == [("a", "add"), ("b", "sub")]
    assert calls[0].arguments == {"x": 1}
    assert calls[1].arguments == {"y": 2}


def test_tool_calls_finish_reason_without_any_call_is_an_error(fake: FakeStreamServer) -> None:
    fake.respond(lambda h: h._chunk_out(sse_lines([_finish("tool_calls"), done_event()])))
    with pytest.raises(LlmResponseError, match="tool call"):
        stream_all(fake)


def test_streamed_tool_call_with_empty_name_is_rejected(fake: FakeStreamServer) -> None:
    payloads = [_call_fragment("a", "", "{}", index=0), _finish("tool_calls"), done_event()]
    fake.respond(lambda h: h._chunk_out(sse_lines(payloads)))
    with pytest.raises(LlmResponseError, match="缺少 name"):
        stream_all(fake)


def test_duplicate_tool_call_ids_get_suffixes_in_stream(fake: FakeStreamServer) -> None:
    payloads = [
        _call_fragment("dup", "f", "{}", index=0),
        _call_fragment("dup", "g", "{}", index=1),
        _call_fragment("dup", "h", "{}", index=2),
        _finish("tool_calls"),
        done_event(),
    ]
    fake.respond(lambda h: h._chunk_out(sse_lines(payloads)))
    _, _, _, done = collect(stream_all(fake))
    assert done is not None
    assert [c.id for c in done.result.tool_calls] == ["dup", "dup-2", "dup-3"]


def test_duplicate_tool_call_ids_get_suffixes_in_non_stream_parse() -> None:
    data = json.loads(
        chat_completion_json(
            "",
            tool_calls=[
                {"id": "same", "type": "function", "function": {"name": "f", "arguments": "{}"}},
                {"id": "same", "type": "function", "function": {"name": "g", "arguments": "{}"}},
            ],
        )
    )
    result = client_mod._parse_chat_response(data)
    assert [c.id for c in result.tool_calls] == ["same", "same-2"]


def test_streamed_tool_call_with_missing_arguments_defaults_to_empty_object(fake: FakeStreamServer) -> None:
    call = event_json(
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "z", "function": {"name": "noargs"}}]}, "finish_reason": None}]}
    )
    fake.respond(lambda h: h._chunk_out(sse_lines([call, _finish("tool_calls"), done_event()])))
    _, _, _, done = collect(stream_all(fake))
    assert done is not None
    assert done.result.tool_calls[0].arguments == {}


# ------------------------------------------------------------------ SSE line handling
def test_utf8_bom_at_stream_start_is_skipped(fake: FakeStreamServer) -> None:
    lines = sse_lines([text_event("first"), text_event("second"), done_event()])
    first = b"\xef\xbb\xbf" + lines[0]
    fake.respond(lambda h: h._chunk_out([first] + lines[1:]))
    content, _, _, done = collect(stream_all(fake))
    assert content == "firstsecond"
    assert done is not None


def test_oversized_single_line_is_rejected(fake: FakeStreamServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_mod, "_MAX_SSE_LINE_BYTES", 2048)
    fake.respond(lambda h: h._chunk_out([b"data: " + b"x" * 10_000]))
    with pytest.raises(LlmResponseError, match="過長"):
        stream_all(fake)


def test_long_line_split_across_many_chunks_is_still_parsed(fake: FakeStreamServer) -> None:
    payload = text_event("a" * 20_000)
    raw = b"data: " + payload + b"\n"
    pieces = [raw[i : i + 1000] for i in range(0, len(raw), 1000)]
    fake.respond(lambda h: h._chunk_out(pieces + [b"data: " + done_event() + b"\n"]))
    content, _, _, done = collect(stream_all(fake))
    assert content == "a" * 20_000
    assert done is not None


def test_reasoning_and_content_stay_separate_in_final_result(fake: FakeStreamServer) -> None:
    reasoning = event_json({"choices": [{"delta": {"reasoning_content": "思"}, "finish_reason": None}]})
    fake.respond(lambda h: h._chunk_out(sse_lines([reasoning, text_event("答"), _finish("stop"), done_event()])))
    events = stream_all(fake)
    assert [type(e) for e in events] == [ReasoningDelta, TextDelta, StreamDone]
    done = events[-1]
    assert done.result.reasoning == "思"
    assert done.result.content == "答"


def test_last_finish_reason_wins(fake: FakeStreamServer) -> None:
    first = event_json({"choices": [{"delta": {"content": "a"}, "finish_reason": "length"}]})
    fake.respond(lambda h: h._chunk_out(sse_lines([first, _finish("stop"), done_event()])))
    _, _, _, done = collect(stream_all(fake))
    assert done is not None and done.result.finish_reason == "stop"
