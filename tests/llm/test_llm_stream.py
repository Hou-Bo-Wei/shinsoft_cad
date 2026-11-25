"""Streaming client tests: SSE framing, deltas, tool-call merge, errors, cancel."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

import pytest

from shincad.llm.client import LlmClient, _SSE_DONE
from shincad.llm.errors import (
    LlmCancelled,
    LlmConnectionError,
    LlmRateLimitError,
    LlmResponseError,
    LlmServerError,
    LlmTimeoutError,
)
from shincad.llm.types import StreamDone, StreamEvent, TextDelta, ToolCallDelta, ReasoningDelta

SECRET = "sk-test-SECRET-123"
K1 = "sk-ZQXV-9981-secret-KEY"


class _StreamHandler(BaseHTTPRequestHandler):
    server_version = "FakeLLM/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover - silence
        pass

    def do_POST(self) -> None:
        fake: FakeStreamServer = self.server.shincad_fake  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        req: dict[str, Any] = {
            "path": self.path,
            "headers": dict(self.headers.items()),
            "body": json.loads(raw.decode("utf-8")) if raw else None,
        }
        self.shincad_req = req
        with fake._lock:
            fake.requests.append(req)
            behavior = fake._next_behavior_locked()
        behavior(self)

    def _chunk_out(self, chunks: list[bytes]) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for piece in chunks:
            self.write_chunk(piece)
            time.sleep(0.05)
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def write_chunk(self, piece: bytes) -> None:
        self.wfile.write(f"{len(piece):x}\r\n".encode("ascii") + piece + b"\r\n")
        self.wfile.flush()


class FakeStreamServer:
    """Programmable SSE server; behaviors receive the handler and write raw bytes."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.behaviors: list[Callable[[_StreamHandler], None]] = []
        self._lock = threading.Lock()
        self._index = 0
        self.write_failed = threading.Event()
        self.abort_connections = threading.Event()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _StreamHandler)
        self.httpd.shincad_fake = self  # type: ignore[attr-defined]
        self.httpd.handle_error = lambda request, client_address: self.write_failed.set()  # type: ignore[method-assign]
        self.thread = threading.Thread(target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        port = self.httpd.server_address[1]
        return f"http://127.0.0.1:{port}/v1"

    def _next_behavior_locked(self) -> Callable[[_StreamHandler], None]:
        index = self._index
        self._index += 1
        if not self.behaviors:
            raise AssertionError(f"unexpected request #{index + 1}")

        def default_and_clamp(handler: _StreamHandler) -> None:
            clamped = min(index, len(self.behaviors) - 1)
            self.behaviors[clamped](handler)

        return default_and_clamp

    def respond(self, *behaviors: Callable[[_StreamHandler], None]) -> None:
        self.behaviors = list(behaviors)

    def config(self, **overrides: Any):
        from shincad.llm.config import LlmConfig

        values: dict[str, Any] = {
            "base_url": self.url,
            "api_key": SECRET,
            "timeout_connect": 2.0,
            "timeout_read": 2.0,
            "max_retries": 0,
            "retry_backoff": 0.01,
        }
        values.update(overrides)
        return LlmConfig(**values)


def sse_lines(payloads: list[bytes], eol: bytes = b"\n") -> list[bytes]:
    return [b"data: " + p + eol for p in payloads]


def event_json(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def text_event(text: str) -> bytes:
    return event_json({"choices": [{"delta": {"content": text}, "finish_reason": None}]})


def done_event() -> bytes:
    return _SSE_DONE.encode("utf-8")


@pytest.fixture()
def fake() -> Any:
    server = FakeStreamServer()
    try:
        yield server
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.thread.join(timeout=5)
        assert not server.thread.is_alive()


def collect(events: list[StreamEvent]) -> tuple[str, str, list[Any], StreamDone | None]:
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_deltas: list[Any] = []
    done: StreamDone | None = None
    for event in events:
        if isinstance(event, TextDelta):
            content_parts.append(event.text)
        elif isinstance(event, ReasoningDelta):
            reasoning_parts.append(event.text)
        elif isinstance(event, ToolCallDelta):
            tool_deltas.append(event)
        elif isinstance(event, StreamDone):
            done = event
    return "".join(content_parts), "".join(reasoning_parts), tool_deltas, done


def test_stream_text_char_by_char(fake: FakeStreamServer) -> None:
    text = "HI!"
    chunks = sse_lines([text_event("H"), text_event("I"), text_event("!"), done_event()])
    fake.respond(lambda h: h._chunk_out(chunks + [b"\n"]))
    result_content = "".join(
        ev.text for ev in LlmClient(fake.config()).stream([{"role": "user", "content": "hi"}]) if isinstance(ev, TextDelta)
    )
    assert result_content == text
    req = fake.requests[0]
    assert req["body"]["stream"] is True
    assert req["body"]["stream_options"] == {"include_usage": True}
    assert req["headers"]["Accept"] == "text/event-stream"


def test_stream_reasoning_interleaved(fake: FakeStreamServer) -> None:
    payloads = [
        text_event("a"),
        event_json({"choices": [{"delta": {"reasoning_content": "想"}, "finish_reason": None}]}),
        text_event("b"),
        event_json({"choices": [{"delta": {"reasoning_content": "完"}, "finish_reason": None}]}),
        done_event(),
    ]
    fake.respond(lambda h: h._chunk_out(sse_lines(payloads)))
    events = list(LlmClient(fake.config()).stream([{"role": "user", "content": "hi"}]))
    content, reasoning, _, done = collect(events)
    assert content == "ab"
    assert reasoning == "想完"
    assert done is not None


def tool_call_event(call_index: int, call_id: str, name: str | None, args: str) -> bytes:
    function: dict[str, Any] = {"arguments": args}
    if name is not None:
        function["name"] = name
    return event_json(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": call_index, "id": call_id, "type": "function", "function": function}
                        ]
                    },
                    "finish_reason": None,
                }
            ]
        }
    )


