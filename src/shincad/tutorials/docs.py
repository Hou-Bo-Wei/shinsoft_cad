"""Render lessons as Markdown text lessons (``docs/教學``; no Qt). ``tools/make_tutorial_docs.py`` writes the files."""

from __future__ import annotations

from collections.abc import Iterable

from shincad.tutorials.model import CATEGORIES, KIND_LABELS, Lesson

__all__ = ["image_name", "lesson_filename", "render_index", "render_lesson"]

_NUMERALS = "零一二三四五六七八九十"


def lesson_filename(lesson: Lesson) -> str:
    return f"{lesson.slug}.md"


def image_name(lesson: Lesson, index: int) -> str:
    """File name (inside ``docs/教學/images``) of the screenshot of step ``index`` (0-based)."""
    return f"{lesson.slug}-{index + 1:02d}-{lesson.steps[index].id}.png"


def _numeral(number: int) -> str:
    """Chinese numeral for 0–99 (第十八課, 第二十課)."""
    if number <= 10:
        return _NUMERALS[number]
    if number < 20:
        return "十" + _NUMERALS[number - 10]
    if number < 100:
        tens, ones = divmod(number, 10)
        return _NUMERALS[tens] + "十" + (_NUMERALS[ones] if ones else "")
    return str(number)


def render_lesson(lesson: Lesson, images: Iterable[str] = ()) -> str:
    """The text lesson. ``images`` are the screenshot file names that exist; a step shows its picture when present."""
    available = set(images)
    lines = [
        f"# 第{_numeral(lesson.number)}課　{lesson.title}",
        "",
        f"> {lesson.category}｜在{KIND_LABELS[lesson.kind]}視窗進行｜約 {lesson.minutes} 分鐘｜共 {len(lesson.steps)} 個步驟",
        "",
        lesson.summary,
        "",
        f"**學習目標**：{lesson.goal}",
        "",
    ]
    if lesson.start is not None:
        lines += [f"**起始檔案**：{lesson.start.description or '課程會自動準備好起始檔案。'}", ""]
    lines += [
        "在程式裡按 **說明 → 新手教學…** 開啟這一課，畫面右側的教學窗格會一步一步帶你做，並用橘色閃爍框指出要按的位置；"
        "以下是同樣內容的文字版。",
        "",
    ]
    for index, item in enumerate(lesson.steps):
        lines += [f"## 步驟 {index + 1}　{item.title}", "", item.text.strip(), ""]
        if item.clicks:
            lines += ["**操作**", ""]
            lines += [f"{number}. {click}" for number, click in enumerate(item.clicks, start=1)]
            lines.append("")
        if item.tip:
            lines += [f"> 小提醒：{item.tip}", ""]
        picture = image_name(lesson, index)
        if picture in available:
            lines += [f"![{item.title}](images/{picture})", ""]
    lines += ["---", "", f"回到[教學目錄](README.md)"]
    return "\n".join(lines).rstrip() + "\n"


def render_index(lessons: list[Lesson]) -> str:
    """``README.md`` of ``docs/教學``: the lessons by category."""
    lines = [
        "# ShinCAD 新手教學",
        "",
        "ShinCAD 內建像 SolidWorks 一樣的新手教學：在程式裡按 **說明 → 新手教學…**，選一課開始，右側的教學窗格會一步一步說明要做什麼，"
        "用橘色閃爍框指出要按的按鈕，你完成後自動前進；卡住時按 **示範這一步**。這個資料夾是同樣內容的文字版與截圖，"
        "由 `tools/make_tutorial_docs.py` 從程式裡的課程產生。",
        "",
    ]
    for category in CATEGORIES:
        group = [lesson for lesson in lessons if lesson.category == category]
        if not group:
            continue
        lines += [f"## {category}", "", "| 課程 | 內容 | 時間 | 視窗 |", "|---|---|---|---|"]
        for lesson in group:
            lines.append(
                f"| [第{_numeral(lesson.number)}課　{lesson.title}]({lesson_filename(lesson)}) | {lesson.summary} | "
                f"約 {lesson.minutes} 分鐘 | {KIND_LABELS[lesson.kind]} |"
            )
        lines.append("")
    lines += ["給課程作者：見[撰寫教學](撰寫教學.md)。", ""]
    return "\n".join(lines)
