"""Wave AJ in the real app: the 成形工具 menu and forms of the sheet metal tab, 轉換為鈑金 / 展開 / 摺疊, and the 模具工具 tab."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.gui import file_ui, icons  # noqa: E402
from shincad.gui.feature_tree import feature_icon_name, type_label  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.mold_ui import MOLD_TAB  # noqa: E402

T, R, K = 1.5, 2.0, 0.4


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def main(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def _add(win, type_name, params):
    result = win.controller.execute("feature_add", {"part_id": win.controller.part_id, "type": type_name, "params": params})
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _sheet(main, qapp):
    _add(main, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K})
    _add(main, "base_flange", {"sketch": add_sketch(main.controller)})
    pump(qapp)


def test_new_icons_and_labels():
    names = ("forming_tool", "forming_louver", "forming_dimple", "forming_rib", "forming_extruded_hole", "forming_lance",
             "convert_sheet", "unfold", "fold", "flange_profile", "shrink", "parting_line", "shut_off", "parting_surface",
             "tooling_split")
    for name in names:
        assert name in icons.available_icons() and not icons.icon(name).isNull(), name
    assert feature_icon_name("forming_tool", {"tool": "louver"}) == "forming_louver"
    assert type_label("forming_tool", {}) == "成形工具" and type_label("shrink", {}) == "縮水率"
    assert type_label("tooling_split", {}) == "模具分割" and type_label("edge_flange_profile", {}) == "自訂輪廓凸緣"


def test_forming_menu_actions_open_the_form_for_their_tool(main, qapp):
    tools = main.sheetmetal
    assert set(tools.forming_actions) == {"louver", "dimple", "rib", "extruded_hole", "lance"}
    assert not any(a.isEnabled() for a in tools.forming_actions.values())
    _sheet(main, qapp)
    assert all(a.isEnabled() for a in tools.forming_actions.values())
    panel = main.property_panel
    for tool in ("louver", "dimple"):
        assert tools.forming_actions[tool].text() and tools.insert_forming(tool, {}) is True
        assert panel.mode == "new" and panel._type_name == "forming_tool"
        keys = set(panel.field_keys())
        assert {"face", "tool", "position", "rotation", "flip"} <= keys
        panel.cancel() if hasattr(panel, "cancel") else None
    assert tools.insert_forming("dimple", {"diameter": 8, "height": 2}) and "diameter" in panel.field_keys()


def test_forming_tool_added_through_the_controller_shows_in_the_tree(main, qapp):
    _sheet(main, qapp)
    part = main.controller.part
    from shincad.kernel.references import face_reference  # noqa: PLC0415
    from shincad.kernel.topology import list_faces  # noqa: PLC0415

    top = next(i for i in list_faces(part.shape) if i.surface_type == "plane" and i.normal[2] > 0.99)
    face = {"kind": "face", "selector": face_reference(part.shape, top.index)}
    _add(main, "forming_tool", {"face": face, "tool": "dimple", "position": [20, 15, T], "diameter": 8, "height": 2})
    pump(qapp)
    assert part.features[-1].name == "凸點1"
    assert main.sheetmetal.fold_action.isEnabled() is False


def test_convert_action_first_asks_for_the_sheet_metal_form_then_the_convert_form(main, qapp):
    sketch = add_sketch(main.controller)
    add_extrude(main.controller, sketch, 20)
    pump(qapp)
    tools = main.sheetmetal
    assert tools.convert_action.isEnabled()
    panel = main.property_panel
    assert tools.insert_convert() and panel._type_name == "sheet_metal"


def test_convert_form_fields_and_unfold_fold_actions(main, qapp):
    _sheet(main, qapp)
    tools = main.sheetmetal
    panel = main.property_panel
    assert tools.insert_convert() and panel._type_name == "convert_to_sheet_metal"
    assert {"fixed_face", "bend_edges", "rip_edges", "rip_gap"} <= set(panel.field_keys())
    assert tools.insert_unfold() and panel._type_name == "unfold"
    assert {"fixed_face", "bends"} <= set(panel.field_keys())
    assert tools.insert_fold() is False  # no unfold feature yet
    assert not tools.fold_action.isEnabled()


def test_profile_flange_needs_a_selected_sketch(main, qapp):
    _sheet(main, qapp)
    tools = main.sheetmetal
    assert not tools.profile_flange_action.isEnabled()
    assert tools.insert_profile_flange() is False


def test_mold_tab_exists_with_its_six_buttons(main, qapp):
    manager = main.command_manager
    assert MOLD_TAB == "模具工具" and MOLD_TAB in manager.tab_names()
    mold = main.mold
    assert [a.text() for a in mold.actions()] == ["縮水率", "拔模分析", "分模線", "關閉曲面", "分模面", "模具分割"]  # 拔模分析 since wave AR
    assert all(not a.icon().isNull() for a in mold.actions())
    assert not any(a.isEnabled() for a in mold.actions())  # no part yet


def test_mold_forms_open_with_their_fields(main, qapp):
    sketch = add_sketch(main.controller)
    add_extrude(main.controller, sketch, 20)
    pump(qapp)
    mold = main.mold
    panel = main.property_panel
    assert mold.shrink_action.isEnabled() and mold.parting_line_action.isEnabled() and mold.shut_off_action.isEnabled()
    assert not mold.parting_surface_action.isEnabled() and not mold.tooling_split_action.isEnabled()
    assert mold.insert_shrink() and panel._type_name == "shrink" and {"percent", "center"} <= set(panel.field_keys())
    assert mold.insert_parting_line() and panel._type_name == "parting_line"
    assert {"pull_direction", "neutral"} <= set(panel.field_keys())
    assert mold.insert_shut_off() and panel._type_name == "shut_off"
    line = _add(main, "parting_line", {"neutral": "negative"})
    pump(qapp)
    assert mold.parting_surface_action.isEnabled() and mold.tooling_split_action.isEnabled()
    assert mold.insert_parting_surface() and panel._type_name == "parting_surface"
    assert {"parting_line", "distance"} <= set(panel.field_keys())
    assert mold.insert_tooling_split() and panel._type_name == "tooling_split"
    assert {"parting_line", "sketch", "margin", "separation", "keep_part"} <= set(panel.field_keys())
    assert line
