"""Non-streaming client tests: responses, request bodies, headers, errors, cancel."""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

import pytest

import shincad.llm.client as llm_client
from shincad.llm.client import LlmClient, parse_retry_after
from shincad.llm.config import LlmConfig
from shincad.llm.errors import (
    LlmAuthError,
    LlmCancelled,
    LlmConnectionError,
    LlmRateLimitError,
    LlmRequestError,
    LlmResponseError,
    LlmServerError,
    LlmTimeoutError,
    LlmTlsError,
)

SECRET = "sk-test-SECRET-123"
SECRET_VARIANT = "sk-test-SECRET-金鑰"
K1 = "sk-ZQXV-9981-secret-KEY"
K2 = K1 + "\n"
K3 = "sk-密鑰-ZQXV-9981"
FK = "sk-FXQV-9981-secret/KEY"

DEFAULT_REPLY: dict[str, Any] = {
    "choices": [
        {
            "message": {"role": "assistant", "content": "ok"},
            "finish_reason": "stop",
        }
    ]
}


Behavior = Callable[[dict[str, Any]], dict[str, Any]]


class _FakeHandler(BaseHTTPRequestHandler):
    server_version = "FakeLLM/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover - silence
        pass

    def do_POST(self) -> None:
        self._handle()

    def do_GET(self) -> None:
        self._handle()

    def _handle(self) -> None:
        fake: "FakeLLM" = self.server.shincad_fake  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        req: dict[str, Any] = {
            "method": self.command,
            "path": self.path,
            "headers": dict(self.headers.items()),
            "body": json.loads(raw.decode("utf-8")) if raw else None,
        }
        with fake._lock:
            fake.requests.append(req)
            behavior = fake._next_behavior_locked()
        result = behavior(req)
        action = result.get("handler_action")
        if callable(action):
            # The action drives the socket itself; only it knows when the client is done.
            self.close_connection = True
            action(self)
            return
        if result.get("close"):
            self.close_connection = True
            return
        if "raw" in result:
            data = result["raw"]
        else:
            data = json.dumps(result["body"], ensure_ascii=False).encode("utf-8")
        status = result.get("status", 200)
        self.send_response(status)
        for name, value in result.get("headers", {}).items():
            self.send_header(name, value)
        if "raw" in result or "body" in result:
            self.send_header("Content-Type", result.get("content_type", "application/json"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_header("Content-Length", "0")
            self.end_headers()


class FakeLLM:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.behaviors: list[Behavior] = []
        self._lock = threading.Lock()
        self._index = 0
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _FakeHandler)
        self.httpd.shincad_fake = self  # type: ignore[attr-defined]
        self.httpd.handle_error = lambda request, client_address: None  # type: ignore[method-assign]
        self.thread = threading.Thread(
            target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True
        )
        self.thread.start()

    @property
    def url(self) -> str:
        port = self.httpd.server_address[1]
        return f"http://127.0.0.1:{port}/v1"

    def next_behavior(self) -> Behavior:
        with self._lock:
            return self._next_behavior_locked()

    def _next_behavior_locked(self) -> Behavior:
        index = self._index
        self._index += 1
        if not self.behaviors:
            raise AssertionError(f"unexpected request #{index + 1}")

        def default_and_clamp(req: dict[str, Any]) -> dict[str, Any]:
            clamped = min(index, len(self.behaviors) - 1)
            return self.behaviors[clamped](req)

        return default_and_clamp

    def respond(self, *behaviors: Behavior) -> None:
        self.behaviors = list(behaviors)

    def reset(self) -> None:
        with self._lock:
            self.behaviors = []
            self._index = 0
            self.requests = []

    def config(self, **overrides: Any) -> LlmConfig:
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


@pytest.fixture()
def fake() -> Any:
    server = FakeLLM()
    try:
        yield server
    finally:
        server.httpd.shutdown()
        server.httpd.server_close()
        server.thread.join(timeout=5)
        assert not server.thread.is_alive()


def reply(content: str = "ok", **extra: Any) -> Behavior:
    def behavior(req: dict[str, Any]) -> dict[str, Any]:
        body = json.loads(json.dumps(DEFAULT_REPLY))
        body["choices"][0]["message"]["content"] = content
        body.update(extra)
        return {"status": 200, "body": body}

    return behavior


def error_response(status: int, message: str, headers: dict[str, str] | None = None) -> Behavior:
    def behavior(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": status,
            "body": {"error": {"message": message}},
            "headers": headers or {},
        }

    return behavior


def test_chat_normal_text(fake: FakeLLM) -> None:
    fake.respond(reply("你好，世界"))
    client = LlmClient(fake.config())
    result = client.chat([{"role": "user", "content": "嗨"}])
    assert result.content == "你好，世界"
    assert result.reasoning == ""
    assert result.tool_calls == []
    assert result.finish_reason == "stop"
    assert result.usage is None
    req = fake.requests[0]
    assert req["method"] == "POST"
    assert req["path"] == "/v1/chat/completions"
    body = req["body"]
    assert body["model"] == "dev-code"
    assert body["messages"] == [{"role": "user", "content": "嗨"}]
    assert body["stream"] is False
    assert "stream_options" not in body
    assert "tools" not in body
    assert "temperature" not in body
    assert "max_tokens" not in body


def test_chat_request_headers(fake: FakeLLM) -> None:
    fake.respond(reply())
    client = LlmClient(fake.config(extra_headers={"X-Team": "cad"}))
    client.chat([{"role": "user", "content": "hi"}])
    headers = fake.requests[0]["headers"]
    assert headers["Authorization"] == f"Bearer {SECRET}"
    assert headers["Content-Type"] == "application/json"
    assert headers["Accept"] == "application/json"
    assert headers["X-Team"] == "cad"
    assert headers["User-Agent"].startswith("ShinCAD/")


def test_chat_no_key_sends_no_authorization(fake: FakeLLM) -> None:
    fake.respond(reply())
    config = fake.config(api_key=None, api_key_env="")
    client = LlmClient(config)
    client.chat([{"role": "user", "content": "hi"}])
    assert "Authorization" not in fake.requests[0]["headers"]


def test_chat_key_from_env_var(fake: FakeLLM, monkeypatch: pytest.MonkeyPatch) -> None:
    fake.respond(reply())
    monkeypatch.setenv("SHINCAD_TEST_ENV_KEY", "env-key-1")
    client = LlmClient(fake.config(api_key=None, api_key_env="SHINCAD_TEST_ENV_KEY"))
    client.chat([{"role": "user", "content": "hi"}])
    assert fake.requests[0]["headers"]["Authorization"] == "Bearer env-key-1"


def test_chat_body_tools_tool_choice_temperature_max_tokens(fake: FakeLLM) -> None:
    fake.respond(reply("工具回覆"))
    tools = [{"type": "function", "function": {"name": "add", "parameters": {}}}]
    client = LlmClient(fake.config(temperature=0.7, max_tokens=100))
    client.chat(
        [{"role": "user", "content": "算一下"}],
        tools,
        "auto",
    )
    body = fake.requests[0]["body"]
    assert body["tools"] == tools
    assert body["tool_choice"] == "auto"
    assert body["temperature"] == 0.7
    assert body["max_tokens"] == 100


def test_chat_override_beats_config_and_tools_omitted(fake: FakeLLM) -> None:
    fake.respond(reply())
    client = LlmClient(fake.config(model="base-model", temperature=0.2, max_tokens=10))
    client.chat([{"role": "user", "content": "hi"}], model="new-model", temperature=0.9)
    body = fake.requests[0]["body"]
    assert body["model"] == "new-model"
    assert body["temperature"] == 0.9
    assert body["max_tokens"] == 10


def test_chat_multiple_tool_calls(fake: FakeLLM) -> None:
    fake.respond(
        lambda req: {
            "status": 200,
            "body": {
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "type": "function",
                                    "function": {"name": "add", "arguments": '{"a": 1, "b": 2}'},
                                },
                                {
                                    "id": "call-2",
                                    "type": "function",
                                    "function": {"name": "sub", "arguments": '{"a": 5}'},
                                },
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {"prompt_tokens": 4, "completion_tokens": 9, "total_tokens": 13},
            },
        }
    )
    client = LlmClient(fake.config())
    result = client.chat([{"role": "user", "content": "算"}])
    assert result.content == ""
    assert result.finish_reason == "tool_calls"
    assert result.usage is not None
    assert result.usage.total_tokens == 13
    assert [c.id for c in result.tool_calls] == ["call-1", "call-2"]
    assert [c.name for c in result.tool_calls] == ["add", "sub"]
    assert result.tool_calls[0].arguments == {"a": 1, "b": 2}
    assert result.tool_calls[1].arguments == {"a": 5}


