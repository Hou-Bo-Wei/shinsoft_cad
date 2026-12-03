"""最近開啟的檔案: the list behind 檔案 → 最近開啟 and the 最近文件 pane (kept in ``recent.json`` in the data folder)."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shincad.core.options import app_data_dir, write_json_atomic

__all__ = ["RecentEntry", "RecentFiles", "kind_of_path", "recent_files", "reset_recent_files"]

_logger = logging.getLogger("shincad.core")
RECENT_FILE = "recent.json"
_KINDS = {".shcad": "part", ".shasm": "assembly", ".shdrw": "drawing"}
KIND_LABELS = {"part": "零件", "assembly": "組合件", "drawing": "工程圖"}
HARD_LIMIT = 50


def kind_of_path(path: str | os.PathLike) -> str:
    """``part`` / ``assembly`` / ``drawing`` from the extension; ``other`` for anything else."""
    return _KINDS.get(Path(path).suffix.lower(), "other")


def _norm(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


@dataclass
class RecentEntry:
    path: str
    kind: str
    opened: float

    @property
    def name(self) -> str:
        return Path(self.path).name

    @property
    def exists(self) -> bool:
        return Path(self.path).is_file()


class RecentFiles:
    """Most recent first, each file once; the list survives restarts."""

    def __init__(self, path: Path | None = None, limit: int = 10) -> None:
        self.path = Path(path) if path is not None else app_data_dir() / RECENT_FILE
        self.limit = limit
        self.entries: list[RecentEntry] = []
        self.load()

    def load(self) -> None:
        self.entries = []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        items = data.get("files") if isinstance(data, dict) else None
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
                opened = item.get("opened")
                self.entries.append(RecentEntry(item["path"], kind_of_path(item["path"]), float(opened) if isinstance(opened, (int, float)) else 0.0))

    def save(self) -> bool:
        data: dict[str, Any] = {"files": [{"path": e.path, "opened": e.opened} for e in self.entries]}
        try:
            write_json_atomic(self.path, data)
        except OSError as exc:
            _logger.warning("recent files not written: %s", exc)
            return False
        return True

    def add(self, path: str | os.PathLike, *, when: float | None = None) -> None:
        """Put ``path`` first (a file already in the list moves up); only ShinCAD file types are recorded."""
        kind = kind_of_path(path)
        if kind == "other":
            return
        key = _norm(path)
        self.entries = [e for e in self.entries if _norm(e.path) != key]
        self.entries.insert(0, RecentEntry(str(Path(path).resolve()), kind, time.time() if when is None else when))
        del self.entries[min(self.limit, HARD_LIMIT):]
        self.save()

    def remove(self, path: str | os.PathLike) -> None:
        key = _norm(path)
        self.entries = [e for e in self.entries if _norm(e.path) != key]
        self.save()

    def clear(self) -> None:
        self.entries = []
        self.save()

    def set_limit(self, limit: int) -> None:
        self.limit = limit
        del self.entries[min(limit, HARD_LIMIT):]
        self.save()

    def existing(self) -> list[RecentEntry]:
        """The entries whose file is still there (the list itself keeps the others: a network drive may come back)."""
        return [e for e in self.entries if e.exists]


_RECENT: RecentFiles | None = None
_RECENT_DIR: Path | None = None


def recent_files() -> RecentFiles:
    """The process-wide list, sized by the 系統選項 (re-created when the data folder changed)."""
    global _RECENT, _RECENT_DIR
    from shincad.core.options import app_options

    folder = app_data_dir()
    if _RECENT is None or _RECENT_DIR != folder:
        _RECENT = RecentFiles(folder / RECENT_FILE)
        _RECENT_DIR = folder
    _RECENT.limit = app_options().options.recent_max
    return _RECENT


def reset_recent_files() -> None:
    global _RECENT, _RECENT_DIR
    _RECENT = None
    _RECENT_DIR = None
