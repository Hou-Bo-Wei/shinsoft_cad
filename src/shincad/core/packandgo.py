"""打包 (Pack and Go): copy an assembly or drawing together with every file it refers to into one folder (or zip).

An assembly refers to its component files (parts and subassemblies), a drawing to its part or assembly. The copies are
rewritten to find each other again: every reference becomes a path relative to the packed file (and, in a folder, the new
absolute path too). Files that cannot be found are listed in ``PackResult.missing`` and their references stay as they were.
Nothing is rebuilt: the archives are read as JSON.
"""

from __future__ import annotations

import copy
import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shincad.core.fileio import FileFormatError, read_archive, write_archive
from shincad.core.thumbnail import THUMBNAIL_MEMBER, read_thumbnail

__all__ = ["PackError", "PackResult", "collect_references", "pack_and_go"]

_EXTENSIONS = (".shcad", ".shasm", ".shdrw")


class PackError(Exception):
    """Packing is not possible; the message is zh-TW."""


@dataclass
class PackResult:
    destination: Path
    #: (source file, copy) pairs, the packed file first
    files: list[tuple[Path, Path]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    zip_path: Path | None = None

    @property
    def main(self) -> Path:
        return self.files[0][1]


def _resolve(base: Path, rel: str, absolute: str) -> Path | None:
    candidates = []
    if rel:
        candidates.append((base / rel).resolve())
    if absolute:
        candidates.append(Path(absolute))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def _references(path: Path) -> list[tuple[str, str, str]]:
    """The files ``path`` refers to as (what, relative path, absolute path); parts refer to nothing."""
    suffix = path.suffix.lower()
    if suffix == ".shcad":
        return []
    record = read_archive(path, suffix).get("document")
    if not isinstance(record, dict):
        return []
    found: list[tuple[str, str, str]] = []
    if suffix == ".shasm" and isinstance(record.get("assembly"), dict):
        for index, component in enumerate(record["assembly"].get("components", [])):
            if isinstance(component, dict):
                found.append((f"零組件 {component.get('name') or component.get('id') or index + 1}", str(component.get("rel_path") or ""), str(component.get("part_path") or "")))
    elif suffix == ".shdrw" and isinstance(record.get("drawing"), dict):
        model = record["drawing"].get("model")
        if isinstance(model, dict) and (model.get("path") or model.get("rel_path")):
            found.append(("工程圖的模型", str(model.get("rel_path") or ""), str(model.get("path") or "")))
    return found


def collect_references(source: str | os.PathLike) -> tuple[list[Path], list[str]]:
    """Every file needed to open ``source`` (itself first, each once) and the descriptions of the references that do not resolve."""
    root = Path(source).resolve()
    if root.suffix.lower() not in _EXTENSIONS or not root.is_file():
        raise PackError(f"找不到要打包的 ShinCAD 檔案：{source}")
    order: list[Path] = []
    missing: list[str] = []
    seen: set[str] = set()
    pending = [root]
    while pending:
        current = pending.pop(0)
        key = os.path.normcase(str(current))
        if key in seen:
            continue
        seen.add(key)
        order.append(current)
        try:
            references = _references(current)
        except FileFormatError as exc:
            raise PackError(str(exc)) from None
        for what, rel, absolute in references:
            target = _resolve(current.parent, rel, absolute)
            if target is None:
                missing.append(f"{current.name} 的{what}：{rel or absolute}")
            elif target.suffix.lower() in _EXTENSIONS:
                pending.append(target)
            else:
                missing.append(f"{current.name} 的{what}不是 ShinCAD 檔案：{target}")
    return order, missing


def _unique_names(files: list[Path]) -> dict[str, str]:
    """Normalised source path -> the file name in the package (a second file of the same name becomes ``name_2.ext``)."""
    used: set[str] = set()
    names: dict[str, str] = {}
    for file in files:
        name = file.name
        counter = 2
        while name.lower() in used:
            name = f"{file.stem}_{counter}{file.suffix}"
            counter += 1
        used.add(name.lower())
        names[os.path.normcase(str(file))] = name
    return names


def _relative(target: Path, base: Path) -> str:
    return os.path.relpath(target, base).replace("\\", "/")


def _rewrite(source: Path, target: Path, mapping: dict[str, Path], *, absolute: bool) -> None:
    """Write ``source`` to ``target`` with its references pointing at the copies (``mapping``: normalised source -> copy)."""
    suffix = source.suffix.lower()
    payload: dict[str, Any] = copy.deepcopy(read_archive(source, suffix))
    extras = {}
    thumbnail = read_thumbnail(source)
    if thumbnail is not None:
        extras[THUMBNAIL_MEMBER] = thumbnail
    record = payload.get("document") if isinstance(payload.get("document"), dict) else {}

    def fix(holder: dict[str, Any], rel_key: str, abs_key: str) -> None:
        resolved = _resolve(source.parent, str(holder.get(rel_key) or ""), str(holder.get(abs_key) or ""))
        copy_path = mapping.get(os.path.normcase(str(resolved))) if resolved is not None else None
        if copy_path is None:
            return
        rel = _relative(copy_path, target.parent)
        holder[rel_key] = rel
        holder[abs_key] = str(copy_path) if absolute else rel

    if suffix == ".shasm" and isinstance(record.get("assembly"), dict):
        for component in record["assembly"].get("components", []):
            if isinstance(component, dict):
                fix(component, "rel_path", "part_path")
    elif suffix == ".shdrw" and isinstance(record.get("drawing"), dict) and isinstance(record["drawing"].get("model"), dict):
        fix(record["drawing"]["model"], "rel_path", "path")
    write_archive(target, payload, extras)


def pack_and_go(source: str | os.PathLike, destination: str | os.PathLike, *, as_zip: bool = False) -> PackResult:
    """Pack ``source`` and everything it needs.

    ``destination`` is a folder (created; it must not already hold files of the same names) or, with ``as_zip``, the zip file
    to write. Raises ``PackError`` (zh-TW) when something is in the way.
    """
    files, missing = collect_references(source)
    names = _unique_names(files)
    destination = Path(destination)
    zip_path: Path | None = None
    if as_zip:
        zip_path = destination if destination.suffix.lower() == ".zip" else destination.with_suffix(".zip")
        work = Path(tempfile.mkdtemp(prefix="shincad_pack_"))
    else:
        work = destination
        if destination.exists() and not destination.is_dir():
            raise PackError(f"目的地不是資料夾：{destination}")
        clash = [names[os.path.normcase(str(f))] for f in files if (destination / names[os.path.normcase(str(f))]).exists()]
        if clash:
            raise PackError(f"目的資料夾已有同名檔案：{'、'.join(clash)}")
    try:
        work.mkdir(parents=True, exist_ok=True)
        mapping = {os.path.normcase(str(f)): work / names[os.path.normcase(str(f))] for f in files}
        result = PackResult(destination=zip_path or destination, missing=missing, zip_path=zip_path)
        for file in files:
            target = mapping[os.path.normcase(str(file))]
            if file.suffix.lower() == ".shcad":
                shutil.copy2(file, target)
            else:
                _rewrite(file, target, mapping, absolute=not as_zip)
            result.files.append((file, target))
        if zip_path is not None:
            zip_path.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for _source, copy_path in result.files:
                    archive.write(copy_path, copy_path.name)
            result.files = [(src, Path(zip_path.name) / dst.name) for src, dst in result.files]
    except OSError as exc:
        raise PackError(f"打包失敗：{exc}") from None
    finally:
        if as_zip:
            shutil.rmtree(work, ignore_errors=True)
    return result
