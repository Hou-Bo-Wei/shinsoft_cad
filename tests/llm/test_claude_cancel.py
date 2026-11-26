"""Cancellation within about a second in every phase, with nothing left behind."""

from __future__ import annotations

import socket
import threading
import time
from typing import Callable

import pytest

from claude_fake_server import (
    FAKE_KEY,
    FakeClaude,
    api_error,
    block_events,
    claude_env,  # noqa: F401
    make_client,
    message_start,
    stall,
    text_reply,
)
from shincad.llm import TextDelta, claude_transport, user_message
from shincad.llm.claude_client import ClaudeClient
from shincad.llm.config import LlmConfig
from shincad.llm.errors import LlmCancelled

ASK = [user_message("hi")]
LIMIT = 1.0


def _call(client: ClaudeClient, method: str, cancel: threading.Event) -> None:
    if method == "chat":
        client.chat(ASK, cancel=cancel)
    elif method == "stream":
        list(client.stream(ASK, cancel=cancel))
    else:
        getattr(client, method)(cancel=cancel)


def _cancel_after(run: Callable[[threading.Event], None], ready: threading.Event | None = None) -> float:
    """Run in a worker, cancel it once it is blocked, and return the reaction time."""
    cancel = threading.Event()
    outcome: list = []

    def target() -> None:
        try:
            run(cancel)
            outcome.append(None)
        except BaseException as exc:  # noqa: BLE001 - inspected below
            outcome.append(exc)

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    if ready is not None:
        assert ready.wait(5.0), "request never reached the server"
    time.sleep(0.25)
    assert worker.is_alive(), f"call finished before cancel: {outcome}"
    started = time.monotonic()
    cancel.set()
    worker.join(5.0)
    elapsed = time.monotonic() - started
    assert not worker.is_alive(), "call hung after cancel"
    assert isinstance(outcome[0], LlmCancelled), repr(outcome[0])
    assert outcome[0].__context__ is None and outcome[0].__cause__ is None
    return elapsed


def _assert_no_new_threads(before: set) -> None:
    deadline = time.monotonic() + 3.0
    while True:
        extra = {t for t in threading.enumerate() if t not in before and t.is_alive()}
        if not extra or time.monotonic() > deadline:
            assert not extra, [t.name for t in extra]
            return
        time.sleep(0.02)


@pytest.mark.parametrize("method", ["chat", "stream", "ping", "list_models"])
def test_cancel_while_waiting_for_headers(method: str) -> None:
    before = set(threading.enumerate())
    with FakeClaude(stall()) as server:
        client = make_client(server, max_retries=2, timeout_read=60)
        elapsed = _cancel_after(lambda c: _call(client, method, c), server.stalled)
        assert elapsed < LIMIT
        assert server.client_closed.wait(2.0), "client socket was left open"
        assert len(server.requests) == 1
    _assert_no_new_threads(before)


def test_cancel_on_stalled_stream() -> None:
    prefix = [message_start()] + block_events(0, {"type": "text", "text": "開始", "_no_stop": True})
    before = set(threading.enumerate())
    with FakeClaude(stall(prefix)) as server:
        client = make_client(server, max_retries=2, timeout_read=60)
        received: list = []

        def run(cancel: threading.Event) -> None:
            for event in client.stream(ASK, cancel=cancel):
                received.append(event)

        elapsed = _cancel_after(run, server.stalled)
        assert elapsed < LIMIT
        assert server.client_closed.wait(2.0)
        assert "".join(e.text for e in received if isinstance(e, TextDelta)) == "開始"
    _assert_no_new_threads(before)


