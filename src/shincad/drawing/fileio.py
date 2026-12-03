""".shdrw drawing files: the zip container shared with ``.shcad`` / ``.shasm``, holding the drawing dict.

The referenced part or assembly is stored relative to the drawing file (absolute path as a fallback).
"""

from __future__ import annotations

import copy
import os
from datetime import date
from pathlib import Path
from typing import Any

import shincad
from shincad.core.document import Document
from shincad.core.fileio import FileFormatError, read_archive, write_archive
from shincad.drawing.model import empty_drawing_data

__all__ = ["DEFAULT_NAME", "FILE_EXTENSION", "FORMAT_NAME", "FileFormatError", "load_drawing", "new_drawing_document", "save_drawing"]

FILE_EXTENSION = ".shdrw"
FORMAT_NAME = "shincad-drawing"
FORMAT_VERSION = 1
DEFAULT_NAME = "未命名工程圖"
_MODEL_EXTENSIONS = {".shcad": "part", ".shasm": "assembly"}


def model_kind_of(path: str) -> str:
    return _MODEL_EXTENSIONS.get(Path(path).suffix.lower(), "none")


def _part_material_name(model_path: str) -> str:
    """Material name stored in a part file (read from the archive, nothing is rebuilt); empty when there is none."""
    if model_kind_of(model_path) != "part":
        return ""
    try:
        parts = read_archive(model_path, ".shcad")["document"]["parts"]
        material = parts[0].get("material") if parts else None
        return str(material.get("name", "")) if isinstance(material, dict) else ""
    except (OSError, KeyError, IndexError, TypeError, AttributeError, FileFormatError):
        return ""


def new_drawing_document(
    model_path: str = "", name: str = DEFAULT_NAME, *, sheet_size: str = "A3", orientation: str = "landscape", projection: str = "first",
    sheet_format: str = "",
) -> Document:
    """A drawing document with one empty sheet that refers to the part or assembly file at ``model_path``.

    ``sheet_format`` (``CNS``, ``ISO``, ``CNS A3`` … or the path of a ``.shdrt`` file) gives the first sheet that 圖頁格式 instead of
    the fixed default title block."""
    document = Document(name=name)
    document.drawing_data = empty_drawing_data(
        str(Path(model_path).resolve()) if model_path else "", model_kind_of(model_path) if model_path else "none",
        sheet_size, orientation, projection,
    )
    if sheet_format:
        from shincad.drawing.sheet_format import resolve_format_spec
        from shincad.drawing.model import SHEET_SIZES

        sheet = document.drawing_data["sheets"][0]
        fmt, sets_size = resolve_format_spec(sheet_format, sheet)
        if sets_size and fmt.get("size") in SHEET_SIZES:
            sheet["size"] = fmt["size"]
        sheet["format"] = copy.deepcopy(fmt)
    title = document.drawing_data["title"]
    title["date"] = date.today().strftime("%Y-%m-%d")
    if model_path:
        title["name"] = Path(model_path).stem
        title["material"] = _part_material_name(model_path)
    return document


def _relative(path: str, base: Path) -> str:
    if not path:
        return ""
    try:
        return os.path.relpath(path, base).replace("\\", "/")
    except ValueError:  # another drive: only the absolute path works
        return ""


def save_drawing(document: Document, path: str | os.PathLike) -> None:
    """Write the drawing document to ``path`` (atomically)."""
    if document.drawing_data is None:
        raise TypeError("save_drawing expects a drawing document")
    target = Path(path).resolve()
    record = document.to_dict(with_view=True)
    drawing = copy.deepcopy(record["drawing"])
    drawing["model"]["rel_path"] = _relative(drawing["model"].get("path", ""), target.parent)
    record["drawing"] = drawing
    write_archive(
        target,
        {"format": FORMAT_NAME, "version": FORMAT_VERSION, "app_version": shincad.__version__, "document": record},
    )


def _resolve_model(model: dict[str, Any], base: Path) -> str:
    candidates = []
    if model.get("rel_path"):
        candidates.append((base / model["rel_path"]).resolve())
    if model.get("path"):
        candidates.append(Path(model["path"]))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return str(candidates[0]) if candidates else ""


def load_drawing(path: str | os.PathLike) -> Document:
    """Open a ``.shdrw`` file."""
    file_path = Path(path).resolve()
    data = read_archive(file_path, FILE_EXTENSION)
    if data.get("format") != FORMAT_NAME:
        raise FileFormatError(f"無法開啟工程圖檔 '{file_path}'：不支援的檔案格式 {data.get('format')!r}")
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version > FORMAT_VERSION:
        raise FileFormatError(f"無法開啟工程圖檔 '{file_path}'：檔案版本 {version!r} 不支援，請更新軟體")
    record = data.get("document")
    if not isinstance(record, dict) or not isinstance(record.get("drawing"), dict):
        raise FileFormatError(f"無法開啟工程圖檔 '{file_path}'：缺少工程圖內容")
    drawing = record["drawing"]
    if not isinstance(drawing.get("sheets"), list) or not drawing["sheets"]:
        raise FileFormatError(f"無法開啟工程圖檔 '{file_path}'：沒有任何圖頁")
    model = drawing.setdefault("model", {"path": "", "kind": "none"})
    model["path"] = _resolve_model(model, file_path.parent)
    try:
        document = Document.from_dict(record)
        document.rebuild_all()
    except (ValueError, KeyError) as exc:
        raise FileFormatError(f"無法開啟工程圖檔 '{file_path}'：內容無法解讀：{exc}") from None
    return document
