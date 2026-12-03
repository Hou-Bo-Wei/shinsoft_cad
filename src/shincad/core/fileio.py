"""``.shcad`` project file I/O: a zip archive holding a versioned JSON payload."""

from __future__ import annotations

import json
import os
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Any, BinaryIO

import shincad
from shincad.core.document import Document

__all__ = [
    "FILE_EXTENSION",
    "FORMAT_NAME",
    "FORMAT_VERSION",
    "FileFormatError",
    "load_document",
    "read_archive",
    "save_document",
    "write_archive",
]

FORMAT_NAME = "shincad"
FORMAT_VERSION = 1
FILE_EXTENSION = ".shcad"

#: Maximum accepted uncompressed size of ``document.json`` (zip-bomb guard).
MAX_MEMBER_BYTES = 100 * 1024 * 1024

JSON_MEMBER = "document.json"


class FileFormatError(Exception):
    """Raised when a ``.shcad`` file cannot be read or written; message is zh-TW."""


def _fail_opening(file_path: Path, reason: str) -> FileFormatError:
    return FileFormatError(f"無法開啟專案檔 '{file_path}'：{reason}")


def _fail_saving(file_path: Path, reason: str) -> FileFormatError:
    return FileFormatError(f"無法儲存專案檔 '{file_path}'：{reason}")


def _migrate(data: dict[str, Any]) -> dict[str, Any]:
    """Bring an older payload up to the current format version.

    Version 1 is the only version so far, so this is a no-op; older versions
    will need real conversion steps here once the format evolves.
    """
    if data.get("version") == FORMAT_VERSION:
        return data
    raise FileFormatError(f"缺乏移轉路徑的檔案版本：{data.get('version')!r}")


def _payload(document: Document) -> dict[str, Any]:
    return {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "app_version": shincad.__version__,
        "document": document.to_dict(with_view=True),
    }


def save_document(document: Document, path: str | os.PathLike) -> None:
    """Write ``document`` to ``path`` as a ``.shcad`` zip archive, atomically."""
    if not isinstance(document, Document):
        raise TypeError(f"save_document expects a Document, got {type(document).__name__}")
    write_archive(path, _payload(document))


def write_archive(path: str | os.PathLike, payload: dict[str, Any], extra_members: dict[str, bytes] | None = None) -> None:
    """Write ``payload`` (JSON-safe) as ``document.json`` in a zip archive at ``path``, atomically.

    The container shared by the project file (``.shcad``) and the assembly file (``.shasm``). ``extra_members`` are more
    files stored beside ``document.json`` (the thumbnail picture).
    """
    target = Path(path)
    data = json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=False).encode("utf-8")

    handle: BinaryIO | None = None
    tmp_name: str | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            mode="wb",
            suffix=".tmp",
            dir=target.parent,
            delete=False,
        )
        tmp_name = handle.name
        with handle:
            with zipfile.ZipFile(handle, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(JSON_MEMBER, data)
                for member, content in (extra_members or {}).items():
                    zf.writestr(member, content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException as exc:
        if handle is not None:
            try:
                if not handle.closed:
                    handle.close()
            except OSError:
                pass
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        if isinstance(exc, OSError):
            raise _fail_saving(target, str(exc)) from exc
        raise


def _count_member(zf: zipfile.ZipFile, name: str) -> int:
    # getinfo 只會回傳最後一筆同名成員；legitimate 檔案不該有重複名稱。
    return sum(1 for info in zf.infolist() if info.filename == name)


def _read_member(zf: zipfile.ZipFile, name: str, file_path: Path) -> bytes:
    try:
        count = _count_member(zf, name)
        if count == 0:
            raise KeyError(name)
        if count > 1:
            raise FileFormatError(
                f"此檔案不是有效的 {FILE_EXTENSION} 專案檔："
                f"{file_path} 內 {name} 有 {count} 個重複成員"
            )
        info = zf.getinfo(name)
    except KeyError:
        raise _fail_opening(
            file_path, f"此檔案不是有效的 {FILE_EXTENSION} 專案檔：缺少 {name}"
        ) from None
    if info.file_size > MAX_MEMBER_BYTES:
        raise _fail_opening(
            file_path,
            f"{name} 未壓縮大小 {info.file_size} 位元組超過上限 {MAX_MEMBER_BYTES}，"
            "可能是損毀或惡意的檔案",
        )
    try:
        with zf.open(info) as stream:
            return stream.read(MAX_MEMBER_BYTES + 1)
    except (zlib.error, EOFError, NotImplementedError, RuntimeError, OSError) as exc:
        raise _fail_opening(file_path, f"讀取成員 {name} 失敗：{exc}") from exc


def read_archive(path: str | os.PathLike, extension: str = FILE_EXTENSION) -> dict[str, Any]:
    """The JSON object of ``document.json`` in the zip archive at ``path``; ``FileFormatError`` otherwise."""
    file_path = Path(path)
    if not file_path.is_file():
        raise _fail_opening(file_path, "找不到專案檔")
    try:
        with zipfile.ZipFile(file_path) as zf:
            raw = _read_member(zf, JSON_MEMBER, file_path)
    except zipfile.BadZipFile:
        raise _fail_opening(
            file_path, f"此檔案不是有效的 {extension} 專案檔（不是合法的 zip）"
        ) from None
    except FileFormatError:
        raise
    except (zlib.error, EOFError, NotImplementedError, RuntimeError, RecursionError, OSError) as exc:
        raise _fail_opening(file_path, f"讀取失敗：{exc}") from exc

    try:
        data = json.loads(raw.decode("utf-8"))
    except RecursionError as exc:
        raise _fail_opening(
            file_path, f"{JSON_MEMBER} 的 JSON 巢狀結構過深，可能是損毀的檔案"
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _fail_opening(file_path, f"{JSON_MEMBER} 內容不是有效的 JSON：{exc}") from None
    if not isinstance(data, dict):
        raise _fail_opening(file_path, f"{JSON_MEMBER} 的頂層內容必須是物件（object）")
    return data


def load_document(path: str | os.PathLike) -> Document:
    """Load a ``.shcad`` zip archive into a rebuilt :class:`Document`."""
    file_path = Path(path)
    data = read_archive(file_path)

    fmt = data.get("format")
    if fmt != FORMAT_NAME:
        raise _fail_opening(
            file_path, f"不支援的檔案格式：{fmt!r}（需要 {FORMAT_NAME!r}）"
        )

    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise _fail_opening(file_path, f"檔案版本欄位無效：{version!r}")
    if version > FORMAT_VERSION:
        raise _fail_opening(
            file_path,
            f"此專案檔的版本（{version}）比目前支援的版本（{FORMAT_VERSION}）新，"
            "請更新軟體後再開啟。",
        )
    if version < FORMAT_VERSION:
        try:
            data = _migrate(data)
        except FileFormatError as exc:
            raise _fail_opening(file_path, str(exc)) from exc

    record = data.get("document")
    if not isinstance(record, dict):
        raise _fail_opening(file_path, f"{JSON_MEMBER} 缺少 document 欄位或格式不正確")

    try:
        document = Document.from_dict(record)
    except (ValueError, KeyError) as exc:
        raise _fail_opening(file_path, f"專案內容無法解讀：{exc}") from None

    document.rebuild_all()
    return document
