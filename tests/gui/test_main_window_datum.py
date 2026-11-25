"""Tests for the datum display menu actions in the main window.

Uses the default (real) Qt platform because the offscreen platform cannot
create the OpenGL render window required by QVTKRenderWindowInteractor.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.gui.main_window import MainWindow  # noqa: E402

DATUM_LABELS = {
    "origin": "顯示原點",
    "planes": "顯示基準面",
    "axes": "顯示座標軸（模型空間）",
}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _window_with_events(qapp):
    window = MainWindow()
    window.show()
    for _ in range(5):
        qapp.processEvents()
    return window


def test_datum_actions_exist_in_view_menu(qapp):
    window = _window_with_events(qapp)
    try:
        menubar = window.menuBar()
        view_menu = None
        for menu_action in menubar.actions():
            if menu_action.text() == "檢視":
                view_menu = menu_action.menu()
        assert view_menu is not None, "檢視 menu missing"

        actions = list(view_menu.actions())
        labels = [action.text() for action in actions]
        for label in DATUM_LABELS.values():
            assert label in labels, label

        datum_actions = window.datum_actions
        assert set(datum_actions) == set(DATUM_LABELS), set(datum_actions)
        for kind, action in datum_actions.items():
            assert action.text() == DATUM_LABELS[kind]
            assert action.isCheckable()
            assert action.isChecked(), kind
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()


def test_datum_actions_sync_with_viewport(qapp):
    window = _window_with_events(qapp)
    try:
        viewport = window.viewport
        for kind in DATUM_LABELS:
            assert viewport.is_datum_visible(kind) is True

        # A menu click toggles the checkable action and passes the new state
        # to triggered(bool): one trigger() must therefore hide the planes.
        action = window.datum_actions["planes"]
        action.trigger()
        for _ in range(3):
            qapp.processEvents()
        assert viewport.is_datum_visible("planes") is False
        assert not action.isChecked()

        action.trigger()
        for _ in range(3):
            qapp.processEvents()
        assert viewport.is_datum_visible("planes") is True
        assert action.isChecked()
    finally:
        window.close()
        for _ in range(3):
            qapp.processEvents()
