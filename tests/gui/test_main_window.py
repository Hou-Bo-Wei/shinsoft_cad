"""Tests for the main window shell.

Uses the default (real) Qt platform because the offscreen platform cannot
create the OpenGL render window required by QVTKRenderWindowInteractor.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDockWidget  # noqa: E402

from shincad.gui.main_window import MainWindow  # noqa: E402

DISABLED_ACTIONS = ("新建", "開啟…", "儲存", "復原", "重做")
ENABLED_ACTIONS = ("適合視窗", "等角視圖", "離開", "關於")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window_with_events(qapp):
    window = MainWindow()
    window.show()
    for _ in range(5):
        qapp.processEvents()
    return window


def test_main_window_shell(qapp):
    window = _window_with_events(qapp)
    try:
        assert window.windowTitle() == "ShinCAD"
        assert window.statusBar().currentMessage() == "就緒"

        tree_dock, props_dock, chat_dock = (
            window.tree_dock,
            window.props_dock,
            window.chat_dock,
        )
        assert {dock.windowTitle() for dock in window.findChildren(QDockWidget)} == {
            "特徵樹",
            "屬性",
            "對話助手",
        }
        assert window.dockWidgetArea(tree_dock) == Qt.DockWidgetArea.LeftDockWidgetArea
        assert window.dockWidgetArea(props_dock) == Qt.DockWidgetArea.RightDockWidgetArea
        assert window.dockWidgetArea(chat_dock) == Qt.DockWidgetArea.RightDockWidgetArea

        tree = tree_dock.widget()
        assert tree.topLevelItemCount() == 1
        assert tree.topLevelItem(0).text(0) == "零件1"

        menubar = window.menuBar()
        assert [action.text() for action in menubar.actions()] == ["檔案", "編輯", "檢視", "說明"]

        state: dict[str, bool] = {}
        for menu_action in menubar.actions():
            for act in menu_action.menu().actions():
                state[act.text()] = act.isEnabled()
        for text in DISABLED_ACTIONS:
            assert state[text] is False, text
        for text in ENABLED_ACTIONS:
            assert state[text] is True, text

        assert window.viewport.scene.actor_count() >= 1
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()


def test_fit_all_and_iso_view_trigger_render(qapp):
    window = _window_with_events(qapp)
    try:
        rw = window.viewport._vtk_widget.GetRenderWindow()
        rw.AddObserver("EndEvent", lambda obj, evt: calls.append(True))
        calls: list[bool] = []
        before = len(calls)

        window.viewport.fit_all()
        after_fit = len(calls)
        window.viewport.iso_view()
        after_iso = len(calls)

        assert after_fit > before, "fit_all() did not trigger a render"
        assert after_iso > after_fit, "iso_view() did not trigger a render"
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()


def test_finalize_called_on_close(qapp):
    finalize_calls: list[int] = []
    window = _window_with_events(qapp)
    original = window.viewport.finalize

    def counting_finalize() -> None:
        finalize_calls.append(1)
        original()

    window.viewport.finalize = counting_finalize  # type: ignore[method-assign]
    try:
        window.close()
        for _ in range(3):
            qapp.processEvents()
        assert finalize_calls, "MainWindow.close() did not call viewport.finalize()"
    finally:
        original()
