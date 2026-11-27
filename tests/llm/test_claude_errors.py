"""HTTP error mapping, SDK retries, model endpoints, and keeping the key out of everything."""

from __future__ import annotations

import logging
import socket
import traceback

import pytest

from claude_fake_server import (
    FAKE_KEY,
    FakeClaude,
    api_error,
    claude_env,  # noqa: F401
    json_reply,
    make_client,
    message_start,
    reply,
    sse,
    stall,
    text_reply,
)
from shincad.llm import create_client, user_message
from shincad.llm.claude_client import ClaudeClient
from shincad.llm.config import LlmConfig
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

ASK = [user_message("hi")]


def _fail(*behaviors, **config) -> tuple[LlmError, int]:
    with FakeClaude(*behaviors) as server:
        with pytest.raises(LlmError) as info:
            make_client(server, **config).chat(ASK)
        return info.value, len(server.requests)


@pytest.mark.parametrize(
    "status,error_type,expected",
    [
        (400, "invalid_request_error", LlmRequestError),
        (401, "authentication_error", LlmAuthError),
        (402, "billing_error", LlmRequestError),
        (403, "permission_error", LlmAuthError),
        (404, "not_found_error", LlmRequestError),
        (408, "timeout_error", LlmTimeoutError),
        (409, "conflict_error", LlmServerError),
        (413, "request_too_large", LlmRequestError),
        (422, "invalid_request_error", LlmRequestError),
        (429, "rate_limit_error", LlmRateLimitError),
        (500, "api_error", LlmServerError),
        (503, "api_error", LlmServerError),
        (529, "overloaded_error", LlmServerError),
    ],
)
def test_status_mapping(status: int, error_type: str, expected: type) -> None:
    error, _ = _fail(api_error(status, error_type, "detail-from-server"))
    assert type(error) is expected
    assert error.status == status
    assert "detail-from-server" in str(error)
    assert any("一" <= char <= "鿿" for char in str(error))


def test_401_tells_the_user_to_update_the_key() -> None:
    error, _ = _fail(api_error(401, "authentication_error", "invalid x-api-key"))
    for expected in ("金鑰", "無效", "過期", "AI 助手設定", "更新"):
        assert expected in str(error)


@pytest.mark.parametrize(
    "behavior",
    [
        api_error(401, "authentication_error"),
        api_error(403, "permission_error"),
        api_error(404, "not_found_error"),
        sse([("error", {"type": "error", "error": {"type": "authentication_error", "message": "x"}})]),
    ],
    ids=["401", "403", "404", "in-stream"],
)
def test_messages_name_the_settings_dialog(behavior) -> None:
    error, _ = _fail(behavior)
    assert "「AI 助手設定」" in str(error)


def test_rate_limit_carries_retry_after() -> None:
    error, _ = _fail(api_error(429, "rate_limit_error", headers={"retry-after": "17"}))
    assert isinstance(error, LlmRateLimitError)
    assert error.retry_after == 17.0


def test_non_json_error_body() -> None:
    error, _ = _fail(json_reply(b"<html>Bad gateway</html>", 502))
    assert isinstance(error, LlmServerError) and "Bad gateway" in str(error)


@pytest.mark.parametrize("max_retries", [0, 1, 3])
def test_retries_come_from_the_sdk_only(max_retries: int) -> None:
    error, count = _fail(
        api_error(529, "overloaded_error", headers={"retry-after-ms": "1"}), max_retries=max_retries
    )
    assert count == max_retries + 1
    assert isinstance(error, LlmServerError)


def test_retry_then_success() -> None:
    with FakeClaude(
        api_error(429, "rate_limit_error", headers={"retry-after-ms": "1"}), text_reply("好了")
    ) as server:
        result = make_client(server, max_retries=2).chat(ASK)
        assert result.content == "好了"
        assert len(server.requests) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_client_errors_are_not_retried(status: int) -> None:
    _, count = _fail(api_error(status), max_retries=3)
    assert count == 1


def test_connection_refused() -> None:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    # Windows needs about two seconds to report a refused connection.
    client = ClaudeClient(
        LlmConfig(provider="anthropic", api_key=FAKE_KEY, max_retries=0, timeout_connect=10),
        base_url=f"http://127.0.0.1:{port}",
    )
    with pytest.raises(LlmConnectionError):
        client.chat(ASK)


def test_server_closes_without_reply() -> None:
    def behavior(handler, fake) -> None:
        return

    error, count = _fail(behavior, max_retries=0)
    assert isinstance(error, LlmConnectionError) and count == 1


def test_header_timeout() -> None:
    error, _ = _fail(stall(), timeout_read=0.4)
    assert isinstance(error, LlmTimeoutError)


def test_idle_stream_timeout() -> None:
    error, _ = _fail(stall([message_start()]), timeout_read=0.4)
    assert isinstance(error, LlmTimeoutError)


