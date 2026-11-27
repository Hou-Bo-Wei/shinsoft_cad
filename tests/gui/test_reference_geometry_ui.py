"""Reference geometry in the real app: 插入 → 參考幾何, selection boxes, sketching on a plane."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.property_panel import REFERENCE_FIELDS, ReferenceBox  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from test_sketch_editor import Mouse  # noqa: E402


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
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


@pytest.fixture
def block(window, qapp):
    sketch_id = add_sketch(window.controller)
    window.extrude_id = add_extrude(window.controller, sketch_id, 10)
    _pump(qapp)
    return window


def _menu(window, *path: str):
    menu = None
    for action in window.menuBar().actions():
        if action.text() == path[0]:
            menu = action.menu()
    for name in path[1:]:
        menu = next(a for a in menu.actions() if a.text() == name).menu()
    return menu


def test_insert_menu_has_the_reference_geometry_submenu(window):
    sub = _menu(window, "插入", "參考幾何")
    assert [a.text() for a in sub.actions()] == ["基準面…", "基準軸…"]


def test_create_a_plane_offset_30_from_the_front_plane_and_sketch_on_it(window, qapp):
    window.picker.click(Pick("datum_plane", key="front"))
    window.ref_plane_action.trigger()
    panel = window.property_panel
    assert panel.mode == "new" and panel.title_label.text() == "新增特徵：基準面"
    box = panel.reference_box("base")
    assert box.value() == {"kind": "datum", "name": "front"}  # taken from the selection
    assert box.edit.text() == "前視基準面"
    panel.set_field("offset", 30)
    assert panel.apply()
    controller = window.controller
    feature = controller.part.features[-1]
    assert feature.type == "ref_plane" and feature.name == "基準面1"
    assert controller.part.resolved[feature.id]["origin"] == pytest.approx([0, -30, 0])
    assert window.feature_tree.selected_feature_id() == feature.id
    assert feature.id in window.viewport.scene.reference.planes

    # the new plane is selected: 草圖 puts the sketch on it
    assert window.selection.items() == [Pick("ref_plane", key=feature.id)]
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active and editor.face_ref == {"kind": "plane_feature", "feature": feature.id}
    assert editor.ws.sketch.plane.origin == pytest.approx((0, -30, 0))
    editor.tool_actions["circle"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(10, 10)
    mouse.click(14, 10)
    editor.confirm_action.trigger()
    sketch = controller.part.features[-1]
    assert sketch.params["face_ref"] == {"kind": "plane_feature", "feature": feature.id}
    wires = window.viewport_sync.wire_polylines()[sketch.id]
    assert wires and all(point[1] == pytest.approx(-30) for polyline in wires for point in polyline)
    # moving the plane moves the sketch with it
    controller.execute(
        "feature_edit", {"part_id": controller.part_id, "feature_id": feature.id, "params": {"offset": 12}}
    )
    assert controller.part.resolved[sketch.id]["plane"]["origin"] == pytest.approx([0, -12, 0])
    wires = window.viewport_sync.wire_polylines()[sketch.id]
    assert all(point[1] == pytest.approx(-12) for polyline in wires for point in polyline)


def test_reference_plane_from_a_picked_face_follows_the_block(block, qapp):
    window = block
    top = next(f.index for f in list_faces(window.controller.part.shape) if f.normal and f.normal[2] > 0.9)
    window.picker.click(Pick("face", top))
    window.ref_plane_action.trigger()
    panel = window.property_panel
    assert panel.reference_box("base").value()["kind"] == "face"
    assert panel.reference_box("base").edit.text() == "面（法向 +Z）"
    panel.set_field("offset", 5)
    assert panel.apply()
    plane = window.controller.part.features[-1]
    assert window.controller.part.resolved[plane.id]["origin"] == pytest.approx([0, 0, 15])
    assert window.controller.execute(
        "feature_edit",
        {"part_id": window.controller.part_id, "feature_id": window.extrude_id, "params": {"depth": 20}},
    ).ok
    assert window.controller.part.resolved[plane.id]["origin"] == pytest.approx([0, 0, 25])


def test_selection_box_takes_the_next_pick_only_while_active(window, qapp):
    window.ref_plane_action.trigger()
    panel = window.property_panel
    box = panel.reference_box("base")
    assert box.value() is None and not box.active
    window.picker.click(Pick("datum_plane", key="top"))
    assert box.value() is None  # not active: the pick belongs to the 3D view
    panel.activate_reference("base")
    assert box.active and box.value() == {"kind": "datum", "name": "top"}  # the current selection counts
    window.picker.click(Pick("datum_plane", key="right"))
    assert box.value() == {"kind": "datum", "name": "right"}
    window.picker.click(Pick("origin"))  # nothing it can use: unchanged
    assert box.value() == {"kind": "datum", "name": "right"}
    box.clear_button.click()
    assert box.value() is None
    window.picker.click(Pick("datum_plane", key="front"))
    assert box.value() == {"kind": "datum", "name": "front"}
    # a tree click fills it too
    window.feature_tree.setCurrentItem(window.feature_tree.topLevelItem(0).child(1))
    assert box.value() == {"kind": "datum", "name": "top"}


def test_clicking_the_box_with_the_mouse_activates_it(window, qapp):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    window.ref_plane_action.trigger()
    box = window.property_panel.reference_box("base")
    event = QMouseEvent(
        QEvent.Type.MouseButtonPress, QPointF(5, 5), box.edit.mapToGlobal(QPointF(5, 5)),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(box.edit, event)
    assert box.active
    assert "2px solid" in box.edit.styleSheet()


def test_a_plane_without_a_base_reports_the_error_inline(window):
    window.ref_plane_action.trigger()
    panel = window.property_panel
    panel.set_field("offset", 5)
    assert not panel.apply()
    assert "base" in panel.error_label.text()
    assert window.controller.part.features == []


def test_axis_from_two_vertices_and_mode_switch_shows_the_matching_box(block, qapp):
    window = block
    shape = window.controller.part.shape
    window.picker.click(Pick("vertex", 0))
    window.picker.click(Pick("vertex", 1), ctrl=True)
    window.ref_axis_action.trigger()
    panel = window.property_panel
    assert panel.field_widget("mode").currentData() == "points"
    assert panel.visible_field_keys().count("points") == 1 and "edge" not in panel.visible_field_keys()
    box = panel.reference_box("points")
    assert len(box.value()) == 2 and all(r["kind"] == "vertex" for r in box.value())
    assert panel.apply()
    axis = window.controller.part.features[-1]
    assert axis.type == "ref_axis" and axis.name == "基準軸1"
    a, b = shape.Vertices()[0], shape.Vertices()[1]
    resolved = window.controller.part.resolved[axis.id]
    assert resolved["origin"] == pytest.approx([a.X, a.Y, a.Z])
    assert axis.id in window.viewport.scene.reference.axes

    window.ref_axis_action.trigger()
    panel.field_widget("mode").setCurrentIndex(panel.field_widget("mode").findData("planes"))
    assert "planes" in panel.visible_field_keys() and "points" not in panel.visible_field_keys()


def test_axis_mode_follows_the_selection(block):
    window = block
    shape = window.controller.part.shape
    window.picker.click(Pick("edge", 0))
    window.ref_axis_action.trigger()
    assert window.property_panel.field_widget("mode").currentData() == "edge"
    window.picker.click(Pick("datum_plane", key="top"))
    window.picker.click(Pick("datum_plane", key="right"), ctrl=True)
    window.ref_axis_action.trigger()
    assert window.property_panel.field_widget("mode").currentData() == "planes"
    assert len(window.property_panel.reference_box("planes").value()) == 2


def test_edit_an_existing_plane_shows_its_reference_and_applies_a_new_offset(window, qapp):
    controller = window.controller
    plane = controller.execute(
        "feature_add",
        {"part_id": controller.part_id, "type": "ref_plane", "params": {"base": {"kind": "datum", "name": "right"}, "offset": 8}},
    ).data["feature_id"]
    window.edit_feature(plane)
    panel = window.property_panel
    assert panel.mode == "edit"
    assert panel.reference_box("base").edit.text() == "右視基準面"
    panel.set_field("offset", 25)
    assert panel.apply()
    assert controller.part.resolved[plane]["origin"] == pytest.approx([25, 0, 0])
    panel.set_field("flip", True)
    assert panel.apply()
    assert controller.part.resolved[plane]["origin"] == pytest.approx([-25, 0, 0])


def test_reference_plane_hides_via_the_tree_menu_and_reference_toggle(window, qapp):
    controller = window.controller
    plane = controller.execute(
        "feature_add",
        {"part_id": controller.part_id, "type": "ref_plane", "params": {"base": {"kind": "datum", "name": "top"}, "offset": 8}},
    ).data["feature_id"]
    _pump(qapp)
    scene = window.viewport.scene
    assert plane in scene.reference.planes
    item = window.feature_tree.item_for_feature(plane)
    actions = {a.text(): a for a in window.feature_tree.build_context_menu(item).actions()}
    assert "隱藏" in actions
    actions["隱藏"].trigger()
    _pump(qapp)
    assert plane not in scene.reference.planes
    assert window.feature_tree.item_for_feature(plane).foreground(0).color().name() == "#8c8c8c"
    actions = {a.text(): a for a in window.feature_tree.build_context_menu(window.feature_tree.item_for_feature(plane)).actions()}
    actions["顯示"].trigger()
    assert plane in scene.reference.planes
    window.visibility_actions["reference"].trigger()  # 所有參考幾何
    assert plane not in scene.reference.planes
    # a hidden plane cannot be clicked
    assert Pick("ref_plane", key=plane) not in window.selection.items()


def test_the_reference_field_table_is_generic(window):
    assert ("ref_plane", "base") in REFERENCE_FIELDS
    assert all(spec.accepts for spec in REFERENCE_FIELDS.values())
    window.ref_plane_action.trigger()
    assert isinstance(window.property_panel.field_widget("base"), ReferenceBox)


def test_reference_geometry_survives_save_and_open(window, qapp, tmp_path):
    controller = window.controller
    plane = controller.execute(
        "feature_add",
        {"part_id": controller.part_id, "type": "ref_plane", "params": {"base": {"kind": "datum", "name": "front"}, "offset": 30}},
    ).data["feature_id"]
    window.visibility_actions["right"].trigger()
    path = tmp_path / "ref.shcad"
    controller.save(path)
    controller.open(path)
    _pump(qapp)
    assert plane in window.viewport.scene.reference.planes
    assert not window.viewport.scene.datum.is_plane_visible("right")


def test_plane_at_an_angle_about_a_picked_edge(block, qapp):
    window = block
    shape = window.controller.part.shape
    from shincad.kernel.topology import list_edges

    edge = next(
        e for e in list_edges(shape)
        if e.curve_type == "line" and abs(e.direction[0]) > 0.9 and e.center[1] == pytest.approx(0) and e.center[2] == pytest.approx(10)
    )
    top = next(f.index for f in list_faces(shape) if f.normal and f.normal[2] > 0.9)
    window.picker.click(Pick("face", top))
    window.picker.click(Pick("edge", edge.index), ctrl=True)
    window.ref_plane_action.trigger()
    panel = window.property_panel
    assert panel.field_widget("mode").currentData() == "angle"
    keys = panel.visible_field_keys()
    assert "axis" in keys and "angle" in keys and "offset" not in keys
    assert panel.reference_box("base").value()["kind"] == "face"
    assert panel.reference_box("axis").value()["kind"] == "edge"
    panel.set_field("angle", 30)
    assert panel.apply()
    plane = window.controller.part.features[-1]
    assert window.controller.part.statuses[plane.id].state == "ok"
    assert window.controller.part.resolved[plane.id]["origin"][2] == pytest.approx(10)
    # back to offset mode: the angle fields hide, the offset shows
    window.edit_feature(plane.id)
    panel.field_widget("mode").setCurrentIndex(panel.field_widget("mode").findData("offset"))
    assert "offset" in panel.visible_field_keys() and "axis" not in panel.visible_field_keys()
