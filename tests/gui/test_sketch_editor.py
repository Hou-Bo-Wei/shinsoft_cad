"""Sketch editing mode in the real main window, driven by real Qt mouse events.

Real Qt platform and a real VTK window on the secondary screen (see conftest).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402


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


class Mouse:
    """Sends real Qt mouse events to the viewport at sketch-plane coordinates.

    ``QApplication.sendEvent`` delivers each event synchronously and in order
    (QTest's platform-level moves are coalesced or dropped).
    """

    LEFT = Qt.MouseButton.LeftButton
    NONE = Qt.MouseButton.NoButton
    NO_MODS = Qt.KeyboardModifier.NoModifier

    def __init__(self, window, qapp) -> None:
        self.window = window
        self.qapp = qapp
        self.editor = window.sketch_editor
        self.widget = window.viewport.input_widget

    def pos(self, u: float, v: float) -> QPoint:
        x, y = self.editor.display_position(u, v)
        return QPoint(round(x), round(y))

    def _send(self, kind, point: QPoint, button, buttons, modifier=NO_MODS) -> None:
        local = QPointF(point)
        event = QMouseEvent(kind, local, self.widget.mapToGlobal(local), button, buttons, modifier)
        QApplication.sendEvent(self.widget, event)
        _pump(self.qapp, 1)

    def press(self, u: float, v: float, modifier=NO_MODS) -> None:
        self._send(QEvent.Type.MouseButtonPress, self.pos(u, v), self.LEFT, self.LEFT, modifier)

    def release(self, u: float, v: float, modifier=NO_MODS) -> None:
        self._send(QEvent.Type.MouseButtonRelease, self.pos(u, v), self.LEFT, self.NONE, modifier)

    def click(self, u: float, v: float, modifier=NO_MODS) -> None:
        self.press(u, v, modifier)
        self.release(u, v, modifier)

    def double_click(self, u: float, v: float) -> None:
        # What a real double click delivers: press, release, double-click, release.
        self.click(u, v)
        self._send(QEvent.Type.MouseButtonDblClick, self.pos(u, v), self.LEFT, self.LEFT)
        self.release(u, v)

    def move(self, u: float, v: float, *, pressed: bool = False) -> None:
        buttons = self.LEFT if pressed else self.NONE
        self._send(QEvent.Type.MouseMove, self.pos(u, v), self.NONE, buttons)

    def drag(self, start: tuple[float, float], end: tuple[float, float], steps: int = 4) -> None:
        self.press(*start)
        for i in range(1, steps + 1):
            t = i / steps
            self.move(start[0] + (end[0] - start[0]) * t, start[1] + (end[1] - start[1]) * t, pressed=True)
        self.release(*end)


@pytest.fixture
def mouse(window, qapp):
    return Mouse(window, qapp)


def _select_plane(window, plane: str) -> None:
    index = {"top": 1, "front": 2, "right": 3}[plane]
    window.feature_tree.setCurrentItem(window.feature_tree.topLevelItem(0).child(index))


def _start(window, plane: str = "front") -> None:
    _select_plane(window, plane)
    window.sketch_action.trigger()
    assert window.sketch_editor.active


def _volume(window) -> float:
    return measure_volume(window.controller.part.shape).value


# -- entering ----------------------------------------------------------------------------------------


def test_sketch_action_uses_the_selected_plane_and_turns_the_camera(window):
    assert window.sketch_action.isEnabled()
    _start(window, "front")
    editor = window.sketch_editor
    camera = window.viewport.scene.renderer.GetActiveCamera()
    assert editor.plane_name == "front"
    assert camera.GetParallelProjection()
    # looking along +Y with Z up: the camera sits on the -Y side
    assert camera.GetPosition()[1] < camera.GetFocalPoint()[1]
    assert tuple(round(c, 6) for c in camera.GetViewUp()) == (0.0, 0.0, 1.0)
    assert camera.GetParallelScale() == pytest.approx(50.0)  # default 100 mm area
    assert window.command_manager.current_tab() == "草圖" and editor.panel.isVisible() and window.left_pane.current_page() is editor.panel
    assert editor.tool_name == "select"


def test_sketch_action_without_a_selected_plane_waits_for_a_plane_click_not_a_dialog(window):
    editor = window.sketch_editor
    editor.ask_plane = lambda: pytest.fail("no modal plane dialog any more")
    window.feature_tree.setCurrentItem(window.feature_tree.topLevelItem(0))
    window.sketch_action.trigger()
    assert window.plane_picker.active and not editor.active
    window.feature_tree.setCurrentItem(window.feature_tree.topLevelItem(0).child(3))  # 右視基準面
    assert editor.active and editor.plane_name == "right" and not window.plane_picker.active


def test_the_document_is_frozen_while_sketching_and_restored_afterwards(window):
    _start(window, "top")
    assert not window.new_action.isEnabled() and not window.open_action.isEnabled()
    assert not window.undo_action.isEnabled() and not window.feature_tree.isEnabled()
    # the 草圖 button turns into 結束草圖 and stays usable
    assert window.sketch_action.isEnabled() and window.sketch_action.text() == "結束草圖"
    assert window.sketch_editor.begin_new("front") is False  # no nested session
    window.sketch_editor.cancel()
    assert window.new_action.isEnabled() and window.feature_tree.isEnabled() and window.sketch_action.isEnabled()
    assert window.sketch_action.text() == "草圖"
    assert window.command_manager.current_tab() == "特徵"


def test_leaving_restores_camera_dimming_and_datum_planes(window):
    camera = window.viewport.scene.renderer.GetActiveCamera()
    sketch_id = add_sketch(window.controller)
    add_extrude(window.controller, sketch_id)
    window.viewport.set_view("iso")
    before = (camera.GetPosition(), camera.GetFocalPoint(), camera.GetParallelProjection())
    planes = window.viewport.is_datum_visible("planes")
    _start(window, "top")
    actors = window.viewport.scene._actors
    assert all(a.GetProperty().GetOpacity() < 1.0 for a in actors)
    assert not window.viewport.is_datum_visible("planes")
    window.sketch_editor.cancel()
    assert (camera.GetPosition(), camera.GetFocalPoint(), camera.GetParallelProjection()) == before
    assert all(a.GetProperty().GetOpacity() == 1.0 for a in actors)
    assert window.viewport.is_datum_visible("planes") == planes


# -- drawing with the mouse -----------------------------------------------------------------------------


def test_status_bar_shows_cursor_coordinates_and_degrees_of_freedom(window, mouse):
    _start(window)
    editor = window.sketch_editor
    assert editor.dof_label.text() == "未完全定義" and "尚無圖元" in editor.dof_label.toolTip()
    mouse.move(12.5, -7.25)
    # positions are quantised to whole pixels (0.14 mm each at this zoom)
    text = editor.coord_label.text()
    x, y = (float(part) for part in text.replace("X", " ").replace("Y", " ").replace("mm", " ").split())
    assert (x, y) == pytest.approx((12.5, -7.25), abs=0.15)


def test_draw_a_rectangle_with_two_clicks(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    assert editor.tool_name == "rectangle"
    mouse.click(10, 5)
    mouse.move(50, 25)
    assert editor.tool.preview()
    mouse.click(50, 25)
    sketch = editor.ws.sketch
    assert len(sketch.lines) == 4
    xs = sorted(p.x for p in sketch.points)
    assert (xs[0], xs[-1]) == pytest.approx((10, 50), abs=0.15)  # whole-pixel clicks
    assert editor.dof_label.text() == "未完全定義" and "尚有 4 個自由度" in editor.dof_label.toolTip()
    assert editor.panel.status_label.text() == "尚有 4 個自由度"


def test_chained_lines_and_double_click_end(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse.click(10, 10)
    mouse.click(60, 10)
    mouse.double_click(60, 50)
    assert len(editor.ws.sketch.lines) == 2  # the double click's first click still adds a segment
    assert not editor.tool.busy
    mouse.click(5, 5)  # starts a new chain, not continuing the old one
    assert len(editor.ws.sketch.lines) == 2


def test_snapping_to_the_origin_and_to_endpoints_shares_points(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse.click(0.1, 0.1)  # snaps to the origin
    mouse.click(40, 0)
    mouse.click(40, 30)
    mouse.click(0.1, 0.1)  # closes on the origin point
    sketch = editor.ws.sketch
    assert len(sketch.lines) == 3 and len(sketch.points) == 3
    assert any(c.type == "fixed" for c in sketch.constraints)
    assert not editor.tool.busy


def test_circle_and_arc_tools(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["circle"].trigger()
    mouse.click(0, 0)
    mouse.click(15, 0)
    editor.tool_actions["arc"].trigger()
    mouse.click(50, 0)
    mouse.click(60, 0)
    mouse.click(50, 12)
    sketch = editor.ws.sketch
    assert sketch.circles[0].radius == pytest.approx(15, abs=0.1) and len(sketch.arcs) == 1


def test_selection_hover_and_delete_key_action(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(10, 5)
    mouse.click(50, 25)
    editor.tool_actions["select"].trigger()
    mouse.move(30, 5)
    assert editor.ws.hover is not None
    mouse.click(30, 5)
    assert len(editor.ws.selection) == 1
    labels = editor.panel.labels()
    assert "垂直" in labels and "水平" not in labels  # a rectangle edge is horizontal already
    editor.delete_action.trigger()
    assert len(editor.ws.sketch.lines) == 3
    editor.undo_action.trigger()
    assert len(editor.ws.sketch.lines) == 4
    editor.redo_action.trigger()
    assert len(editor.ws.sketch.lines) == 3


def test_manual_constraint_from_the_list(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse.click(10, 10)
    mouse.double_click(50, 40)
    editor.tool_actions["select"].trigger()
    mouse.click(30, 25)
    assert "水平" in editor.panel.labels()
    assert editor.panel.choose("水平")
    line = editor.ws.sketch.lines[0]
    start, end = editor.ws.sketch.get(line.p1), editor.ws.sketch.get(line.p2)
    assert start.y == pytest.approx(end.y)


def test_drag_a_corner_with_the_mouse(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(10, 5)
    mouse.click(50, 25)
    editor.tool_actions["select"].trigger()
    mouse.drag((50, 25), (70, 45))
    sketch = editor.ws.sketch
    xs = sorted(p.x for p in sketch.points)
    ys = sorted(p.y for p in sketch.points)
    assert xs[-1] == pytest.approx(70, abs=0.1) and ys[-1] == pytest.approx(45, abs=0.1)
    lines = {line.id: (sketch.get(line.p1), sketch.get(line.p2)) for line in sketch.lines}
    assert all(a.y == pytest.approx(b.y) or a.x == pytest.approx(b.x) for a, b in lines.values())  # still a rectangle
    editor.undo_action.trigger()
    assert max(p.x for p in editor.ws.sketch.points) == pytest.approx(50, abs=0.1)


def test_a_conflicting_sketch_shows_a_message_and_stays_editable(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(10, 5)
    mouse.click(50, 25)
    ws = editor.ws
    sketch = ws.sketch
    bottom, right = sketch.lines[0], sketch.lines[1]
    ws.set_dimension("distance", (bottom.p1, bottom.p2), 30)
    ws.add_constraint("equal", (bottom.id, right.id))
    ws.set_dimension("distance", (right.p1, right.p2), 40)
    editor.refresh()
    assert not ws.solve_ok
    assert editor.dof_label.text() == "過度定義" and "衝突" in editor.dof_label.toolTip()
    assert "color" in editor.dof_label.styleSheet()
    assert any(label.conflicting for label in ws.labels(0.1))
    editor.undo_action.trigger()
    assert ws.solve_ok and editor.dof_label.styleSheet() == ""


# -- the whole flow: sketch, dimension, confirm, extrude ----------------------------------------------


def test_rectangle_dimension_confirm_and_extrude_gives_the_expected_volume(window, mouse):
    controller = window.controller
    _start(window, "front")
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(0.1, 0.1)  # origin
    mouse.click(40, 20)
    editor.tool_actions["dimension"].trigger()
    asked = []
    answers = [50.0, 20.0]
    editor.ask_value = lambda spec, existing: asked.append((spec.type, round(spec.value, 3))) or answers.pop(0)
    mouse.click(20, 0.1)  # the bottom edge
    mouse.click(20, -12)  # empty space: place the length
    assert asked[0][0] == "distance" and asked[0][1] == pytest.approx(40.0, abs=0.2)
    assert any(label.text == "50" for label in editor.ws.labels(0.1))
    assert editor.dof_label.text() == "未完全定義" and "尚有 1 個自由度" in editor.dof_label.toolTip()
    mouse.click(50, 10)  # the right edge (the width is now 50) ...
    mouse.click(70, 10)  # ... and empty space: its length becomes 20
    assert editor.dof_label.text() == "完全定義"
    undo_before = controller.session.undo_label
    window.sketch_editor.confirm_action.trigger()
    assert not editor.active
    assert controller.session.undo_label == "新增特徵" != undo_before
    features = controller.part.features
    assert [f.type for f in features] == ["sketch"]
    assert window.feature_tree.selected_feature_id() == features[0].id
    assert window.extrude_boss_action.isEnabled()
    window.extrude_boss_action.trigger()
    window.property_panel.set_field("depth", 15)
    assert window.property_panel.apply()
    assert _volume(window) == pytest.approx(50 * 20 * 15, rel=1e-6)
    # the extrude names itself with the SolidWorks term
    assert window.feature_tree.labels()[-1] == "伸長填料1（伸長填料）"
    # one undo removes the extrude, the next one the whole sketch
    controller.undo()
    controller.undo()
    assert controller.part.features == []


def test_confirm_with_ctrl_enter_shortcut_registered_and_empty_sketch_is_discarded(window):
    _start(window)
    editor = window.sketch_editor
    keys = {seq.toString() for seq in editor.confirm_action.shortcuts()}
    assert "Ctrl+Return" in keys
    editor.confirm_action.trigger()  # nothing drawn
    assert not editor.active and window.controller.part.features == []
    assert "空" in window.statusBar().currentMessage()


def test_cancel_discards_everything(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(10, 5)
    mouse.click(50, 25)
    undo_label = window.controller.session.undo_label
    editor.cancel_action.trigger()
    assert not editor.active
    assert window.controller.part.features == []
    assert window.controller.session.undo_label == undo_label


def test_cancel_asks_when_modified_and_can_be_declined(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(10, 5)
    mouse.click(50, 25)
    editor.confirm_discard = lambda: False
    assert editor.cancel() is False and editor.active
    assert editor.request_close() is False
    editor.confirm_discard = lambda: True
    assert editor.request_close() and not editor.active


def test_escape_cancels_the_tool_then_selects_then_leaves(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse.click(10, 10)
    assert editor.tool.busy
    editor.escape_action.trigger()  # ends the chain
    assert editor.tool_name == "line" and not editor.tool.busy
    editor.escape_action.trigger()  # no operation in progress: back to the selection tool
    assert editor.tool_name == "select"
    assert editor.active
    editor.escape_action.trigger()  # nothing selected, nothing to cancel: leave the sketch
    assert not editor.active


def test_edit_an_existing_sketch_replaces_it_with_one_command(window, mouse):
    controller = window.controller
    sketch_id = add_sketch(controller, plane="front")  # 40 x 30 rectangle
    extrude_id = add_extrude(controller, sketch_id, depth=10)
    assert _volume(window) == pytest.approx(40 * 30 * 10, rel=1e-6)
    window.feature_tree.select_feature(sketch_id)
    window.property_panel.edit_feature(sketch_id)
    assert window.property_panel.edit_sketch_button.isEnabled()
    window.property_panel.edit_sketch_button.click()
    editor = window.sketch_editor
    assert editor.active and editor.feature_id == sketch_id
    assert len(editor.ws.sketch.lines) == 4
    assert window.viewport_sync.wire_sketch_ids() == []  # the editor draws it
    # change the width by dragging the top right corner
    mouse.drag((40, 30), (60, 30))
    editor.confirm_action.trigger()
    assert not editor.active
    assert controller.session.undo_label == "編輯特徵"
    assert _volume(window) == pytest.approx(60 * 30 * 10, rel=1e-3)
    assert window.feature_tree.selected_feature_id() == sketch_id
    controller.undo()
    assert _volume(window) == pytest.approx(40 * 30 * 10, rel=1e-6)
    assert extrude_id in [f.id for f in controller.part.features]


def test_unchanged_edit_adds_no_undo_entry(window):
    controller = window.controller
    sketch_id = add_sketch(controller)
    label = controller.session.undo_label
    assert window.sketch_editor.begin_edit(sketch_id)
    window.sketch_editor.confirm()
    assert controller.session.undo_label == label
    assert not window.sketch_editor.active


def test_context_menu_starts_sketch_editing_and_double_click_shows_dimensions(window):
    sketch_id = add_sketch(window.controller)
    tree = window.feature_tree
    tree.itemDoubleClicked.emit(tree.item_for_feature(sketch_id), 0)
    assert not window.sketch_editor.active and window.dimension_overlay.feature_id == sketch_id
    menu = tree.build_context_menu(tree.item_for_feature(sketch_id))
    actions = {a.text(): a for a in menu.actions() if a.text()}
    assert "編輯草圖" in actions and "編輯特徵" not in actions
    actions["編輯草圖"].trigger()
    assert window.sketch_editor.active


def test_double_click_on_a_dimension_changes_it(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(10, 5)
    mouse.click(50, 25)
    ws = editor.ws
    bottom = ws.sketch.lines[0]
    ws.set_dimension("distance", (bottom.p1, bottom.p2), 40)
    editor.tool_actions["select"].trigger()
    editor.ask_value = lambda spec, existing: 70.0 if existing else None
    label = next(l for l in ws.labels(editor.projector.mm_per_pixel()) if l.is_dimension)
    mouse.double_click(*label.position)
    xs = [p.x for p in editor.ws.sketch.points]
    assert max(xs) - min(xs) == pytest.approx(70, abs=1e-3)


# -- 3D display of stored sketches -----------------------------------------------------------------------------


def test_stored_sketches_show_as_wires_until_an_extrude_consumes_them(window):
    controller = window.controller
    sketch_id = add_sketch(controller)
    assert window.viewport_sync.wire_sketch_ids() == [sketch_id]
    wire_actor = window.viewport_sync.wires.normal.actor
    assert wire_actor.GetVisibility()
    add_extrude(controller, sketch_id)
    assert window.viewport_sync.wire_sketch_ids() == []
    window.feature_tree.select_feature(sketch_id)  # selecting shows it again, highlighted
    assert window.viewport_sync.wire_sketch_ids() == [sketch_id]
    assert window.viewport_sync.wires.selected.actor.GetVisibility()


def test_confirmed_sketch_is_visible_in_3d_right_away(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["circle"].trigger()
    mouse.click(0, 0)
    mouse.click(10, 0)
    editor.confirm()
    assert len(window.viewport_sync.wire_sketch_ids()) == 1
    assert window.viewport_sync.wires.selected.actor.GetVisibility()  # selected in the tree
    bounds = window.viewport_sync.wires.selected.actor.GetBounds()
    assert bounds[1] - bounds[0] == pytest.approx(20, abs=0.5)


def test_closing_the_window_while_sketching_asks_first(window, mouse, monkeypatch):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["circle"].trigger()
    mouse.click(0, 0)
    mouse.click(10, 0)
    editor.confirm_discard = lambda: False
    assert window.close() is False
    assert editor.active
    editor.confirm_discard = lambda: True
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    assert window.close()
    assert not editor.active


# -- stored data, zoom, naming ---------------------------------------------------------------------------------


def test_confirmed_sketch_data_round_trips_through_the_sketch_engine(window, mouse):
    from shincad.sketch.model import Sketch

    _start(window, "right")
    editor = window.sketch_editor
    editor.tool_actions["circle"].trigger()
    mouse.click(5, 5)
    mouse.click(15, 5)
    expected = editor.ws.sketch.to_dict()
    editor.confirm()
    feature = window.controller.part.features[0]
    stored = feature.params["sketch"]
    assert stored == expected
    assert stored["plane"]["name"] == "right"
    assert Sketch.from_dict(stored).circles[0].radius == pytest.approx(10, abs=0.2)
    assert window.controller.rebuild_errors() == []


def test_zooming_redraws_the_labels_once_and_does_not_loop(window, mouse, qapp):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(10, 5)
    mouse.click(50, 25)
    calls = []
    original = editor.refresh
    editor.refresh = lambda: (calls.append(1), original())[1]  # type: ignore[method-assign]
    # the constraint glyphs are screen-sized quads: their corners move when the scale changes
    label_before = editor.renderer._sprites[0].poly.GetPoints().GetPoint(2)
    scale_before = editor.projector.mm_per_pixel()
    interactor = window.viewport.input_widget.GetRenderWindow().GetInteractor()
    width, height = window.viewport.input_widget.GetRenderWindow().GetSize()
    interactor.SetEventInformationFlipY(width // 2, height // 2)
    interactor.MouseWheelForwardEvent()
    _pump(qapp, 10)
    assert 1 <= len(calls) <= 3
    scale_after = editor.projector.mm_per_pixel()
    assert scale_after < scale_before * 0.95  # zoomed in
    label_after = editor.renderer._sprites[0].poly.GetPoints().GetPoint(2)
    assert label_after != label_before  # the pixel offset was re-applied at the new scale


def test_fit_view_while_sketching_frames_the_sketch(window, mouse):
    _start(window)
    editor = window.sketch_editor
    editor.tool_actions["rectangle"].trigger()
    mouse.click(100, 100)
    mouse.click(300, 250)
    window.viewport.scene.renderer.GetActiveCamera().SetParallelScale(5)
    fit = next(a for a in window.menuBar().actions()[2].menu().actions() if a.text() == "放大至適當大小")
    assert fit is window.view_actions.fit_action
    fit.trigger()
    camera = window.viewport.scene.renderer.GetActiveCamera()
    assert camera.GetParallelScale() > 75  # the 150 mm tall sketch fits at 70 %
    assert camera.GetFocalPoint()[0] == pytest.approx(200, abs=0.5)


def test_cut_extrude_gets_the_solidworks_name_and_label(window):
    controller = window.controller
    first = add_sketch(controller, plane="top")
    add_extrude(controller, first, depth=10)
    second = add_sketch(controller, plane="top")
    window.feature_tree.select_feature(second)
    window.extrude_cut_action.trigger()
    assert "伸長除料" in window.property_panel.title_label.text()
    window.property_panel.set_field("depth", 5)
    assert window.property_panel.apply()
    assert window.feature_tree.labels()[-1] == "伸長除料1（伸長除料）"
    assert window.property_panel.mode == "idle"
