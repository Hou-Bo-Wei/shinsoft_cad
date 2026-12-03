"""Static checks of lessons: format errors and style warnings (no Qt, no window)."""

from __future__ import annotations

import re
from pathlib import Path

from shincad.tutorials import checks
from shincad.tutorials.markup import plain_text
from shincad.tutorials.model import CATEGORIES, KINDS, NUMBER_RANGES, Lesson
from shincad.tutorials.targets import TargetError, parse_target
from shincad.tutorials.ui_ops import validate_ui_params

__all__ = ["IMAGE_DIR", "MAX_STEPS", "MIN_STEPS", "lesson_errors", "lesson_warnings"]

IMAGE_DIR = Path(__file__).resolve().parent / "images"
#: Lessons have 8–20 steps (a hard error outside 4–30, a warning outside 8–20).
MIN_STEPS, MAX_STEPS = 8, 20
_ID = re.compile(r"^[a-z][a-z0-9_-]{0,40}$")
_STEP_ID = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_SENTENCE_END = re.compile(r"[。！？!?]")


def lesson_errors(lesson: Lesson) -> list[str]:
    """Format errors: the lesson cannot work (or cannot be found) like this."""
    from shincad.core.commands import default_registry

    problems: list[str] = []
    where = f"課程 {lesson.id}"
    if not _ID.match(lesson.id):
        problems.append(f"{where}：id 只能用小寫英文、數字、- _，並以字母開頭")
    if lesson.category not in CATEGORIES:
        problems.append(f"{where}：類別 {lesson.category!r} 要是 {'、'.join(CATEGORIES)}")
    elif not NUMBER_RANGES[lesson.category][0] <= lesson.number <= NUMBER_RANGES[lesson.category][1]:
        low, high = NUMBER_RANGES[lesson.category]
        problems.append(f"{where}：{lesson.category}的編號要在 {low}–{high}，收到 {lesson.number}")
    if lesson.kind not in KINDS:
        problems.append(f"{where}：kind 要是 {'、'.join(KINDS)}")
    for name in ("title", "summary", "goal"):
        if not getattr(lesson, name).strip():
            problems.append(f"{where}：{name} 不可空白")
    if not isinstance(lesson.minutes, int) or lesson.minutes < 1:
        problems.append(f"{where}：minutes 要是正整數")
    if not 4 <= len(lesson.steps) <= 30:
        problems.append(f"{where}：步驟數 {len(lesson.steps)} 不合理（至少 4、最多 30）")
    seen: set[str] = set()
    registry = default_registry()
    for number, lesson_step in enumerate(lesson.steps, start=1):
        label = f"{where} 步驟 {number}（{lesson_step.id}）"
        if not _STEP_ID.match(lesson_step.id):
            problems.append(f"{label}：id 只能用小寫英文、數字、_，並以字母開頭")
        if lesson_step.id in seen:
            problems.append(f"{label}：id 重複")
        seen.add(lesson_step.id)
        if not lesson_step.title.strip() or not lesson_step.text.strip():
            problems.append(f"{label}：title 與 text 不可空白")
        if any(not click.strip() for click in lesson_step.clicks):
            problems.append(f"{label}：clicks 有空白項目")
        if lesson_step.shot not in ("auto", "before", "after"):
            problems.append(f"{label}：shot 要是 auto、before 或 after")
        if lesson_step.image and not (IMAGE_DIR / lesson_step.image).is_file():
            problems.append(f"{label}：找不到圖片 {lesson_step.image}（放在 {IMAGE_DIR}）")
        for text in lesson_step.targets:
            try:
                parse_target(text)
            except TargetError as exc:
                problems.append(f"{label}：{exc}")
        problems += [f"{label}：{p}" for p in checks.validate_check(lesson_step.check, lesson.kind)]
        if not lesson_step.check.is_manual and not lesson_step.demo:
            problems.append(f"{label}：有自動檢查的步驟一定要有示範（demo）")
        for action in lesson_step.demo:
            if action.kind == "ui":
                problems += [f"{label}：{p}" for p in validate_ui_params(action.name, action.params)]
            elif action.kind == "command":
                try:
                    registry.get(action.name)
                except KeyError:
                    problems.append(f"{label}：沒有指令 {action.name!r}")
            else:
                problems.append(f"{label}：動作種類 {action.kind!r} 不認得")
    return problems


def lesson_warnings(lesson: Lesson) -> list[str]:
    """Style warnings (the conventions of ``docs/教學/撰寫教學.md``)."""
    problems: list[str] = []
    where = f"課程 {lesson.id}"
    if not MIN_STEPS <= len(lesson.steps) <= MAX_STEPS:
        problems.append(f"{where}：步驟數 {len(lesson.steps)}，建議 {MIN_STEPS}–{MAX_STEPS} 步")
    for number, lesson_step in enumerate(lesson.steps, start=1):
        label = f"{where} 步驟 {number}（{lesson_step.id}）"
        prose = "\n".join(line for line in lesson_step.text.splitlines() if not re.match(r"^\s*([-*]|\d+[.)])\s", line))
        sentences = len(_SENTENCE_END.findall(plain_text(prose)))
        if sentences < 2 or sentences > 5:
            problems.append(f"{label}：說明有 {sentences} 句，建議 2–5 句")
        if len(plain_text(lesson_step.text)) > 420:
            problems.append(f"{label}：說明太長（超過 420 字），拆成兩個步驟")
        if not lesson_step.clicks and not lesson_step.check.is_manual:
            problems.append(f"{label}：需要動手的步驟要寫 clicks（確切的點擊順序）")
        if not lesson_step.targets and not lesson_step.check.is_manual:
            problems.append(f"{label}：沒有 targets，畫面上不會有提示框")
    return problems
