"""Wave Z in the real main window: the 組態管理員 tab, 壓縮／恢復壓縮 per configuration, the 此組態／所有組態 question on a
dimension edit and the 設計表格 dialog.

The window runs on the secondary screen without stealing focus (see conftest).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.design_table_dialog import DesignTableDialog  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from test_sketch_editor import _pump  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


@pytest.fixture
def rig(window, qapp):
    """The window with a 40 x 30 sketch extruded 10 mm; returns (window, manager, ids)."""
    sketch_id = add_sketch(window.controller, "top")
    extrude_id = add_extrude(window.controller, sketch_id, 10)
    window.controller.execute("param_set", {"part_id": window.controller.part_id, "name": "w", "value": 7})
    _pump(qapp, 4)
    return window, window.config_tools.manager, {"sketch": sketch_id, "extrude": extrude_id}


def volume(window) -> float:
    return measure_volume(window.controller.part.shape).value


def depth_of(window, extrude_id) -> float:
    return window.controller.part.find(extrude_id).params["depth"]


# -- the tab -----------------------------------------------------------------------------------------------


def test_the_configuration_manager_is_the_third_tab_and_lists_the_default(rig):
    window, manager, _ = rig
    tabs = window.left_pane.tabs
    assert [tabs.tabText(i) for i in range(4)] == ["特徵管理員", "屬性管理員", "組態管理員", "參數"]
    assert manager.names() == ["預設"] and manager.labels() == ["預設（使用中）"]
    assert not manager.delete_button.isEnabled() and not manager.activate_button.isEnabled()
    assert "預設" in manager.header.text()


def test_add_switch_rename_delete_through_the_manager(rig):
    window, manager, ids = rig
    controller = window.controller
    assert manager.act_add("薄版")  # a copy of the active one, then active
    assert manager.names() == ["預設", "薄版"] and manager.labels()[1] == "薄版（使用中）"
    assert controller.part.configs.active == "薄版"
    assert controller.execute("feature_edit", {"part_id": controller.part_id, "feature_id": ids["extrude"], "params": {"depth": 4}}).ok
    assert manager.tree.topLevelItem(1).text(2) == "1"  # one override
    big = volume(window)
    manager.select("預設")
    assert manager.activate_button.isEnabled()
    manager._double_clicked(manager.tree.topLevelItem(0), 0)  # double-click on the name switches
    assert controller.part.configs.active == "預設" and depth_of(window, ids["extrude"]) == 10
    assert volume(window) > big
    manager.select("薄版")
    assert manager.delete_button.isEnabled()
    manager.ask_name = lambda parent, title, prompt, current: "厚版"
    assert manager.act_rename()
    assert manager.names() == ["預設", "厚版"]
    manager.confirm_delete = lambda parent, name: False
    assert not manager.act_delete("厚版") and manager.names() == ["預設", "厚版"]
    manager.confirm_delete = lambda parent, name: True
    assert manager.act_delete("厚版") and manager.names() == ["預設"]
    assert controller.undo() and manager.names() == ["預設", "厚版"]  # undo brings it back and the list follows


def test_the_description_column_is_editable_and_goes_to_the_part(rig):
    window, manager, _ = rig
    manager.act_add("B")
    item = manager.tree.topLevelItem(1)
    item.setText(1, "給 BOM 的說明")
    assert window.controller.part.description == "給 BOM 的說明"
    assert manager.tree.topLevelItem(1).text(1) == "給 BOM 的說明"


def test_the_part_item_shows_the_active_configuration_once_there_are_several(rig):
    window, manager, _ = rig
    tree = window.feature_tree
    assert "<" not in tree.labels()[0]
    manager.act_add("B")
    assert tree.labels()[0].endswith("<B>")


# -- suppression ----------------------------------------------------------------------------------------------


def test_compress_and_restore_apply_to_the_active_configuration(rig):
    window, manager, ids = rig
    tree = window.feature_tree
    manager.act_add("無凸台")

    assert tree.act_set_suppressed(ids["extrude"], True)
    assert "已壓縮" in tree.item_for_feature(ids["extrude"]).text(0)
    assert window.controller.part.shape is None
    manager.act_activate("預設")
    assert "已壓縮" not in tree.item_for_feature(ids["extrude"]).text(0) and window.controller.part.shape is not None
    manager.act_activate("無凸台")
    assert "已壓縮" in tree.item_for_feature(ids["extrude"]).text(0)


# -- the 此組態／所有組態 question --------------------------------------------------------------------------------


def _edit_depth(window, extrude_id, value):
    overlay = window.dimension_overlay
    overlay.show_for(extrude_id)
    item = next(label.item for label in overlay.labels if label.item.key == "param:depth")
    overlay.ask_value = lambda it, pos: value
    return overlay.edit(item)


def test_editing_a_dimension_asks_this_or_all_when_there_are_several_configurations(rig):
    window, manager, ids = rig
    overlay = window.dimension_overlay
    asked = []
    overlay.ask_scope = lambda: (asked.append(1), "this")[1]
    assert _edit_depth(window, ids["extrude"], 12)  # one configuration: no question
    assert asked == [] and depth_of(window, ids["extrude"]) == 12
    manager.act_add("B")
    assert _edit_depth(window, ids["extrude"], 25)
    assert asked == [1] and depth_of(window, ids["extrude"]) == 25
    manager.act_activate("預設")
    assert depth_of(window, ids["extrude"]) == 12  # only B changed
    manager.act_activate("B")
    overlay.ask_scope = lambda: "all"
    assert _edit_depth(window, ids["extrude"], 30)
    manager.act_activate("預設")
    assert depth_of(window, ids["extrude"]) == 30  # all configurations
    overlay.ask_scope = lambda: None  # cancelled
    assert not _edit_depth(window, ids["extrude"], 99) and depth_of(window, ids["extrude"]) == 30


def test_scope_this_in_the_default_configuration_keeps_the_others(rig):
    window, manager, ids = rig
    manager.act_add("B")
    manager.act_activate("預設")
    window.dimension_overlay.ask_scope = lambda: "this"
    assert _edit_depth(window, ids["extrude"], 15)
    manager.act_activate("B")
    assert depth_of(window, ids["extrude"]) == 10


# -- design table ------------------------------------------------------------------------------------------------


def test_the_design_table_dialog_edits_all_configurations_at_once(rig, qapp):
    window, manager, ids = rig
    controller = window.controller
    dialog = DesignTableDialog(controller, window)
    try:
        assert dialog.columns[0] == "w" and "$說明" in dialog.columns
        assert dialog.config_names() == ["預設"]
        dialog.pick_columns = lambda parent, available, chosen: ["w", "depth@" + controller.part.find(ids["extrude"]).name, "$說明"]
        assert dialog.choose_columns()
        row = dialog.add_row("高")
        assert dialog.config_names() == ["預設", "高"]
        assert [dialog.table.item(row, c).text() for c in range(3)] == ["7", "10", ""]  # starts like the default
        dialog.set_cell(row, 1, "40")
        dialog.set_cell(row, 2, "高版")
        assert dialog.apply(), dialog.error_label.text()
        part = controller.part
        assert part.configs.names() == ["預設", "高"]
        manager.act_activate("高")
        assert depth_of(window, ids["extrude"]) == 40 and part.params.raw("w") == 7 and controller.part.description == "高版"
        # the cell nobody touched keeps following the default: change w in the default and apply
        manager.act_activate("預設")
        dialog.load()
        base = dialog.config_names().index("預設")
        dialog.set_cell(base, 0, "9")
        assert dialog.apply(), dialog.error_label.text()
        manager.act_activate("高")
        assert controller.part.params.raw("w") == 9 and depth_of(window, ids["extrude"]) == 40
        # a bad value is refused as a whole
        dialog.set_cell(0, 0, "(((")
        assert not dialog.apply() and dialog.error_label.text()
        assert controller.part.params.raw("w") == 9
    finally:
        dialog.close()
        dialog.deleteLater()


def test_the_design_table_dialog_deletes_rows_and_round_trips_csv(rig, tmp_path):
    window, manager, ids = rig
    controller = window.controller
    for name in ("A", "B"):
        controller.execute("config_add", {"part_id": controller.part_id, "name": name})
    dialog = DesignTableDialog(controller, window)
    try:
        dialog.table.setCurrentCell(2, 0)
        assert dialog.delete_selected_row()
        dialog.table.setCurrentCell(0, 0)
        assert not dialog.delete_selected_row()  # the default stays
        assert dialog.apply() and controller.part.configs.names() == ["預設", "A"]
        path = tmp_path / "table.csv"
        assert dialog.export_csv(str(path))
        text = path.read_text(encoding="utf-8-sig")
        assert text.splitlines()[0].startswith("設計表格,") and "\nA," in text
        dialog.set_cell(1, 0, "3")
        assert dialog.import_csv(str(path))  # back to the exported values
        assert dialog.table_rows()[1][1][0] == "7"
        csv_new = "設計表格,w\n預設,7\n新的,2\n"
        path.write_text(csv_new, encoding="utf-8-sig")
        assert dialog.import_csv(str(path)) and dialog.config_names() == ["預設", "新的"]
        assert dialog.apply()
        assert controller.part.configs.names() == ["預設", "A", "新的"]  # importing never deletes
        bad = tmp_path / "bad.csv"
        bad.write_text("設計表格,不存在\n預設,1\n", encoding="utf-8-sig")
        assert not dialog.import_csv(str(bad)) and "不存在" in dialog.error_label.text()
    finally:
        dialog.close()
        dialog.deleteLater()


def test_the_insert_menu_opens_the_design_table(rig):
    window, manager, _ = rig
    opened = []
    window.config_tools.run_dialog = lambda dialog: opened.append(dialog.columns)
    assert window.config_tools.design_table_action.isEnabled()
    window.config_tools.design_table_action.trigger()
    assert opened and "w" in opened[0]
    manager.design_table_requested()
    assert len(opened) == 2
