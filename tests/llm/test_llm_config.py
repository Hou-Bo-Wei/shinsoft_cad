"""Tests for ``shincad.llm.config``."""

from __future__ import annotations

import json
import random

import pytest

from shincad.llm.config import LlmConfig, default_config_path, load_config, save_config

SECRET = "sk-test-SECRET-123"


def test_defaults() -> None:
    config = LlmConfig()
    assert config.base_url == "http://127.0.0.1:4000/v1"
    assert config.model == "dev-code"
    assert config.api_key is None
    assert config.api_key_env == "LITELLM_API_KEY"
    assert config.timeout_connect == 10.0
    assert config.timeout_read == 120.0
    assert config.max_retries == 2
    assert config.retry_backoff == 1.0
    assert config.temperature is None
    assert config.max_tokens is None
    assert config.verify_tls is True
    assert config.extra_headers == {}


def test_from_dict_to_dict_roundtrip() -> None:
    data = {
        "base_url": "http://192.0.2.1:8080/v1",
        "model": "glm-4",
        "api_key": SECRET,
        "api_key_env": "MY_KEY_VAR",
        "timeout_connect": 5,
        "timeout_read": 60,
        "max_retries": 3,
        "retry_backoff": 0.5,
        "temperature": 0.7,
        "max_tokens": 2048,
        "verify_tls": False,
        "extra_headers": {"X-Team": "cad"},
    }
    config = LlmConfig.from_dict(data)
    assert config.base_url == "http://192.0.2.1:8080/v1"
    assert config.model == "glm-4"
    assert config.api_key == SECRET
    assert config.api_key_env == "MY_KEY_VAR"
    assert config.timeout_connect == 5.0
    assert config.timeout_read == 60.0
    assert config.max_retries == 3
    assert config.retry_backoff == 0.5
    assert config.temperature == 0.7
    assert config.max_tokens == 2048
    assert config.verify_tls is False
    assert config.extra_headers == {"X-Team": "cad"}
    restored = config.to_dict(include_key=True)
    assert restored == data
    without_key = config.to_dict()
    assert "api_key" not in without_key


def test_from_dict_rejects_bad_base_url() -> None:
    with pytest.raises(ValueError, match="base_url"):
        LlmConfig.from_dict({"base_url": "ftp://example.com"})


def test_from_dict_rejects_base_url_with_query_and_fragment() -> None:
    with pytest.raises(ValueError, match="base_url"):
        LlmConfig.from_dict({"base_url": "http://h/v1?x=1"})
    with pytest.raises(ValueError, match="base_url"):
        LlmConfig.from_dict({"base_url": "http://h/v1#frag"})


@pytest.mark.parametrize(
    "kwargs",
    [
        {"temperature": 2.001},
        {"temperature": -0.001},
        {"temperature": "x"},  # type: ignore[list-item]
        {"temperature": True},
        {"temperature": float("nan")},
        {"timeout_connect": 0},
        {"timeout_connect": 3600.0001},
        {"timeout_connect": float("inf")},
        {"timeout_read": -1},
        {"timeout_read": "x"},  # type: ignore[list-item]
        {"max_retries": -1},
        {"max_retries": 11},
        {"max_retries": 2.7},
        {"max_retries": True},
        {"retry_backoff": 0},
        {"retry_backoff": 3600.01},
        {"max_tokens": 0},
        {"max_tokens": -5},
        {"max_tokens": True},
        {"base_url": "http://h/v1?x=1"},
        {"base_url": "//h"},
    ],
)
def test_from_dict_rejects_out_of_range(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        LlmConfig.from_dict(dict(kwargs))


@pytest.mark.parametrize("value", [2.0, 3])
def test_max_retries_whole_values_normalised(value: int | float) -> None:
    assert LlmConfig(max_retries=value).max_retries == int(value)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"temperature": 0},
        {"temperature": 2.0},
        {"timeout_connect": 3600},
        {"timeout_read": 3600},
        {"max_retries": 0},
        {"max_retries": 10},
        {"retry_backoff": 3600},
        {"max_tokens": 1},
        {"max_tokens": 10**12},
    ],
)
def test_boundary_values_accepted(kwargs: dict) -> None:
    config = LlmConfig(**kwargs)
    for key, value in kwargs.items():
        assert getattr(config, key) == value


