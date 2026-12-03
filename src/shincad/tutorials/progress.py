"""Which steps and lessons the learner has done, kept as JSON in the user's data folder (no Qt)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from shincad.core.options import app_data_dir, write_json_atomic

__all__ = ["ProgressStore", "progress_store"]

_logger = logging.getLogger("shincad.tutorials")
FILE_NAME = "tutorial_progress.json"
FORMAT_VERSION = 1


class ProgressStore:
    """``{lesson id: {"steps": [step ids], "finished": bool}}`` in ``tutorial_progress.json``."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else app_data_dir() / FILE_NAME
        self._data: dict[str, dict] = {}
        self.load()

    def load(self) -> None:
        self._data = {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            _logger.warning("tutorial progress %s unreadable: %s", self.path, exc)
            return
        lessons = raw.get("lessons") if isinstance(raw, dict) else None
        if isinstance(lessons, dict):
            for lesson_id, record in lessons.items():
                if isinstance(lesson_id, str) and isinstance(record, dict):
                    steps = [s for s in record.get("steps", []) if isinstance(s, str)]
                    self._data[lesson_id] = {"steps": steps, "finished": bool(record.get("finished"))}

    def save(self) -> bool:
        try:
            write_json_atomic(self.path, {"version": FORMAT_VERSION, "lessons": self._data})
        except OSError as exc:
            _logger.warning("tutorial progress %s not written: %s", self.path, exc)
            return False
        return True

    def _record(self, lesson_id: str) -> dict:
        return self._data.setdefault(lesson_id, {"steps": [], "finished": False})

    def done_steps(self, lesson_id: str) -> list[str]:
        return list(self._data.get(lesson_id, {}).get("steps", []))

    def is_finished(self, lesson_id: str) -> bool:
        return bool(self._data.get(lesson_id, {}).get("finished"))

    def mark_step(self, lesson_id: str, step_id: str) -> None:
        record = self._record(lesson_id)
        if step_id not in record["steps"]:
            record["steps"].append(step_id)
            self.save()

    def finish(self, lesson_id: str) -> None:
        self._record(lesson_id)["finished"] = True
        self.save()

    def reset(self, lesson_id: str) -> None:
        """Start the lesson over (the 「已完成」 mark stays until it is finished again)."""
        record = self._record(lesson_id)
        record["steps"] = []
        self.save()


_store: ProgressStore | None = None
_store_path: Path | None = None


def progress_store() -> ProgressStore:
    """The store of the current data folder (re-created when ``SHINCAD_DATA_DIR`` changes, as in tests)."""
    global _store, _store_path
    path = app_data_dir() / FILE_NAME
    if _store is None or _store_path != path:
        _store, _store_path = ProgressStore(path), path
    return _store
