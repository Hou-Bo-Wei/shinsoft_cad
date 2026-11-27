"""Smart dimension and the sketch property fields in the real main window (real mouse events)."""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.sketch import dimensioning as dm  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from test_sketch_editor import Mouse, _pump, _start  # noqa: E402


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
def mouse(window, qapp):
    return Mouse(window, qapp)


def _draw_line(window, mouse, a, b):
    window.sketch_editor.tool_actions["line"].trigger()
    mouse.click(*a)
    mouse.move(*b)
    mouse.click(*b)
    mouse.double_click(*b)
    window.sketch_editor.tool_actions["select"].trigger()
    return window.sketch_editor.ws.sketch.lines[-1].id


def _dim_with(window, answers):
    """Replace the inline box by canned answers; returns the list of (type, value, existing, placed?) asked."""
    asked = []

    def ask(spec, existing):
        asked.append((spec.type, round(spec.value, 3), existing, spec.placement))
        return answers.pop(0) if answers else None

    window.sketch_editor.ask_value = ask
    return asked


def test_smart_dimension_variants_follow_the_cursor_with_real_mouse(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    line = _draw_line(window, mouse, (10, 10), (40, 20))
    asked = _dim_with(window, [50.0, 30.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(25, 15)  # pick the line
    assert editor.tool.picked == [line]
    mouse.move(25, 35)  # above the line: horizontal preview follows the cursor
    assert editor.tool.spec.type == "hdistance"
    mouse.click(25, 35)
    assert asked[0][0] == "hdistance" and asked[0][1] == pytest.approx(30.0, abs=0.5) and asked[0][2] is False
    assert asked[0][3] == pytest.approx((25, 35), abs=0.3)
    p2 = ws.sketch.get(ws.sketch.get(line).p2)
    assert p2.x - ws.sketch.get(ws.sketch.get(line).p1).x == pytest.approx(50.0)
    # the dimension keeps where it was put
    assert ws.sketch.constraints[-1].placement == pytest.approx((25, 35), abs=0.3)
    editor.tool_actions["dimension"].trigger()
    mouse.click(40, 15)  # second dimension: pick again and place to the right: vertical
    mid = ws.sketch.get(ws.sketch.get(line).p1)
    mouse.click(70, mid.y + 5)
    assert asked[1][0] == "vdistance"


def test_the_preview_is_cancelled_with_escape(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    _draw_line(window, mouse, (10, 10), (40, 20))
    editor.tool_actions["dimension"].trigger()
    mouse.click(25, 15)
    assert editor.tool.picked
    editor.on_escape()
    assert not editor.tool.picked and editor.tool_name == "dimension"
    editor.on_escape()
    assert editor.tool_name == "select"


def test_an_over_defining_dimension_asks_and_the_answer_decides(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    line = _draw_line(window, mouse, (10, 10), (40, 20))
    ws.sketch.add_constraint("fixed", [ws.sketch.get(line).p1])
    ws.add_constraint("hdistance", (ws.sketch.get(line).p1, ws.sketch.get(line).p2), 30.0)
    ws.add_constraint("vdistance", (ws.sketch.get(line).p1, ws.sketch.get(line).p2), 10.0)
    assert ws.fully_defined
    questions = []
    editor.ask_reference = lambda: questions.append(1) or False
    _dim_with(window, [99.0])
    editor.tool_actions["dimension"].trigger()
    end = ws.sketch.get(ws.sketch.get(line).p2)
    start = ws.sketch.get(ws.sketch.get(line).p1)
    middle = ((start.x + end.x) / 2, (start.y + end.y) / 2)
    mouse.click(*middle)
    mouse.click(middle[0] + 3, middle[1] - 4)  # aligned: both axes are set already
    assert questions == [1] and not any(c.reference for c in ws.sketch.constraints)
    assert "過度定義" in window.statusBar().currentMessage()
    editor.ask_reference = lambda: True
    _dim_with(window, [99.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(*middle)
    mouse.click(middle[0] + 3, middle[1] - 4)
    reference = ws.sketch.constraints[-1]
    assert reference.reference and ws.fully_defined and ws.solve_ok
    label = next(l for l in ws.labels(editor.projector.mm_per_pixel()) if l.constraint_id == reference.id)
    assert label.text.startswith("(") and label.reference


def test_double_click_edits_and_delete_removes_a_dimension(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    line = _draw_line(window, mouse, (10, 10), (40, 20))
    _dim_with(window, [45.0, 60.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(25, 15)
    mouse.click(25, 40)
    assert [c.type for c in ws.sketch.constraints] == ["hdistance"]
    editor.tool_actions["select"].trigger()
    label = next(l for l in ws.labels(editor.projector.mm_per_pixel()) if l.is_dimension)
    mouse.double_click(*label.position)
    start = ws.sketch.get(ws.sketch.get(line).p1)
    end = ws.sketch.get(ws.sketch.get(line).p2)
    assert end.x - start.x == pytest.approx(60.0)
    label = next(l for l in ws.labels(editor.projector.mm_per_pixel()) if l.is_dimension)
    mouse.click(*label.position)
    assert ws.selection == [ws.sketch.constraints[-1].id]
    editor.delete_action.trigger()
    assert not ws.sketch.constraints and ws.sketch.lines


def test_dragging_a_dimension_with_the_mouse_moves_only_its_placement(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    line = _draw_line(window, mouse, (10, 10), (40, 20))
    _dim_with(window, [30.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(25, 15)
    mouse.click(25, 40)
    editor.tool_actions["select"].trigger()
    before = ws.sketch.to_dict()["entities"]
    shape = next(l for l in ws.labels(editor.projector.mm_per_pixel()) if l.is_dimension).shape
    middle = ((shape.lines[0][0][0] + shape.lines[0][1][0]) / 2, shape.lines[0][0][1])
    mouse.drag(middle, (middle[0] + 4, middle[1] + 9))
    placement = ws.sketch.constraints[-1].placement
    assert placement[1] == pytest.approx(middle[1] + 9, abs=0.4)
    assert ws.sketch.to_dict()["entities"] == before and line


def test_placement_survives_confirm_save_and_open(window, mouse, tmp_path):
    _start(window, "top")
    editor = window.sketch_editor
    _draw_line(window, mouse, (10, 10), (40, 20))
    _dim_with(window, [30.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(25, 15)
    mouse.click(25, 40)
    placement = editor.ws.sketch.constraints[-1].placement
    editor.confirm()
    path = tmp_path / "placement.shcad"
    window.controller.save(path)
    window.controller.open(path)
    _pump(QApplication.instance())
    feature = window.controller.part.features[0]
    stored = Sketch.from_dict(feature.params["sketch"]).constraints[-1]
    assert stored.type == "hdistance" and stored.placement == pytest.approx(placement)
    editor.begin_edit(feature.id)
    again = editor.ws.sketch.constraints[-1]
    assert again.placement == pytest.approx(placement)
    label = next(l for l in editor.ws.labels(editor.projector.mm_per_pixel()) if l.is_dimension)
    assert label.shape.lines[0][0][1] == pytest.approx(placement[1])


# -- property fields -----------------------------------------------------------------------------------------


def test_the_panel_shows_length_and_angle_of_the_selected_line_and_applies_them(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    line = _draw_line(window, mouse, (10, 10), (40, 20))
    ws.selection = [line]
    editor.refresh()
    panel = editor.panel
    assert panel.form_mode == "line" and set(panel.fields) == {"length", "angle"}
    values = panel.field_values()
    a, b = ws.sketch.get(ws.sketch.get(line).p1), ws.sketch.get(ws.sketch.get(line).p2)
    assert values["length"] == pytest.approx(math.hypot(b.x - a.x, b.y - a.y), abs=1e-3)
    assert values["angle"] == pytest.approx(math.degrees(math.atan2(b.y - a.y, b.x - a.x)), abs=1e-3)
    panel.fields["length"].setText("50")
    panel.fields["length"].returnPressed.emit()
    assert [c.type for c in ws.sketch.constraints] == ["distance"]
    a, b = ws.sketch.get(ws.sketch.get(line).p1), ws.sketch.get(ws.sketch.get(line).p2)
    assert math.hypot(b.x - a.x, b.y - a.y) == pytest.approx(50.0)
    panel.fields["angle"].setText("45")
    panel.fields["angle"].returnPressed.emit()
    a, b = ws.sketch.get(ws.sketch.get(line).p1), ws.sketch.get(ws.sketch.get(line).p2)
    assert math.degrees(math.atan2(b.y - a.y, b.x - a.x)) == pytest.approx(45.0, abs=1e-6)
    assert math.hypot(b.x - a.x, b.y - a.y) == pytest.approx(50.0)
    assert ws.solve_ok
    panel.fields["length"].setText("not a number")
    panel.fields["length"].returnPressed.emit()
    assert ws.solve_ok and "無法計算" in panel.status_label.text()


def test_the_panel_has_radius_and_point_fields(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    editor.tool_actions["circle"].trigger()
    mouse.click(20, 20)
    mouse.click(30, 20)
    editor.tool_actions["select"].trigger()
    circle = ws.sketch.circles[0]
    ws.selection = [circle.id]
    editor.refresh()
    panel = editor.panel
    assert panel.form_mode == "circle" and panel.field_values()["radius"] == pytest.approx(10.0, abs=0.1)
    panel.fields["radius"].setText("12")
    panel.fields["radius"].returnPressed.emit()
    assert ws.sketch.circles[0].radius == pytest.approx(12.0)
    assert ws.sketch.constraints[-1].type == "radius"
    ws.selection = [circle.center]
    editor.refresh()
    assert panel.form_mode == "point" and set(panel.fields) == {"x", "y"}
    panel.fields["x"].setText("5")
    panel.fields["y"].setText("6")
    panel.fields["x"].returnPressed.emit()
    center = ws.sketch.get(circle.center)
    assert (center.x, center.y) == pytest.approx((5.0, 6.0))
    ws.selection = []
    editor.refresh()
    assert panel.form_mode is None


def test_a_line_being_drawn_shows_live_values_and_typed_ones_finish_it(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    editor.tool_actions["line"].trigger()
    mouse.click(10, 10)
    mouse.move(40, 50)
    panel = editor.panel
    assert panel.form_mode == "drawing_line"
    assert panel.field_values()["length"] == pytest.approx(50.0, abs=0.2)
    assert panel.field_values()["angle"] == pytest.approx(53.13, abs=0.2)
    mouse.move(70, 10)  # moving the mouse refreshes the live numbers
    assert panel.field_values()["length"] == pytest.approx(60.0, abs=0.2)
    panel.fields["length"].setText("20")
    panel.fields["angle"].setText("90")
    panel.fields["length"].returnPressed.emit()
    line = ws.sketch.lines[0]
    a, b = ws.sketch.get(line.p1), ws.sketch.get(line.p2)
    assert (b.x - a.x, b.y - a.y) == pytest.approx((0.0, 20.0), abs=1e-6)
    assert editor.tool.busy  # the chain continues from the new end


def test_shift_while_drawing_snaps_the_angle_in_the_real_window(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    editor.tool_actions["line"].trigger()
    mouse.click(10, 10)
    mouse._send(QEvent.Type.MouseMove, mouse.pos(40, 30), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.ShiftModifier)
    assert editor.tool.live()[1] == pytest.approx(30.0, abs=0.5)
    assert editor.tool.hint().kind == "angle"
    assert editor.renderer.info_actor.GetVisibility()
    assert editor.renderer.info_actor.GetInput().endswith("°")
    # without Shift the free angle comes back
    mouse.move(40, 30)
    assert editor.tool.live()[1] == pytest.approx(math.degrees(math.atan2(20, 30)), abs=0.5)


def test_every_dimension_type_has_an_icon_and_label():
    from shincad.gui import icons

    for dim_type in dm.VALUE_TYPES:
        assert dim_type in dm.TYPE_LABELS and dim_type in dm.UNITS
        assert not icons.icon(dim_type).isNull()