def test_cancel_during_a_stalled_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server accepts the connection but never reads the request."""
    blocked = threading.Event()
    sockets: list = []

    class SmallSends(socket.socket):
        # Windows loopback takes one send of any size, so the upload would never block;
        # a real link accepts a large body a piece at a time.
        def send(self, data, *flags):
            try:
                return super().send(data[:65536], *flags)
            except BlockingIOError:
                blocked.set()
                raise

    open_socket = claude_transport._Backend._open_socket

    def open_small(backend, *args):
        sock = SmallSends(fileno=open_socket(backend, *args).detach())
        sock.setblocking(False)
        sockets.append(sock)
        return sock

    monkeypatch.setattr(claude_transport._Backend, "_open_socket", open_small)
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    accepted: list = []

    def accept() -> None:
        accepted.append(listener.accept()[0])

    acceptor = threading.Thread(target=accept, daemon=True)
    acceptor.start()
    try:
        before = set(threading.enumerate())
        client = ClaudeClient(
            LlmConfig(provider="anthropic", api_key=FAKE_KEY, max_retries=2, timeout_read=60),
            base_url=f"http://127.0.0.1:{listener.getsockname()[1]}",
        )
        question = [user_message("x" * 4_000_000)]
        assert _cancel_after(lambda c: client.chat(question, cancel=c), blocked) < LIMIT
        assert len(sockets) == 1 and sockets[0].fileno() == -1
        _assert_no_new_threads(before | {acceptor})
    finally:
        for sock in sockets + accepted:
            sock.close()
        listener.close()
        acceptor.join(2.0)


def test_cancel_between_events_stops_the_stream() -> None:
    with FakeClaude(text_reply("一二三四五六七八九十" * 5)) as server:
        cancel = threading.Event()
        received: list = []
        with pytest.raises(LlmCancelled):
            for event in make_client(server).stream(ASK, cancel=cancel):
                received.append(event)
                cancel.set()
        assert len(received) == 1


def test_abandoned_stream_closes_the_socket() -> None:
    prefix = [message_start()] + block_events(0, {"type": "text", "text": "開始", "_no_stop": True})
    with FakeClaude(stall(prefix)) as server:
        stream = make_client(server).stream(ASK)
        assert isinstance(next(stream), TextDelta)
        stream.close()
        assert server.client_closed.wait(2.0)


@pytest.mark.parametrize("header", [{"retry-after": "30"}, {"retry-after": "100000"}, {}])
def test_cancel_during_retry_wait(header: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("anthropic._base_client.INITIAL_RETRY_DELAY", 30.0)
    monkeypatch.setattr("anthropic._base_client.MAX_RETRY_DELAY", 30.0)
    before = set(threading.enumerate())
    answered = threading.Event()
    behavior = api_error(529, "overloaded_error", headers=header)

    def once(handler, fake) -> None:
        behavior(handler, fake)
        answered.set()

    with FakeClaude(once) as server:
        client = make_client(server, max_retries=3)
        assert _cancel_after(lambda c: _call(client, "chat", c), answered) < LIMIT
        assert len(server.requests) == 1
    _assert_no_new_threads(before)


def test_retry_wait_is_capped() -> None:
    waits: list = []

    class Recorder(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            return False

    with FakeClaude(api_error(429, "rate_limit_error", headers={"retry-after": "100000"}), text_reply()) as server:
        make_client(server, max_retries=1).chat(ASK, cancel=Recorder())
    assert waits and max(waits) <= 60


def test_cancel_during_tls_handshake() -> None:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    accepted: list = []
    ready = threading.Event()

    def accept() -> None:
        conn, _ = listener.accept()
        accepted.append(conn)
        ready.set()

    acceptor = threading.Thread(target=accept, daemon=True)
    acceptor.start()
    try:
        before = set(threading.enumerate())
        client = ClaudeClient(
            LlmConfig(provider="anthropic", api_key=FAKE_KEY, max_retries=2, timeout_connect=60),
            base_url=f"https://127.0.0.1:{listener.getsockname()[1]}",
        )
        assert _cancel_after(lambda c: _call(client, "chat", c), ready) < LIMIT
        conn = accepted[0]
        conn.settimeout(2.0)
        while True:  # drain the ClientHello until the client's close arrives
            try:
                if not conn.recv(4096):
                    break
            except ConnectionError:
                break
        _assert_no_new_threads(before | {acceptor})
    finally:
        for conn in accepted:
            conn.close()
        listener.close()
        acceptor.join(2.0)


def test_cancel_during_tcp_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list = []

    def never_connected(sock: socket.socket, timeout: float) -> bool:
        created.append(sock)
        time.sleep(timeout)
        return False

    monkeypatch.setattr(claude_transport, "_wait_connected", never_connected)
    before = set(threading.enumerate())
    with FakeClaude(text_reply()) as server:
        client = make_client(server, max_retries=2, timeout_connect=60)
        assert _cancel_after(lambda c: _call(client, "chat", c)) < LIMIT
    assert created and all(sock.fileno() == -1 for sock in created)
    _assert_no_new_threads(before)


def test_connect_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from shincad.llm.errors import LlmTimeoutError

    monkeypatch.setattr(
        claude_transport, "_wait_connected", lambda sock, timeout: time.sleep(timeout) or False
    )
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmTimeoutError):
            make_client(server, timeout_connect=0.3).chat(ASK)


def test_cancel_during_name_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    entered = threading.Event()

    def slow_lookup(*args, **kwargs):
        entered.set()
        release.wait(10)
        raise socket.gaierror("lookup finished late")

    monkeypatch.setattr(claude_transport.socket, "getaddrinfo", slow_lookup)
    client = ClaudeClient(
        LlmConfig(provider="anthropic", api_key=FAKE_KEY, max_retries=2, timeout_connect=60),
        base_url="http://localhost:9",
    )
    before = set(threading.enumerate())
    try:
        assert _cancel_after(lambda c: _call(client, "chat", c), entered) < LIMIT
    finally:
        release.set()
    _assert_no_new_threads(before)


def test_cancel_before_start_sends_nothing() -> None:
    cancel = threading.Event()
    cancel.set()
    with FakeClaude(text_reply()) as server:
        client = make_client(server)
        for method in ("chat", "stream", "ping", "list_models"):
            with pytest.raises(LlmCancelled):
                _call(client, method, cancel)
        assert server.requests == []


def test_unset_cancel_event_does_not_interfere() -> None:
    with FakeClaude(text_reply("好")) as server:
        assert make_client(server).chat(ASK, cancel=threading.Event()).content == "好"
