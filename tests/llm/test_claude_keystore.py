"""DPAPI key storage, always inside a temporary SHINCAD_CONFIG_DIR."""

from __future__ import annotations

import os
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from claude_fake_server import FAKE_KEY, OTHER_KEY, claude_env  # noqa: F401
from shincad.llm import keystore
from shincad.llm.config import LlmConfig, default_config_path
from shincad.llm.errors import LlmAuthError

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI exists only on Windows")


def _all_bytes() -> bytes:
    root = Path(os.environ["SHINCAD_CONFIG_DIR"])
    return b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file())


def test_path_follows_config_directory() -> None:
    assert keystore.key_store_path().parent == default_config_path().parent
    assert keystore.key_store_path().parent == Path(os.environ["SHINCAD_CONFIG_DIR"])


@windows_only
def test_nothing_saved() -> None:
    assert keystore.load_api_key() is None
    info = keystore.api_key_info()
    assert info.saved is False
    assert info.last4 is None and info.saved_at is None
    assert keystore.delete_api_key() is False


@windows_only
def test_save_load_info_delete() -> None:
    before = datetime.now(timezone.utc) - timedelta(seconds=2)
    saved = keystore.save_api_key(f"  {FAKE_KEY}\r\n")
    assert keystore.load_api_key() == FAKE_KEY
    info = keystore.api_key_info()
    assert info == saved
    assert info.saved is True
    assert info.last4 == FAKE_KEY[-4:]
    assert info.saved_at is not None and info.saved_at.tzinfo is not None
    assert before <= info.saved_at <= datetime.now(timezone.utc) + timedelta(seconds=2)
    assert FAKE_KEY not in repr(info)
    assert keystore.delete_api_key() is True
    assert keystore.load_api_key() is None
    assert not keystore.key_store_path().exists()


@windows_only
def test_plaintext_never_reaches_disk() -> None:
    keystore.save_api_key(FAKE_KEY)
    data = _all_bytes()
    assert data
    for form in (FAKE_KEY.encode(), FAKE_KEY.encode("utf-16-le"), FAKE_KEY[8:30].encode()):
        assert form not in data
    assert [p.name for p in keystore.key_store_path().parent.iterdir()] == [keystore.key_store_path().name]


@windows_only
def test_replacing_a_key() -> None:
    keystore.save_api_key(FAKE_KEY)
    keystore.save_api_key(OTHER_KEY)
    assert keystore.load_api_key() == OTHER_KEY
    assert keystore.api_key_info().last4 == OTHER_KEY[-4:]


@windows_only
def test_resolution_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHINCAD_ANTHROPIC_API_KEY", "sk-ant-FAKE-env")
    assert LlmConfig().resolve_api_key() == "sk-ant-FAKE-env"
    keystore.save_api_key(FAKE_KEY)
    assert LlmConfig().resolve_api_key() == FAKE_KEY
    assert LlmConfig(provider="anthropic", api_key=OTHER_KEY).resolve_api_key() == OTHER_KEY
    assert LlmConfig(provider="openai").resolve_api_key() is None


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "\n\t",
        "sk-ant-abc def",
        "sk-ant-abc\ndef",
        "sk-ant-abc\tdef",
        "sk-ant-abc\r\ndef",
        "sk-ant-密鑰-0000",
        "sk-ant-abc def",
        "sk-ant-abc\x00def",
        "sk-ant-abc\x1bdef",
        "x" * 5000,
    ],
)
@windows_only
def test_invalid_input_is_rejected_without_echo(bad: str) -> None:
    keystore.save_api_key(FAKE_KEY)
    with pytest.raises(keystore.KeyStoreError) as info:
        keystore.save_api_key(bad)
    assert isinstance(info.value, ValueError)
    message = str(info.value)
    assert "金鑰" in message
    if bad.strip():
        assert bad.strip() not in message
    assert keystore.load_api_key() == FAKE_KEY


@windows_only
def test_non_string_input_is_rejected() -> None:
    with pytest.raises(keystore.KeyStoreError):
        keystore.save_api_key(None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "content",
    [b"", b"garbage", b"\x00" * 64, b"SHINCAD-DPAPI-1\n", b"SHINCAD-DPAPI-1\nnot-a-dpapi-blob"],
)
@windows_only
def test_corrupt_file_gives_clear_error_and_save_recovers(content: bytes) -> None:
    keystore.key_store_path().parent.mkdir(parents=True, exist_ok=True)
    keystore.key_store_path().write_bytes(content)
    for call in (keystore.load_api_key, keystore.api_key_info):
        with pytest.raises(keystore.KeyStoreError) as info:
            call()
        assert "金鑰" in str(info.value)
        assert isinstance(info.value, LlmAuthError)
    keystore.save_api_key(FAKE_KEY)
    assert keystore.load_api_key() == FAKE_KEY


@windows_only
def test_tampered_blob_is_undecryptable() -> None:
    keystore.save_api_key(FAKE_KEY)
    data = bytearray(keystore.key_store_path().read_bytes())
    data[len(data) // 2] ^= 0xFF
    keystore.key_store_path().write_bytes(bytes(data))
    with pytest.raises(keystore.KeyStoreError):
        keystore.load_api_key()
    assert keystore.delete_api_key() is True


@windows_only
def test_corrupt_store_is_not_silently_replaced_by_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHINCAD_ANTHROPIC_API_KEY", FAKE_KEY)
    keystore.key_store_path().parent.mkdir(parents=True, exist_ok=True)
    keystore.key_store_path().write_bytes(b"garbage")
    with pytest.raises(keystore.KeyStoreError):
        LlmConfig().resolve_api_key()


@windows_only
def test_unreadable_path_gives_clear_error() -> None:
    keystore.key_store_path().mkdir(parents=True)
    with pytest.raises(keystore.KeyStoreError):
        keystore.load_api_key()
    with pytest.raises(keystore.KeyStoreError):
        keystore.save_api_key(FAKE_KEY)
    assert [p for p in keystore.key_store_path().parent.iterdir() if p.suffix == ".tmp"] == []


@windows_only
def test_failed_replace_keeps_old_key_and_removes_temp(monkeypatch: pytest.MonkeyPatch) -> None:
    keystore.save_api_key(FAKE_KEY)

    def boom(src: str, dst: str) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(keystore.os, "replace", boom)
        with pytest.raises(keystore.KeyStoreError) as info:
            keystore.save_api_key(OTHER_KEY)
    assert OTHER_KEY not in "".join(traceback.format_exception(info.value))
    assert keystore.load_api_key() == FAKE_KEY
    assert [p.name for p in keystore.key_store_path().parent.iterdir()] == [keystore.key_store_path().name]


@pytest.mark.parametrize(
    "call",
    [
        lambda: keystore.save_api_key(FAKE_KEY),
        keystore.load_api_key,
        keystore.delete_api_key,
        keystore.api_key_info,
    ],
)
def test_non_windows_raises_clear_error(monkeypatch: pytest.MonkeyPatch, call) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert keystore.is_supported() is False
    with pytest.raises(keystore.KeyStoreError) as info:
        call()
    assert "Windows" in str(info.value)
    assert FAKE_KEY not in str(info.value)


def test_non_windows_can_still_use_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("SHINCAD_ANTHROPIC_API_KEY", FAKE_KEY)
    assert LlmConfig().resolve_api_key() == FAKE_KEY