def test_chat_reasoning_and_null_finish(fake: FakeLLM) -> None:
    fake.respond(lambda req: {
        "status": 200,
        "body": {
            "choices": [
                {
                    "message": {"content": "答案", "reasoning_content": "我想到的"},
                    "finish_reason": None,
                }
            ]
        },
    })
    client = LlmClient(fake.config())
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.reasoning == "我想到的"
    assert result.finish_reason is None


@pytest.mark.parametrize(
    ("status", "error_type", "phrase", "detail"),
    [
        (400, LlmRequestError, "請求被拒絕", "context too long"),
        (401, LlmAuthError, "授權失敗", "bad key 1"),
        (403, LlmAuthError, "授權失敗", "bad key 3"),
        (404, LlmRequestError, "請求被拒絕", "no such route"),
    ],
)
def test_client_errors_are_not_retried(
    fake: FakeLLM, status: int, error_type: type[Exception], phrase: str, detail: str
) -> None:
    fake.reset()
    fake.respond(error_response(status, detail))
    client = LlmClient(fake.config(max_retries=2))
    with pytest.raises(error_type, match=phrase) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.status == status
    assert detail in excinfo.value.message
    assert phrase in excinfo.value.message
    assert len(fake.requests) == 1


def test_chat_429_with_retry_after_then_success(fake: FakeLLM) -> None:
    fake.respond(
        error_response(429, "slow down", {"Retry-After": "0"}),
        error_response(429, "again"),
        reply("retry-ok"),
    )
    client = LlmClient(fake.config(max_retries=2, retry_backoff=0.01))
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "retry-ok"
    assert len(fake.requests) == 3


def test_chat_429_exhausted_raises_rate_limit(fake: FakeLLM) -> None:
    fake.respond(error_response(429, "limited"))
    client = LlmClient(fake.config(max_retries=1, retry_backoff=0.01))
    with pytest.raises(LlmRateLimitError, match="限流") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.status == 429
    assert "限流" in excinfo.value.message
    assert len(fake.requests) == 2