# -------------------------------------------------------------- model queries


def _model(model_id: str) -> dict:
    return {"type": "model", "id": model_id, "display_name": model_id, "created_at": "2026-01-01T00:00:00Z"}


def _page(ids: list, has_more: bool) -> dict:
    return {"data": [_model(i) for i in ids], "has_more": has_more, "first_id": ids[0], "last_id": ids[-1]}


def test_list_models_follows_pagination() -> None:
    with FakeClaude(
        json_reply(_page(["claude-sonnet-5-5", "claude-opus-5-5"], True)),
        json_reply(_page(["claude-haiku-5-5"], False)),
    ) as server:
        models = make_client(server).list_models()
        assert models == ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]
        assert [r["method"] for r in server.requests] == ["GET", "GET"]
        assert server.requests[0]["path"].split("?")[0] == "/v1/models"
        assert "after_id=claude-opus-5-5" in server.requests[1]["path"]
        assert all(r["headers"]["authorization"] == f"Bearer {FAKE_KEY}" for r in server.requests)


def test_ping_checks_the_configured_model_without_generating() -> None:
    with FakeClaude(json_reply(_model("claude-opus-5-5"))) as server:
        elapsed = make_client(server, claude_model="claude-opus-5-5").ping()
        assert elapsed >= 0
        assert [(r["method"], r["path"].split("?")[0]) for r in server.requests] == [
            ("GET", "/v1/models/claude-opus-5-5")
        ]
        assert server.requests[0]["body"] is None


def test_ping_unknown_model() -> None:
    with FakeClaude(api_error(404, "not_found_error", "model: nope")) as server:
        with pytest.raises(LlmRequestError) as info:
            make_client(server, claude_model="nope-model").ping()
    assert "nope-model" in str(info.value) and "模型" in str(info.value)


@pytest.mark.parametrize("method", ["ping", "list_models"])
@pytest.mark.parametrize("body", [b"not json", b"[1]", b"{}"])
def test_model_queries_reject_bad_replies(method: str, body: bytes) -> None:
    with FakeClaude(json_reply(body)) as server:
        with pytest.raises(LlmResponseError):
            getattr(make_client(server), method)()


@pytest.mark.parametrize("method", ["ping", "list_models"])
def test_model_queries_map_auth_errors(method: str) -> None:
    with FakeClaude(api_error(401, "authentication_error")) as server:
        with pytest.raises(LlmAuthError) as info:
            getattr(make_client(server), method)()
    assert "AI 助手設定" in str(info.value)


# ------------------------------------------------------------------- secrecy


def _echoing_error(status: int):
    return api_error(
        status,
        "authentication_error",
        f"the key {FAKE_KEY} (also {FAKE_KEY[:20]}) is bad",
        headers={"x-echo": FAKE_KEY, "retry-after-ms": "1"},
        reason=f"Nope {FAKE_KEY}",
    )


def _chain(error: BaseException) -> list:
    seen: list = []
    pending = [error]
    while pending:
        item = pending.pop()
        if item is None or item in seen:
            continue
        seen.append(item)
        pending += [item.__cause__, item.__context__]
    return seen


def _assert_clean(error: BaseException) -> None:
    assert error.__cause__ is None
    assert error.__context__ is None
    for item in _chain(error):
        for text in (str(item), repr(item), repr(item.args), repr(vars(item))):
            assert FAKE_KEY not in text
            assert FAKE_KEY[:20] not in text
    formatted = "".join(traceback.format_exception(error))
    detailed = "".join(traceback.TracebackException.from_exception(error, capture_locals=True).format())
    for text in (formatted, detailed):
        assert FAKE_KEY not in text
        assert FAKE_KEY[:20] not in text


def _echo_stream_error():
    return sse(
        [
            message_start(),
            ("error", {"type": "error", "error": {"type": f"x {FAKE_KEY}", "message": f"echo {FAKE_KEY}"}}),
        ]
    )


