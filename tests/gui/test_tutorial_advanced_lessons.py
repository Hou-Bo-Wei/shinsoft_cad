"""Wave BJ: the advanced part lessons 13-18 (鈑金, 熔接件, 曲面, 模具工具, 靜態應力分析, 組態與評估) run end to end in a real part window (demo of every step, the checks turn true, the lesson advances).

Real Qt platform, real VTK window on the secondary screen (``tests/gui/conftest.py``). The headless run and the resulting
document are covered by ``tests/tutorials/test_tutorial_lessons_advanced.py``; this file proves the same demos and checks work against the window.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.tutorials import all_lessons  # noqa: E402

LESSON_IDS = ["sheet-metal", "weldment", "surfaces", "mold-tools", "stress-analysis", "configurations"]
KNOWN = {lesson.id for lesson in all_lessons()}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def never_ask_to_save(monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)


def _pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


def _wait(qapp, condition, seconds: float = 3.0) -> bool:
    for _ in range(int(seconds * 50)):
        _pump(qapp, 1)
        if condition():
            return True
        QTest.qWait(20)
    return condition()


@pytest.fixture
def window(qapp):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    win.tutorial_ui._advance_timer.setInterval(20)
    yield win
    win.tutorial_ui.end()
    win.sketch_editor.shutdown()
    win.close()
    _pump(qapp)


@pytest.mark.parametrize("lesson_id", [i for i in LESSON_IDS if i in KNOWN])
def test_the_demo_of_every_step_completes_it_in_the_real_window(lesson_id, window, qapp):
    ui = window.tutorial_ui.start_lesson(lesson_id)
    assert ui is not None
    runner = ui.runner
    target_window = ui.window
    try:
        for number in range(len(runner.lesson.steps)):
            assert runner.index == number, f"stuck at {runner.step.id}: {ui.pane.status.text()}"
            step = runner.step
            if step.check.is_manual:
                ui.next()
                continue
            assert not runner.check_now(), f"{step.id}: already true before the demo"
            ui.demo()
            assert step.id in runner.done, f"the demo did not complete {step.id}: {ui.pane.status.text()}"
            if runner.at_last:
                break
            assert _wait(qapp, lambda n=number: runner.index == n + 1), f"no automatic advance after {step.id}"
        assert ui.finished
        part = target_window.controller.part
        assert all(status.state != "error" for status in part.statuses.values())
    finally:
        if target_window is not window:
            ui.end()
            target_window.sketch_editor.shutdown()
            target_window.close()
            _pump(qapp)
