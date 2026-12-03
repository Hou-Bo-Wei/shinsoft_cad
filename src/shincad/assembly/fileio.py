""".shasm assembly files: the same zip container as ``.shcad``, holding the component list and mates.

Parts are referenced by path, stored relative to the assembly file with the absolute path as a
fallback, so a folder can be moved or shared as a whole.
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import shincad
from shincad.assembly.model import empty_assembly_data
from shincad.assembly.problem import refresh  # noqa: F401  (importing it installs the rebuild hook)
from shincad.assembly.routing_solve import install_hook as _install_routing_hook
from shincad.core.document import Document
from shincad.core.fileio import FileFormatError, read_archive, write_archive

__all__ = ["FILE_EXTENSION", "FORMAT_NAME", "FileFormatError", "load_assembly", "new_assembly_document", "save_assembly"]

FILE_EXTENSION = ".shasm"
FORMAT_NAME = "shincad-assembly"
FORMAT_VERSION = 1
DEFAULT_NAME = "未命名組合件"

_install_routing_hook()


def new_assembly_document(name: str = DEFAULT_NAME) -> Document:
    """A document that holds an (empty) assembly instead of parts."""
    document = Document(name=name)
    document.assembly_data = empty_assembly_data()
    document.rebuild_all()
    return document


def _relative(part_path: str, base: Path) -> str:
    try:
        return os.path.relpath(part_path, base).replace("\\", "/")
    except ValueError:  # another drive: only the absolute path works
        return ""


def save_assembly(document: Document, path: str | os.PathLike) -> None:
    """Write the assembly document to ``path`` (atomically)."""
    if document.assembly_data is None:
        raise TypeError("save_assembly expects an assembly document")
    target = Path(path).resolve()
    record = document.to_dict(with_view=True)
    assembly = copy.deepcopy(record["assembly"])
    for component in assembly["components"]:
        component["rel_path"] = _relative(component["part_path"], target.parent)
    record["assembly"] = assembly
    write_archive(
        target,
        {"format": FORMAT_NAME, "version": FORMAT_VERSION, "app_version": shincad.__version__, "document": record},
    )
    document.runtime["asm_path"] = str(target)
    try:  # 大型組合件: keep the display cache beside the file (only a cache, so a failure is not an error)
        from shincad.assembly import lightweight

        lightweight.write_sidecar(document, target)
    except Exception:  # noqa: BLE001
        pass


def _resolve_part(component: dict[str, Any], base: Path) -> str:
    candidates = []
    if component.get("rel_path"):
        candidates.append((base / component["rel_path"]).resolve())
    if component.get("part_path"):
        candidates.append(Path(component["part_path"]))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return str(candidates[0]) if candidates else ""


def load_assembly(path: str | os.PathLike, lightweight: bool | None = None) -> Document:
    """Open a ``.shasm`` file as a solved assembly document.

    ``lightweight`` (輕量化) opens it without loading the part files the mates do not touch; ``None`` decides by the
    大型組合件模式 threshold option (see ``assembly.lightweight``).
    """
    file_path = Path(path).resolve()
    data = read_archive(file_path, FILE_EXTENSION)
    if data.get("format") != FORMAT_NAME:
        raise FileFormatError(f"無法開啟組合件檔 '{file_path}'：不支援的檔案格式 {data.get('format')!r}")
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version > FORMAT_VERSION:
        raise FileFormatError(f"無法開啟組合件檔 '{file_path}'：檔案版本 {version!r} 不支援，請更新軟體")
    record = data.get("document")
    if not isinstance(record, dict) or not isinstance(record.get("assembly"), dict):
        raise FileFormatError(f"無法開啟組合件檔 '{file_path}'：缺少組合件內容")
    for component in record["assembly"].get("components", []):
        if isinstance(component, dict):
            component["part_path"] = _resolve_part(component, file_path.parent)
    try:
        document = Document.from_dict(record)
    except (ValueError, KeyError) as exc:
        raise FileFormatError(f"無法開啟組合件檔 '{file_path}'：內容無法解讀：{exc}") from None
    from shincad.assembly import lightweight as light

    count = len(record["assembly"].get("components", []))
    document.runtime["asm_path"] = str(file_path)
    document.runtime["lightweight"] = light.should_open_lightweight(count) if lightweight is None else bool(lightweight)
    try:
        document.rebuild_all()
    except ValueError as exc:
        raise FileFormatError(f"無法開啟組合件檔 '{file_path}'：{exc}") from None
    return document
