"""Regression tests for findings of the independent 5-1 review (client edge cases)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from shincad.llm.client import LlmClient
from shincad.llm.errors import LlmConnectionError, LlmError, LlmServerError

from test_llm_gaps import SECRET, _client, _ok_body, raw  # noqa: F401  (raw is a fixture)
from test_llm_stream import FakeStreamServer, event_json, fake as stream_fake, sse_lines  # noqa: F401


def test_list_models_close_before_reply_is_connection_error(raw: Any) -> None:
    """The internal retry signal must never escape list_models (it has no retry loop)."""
    server, holder = raw

    def bad(handler: Any) -> None:
        handler.close_connection = True
        handler.connection.close()

    holder["script"] = bad
    client = _client(server)
    with pytest.raises(LlmConnectionError, match="連線在回應前中斷") as excinfo:
        client.list_models()
    assert isinstance(excinfo.value, LlmError)
    assert SECRET not in str(excinfo.value)


@pytest.mark.parametrize("code", ["²", "٣", "9" * 5000, "12345", "-1", ""])
def test_stream_error_event_with_odd_code_does_not_raise_value_error(
    stream_fake: FakeStreamServer, code: str
) -> None:
    """str.isdigit() accepts non-ASCII digits; int() on them or on huge strings must not leak."""
    payloads = sse_lines([event_json({"error": {"message": "boom", "code": code}})])
    stream_fake.respond(lambda h: h._chunk_out(payloads))
    client = LlmClient(stream_fake.config())
    with pytest.raises(LlmServerError, match="boom") as excinfo:
        list(client.stream([{"role": "user", "content": "hi"}]))
    assert excinfo.value.status is None  # type: ignore[attr-defined]


def test_stream_error_event_ascii_code_still_maps_to_status(stream_fake: FakeStreamServer) -> None:
    payloads = sse_lines([event_json({"error": {"message": "boom", "code": "503"}})])
    stream_fake.respond(lambda h: h._chunk_out(payloads))
    client = LlmClient(stream_fake.config())
    with pytest.raises(LlmServerError) as excinfo:
        list(client.stream([{"role": "user", "content": "hi"}]))
    assert excinfo.value.status == 503  # type: ignore[attr-defined]


@pytest.mark.parametrize("encoding", ["chunked", "gzip, chunked", "identity,chunked", " Chunked "])
def test_transfer_encoding_list_with_spaces_is_chunked(raw: Any, encoding: str) -> None:
    """`Transfer-Encoding: gzip, chunked` must be framed as chunked (space after the comma)."""
    server, holder = raw
    body = _ok_body()

    def script(handler: Any) -> None:
        head = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: "
            + encoding.encode("ascii")
            + b"\r\n\r\n"
        )
        handler.wfile.write(head + f"{len(body):x}\r\n".encode("ascii") + body + b"\r\n0\r\n\r\n")
        handler.wfile.flush()

    holder["script"] = script
    result = _client(server).chat([{"role": "user", "content": "hi"}])
    assert result.content == json.loads(body)["choices"][0]["message"]["content"]
