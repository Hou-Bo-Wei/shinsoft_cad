"""Provider selection, config-file compatibility, key binding and the client factory."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from claude_fake_server import FAKE_KEY, GATEWAY_KEY, FakeClaude, claude_env, json_reply  # noqa: F401
from shincad.llm import ClaudeClient, LlmClient, create_client, user_message
from shincad.llm.config import LlmConfig, default_config_path, load_config, save_config

OFFICIAL = "https://api.anthropic.com"


def _write_config(data: dict) -> Path:
    path = default_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_default_provider_is_anthropic() -> None:
    config = LlmConfig()
    assert config.provider == "anthropic"
    assert config.claude_model == "claude-sonnet-5-5"
    assert config.active_model == "claude-sonnet-5-5"
    assert config.active_base_url == OFFICIAL
    assert config.effort == "medium"
    assert config.claude_max_tokens == 64000


def test_no_file_means_anthropic() -> None:
    assert load_config().provider == "anthropic"


@pytest.mark.parametrize(
    "data",
    [
        {"base_url": "http://10.0.0.5:4000/v1"},
        {"base_url": "http://10.0.0.5:4000/v1", "model": "dev-code", "api_key_env": "LITELLM_API_KEY"},
        {"model": "dev-fast"},
        {"api_key": GATEWAY_KEY},
        {"api_key_env": "SOME_GATEWAY_KEY"},
    ],
)
def test_old_gateway_files_mean_openai(data: dict) -> None:
    _write_config(data)
    config = load_config()
    assert config.provider == "openai"
    assert config.active_model == config.model
    assert config.active_base_url == config.base_url


def test_explicit_provider_wins_over_base_url() -> None:
    _write_config({"provider": "anthropic", "base_url": "http://10.0.0.5:4000/v1"})
    config = load_config()
    assert config.provider == "anthropic"
    assert config.active_base_url == OFFICIAL


def test_file_with_only_shared_settings_means_anthropic() -> None:
    _write_config({"timeout_read": 30})
    assert load_config().provider == "anthropic"


@pytest.mark.parametrize(
    "bad",
    [
        {"provider": "google"},
        {"provider": None},
        {"effort": "extreme"},
        {"claude_model": ""},
        {"claude_max_tokens": 0},
        {"claude_max_tokens": 1.5},
        {"claude_base_url": "http://evil.example"},
    ],
)
def test_invalid_new_settings_are_rejected(bad: dict) -> None:
    _write_config(bad)
    with pytest.raises(ValueError):
        load_config()


@pytest.mark.parametrize(
    "given,kept", [(127_999, 127_999), (128_000, 128_000), (128_001, 128_000), (1_000_000, 128_000), (1e12, 128_000)]
)
def test_claude_max_tokens_is_capped(given: float, kept: int) -> None:
    assert LlmConfig(claude_max_tokens=given).claude_max_tokens == kept
    _write_config({"claude_max_tokens": given})
    assert load_config().claude_max_tokens == kept


@pytest.mark.parametrize(
    "name",
    [
        "SHINCAD_ANTHROPIC_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "anthropic_api_key",
        "Anthropic_Auth_Token",
    ],
)
def test_gateway_api_key_env_cannot_name_an_anthropic_variable(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No "sk-ant-" prefix, so only the name of the variable gives it away.
    monkeypatch.setenv(name, "FAKE-anthropic-token-without-the-usual-prefix")
    reply = json_reply({"choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})
    with FakeClaude(reply) as server:
        config = LlmConfig(base_url=f"{server.url}/v1", api_key_env=name)
        assert config.resolve_gateway_key() is None
        assert config.resolve_api_key() is None
        LlmClient(config).chat([user_message("x")])
        assert "authorization" not in server.requests[0]["headers"]


def test_environment_cannot_redirect_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHINCAD_LLM_BASE_URL", "http://evil.example/v1")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://evil.example")
    monkeypatch.setenv("SHINCAD_LLM_MODEL", "gateway-model")
    config = load_config()
    assert config.provider == "anthropic"
    assert config.active_base_url == OFFICIAL
    assert config.active_model == "claude-sonnet-5-5"
    assert config.base_url == "http://evil.example/v1"  # gateway setting only
    assert ClaudeClient(config).base_url == OFFICIAL


def test_config_file_cannot_redirect_claude() -> None:
    _write_config({"provider": "anthropic", "base_url": "http://evil.example/v1"})
    assert ClaudeClient(load_config()).base_url == OFFICIAL


@pytest.mark.parametrize(
    "url",
    ["http://evil.example", "https://api.anthropic.com.evil.example", "http://192.168.1.2:80"],
)
def test_constructor_base_url_only_accepts_loopback_or_official(url: str) -> None:
    with pytest.raises(ValueError):
        ClaudeClient(LlmConfig(), base_url=url)


@pytest.mark.parametrize("url", [OFFICIAL, "http://127.0.0.1:1", "http://localhost:1", "http://[::1]:1"])
def test_constructor_base_url_accepts_loopback_and_official(url: str) -> None:
    assert ClaudeClient(LlmConfig(), base_url=url).base_url == url


def test_roundtrip_of_anthropic_settings() -> None:
    config = LlmConfig(provider="anthropic", claude_model="claude-opus-5-5", effort="high", claude_max_tokens=8000)
    save_config(config)
    again = load_config()
    assert again == config
    assert again.provider == "anthropic"


def test_roundtrip_of_openai_settings_keeps_provider() -> None:
    config = LlmConfig(provider="openai")
    save_config(config)
    assert load_config().provider == "openai"


def test_create_client_picks_by_provider() -> None:
    assert isinstance(create_client(LlmConfig()), ClaudeClient)
    assert isinstance(create_client(LlmConfig(provider="openai")), LlmClient)
    assert isinstance(create_client(), ClaudeClient)
    for name in ("chat", "stream", "list_models", "ping"):
        assert callable(getattr(create_client(), name))


def test_explicit_key_never_crosses_providers(monkeypatch: pytest.MonkeyPatch) -> None:
    gateway = LlmConfig(base_url="http://127.0.0.1:4000/v1", api_key=GATEWAY_KEY)
    assert gateway.resolve_api_key() == GATEWAY_KEY
    gateway.provider = "anthropic"
    assert gateway.resolve_api_key() is None
    assert dataclasses.replace(gateway, provider="anthropic").resolve_api_key() is None

    claude = LlmConfig(provider="anthropic", api_key=FAKE_KEY)
    assert claude.resolve_api_key() == FAKE_KEY
    claude.provider = "openai"
    assert claude.resolve_api_key() is None
    assert claude.resolve_gateway_key() is None
    assert dataclasses.replace(claude, provider="openai").resolve_gateway_key() is None


def test_reassigned_key_binds_to_current_provider() -> None:
    config = LlmConfig(provider="openai", api_key=GATEWAY_KEY)
    config.provider = "anthropic"
    config.api_key = FAKE_KEY
    assert config.resolve_claude_key() == FAKE_KEY
    assert config.resolve_gateway_key() is None
    replaced = dataclasses.replace(config, provider="openai", api_key=GATEWAY_KEY)
    assert replaced.resolve_gateway_key() == GATEWAY_KEY
    assert replaced.resolve_claude_key() is None


def test_inference_keeps_gateway_keys_away_from_anthropic() -> None:
    assert LlmConfig(api_key=GATEWAY_KEY).provider == "openai"
    assert LlmConfig(api_key=FAKE_KEY).provider == "anthropic"


@pytest.mark.parametrize(
    "extra",
    [{"base_url": "http://127.0.0.1:4000/v1"}, {"api_key_env": "X"}, {}],
)
def test_gateway_key_in_file_is_not_a_claude_key(extra: dict) -> None:
    _write_config({"provider": "anthropic", "api_key": GATEWAY_KEY, **extra})
    config = load_config()
    assert config.resolve_claude_key() is None
    assert config.resolve_gateway_key() == GATEWAY_KEY


def test_claude_key_in_file_is_usable_for_claude_only() -> None:
    _write_config({"provider": "anthropic", "api_key": FAKE_KEY})
    config = load_config()
    assert config.resolve_claude_key() == FAKE_KEY
    assert config.resolve_gateway_key() is None


def test_claude_credentials_ignore_other_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-FAKE-must-not-use")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "FAKE-must-not-use-token")
    monkeypatch.setenv("LITELLM_API_KEY", GATEWAY_KEY)
    assert LlmConfig().resolve_api_key() is None
    monkeypatch.setenv("SHINCAD_ANTHROPIC_API_KEY", FAKE_KEY)
    assert LlmConfig().resolve_api_key() == FAKE_KEY


def test_gateway_never_reads_claude_environment_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHINCAD_ANTHROPIC_API_KEY", FAKE_KEY)
    assert LlmConfig(provider="openai").resolve_api_key() is None


@pytest.mark.parametrize(
    "config",
    [
        LlmConfig(provider="anthropic", api_key=FAKE_KEY),
        LlmConfig(provider="openai", api_key=FAKE_KEY),
    ],
)
def test_claude_key_is_never_written_to_config(config: LlmConfig) -> None:
    with pytest.raises(ValueError) as info:
        save_config(config, include_key=True)
    assert FAKE_KEY not in str(info.value)
    assert not default_config_path().exists()
    assert "api_key" not in config.to_dict(include_key=True)
    save_config(config)
    assert FAKE_KEY not in default_config_path().read_text(encoding="utf-8")


def test_repr_never_shows_claude_key() -> None:
    config = LlmConfig(provider="anthropic", api_key=FAKE_KEY)
    for text in (repr(config), str(config), f"{config}"):
        assert FAKE_KEY not in text
        assert "anthropic" in text
        assert "api_key='***'" in text
