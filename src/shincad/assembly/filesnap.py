"""Undo for commands that rewrite files next to the assembly (the part files of ``ext_ref_*``, a subassembly's SpeedPak).

The assembly's undo restores document snapshots, which know nothing about other files. So such a command writes its
file through :func:`write_file`: the bytes before and after are kept in memory (``document.runtime``) and a short
revision token of the new content is stored in ``Assembly.file_revs``. The token is part of the snapshot, so undo /
redo brings back the old / new token, and :func:`sync` -- called whenever the assembly is rebuilt -- puts the file
bytes that belong to the token back on disk. A file somebody else changed in the meantime is left alone.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from shincad.assembly import nested
from shincad.assembly.library import library

__all__ = ["revert_note", "sync", "write_file"]

_logger = logging.getLogger("shincad.assembly")
_KEY = "file_snaps"


def _token(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:12]


def _store(document: Any) -> dict:
    return document.runtime.setdefault(_KEY, {"blobs": {}, "current": {}, "original": {}, "notes": []})


def _key(path: Path) -> str:
    return str(path.resolve())


def _drop_caches(path: Path) -> None:
    library.invalidate(path)
    nested._SUB_CACHE.pop(str(path), None)  # noqa: SLF001  (a rewritten subassembly file must be read again)


def write_file(document: Any, assembly: Any, path: str | Path, writer: Callable[[Path], None]) -> None:
    """Run ``writer(path)`` (it saves the file) and make that undoable with the assembly's undo.

    The caller commits ``assembly`` afterwards (the new token is stored in it; without a commit nothing is undoable).
    """
    target = Path(path)
    before = target.read_bytes() if target.is_file() else None
    writer(target)
    after = target.read_bytes()
    _drop_caches(target)
    if before == after:
        return
    store = _store(document)
    key = _key(target)
    if before is not None:
        store["blobs"].setdefault(_token(before), before)
        store["original"].setdefault(key, _token(before))
    token = _token(after)
    store["blobs"][token] = after
    store["current"][key] = token
    assembly.file_revs[key] = token


def sync(document: Any, assembly: Any) -> list[str]:
    """Make the files on disk match the revision tokens of ``assembly`` (after an undo or redo); the paths rewritten."""
    store = document.runtime.get(_KEY)
    if not store or not store["current"]:
        return []
    written: list[str] = []
    for key, current in list(store["current"].items()):
        wanted = assembly.file_revs.get(key) or store["original"].get(key)
        if wanted is None or wanted == current or wanted not in store["blobs"]:
            continue
        path = Path(key)
        try:
            on_disk = _token(path.read_bytes()) if path.is_file() else None
        except OSError:
            continue
        if on_disk != current:
            store["notes"].append(f"檔案「{path.name}」在組合件外被改過，沒有還原")
            store["current"][key] = on_disk or current
            continue
        try:
            path.write_bytes(store["blobs"][wanted])
        except OSError:
            _logger.exception("could not restore %s", path)
            continue
        store["current"][key] = wanted
        _drop_caches(path)
        written.append(key)
    return written


def revert_note(document: Any) -> list[str]:
    """Messages about files that could not be restored by the last sync (and forget them)."""
    store = document.runtime.get(_KEY)
    if not store:
        return []
    notes, store["notes"] = list(store["notes"]), []
    return notes
