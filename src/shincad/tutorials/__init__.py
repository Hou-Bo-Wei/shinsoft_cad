"""In-app beginner tutorials (SolidWorks-style 教學): lessons, completion checks, demos and the text lessons.

No Qt in this package; the tutorial pane and the lesson browser live in ``shincad.gui.tutorial_*``.
Lesson format: ``docs/教學/撰寫教學.md``. Typical use::

    from shincad.tutorials import all_lessons, LessonRunner, HeadlessHost
"""

from __future__ import annotations

from shincad.tutorials.catalog import all_lessons, get_lesson, lessons_by_category
from shincad.tutorials.model import (
    CATEGORIES,
    Action,
    Check,
    Lesson,
    StartFile,
    Step,
    check,
    command,
    manual,
    step,
    ui,
)

__all__ = [
    "CATEGORIES", "Action", "Check", "Lesson", "StartFile", "Step", "all_lessons", "check", "command", "get_lesson",
    "lessons_by_category", "manual", "step", "ui",
]
