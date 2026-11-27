"""Storage of the user's Anthropic API key, encrypted with Windows DPAPI (current user).

The file lives next to ``llm.json``. The key and the time it was saved are both
inside the encrypted blob, so no part of the key is ever on disk in the clear.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, TypeVar

from .config import default_config_path
from .errors import LlmAuthError

_FILE_NAME = "anthropic_key.dpapi"
_MAGIC = b"SHINCAD-DPAPI-1\n"
_ENTROPY = b"ShinCAD Anthropic API key"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_MAX_KEY_LENGTH = 1024
_MAX_FILE_BYTES = 64 * 1024
# How long to keep trying while the key file is in use.
_BUSY_SECONDS = 1.0

_T = TypeVar("_T")


class KeyStoreError(LlmAuthError):
    """The key could not be saved, read or deleted; the message is safe to show."""


class InvalidKeyError(KeyStoreError, ValueError):
    """The text given as an API key is not acceptable."""


@dataclass(frozen=True)
class KeyInfo:
    """What the settings dialog may show about the saved key."""

    saved: bool
    last4: str | None = None
    saved_at: datetime | None = None


def key_store_path() -> Path:
    return default_config_path().parent / _FILE_NAME


def is_supported() -> bool:
    return sys.platform == "win32"


def _require_windows() -> None:
    if not is_supported():
        raise KeyStoreError(
            "此作業系統不支援儲存 API 金鑰（僅支援 Windows）；"
            "請改用環境變數 SHINCAD_ANTHROPIC_API_KEY"
        )


def _check_key(key: object) -> tuple[str, str | None]:
    """(stripped key, None), or ("", why it is not acceptable) without echoing the input.

    It returns instead of raising so that its locals never end up in a traceback.
    """
    if not isinstance(key, str):
        return "", "API 金鑰必須是文字"
    value = key.strip()
    if not value:
        return "", "API 金鑰不可為空白"
    if any(char.isspace() for char in value):
        return "", "API 金鑰中間不可含有空白或換行，請重新複製貼上"
    if not value.isascii() or not value.isprintable():
        return "", "API 金鑰只能包含英文字母、數字與半形符號，請重新複製貼上"
    if len(value) > _MAX_KEY_LENGTH:
        return "", f"API 金鑰過長（超過 {_MAX_KEY_LENGTH} 個字元）"
    return value, None


def validate_api_key(key: object) -> str:
    """Return the stripped key, or raise InvalidKeyError without echoing the input."""
    value, problem = _check_key(key)
    if problem is not None:
        key = None  # keep the rejected text out of the traceback's locals
        raise InvalidKeyError(problem)
    return value


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


def _dpapi(function_name: str, data: bytes) -> bytes:
    """Run CryptProtectData / CryptUnprotectData on ``data``; raises OSError on failure."""
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = getattr(crypt32, function_name)
    blob_pointer = ctypes.POINTER(_DataBlob)
    # Both functions share this shape; the second argument (description) is unused here.
    function.argtypes = [
        blob_pointer,
        ctypes.c_void_p,
        blob_pointer,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        blob_pointer,
    ]
    function.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_buffer = ctypes.create_string_buffer(data, len(data))
    entropy_buffer = ctypes.create_string_buffer(_ENTROPY, len(_ENTROPY))
    blob_in = _DataBlob(len(data), ctypes.addressof(in_buffer))
    entropy = _DataBlob(len(_ENTROPY), ctypes.addressof(entropy_buffer))
    blob_out = _DataBlob()
    ok = function(
        ctypes.byref(blob_in),
        None,
        ctypes.byref(entropy),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _info_for(key: str, saved_at: datetime) -> KeyInfo:
    # Never reveal a whole (very short) key through its "last four characters".
    return KeyInfo(True, key[-4:] if len(key) > 4 else "", saved_at)


def save_api_key(key: str) -> KeyInfo:
    """Encrypt and atomically store the key, replacing any previous (even corrupt) one."""
    if not is_supported():
        key = ""  # keep the text out of the traceback's locals
    _require_windows()
    value, problem = _check_key(key)
    key = ""
    if problem is not None:
        raise InvalidKeyError(problem)
    saved_at = datetime.now(timezone.utc)
    info = _info_for(value, saved_at)
    path = key_store_path()
    failure: str | None = None
    try:
        record = json.dumps({"key": value, "saved_at": saved_at.isoformat()})
        data = _MAGIC + _dpapi("CryptProtectData", record.encode("utf-8"))
        _write_atomically(path, data)
    except OSError as exc:
        failure = f"無法儲存 API 金鑰到 {path}：{exc.strerror or type(exc).__name__}"
    if failure is not None:
        value = record = ""  # keep the plaintext out of the traceback's locals
        raise KeyStoreError(failure)
    return info


def _when_free(operation: Callable[[], _T]) -> _T:
    """Run a file operation, retrying briefly on PermissionError.

    Windows refuses to replace or delete a file that is being read, and can refuse
    to open one that is being replaced.
    """
    deadline = time.monotonic() + _BUSY_SECONDS
    pause = 0.001
    while True:
        try:
            return operation()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(pause)
        pause = min(pause * 2, 0.05)


def _write_atomically(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with open(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _when_free(lambda: os.replace(tmp_path, path))
    finally:
        tmp_path.unlink(missing_ok=True)


def _read_bytes(path: Path) -> bytes:
    with open(path, "rb") as handle:
        return handle.read(_MAX_FILE_BYTES)


def _read_record() -> tuple[str, datetime] | None:
    _require_windows()
    path = key_store_path()
    data: bytes | None = None
    failure: str | None = None
    try:
        data = _when_free(lambda: _read_bytes(path))
    except FileNotFoundError:
        return None
    except OSError as exc:
        failure = f"無法讀取 API 金鑰檔 {path}：{exc.strerror or type(exc).__name__}"
    if failure is None and data is not None:
        record = _decode(data)
        if record is not None:
            return record
        failure = (
            f"API 金鑰檔 {path} 已損毀或無法解密（可能來自其他電腦或其他使用者）。"
            "請到「AI 助手設定」重新輸入金鑰。"
        )
    raise KeyStoreError(failure)


def _decode(data: bytes) -> tuple[str, datetime] | None:
    """Decrypt a key file's content, or None. A separate frame keeps plaintext out of errors."""
    if not data.startswith(_MAGIC):
        return None
    try:
        record = json.loads(_dpapi("CryptUnprotectData", data[len(_MAGIC) :]).decode("utf-8"))
        return validate_api_key(record["key"]), datetime.fromisoformat(record["saved_at"])
    except (OSError, ValueError, KeyError, TypeError, RecursionError, KeyStoreError):
        return None


def load_api_key() -> str | None:
    """The saved key, or None when nothing is saved."""
    record = _read_record()
    return None if record is None else record[0]


def api_key_info() -> KeyInfo:
    record = _read_record()
    return KeyInfo(False) if record is None else _info_for(*record)


def delete_api_key() -> bool:
    """Remove the saved key; returns False when there was none."""
    _require_windows()
    path = key_store_path()
    failure: str | None = None
    try:
        _when_free(path.unlink)
    except FileNotFoundError:
        return False
    except OSError as exc:
        failure = f"無法刪除 API 金鑰檔 {path}：{exc.strerror or type(exc).__name__}"
    if failure is not None:
        raise KeyStoreError(failure)
    return True
