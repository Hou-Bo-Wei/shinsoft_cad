"""The lesson catalogue: every module of ``shincad.tutorials.lessons`` that defines ``LESSON`` (or ``LESSONS``) (no Qt)."""

from __future__ import annotations

import importlib
import logging
import pkgutil

from shincad.tutorials.model import CATEGORIES, Lesson

__all__ = ["all_lessons", "get_lesson", "lessons_by_category", "register_lesson", "reload_catalog"]

_logger = logging.getLogger("shincad.tutorials")
_loaded: dict[str, Lesson] | None = None
#: Lessons added at run time (tests); they join the discovered ones.
_extra: dict[str, Lesson] = {}


def _discover() -> dict[str, Lesson]:
    import shincad.tutorials.lessons as package

    found: dict[str, Lesson] = {}
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda i: i.name):
        if info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{package.__name__}.{info.name}")
        except Exception:  # noqa: BLE001  (one broken lesson must not hide the others)
            _logger.exception("tutorial lesson module %r failed to load", info.name)
            continue
        lessons = list(getattr(module, "LESSONS", []))
        if getattr(module, "LESSON", None) is not None:
            lessons.append(module.LESSON)
        for lesson in lessons:
            if lesson.id in found:
                _logger.error("duplicate tutorial lesson id %r (module %s)", lesson.id, info.name)
                continue
            found[lesson.id] = lesson
    return found


def _all() -> dict[str, Lesson]:
    global _loaded
    if _loaded is None:
        _loaded = _discover()
    return {**_loaded, **_extra}


def all_lessons() -> list[Lesson]:
    """Every lesson, ordered by category (入門, 零件, 組合件, 工程圖, 進階) and number."""
    def key(lesson: Lesson) -> tuple[int, int]:
        category = CATEGORIES.index(lesson.category) if lesson.category in CATEGORIES else len(CATEGORIES)
        return category, lesson.number

    return sorted(_all().values(), key=key)


def get_lesson(lesson_id: str) -> Lesson:
    lessons = _all()
    if lesson_id not in lessons:
        raise KeyError(f"沒有這門課：{lesson_id!r}")
    return lessons[lesson_id]


def lessons_by_category() -> dict[str, list[Lesson]]:
    """Category -> its lessons (only categories that have lessons, in browser order)."""
    result: dict[str, list[Lesson]] = {}
    for lesson in all_lessons():
        result.setdefault(lesson.category, []).append(lesson)
    return result


def register_lesson(lesson: Lesson) -> None:
    """Add a lesson at run time (tests)."""
    _extra[lesson.id] = lesson


def reload_catalog() -> None:
    """Forget the discovered lessons (they are discovered again on the next query) and the run-time ones."""
    global _loaded
    _loaded = None
    _extra.clear()
