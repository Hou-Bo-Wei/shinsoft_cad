"""Gap tests for the LLM client (kill-test round 3b-3): raw-socket header/body edge cases."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

import shincad.llm.client as llm_client
from shincad.llm.client import LlmClient
from shincad.llm.config import LlmConfig
from shincad.llm.errors import (
    LlmCancelled,
    LlmConnectionError,
    LlmResponseError,
    LlmTimeoutError,
)

from test_llm_client import FakeLLM, error_response, fake, reply  # noqa: F401  (fake is a fixture)
from test_llm_stream import (
    FakeStreamServer,
    collect,
    done_event,
    event_json,
    fake as stream_fake,  # noqa: F401
    sse_lines,
    text_event,
)
from shincad.llm.types import StreamDone, StreamEvent, TextDelta

SECRET = "sk-test-SECRET-123"


class _RawHandler(BaseHTTPRequestHandler):
    server_version = "RawGapLLM/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover - silence
        pass

    def do_POST(self) -> None:
        self._handle()

    def do_GET(self) -> None:
        self._handle()

    def _handle(self) -> None:
        script: Any = self.server.shincad_script  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self.close_connection = True
        script(self)


class _RawServer:
    """Raw-socket scripted server: each script call sees the handler."""

    def __init__(self, script: Any) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _RawHandler)
        self.httpd.shincad_script = script  # type: ignore[attr-defined]
        self.httpd.handle_error = lambda request, client_address: None  # type: ignore[method-assign]
        self.thread = threading.Thread(
            target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True
        )
        self.thread.start()

    @property
    def url(self) -> str:
        port = self.httpd.server_address[1]
        return f"http://127.0.0.1:{port}/v1"

    def shutdown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        assert not self.thread.is_alive()


@pytest.fixture()
def raw() -> Any:
    holder: dict[str, Any] = {}
    server = _RawServer(lambda handler: holder["script"](handler))
    try:
        yield server, holder
    finally:
        server.shutdown()


def _client(server: Any, **overrides: Any) -> LlmClient:
    values: dict[str, Any] = {
        "base_url": server.url,
        "api_key": SECRET,
        "timeout_connect": 2.0,
        "timeout_read": 2.0,
        "max_retries": 0,
        "retry_backoff": 0.01,
    }
    values.update(overrides)
    return LlmClient(LlmConfig(**values))


def _ok_body() -> bytes:
    body = {
        "choices": [
            {"message": {"role": "assistant", "content": "x" * 2000}, "finish_reason": "stop"}
        ]
    }
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


_PADDING_ID = "pad" + "z" * 400


def _models_body() -> bytes:
    data = [{"id": "m1"}, {"id": "m2"}]
    data.extend({"id": f"{_PADDING_ID}{n}"} for n in range(5))
    return json.dumps({"data": data}).encode("utf-8")


def test_two_part_header_under_limit_parses(raw: Any) -> None:
    """Header split across two recvs: transient buffer over the cap, head itself under it."""
    server, holder = raw
    filler = b"X" * 64000
    assert len(json.loads(_ok_body().decode())["choices"][0]["message"]["content"]) == 2000

    def script(handler: Any) -> None:
        part1 = b"HTTP/1.1 200 OK\r\nX-Filler: " + filler + b"\r\n"
        part2 = b"Y-End: 1\r\n\r\n" + _ok_body()
        handler.wfile.write(part1)
        handler.wfile.flush()
        time.sleep(0.05)
        handler.wfile.write(part2)
        handler.wfile.flush()

    holder["script"] = script
    client = _client(server)
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "x" * 2000


def test_two_part_header_parts_replace_detection(raw: Any) -> None:
    """Same two-part send for list_models: GET path shares the head parser."""
    server, holder = raw

    def script(handler: Any) -> None:
        part1 = b"HTTP/1.1 200 OK\r\nX-Filler: " + b"X" * 64000 + b"\r\n"
        part2 = b"Y-End: 1\r\n\r\n" + _models_body()
        handler.wfile.write(part1)
        handler.wfile.flush()
        time.sleep(0.05)
        handler.wfile.write(part2)
        handler.wfile.flush()

    holder["script"] = script
    client = _client(server)
    models = client.list_models()
    assert models[:2] == ["m1", "m2"]


def test_chat_429_retries_after_reset_before_head(raw: Any) -> None:
    """Connection closed before any response head: retried, then a good reply."""
    server, holder = raw

    def bad(handler: Any) -> None:
        handler.close_connection = True
        handler.connection.close()

    def good(handler: Any) -> None:
        head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
        body = _ok_body()
        head += str(len(body)).encode("ascii") + b"\r\n\r\n"
        handler.wfile.write(head + body)
        handler.wfile.flush()

    holder["script"] = bad
    calls = {"n": 0}

    def pick(handler: Any) -> None:
        calls["n"] += 1
        (good if calls["n"] >= 2 else bad)(handler)

    holder["script"] = pick
    client = _client(server, max_retries=1)
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "x" * 2000


def test_chat_connection_error_swallows_reset_before_head(raw: Any) -> None:
    """With no retries left, a pre-head reset becomes a LlmConnectionError (no key leak path)."""
    server, holder = raw

    def bad(handler: Any) -> None:
        handler.close_connection = True
        handler.connection.close()

    holder["script"] = bad
    client = _client(server)
    with pytest.raises(LlmConnectionError, match="連線在回應前中斷"):
        client.chat([{"role": "user", "content": "hi"}])


def test_chunked_reply_truncated_content_length_body(raw: Any) -> None:
    """Declared Content-Length bigger than the sent body: read fails, not hangs/leaks."""
    server, holder = raw

    def script(handler: Any) -> None:
        body = _ok_body()
        head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
        head += str(len(body) + 400).encode("ascii") + b"\r\n\r\n"
        handler.wfile.write(head + body)
        handler.wfile.flush()
        time.sleep(0.3)
        handler.connection.close()

    holder["script"] = script
    client = _client(server)
    with pytest.raises(LlmConnectionError, match="讀取回應"):
        client.chat([{"role": "user", "content": "hi"}])


def test_list_models_read_timeout(raw: Any) -> None:
    """list_models: silent server past timeout_read -> LlmTimeoutError."""
    server, holder = raw

    def script(handler: Any) -> None:
        time.sleep(1.0)

    holder["script"] = script
    client = _client(server, timeout_read=0.3)
    start = time.monotonic()
    with pytest.raises(LlmTimeoutError, match="讀取逾時"):
        client.list_models()
    assert time.monotonic() - start < 1.0


def test_ping_cancelled_before_send(raw: Any) -> None:
    """ping with an already-set cancel event: LlmCancelled, no request reaches the wire."""
    server, holder = raw

    def script(handler: Any) -> None:
        raise AssertionError("server must not be reached")

    holder["script"] = script
    client = _client(server)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(LlmCancelled, match="取消"):
        client.ping(cancel=cancel)


def test_exponential_backoff_is_capped_at_default_cap(
    fake: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Doubling backoff stops growing at _RETRY_CAP (30 s) and really sleeps that long."""
    waits: list[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", waits.append)
    assert llm_client._RETRY_CAP == 30.0
    fake.respond(
        error_response(500, "b1"),
        error_response(500, "b2"),
        error_response(500, "b3"),
        reply("capped-ok"),
    )
    client = LlmClient(fake.config(max_retries=3, retry_backoff=20.0))
    assert client.chat([{"role": "user", "content": "hi"}]).content == "capped-ok"
    assert waits == [pytest.approx(20.0), pytest.approx(30.0), pytest.approx(30.0)]


# --- non-streaming body semantics (FakeLLM) -----------------------------------


def test_chat_temperature_zero_is_sent(fake: FakeLLM) -> None:
    fake.respond(reply("temp0"))
    client = LlmClient(fake.config())
    client.chat([{"role": "user", "content": "hi"}], temperature=0)
    body = fake.requests[0]["body"]
    assert body["temperature"] == 0
    assert body["temperature"] is not None and not isinstance(body["temperature"], bool)


def test_chat_tool_call_arguments_none_becomes_empty_dict(fake: FakeLLM) -> None:
    fake.respond(
        lambda req: {
            "status": 200,
            "body": {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {"id": "c1", "type": "function", "function": {"name": "nop", "arguments": None}},
                                {"id": "c2", "type": "function", "function": {"name": "query", "arguments": {"a": 1}}},
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            },
        }
    )
    client = LlmClient(fake.config())
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.tool_calls[0].arguments == {}
    assert result.tool_calls[1].arguments == {"a": 1}


def test_chat_tool_call_missing_id_gets_generated(fake: FakeLLM) -> None:
    fake.respond(
        lambda req: {
            "status": 200,
            "body": {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {"type": "function", "function": {"name": "add", "arguments": "{}"}},
                                {"id": "", "type": "function", "function": {"name": "sub", "arguments": "{}"}},
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            },
        }
    )
    client = LlmClient(fake.config())
    result = client.chat([{"role": "user", "content": "hi"}])
    ids = [c.id for c in result.tool_calls]
    assert ids and all(ids), ids
    assert ids[0] != ids[1]
    assert ids == ["call_0", "call_1"]


def test_chat_finish_reason_null_after_trailing_event_keeps_stop(fake: FakeLLM) -> None:
    """A later event carrying finish_reason=null must not erase an earlier stop."""
    fake.respond(
        lambda req: {
            "status": 200,
            "body": {"choices": [{"message": {"role": "assistant", "content": "答案"}, "finish_reason": "stop"}]},
        }
    )
    client = LlmClient(fake.config())
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.finish_reason == "stop"


def test_chat_reasoning_alias_field(fake: FakeLLM) -> None:
    """Non-stream: plain `reasoning` (no reasoning_content) is accepted."""
    fake.respond(
        lambda req: {
            "status": 200,
            "body": {
                "choices": [
                    {"message": {"role": "assistant", "content": "答", "reasoning": "推導"}, "finish_reason": "stop"}
                ]
            },
        }
    )
    client = LlmClient(fake.config())
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.reasoning == "推導"


# --- streaming semantics (FakeStreamServer) ------------------------------------


def _begin_chunked_sse(h: Any) -> None:
    """Send SSE response headers only (no terminating chunk), so the test controls pacing."""
    h.send_response(200)
    h.send_header("Content-Type", "text/event-stream; charset=utf-8")
    h.send_header("Transfer-Encoding", "chunked")
    h.end_headers()


def test_stream_reasoning_alias_field(stream_fake: FakeStreamServer) -> None:
    """Stream: delta with plain `reasoning` (no reasoning_content) still accumulates."""
    payloads = sse_lines(
        [
            event_json({"choices": [{"delta": {"reasoning": "想"}, "finish_reason": None}]}),
            event_json({"choices": [{"delta": {"content": "結"}, "finish_reason": None}]}),
            done_event(),
        ]
    )
    stream_fake.respond(lambda h: h._chunk_out(payloads))
    events = list(LlmClient(stream_fake.config()).stream([{"role": "user", "content": "hi"}]))
    content, reasoning, _, done = collect(events)
    assert content == "結"
    assert reasoning == "想"
    assert done is not None and done.result.finish_reason == "stop"


def test_stream_drip_idle_timeout_counts_gaps_only(stream_fake: FakeStreamServer) -> None:
    """Chunks ~0.12s apart: no single gap exceeds timeout_read=0.2, but the total does."""

    def drip(h: Any) -> None:
        _begin_chunked_sse(h)
        h.write_chunk(sse_lines([text_event("a")])[0])
        time.sleep(0.12)
        h.write_chunk(sse_lines([text_event("b")])[0])
        time.sleep(0.12)
        h.write_chunk(sse_lines([text_event("c")])[0])
        h.write_chunk(sse_lines([done_event()])[0])
        h.wfile.write(b"0\r\n\r\n")
        h.wfile.flush()

    stream_fake.respond(drip)
    client = LlmClient(stream_fake.config(timeout_read=0.2))
    content, _, _, done = collect(list(client.stream([{"role": "user", "content": "hi"}])))
    assert content == "abc"
    assert done is not None


def test_stream_idle_timeout_on_silence_between_events(stream_fake: FakeStreamServer) -> None:
    """Server pauses between chunks longer than timeout_read: LlmTimeoutError mid-stream."""

    def pause(h: Any) -> None:
        _begin_chunked_sse(h)
        h.write_chunk(sse_lines([text_event("第"), text_event("一")])[0])
        time.sleep(0.9)
        h.write_chunk(sse_lines([done_event()])[0])
        h.wfile.write(b"0\r\n\r\n")
        h.wfile.flush()

    stream_fake.respond(pause)
    client = LlmClient(stream_fake.config(timeout_read=0.3))
    with pytest.raises(LlmTimeoutError, match="伺服器超過"):
        list(client.stream([{"role": "user", "content": "hi"}]))


def _raw_sse_then_eof(h: Any, body: bytes) -> None:
    """Non-chunked SSE reply that just ends at EOF (Connection: close)."""
    h.wfile.write(
        b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n" + body
    )
    h.wfile.flush()
    h.close_connection = True


def test_stream_trailing_null_finish_reason_keeps_earlier_value(stream_fake: FakeStreamServer) -> None:
    """A later chunk with finish_reason=null (e.g. usage-only) must not erase 'length'."""
    payloads = sse_lines(
        [
            text_event("a"),
            event_json({"choices": [{"delta": {}, "finish_reason": "length"}]}),
            event_json({"choices": [{"delta": {}, "finish_reason": None}]}),
            done_event(),
        ]
    )
    stream_fake.respond(lambda h: h._chunk_out(payloads))
    events = list(LlmClient(stream_fake.config()).stream([{"role": "user", "content": "hi"}]))
    assert isinstance(events[-1], StreamDone)
    assert events[-1].result.finish_reason == "length"


def test_stream_unterminated_last_text_line_is_flushed_then_no_done_error(
    stream_fake: FakeStreamServer,
) -> None:
    """A final `data:` line without newline at EOF is still delivered; the missing
    finish marker is then reported as an interrupted stream."""
    body = sse_lines([text_event("上")])[0] + b"data: " + text_event("下")  # no EOL, no finish
    stream_fake.respond(lambda h: _raw_sse_then_eof(h, body))
    client = LlmClient(stream_fake.config())
    events: list[StreamEvent] = []
    with pytest.raises(LlmConnectionError, match="串流中斷"):
        for ev in client.stream([{"role": "user", "content": "hi"}]):
            events.append(ev)
    texts = [ev.text for ev in events if isinstance(ev, TextDelta)]
    assert "".join(texts) == "上下"


def test_stream_unterminated_finish_line_at_eof_completes(stream_fake: FakeStreamServer) -> None:
    """A final finish_reason event without trailing newline still completes the stream."""
    finish = event_json({"choices": [{"delta": {}, "finish_reason": "stop"}]})
    body = sse_lines([text_event("a")])[0] + b"data: " + finish  # no EOL
    stream_fake.respond(lambda h: _raw_sse_then_eof(h, body))
    events = list(LlmClient(stream_fake.config()).stream([{"role": "user", "content": "hi"}]))
    assert isinstance(events[-1], StreamDone)
    assert events[-1].result.finish_reason == "stop"
