"""Test helpers: a fake Claude API on 127.0.0.1 that speaks the documented SSE shapes.

Not a test module; test files import what they need, including the autouse
``claude_env`` fixture that keeps every test away from real keys and config.
"""

from __future__ import annotations

import json
import select
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Iterator

import pytest

from shincad.llm.claude_client import ClaudeClient
from shincad.llm.config import LlmConfig

FAKE_KEY = "sk-ant-api03-FAKE-claude-key-0123456789abcdef"
OTHER_KEY = "sk-ant-api03-FAKE-second-key-zyxwvutsrqponm"
GATEWAY_KEY = "sk-litellm-FAKE-gateway-key-5566778899"
MODEL = "claude-sonnet-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

_ENV_TO_CLEAR = (
    "SHINCAD_ANTHROPIC_API_KEY",
    "SHINCAD_LLM_BASE_URL",
    "SHINCAD_LLM_MODEL",
    "SHINCAD_LLM_LIVE",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_PROFILE",
    "ANTHROPIC_CONFIG_DIR",
    "ANTHROPIC_LOG",
    "LITELLM_API_KEY",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


@pytest.fixture(autouse=True)
def claude_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[None]:
    """Isolate config directory and credential environment variables for one test."""
    for name in _ENV_TO_CLEAR:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    # Safety net: whatever goes wrong, these tests cannot look up a real host.
    real_lookup = socket.getaddrinfo

    def local_only(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise socket.gaierror(f"test tried to reach a non-local host: {host!r}")
        return real_lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", local_only)
    yield


# --------------------------------------------------------------- SSE building

Event = tuple[str, dict[str, Any]]


def message_start(model: str = MODEL, usage: dict[str, Any] | None = None) -> Event:
    return (
        "message_start",
        {
            "type": "message_start",
            "message": {
                "id": "msg_01FAKE",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": usage
                if usage is not None
                else {
                    "input_tokens": 10,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                    "output_tokens": 1,
                },
            },
        },
    )


def _split(text: str, size: int = 4) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)]


def block_events(index: int, block: dict[str, Any]) -> list[Event]:
    """Turn a final content block into start/delta/stop events as the API streams it.

    Private keys: ``_partial`` raw input_json_delta fragments for tool blocks,
    ``_no_stop`` to leave the block unterminated.
    """
    spec = dict(block)
    no_stop = spec.pop("_no_stop", False)
    partial = spec.pop("_partial", None)
    kind = spec["type"]
    deltas: list[dict[str, Any]] = []
    if kind == "text":
        start = {**spec, "text": ""}
        deltas = [{"type": "text_delta", "text": part} for part in _split(spec.get("text", ""))]
    elif kind == "thinking":
        start = {**spec, "thinking": "", "signature": ""}
        deltas = [{"type": "thinking_delta", "thinking": part} for part in _split(spec.get("thinking", ""))]
        if spec.get("signature"):
            deltas.append({"type": "signature_delta", "signature": spec["signature"]})
    elif kind in ("tool_use", "server_tool_use"):
        value = spec.get("input", {})
        start = {**spec, "input": {}}
        if partial is None:
            partial = _split(json.dumps(value, ensure_ascii=False), 5) if value else [""]
        deltas = [{"type": "input_json_delta", "partial_json": part} for part in partial]
    else:
        start = spec
    events: list[Event] = [
        ("content_block_start", {"type": "content_block_start", "index": index, "content_block": start})
    ]
    events += [
        ("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta})
        for delta in deltas
    ]
    if not no_stop:
        events.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
    return events


def message_end(
    stop_reason: str | None = "end_turn",
    *,
    usage: dict[str, Any] | None = None,
    stop_details: dict[str, Any] | None = None,
) -> list[Event]:
    return [
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None, "stop_details": stop_details},
                "usage": usage if usage is not None else {"output_tokens": 7},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]


def message_events(
    blocks: list[dict[str, Any]],
    stop_reason: str | None = "end_turn",
    *,
    model: str = MODEL,
    start_usage: dict[str, Any] | None = None,
    end_usage: dict[str, Any] | None = None,
    stop_details: dict[str, Any] | None = None,
) -> list[Event]:
    events = [message_start(model, start_usage), ("ping", {"type": "ping"})]
    for index, block in enumerate(blocks):
        events += block_events(index, block)
    return events + message_end(stop_reason, usage=end_usage, stop_details=stop_details)


def encode_events(events: list[Event]) -> bytes:
    return b"".join(
        f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")
        for name, data in events
    )


# ------------------------------------------------------------------ behaviors

Behavior = Callable[["_Handler", "FakeClaude"], None]


def _send_head(
    handler: "_Handler",
    status: int,
    headers: dict[str, str],
    reason: str | None = None,
) -> None:
    handler.send_response_only(status, reason)
    for name, value in headers.items():
        handler.send_header(name, value)
    handler.end_headers()


def _write_chunk(handler: "_Handler", data: bytes) -> None:
    handler.wfile.write(f"{len(data):x}\r\n".encode("ascii") + data + b"\r\n")
    handler.wfile.flush()


