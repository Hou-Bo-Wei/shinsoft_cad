"""Idle-watch tests: only the wait for server data counts toward timeout_read.

timeout_read applies to server silence; the time the consumer spends
processing events between pulls must not accrue toward it.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Iterator

import pytest

from shincad.llm.client import LlmClient
from shincad.llm.errors import LlmCancelled, LlmTimeoutError
from shincad.llm.types import StreamEvent, TextDelta

from test_llm_stream import FakeStreamServer, done_event, sse_lines, text_event  # type: ignore[import]
from test_llm_stream import fake as fake_fixture  # re-exported below under its canonical name

fake = fake_fixture


def test_consumer_dwell_does_not_clock_idle(fake: FakeStreamServer) -> None:
    """timeout_read=0.5, consumer dwell between events 0.8s: must complete."""
    chunks = sse_lines([text_event("您好"), text_event("！"), done_event()])
    fake.respond(lambda h: h._chunk_out(chunks))
    client = LlmClient(fake.config(timeout_read=0.5))
    stream: Iterator[StreamEvent] = client.stream([{"role": "user", "content": "hi"}])
    start = time.monotonic()
    collected = ""
    for ev in stream:
        if isinstance(ev, TextDelta):
            collected += ev.text
            time.sleep(0.8)  # dwell between pulls would blow a naive idle clock
    elapsed = time.monotonic() - start
    assert collected == "您好！"
    assert elapsed >= 1.5, f"expected the dwell time to be spent; {elapsed=:.2f}"


def test_server_silence_times_out(fake: FakeStreamServer) -> None:
    """Server writes headers then stays silent past timeout_read: LlmTimeoutError."""

    def stall(handler: Any) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        time.sleep(1.2)  # no chunk at all
        try:
            handler.close_connection = True
            handler.wfile.close()
        except OSError:
            pass

    fake.respond(stall)
    client = LlmClient(fake.config(timeout_read=0.4))
    with pytest.raises(LlmTimeoutError, match="伺服器超過"):
        list(client.stream([{"role": "user", "content": "hi"}]))


def test_cancel_during_consumer_dwell(fake: FakeStreamServer) -> None:
    """Cancel while the consumer processes an event: surfaced on the next pull."""
    chunks = sse_lines([text_event("1"), text_event("2"), text_event("3"), done_event()])
    fake.respond(lambda h: h._chunk_out(chunks))
    cancel = threading.Event()
    client = LlmClient(fake.config(timeout_read=10.0))
    stream = client.stream([{"role": "user", "content": "hi"}], cancel=cancel)
    got = 0
    raised: list[BaseException] = []
    start = time.monotonic()
    try:
        for _ev in stream:
            got += 1
            if got == 1:
                cancel.set()
                time.sleep(0.8)  # dwell well past the tick size
    except BaseException as exc:  # noqa: BLE001 - test asserts on the type
        raised.append(exc)
    elapsed = time.monotonic() - start
    assert got >= 1
    assert raised and isinstance(raised[0], LlmCancelled), repr(raised)
    assert elapsed < 2.0, f"cancel surfaced too late: {elapsed=:.2f}"
