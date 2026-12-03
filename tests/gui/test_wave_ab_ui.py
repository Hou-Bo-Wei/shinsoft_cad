"""Wave AB in the real app: 圓角／倒角 type switch, then the body / direct-edit features."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication, QToolButton  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_edges  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402

A, B, H = 40.0, 30.0, 10.0  # gui_doc_helpers block: 40 x 30, extruded 10


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 6) -> None:
    for _ in range(n):
        qapp.processEvents()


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
def block(window, qapp):
    sketch_id = add_sketch(window.controller)
    window.extrude_id = add_extrude(window.controller, sketch_id, H)
    _pump(qapp)
    return window


def _volume(window) -> float:
    return measure_volume(window.controller.part.shape).value


def _top_edges(window) -> list[int]:
    return [e.index for e in list_edges(window.controller.part.shape) if abs(e.center[2] - H) < 1e-6]


def _last(window):
    return window.controller.part.features[-1]


# ---------------------------------------------------------------------------------------------------
# 圓角 / 倒角 type switch
# ---------------------------------------------------------------------------------------------------


def test_fillet_split_button_offers_both_with_icons_and_a_visible_arrow(block):
    manager = block.command_manager
    button = manager.button_for(block.fillet_action)
    assert isinstance(button, QToolButton)
    assert button.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
    group = manager.group_of(block.chamfer_action)
    assert group is not None and group.actions == (block.fillet_action, block.chamfer_action)
    menu = button.menu()
    assert [a.text() for a in menu.actions()] == ["圓角", "倒角"]
    assert all(not a.icon().isNull() for a in menu.actions())
    texts = {a.text() for menu_ in block.menuBar().actions() if menu_.menu() for a in menu_.menu().actions()}
    assert {"圓角", "倒角"} <= texts


def test_new_fillet_form_has_the_type_switch_on_top(block):
    block.selection.set([Pick("edge", i) for i in _top_edges(block)])
    assert block.insert_fillet()
    panel = block.property_panel
    assert panel.field_keys()[0] == "__kind__"
    combo = panel.field_widget("__kind__")
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "固定大小圓角", "可變大小圓角", "面圓角", "完整圓角", "倒角",
    ]
    assert all(not combo.itemIcon(i).isNull() for i in range(combo.count()))
    assert not panel.field_widget("fillet_type").isVisibleTo(panel)  # the combo on top replaces the plain 圓角種類 row
    assert panel.current_kind() == "fillet:constant"
    # another fillet kind keeps the form and swaps the fields
    assert panel.choose_kind("fillet:variable")
    assert "radii" in panel.visible_field_keys() and "radius" not in panel.visible_field_keys()
    assert panel.field_widget("fillet_type").currentData() == "variable"
    assert panel.choose_kind("fillet:constant")
    assert "radius" in panel.visible_field_keys()


def test_new_fillet_switched_to_chamfer_keeps_picks_and_size(block, qapp):
    block.selection.set([Pick("edge", i) for i in _top_edges(block)])
    assert block.insert_fillet()
    panel = block.property_panel
    panel.set_field("radius", 2)
    assert panel.choose_kind("chamfer")
    _pump(qapp)
    assert panel.field_keys()[0] == "__kind__" and panel.current_kind() == "chamfer"
    assert len(panel.reference_box("edges").refs()) == 4
    assert panel._fields["distance"].read() == 2
    assert panel.title_label.text() == "新增特徵：倒角"
    assert panel.apply()
    feature = _last(block)
    assert feature.type == "chamfer" and feature.name == "倒角1"
    perimeter = 2 * (A + B)
    assert _volume(block) == pytest.approx(A * B * H - 0.5 * 2 * 2 * perimeter, rel=1e-3)


def test_edit_fillet_switch_to_chamfer_and_back_is_one_undo_step(block, qapp):
    block.selection.set([Pick("edge", i) for i in _top_edges(block)])
    assert block.insert_fillet()
    panel = block.property_panel
    panel.set_field("radius", 2)
    assert panel.apply()
    fillet = _last(block)
    fillet_volume = _volume(block)
    steps_before = len(block.controller.session.history())

    assert panel.edit_feature(fillet.id)
    assert panel.current_kind() == "fillet:constant"
    assert panel.choose_kind("chamfer")
    _pump(qapp)
    assert panel.field_keys()[0] == "__kind__" and panel.mode == "edit"
    assert panel.apply()
    feature = _last(block)
    assert feature.id == fillet.id and feature.type == "chamfer" and feature.name == "倒角1"
    assert block.controller.part.statuses[feature.id].state == "ok"
    assert _volume(block) == pytest.approx(A * B * H - 0.5 * 2 * 2 * 2 * (A + B), rel=1e-3)
    assert block.feature_tree.item_for_feature(feature.id).text(0).startswith("倒角1")
    assert len(block.controller.session.history()) == steps_before + 1
    # the form reopened for the chamfer offers the fillet kinds again
    assert panel.current_kind() == "chamfer"
    assert panel.choose_kind("fillet:constant")
    _pump(qapp)
    assert panel.apply()
    assert _last(block).type == "fillet" and _last(block).name == "圓角1"
    assert _volume(block) == pytest.approx(fillet_volume, rel=1e-6)
    # one undo goes back to the chamfer, a second to the first fillet
    assert block.controller.undo()
    assert _last(block).type == "chamfer"
    assert block.controller.undo()
    assert _last(block).type == "fillet" and _volume(block) == pytest.approx(fillet_volume, rel=1e-6)


def test_switch_preview_uses_the_new_type(block, qapp):
    block.selection.set([Pick("edge", i) for i in _top_edges(block)])
    assert block.insert_fillet()
    panel = block.property_panel
    panel.set_field("radius", 2)
    assert panel.apply()
    assert panel.edit_feature(_last(block).id)
    assert panel.choose_kind("chamfer")
    _pump(qapp)
    previews = []
    panel.preview_changed.connect(previews.append)
    panel.refresh_preview()
    assert previews and previews[-1] is not None
    assert measure_volume(previews[-1]).value == pytest.approx(A * B * H - 0.5 * 2 * 2 * 2 * (A + B), rel=1e-3)
    assert block.controller.part.features[-1].type == "fillet"  # the document is untouched


# ---------------------------------------------------------------------------------------------------
# bodies, direct editing, imported files
# ---------------------------------------------------------------------------------------------------

import cadquery as cq  # noqa: E402

from shincad.kernel import bodies as bd  # noqa: E402
from shincad.kernel.export import export_step  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402


def _second_body(window, qapp, merge=False):
    """A 20 x 14 x 20 block at x 25..45, y 8..22 next to the 40 x 30 x 10 block (they overlap)."""
    c = window.controller
    sketch = Sketch(SketchPlane(origin=(0, 0, 0), x_dir=(1, 0, 0), y_dir=(0, 1, 0)))
    sketch.add_rectangle(25, 8, 45, 22)
    sid = c.execute("feature_add", {"part_id": c.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}).data["feature_id"]
    window.feature_tree.select_feature(sid)
    _pump(qapp)
    assert window.insert_extrude("add")
    panel = window.property_panel
    panel.set_field("depth", 20)
    panel.set_field("merge", merge)
    assert panel.apply()
    _pump(qapp)


@pytest.fixture
def two_bodies(block, qapp):
    _second_body(block, qapp)
    assert len(block.controller.part.shape.Solids()) == 2
    return block


def test_extrude_form_has_a_merge_result_checkbox(block, qapp):
    sketch = Sketch(SketchPlane(origin=(0, 0, 0), x_dir=(1, 0, 0), y_dir=(0, 1, 0)))
    sketch.add_rectangle(25, 8, 45, 22)
    c = block.controller
    sid = c.execute("feature_add", {"part_id": c.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}).data["feature_id"]
    block.feature_tree.select_feature(sid)
    assert block.insert_extrude("add")
    panel = block.property_panel
    assert "merge" in panel.visible_field_keys() and "scope" not in panel.visible_field_keys()
    assert panel._form.labelForField(panel.field_widget("merge")).text() == "合併結果"
    assert panel.field_widget("merge").isChecked()  # SolidWorks checks it by default
    panel.set_field("mode", "cut")
    assert "scope" in panel.visible_field_keys() and "merge" not in panel.visible_field_keys()
    panel.set_field("scope", "selected")
    assert "scope_bodies" in panel.visible_field_keys()
    panel.cancel()


def test_unchecked_merge_makes_a_second_body_and_the_folder_lists_it(two_bodies, qapp):
    window = two_bodies
    labels = window.feature_tree.labels()
    folder = next(l for l in labels if l.startswith("實體(2)"))
    assert labels.index(folder) < labels.index("草圖1（草圖）")  # the folder sits above the feature list
    item = window.feature_tree.item_for_key(("body", "1"))
    assert item is not None and item.text(0).startswith("本體2")
    window.feature_tree.setCurrentItem(item)
    _pump(qapp)
    assert [p.kind for p in window.selection.items()] == [("body")]
    assert window.selection.items()[0].index == 1
    geometry = window.viewport_sync.picker.scene.geometry(window.selection.items()[0]) if hasattr(window.viewport_sync, "picker") else None
    if geometry is not None:
        assert geometry.triangles is not None and len(geometry.triangles) > 0


def test_single_body_parts_show_no_folder(block):
    assert not any(label.startswith("實體") for label in block.feature_tree.labels())


def test_combine_form_takes_bodies_from_the_tree_and_faces_from_the_view(two_bodies, qapp):
    window = two_bodies
    shape = window.controller.part.shape
    window.selection.set([Pick("body", 0)])
    assert window.bodies.insert_combine()
    panel = window.property_panel
    assert panel.title_label.text() == "新增特徵：組合"
    assert "main" not in panel.visible_field_keys()
    box = panel.reference_box("bodies")
    assert len(box.refs()) == 1 and box.active
    # a face of the second block, picked in the 3D view, stands for that body
    second_face = next(f.index for f in list_faces(shape) if f.center[0] > 44)
    window.selection.set([Pick("face", second_face)])
    assert len(box.refs()) == 2
    panel.set_field("mode", "subtract")
    assert "main" in panel.visible_field_keys() and "keep_tools" in panel.visible_field_keys()
    panel.reference_box("main").accept([bd.body_reference(shape, 0)])
    assert panel.apply()
    feature = _last(window)
    assert feature.type == "combine" and feature.name == "組合1"
    assert len(window.controller.part.shape.Solids()) == 1
    assert _volume(window) == pytest.approx(12000 - 15 * 14 * 10, rel=1e-6)
    assert window.controller.undo() and len(window.controller.part.shape.Solids()) == 2


def test_split_form_with_a_plane_and_delete_body_from_the_tree_menu(two_bodies, qapp):
    window = two_bodies
    c = window.controller
    plane = c.execute("feature_add", {"part_id": c.part_id, "type": "ref_plane", "params": {
        "mode": "offset", "base": {"kind": "datum", "name": "right"}, "offset": 15}}).data["feature_id"]
    window.selection.clear()
    assert window.bodies.insert_split()
    panel = window.property_panel
    panel.reference_box("plane").accept([{"kind": "plane_feature", "feature": plane}])
    panel.reference_box("bodies").accept([bd.body_reference(c.part.shape, 0)])
    assert panel.apply()
    assert len(c.part.shape.Solids()) == 3 and _last(window).name == "分割1"
    # the 實體 folder now lists three bodies; the context menu deletes one
    _pump(qapp)
    assert any(label.startswith("實體(3)") for label in window.feature_tree.labels())
    item = window.feature_tree.item_for_key(("body", "0"))
    menu = window.feature_tree.build_context_menu(item)
    assert [a.text() for a in menu.actions()] == ["刪除本體", "保留本體（刪除其他本體）"]
    assert window.feature_tree.act_delete_body(0, keep=False)
    assert len(c.part.shape.Solids()) == 2 and _last(window).type == "delete_body"
    assert window.controller.undo()


def test_move_body_form_translates_and_copies(two_bodies, qapp):
    window = two_bodies
    c = window.controller
    window.selection.set([Pick("body", 1)])
    assert window.bodies.insert_move_body()
    panel = window.property_panel
    assert "count" not in panel.visible_field_keys()
    panel.set_field("translate", [100, 0, 0])
    panel.set_field("copy", True)
    assert "count" in panel.visible_field_keys()
    panel.set_field("count", 2)
    assert panel.apply()
    assert len(c.part.shape.Solids()) == 4
    assert sorted(round(b.center[0]) for b in bd.list_bodies(c.part.shape))[-1] == 235
    assert _last(window).type == "move_body"


def test_direct_editing_forms_on_a_block(block, qapp):
    window = block
    c = window.controller
    top = next(f.index for f in list_faces(c.part.shape) if f.normal and f.normal[2] > 0.9)
    window.selection.set([Pick("face", top)])
    assert window.bodies.insert_offset_face()
    panel = window.property_panel
    assert panel.title_label.text() == "新增特徵：偏移面" and len(panel.reference_box("faces").refs()) == 1
    panel.set_field("distance", 5)
    assert panel.apply()
    assert _volume(window) == pytest.approx(A * B * (H + 5), rel=1e-9) and _last(window).name == "偏移面1"
    # 移動面 along the normal is the same offset; sliding inside the plane is refused with a clear message
    top = next(f.index for f in list_faces(c.part.shape) if f.normal and f.normal[2] > 0.9)
    window.selection.set([Pick("face", top)])
    assert window.bodies.insert_move_face()
    panel.set_field("translate", [5, 0, 0])
    assert not panel.apply() and "自己的平面內滑動" in panel.error_label.text()
    panel.set_field("translate", [0, 0, -9])
    assert panel.apply() and _volume(window) == pytest.approx(A * B * 6, rel=1e-9)
    panel.clear()


def test_delete_face_form_removes_a_fillet(block, qapp):
    window = block
    c = window.controller
    window.selection.set([Pick("edge", i) for i in _top_edges(window)])
    assert window.insert_fillet()
    window.property_panel.set_field("radius", 2)
    assert window.property_panel.apply()
    assert _volume(window) < A * B * H
    cylinders = [f.index for f in list_faces(c.part.shape) if f.surface_type == "cylinder"]
    window.selection.set([Pick("face", i) for i in cylinders])
    assert window.bodies.insert_delete_face()
    panel = window.property_panel
    assert len(panel.reference_box("faces").refs()) == len(cylinders)
    assert panel.apply()
    assert _volume(window) == pytest.approx(A * B * H, rel=1e-9)
    assert _last(window).name == "刪除面1"


def test_buttons_follow_the_document_and_the_direct_edit_tab(window, qapp):
    manager = window.command_manager
    assert "直接編輯" in manager.tab_names()
    assert [a.text() for a in manager.actions_in("直接編輯")] == ["移動面", "偏移面", "刪除面", "輸入檔案…", "取代面", "裝飾螺紋", "螺紋"]
    feature_tab = [a.text() for a in manager.actions_in("特徵")]
    for text in ("組合", "分割", "移動/複製本體", "刪除/保留本體"):
        assert text in feature_tab
    assert not window.bodies.combine_action.isEnabled() and not window.bodies.move_face_action.isEnabled()
    assert window.bodies.import_action.isEnabled()
    sid = add_sketch(window.controller)
    add_extrude(window.controller, sid, H)
    _pump(qapp)
    assert all(a.isEnabled() for a in window.bodies.actions())
    texts = {a.text() for m in window.menuBar().actions() if m.menu() for a in m.menu().actions()}
    assert {"本體", "直接編輯", "輸入檔案…"} <= texts


def _bracket_step(tmp_path):
    plate = cq.Workplane().box(60, 40, 8, centered=False).faces(">Z").workplane(centerOption="CenterOfBoundBox").center(-12, 0).hole(12).val()
    path = tmp_path / "bracket.step"
    export_step(plate, path)
    return path, measure_volume(plate).value


def test_open_step_makes_an_imported_body_and_saves_and_reopens(window, qapp, tmp_path, monkeypatch):
    path, volume = _bracket_step(tmp_path)
    monkeypatch.setattr(file_ui, "_pick_open_path", lambda parent: str(path))
    assert window.file_ui.open_any()
    _pump(qapp)
    c = window.controller
    assert [f.name for f in c.part.features] == ["輸入1"]
    assert _volume(window) == pytest.approx(volume, rel=1e-6)
    assert window.feature_tree.item_for_feature(c.part.features[0].id).text(0) == "輸入1（輸入）"
    # direct editing on it: delete the hole
    wall = [f.index for f in list_faces(c.part.shape) if f.surface_type == "cylinder"]
    window.selection.set([Pick("face", i) for i in wall])
    assert window.bodies.insert_delete_face()
    assert window.property_panel.apply()
    assert _volume(window) == pytest.approx(60 * 40 * 8, rel=1e-9)
    saved = tmp_path / "bracket.shcad"
    assert window.controller.save(saved) == saved
    window.controller.open(saved)
    _pump(qapp)
    assert [f.type for f in window.controller.part.features] == ["imported_body", "delete_face"]
    assert _volume(window) == pytest.approx(60 * 40 * 8, rel=1e-9)


def test_insert_file_adds_another_body_and_a_bad_file_reports_an_error(block, qapp, tmp_path, monkeypatch):
    window = block
    path, volume = _bracket_step(tmp_path)
    monkeypatch.setattr(file_ui, "_pick_insert_path", lambda parent: str(path))
    assert window.bodies.import_action.trigger() is None
    _pump(qapp)
    c = window.controller
    assert _last(window).name == "輸入1" and len(c.part.shape.Solids()) == 2
    shown = []
    monkeypatch.setattr(file_ui, "_show_error", lambda parent, title, message: shown.append((title, message)))
    bad = tmp_path / "bad.step"
    bad.write_text("not a step file")
    monkeypatch.setattr(file_ui, "_pick_insert_path", lambda parent: str(bad))
    assert not window.file_ui.insert_file()
    assert shown and shown[0][0] == "輸入失敗"
    assert len(c.part.features) == 3  # nothing was added by the failed import
