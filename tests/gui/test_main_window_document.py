"""MainWindow wired to the document: edit menu, insert flow, viewport sync, close prompt.

Real Qt platform and a real VTK window (see tests/gui/conftest.py).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtGui import QKeySequence  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def window(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


def _action(window, text):
    for menu_action in window.menuBar().actions():
        for action in menu_action.menu().actions():
            if action.text() == text:
                return action
    raise AssertionError(text)


def _camera_state(window):
    camera = window.viewport.scene.renderer.GetActiveCamera()
    return tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())


def test_new_window_is_an_empty_untitled_part(window):
    assert window.windowTitle() == "ShinCAD - 未命名"
    assert window.feature_tree.labels()[0] == "零件1"
    assert window.viewport.scene.actor_count() == 0
    assert window.controller.part.features == []


def test_shortcuts_are_assigned(window):
    assert window.new_action.shortcut() == QKeySequence("Ctrl+N")
    assert window.open_action.shortcut() == QKeySequence("Ctrl+O")
    assert window.save_action.shortcut() == QKeySequence("Ctrl+S")
    assert window.save_as_action.shortcut() == QKeySequence("Ctrl+Shift+S")
    assert window.undo_action.shortcut() == QKeySequence("Ctrl+Z")
    assert QKeySequence("Ctrl+Y") in window.redo_action.shortcuts()
    assert QKeySequence("Ctrl+Shift+Z") in window.redo_action.shortcuts()
    for text in ("匯出…", "另存新檔…"):
        assert _action(window, text).isEnabled()


def test_edit_actions_follow_history_and_show_labels(window, qapp):
    controller = window.controller
    assert not window.undo_action.isEnabled() and not window.redo_action.isEnabled()
    add_sketch(controller)
    assert window.undo_action.isEnabled()
    assert window.undo_action.text() == "復原 新增特徵"
    assert window.windowTitle() == "ShinCAD - 未命名*"
    window.undo_action.trigger()
    assert not window.undo_action.isEnabled()
    assert window.redo_action.isEnabled()
    assert window.redo_action.text() == "重做 新增特徵"
    assert window.windowTitle() == "ShinCAD - 未命名"
    window.redo_action.trigger()
    assert window.controller.part.features and window.undo_action.isEnabled()


def test_insert_actions_need_a_selected_sketch(window):
    controller = window.controller
    assert not window.extrude_boss_action.isEnabled() and not window.extrude_cut_action.isEnabled()
    assert window.sketch_action.isEnabled()  # 插入 → 草圖 needs no selection (it asks for a plane)
    sketch_id = add_sketch(controller)
    assert not window.extrude_boss_action.isEnabled()  # nothing selected yet
    window.feature_tree.select_feature(sketch_id)
    assert window.extrude_boss_action.isEnabled() and window.extrude_cut_action.isEnabled()
    assert window.command_manager.button_for(window.extrude_boss_action) is not None
    extrude_id = add_extrude(controller, sketch_id)
    window.feature_tree.select_feature(extrude_id)
    assert not window.extrude_boss_action.isEnabled()


def test_extrude_from_selected_sketch_shows_shape_and_keeps_camera(window, qapp):
    controller = window.controller
    sketch_id = add_sketch(controller)
    assert window.viewport.scene.actor_count() == 0  # a sketch alone has no solid yet
    window.feature_tree.select_feature(sketch_id)
    window.extrude_boss_action.trigger()
    panel = window.property_panel
    assert panel.mode == "new"
    assert panel.field_widget("depth").text() == "10"
    assert panel.field_widget("sketch").currentData() == sketch_id
    panel.apply_button.click()
    _pump(qapp)
    assert [f.type for f in controller.part.features] == ["sketch", "extrude"]
    assert window.viewport.scene.actor_count() > 0
    assert window.feature_tree.selected_feature().type == "extrude"
    assert window.windowTitle().endswith("*")
    first_camera = _camera_state(window)
    bounds = window.viewport.scene.model_bounds()
    assert bounds[5] == pytest.approx(10.0)

    # editing the depth keeps the camera where it is
    window.edit_feature(window.feature_tree.selected_feature_id())
    panel.set_field("depth", "20")
    assert panel.apply()
    panel.cancel()  # while the form is open the model is shown as it was before the feature
    _pump(qapp)
    assert window.viewport.scene.model_bounds()[5] == pytest.approx(20.0)
    assert _camera_state(window) == first_camera

    window.undo_action.trigger()
    _pump(qapp)
    assert window.viewport.scene.model_bounds()[5] == pytest.approx(10.0)


def test_extrude_cut_action_prefills_cut_mode(window):
    sketch_id = add_sketch(window.controller)
    window.feature_tree.select_feature(sketch_id)
    window.extrude_cut_action.trigger()
    assert window.property_panel.field_widget("mode").currentData() == "cut"


def test_double_click_opens_property_panel(window):
    sketch_id = add_sketch(window.controller)
    extrude_id = add_extrude(window.controller, sketch_id)
    window.feature_tree.edit_requested.emit(extrude_id)
    assert window.property_panel.mode == "edit"
    assert window.property_panel.feature_id == extrude_id
    assert window.left_pane.current_page() is window.property_panel and window.left_pane.property_manager_open
    assert window.flyout.isVisible() and window.flyout.tree is window.feature_tree  # the tree moved to the fly-out


def test_rebuild_error_shown_in_status_bar_then_cleared(window):
    controller = window.controller
    sketch_id = add_sketch(controller)
    add_extrude(controller, sketch_id)
    controller.execute("feature_delete", {"part_id": controller.part_id, "feature_id": sketch_id})
    assert "重建錯誤" in window.statusBar().currentMessage()
    assert window.viewport.scene.actor_count() == 0
    window.undo_action.trigger()
    assert window.statusBar().currentMessage() == "就緒"
    assert window.viewport.scene.actor_count() > 0


def test_new_document_clears_viewport_and_history(window, qapp, monkeypatch):
    controller = window.controller
    add_extrude(controller, add_sketch(controller))
    assert window.viewport.scene.actor_count() > 0
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    window.new_action.trigger()
    assert window.viewport.scene.actor_count() == 0
    assert not window.undo_action.isEnabled()
    assert window.windowTitle() == "ShinCAD - 未命名"
    assert window.property_panel.mode == "idle"


def test_close_with_unsaved_changes_asks_and_can_be_cancelled(window, qapp, monkeypatch):
    add_sketch(window.controller)
    answers = []

    def ask(parent, name):
        answers.append(name)
        return file_ui.CANCEL

    monkeypatch.setattr(file_ui, "_ask_save", ask)
    assert window.close() is False
    assert window.isVisible()
    assert answers == ["未命名"]
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    assert window.close() is True


def test_close_clean_document_does_not_ask(window, monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda *a: pytest.fail("must not ask"))
    assert window.close() is True


def test_save_and_open_through_menu_actions(window, qapp, tmp_path, monkeypatch):
    controller = window.controller
    add_extrude(controller, add_sketch(controller))
    target = tmp_path / "p.shcad"
    monkeypatch.setattr(file_ui, "_pick_save_path", lambda parent, suggested: str(target))
    window.save_action.trigger()
    assert target.is_file()
    assert window.windowTitle() == "ShinCAD - p"
    window.new_action.trigger()  # clean now, so no prompt
    assert window.viewport.scene.actor_count() == 0
    monkeypatch.setattr(file_ui, "_pick_open_path", lambda parent: str(target))
    window.open_action.trigger()
    _pump(qapp)
    assert window.windowTitle() == "ShinCAD - p"
    assert window.viewport.scene.actor_count() > 0
    assert [f.type for f in window.controller.part.features] == ["sketch", "extrude"]