def test_chat_500_retried_then_success(fake: FakeLLM) -> None:
    fake.respond(error_response(500, "boom"), reply("after-retry"))
    client = LlmClient(fake.config(max_retries=1, retry_backoff=0.01))
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "after-retry"
    assert len(fake.requests) == 2


def test_chat_500_exhausted_raises_server_error(fake: FakeLLM) -> None:
    fake.respond(error_response(503, "down"))
    client = LlmClient(fake.config(max_retries=1, retry_backoff=0.01))
    with pytest.raises(LlmServerError, match="down") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.status == 503
    assert "down" in excinfo.value.message
    assert len(fake.requests) == 2


def test_chat_non_json_response(fake: FakeLLM) -> None:
    fake.respond(lambda req: {"status": 200, "raw": b"this is not json"})
    client = LlmClient(fake.config())
    with pytest.raises(LlmResponseError, match="不是合法的 JSON"):
        client.chat([{"role": "user", "content": "hi"}])


def test_chat_empty_choices(fake: FakeLLM) -> None:
    fake.respond(lambda req: {"status": 200, "body": {"choices": []}})
    client = LlmClient(fake.config())
    with pytest.raises(LlmResponseError, match="choices"):
        client.chat([{"role": "user", "content": "hi"}])


def test_chat_read_timeout(fake: FakeLLM) -> None:
    def slow(req: dict[str, Any]) -> dict[str, Any]:
        time.sleep(0.8)
        return {"status": 200, "body": DEFAULT_REPLY}

    fake.respond(slow)
    client = LlmClient(fake.config(timeout_read=0.3))
    with pytest.raises(LlmTimeoutError, match="讀取逾時"):
        client.chat([{"role": "user", "content": "hi"}])


# --- connect-phase seams: single attempt, timeouts, TLS ----------------------


class _ConnectStub:
    def __init__(self, error: Exception) -> None:
        self._error = error
        self.closed = False

    def connect(self) -> None:
        raise self._error

    def close(self) -> None:
        self.closed = True