def sse(events: list[Event], *, headers: dict[str, str] | None = None) -> Behavior:
    def behavior(handler: "_Handler", fake: "FakeClaude") -> None:
        _send_head(
            handler,
            200,
            {
                "Content-Type": "text/event-stream; charset=utf-8",
                "Transfer-Encoding": "chunked",
                "Connection": "close",
                "request-id": "req_FAKE",
                **(headers or {}),
            },
        )
        for event in events:
            _write_chunk(handler, encode_events([event]))
        handler.wfile.write(b"0\r\n\r\n")

    return behavior


def reply(blocks: list[dict[str, Any]], stop_reason: str | None = "end_turn", **kwargs: Any) -> Behavior:
    return sse(message_events(blocks, stop_reason, **kwargs))


def text_reply(text: str = "好的") -> Behavior:
    return reply([{"type": "text", "text": text}])


def json_reply(
    body: Any,
    status: int = 200,
    *,
    headers: dict[str, str] | None = None,
    reason: str | None = None,
) -> Behavior:
    def behavior(handler: "_Handler", fake: "FakeClaude") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        _send_head(
            handler,
            status,
            {
                "Content-Type": "application/json",
                "Content-Length": str(len(data)),
                "Connection": "close",
                **(headers or {}),
            },
            reason,
        )
        handler.wfile.write(data)

    return behavior


def api_error(
    status: int,
    error_type: str = "invalid_request_error",
    message: str = "bad request",
    *,
    headers: dict[str, str] | None = None,
    reason: str | None = None,
) -> Behavior:
    body = {"type": "error", "error": {"type": error_type, "message": message}, "request_id": "req_FAKE"}
    return json_reply(body, status, headers=headers, reason=reason)


def stall(prefix: list[Event] | None = None, *, headers_first: bool = False) -> Behavior:
    """Never finish the response; record when the client closes its side.

    With neither argument nothing at all is sent (client waits for headers).
    """

    def behavior(handler: "_Handler", fake: "FakeClaude") -> None:
        if prefix is not None or headers_first:
            _send_head(
                handler,
                200,
                {"Content-Type": "text/event-stream", "Transfer-Encoding": "chunked", "Connection": "close"},
            )
            for event in prefix or []:
                _write_chunk(handler, encode_events([event]))
        fake.stalled.set()
        fake.wait_for_client_close(handler.connection)

    return behavior


# ---------------------------------------------------------------------- server


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        self._handle()

    def do_GET(self) -> None:
        self._handle()

    def _handle(self) -> None:
        fake: FakeClaude = self.server.fake  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        record = {
            "method": self.command,
            "path": self.path,
            "headers": {name.lower(): value for name, value in self.headers.items()},
            "header_names": [name.lower() for name in self.headers.keys()],
            "body": json.loads(raw.decode("utf-8")) if raw else None,
        }
        behavior = fake.take(record)
        self.close_connection = True
        behavior(self, fake)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = True
    tls: ssl.SSLContext | None = None

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass

    def finish_request(self, request: Any, client_address: Any) -> None:
        if self.tls is None:
            super().finish_request(request, client_address)
            return
        # The handshake runs in the per-connection thread, never in the accept loop.
        with self.tls.wrap_socket(request, server_side=True) as secured:
            super().finish_request(secured, client_address)


class FakeClaude:
    """Queue of behaviors, one per request; the last one repeats."""

    def __init__(self, *behaviors: Behavior, tls: ssl.SSLContext | None = None) -> None:
        self.scheme = "http" if tls is None else "https"
        self.behaviors: list[Behavior] = list(behaviors)
        self.requests: list[dict[str, Any]] = []
        self.stalled = threading.Event()
        self.client_closed = threading.Event()
        self._closing = threading.Event()
        self._lock = threading.Lock()
        self.httpd = _Server(("127.0.0.1", 0), _Handler)
        self.httpd.fake = self  # type: ignore[attr-defined]
        self.httpd.tls = tls
        self._thread = threading.Thread(
            target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True
        )
        self._thread.start()

    @property
    def url(self) -> str:
        return f"{self.scheme}://127.0.0.1:{self.httpd.server_address[1]}"

    def take(self, record: dict[str, Any]) -> Behavior:
        with self._lock:
            index = len(self.requests)
            self.requests.append(record)
        if not self.behaviors:
            return api_error(500, "api_error", "unexpected request")
        return self.behaviors[min(index, len(self.behaviors) - 1)]

    def wait_for_client_close(self, connection: socket.socket, limit: float = 8.0) -> None:
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline and not self._closing.is_set():
            readable, _, _ = select.select([connection], [], [], 0.02)
            if not readable:
                continue
            try:
                data = connection.recv(4096)
            except OSError:
                data = b""
            if not data:
                self.client_closed.set()
                return

    def close(self) -> None:
        self._closing.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=5)

    def __enter__(self) -> "FakeClaude":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()


# --------------------------------------------------------------------- client


def make_client(server: FakeClaude, **config: Any) -> ClaudeClient:
    """A ClaudeClient pointed at the fake server, with a fake explicit key and no retries."""
    config.setdefault("provider", "anthropic")
    config.setdefault("api_key", FAKE_KEY)
    config.setdefault("max_retries", 0)
    return ClaudeClient(LlmConfig(**config), base_url=server.url)


ADD_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "add_numbers",
        "description": "Add two integers.",
        "parameters": {
            "type": "object",
            "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
            "required": ["a", "b"],
        },
    },
}
