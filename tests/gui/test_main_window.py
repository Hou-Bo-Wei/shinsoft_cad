"""Tests for the main window shell.

Uses the default (real) Qt platform because the offscreen platform cannot
create the OpenGL render window required by QVTKRenderWindowInteractor.
"""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDockWidget  # noqa: E402

from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.kernel.primitives import make_box  # noqa: E402

DISABLED_ACTIONS = ("復原", "重做", "伸長填料", "伸長除料", "刪除特徵")
ENABLED_ACTIONS = ("新建", "開啟…", "儲存", "另存新檔…", "匯出…", "草圖", "適合視窗", "等角視圖", "離開", "關於")

VIEW_SHORTCUTS = {
    "front": "Ctrl+1",
    "back": "Ctrl+2",
    "left": "Ctrl+3",
    "right": "Ctrl+4",
    "top": "Ctrl+5",
    "bottom": "Ctrl+6",
    "iso": "Ctrl+7",
}
VIEW_LABELS = {
    "front": "前視",
    "back": "後視",
    "left": "左視",
    "right": "右視",
    "top": "上視",
    "bottom": "下視",
    "iso": "等角視圖",
}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window_with_events(qapp, *, demo_shape: bool = False):
    window = MainWindow()
    window.show()
    if demo_shape:
        window.viewport.show_shape(make_box(100.0, 60.0, 40.0))
    for _ in range(5):
        qapp.processEvents()
    return window


def test_main_window_shell(qapp):
    window = _window_with_events(qapp)
    try:
        assert window.windowTitle() == "ShinCAD - 未命名"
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
            "草圖",  # sketch mode panel, hidden until a sketch is opened
        }
        assert window.sketch_editor.dock.isHidden() and window.command_manager.current_tab() == "特徵"
        assert window.dockWidgetArea(tree_dock) == Qt.DockWidgetArea.LeftDockWidgetArea
        assert window.dockWidgetArea(props_dock) == Qt.DockWidgetArea.RightDockWidgetArea
        assert window.dockWidgetArea(chat_dock) == Qt.DockWidgetArea.RightDockWidgetArea

        tree = tree_dock.widget()
        assert tree.topLevelItemCount() == 1
        assert tree.topLevelItem(0).text(0) == "零件1"
        assert tree.labels() == ["零件1", "原點", "上視基準面", "前視基準面", "右視基準面"]

        menubar = window.menuBar()
        assert [action.text() for action in menubar.actions()] == ["檔案", "編輯", "檢視", "插入", "工具", "說明"]

        state: dict[str, bool] = {}
        for menu_action in menubar.actions():
            for act in menu_action.menu().actions():
                state[act.text()] = act.isEnabled()
        for text in DISABLED_ACTIONS:
            assert state[text] is False, text
        for text in ENABLED_ACTIONS:
            assert state[text] is True, text

        assert window.viewport.scene.actor_count() == 0  # a new document has no geometry
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()


def test_fit_all_and_iso_view_trigger_render(qapp):
    window = _window_with_events(qapp, demo_shape=True)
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


def test_standard_view_menu_actions_exist_with_shortcuts(qapp):
    window = _window_with_events(qapp)
    try:
        standard_actions = window.standard_view_actions
        assert set(standard_actions) == set(VIEW_SHORTCUTS), set(standard_actions)
        for name, action in standard_actions.items():
            assert action.text() == VIEW_LABELS[name]
            assert action.shortcut().toString() == VIEW_SHORTCUTS[name]
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()


def test_standard_view_trigger_changes_camera(qapp):
    """Standard view shortcuts point the camera; F fits; axes toggles."""
    window = _window_with_events(qapp, demo_shape=True)
    try:
        camera = window.viewport.scene.renderer.GetActiveCamera()

        def frame():
            return (
                tuple(camera.GetPosition()),
                tuple(camera.GetFocalPoint()),
                tuple(camera.GetViewUp()),
            )

        window.viewport.set_view("iso")
        window.viewport.render()
        iso_frame = frame()
        assert iso_frame[0][0] > iso_frame[1][0]

        key_side = {
            Qt.Key_1: ("front", -1),  # front: camera at -Y
            Qt.Key_2: ("back", +1),
            Qt.Key_3: ("left", -1),  # left: camera at -X
            Qt.Key_4: ("right", +1),
            Qt.Key_5: ("top", +1),  # top: camera above (+Z)
            Qt.Key_6: ("bottom", -1),
            Qt.Key_7: ("iso", None),
        }
        axis_index = {"front": 1, "back": 1, "left": 0, "right": 0, "top": 2, "bottom": 2}
        for key, (name, expected_sign) in key_side.items():
            QTest.keyClick(window, key, Qt.ControlModifier)
            for _ in range(3):
                qapp.processEvents()
            assert window.standard_view_actions[name].shortcut().toString() == VIEW_SHORTCUTS[name]
            pos, foc, _ = frame()
            if expected_sign is None:
                # iso differs from the previous (bottom) camera placement
                assert pos[0] > foc[0] and pos[1] < foc[1] and pos[2] > foc[2]
            else:
                axis = axis_index[name]
                sign = pos[axis] - foc[axis]
                assert sign * expected_sign > 0, f"{name} must put the camera on the {'+-'[expected_sign < 0]} side"

        # F (適合視窗): bring the camera close first, fit must pull it back.
        window.viewport.set_view("front")
        pos = tuple(camera.GetPosition())
        foc = tuple(camera.GetFocalPoint())
        direction = tuple(pos[i] - foc[i] for i in range(3))
        length = math.dist(pos, foc)
        camera.SetPosition(
            foc[0] + direction[0] * 10.0,
            foc[1] + direction[1] * 10.0,
            foc[2] + direction[2] * 10.0,
        )
        window.viewport.render()
        QTest.keyClick(window, Qt.Key_F)
        for _ in range(3):
            qapp.processEvents()
        fitted = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
        assert fitted == pytest.approx(length, rel=1e-6), (
            "F (fit-to-window) must restore the distance that fit_all had"
        )

        # Focal point projects inside the rendered window.
        renderer = window.viewport.scene.renderer
        renderer.SetWorldPoint(*camera.GetFocalPoint(), 1.0)
        renderer.WorldToDisplay()
        dx, dy, _ = renderer.GetDisplayPoint()
        w, h = window.viewport._vtk_widget.GetRenderWindow().GetSize()
        assert 0.0 <= dx <= w and 0.0 <= dy <= h

        # Axis marker toggle reactions.
        marker = window.viewport._axes_marker
        assert marker.GetEnabled()
        window.viewport.set_axes_marker_visible(False)
        assert not marker.GetEnabled()
        window.viewport.set_axes_marker_visible(True)
        assert marker.GetEnabled()
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()