def test_stream_tool_calls_merge_by_index(fake: FakeStreamServer) -> None:
    payloads = [
        tool_call_event(0, "call-a", "add", ""),
        tool_call_event(1, "call-b", "sub", ""),
        tool_call_event(0, "call-a", None, '{"a"'),
        tool_call_event(1, "call-b", None, '{"x"'),
        tool_call_event(0, "call-a", None, ": 1, "),
        tool_call_event(1, "call-b", None, ": 9}"),
        tool_call_event(0, "call-a", None, '"b": 2}'),
        event_json({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
        event_json({"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12}}),
        done_event(),
    ]
    fake.respond(lambda h: h._chunk_out(sse_lines(payloads, eol=b"\n\n")))
    events = list(LlmClient(fake.config()).stream([{"role": "user", "content": "hi"}]))
    _, _, deltas, done = collect(events)
    by_index: dict[int, list[Any]] = {}
    for delta in deltas:
        by_index.setdefault(delta.index, []).append(delta)
    assert sorted(by_index) == [0, 1]
    assert all(d.name == "add" and d.id == "call-a" for d in by_index[0])
    assert all(d.name == "sub" and d.id == "call-b" for d in by_index[1])
    assert "".join(d.arguments_fragment for d in by_index[0]) == '{"a": 1, "b": 2}'
    assert "".join(d.arguments_fragment for d in by_index[1]) == '{"x": 9}'
    assert done is not None
    calls = done.result.tool_calls
    assert [c.id for c in calls] == ["call-a", "call-b"]
    assert [c.name for c in calls] == ["add", "sub"]
    assert calls[0].arguments == {"a": 1, "b": 2}
    assert calls[1].arguments == {"x": 9}
    assert done.result.finish_reason == "tool_calls"
    assert done.result.usage is not None
    assert done.result.usage.total_tokens == 12


def test_stream_crlf_and_no_space_after_data(fake: FakeStreamServer) -> None:
    payloads = [text_event("x"), done_event()]
    chunks: list[bytes] = []
    for line in sse_lines(payloads, eol=b"\r\n"):
        chunks.append(line)
    fake.respond(lambda h: h._chunk_out(chunks + [b"\r\n"]))
    events = list(LlmClient(fake.config()).stream([{"role": "user", "content": "hi"}]))
    content, _, _, done = collect(events)
    assert content == "x"
    assert done is not None


def test_stream_comment_blank_and_chinese_split(fake: FakeStreamServer) -> None:
    event_bytes = text_event("中文字")
    first_half = b"data: " + event_bytes[:5]
    second_half = event_bytes[5:] + b"\n"
    chunks = [
        b": comment line\n",
        b"\n",
        first_half,
        second_half,
        b"data: " + _SSE_DONE.encode("utf-8") + b"\n",
    ]
    fake.respond(lambda h: h._chunk_out(chunks))
    events = list(LlmClient(fake.config()).stream([{"role": "user", "content": "hi"}]))
    content, _, _, done = collect(events)
    assert content == "中文字"
    assert done is not None


def test_stream_bad_event_json_raises(fake: FakeStreamServer) -> None:
    chunks = sse_lines([b"{not json", done_event()])
    fake.respond(lambda h: h._chunk_out(chunks))
    client = LlmClient(fake.config())
    with pytest.raises(LlmResponseError, match="不是合法的 JSON"):
        list(client.stream([{"role": "user", "content": "hi"}]))


def test_stream_bad_json_line_hides_key_before_truncation(
    fake: FakeStreamServer,
) -> None:
    line = (b"r" * 90) + K1.encode("utf-8") + b"MARKER"
    fake.respond(
        lambda h: h._chunk_out(sse_lines([line, done_event()]))
    )
    client = LlmClient(fake.config(api_key=K1))
    with pytest.raises(LlmResponseError, match="不是合法的 JSON") as excinfo:
        list(client.stream([{"role": "user", "content": "hi"}]))
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "MARKER" in message
    assert "***" in message
    assert K1 not in message
    assert "sk-ZQXV-99" not in message
    assert excinfo.value.__context__ is None


def test_stream_error_event_masks_key_in_message(fake: FakeStreamServer) -> None:
    payload = event_json({"error": {"message": f"denied with Bearer {SECRET}"}})
    fake.respond(
        lambda h: h._chunk_out(sse_lines([payload, done_event()]))
    )
    client = LlmClient(fake.config())
    with pytest.raises(LlmServerError, match="在串流中回報錯誤") as excinfo:
        list(client.stream([{"role": "user", "content": "hi"}]))
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "Bearer ***" in message
    assert SECRET not in message
    assert SECRET not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_stream_invalid_utf8_raises_without_leaking_secret(
    fake: FakeStreamServer,
) -> None:
    payload = b"data: " + SECRET.encode("ascii") + b"\xff\xfe" + b"\n"
    fake.respond(lambda h: h._chunk_out([payload, b"\n"]))
    client = LlmClient(fake.config())
    with pytest.raises(LlmResponseError, match="有效的 UTF-8") as excinfo:
        list(client.stream([{"role": "user", "content": "hi"}]))
    assert SECRET not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_stream_429_retries_with_retry_after(fake: FakeStreamServer) -> None:
    def retryable(h: _StreamHandler) -> None:
        h.send_response(429)
        h.send_header("Retry-After", "0")
        h.send_header("Content-Type", "application/json")
        body = json.dumps({"error": {"message": "slow"}}).encode("utf-8")
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    chunks = sse_lines([text_event("ok"), done_event()])
    fake.respond(retryable, lambda h: h._chunk_out(chunks))
    client = LlmClient(fake.config(max_retries=1, retry_backoff=0.01))
    content = "".join(ev.text for ev in client.stream([{"role": "user", "content": "hi"}]) if isinstance(ev, TextDelta))
    assert content == "ok"
    assert len(fake.requests) == 2


def test_stream_500_exhausted_raises_server_error(fake: FakeStreamServer) -> None:
    def server_fail(h: _StreamHandler) -> None:
        h.send_response(500)
        h.send_header("Content-Type", "application/json")
        body = json.dumps({"error": {"message": "down"}}).encode("utf-8")
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    fake.respond(server_fail)
    client = LlmClient(fake.config(max_retries=1, retry_backoff=0.01))
    with pytest.raises(LlmServerError, match="down"):
        list(client.stream([{"role": "user", "content": "hi"}]))
    assert len(fake.requests) == 2


def test_stream_429_exhausted(fake: FakeStreamServer) -> None:
    def rate(h: _StreamHandler) -> None:
        h.send_response(429)
        h.send_header("Content-Type", "application/json")
        body = json.dumps({"error": {"message": "no"}}).encode("utf-8")
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    fake.respond(rate)
    client = LlmClient(fake.config(max_retries=1, retry_backoff=0.01))
    with pytest.raises(LlmRateLimitError, match="限流"):
        list(client.stream([{"role": "user", "content": "hi"}]))
    assert len(fake.requests) == 2


def test_stream_mid_stream_drop_raises_and_no_retry(fake: FakeStreamServer) -> None:
    def drop(h: _StreamHandler) -> None:
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("Transfer-Encoding", "chunked")
        h.end_headers()
        h.write_chunk(sse_lines([text_event("只有")])[0])
        h.close_connection = True
        h.connection.close()

    fake.respond(drop)
    client = LlmClient(fake.config(max_retries=1, retry_backoff=0.01))
    received = []
    with pytest.raises(LlmConnectionError, match="串流中斷"):
        for ev in client.stream([{"role": "user", "content": "hi"}]):
            received.append(ev)
    assert len(received) >= 1
    assert len(fake.requests) == 1


def test_stream_cancel_during_loop(fake: FakeStreamServer) -> None:
    def endless(h: _StreamHandler) -> None:
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("Transfer-Encoding", "chunked")
        h.end_headers()
        try:
            while True:
                if fake.abort_connections.is_set():
                    break
                h.write_chunk(sse_lines([text_event("t")])[0])
                time.sleep(0.2)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            fake.write_failed.set()

    cancel = threading.Event()
    fake.respond(endless)
    timer = threading.Timer(0.5, cancel.set)
    timer.start()
    client = LlmClient(fake.config())
    start = time.monotonic()
    try:
        with pytest.raises(LlmCancelled, match="取消"):
            for _ in client.stream([{"role": "user", "content": "hi"}], cancel=cancel):
                pass
        elapsed = time.monotonic() - start
        assert elapsed < 1.0
    finally:
        timer.join()
    assert fake.write_failed.wait(timeout=5.0)
    assert len(fake.requests) >= 1