def test_chat_connection_refused_retries_then_fails(
    fake: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A real refused connect is unreliable on Windows (timeout vs refused race),
    # so the seam is stubbed instead; the retry policy around it is what matters.
    calls: list[int] = []

    def fail_connect(**kwargs: Any) -> _ConnectStub:
        calls.append(1)
        return _ConnectStub(ConnectionRefusedError(10061, "actively refused"))

    client = LlmClient(fake.config(base_url="http://127.0.0.1:9/v1", max_retries=2, retry_backoff=0.01))
    monkeypatch.setattr(client, "_new_connection", fail_connect)
    with pytest.raises(LlmConnectionError, match="無法連上伺服器"):
        client.chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 3


def test_exception_messages_never_leak_key(
    fake: FakeLLM, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    raised: list[str] = []
    client = LlmClient(fake.config())
    for behavior_factory in (
        lambda: error_response(401, "denied"),
        lambda: error_response(400, "bad"),
        lambda: (lambda req: {"status": 200, "body": "not-json"}),
    ):
        fake.reset()
        fake.respond(behavior_factory())  # type: ignore[arg-type]
        try:
            client.chat([{"role": "user", "content": "hi"}])
        except Exception as exc:
            raised.append(str(exc))
            assert SECRET not in str(exc)
    assert len(raised) == 3
    assert SECRET not in repr(client.config)
    assert SECRET not in caplog.text
    assert SECRET not in capsys.readouterr().out


def test_cancel_before_request_does_not_reach_server(fake: FakeLLM) -> None:
    cancel = threading.Event()
    cancel.set()
    client = LlmClient(fake.config())
    with pytest.raises(LlmCancelled, match="被使用者取消"):
        client.chat([{"role": "user", "content": "hi"}], cancel=cancel)
    assert len(fake.requests) == 0
    fake.respond(reply("after-cancel"))
    fresh = threading.Event()
    result = client.chat([{"role": "user", "content": "hi"}], cancel=fresh)
    assert result.content == "after-cancel"
    assert len(fake.requests) == 1


def test_cancel_during_retry_backoff(fake: FakeLLM) -> None:
    cancel = threading.Event()
    fake.respond(error_response(429, "rate"), reply("unreachable"))
    client = LlmClient(fake.config(max_retries=1, retry_backoff=5.0))
    timer = threading.Timer(0.3, cancel.set)
    timer.start()
    try:
        start = time.monotonic()
        with pytest.raises(LlmCancelled, match="等待重試"):
            client.chat([{"role": "user", "content": "hi"}], cancel=cancel)
        assert time.monotonic() - start < 1.0
    finally:
        timer.join()
    assert len(fake.requests) == 1


def test_cancel_before_send_in_stream(fake: FakeLLM) -> None:
    cancel = threading.Event()
    cancel.set()
    client = LlmClient(fake.config())
    with pytest.raises(LlmCancelled, match="被使用者取消"):
        list(client.stream([{"role": "user", "content": "hi"}], cancel=cancel))
    assert len(fake.requests) == 0


def test_ping(fake: FakeLLM) -> None:
    fake.respond(reply("pong"))
    client = LlmClient(fake.config())
    elapsed = client.ping()
    assert isinstance(elapsed, float)
    assert elapsed > 0
    body = fake.requests[0]["body"]
    assert body["messages"] == [{"role": "user", "content": "ping"}]
    assert body["max_tokens"] == 1


def test_list_models(fake: FakeLLM) -> None:
    fake.respond(lambda req: {
        "status": 200,
        "body": {"data": [{"id": "model-a"}, {"id": "model-b"}, {}, {"no_id": 1}]},
    })
    client = LlmClient(fake.config())
    models = client.list_models()
    assert models == ["model-a", "model-b"]
    req = fake.requests[0]
    assert req["method"] == "GET"
    assert req["path"] == "/v1/models"
    assert req["headers"]["Authorization"] == f"Bearer {SECRET}"


# --- connect-phase seams: timeouts, TLS, close-retry -------------------------


def _fail_connect(error: Exception) -> Callable[..., Any]:
    calls: list[int] = []

    def connect(**kwargs: Any) -> _ConnectStub:
        calls.append(1)
        connect.kwargs_log = kwargs  # type: ignore[attr-defined]
        return _ConnectStub(error)

    connect.calls = calls  # type: ignore[attr-defined]
    return connect


_CONNECT_BASE = "https://tls.example.test/v1"
_REPLY_JSON: dict[str, Any] = {
    "data": [{"id": "model-a"}, {"id": "model-b"}],
}


def _http_head(length: int) -> bytes:
    return (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: application/json\r\n"
        b"Content-Length: " + str(length).encode("ascii") + b"\r\n\r\n"
    )


def _auth_echo_behavior(status: int, raw_body: bool = False) -> Behavior:
    def behavior(req: dict[str, Any]) -> dict[str, Any]:
        key = req["headers"].get("Authorization") or ""
        payload = {"error": {"message": f"denied with {key}"}}
        if raw_body:
            return {"status": status, "raw": json.dumps(payload).encode("utf-8")}
        return {"status": status, "body": payload}

    return behavior


def test_connect_timeout_single_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    connect = _fail_connect(socket.timeout("timed out"))
    client = LlmClient(
        LlmConfig(base_url=_CONNECT_BASE, api_key="", timeout_connect=1.5, max_retries=3)
    )
    monkeypatch.setattr(client, "_new_connection", connect)
    with pytest.raises(LlmTimeoutError, match="連線逾時"):
        client.list_models()
    assert len(connect.calls) == 1
    assert connect.kwargs_log["host"] == "tls.example.test"  # type: ignore[attr-defined]


def test_connect_tls_verification_error(monkeypatch: pytest.MonkeyPatch) -> None:
    connect = _fail_connect(
        ssl.SSLCertVerificationError(1, "certificate verify failed")
    )
    client = LlmClient(LlmConfig(base_url=_CONNECT_BASE, api_key="", max_retries=3))
    monkeypatch.setattr(client, "_new_connection", connect)
    with pytest.raises(LlmTlsError, match="TLS 憑證驗證失敗"):
        client.list_models()
    assert len(connect.calls) == 1


@pytest.mark.parametrize("verify_tls", [True, False])
def test_connect_receives_parsed_target_and_tls_context(
    monkeypatch: pytest.MonkeyPatch, verify_tls: bool
) -> None:
    connect = _fail_connect(
        ssl.SSLCertVerificationError(1, "certificate verify failed")
    )
    client = LlmClient(
        LlmConfig(
            base_url=_CONNECT_BASE, api_key="", verify_tls=verify_tls, timeout_connect=1.5
        )
    )
    monkeypatch.setattr(client, "_new_connection", connect)
    with pytest.raises(LlmTlsError, match="TLS 憑證驗證失敗"):
        client.list_models()
    kwargs = connect.kwargs_log  # type: ignore[attr-defined]
    assert kwargs["host"] == "tls.example.test"
    assert kwargs["port"] == 443
    assert kwargs["timeout"] == pytest.approx(1.5)
    context = kwargs["context"]
    assert context is not None
    assert context.verify_mode == (ssl.CERT_REQUIRED if verify_tls else ssl.CERT_NONE)
    assert context.check_hostname is verify_tls


def test_list_models_connect_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    connect = _fail_connect(
        ssl.SSLCertVerificationError(1, "certificate verify failed")
    )
    client = LlmClient(LlmConfig(base_url=_CONNECT_BASE, api_key=""))
    monkeypatch.setattr(client, "_new_connection", connect)
    with pytest.raises(LlmTlsError, match="TLS 憑證驗證失敗"):
        client.list_models()
    assert connect.calls == [1]


def _closing_behavior() -> Behavior:
    def behavior(req: dict[str, Any]) -> dict[str, Any]:
        return {"close": True}

    return behavior


def test_chat_close_before_reply_retries_then_fails(fake: FakeLLM) -> None:
    fake.respond(_closing_behavior(), _closing_behavior(), reply("unused"))
    client = LlmClient(fake.config(max_retries=1))
    with pytest.raises(LlmConnectionError, match="連線在回應前中斷"):
        client.chat([{"role": "user", "content": "hi"}])
    assert len(fake.requests) == 2


def test_chat_close_before_reply_third_attempt_succeeds(fake: FakeLLM) -> None:
    fake.respond(
        _closing_behavior(), _closing_behavior(), reply("third-attempt-ok")
    )
    client = LlmClient(fake.config(max_retries=2))
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "third-attempt-ok"
    assert len(fake.requests) == 3


def test_chat_timeout_read_override_short(fake: FakeLLM) -> None:
    def slow(req: dict[str, Any]) -> dict[str, Any]:
        time.sleep(2.0)
        return {"status": 200, "body": DEFAULT_REPLY}

    fake.respond(slow)
    client = LlmClient(fake.config(timeout_read=5.0))
    start = time.monotonic()
    with pytest.raises(LlmTimeoutError, match=r"讀取逾時（0\.3 秒）"):
        client.chat([{"role": "user", "content": "hi"}], timeout_read=0.3)
    assert time.monotonic() - start < 2.5


def test_chat_timeout_read_override_long_beats_short_config(fake: FakeLLM) -> None:
    def slow(req: dict[str, Any]) -> dict[str, Any]:
        time.sleep(0.8)
        return {"status": 200, "body": DEFAULT_REPLY}

    fake.respond(slow)
    client = LlmClient(fake.config(timeout_read=0.2))
    result = client.chat([{"role": "user", "content": "hi"}], timeout_read=5.0)
    assert result.content == "ok"


@pytest.mark.parametrize("method_name", ["chat", "stream"])
def test_unknown_kwargs_raise_type_error(fake: FakeLLM, method_name: str) -> None:
    fake.respond(reply())
    client = LlmClient(fake.config())
    if method_name == "chat":
        with pytest.raises(TypeError, match="不支援的參數：bar, foo"):
            client.chat([{"role": "user", "content": "hi"}], foo=1, bar=2)
    else:
        with pytest.raises(TypeError, match="不支援的參數：bar, foo"):
            list(client.stream([{"role": "user", "content": "hi"}], foo=1, bar=2))
    assert len(fake.requests) == 0


def test_retry_after_header_is_recorded_as_delay(fake: FakeLLM, monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", waits.append)
    fake.respond(
        error_response(429, "slow down", {"Retry-After": "0.3"}),
        reply("ra-ok"),
    )
    client = LlmClient(fake.config(max_retries=1))
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "ra-ok"
    assert waits == [pytest.approx(0.3)]
    assert len(fake.requests) == 2


def test_retry_after_raised_over_cap_uses_cap(
    fake: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", waits.append)
    monkeypatch.setattr(llm_client, "_RETRY_CAP", 0.5)
    fake.respond(
        error_response(429, "slow down", {"Retry-After": "5"}),
        reply("ra-cap-ok"),
    )
    client = LlmClient(fake.config(max_retries=1))
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "ra-cap-ok"
    assert waits == [pytest.approx(0.5)]


def test_exponential_backoff_between_500_retries(
    fake: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", waits.append)
    fake.respond(
        error_response(500, "boom 1"),
        error_response(500, "boom 2"),
        reply("backoff-ok"),
    )
    client = LlmClient(fake.config(max_retries=2, retry_backoff=0.05))
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "backoff-ok"
    assert waits == [pytest.approx(0.05), pytest.approx(0.1)]


@pytest.mark.parametrize(
    ("attempt", "retry_after", "expected"),
    [
        (0, None, 2.0),
        (1, None, 4.0),
        (2, None, 8.0),
        (3, 100.0, 30.0),
        (0, 0.0, 0.0),
    ],
)
def test_retry_delay_policy(attempt: int, retry_after: float | None, expected: float) -> None:
    client = LlmClient(
        LlmConfig(
            base_url="http://x.example.test/v1", api_key="", retry_backoff=2.0
        )
    )
    assert client._retry_delay(attempt, retry_after) == pytest.approx(expected)


def test_chat_429_raised_rate_limit_with_retry_after_value(fake: FakeLLM) -> None:
    fake.respond(error_response(429, "limited", {"Retry-After": "0.9"}))
    client = LlmClient(fake.config(max_retries=0))
    with pytest.raises(LlmRateLimitError, match="限流") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.retry_after == pytest.approx(0.9)
    assert excinfo.value.status == 429
    assert "限流" in excinfo.value.message
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Retry-After": "3"}, 3.0),
        ({"retry-after": "1.5"}, 1.5),
        ({"Retry-After": ""}, None),
        ({}, None),
        ({"Retry-After": "soon"}, None),
        ([("Retry-After", "3")], None),
    ],
)
def test_parse_retry_after_variants(
    headers: Any, expected: float | None
) -> None:
    assert parse_retry_after(headers) == expected


def test_status_error_json_echoing_key_is_scrubbed(fake: FakeLLM) -> None:
    fake.respond(_auth_echo_behavior(401))
    client = LlmClient(fake.config())
    with pytest.raises(LlmAuthError, match="授權失敗") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "Bearer ***" in message
    assert SECRET not in message
    assert SECRET not in str(excinfo.value)
    assert SECRET not in repr(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_status_error_raw_body_echoing_key_is_scrubbed(fake: FakeLLM) -> None:
    fake.reset()
    fake.respond(_auth_echo_behavior(400, raw_body=True))
    client = LlmClient(fake.config())
    with pytest.raises(LlmRequestError, match="請求被拒絕") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "Bearer ***" in message
    assert SECRET not in message
    assert SECRET not in str(excinfo.value)
    assert excinfo.value.__context__ is None


def test_list_models_error_echoing_key_is_scrubbed(fake: FakeLLM) -> None:
    fake.respond(_auth_echo_behavior(403))
    client = LlmClient(fake.config())
    with pytest.raises(LlmAuthError, match="授權失敗") as excinfo:
        client.list_models()
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "Bearer ***" in message
    assert SECRET not in message
    assert SECRET not in str(excinfo.value)
    assert excinfo.value.__context__ is None


def test_api_key_with_newline_is_rejected_before_sending(fake: FakeLLM) -> None:
    fake.respond(reply())
    client = LlmClient(fake.config(api_key=SECRET + "\nextra"))
    with pytest.raises(LlmRequestError, match="請求標頭無效") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert len(fake.requests) == 0
    assert SECRET not in str(excinfo.value)
    assert "extra" not in str(excinfo.value)


def test_api_key_with_non_ascii_is_rejected_before_sending(fake: FakeLLM) -> None:
    fake.respond(reply())
    client = LlmClient(fake.config(api_key="sk-測試-" + SECRET_VARIANT))
    with pytest.raises(LlmRequestError, match="請求標頭無效") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert len(fake.requests) == 0
    assert "測試" not in str(excinfo.value)
    assert SECRET_VARIANT not in str(excinfo.value)
    assert "金鑰" not in str(excinfo.value)


# --- API key leak hardening ---------------------------------------------------


def test_chat_error_echoing_k1_is_scrubbed(fake: FakeLLM) -> None:
    fake.respond(_auth_echo_behavior(401))
    client = LlmClient(fake.config(api_key=K1))
    with pytest.raises(LlmAuthError, match="授權失敗") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "Bearer ***" in message
    assert K1 not in message
    assert "sk-ZQXV-9981" not in message
    assert K1 not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_chat_raw_error_echoing_k1_is_scrubbed(fake: FakeLLM) -> None:
    fake.reset()
    fake.respond(_auth_echo_behavior(400, raw_body=True))
    client = LlmClient(fake.config(api_key=K1))
    with pytest.raises(LlmRequestError, match="請求被拒絕") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "Bearer ***" in message
    assert K1 not in message
    assert "sk-ZQXV-9981" not in message
    assert K1 not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_list_models_error_echoing_k1_is_scrubbed(fake: FakeLLM) -> None:
    fake.respond(_auth_echo_behavior(403))
    client = LlmClient(fake.config(api_key=K1))
    with pytest.raises(LlmAuthError, match="授權失敗") as excinfo:
        client.list_models()
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "Bearer ***" in message
    assert K1 not in message
    assert "sk-ZQXV-9981" not in message
    assert K1 not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_chat_percent_encoded_key_echo_is_scrubbed(fake: FakeLLM) -> None:
    def behavior(req: dict[str, Any]) -> dict[str, Any]:
        key = req["headers"].get("Authorization") or ""
        message = f"denied with {urllib.parse.quote(key)}"
        return {"status": 400, "body": {"error": {"message": message}}}

    fake.respond(behavior)
    client = LlmClient(fake.config(api_key=FK))
    with pytest.raises(LlmRequestError, match="請求被拒絕") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    value = excinfo.value.message  # type: ignore[attr-defined]
    assert "Bearer%20***" in value
    assert FK not in value
    assert "FXQV" not in value
    assert FK not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_hide_key_masks_plain_and_percent_forms() -> None:
    text = f"Bearer {FK} and {urllib.parse.quote('Bearer ' + FK)}"
    assert llm_client._hide_key(text, FK) == "Bearer *** and Bearer%20***"


@pytest.mark.parametrize("offset", [280, 290, 299])
def test_status_error_non_json_hides_key_before_truncation(
    fake: FakeLLM, offset: int
) -> None:
    body = ("x" * offset + K1 + "TRACK").encode("utf-8")
    fake.respond(lambda req: {"status": 400, "raw": body})
    client = LlmClient(fake.config(api_key=K1))
    with pytest.raises(LlmRequestError, match="請求被拒絕") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "請求被拒絕（HTTP 400）" in message
    assert "內容前 300 字" in message
    assert K1 not in message
    assert "sk-ZQXV-99" not in message
    assert "secret-K" not in message
    if offset < 299:
        assert "TRACK" in message
        assert "***" in message
    else:
        assert message.count("*") >= 1


def test_chat_200_bad_json_hides_key_before_truncation(fake: FakeLLM) -> None:
    raw = (b"r" * 90) + K1.encode("utf-8") + b"MARKER"
    fake.respond(lambda req: {"status": 200, "raw": raw})
    client = LlmClient(fake.config(api_key=K1))
    with pytest.raises(LlmResponseError, match="不是合法的 JSON") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    message = excinfo.value.message  # type: ignore[attr-defined]
    assert "MARKER" in message
    assert "***" in message
    assert K1 not in message
    assert "sk-ZQXV-99" not in message
    assert excinfo.value.__context__ is None


def test_api_key_trailing_newline_is_stripped_for_header(fake: FakeLLM) -> None:
    fake.respond(reply("k2-ok"))
    client = LlmClient(fake.config(api_key=K2))
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "k2-ok"
    assert fake.requests[0]["headers"]["Authorization"] == f"Bearer {K1}"


def test_api_key_non_ascii_key_stays_hidden_on_failure(fake: FakeLLM) -> None:
    fake.respond(reply())
    client = LlmClient(fake.config(api_key=K3))
    with pytest.raises(
        LlmRequestError, match="請求標頭無效：UnicodeEncodeError"
    ) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert len(fake.requests) == 0
    assert K3 not in str(excinfo.value)
    assert "密鑰" not in str(excinfo.value)
    assert "ZQXV" not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_make_error_suppresses_cause_when_key_present() -> None:
    try:
        raise ValueError("boom")
    except ValueError as exc:
        error = llm_client._make_error(
            LlmRequestError,
            f"請求標頭無效：{type(exc).__name__}",
            key=SECRET,
            exc=exc,
        )
    assert error.message == "請求標頭無效：ValueError"  # type: ignore[attr-defined]
    assert error.__cause__ is None
    assert error.__context__ is None
    assert SECRET not in str(error)


def test_make_error_attaches_cause_without_key() -> None:
    try:
        raise ValueError("boom")
    except ValueError as exc:
        error = llm_client._make_error(LlmResponseError, "回應不是合法的 JSON", exc=exc)
        cause = exc
    assert error.__cause__ is cause
    assert error.__context__ is None


def test_cancel_after_connect_closes_socket(
    fake: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, socket.socket] = {}
    cancel = threading.Event()

    class _CancelSetConnection(http.client.HTTPConnection):
        def connect(self) -> None:
            super().connect()
            sock = self.sock
            if sock is not None:
                captured["sock"] = sock
                cancel.set()

    def new_connection(**kwargs: Any) -> http.client.HTTPConnection:
        return _CancelSetConnection(
            kwargs["host"], kwargs["port"], timeout=kwargs["timeout"]
        )

    fake.respond(reply())
    client = LlmClient(fake.config())
    monkeypatch.setattr(client, "_new_connection", new_connection)
    with pytest.raises(LlmCancelled, match="請求送出前") as excinfo:
        client.chat([{"role": "user", "content": "hi"}], cancel=cancel)
    assert captured["sock"].fileno() == -1
    assert len(fake.requests) == 0


# --- cancel at every blocking stage ------------------------------------------


def _stall_action(prefix: bytes, rest: bytes, stall: float) -> Callable[[Any], None]:
    def action(handler: Any) -> None:
        handler.wfile.write(prefix)
        handler.wfile.flush()
        time.sleep(stall)
        try:
            handler.wfile.write(rest)
            handler.wfile.flush()
        except OSError:
            pass

    return action


def _stall_behavior(
    prefix: bytes, rest: bytes, stall: float
) -> Behavior:
    def behavior(req: dict[str, Any]) -> dict[str, Any]:
        return {"handler_action": _stall_action(prefix, rest, stall)}

    return behavior


def _cancel_during_request(fake: FakeLLM, run: Callable[[threading.Event], Any]) -> None:
    cancel = threading.Event()
    runner = threading.Thread(target=lambda: run(cancel))
    runner.start()
    deadline = time.monotonic() + 2.0
    while len(fake.requests) < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    cancel.set()
    runner.join(timeout=3.0)
    assert not runner.is_alive()


def test_cancel_during_chat_head_stall(fake: FakeLLM) -> None:
    head = _http_head(0)
    payload = json.dumps(DEFAULT_REPLY).encode("utf-8")
    fake.respond(_stall_behavior(b"", head + payload, 1.0))
    client = LlmClient(fake.config(timeout_read=10.0))
    errors: list[Exception] = []

    def run(cancel: threading.Event) -> None:
        try:
            client.chat([{"role": "user", "content": "hi"}], cancel=cancel)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    _cancel_during_request(fake, run)
    assert errors
    assert "被使用者取消" in errors[0].args[0]


def test_cancel_during_chat_body_stall(fake: FakeLLM) -> None:
    payload = json.dumps(DEFAULT_REPLY).encode("utf-8")
    head = _http_head(len(payload))
    full = head + payload
    fake.respond(_stall_behavior(full[: len(full) // 2], full[len(full) // 2 :], 1.0))
    client = LlmClient(fake.config(timeout_read=10.0))
    errors: list[Exception] = []

    def run(cancel: threading.Event) -> None:
        try:
            client.chat([{"role": "user", "content": "hi"}], cancel=cancel)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    _cancel_during_request(fake, run)
    assert errors
    assert "被使用者取消" in errors[0].args[0]


# --- user-agent handling ------------------------------------------------------


def test_headers_no_default_user_agent_when_extra_provides_one(fake: FakeLLM) -> None:
    client = LlmClient(fake.config(extra_headers={"User-Agent": "MyAgent/9"}))
    headers = client._headers(stream=False, key=None)
    agents = [v for k, v in headers.items() if k.lower() == "user-agent"]
    assert agents == ["MyAgent/9"]


def test_headers_lowercase_user_agent_in_extra_is_respected(fake: FakeLLM) -> None:
    client = LlmClient(fake.config(extra_headers={"user-agent": "lower/1"}))
    headers = client._headers(stream=False, key=None)
    agents = [v for k, v in headers.items() if k.lower() == "user-agent"]
    assert agents == ["lower/1"]


def test_default_user_agent_sent_exactly_once(fake: FakeLLM) -> None:
    fake.respond(reply())
    client = LlmClient(fake.config(extra_headers={"X-Team": "cad"}))
    client.chat([{"role": "user", "content": "hi"}])
    wire_names = [name for name in fake.requests[0]["headers"] if name.lower() == "user-agent"]
    assert wire_names == ["User-Agent"]


def test_headers_extra_user_agent_duplicate_key_is_merged(fake: FakeLLM) -> None:
    client = LlmClient(fake.config(extra_headers={"User-Agent": "A/1", "user-agent": "B/1"}))
    headers = client._headers(stream=False, key=None)
    agents = [v for k, v in headers.items() if k.lower() == "user-agent"]
    assert agents == ["B/1"]


def test_headers_wire_user_agent_sent_once_with_extras(fake: FakeLLM) -> None:
    fake.respond(reply())
    client = LlmClient(fake.config(extra_headers={"X-Team": "cad", "user-agent": "B/1"}))
    client.chat([{"role": "user", "content": "hi"}])
    names = [name for name in fake.requests[0]["headers"] if name.lower() == "user-agent"]
    assert names == ["user-agent"]
    assert fake.requests[0]["headers"]["user-agent"] == "B/1"


# --- Retry-After HTTP-date ----------------------------------------------------


def test_parse_retry_after_http_date_future(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime, timedelta, timezone as dt_timezone
    from email.utils import format_datetime

    future = datetime.now(dt_timezone.utc) + timedelta(seconds=2)
    headers = {"Retry-After": format_datetime(future, usegmt=True)}
    parsed = parse_retry_after(headers)
    assert parsed is not None
    assert 0.5 <= parsed <= 3.0


def test_parse_retry_after_http_date_past_is_zero() -> None:
    past = "Wed, 21 Oct 2015 07:28:00 GMT"
    assert parse_retry_after({"Retry-After": past}) == 0.0


def test_parse_retry_after_http_date_garbage_falls_to_none() -> None:
    assert parse_retry_after({"Retry-After": "next tuesday maybe"}) is None


def test_parse_retry_after_http_date_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime, timedelta, timezone as dt_timezone
    from email.utils import format_datetime

    monkeypatch.setattr(llm_client, "_RETRY_CAP", 0.5)
    future = datetime.now(dt_timezone.utc) + timedelta(seconds=100)
    headers = {"Retry-After": format_datetime(future, usegmt=True)}
    assert parse_retry_after(headers) == pytest.approx(0.5)


def test_parse_retry_after_http_date_far_future_uses_default_cap() -> None:
    from datetime import datetime, timedelta, timezone as dt_timezone
    from email.utils import format_datetime

    future = datetime.now(dt_timezone.utc) + timedelta(hours=2)
    headers = {"Retry-After": format_datetime(future, usegmt=True)}
    assert parse_retry_after(headers) == pytest.approx(30.0)


def test_chat_429_http_date_retry_schedules_the_date_wait(
    fake: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime, timedelta, timezone as dt_timezone
    from email.utils import format_datetime

    waits: list[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", waits.append)
    # HTTP-date has 1 s resolution, so pin "now" to a whole second to get an exact delay.
    fixed_now = datetime.now(dt_timezone.utc).replace(microsecond=0)

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> Any:  # type: ignore[override]
            return fixed_now if tz is None else fixed_now.astimezone(tz)

    monkeypatch.setattr(llm_client, "datetime", _FrozenDateTime)
    future = fixed_now + timedelta(seconds=3)
    fake.respond(
        error_response(429, "slow down", {"Retry-After": format_datetime(future, usegmt=True)}),
        reply("date-ok"),
    )
    client = LlmClient(fake.config(max_retries=1, retry_backoff=0.2))
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "date-ok"
    assert waits == [pytest.approx(3.0, abs=0.01)]
    assert len(fake.requests) == 2


# --- response size cap --------------------------------------------------------


def test_chat_oversized_response_rejected(
    fake: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm_client, "_MAX_RESPONSE_BYTES", 500)
    big = "x" * 2000
    fake.respond(lambda req: {
        "status": 200,
        "body": {
            "choices": [
                {"message": {"content": big}, "finish_reason": "stop"}
            ]
        },
    })
    client = LlmClient(fake.config())
    with pytest.raises(LlmResponseError, match="過大"):
        client.chat([{"role": "user", "content": "hi"}])


def test_chat_response_under_cap_ok(fake: FakeLLM, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_client, "_MAX_RESPONSE_BYTES", 500)
    fake.respond(reply("tiny"))
    client = LlmClient(fake.config())
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "tiny"


def test_chat_error_message_truncated_in_exception(fake: FakeLLM) -> None:
    fake.respond(error_response(400, "E" * 5000))
    client = LlmClient(fake.config())
    with pytest.raises(LlmRequestError, match="請求被拒絕") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    message = excinfo.value.message
    assert len(message) < 400
    assert "E" * 300 in message


# --- list_models: auth error and cancel before send ----------------------------


def test_list_models_unauthorized_raises_auth_error(fake: FakeLLM) -> None:
    fake.respond(error_response(401, "no key"))
    client = LlmClient(fake.config())
    with pytest.raises(LlmAuthError, match="授權失敗"):
        client.list_models()
    assert len(fake.requests) == 1


def test_list_models_cancelled_before_send_reaches_no_server(fake: FakeLLM) -> None:
    cancel = threading.Event()
    cancel.set()
    client = LlmClient(fake.config())
    with pytest.raises(LlmCancelled, match="被使用者取消"):
        client.list_models(cancel=cancel)
    assert fake.requests == []
