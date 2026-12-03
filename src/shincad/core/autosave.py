"""自動儲存與當機復原 (document recovery), without Qt.

While a window has unsaved changes it writes a copy of its document into the recovery folder every few minutes
(``<id>.shcad`` / ``.shasm`` / ``.shdrw`` plus ``<id>.json`` saying whose copy it is). A normal close, a save or a deliberate
「不儲存」 removes the copy. After a crash the copies stay; the next start finds those whose process is gone and offers them
in the 文件復原 pane.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shincad.core.options import app_data_dir, write_json_atomic

__all__ = ["RecoveryEntry", "RecoveryStore", "pid_alive", "recovery_store", "reset_recovery_store"]

_logger = logging.getLogger("shincad.core")
KIND_EXTENSIONS = {"part": ".shcad", "assembly": ".shasm", "drawing": ".shdrw"}
#: Copies older than this are deleted without being offered.
MAX_AGE_DAYS = 14


def pid_alive(pid: int) -> bool:
    """True while a process with ``pid`` runs (never kills it: ``os.kill(pid, 0)`` would on Windows)."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        process = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(kernel32.GetExitCodeProcess(process, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(process)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@dataclass
class RecoveryEntry:
    """One recoverable copy."""

    id: str
    kind: str
    name: str
    #: the file the document was saved as, "" for a document that never was
    original_path: str
    saved_at: float
    pid: int
    file: Path

    @property
    def exists(self) -> bool:
        return self.file.is_file()

    @property
    def title(self) -> str:
        return Path(self.original_path).name if self.original_path else self.name


class RecoveryStore:
    """The recovery folder."""

    def __init__(self, folder: Path | None = None, pid: int | None = None, alive: Callable[[int], bool] = pid_alive) -> None:
        self.folder = Path(folder) if folder is not None else app_data_dir() / "recovery"
        self.pid = os.getpid() if pid is None else pid
        self._alive = alive

    def new_id(self) -> str:
        return uuid.uuid4().hex[:12]

    def _meta_path(self, entry_id: str) -> Path:
        return self.folder / f"{entry_id}.json"

    def _file_path(self, entry_id: str, kind: str) -> Path:
        return self.folder / f"{entry_id}{KIND_EXTENSIONS[kind]}"

    def write(self, entry_id: str, kind: str, name: str, original_path: str | None, writer: Callable[[Path], None]) -> RecoveryEntry:
        """Save a copy: ``writer(path)`` writes the document file; the metadata is written after it, so a crash in between
        leaves no half entry (an entry without metadata is never offered)."""
        if kind not in KIND_EXTENSIONS:
            raise ValueError(f"unknown document kind {kind!r}")
        self.folder.mkdir(parents=True, exist_ok=True)
        file = self._file_path(entry_id, kind)
        writer(file)
        meta = {"id": entry_id, "kind": kind, "name": name, "original_path": original_path or "", "saved_at": time.time(), "pid": self.pid}
        write_json_atomic(self._meta_path(entry_id), meta)
        return RecoveryEntry(entry_id, kind, name, meta["original_path"], meta["saved_at"], self.pid, file)

    def discard(self, entry_id: str) -> None:
        """Remove the copy and its metadata (a missing one is fine)."""
        for path in (self._meta_path(entry_id), *(self.folder / f"{entry_id}{ext}" for ext in KIND_EXTENSIONS.values())):
            try:
                path.unlink()
            except OSError:
                pass

    def _read(self, meta_path: Path) -> RecoveryEntry | None:
        try:
            meta: Any = json.loads(meta_path.read_text(encoding="utf-8"))
            kind = meta["kind"]
            entry = RecoveryEntry(
                str(meta["id"]), kind, str(meta.get("name", "")), str(meta.get("original_path", "")),
                float(meta.get("saved_at", 0)), int(meta.get("pid", 0)), self._file_path(str(meta["id"]), kind),
            )
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return entry if entry.exists else None

    def entries(self) -> list[RecoveryEntry]:
        """Every readable copy, newest first (entries of processes that still run included)."""
        if not self.folder.is_dir():
            return []
        found = [e for e in (self._read(p) for p in self.folder.glob("*.json")) if e is not None]
        return sorted(found, key=lambda e: e.saved_at, reverse=True)

    def recoverable(self) -> list[RecoveryEntry]:
        """The copies left behind by processes that are gone (a crash); too old ones are deleted on the way."""
        result = []
        limit = time.time() - MAX_AGE_DAYS * 86400
        for entry in self.entries():
            if entry.pid == self.pid or self._alive(entry.pid):
                continue
            if entry.saved_at < limit:
                self.discard(entry.id)
                continue
            result.append(entry)
        return result

    def sweep_orphans(self) -> int:
        """Delete files nothing refers to (a copy whose metadata was never written); returns how many."""
        if not self.folder.is_dir():
            return 0
        known = {e.file.name for e in self.entries()} | {f"{e.id}.json" for e in self.entries()}
        removed = 0
        for path in self.folder.iterdir():
            if path.is_file() and path.name not in known and path.suffix in (*KIND_EXTENSIONS.values(), ".json", ".tmp"):
                if time.time() - path.stat().st_mtime > 3600:  # not a copy that is being written right now
                    try:
                        path.unlink()
                        removed += 1
                    except OSError:
                        pass
        return removed

    def clear(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)


_STORE: RecoveryStore | None = None
_STORE_DIR: Path | None = None


def recovery_store() -> RecoveryStore:
    """The process-wide recovery folder (re-created when the data folder changed)."""
    global _STORE, _STORE_DIR
    folder = app_data_dir() / "recovery"
    if _STORE is None or _STORE_DIR != folder:
        _STORE = RecoveryStore(folder)
        _STORE_DIR = folder
    return _STORE


def reset_recovery_store() -> None:
    global _STORE, _STORE_DIR
    _STORE = None
    _STORE_DIR = None
