"""Tests for the datum display menu (檢視 → 隱藏/顯示項目, also the Heads-up toolbar) in the main window.

Uses the default (real) Qt platform because the offscreen platform cannot
create the OpenGL render window required by QVTKRenderWindowInteractor.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402

ITEM_LABELS = {
    "top": "　上視基準面",
    "front": "　前視基準面",
    "right": "　右視基準面",
    "origin": "檢視原點",
    "axes": "檢視基準軸",
    "reference": "檢視參考幾何",
    "sketches": "檢視草圖",
}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    for _ in range(5):
        qapp.processEvents()
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    for _ in range(3):
        qapp.processEvents()


def _submenu(window):
    for menu_action in window.menuBar().actions():
        if menu_action.text() == "檢視":
            for action in menu_action.menu().actions():
                if action.text() == "隱藏/顯示項目":
                    return action.menu()
    raise AssertionError("檢視 → 隱藏/顯示項目 submenu missing")


def test_visibility_submenu_has_the_checkable_items(window):
    menu = _submenu(window)
    texts = [a.text() for a in menu.actions() if a.text()]
    assert texts == ["檢視基準面", *list(ITEM_LABELS.values()), "檢視草圖限制條件"]
    assert any(b.menu() is menu for b in window.hud.buttons)  # the Heads-up toolbar opens the very same menu
    assert set(window.visibility_actions) == set(ITEM_LABELS)
    for token, action in window.visibility_actions.items():
        assert action.text() == ITEM_LABELS[token]
        assert action.isCheckable() and action.isChecked(), token


def test_hiding_a_plane_updates_the_view_the_document_and_the_tree(window, qapp):
    datum = window.viewport.scene.datum
    assert datum.is_plane_visible("right")
    window.visibility_actions["right"].trigger()
    qapp.processEvents()
    assert not window.visibility_actions["right"].isChecked()
    assert window.controller.document.is_hidden("right")
    assert not datum.is_plane_visible("right") and datum.is_plane_visible("top")
    assert all(actor.GetVisibility() == 0 for actor in datum._plane_actors["right"])
    assert all(actor.GetVisibility() == 1 for actor in datum._plane_actors["top"])
    # not an undo step, but the document is dirty (the file changes)
    assert not window.controller.session.can_undo
    assert window.controller.is_dirty
    window.visibility_actions["right"].trigger()
    assert datum.is_plane_visible("right") and not window.controller.document.is_hidden("right")


def test_origin_axes_and_reference_toggles(window, qapp):
    scene = window.viewport.scene
    window.visibility_actions["origin"].trigger()
    window.visibility_actions["axes"].trigger()
    window.visibility_actions["reference"].trigger()
    qapp.processEvents()
    assert not scene.datum.is_visible("origin")
    assert not scene.datum.is_visible("axes")
    assert scene.datum.is_visible("planes")
    document = window.controller.document
    assert document.is_hidden("origin") and document.is_hidden("axes") and document.is_hidden("reference")


def test_the_tree_menu_hides_and_shows_a_datum_plane_with_a_grey_icon(window, qapp):
    tree = window.feature_tree
    item = tree.topLevelItem(0).child(3)  # 右視基準面
    assert item.text(0) == "右視基準面"
    visible_icon = item.icon(0).pixmap(16, 16).toImage().pixelColor(8, 8).name()
    tree.build_context_menu(item).actions()[-1].trigger()
    qapp.processEvents()
    item = tree.topLevelItem(0).child(3)
    assert window.controller.document.is_hidden("right")
    assert not window.viewport.scene.datum.is_plane_visible("right")
    assert not window.visibility_actions["right"].isChecked()
    assert item.foreground(0).color().name() == "#8c8c8c"
    grey_icon = item.icon(0).pixmap(16, 16).toImage()
    opaque = [grey_icon.pixelColor(x, y) for x in range(16) for y in range(16) if grey_icon.pixelColor(x, y).alpha() > 0]
    assert visible_icon != "" and opaque
    assert all(c.red() == c.green() == c.blue() for c in opaque)  # no colour left
    assert [a.text() for a in tree.build_context_menu(item).actions()] == ["草圖", "顯示"]
    tree.build_context_menu(item).actions()[-1].trigger()
    assert not window.controller.document.is_hidden("right")


def test_hidden_state_survives_save_and_open(window, qapp, tmp_path):
    window.visibility_actions["right"].trigger()
    window.visibility_actions["origin"].trigger()
    path = tmp_path / "visibility.shcad"
    window.controller.save(path)
    assert not window.controller.is_dirty
    window.visibility_actions["right"].trigger()  # show again, then reopen the saved state
    assert window.controller.is_dirty
    window.controller.open(path)
    qapp.processEvents()
    assert window.controller.document.is_hidden("right")
    assert not window.visibility_actions["right"].isChecked()
    assert window.visibility_actions["top"].isChecked()
    assert not window.viewport.scene.datum.is_plane_visible("right")
    assert window.viewport.scene.datum.is_plane_visible("top")
    assert not window.viewport.scene.datum.is_visible("origin")


def test_sketching_hides_planes_and_restores_the_per_plane_switches(window, qapp):
    window.visibility_actions["right"].trigger()
    window.sketch_editor.begin_new("top")
    assert not window.viewport.is_datum_visible("planes")
    window.sketch_editor.cancel(ask=False)
    assert window.viewport.is_datum_visible("planes")
    assert not window.viewport.scene.datum.is_plane_visible("right")