def test_save_load_roundtrip_random_configs(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("SHINCAD_LLM_BASE_URL", raising=False)
    monkeypatch.delenv("SHINCAD_LLM_MODEL", raising=False)
    rng = random.Random(7)
    for _ in range(60):
        original = LlmConfig(
            base_url=rng.choice(
                ["http://h1:1/v1", "https://h2.example.com:443/v9", "http://10.0.0.9:80/"]
            ),
            model=rng.choice(["m1", "glm-4", "x" * rng.randint(1, 20)]),
            api_key=None,
            api_key_env=rng.choice(["A", "B_VAR", ""]),
            timeout_connect=rng.uniform(0.001, 3600.0),
            timeout_read=rng.uniform(0.001, 3600.0),
            max_retries=rng.randint(0, 10),
            retry_backoff=rng.uniform(0.001, 3600.0),
            temperature=rng.choice([None, 0.0, 2.0, rng.uniform(0.0, 2.0)]),
            max_tokens=rng.choice([None, 1, 2048, 10**9]),
            verify_tls=rng.choice([True, False]),
            extra_headers={"X-A": rng.choice(["b", "c"])},
        )
        save_config(original, tmp_path / "llm.json")  # type: ignore[operator]
        loaded = load_config(tmp_path / "llm.json")  # type: ignore[operator]
        assert loaded == original
        assert loaded.to_dict(include_key=False) == original.to_dict(include_key=False)


def test_constructor_rejects_out_of_range_directly() -> None:
    with pytest.raises(ValueError):
        LlmConfig(max_retries=-1)


def test_extra_headers_rejects_secret_headers() -> None:
    for name in ("Authorization", "authorization", "  X-API-Key ", "Api-Key", "AUTHORIZATION"):
        with pytest.raises(ValueError, match="金鑰"):
            LlmConfig(extra_headers={name: "sk-leak"})


def test_extra_headers_checks_are_case_insensitive_and_copy() -> None:
    config = LlmConfig(extra_headers={"X-Team": "cad"})
    config.extra_headers["X-Extra"] = "1"
    assert config.extra_headers == {"X-Team": "cad", "X-Extra": "1"}


def test_from_dict_rejects_negative_numbers() -> None:
    with pytest.raises(ValueError, match="timeout_connect"):
        LlmConfig.from_dict({"timeout_connect": -1})
    with pytest.raises(ValueError, match="temperature"):
        LlmConfig.from_dict({"temperature": -0.5})


def test_from_dict_accepts_zero_temperature() -> None:
    config = LlmConfig.from_dict({"temperature": 0})
    assert config.temperature == 0.0


def test_max_retries_fraction_rejected() -> None:
    with pytest.raises(ValueError, match="整數"):
        LlmConfig(max_retries=2.7)


def test_from_dict_rejects_unknown_keys() -> None:
    with pytest.raises(ValueError, match="未知鍵"):
        LlmConfig.from_dict({"nonsense": 1})


def test_from_dict_rejects_non_dict() -> None:
    with pytest.raises(ValueError, match="JSON 物件"):
        LlmConfig.from_dict([1, 2])  # type: ignore[arg-type]


def test_resolve_api_key_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    config = LlmConfig(api_key=SECRET, api_key_env="SHINCAD_TEST_KEY")
    monkeypatch.setenv("SHINCAD_TEST_KEY", "env-value")
    assert config.resolve_api_key() == SECRET
    explicit = LlmConfig(api_key_env="SHINCAD_TEST_KEY")
    monkeypatch.setenv("SHINCAD_TEST_KEY", "env-value")
    assert explicit.resolve_api_key() == "env-value"
    monkeypatch.delenv("SHINCAD_TEST_KEY", raising=False)
    assert explicit.resolve_api_key() is None
    never = LlmConfig(api_key_env="")
    assert never.resolve_api_key() is None


def test_repr_masks_api_key() -> None:
    config = LlmConfig(api_key=SECRET)
    assert SECRET not in repr(config)
    assert SECRET not in str(config)
    assert "api_key='***'" in repr(config)


def test_url_properties_strip_trailing_slash() -> None:
    config = LlmConfig(base_url="http://127.0.0.1:4000/v1/")
    assert config.chat_completions_url == "http://127.0.0.1:4000/v1/chat/completions"
    assert config.models_url == "http://127.0.0.1:4000/v1/models"


def test_load_config_missing_file_gives_defaults(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    config = load_config()
    assert config == LlmConfig()


def test_load_config_bad_json_raises_with_filename(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "llm.json"  # type: ignore[attr-defined]
    path.write_text("{broken", encoding="utf-8")  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="llm.json"):
        load_config()


def test_load_config_rejects_unknown_key_with_filename(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "llm.json"  # type: ignore[attr-defined]
    path.write_text(json.dumps({"bad_key": True}), encoding="utf-8")  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="llm.json"):
        load_config()


def test_load_config_env_overrides(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "llm.json"  # type: ignore[attr-defined]
    path.write_text(
        json.dumps({"base_url": "http://10.0.0.1:1/v1", "model": "file-model"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("SHINCAD_LLM_BASE_URL", "http://env.example:9/v9")
    monkeypatch.setenv("SHINCAD_LLM_MODEL", "env-model")
    config = load_config()
    assert config.base_url == "http://env.example:9/v9"
    assert config.model == "env-model"


def test_load_config_explicit_path(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "custom.json"  # type: ignore[attr-defined]
    path.write_text(json.dumps({"model": "explicit"}), encoding="utf-8")  # type: ignore[attr-defined]
    config = load_config(path)
    assert config.model == "explicit"


def test_save_config_atomic_and_no_key_by_default(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    config = LlmConfig(api_key=SECRET, temperature=0.5)
    save_config(config)
    path = tmp_path / "llm.json"  # type: ignore[attr-defined]
    assert path.exists()  # type: ignore[attr-defined]
    data = json.loads(path.read_text(encoding="utf-8"))  # type: ignore[attr-defined]
    assert "api_key" not in data
    assert data["temperature"] == 0.5
    assert not (tmp_path / "llm.json.tmp").exists()  # type: ignore[attr-defined]


def test_save_config_include_key_writes_key(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "with-key.json"  # type: ignore[attr-defined]
    save_config(LlmConfig(api_key=SECRET), path, include_key=True)
    data = json.loads(path.read_text(encoding="utf-8"))  # type: ignore[attr-defined]
    assert data["api_key"] == SECRET


def test_save_config_overwrites_existing(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "llm.json"  # type: ignore[attr-defined]
    save_config(LlmConfig(model="first"), path)
    save_config(LlmConfig(model="second"), path)
    data = json.loads(path.read_text(encoding="utf-8"))  # type: ignore[attr-defined]
    assert data["model"] == "second"


def test_default_config_path_uses_override(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    assert default_config_path() == (tmp_path / "llm.json")  # type: ignore[operator]


def test_load_config_accepts_utf8_bom(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "llm.json"  # type: ignore[attr-defined]
    path.write_bytes(  # type: ignore[attr-defined]
        json.dumps({"model": "bom-model"}, ensure_ascii=False).encode("utf-8-sig")
    )
    config = load_config()
    assert config.model == "bom-model"


def test_load_config_rejects_invalid_utf8(tmp_path: object) -> None:
    path = tmp_path / "badutf8.json"  # type: ignore[attr-defined]
    path.write_bytes(b'{"model": "\xff\xfe"}')  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="不是有效的 UTF-8"):
        load_config(path)


def test_load_config_env_base_url_invalid_raises(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SHINCAD_LLM_BASE_URL", "not a url at all")
    with pytest.raises(ValueError, match="SHINCAD_LLM_BASE_URL"):
        load_config()


def test_load_config_env_base_url_valid_applied(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("SHINCAD_LLM_BASE_URL", "http://env-valid:9/v1")
    config = load_config()
    assert config.base_url == "http://env-valid:9/v1"


def test_save_config_cleans_tmp_file_on_dump_failure(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "boom.json"  # type: ignore[attr-defined]

    def exploding(*args: object, **kwargs: object) -> None:
        raise RuntimeError("disk exploded")

    monkeypatch.setattr("shincad.llm.config.json.dump", exploding)
    with pytest.raises(RuntimeError, match="disk exploded"):
        save_config(LlmConfig(model="boom"), path)
    leftovers = [p.name for p in tmp_path.iterdir()]  # type: ignore[attr-defined]
    assert leftovers == [], leftovers


def test_save_config_secret_header_rejected_by_constructor() -> None:
    with pytest.raises(ValueError, match="金鑰"):
        LlmConfig(extra_headers={"Authorization": "bad"})


def test_save_config_leaves_no_tmp_files(
    tmp_path: object,
) -> None:
    path = tmp_path / "unique.json"  # type: ignore[attr-defined]
    for round in range(3):
        save_config(LlmConfig(model=f"m{round}"), path)
        leftovers = [p.name for p in tmp_path.iterdir() if p.name != "unique.json"]  # type: ignore[attr-defined]
        assert leftovers == [], leftovers
    data = json.loads(path.read_text(encoding="utf-8"))  # type: ignore[attr-defined]
    assert data["model"] == "m2"


def test_extra_headers_rejects_remaining_secret_headers() -> None:
    for name in (
        "x-litellm-api-key",
        "X-LiteLLM-API-Key",
        " x-api-key ",
        "proxy-authorization",
        "X-Auth-Token",
        "Cookie",
    ):
        with pytest.raises(ValueError, match="金鑰"):
            LlmConfig(extra_headers={name: "bad"})


def test_extra_headers_rejects_client_managed_headers() -> None:
    for name in ("Host", "content-length", "TRANSFER-ENCODING", "Connection"):
        with pytest.raises(ValueError, match="由程式管理"):
            LlmConfig(extra_headers={name: "x"})


def test_config_rejects_mistyped_settings() -> None:
    with pytest.raises(ValueError, match="必須是字串"):
        LlmConfig(api_key=123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="必須是非空字串"):
        LlmConfig(model="")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="必須是非空字串"):
        LlmConfig(model=None)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="必須是布林值"):
        LlmConfig(verify_tls="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="必須是字串對字串的物件"):
        LlmConfig(extra_headers=["a"])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="必須是字串對字串的物件"):
        LlmConfig(extra_headers={"a": 3})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "field", ["timeout_connect", "timeout_read", "max_tokens", "max_retries"]
)
def test_config_rejects_unrepresentable_numbers(field: str) -> None:
    with pytest.raises(ValueError, match="必須是有限的數字"):
        LlmConfig(**{field: 10**400})


def test_load_config_rejects_deeply_nested_json(tmp_path: object) -> None:
    path = tmp_path / "deep.json"  # type: ignore[attr-defined]
    deep = ("[" * 3000) + ("]" * 3000)
    path.write_bytes(deep.encode("utf-8"))  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="巢狀"):
        load_config(path)


def test_config_repr_masks_url_userinfo_password() -> None:
    config = LlmConfig(
        base_url="http://alice:secret@host.example:9/v1", api_key=None
    )
    shown = repr(config)
    assert "alice" in shown
    assert "host.example:9/v1" in shown
    assert "secret" not in shown


def test_config_repr_masks_bare_url_username() -> None:
    config = LlmConfig(base_url="http://justuser@host.example:9/v1")
    shown = repr(config)
    assert "http://***@host.example" in shown
    assert "justuser" not in shown
