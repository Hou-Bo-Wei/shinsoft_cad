"""Part files used by an assembly: loaded once, reloaded when the file changes on disk."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path

import cadquery

__all__ = ["PartLibrary", "library"]


@dataclass
class _Entry:
    stamp: tuple[int, int]
    shape: cadquery.Shape | None
    error: str


class PartLibrary:
    """Cache of part shapes keyed by file path; an entry is refreshed when the file's stamp changes."""

    def __init__(self) -> None:
        self._entries: dict[str, _Entry] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _stamp(path: Path) -> tuple[int, int]:
        info = path.stat()
        return (info.st_mtime_ns, info.st_size)

    def load(self, path: str | os.PathLike) -> tuple[cadquery.Shape | None, str]:
        """(shape, "") or (None, zh-TW reason)."""
        from shincad.core.fileio import FileFormatError, load_document

        target = Path(path)
        key = str(target)
        with self._lock:
            try:
                stamp = self._stamp(target)
            except OSError:
                self._entries.pop(key, None)
                return None, f"找不到零件檔 '{target}'"
            entry = self._entries.get(key)
            if entry is not None and entry.stamp == stamp:
                return entry.shape, entry.error
            try:
                document = load_document(target)
            except FileFormatError as exc:
                result = _Entry(stamp, None, str(exc))
            except Exception as exc:  # noqa: BLE001  (a damaged part must not stop the assembly from opening)
                result = _Entry(stamp, None, f"無法讀取零件檔 '{target}'：{exc}")
            else:
                part = document.parts[0] if document.parts else None
                if part is None or part.shape is None:
                    result = _Entry(stamp, None, f"零件檔 '{target.name}' 沒有實體")
                else:
                    result = _Entry(stamp, part.shape, "")
            self._entries[key] = result
            return result.shape, result.error

    def is_stale(self, path: str | os.PathLike) -> bool:
        """True when the file changed (or appeared/vanished) since it was last loaded."""
        key = str(Path(path))
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return False
            try:
                return self._stamp(Path(path)) != entry.stamp
            except OSError:
                return True

    def invalidate(self, path: str | os.PathLike | None = None) -> None:
        with self._lock:
            if path is None:
                self._entries.clear()
            else:
                self._entries.pop(str(Path(path)), None)


#: Shared by every assembly in the process.
library = PartLibrary()
