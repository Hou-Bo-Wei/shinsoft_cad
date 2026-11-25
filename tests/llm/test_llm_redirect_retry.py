"""3xx handling and Retry-After sanitization tests."""

from __future__ import annotations

import pytest

import shincad.llm.client as llm_client
from shincad.llm.client import LlmClient, parse_retry_after
from shincad.llm.errors import LlmRateLimitError, LlmRequestError

from test_llm_client import (  # reuse shared fake-server helpers
    FakeLLM,
    error_response,
    fake,
    reply,
)


def _client(server: FakeLLM, **overrides: object) -> LlmClient:
    return LlmClient(server.config(**overrides))


# ---------------------------------------------------------------- 3xx


def test_chat_301_with_location_is_request_error(fake: FakeLLM) -> None:
    fake.respond(
        lambda req: {"status": 301, "body": {"moved": True}, "headers": {"Location": "https://settings.example.test/v1"}}
    )
    client = _client(fake)
    with pytest.raises(LlmRequestError, match="重新導向") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert "Location：https://settings.example.test/v1" in excinfo.value.message


def test_chat_302_without_location(fake: FakeLLM) -> None:
    fake.respond(lambda req: {"status": 302, "body": None})
    client = _client(fake)
    with pytest.raises(LlmRequestError, match="重新導向"):
        client.chat([{"role": "user", "content": "hi"}])


def test_list_models_301_with_location(fake: FakeLLM) -> None:
    fake.respond(
        lambda req: {"status": 301, "body": None, "headers": {"Location": "/v1b/models"}}
    )
    client = _client(fake)
    with pytest.raises(LlmRequestError, match="重新導向") as excinfo:
        client.list_models()
    assert excinfo.value.status == 301


def test_redirect_location_hides_key(fake: FakeLLM) -> None:
    key = "sk-test-SECRET-123"
    fake.respond(
        lambda req: {"status": 301, "body": None, "headers": {"Location": f"https://other.test/v1?key={key}"}}
    )
    client = _client(fake)
    with pytest.raises(LlmRequestError, match="重新導向") as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert key not in excinfo.value.message


def test_ping_3xx_is_request_error(fake: FakeLLM) -> None:
    fake.respond(lambda req: {"status": 308, "body": None, "headers": {"Location": "/v1/elsewhere"}})
    client = _client(fake)
    with pytest.raises(LlmRequestError, match="重新導向"):
        client.ping()


# ------------------------------------------------- Retry-After sanitization


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("-3", 0.0),
        ("nan", None),
        ("inf", None),
        ("999", 30.0),
        ("0", 0.0),
        ("1.5", 1.5),
    ],
)
def test_parse_retry_after_sanitized(raw: str, expected: float | None) -> None:
    headers = {"Retry-After": raw}
    assert parse_retry_after(headers) == expected


def test_rate_limit_error_retry_after_never_invalid(fake: FakeLLM) -> None:
    fake.respond(error_response(429, "limited", {"Retry-After": "-3"}))
    client = _client(fake)
    with pytest.raises(LlmRateLimitError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.retry_after == 0.0


def test_503_uses_retry_after(fake: FakeLLM, monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    real_sleep = llm_client.time.sleep
    monkeypatch.setattr(
        llm_client.time, "sleep", lambda s: (waits.append(s), real_sleep(min(s, 0.2)))
    )
    fake.respond(
        error_response(503, "catch-1", {"Retry-After": "0.5"}),
        reply("after-503"),
    )
    client = _client(fake, max_retries=1, retry_backoff=0.01)
    assert client.chat([{"role": "user", "content": "hi"}]).content == "after-503"
    assert waits == [pytest.approx(0.5)]


def test_retry_after_zero_waits_zero(fake: FakeLLM, monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", waits.append)
    fake.respond(
        error_response(503, "catch-1", {"Retry-After": "0"}),
        reply("zero-wait"),
    )
    client = _client(fake, max_retries=1, retry_backoff=5.0)
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.content == "zero-wait"
    assert waits == []
