"""Real TLS through the cancellable sockets, with a throwaway CA made by openssl."""

from __future__ import annotations

import shutil
import ssl
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from claude_fake_server import (
    FakeClaude,
    block_events,
    claude_env,  # noqa: F401
    make_client,
    message_start,
    stall,
    text_reply,
)
from shincad.llm import claude_transport, user_message
from shincad.llm.errors import LlmCancelled, LlmTimeoutError, LlmTlsError

_OPENSSL = shutil.which("openssl")
pytestmark = pytest.mark.skipif(_OPENSSL is None, reason="openssl executable not found")

ASK = [user_message("hi")]


def _openssl(folder: Path, *args: str) -> None:
    subprocess.run([_OPENSSL, *args], cwd=folder, check=True, capture_output=True, timeout=60)


@pytest.fixture(scope="module")
def certificates(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("tls")
    _openssl(
        folder, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem",
        "-days", "2", "-subj", "/CN=ShinCAD Test CA", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
    )
    for name, subject_alt in (("good", "IP:127.0.0.1"), ("wrongname", "DNS:other.invalid")):
        (folder / f"{name}.ext").write_text(
            f"subjectAltName={subject_alt}\nbasicConstraints=CA:FALSE\n"
            "extendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
            "authorityKeyIdentifier=keyid\nsubjectKeyIdentifier=hash\n",
            encoding="ascii",
        )
        _openssl(
            folder, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}.key",
            "-out", f"{name}.csr", "-subj", f"/CN={name}",
        )
        _openssl(
            folder, "x509", "-req", "-in", f"{name}.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-CAcreateserial", "-out", f"{name}.pem", "-days", "2", "-extfile", f"{name}.ext",
        )
    return folder


def _server_context(folder: Path, name: str = "good") -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / f"{name}.pem", folder / f"{name}.key")
    return context


def _trust_test_ca(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    """Add the test CA to the same kind of context production uses on this platform."""
    import httpcore2
    import httpx2

    context = httpcore2.default_ssl_context(_trust_env=False)
    context.load_verify_locations(cafile=str(folder / "ca.pem"))
    real = httpx2.HTTPTransport
    monkeypatch.setattr(
        claude_transport.httpx2,
        "HTTPTransport",
        lambda **kwargs: real(verify=context, **kwargs),
    )


def test_untrusted_certificate_is_rejected_by_the_system_check(certificates: Path) -> None:
    with FakeClaude(text_reply(), tls=_server_context(certificates)) as server:
        with pytest.raises(LlmTlsError) as info:
            make_client(server, max_retries=2, verify_tls=False).chat(ASK)
        assert server.requests == []
    assert info.value.__context__ is None


def test_wrong_host_name_is_rejected(certificates: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _trust_test_ca(monkeypatch, certificates)
    with FakeClaude(text_reply(), tls=_server_context(certificates, "wrongname")) as server:
        with pytest.raises(LlmTlsError):
            make_client(server).chat(ASK)
        assert server.requests == []


def test_large_request_and_reply_over_tls(certificates: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _trust_test_ca(monkeypatch, certificates)
    question = "問" * 700_000
    answer = "答" * 60_000
    with FakeClaude(text_reply(answer), tls=_server_context(certificates)) as server:
        result = make_client(server).chat([user_message(question)])
        assert server.requests[0]["body"]["messages"][0]["content"][0]["text"] == question
    assert result.content == answer


@pytest.mark.parametrize("prefix", [None, "stream"])
def test_cancel_and_timeout_over_tls(
    certificates: Path, monkeypatch: pytest.MonkeyPatch, prefix: Any
) -> None:
    _trust_test_ca(monkeypatch, certificates)
    events = None
    if prefix:
        events = [message_start()] + block_events(0, {"type": "text", "text": "x", "_no_stop": True})
    with FakeClaude(stall(events), tls=_server_context(certificates)) as server:
        cancel = threading.Event()
        threading.Thread(
            target=lambda: server.stalled.wait(10) and (time.sleep(0.2), cancel.set()), daemon=True
        ).start()
        with pytest.raises(LlmCancelled):
            make_client(server, timeout_read=30).chat(ASK, cancel=cancel)
        assert server.client_closed.wait(2.0)
    with FakeClaude(stall(events), tls=_server_context(certificates)) as server:
        with pytest.raises(LlmTimeoutError):
            make_client(server, timeout_read=0.4).chat(ASK)
