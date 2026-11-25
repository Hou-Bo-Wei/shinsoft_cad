"""Response size limits: declared lengths, single chunks, accumulated bodies, header size."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

import pytest

import shincad.llm.client as llm_client
from shincad.llm.client import LlmClient
from shincad.llm.config import LlmConfig
from shincad.llm.errors import LlmRateLimitError, LlmRequestError, LlmResponseError

Behavior = Callable[[dict[str, Any]], dict[str, Any]]


class _RawHandler(BaseHTTPRequestHandler):
    """Hands each request to a scripted callable that drives the raw socket."""

    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover - silence
        pass

    def do_POST(self) -> None:
        self._handle()

    def do_GET(self) -> None:
        self._handle()

    def _handle(self) -> None:
        script: Callable[[Any], None] = self.server.shincad_script  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self.close_connection = True
        script(self)


class _RawServer:
    def __init__(self, script: Callable[[Any], None]) -> None:
        self.requests: list[str] = []
        self._lock = threading.Lock()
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
def raw_any() -> Any:
    holder: dict[str, Any] = {}
    server = _RawServer(lambda handler: holder["script"](handler))
    try:
        yield server, holder
    finally:
        server.shutdown()


def _small_limit(monkeypatch: pytest.MonkeyPatch, limit: int = 4096) -> None:
    monkeypatch.setattr(llm_client, "_MAX_RESPONSE_BYTES", limit)


def _client(server: _RawServer) -> LlmClient:
    config = LlmConfig(
        base_url=server.url,
        api_key="sk-test-SECRET-123",
        timeout_connect=2.0,
        timeout_read=2.0,
        max_retries=0,
        retry_backoff=0.01,
    )
    return LlmClient(config)


def _chunked_body(pieces: list[bytes]) -> bytes:
    out = b""
    for piece in pieces:
        out += f"{len(piece):x}\r\n".encode("latin-1") + piece + b"\r\n"
    out += b"0\r\n\r\n"
    return out


def _json_reply(content: str = "ok") -> bytes:
    body = {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}
    return json.dumps(body).encode("utf-8")


def _respond(handler: Any, status_line: bytes, headers: list[tuple[bytes, bytes]], body: bytes) -> None:
    head = status_line + b"\r\n"
    head += b"".join(name + b": " + value + b"\r\n" for name, value in headers)
    handler.wfile.write(head + b"\r\n")
    handler.wfile.write(body)


def test_content_length_over_limit_fails_immediately(raw_any, monkeypatch) -> None:
    server, holder = raw_any
    _small_limit(monkeypatch, 4096)

    def script(handler: Any) -> None:
        import time as _time

        _time.sleep(0.2)
        _respond(handler, b"HTTP/1.1 200 OK", [(b"Content-Length", b"100000000")], b"short")

    holder["script"] = script
    client = _client(server)
    start = time.perf_counter()
    with pytest.raises(LlmResponseError, match="過大"):
        client.chat([{"role": "user", "content": "hi"}])
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0


def test_chunk_size_over_limit_fails_immediately(raw_any, monkeypatch) -> None:
    server, holder = raw_any
    _small_limit(monkeypatch, 4096)

    def script(handler: Any) -> None:
        _respond(
            handler,
            b"HTTP/1.1 200 OK",
            [(b"Transfer-Encoding", b"chunked")],
            b"FFFFFF00\r\n" + b"a" * 8,
        )

    holder["script"] = script
    client = _client(server)
    with pytest.raises(LlmResponseError, match="過大"):
        client.chat([{"role": "user", "content": "hi"}])


def test_accumulated_chunks_over_limit(raw_any, monkeypatch) -> None:
    server, holder = raw_any
    _small_limit(monkeypatch, 4096)

    def script(handler: Any) -> None:
        handler.wfile.write(
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
        )
        half = b"x" * 2048
        for _ in range(4):
            handler.wfile.write(f"{len(half):x}\r\n".encode("latin-1") + half + b"\r\n")

    holder["script"] = script
    client = _client(server)
    with pytest.raises(LlmResponseError, match="過大"):
        client.chat([{"role": "user", "content": "hi"}])


def test_response_within_limit_ok(raw_any, monkeypatch) -> None:
    server, holder = raw_any
    _small_limit(monkeypatch, 4096)
    body = _chunked_body([_json_reply("範圍內"), b""])

    def script(handler: Any) -> None:
        _respond(handler, b"HTTP/1.1 200 OK", [(b"Transfer-Encoding", b"chunked")], body)

    holder["script"] = script
    client = _client(server)
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "範圍內"


def test_stream_non_sse_json_enforces_limit(raw_any, monkeypatch) -> None:
    server, holder = raw_any
    _small_limit(monkeypatch, 2048)

    def script(handler: Any) -> None:
        big = json.dumps({"choices": [{"message": {"role": "assistant", "content": "y" * 8000}}]}).encode()
        _respond(
            handler,
            b"HTTP/1.1 200 OK",
            [(b"Content-Type", b"application/json"), (b"Content-Length", str(len(big)).encode())],
            big,
        )

    holder["script"] = script
    client = _client(server)
    with pytest.raises(LlmResponseError, match="過大"):
        list(client.stream([{"role": "user", "content": "hi"}]))


def test_list_models_enforces_limit(raw_any, monkeypatch) -> None:
    server, holder = raw_any
    _small_limit(monkeypatch, 1024)

    def script(handler: Any) -> None:
        big = json.dumps({"data": [{"id": "m-" + "z" * 3000}]}).encode()
        _respond(
            handler,
            b"HTTP/1.1 200 OK",
            [(b"Content-Type", b"application/json"), (b"Content-Length", str(len(big)).encode())],
            big,
        )

    holder["script"] = script
    client = _client(server)
    with pytest.raises(LlmResponseError, match="過大"):
        client.list_models()


def test_oversized_header_still_reported(raw_any, monkeypatch) -> None:
    server, holder = raw_any
    monkeypatch.setattr(llm_client, "_MAX_HEAD_BYTES", 65536)

    def script(handler: Any) -> None:
        big_cookie = b"Set-Cookie: a" + b"b" * 70000 + b"\r\n"
        head = b"HTTP/1.1 200 OK\r\n" + big_cookie + b"Content-Length: 2\r\n\r\n"
        handler.wfile.write(head)
        handler.wfile.write(b"[]")

    holder["script"] = script
    client = _client(server)
    with pytest.raises(LlmResponseError, match="標頭過大"):
        client.chat([{"role": "user", "content": "hi"}])
