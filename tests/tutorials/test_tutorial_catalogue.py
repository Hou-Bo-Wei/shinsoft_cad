"""Every registered tutorial lesson: format, style, and its demos end to end without a window.

Parametrised over the catalogue, so a lesson added later is covered automatically (see ``docs/教學/撰寫教學.md``).
"""

from __future__ import annotations

import pytest

from shincad.tutorials import all_lessons
from shincad.tutorials.docs import image_name, render_index, render_lesson
from shincad.tutorials.headless import HeadlessHost
from shincad.tutorials.runner import LessonRunner
from shincad.tutorials.validate import lesson_errors, lesson_warnings

LESSONS = all_lessons()
IDS = [lesson.id for lesson in LESSONS]


def test_the_catalogue_is_not_empty_and_numbers_and_ids_are_unique():
    assert LESSONS, "no lessons found in shincad.tutorials.lessons"
    assert len({lesson.number for lesson in LESSONS}) == len(LESSONS)
    assert len({lesson.id for lesson in LESSONS}) == len(LESSONS)


@pytest.mark.parametrize("lesson", LESSONS, ids=IDS)
def test_lesson_format_has_no_errors(lesson):
    assert lesson_errors(lesson) == []


@pytest.mark.parametrize("lesson", LESSONS, ids=IDS)
def test_lesson_follows_the_style_conventions(lesson):
    assert lesson_warnings(lesson) == []


@pytest.mark.parametrize("lesson", LESSONS, ids=IDS)
def test_demos_run_end_to_end_and_every_check_passes(lesson, tmp_path):
    """Each step's check is false before its demo and true after it; a start file (if any) is the starting document."""
    host = HeadlessHost(lesson.kind, workdir=tmp_path)
    if lesson.start is not None:
        from shincad.tutorials.headless import load_document_of

        path = lesson.start.build(tmp_path)
        kind, document = load_document_of(path)
        assert kind == lesson.kind
        host = HeadlessHost(kind, workdir=tmp_path, document=document)
    runner = LessonRunner(lesson, host, tmp_path)
    runner.run_all(strict=True)
    assert runner.finished
    assert host.sketch() is None and host.form() is None, "the lesson leaves a sketch or a form open"


@pytest.mark.parametrize("lesson", LESSONS, ids=IDS)
def test_lesson_renders_as_a_text_lesson(lesson):
    text = render_lesson(lesson, images=[image_name(lesson, 0)])
    assert text.startswith(f"# 第")
    assert lesson.title in text and lesson.goal in text
    assert text.count("\n## 步驟 ") == len(lesson.steps)
    assert f"images/{image_name(lesson, 0)}" in text


def test_the_index_lists_every_lesson():
    index = render_index(LESSONS)
    for lesson in LESSONS:
        assert f"({lesson.slug}.md)" in index
