"""Where credentials come from and where they are allowed to travel."""

from __future__ import annotations

import ssl
import sys

import pytest

from claude_fake_server import (
    FAKE_KEY,
    GATEWAY_KEY,
    OTHER_KEY,
    FakeClaude,
    claude_env,  # noqa: F401
    json_reply,
    make_client,
    text_reply,
)
from shincad.llm import ClaudeClient, LlmClient, assistant_message, keystore, user_message
from shincad.llm.config import LlmConfig
from shincad.llm.errors import LlmAuthError, LlmError, LlmRequestError, LlmTlsError

ASK = [user_message("hi")]


def _no_network(monkeypatch: pytest.MonkeyPatch) -> list:
    """Record every socket connection attempt made by either client."""
    import socket

    attempts: list = []

    def refuse(self, address):
        attempts.append(address)
        raise OSError("network disabled in this test")

    def refuse_lookup(*args, **kwargs):
        attempts.append(args)
        raise OSError("network disabled in this test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse_lookup)
    return attempts


def test_only_the_app_key_is_sent_despite_hostile_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeClaude(text_reply()) as server, FakeClaude(text_reply()) as decoy:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-FAKE-env-api-key")
        monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "FAKE-env-auth-token")
        monkeypatch.setenv("ANTHROPIC_BASE_URL", decoy.url)
        monkeypatch.setenv("SHINCAD_LLM_BASE_URL", decoy.url)
        monkeypatch.setenv(
            "ANTHROPIC_CUSTOM_HEADERS",
            "Authorization: Bearer FAKE-custom-header\nX-Api-Key: FAKE-custom-key\nX-Extra: FAKE-extra",
        )
        monkeypatch.setenv("ANTHROPIC_PROFILE", "FAKE-profile")
        monkeypatch.setenv("LITELLM_API_KEY", GATEWAY_KEY)
        monkeypatch.setenv("HTTP_PROXY", decoy.url)
        monkeypatch.setenv("ALL_PROXY", decoy.url)
        client = make_client(server)
        client.chat(ASK)
        server.behaviors = [json_reply({"data": [], "has_more": False, "first_id": None, "last_id": None})]
        client.list_models()
        assert decoy.requests == []
        assert len(server.requests) == 2
        for request in server.requests:
            headers = request["headers"]
            assert headers["authorization"] == f"Bearer {FAKE_KEY}"
            assert request["header_names"].count("authorization") == 1
            assert "x-api-key" not in headers
            assert "x-extra" not in headers
            assert "FAKE-env" not in str(headers) and "FAKE-custom" not in str(headers)
            assert GATEWAY_KEY not in str(request)


@pytest.mark.parametrize("method", ["chat", "stream", "list_models", "ping"])
def test_no_key_means_no_network(method: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-FAKE-env-api-key")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "FAKE-env-auth-token")
    monkeypatch.setenv("LITELLM_API_KEY", GATEWAY_KEY)
    with FakeClaude(text_reply()) as server:
        client = ClaudeClient(LlmConfig(), base_url=server.url)
        official = ClaudeClient(LlmConfig())
        attempts = _no_network(monkeypatch)
        for target in (client, official):
            with pytest.raises(LlmAuthError) as info:
                if method == "chat":
                    target.chat(ASK)
                elif method == "stream":
                    next(target.stream(ASK))
                else:
                    getattr(target, method)()
            assert "AI 助手設定" in str(info.value)
        assert attempts == []
        assert server.requests == []


@pytest.mark.parametrize("bad", ["sk-ant-has space", "sk-ant-line\nbreak", "sk-ant-中文", "sk-ant-\x00"])
def test_malformed_key_is_refused_without_network_or_echo(bad: str) -> None:
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmAuthError) as info:
            make_client(server, api_key=bad).chat(ASK)
        assert bad not in str(info.value)
        assert server.requests == []


def test_blank_explicit_key_counts_as_missing() -> None:
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmAuthError):
            make_client(server, api_key="   ").chat(ASK)
        assert server.requests == []


