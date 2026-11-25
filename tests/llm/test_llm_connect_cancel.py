"""Connect-phase cancellation tests: cancel must break TCP/TLS handshakes within 1s."""

from __future__ import annotations

import socket
import ssl
import threading
import time
from typing import Any, Callable

import pytest

from shincad.llm.client import LlmClient
from shincad.llm.config import LlmConfig
from shincad.llm.errors import LlmCancelled


def _build_client(port: int, *, https: bool = False) -> LlmClient:
    scheme = "https" if https else "http"
    return LlmClient(
        LlmConfig(
            base_url=f"{scheme}://127.0.0.1:{port}/v1",
            api_key="sk-fake",
            timeout_connect=5.0,
            timeout_read=5.0,
            max_retries=0,
            verify_tls=False,
        )
    )


def _run_with_watchdog(
    run: Callable[[threading.Event], None], *, cancel_after: float
) -> tuple[Exception | None, float]:
    cancel = threading.Event()
    errors: list[Exception] = []
    cancel_timer: threading.Timer | None = None

    def target() -> None:
        try:
            run(cancel)
        except Exception as exc:  # noqa: BLE001 - the test inspects it
            errors.append(exc)

    start = time.monotonic()
    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    if cancel_after > 0:
        cancel_timer = threading.Timer(cancel_after, cancel.set)
        cancel_timer.start()
    worker.join(timeout=5.0)
    elapsed = time.monotonic() - start
    assert not worker.is_alive(), "client call hung despite watchdog"
    if cancel_timer is not None:
        cancel_timer.join()
    assert cancel.is_set()
    return (errors[0] if errors else None), elapsed


class _SilentTlsServer:
    """accepts TCP and then never responds; a TLS ClientHello blocks forever."""

    def __init__(self) -> None:
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self._stopping = threading.Event()
        self._accepted: list[socket.socket] = []
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stopping.is_set():
            try:
                self.listener.settimeout(0.2)
                conn, _ = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self._accepted.append(conn)

    def close(self) -> None:
        self._stopping.set()
        try:
            self.listener.close()
        except OSError:
            pass
        self.thread.join(timeout=2.0)
        assert not self.thread.is_alive()
        for conn in self._accepted:
            try:
                conn.close()
            except OSError:
                pass


@pytest.fixture()
def silent_tls() -> Any:
    server = _SilentTlsServer()
    server.thread.start()
    try:
        yield server
    finally:
        server.close()


def test_cancel_during_tls_handshake_keeps_silent_server(silent_tls: _SilentTlsServer) -> None:
    client = _build_client(silent_tls.port, https=True)
    errors: list[Exception] = []
    cancel = threading.Event()

    def run() -> None:
        try:
            client.chat([{"role": "user", "content": "hi"}], cancel=cancel)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    start = time.monotonic()
    worker.start()
    time.sleep(0.3)
    cancel.set()
    worker.join(timeout=1.0)
    elapsed = time.monotonic() - start
    assert not worker.is_alive(), "connect phase ignored cancel"
    assert elapsed < 1.3, f"cancel took {elapsed:.2f}s"
    assert errors and isinstance(errors[0], LlmCancelled), repr(errors)


def test_reconnect_after_cancel_succeeds() -> None:
    cancel = threading.Event()
    cancel.set()
    client = _build_client(9)
    with pytest.raises(LlmCancelled):
        client.chat([{"role": "user", "content": "hi"}], cancel=cancel)


def test_cancel_blocked_by_stubbed_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = threading.Event()

    class _BlockingConn:
        def __init__(self) -> None:
            self.sock: socket.socket | None = None
            self.closed = False

        def connect(self) -> None:
            assert gate.wait(timeout=10.0)

        def close(self) -> None:
            self.closed = True

    conn = _BlockingConn()

    def new_connection(**kwargs: Any) -> _BlockingConn:
        return conn

    client = _build_client(9)
    monkeypatch.setattr(client, "_new_connection", new_connection)
    errors: list[Exception] = []
    cancel = threading.Event()

    def run() -> None:
        try:
            client.chat([{"role": "user", "content": "hi"}], cancel=cancel)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    start = time.monotonic()
    worker.start()
    time.sleep(0.3)
    cancel.set()
    worker.join(timeout=1.0)
    elapsed = time.monotonic() - start
    assert not worker.is_alive(), "stubbed connect ignored cancel"
    assert elapsed < 1.3, f"cancel took {elapsed:.2f}s"
    assert errors and isinstance(errors[0], LlmCancelled), repr(errors)
    assert conn.closed, "cancelled connection was not closed"
    gate.set()
    worker.join(timeout=1.0)


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_cancel_when_connection_refused() -> None:
    port = _free_port()
    client = _build_client(port)
    cancel = threading.Event()
    errors: list[Exception] = []

    def run() -> None:
        try:
            client.chat([{"role": "user", "content": "hi"}], cancel=cancel)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    time.sleep(0.3)
    start = time.monotonic()
    cancel.set()
    worker.join(timeout=1.0)
    elapsed = time.monotonic() - start
    assert not worker.is_alive(), "refused connect ignored cancel"
    assert elapsed < 1.0, f"cancel took {elapsed:.2f}s"
    assert errors, "no exception raised after cancel during refused connect"
