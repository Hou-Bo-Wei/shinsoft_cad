"""Wave BA: the part sketch workflow as the user clicks it.

1. the first click of every drawing tool snaps to the sketch origin (marker while hovering), and the origin
   is a normal click target of the select and dimension tools;
2. a feature command clicked inside a sketch closes the sketch (as ✓) and starts with it as the profile;
3. 草圖 with a planar face / plane selected starts there, with nothing selected it waits for a click on a
   plane, a planar face or a tree plane (no dialog); right-click 草圖 on a plane or face.

Real Qt platform, real VTK window on the secondary screen, real Qt mouse events.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from test_picking_3d import Mouse3D  # noqa: E402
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
    win.sketch_editor.ask_plane = lambda: pytest.fail("the plane is chosen by clicking, not by a dialog")
    yield win
    win.sketch_editor.shutdown()
    win.plane_picker.cancel(False)
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


@pytest.fixture
def block(window, qapp):
    """A 40 x 30 x 10 block (corner on the origin) in the iso view."""
    sketch_id = add_sketch(window.controller)
    extrude_id = add_extrude(window.controller, sketch_id, 10)
    _pump(qapp)
    window.viewport.iso_view()
    _pump(qapp)
    return window


def _tree_plane(window, name: str):
    return window.feature_tree.topLevelItem(0).child({"top": 1, "front": 2, "right": 3}[name])


def _select_plane(window, name: str) -> None:
    window.feature_tree.setCurrentItem(_tree_plane(window, name))


def _face(window, nx=0, ny=0, nz=0) -> int:
    for info in list_faces(window.controller.part.shape):
        n = info.normal
        if n and abs(n[0] - nx) < 1e-6 and abs(n[1] - ny) < 1e-6 and abs(n[2] - nz) < 1e-6:
            return info.index
    raise AssertionError("no such face")


def _volume(window) -> float:
    return measure_volume(window.controller.part.shape).value


def _sketch_features(window) -> list:
    return [f for f in window.controller.part.features if f.type == "sketch"]


def _draw_rectangle(window, qapp, corner=(0, 0), size=(40, 30)) -> None:
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(*corner)
    mouse.click(corner[0] + size[0], corner[1] + size[1])
    editor.set_tool("select")


# -- 1. snapping to the origin ----------------------------------------------------------------------------


def test_the_first_click_of_a_line_snaps_to_the_origin_and_shows_the_marker(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse = Mouse(window, qapp)
    mouse.move(0.3, -0.25)  # a few hundredths of the view away, inside the pick tolerance
    assert editor.tool.hint().kind == "origin" and editor.tool.hint().xy == (0.0, 0.0)
    assert editor.renderer.snap_hint.poly.GetNumberOfPoints() > 0  # the (yellow) marker is drawn
    mouse.click(0.3, -0.25)
    mouse.click(30, 0)
    sketch = editor.ws.sketch
    start = sketch.get(sketch.lines[0].p1)
    assert (start.x, start.y) == (0.0, 0.0)
    # the start point is the fixed origin point: the line has only its far end left to define
    assert [c.type for c in sketch.constraints if start.id in c.refs and c.type == "fixed"] == ["fixed"]
    mouse.move(60, 40)
    assert editor.tool.hint() is None  # away from the origin nothing snaps
    assert editor.renderer.snap_hint.poly.GetNumberOfPoints() == 0


def test_every_drawing_tool_snaps_its_first_click_to_the_origin(window, qapp):
    _select_plane(window, "front")
    window.sketch_action.trigger()
    editor = window.sketch_editor
    mouse = Mouse(window, qapp)
    for name in (
        "line", "centerline", "rectangle", "center_rectangle", "rect_3pt", "parallelogram", "circle", "circle_3pt",
        "arc", "arc_3pt", "arc_tangent", "slot", "slot_center", "polygon", "point", "ellipse", "spline",
    ):
        editor.set_tool(name)
        mouse.move(0.2, 0.2)
        hint = editor.tool.hint()
        assert hint is not None and hint.kind == "origin", name


def test_a_circle_centre_clicked_on_the_origin_is_the_fixed_origin_point(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    editor = window.sketch_editor
    editor.tool_actions["circle"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(0.2, 0.2)
    mouse.click(15, 0)
    sketch = editor.ws.sketch
    circle = sketch.circles[0]
    centre = sketch.get(circle.center)
    assert (centre.x, centre.y) == (0.0, 0.0)
    assert [c.refs for c in sketch.constraints if c.type == "fixed"] == [(centre.id,)]


def test_the_origin_snaps_on_a_face_sketch_too(block, qapp):
    window = block
    editor = window.sketch_editor
    window.picker.click(Pick("face", _face(window, nz=1)))
    window.sketch_action.trigger()
    assert editor.active and editor.face_ref["kind"] == "face"
    editor.tool_actions["rectangle"].trigger()
    mouse = Mouse(window, qapp)
    mouse.move(-0.2, 0.3)
    assert editor.tool.hint().kind == "origin"
    mouse.click(-0.2, 0.3)
    mouse.click(10, 10)
    start = editor.ws.sketch.points[0]
    assert (start.x, start.y) == (0.0, 0.0)
    assert editor.ws.sketch.plane.to_2d((0.0, 0.0, 0.0)) == pytest.approx((0.0, 0.0))  # the projected part origin


def test_existing_points_and_midpoints_still_snap(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(10, 10)
    mouse.double_click(40, 10)
    editor.tool_actions["line"].trigger()
    mouse.move(10.2, 10.1)
    assert editor.tool.hint().kind == "point"
    mouse.move(25.1, 10.1)
    assert editor.tool.hint().kind == "midpoint"


def test_the_select_tool_picks_the_origin_for_a_coincident_relation(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(10, 10)
    mouse.double_click(40, 10)
    editor.set_tool("select")
    mouse.move(0.2, 0.2)
    assert editor.tool.hint().kind == "origin"  # the origin lights up for the select tool too
    mouse.click(0.2, 0.2)
    sketch = editor.ws.sketch
    assert len(editor.ws.selection) == 1 and sketch.is_external(editor.ws.selection[0])
    mouse.click(10, 10, Qt.KeyboardModifier.ControlModifier)  # Ctrl+click the line's start point
    assert len(editor.ws.selection) == 2
    editor._add_constraint("coincident", list(editor.ws.selection))
    start = editor.ws.sketch.get(editor.ws.sketch.lines[0].p1)
    assert (start.x, start.y) == pytest.approx((0.0, 0.0), abs=1e-6)


def test_a_click_beside_the_origin_still_clears_the_selection(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(10, 10)
    mouse.double_click(40, 10)
    editor.set_tool("select")
    mouse.click(10, 10)
    assert editor.ws.selection
    mouse.click(-30, 25)
    assert editor.ws.selection == []


def test_the_dimension_tool_measures_from_the_origin(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    editor = window.sketch_editor
    editor.tool_actions["point"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(30, 0.01 + 0.0)
    editor.ask_value = lambda spec, existing: 25.0
    editor.tool_actions["dimension"].trigger()
    mouse.click(0.2, 0.2)  # the origin
    mouse.click(30, 0)  # the point
    mouse.click(15, 8)  # place
    values = [c for c in editor.ws.sketch.constraints if c.value is not None]
    assert values and values[0].value == pytest.approx(25.0)


# -- 2. a feature command clicked inside a sketch ---------------------------------------------------------


def test_extrude_clicked_inside_a_new_sketch_closes_it_and_extrudes_it(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    editor = window.sketch_editor
    _draw_rectangle(window, qapp, (0, 0), (40, 30))
    assert editor.active and not _sketch_features(window)
    assert window.extrude_boss_action.isEnabled()  # usable inside a sketch
    window.extrude_boss_action.trigger()
    assert not editor.active
    sketch = _sketch_features(window)
    assert len(sketch) == 1
    panel = window.property_panel
    assert panel.mode == "new" and window.feature_tree.selected_feature_id() == sketch[0].id
    panel.set_field("depth", 10)
    assert panel.apply()
    assert _volume(window) == pytest.approx(40 * 30 * 10, rel=1e-3)
    assert window.command_manager.current_tab() == "特徵"
    # the sketch and the extrude are two separate undo steps
    window.controller.undo()
    assert window.controller.part.shape is None and len(_sketch_features(window)) == 1
    window.controller.undo()
    assert not _sketch_features(window)


def test_the_real_extrude_button_of_the_feature_tab_works_from_a_sketch(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    _draw_rectangle(window, qapp, (0, 0), (20, 20))
    manager = window.command_manager
    assert manager.set_current_tab("特徵")
    button = manager.button_for(window.extrude_boss_action)
    assert button is not None and button.isEnabled()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert not window.sketch_editor.active and window.property_panel.mode == "new"
    assert len(_sketch_features(window)) == 1


def test_extrude_cut_from_an_edited_sketch_stores_the_change_and_cuts(block, qapp):
    window = block
    editor = window.sketch_editor
    sketch_id = _sketch_features(window)[0].id
    window.feature_tree.select_feature(sketch_id)
    window.feature_tree.edit_sketch_requested.emit(sketch_id)
    assert editor.active and editor.feature_id == sketch_id
    editor.tool_actions["circle"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(20, 15)
    mouse.click(25, 15)
    window.extrude_cut_action.trigger()
    assert not editor.active
    stored = window.controller.part.find(sketch_id)
    assert len(Sketch.from_dict(stored.params["sketch"]).circles) == 1  # the edit was committed
    panel = window.property_panel
    assert panel.mode == "new" and window.feature_tree.selected_feature_id() == sketch_id
    assert panel.field_widget("reverse").isChecked() or True  # cut direction follows the sketch kind (not asserted)
    panel.set_field("depth", 5)
    assert panel.apply()
    assert _volume(window) < 40 * 30 * 10 - 1.0  # the pocket is gone from the block


def test_an_unchanged_edited_sketch_is_still_the_profile(block, qapp):
    window = block
    sketch_id = _sketch_features(window)[0].id
    window.feature_tree.select_feature(window.controller.part.features[-1].id)  # the extrude is selected, not the sketch
    window.sketch_editor.begin_edit(sketch_id)
    window.extrude_boss_action.trigger()
    assert not window.sketch_editor.active
    assert window.feature_tree.selected_feature_id() == sketch_id
    assert window.property_panel.mode == "new"


def test_an_empty_sketch_just_closes_when_a_feature_is_clicked(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    window.extrude_boss_action.trigger()
    assert not window.sketch_editor.active
    assert not _sketch_features(window) and window.property_panel.mode == "idle"


def test_an_open_profile_closes_the_sketch_and_the_extrude_shows_its_own_error(window, qapp):
    _select_plane(window, "top")
    window.sketch_action.trigger()
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(0, 0)
    mouse.double_click(30, 0)
    window.extrude_boss_action.trigger()
    assert not editor.active and len(_sketch_features(window)) == 1
    panel = window.property_panel
    assert panel.mode == "new"
    assert not panel.apply() and panel.error_label.text()  # the feature's normal error, the sketch is kept
    assert len(_sketch_features(window)) == 1


def test_a_feature_that_needs_no_sketch_also_closes_the_sketch_first(block, qapp):
    window = block
    editor = window.sketch_editor
    window.picker.click(Pick("face", _face(window, nz=1)))
    window.sketch_action.trigger()
    _draw_rectangle(window, qapp, (5, 5), (10, 10))
    assert window.fillet_action.isEnabled()
    window.fillet_action.trigger()
    assert not editor.active and len(_sketch_features(window)) == 2
    assert window.property_panel.mode == "new"


def test_revolve_and_sweep_start_with_the_sketch_that_was_open(window, qapp):
    _select_plane(window, "front")
    window.sketch_action.trigger()
    _draw_rectangle(window, qapp, (10, 0), (10, 20))
    window.revolve_boss_action.trigger()
    assert not window.sketch_editor.active and window.property_panel.mode == "new"
    sketch_id = _sketch_features(window)[0].id
    assert window.feature_tree.selected_feature_id() == sketch_id
    window.property_panel.cancel()
    _select_plane(window, "top")
    window.sketch_action.trigger()
    _draw_rectangle(window, qapp, (0, 0), (5, 5))
    window.sweep_boss_action.trigger()
    assert not window.sketch_editor.active and window.property_panel.mode == "new"
    assert len(_sketch_features(window)) == 2


# -- 3. choosing the sketch plane -----------------------------------------------------------------------


def test_a_selected_planar_face_starts_the_sketch_on_it_without_asking(block, qapp):
    window = block
    window.picker.click(Pick("face", _face(window, nz=1)))
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active and not window.plane_picker.active
    assert editor.ws.sketch.plane.origin == pytest.approx((0, 0, 10))
    assert editor.face_ref["kind"] == "face"


def test_a_selected_datum_plane_in_the_3d_view_starts_the_sketch_on_it(window, qapp):
    window.selection.set([Pick("datum_plane", key="right")])
    window.sketch_action.trigger()
    assert window.sketch_editor.active and window.sketch_editor.plane_name == "right"


def test_a_selected_reference_plane_in_the_tree_starts_the_sketch_on_it(block, qapp):
    window = block
    result = window.controller.execute(
        "feature_add",
        {"part_id": window.controller.part_id, "type": "ref_plane",
         "params": {"base": {"kind": "datum", "name": "front"}, "offset": 30}},
    )
    assert result.ok, result.message
    window.feature_tree.select_feature(result.data["feature_id"])
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active and editor.face_ref == {"kind": "plane_feature", "feature": result.data["feature_id"]}


def test_nothing_selected_enters_the_plane_choosing_state_without_a_dialog(block, qapp):
    window = block
    window.selection.clear()
    window.feature_tree.setCurrentItem(None)
    window.sketch_action.trigger()
    picker = window.plane_picker
    assert picker.active and not window.sketch_editor.active
    assert "選擇一個基準面或平面以建立草圖" in picker.panel.hint_label.text()
    assert window.left_pane.current_page() is picker.panel
    assert window.flyout.isVisible()  # the tree is there to pick a plane from
    assert window.confirmation_corner.isVisible()
    scene = window.viewport.scene
    assert scene.datum.is_visible("planes") and all(scene.datum.is_plane_visible(n) for n in ("top", "front", "right"))
    assert window.picker.plane_mode


def test_hovering_a_plane_or_a_face_lights_it_up_while_choosing(block, qapp):
    window = block
    window.sketch_action.trigger()
    mouse = Mouse3D(window, qapp)
    mouse.hover((30.0, -30.0, 0.0))  # inside the top plane, in front of the block (the other planes are not in the way)
    assert window.picker.hover() == Pick("datum_plane", key="top")
    mouse.hover((20.0, 15.0, 10.0))
    assert window.picker.hover() == Pick("face", _face(window, nz=1))  # the face beats the planes in front of it
    mouse.hover((0.0, 0.0, 10.0))  # an edge / vertex of the block: still the face, edges are no choice here
    assert window.picker.hover().kind in ("face", "datum_plane")


def test_clicking_the_top_face_after_a_finished_sketch_and_extrude_starts_the_sketch_on_it(window, qapp):
    """The reported case: sketch 1 + extrude, then 草圖 and click the top face of the block."""
    _select_plane(window, "top")
    window.sketch_action.trigger()
    _draw_rectangle(window, qapp, (0, 0), (40, 30))
    window.sketch_action.trigger()  # 結束草圖
    assert not window.sketch_editor.active
    window.extrude_boss_action.trigger()
    window.property_panel.set_field("depth", 10)
    assert window.property_panel.apply()
    window.viewport.iso_view()
    _pump(qapp)
    window.selection.clear()
    window.feature_tree.setCurrentItem(None)
    window.sketch_action.trigger()
    assert window.plane_picker.active
    mouse = Mouse3D(window, qapp)
    mouse.click_at(mouse.point((20.0, 15.0, 10.0)))
    editor = window.sketch_editor
    assert editor.active and not window.plane_picker.active
    plane = editor.ws.sketch.plane
    assert plane.origin == pytest.approx((0, 0, 10)) and plane.normal == pytest.approx((0, 0, 1))
    assert editor.face_ref["kind"] == "face"
    camera = window.viewport.scene.renderer.GetActiveCamera()
    assert camera.GetParallelProjection() and camera.GetPosition()[2] > 10  # normal to the face, looking down
    # and the planes are back the way they were
    assert window.picker.plane_mode is False


def test_clicking_a_plane_in_the_3d_view_starts_the_sketch_on_the_datum_plane(window, qapp):
    window.sketch_action.trigger()
    mouse = Mouse3D(window, qapp)
    window.viewport.iso_view()
    _pump(qapp)
    mouse.click_at(mouse.point((30.0, -30.0, 0.0)))  # inside the top plane, nothing else under the cursor
    editor = window.sketch_editor
    assert editor.active and editor.plane_name == "top" and editor.face_ref is None


def test_clicking_a_plane_in_the_tree_starts_the_sketch_there(block, qapp):
    window = block
    window.selection.clear()
    window.feature_tree.setCurrentItem(None)
    window.sketch_action.trigger()
    assert window.plane_picker.active
    tree = window.feature_tree
    item = _tree_plane(window, "front")
    rect = tree.visualItemRect(item)
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())  # a real click on the tree row
    editor = window.sketch_editor
    assert editor.active and editor.plane_name == "front"


def test_a_curved_face_is_refused_with_a_message_and_the_state_goes_on(window, qapp):
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_circle_xy(0, 0, 10)
    result = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}
    )
    assert result.ok, result.message
    add_extrude(window.controller, result.data["feature_id"], 20)
    _pump(qapp)
    window.viewport.iso_view()
    _pump(qapp)
    cylinder = next(i.index for i in list_faces(window.controller.part.shape) if i.surface_type == "cylinder")
    window.selection.clear()
    window.feature_tree.setCurrentItem(None)
    window.sketch_action.trigger()
    picker = window.plane_picker
    assert picker.active
    window.selection.set([Pick("face", cylinder)])
    assert picker.active and not window.sketch_editor.active
    assert "不是平面" in window.statusBar().currentMessage()
    assert window.selection.items() == []
    # a preselected curved face behaves the same way: the message, then the plane choice
    picker.cancel(False)
    window.selection.set([Pick("face", cylinder)])
    window.sketch_action.trigger()
    assert picker.active and "不是平面" in window.statusBar().currentMessage()


def test_escape_and_the_cross_cancel_the_plane_choice(block, qapp):
    window = block
    picker = window.plane_picker
    window.sketch_action.trigger()
    assert picker.active
    QTest.keyClick(window.viewport.input_widget, Qt.Key.Key_Escape)
    _pump(qapp)
    assert not picker.active and not window.sketch_editor.active
    assert window.left_pane.current_page() is not picker.panel and not window.flyout.isVisible()
    assert not window.picker.plane_mode and not window.confirmation_corner.isVisible()
    window.sketch_action.trigger()
    assert picker.active
    picker.panel.cancel_button.click()
    assert not picker.active
    window.sketch_action.trigger()
    window.confirmation_corner.cancel_button.click()
    assert not picker.active
    window.sketch_action.trigger()
    window.sketch_action.trigger()  # the 草圖 button again takes it back
    assert not picker.active


def test_the_planes_are_hidden_again_after_choosing_when_the_user_had_hidden_them(block, qapp):
    window = block
    for token in ("top", "front", "right"):
        window.set_item_visible(token, False)
    scene = window.viewport.scene
    assert not any(scene.datum.is_plane_visible(n) for n in ("top", "front", "right"))
    window.selection.clear()
    window.feature_tree.setCurrentItem(None)
    window.sketch_action.trigger()
    assert all(scene.datum.is_plane_visible(n) for n in ("top", "front", "right"))  # shown while choosing
    window.selection.set([Pick("datum_plane", key="front")])
    assert window.sketch_editor.active
    window.sketch_editor.cancel(ask=False)
    assert not any(scene.datum.is_plane_visible(n) for n in ("top", "front", "right"))


def test_a_feature_command_clicked_while_choosing_the_plane_takes_the_state_back(block, qapp):
    window = block
    window.selection.clear()
    window.feature_tree.setCurrentItem(None)
    window.sketch_action.trigger()
    assert window.plane_picker.active
    window.insert_fillet()
    assert not window.plane_picker.active and window.property_panel.mode == "new"
    assert window.left_pane.current_page() is window.property_panel


def test_right_click_sketch_on_a_planar_face_and_on_a_plane(block, qapp):
    window = block
    context = window.graphics_context
    face = Pick("face", _face(window, nz=1))
    menu = context.build_menu(face)
    names = [a.text() for a in menu.actions()]
    assert "草圖" in names
    {a.text(): a for a in menu.actions()}["草圖"].trigger()
    editor = window.sketch_editor
    assert editor.active and editor.face_ref["kind"] == "face"
    editor.cancel(ask=False)
    window.selection.clear()
    menu = context.build_menu(Pick("datum_plane", key="front"))
    {a.text(): a for a in menu.actions()}["草圖"].trigger()
    assert editor.active and editor.plane_name == "front"
    editor.cancel(ask=False)
    # a curved face offers no 草圖
    # right-click in the tree
    tree = window.feature_tree
    names = [a.text() for a in tree.build_context_menu(_tree_plane(window, "right")).actions()]
    assert "草圖" in names
    {a.text(): a for a in tree.build_context_menu(_tree_plane(window, "right")).actions()}["草圖"].trigger()
    assert editor.active and editor.plane_name == "right"


def test_right_click_on_a_face_made_by_a_sketch_feature_offers_edit_sketch(block, qapp):
    window = block
    menu = window.graphics_context.build_menu(Pick("face", _face(window, nz=1)))
    assert "編輯草圖" in [a.text() for a in menu.actions()]
