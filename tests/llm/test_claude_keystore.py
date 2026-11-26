"""DPAPI key storage, always inside a temporary SHINCAD_CONFIG_DIR."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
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


# ------------------------------------------------- Windows "file busy" errors


def _hold_reader(seconds: float) -> threading.Timer:
    """Have the key file open like a concurrent load does; this blocks replace and delete."""
    handle = open(keystore.key_store_path(), "rb")
    timer = threading.Timer(seconds, handle.close)
    timer.start()
    return timer


def _hold_exclusively(seconds: float) -> threading.Timer:
    """Open the key file with no sharing at all; this blocks every other open."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.restype = ctypes.c_void_p
    create.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    close = kernel32.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    generic_read, open_existing, normal = 0x80000000, 3, 0x80
    handle = create(str(keystore.key_store_path()), generic_read, 0, None, open_existing, normal, None)
    assert handle not in (None, ctypes.c_void_p(-1).value), ctypes.get_last_error()
    timer = threading.Timer(seconds, close, args=(handle,))
    timer.start()
    return timer


@windows_only
def test_save_waits_for_a_reader_to_finish() -> None:
    keystore.save_api_key(FAKE_KEY)
    timer = _hold_reader(0.2)
    try:
        keystore.save_api_key(OTHER_KEY)
    finally:
        timer.join()
    assert keystore.load_api_key() == OTHER_KEY
    assert [p.name for p in keystore.key_store_path().parent.iterdir()] == [keystore.key_store_path().name]


@windows_only
def test_load_waits_while_the_file_is_locked() -> None:
    keystore.save_api_key(FAKE_KEY)
    timer = _hold_exclusively(0.2)
    try:
        assert keystore.load_api_key() == FAKE_KEY
    finally:
        timer.join()


@windows_only
def test_delete_waits_for_a_reader_to_finish() -> None:
    keystore.save_api_key(FAKE_KEY)
    timer = _hold_reader(0.2)
    try:
        assert keystore.delete_api_key() is True
    finally:
        timer.join()
    assert keystore.load_api_key() is None


@windows_only
def test_reading_while_saving_never_fails() -> None:
    keystore.save_api_key(FAKE_KEY)
    stop = threading.Event()
    failures: list = []
    reads = [0]

    def reader() -> None:
        while not stop.is_set():
            try:
                assert keystore.load_api_key() in (FAKE_KEY, OTHER_KEY)
                reads[0] += 1
            except BaseException as exc:  # noqa: BLE001 - reported below
                failures.append(exc)

    threads = [threading.Thread(target=reader) for _ in range(3)]
    for thread in threads:
        thread.start()
    saves = 0
    try:
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            keystore.save_api_key((FAKE_KEY, OTHER_KEY)[saves % 2])
            saves += 1
    finally:
        stop.set()
        for thread in threads:
            thread.join()
    assert saves and reads[0]
    assert failures == []


@windows_only
@pytest.mark.parametrize("operation", ["save", "load", "delete"])
def test_file_that_stays_busy_gives_a_clear_error_soon(
    operation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    keystore.save_api_key(FAKE_KEY)
    attempts: list = []

    def busy(*args, **kwargs):
        attempts.append(args)
        raise PermissionError(13, "Access is denied")

    with monkeypatch.context() as patch:
        if operation == "save":
            patch.setattr(keystore.os, "replace", busy)
            call = lambda: keystore.save_api_key(OTHER_KEY)  # noqa: E731
        elif operation == "load":
            patch.setattr(keystore, "open", busy, raising=False)
            call = keystore.load_api_key
        else:
            patch.setattr(Path, "unlink", busy)
            call = keystore.delete_api_key
        started = time.monotonic()
        with pytest.raises(keystore.KeyStoreError) as info:
            call()
        elapsed = time.monotonic() - started
    assert 1 < len(attempts) and elapsed < 5.0
    assert info.value.__context__ is None
    assert keystore.load_api_key() == FAKE_KEY


# ------------------------------------------------------ nothing left in frames


def _locals_in_keystore(error: BaseException) -> str:
    """repr of every local of every keystore frame in the traceback."""
    shown: list = []
    frame = error.__traceback__
    while frame is not None:
        if frame.tb_frame.f_code.co_filename == keystore.__file__:
            shown.append(repr(dict(frame.tb_frame.f_locals)))
        frame = frame.tb_next
    assert shown, "no keystore frame in the traceback"
    return "\n".join(shown)


_SECRET_PART = FAKE_KEY[8:30]


@pytest.mark.parametrize(
    "pasted",
    [
        f"{FAKE_KEY} trailing",
        f"{FAKE_KEY}\nnext line",
        f"{FAKE_KEY}中",
        f"{FAKE_KEY}\x00",
        FAKE_KEY + "x" * 2000,
        FAKE_KEY.encode(),
    ],
    ids=["space", "newline", "non-ascii", "control", "too-long", "bytes"],
)
@pytest.mark.parametrize("function", ["save_api_key", "validate_api_key"])
@windows_only
def test_rejected_key_is_not_kept_in_traceback_locals(function: str, pasted) -> None:
    with pytest.raises(keystore.InvalidKeyError) as info:
        getattr(keystore, function)(pasted)
    assert info.value.__context__ is None and info.value.__cause__ is None
    assert _SECRET_PART not in _locals_in_keystore(info.value)


def test_key_is_not_kept_in_traceback_locals_without_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(keystore.KeyStoreError) as info:
        keystore.save_api_key(FAKE_KEY)
    assert _SECRET_PART not in _locals_in_keystore(info.value)


@windows_only
def test_key_is_not_kept_in_traceback_locals_when_saving_fails() -> None:
    keystore.key_store_path().mkdir(parents=True)
    with pytest.raises(keystore.KeyStoreError) as info:
        keystore.save_api_key(FAKE_KEY)
    assert _SECRET_PART not in _locals_in_keystore(info.value)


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
