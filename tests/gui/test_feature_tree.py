"""FeatureTree contents, selection and context-menu commands (no viewport)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import feature_tree as ft  # noqa: E402
from shincad.gui.document_controller import DocumentController  # noqa: E402
from shincad.gui.feature_tree import FeatureTree  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def setup(qapp):
    controller = DocumentController()
    tree = FeatureTree(controller)
    sketch_id = add_sketch(controller, name="底板草圖")
    extrude_id = add_extrude(controller, sketch_id)
    return controller, tree, sketch_id, extrude_id


def _menu_actions(tree, feature_id):
    menu = tree.build_context_menu(tree.item_for_feature(feature_id))
    return {action.text(): action for action in menu.actions() if action.text()}


def test_empty_document_tree_shows_part_and_datums(qapp):
    tree = FeatureTree(DocumentController())
    assert tree.labels() == ["零件1", "原點", "上視基準面", "前視基準面", "右視基準面", "材質 <未指定>"]
    tree.setCurrentItem(tree.topLevelItem(0).child(1))
    assert tree.selected_plane() == "top"
    tree.setCurrentItem(tree.topLevelItem(0).child(2))
    assert tree.selected_plane() == "front"
    tree.setCurrentItem(tree.topLevelItem(0).child(3))
    assert tree.selected_plane() == "right"
    tree.setCurrentItem(tree.topLevelItem(0).child(0))
    assert tree.selected_plane() is None and tree.selected_feature_id() is None


def test_features_listed_with_type_labels(setup):
    _, tree, sketch_id, extrude_id = setup
    labels = tree.labels()
    assert labels[6:] == ["底板草圖（草圖）", "伸長填料1（伸長填料）"]  # the engine names features with SolidWorks terms
    assert tree.item_for_feature(sketch_id) is not None


def test_selection_survives_refresh_and_emits_when_it_disappears(setup):
    controller, tree, sketch_id, extrude_id = setup
    assert tree.select_feature(extrude_id)
    controller.execute("feature_edit", {"part_id": controller.part_id, "feature_id": extrude_id, "params": {"depth": 3}})
    assert tree.selected_feature_id() == extrude_id
    seen = []
    tree.selection_changed.connect(lambda: seen.append(tree.selected_feature_id()))
    controller.execute("feature_delete", {"part_id": controller.part_id, "feature_id": extrude_id})
    assert seen == [None]


def test_failed_feature_has_error_icon_and_tooltip(setup):
    controller, tree, sketch_id, extrude_id = setup
    controller.execute("feature_delete", {"part_id": controller.part_id, "feature_id": sketch_id})
    item = tree.item_for_feature(extrude_id)
    assert not item.icon(0).isNull()
    assert "重建失敗" in item.toolTip(0)


def test_suppress_toggle_greys_the_feature_and_undo_restores(setup):
    controller, tree, sketch_id, extrude_id = setup
    actions = _menu_actions(tree, extrude_id)
    assert "壓縮" in actions
    actions["壓縮"].trigger()
    item = tree.item_for_feature(extrude_id)
    assert "已壓縮" in item.text(0)
    assert item.foreground(0).color().red() == 140
    assert controller.part.shape is None
    assert "恢復壓縮" in _menu_actions(tree, extrude_id)
    _menu_actions(tree, extrude_id)["恢復壓縮"].trigger()
    assert controller.part.shape is not None
    controller.undo()
    assert "已壓縮" in tree.item_for_feature(extrude_id).text(0)


def test_move_up_down_enabled_state_and_effect(setup):
    controller, tree, sketch_id, extrude_id = setup
    actions = _menu_actions(tree, sketch_id)
    assert not actions["上移"].isEnabled() and actions["下移"].isEnabled()
    actions = _menu_actions(tree, extrude_id)
    assert actions["上移"].isEnabled() and not actions["下移"].isEnabled()
    actions["上移"].trigger()
    assert [f.id for f in controller.part.features] == [extrude_id, sketch_id]
    assert controller.session.undo_label == "移動特徵"


def test_rollback_to_here_and_to_end(setup):
    controller, tree, sketch_id, extrude_id = setup
    assert not _menu_actions(tree, sketch_id)["回溯到最後"].isEnabled()
    _menu_actions(tree, sketch_id)["回溯到此"].trigger()
    assert controller.part.rollback == 1
    assert ft.ROLLBACK_TEXT in tree.labels()
    marker_pos = tree.labels().index(ft.ROLLBACK_TEXT)
    assert marker_pos == tree.labels().index("底板草圖（草圖）") + 1
    assert controller.part.shape is None  # the extrude is rolled back
    assert tree.item_for_feature(extrude_id).foreground(0).color().red() == 140
    marker = tree.topLevelItem(0).child(marker_pos - 1)
    menu = tree.build_context_menu(marker)
    [action] = [a for a in menu.actions() if a.text() == "回溯到最後"]
    action.trigger()
    assert controller.part.rollback is None
    assert ft.ROLLBACK_TEXT not in tree.labels()
    assert controller.part.shape is not None


def test_rename_via_dialog(setup, monkeypatch):
    controller, tree, sketch_id, extrude_id = setup
    monkeypatch.setattr(ft, "_ask_name", lambda parent, current: "我的拉伸")
    _menu_actions(tree, extrude_id)["重新命名"].trigger()
    assert controller.part.find(extrude_id).name == "我的拉伸"
    assert controller.session.undo_label == "編輯特徵"
    monkeypatch.setattr(ft, "_ask_name", lambda parent, current: None)
    _menu_actions(tree, extrude_id)["重新命名"].trigger()
    assert controller.part.find(extrude_id).name == "我的拉伸"


def test_edit_actions_request_editing_and_double_click_shows_the_dimensions(setup):
    controller, tree, sketch_id, extrude_id = setup
    requested, sketch_requested, dimensions = [], [], []
    tree.edit_requested.connect(requested.append)
    tree.edit_sketch_requested.connect(sketch_requested.append)
    tree.dimensions_requested.connect(dimensions.append)
    _menu_actions(tree, extrude_id)["編輯特徵"].trigger()
    assert requested == [extrude_id]
    # SolidWorks: double-click shows the dimensions of a feature or sketch, it does not open the editor
    tree.itemDoubleClicked.emit(tree.item_for_feature(extrude_id), 0)
    tree.itemDoubleClicked.emit(tree.topLevelItem(0).child(0), 0)  # datum: ignored
    tree.itemDoubleClicked.emit(tree.item_for_feature(sketch_id), 0)
    assert dimensions == [extrude_id, sketch_id]
    assert requested == [extrude_id] and sketch_requested == []
    # a sketch is edited with 編輯草圖 (right-click), a feature with 編輯特徵
    _menu_actions(tree, sketch_id)["編輯草圖"].trigger()
    assert sketch_requested == [sketch_id]
    assert "編輯草圖" not in _menu_actions(tree, extrude_id) and "編輯特徵" not in _menu_actions(tree, sketch_id)
    assert not _menu_actions(tree, sketch_id)["編輯草圖"].icon().isNull()
    assert not _menu_actions(tree, extrude_id)["編輯特徵"].icon().isNull()


def test_extrude_type_label_follows_the_mode(setup):
    controller, tree, sketch_id, _ = setup
    assert ft.type_label("extrude", {"mode": "cut"}) == "伸長除料"
    assert ft.type_label("extrude", {}) == "伸長填料"
    assert ft.type_label("sketch") == "草圖"
    cut = add_extrude(controller, sketch_id, depth=1, mode="cut")
    assert tree.item_for_feature(cut).text(0).endswith("（伸長除料）")


def test_delete_via_menu_and_delete_key(setup, qapp):
    controller, tree, sketch_id, extrude_id = setup
    _menu_actions(tree, extrude_id)["刪除"].trigger()
    assert [f.id for f in controller.part.features] == [sketch_id]
    tree.select_feature(sketch_id)
    tree.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
    assert controller.part.features == []
    assert controller.session.undo_label == "刪除特徵"
    controller.undo()
    assert len(controller.part.features) == 1


def test_context_menu_for_datum_items_only_offers_hide_and_show(setup):
    _, tree, *_ = setup
    actions = tree.build_context_menu(tree.topLevelItem(0).child(1)).actions()
    assert [a.text() for a in actions] == ["草圖", "隱藏"]  # Wave BA: a plane also starts a sketch
    origin = tree.build_context_menu(tree.topLevelItem(0).child(0)).actions()
    assert [a.text() for a in origin] == ["隱藏"]