def test_gateway_key_is_refused_even_when_given_as_claude_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LITELLM_API_KEY", GATEWAY_KEY)
    with FakeClaude(text_reply()) as server:
        with pytest.raises(LlmAuthError) as info:
            make_client(server, api_key=GATEWAY_KEY).chat(ASK)
        assert GATEWAY_KEY not in str(info.value)
        assert server.requests == []


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI exists only on Windows")
def test_replaced_key_is_used_without_restarting() -> None:
    with FakeClaude(text_reply()) as server:
        client = ClaudeClient(LlmConfig(), base_url=server.url)
        keystore.save_api_key(FAKE_KEY)
        client.chat(ASK)
        keystore.save_api_key(OTHER_KEY)
        client.chat(ASK)
        keystore.delete_api_key()
        with pytest.raises(LlmAuthError):
            client.chat(ASK)
        sent = [request["headers"]["authorization"] for request in server.requests]
    assert sent == [f"Bearer {FAKE_KEY}", f"Bearer {OTHER_KEY}"]


def test_environment_key_is_resolved_per_request(monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeClaude(text_reply()) as server:
        client = ClaudeClient(LlmConfig(), base_url=server.url)
        for key in (FAKE_KEY, OTHER_KEY):
            monkeypatch.setenv("SHINCAD_ANTHROPIC_API_KEY", f"  {key}\n")
            client.chat(ASK)
        sent = [request["headers"]["authorization"] for request in server.requests]
    assert sent == [f"Bearer {FAKE_KEY}", f"Bearer {OTHER_KEY}"]


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirects_are_not_followed(status: int) -> None:
    with FakeClaude(text_reply()) as decoy:
        with FakeClaude(json_reply({}, status, headers={"location": f"{decoy.url}/v1/messages"})) as server:
            for call in (lambda c: c.chat(ASK), lambda c: c.ping(), lambda c: c.list_models()):
                with pytest.raises(LlmRequestError) as info:
                    call(make_client(server, max_retries=1))
                assert "重新導向" in str(info.value)
        assert decoy.requests == []


def test_transport_refuses_unexpected_destination_or_credentials() -> None:
    import httpx2

    from shincad.llm import claude_transport
    from shincad.llm.claude_redact import Secret

    with FakeClaude(text_reply()) as server, FakeClaude(text_reply()) as other:
        guard = claude_transport.GuardedTransport(
            httpx2.MockTransport(lambda request: httpx2.Response(200)), server.url, Secret(FAKE_KEY)
        )
        good = {"Authorization": f"Bearer {FAKE_KEY}"}
        assert guard.handle_request(httpx2.Request("GET", f"{server.url}/v1/models", headers=good)).status_code == 200
        refused = [
            httpx2.Request("GET", f"{other.url}/v1/models", headers=good),
            httpx2.Request("GET", "https://api.anthropic.com/v1/models", headers=good),
            httpx2.Request("GET", f"{server.url}/v1/models", headers={"Authorization": "Bearer something-else"}),
            httpx2.Request("GET", f"{server.url}/v1/models", headers={**good, "X-Api-Key": "x"}),
            httpx2.Request("GET", f"{server.url}/v1/models"),
        ]
        for request in refused:
            with pytest.raises(claude_transport.DestinationBlocked):
                guard.handle_request(request)


def test_proxy_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    from shincad.llm import claude_transport

    monkeypatch.setattr(claude_transport.urllib.request, "getproxies", lambda: {"https": "proxy.local:3128", "http": "http://x:1"})
    monkeypatch.setattr(claude_transport.urllib.request, "proxy_bypass", lambda host: False)
    assert claude_transport.proxy_for("https://api.anthropic.com") == "http://proxy.local:3128"
    # A plain-http target is only ever a local test server; it never goes through a proxy.
    assert claude_transport.proxy_for("http://127.0.0.1:1234") is None
    monkeypatch.setattr(claude_transport.urllib.request, "proxy_bypass", lambda host: True)
    assert claude_transport.proxy_for("https://api.anthropic.com") is None
    monkeypatch.setattr(claude_transport.urllib.request, "proxy_bypass", lambda host: False)
    for unsupported in ("https://proxy.local:443", "socks5://proxy.local:1080"):
        monkeypatch.setattr(claude_transport.urllib.request, "getproxies", lambda: {"https": unsupported})
        with pytest.raises(LlmError):
            claude_transport.proxy_for("https://api.anthropic.com")


def test_https_goes_through_a_proxy_tunnel_without_exposing_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The proxy sees only CONNECT; the key stays inside TLS, which the proxy cannot offer."""
    seen: list = []

    def proxy(handler, fake) -> None:
        seen.append(handler.requestline + str(handler.headers))
        handler.wfile.write(b"HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n")

    with FakeClaude(proxy) as server:
        server.httpd.RequestHandlerClass.do_CONNECT = lambda self: (  # type: ignore[attr-defined]
            proxy(self, server)
        )
        try:
            monkeypatch.setenv("HTTPS_PROXY", server.url)
            monkeypatch.delenv("NO_PROXY", raising=False)
            monkeypatch.delenv("no_proxy", raising=False)
            client = ClaudeClient(LlmConfig(provider="anthropic", api_key=FAKE_KEY, max_retries=0))
            with pytest.raises(LlmError) as info:
                client.chat(ASK)
        finally:
            del server.httpd.RequestHandlerClass.do_CONNECT
    assert FAKE_KEY not in str(info.value)
    assert seen and "CONNECT api.anthropic.com:443" in seen[0]
    assert FAKE_KEY not in seen[0] and "authorization" not in seen[0].lower().replace("proxy-authorization", "")


def test_untrusted_certificate_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    from shincad.llm import claude_transport

    handshakes: list = []

    def fail(sock) -> None:
        handshakes.append(sock)
        raise ssl.SSLCertVerificationError("certificate verify failed: self-signed certificate")

    monkeypatch.setattr(claude_transport, "_handshake_step", fail)
    with FakeClaude(text_reply()) as server:
        client = ClaudeClient(
            LlmConfig(provider="anthropic", api_key=FAKE_KEY, max_retries=3, verify_tls=False),
            base_url=server.url.replace("http://", "https://"),
        )
        with pytest.raises(LlmTlsError):
            client.chat(ASK)
    assert len(handshakes) == 1


# --------------------------------------------------------- the gateway client


def _gateway_reply():
    return json_reply({"choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})


def test_gateway_client_refuses_claude_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    with FakeClaude(_gateway_reply()) as server:
        url = f"{server.url}/v1"
        configs = [LlmConfig(base_url=url, api_key=FAKE_KEY)]
        monkeypatch.setenv("SOME_ENV", FAKE_KEY)
        configs.append(LlmConfig(base_url=url, api_key_env="SOME_ENV"))
        for config in configs:
            client = LlmClient(config)
            for call in (lambda: client.chat(ASK), lambda: next(client.stream(ASK)), client.list_models):
                with pytest.raises(LlmAuthError) as info:
                    call()
                assert FAKE_KEY not in str(info.value)
        assert server.requests == []


@pytest.mark.parametrize(
    "url",
    [
        "https://api.anthropic.com/v1",
        "https://API.Anthropic.com./v1",
        "http://eu.api.anthropic.com/v1",
        "https://ａｐｉ.ａｎｔｈｒｏｐｉｃ.com/v1",
    ],
)
def test_gateway_client_refuses_anthropic_hosts(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    client = LlmClient(LlmConfig(base_url=url, api_key=GATEWAY_KEY))
    attempts = _no_network(monkeypatch)
    for call in (lambda: client.chat(ASK), lambda: next(client.stream(ASK)), client.list_models):
        with pytest.raises(LlmRequestError):
            call()
    assert attempts == []


def test_gateway_client_never_uses_claude_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHINCAD_ANTHROPIC_API_KEY", FAKE_KEY)
    if sys.platform == "win32":
        keystore.save_api_key(OTHER_KEY)
    with FakeClaude(_gateway_reply()) as server:
        LlmClient(LlmConfig(base_url=f"{server.url}/v1")).chat(ASK)
        claude_config = LlmConfig(provider="anthropic", api_key=FAKE_KEY)
        claude_config.base_url = f"{server.url}/v1"
        LlmClient(claude_config).chat(ASK)
        assert all("authorization" not in request["headers"] for request in server.requests)


def test_gateway_client_strips_claude_blocks_from_history() -> None:
    history = [
        user_message("x"),
        assistant_message("答", content_blocks=[{"type": "thinking", "thinking": "t", "signature": "S"}]),
        {"role": "tool", "tool_call_id": "t1", "content": "z", "is_error": True},
    ]
    with FakeClaude(_gateway_reply()) as server:
        LlmClient(LlmConfig(base_url=f"{server.url}/v1", api_key=GATEWAY_KEY)).chat(history)
        sent = server.requests[0]["body"]["messages"]
    assert sent[1] == {"role": "assistant", "content": "答"}
    assert sent[2] == {"role": "tool", "tool_call_id": "t1", "content": "z"}
    assert "anthropic_content" in history[1] and "is_error" in history[2]