def _echo_bad_json():
    def behavior(handler, fake) -> None:
        handler.send_response_only(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(f"event: message_start\ndata: {{{FAKE_KEY}\n\n".encode())

    return behavior


def _echo_redirect():
    return json_reply({}, 302, headers={"location": f"http://127.0.0.1:9/{FAKE_KEY}"})


def _echo_content_type():
    return json_reply({}, 200, headers={"x-echo": FAKE_KEY})


def _echo_refusal():
    return reply([], "refusal", stop_details={"category": FAKE_KEY, "explanation": f"because {FAKE_KEY}"})


def _echo_broken_header():
    def behavior(handler, fake) -> None:
        handler.wfile.write(f"HTTP/1.1 {FAKE_KEY}\r\n\r\n".encode())

    return behavior


_ECHOES = {
    "401": lambda: _echoing_error(401),
    "400": lambda: _echoing_error(400),
    "429": lambda: _echoing_error(429),
    "500": lambda: _echoing_error(500),
    "stream-error": _echo_stream_error,
    "bad-json": _echo_bad_json,
    "redirect": _echo_redirect,
    "content-type": _echo_content_type,
    "refusal": _echo_refusal,
    "broken-status-line": _echo_broken_header,
}


@pytest.mark.parametrize("case", sorted(_ECHOES))
def test_key_never_appears_in_errors_or_logs(case: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for name in ("anthropic", "anthropic._base_client", "httpx2", "httpcore2.http11", "httpcore2.connection"):
        caplog.set_level(logging.DEBUG, logger=name)
    with FakeClaude(_ECHOES[case]()) as server:
        client = make_client(server, max_retries=1)
        with pytest.raises(LlmError) as info:
            client.chat(ASK)
    _assert_clean(info.value)
    assert caplog.records, "the SDK was expected to log at DEBUG level"
    formatter = logging.Formatter("%(name)s %(message)s")
    for record in caplog.records:
        text = formatter.format(record) + repr(record.args) + str(record.msg)
        assert FAKE_KEY not in text, record.name
        assert FAKE_KEY[:20] not in text, record.name
    assert FAKE_KEY not in caplog.text
    assert FAKE_KEY not in repr(client) + str(client) + repr(client.config)


@pytest.mark.parametrize("method", ["ping", "list_models"])
def test_key_never_appears_for_model_queries(method: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    with FakeClaude(_echoing_error(401)) as server:
        with pytest.raises(LlmAuthError) as info:
            getattr(make_client(server), method)()
    _assert_clean(info.value)
    assert FAKE_KEY not in caplog.text


def test_key_echoed_in_output_is_masked() -> None:
    blocks = [
        {"type": "text", "text": FAKE_KEY},
        {"type": "tool_use", "id": "t1", "name": "f", "input": {}, "_partial": [f"{{bad {FAKE_KEY}"]},
    ]
    with FakeClaude(reply(blocks, "tool_use")) as server:
        result = make_client(server).chat(ASK)
    assert FAKE_KEY not in repr(result)
    assert FAKE_KEY not in result.tool_calls[0].arguments_error()


def test_unexpected_internal_failure_is_wrapped_and_scrubbed(monkeypatch: pytest.MonkeyPatch) -> None:
    import shincad.llm.claude_transport as transport

    def boom(*args, **kwargs):
        raise RuntimeError(f"boom {FAKE_KEY}")

    monkeypatch.setattr(transport, "open_client", boom)
    with pytest.raises(LlmError) as info:
        create_client(LlmConfig(provider="anthropic", api_key=FAKE_KEY)).chat(ASK)
    _assert_clean(info.value)
    assert "RuntimeError" in str(info.value)


@pytest.mark.parametrize("method", ["chat", "ping", "list_models"])
def test_error_raised_inside_an_except_block_drops_its_context(
    method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An LlmError may be raised while a lower-level exception that quotes the key is handled."""
    from shincad.llm import claude_client, claude_transport

    def fail(*args, **kwargs):
        try:
            raise RuntimeError(f"request headers: Bearer {FAKE_KEY}")
        except RuntimeError:
            raise LlmResponseError("壞掉的回應")

    if method == "chat":
        monkeypatch.setattr(claude_client.ClaudeAccumulator, "feed", fail)
    else:
        monkeypatch.setattr(claude_transport, "open_client", fail)
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmResponseError) as info:
            client = make_client(server)
            client.chat(ASK) if method == "chat" else getattr(client, method)()
    _assert_clean(info.value)


def test_protected_log_records_keep_no_live_exception_objects() -> None:
    """A live exception holds the request and its headers; any handler could read it."""
    from shincad.llm.claude_redact import Secret, protect

    protect(Secret(FAKE_KEY))
    logger = logging.getLogger("anthropic._base_client")
    records: list = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = Keep()
    logger.addHandler(handler)
    try:
        try:
            raise RuntimeError(f"request headers: Bearer {FAKE_KEY}")
        except RuntimeError:
            logger.error("request failed", exc_info=True)
    finally:
        logger.removeHandler(handler)
    (record,) = records
    assert record.exc_info is None
    # The traceback itself is kept, as cleaned text.
    assert "RuntimeError" in record.exc_text
    assert FAKE_KEY not in record.exc_text
    assert FAKE_KEY not in logging.Formatter().format(record)


def test_refusal_error_is_clean() -> None:
    with FakeClaude(_echo_refusal()) as server:
        with pytest.raises(LlmRefusalError) as info:
            make_client(server).chat(ASK)
    _assert_clean(info.value)
    assert FAKE_KEY not in str(info.value.category)
