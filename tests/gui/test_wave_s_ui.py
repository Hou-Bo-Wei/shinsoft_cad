"""Wave S in the editor: trim / extend / offset tools on splines and ellipses, point-on-curve relation names,
the spline table and ellipse form of the property manager, and a linked converted ellipse edge.

The first half feeds synthetic pointers to the tools (no window); the second half drives the real main
window with real Qt mouse events on the secondary screen (see conftest).
"""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.gui.sketch.tools import Pointer, make_tool  # noqa: E402
from shincad.gui.sketch.workspace import SketchWorkspace  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from shincad.sketch import curve_ops  # noqa: E402
from shincad.sketch.errors import SketchError  # noqa: E402
from shincad.sketch.features import effective_sketch_data  # noqa: E402
from shincad.sketch.model import Ellipse, Sketch, Spline  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from test_sketch_editor import Mouse, _pump, _start  # noqa: E402

MM = 0.1


def P(x: float, y: float, **kw) -> Pointer:
    return Pointer((x, y), 8 * MM, MM, **kw)


def click(tool, x, y, **kw):
    pointer = P(x, y, **kw)
    tool.move(pointer)
    tool.press(pointer)
    tool.release(pointer)


def _ws() -> SketchWorkspace:
    return SketchWorkspace(Sketch(SketchPlane.named("front")))


def _tool(name, ws):
    return make_tool(name, ws, lambda spec, existing: None)


def _spline_with_cutters(ws: SketchWorkspace):
    spline_id, _points = ws.sketch.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10), (40, 0)])
    ws.sketch.add_line_xy(8, -10, 8, 20)
    ws.sketch.add_line_xy(33, -10, 33, 20)
    return spline_id


# -- trim, extend, offset tools -------------------------------------------------------------------------


def test_trim_tool_click_on_a_spline_between_two_lines_cuts_that_piece_out():
    ws = _ws()
    _spline_with_cutters(ws)
    tool = _tool("trim", ws)
    tool.move(P(20, 3))
    assert tool.preview() and len(tool.preview()[0]) > 5  # the part that goes is drawn
    click(tool, 20, 3)
    assert not tool.message
    assert len(ws.sketch.splines) == 2
    assert ws.solve_ok


def test_power_trim_drag_across_a_spline_and_an_ellipse():
    ws = _ws()
    ws.sketch.add_spline_xy([(0, 0), (10, 8), (20, 3), (30, 10), (40, 0)])
    ws.sketch.add_line_xy(8, -10, 8, 20)
    ws.sketch.add_line_xy(33, -10, 33, 20)
    ws.sketch.add_ellipse_xy((20, 40), (35, 40), (20, 48))
    ws.sketch.add_line_xy(-5, 40, 45, 40)
    tool = _tool("trim", ws)
    tool.press(P(14, -5))
    for y in (0, 6, 20, 30, 36):
        tool.drag(P(14, y))
    tool.release(P(14, 36))
    assert not tool.message
    assert len(ws.sketch.splines) == 2  # the spline lost its middle
    assert [e for e in ws.sketch.ellipses if e.partial]  # the full ellipse was cut open
    assert ws.solve_ok


def test_extend_tool_lengthens_a_spline_end_to_a_line_and_a_partial_ellipse():
    ws = _ws()
    spline_id, _points = ws.sketch.add_spline_xy([(0, 0), (10, 6), (20, 8)])
    ws.sketch.add_line_xy(27, -10, 27, 30)
    tool = _tool("extend", ws)
    tool.move(P(18, 8))
    assert tool.preview()
    click(tool, 18, 8)  # near the right end
    assert not tool.message
    spline = ws.sketch.get(spline_id)
    last = ws.sketch.get(spline.points[-1])
    assert last.x == pytest.approx(27.0, abs=1e-6)
    assert ws.solve_ok
    # a full ellipse has nothing to extend: the message says so
    ws2 = _ws()
    ws2.sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    tool = _tool("extend", ws2)
    click(tool, 14.142, 7.071)
    assert "延伸" in tool.message


def test_offset_tool_makes_a_spline_around_an_ellipse():
    ws = _ws()
    ellipse_id = ws.sketch.add_ellipse_xy((0, 0), (20, 0), (0, 10))
    tool = _tool("offset", ws)
    tool.options["distance"] = 3.0
    tool.options["chain"] = False
    click(tool, 14.142, 7.071)  # on the curve, away from its construction axes
    assert tool.source == [ellipse_id]
    assert tool.preview() and len(tool.preview()[0]) > 20
    click(tool, 30, 0)
    assert not tool.message
    (copy,) = ws.sketch.splines
    curve = curve_ops.pcurve_of(ws.sketch, copy.id)
    assert curve is not None and curve.closed
    assert max(p[0] for p in curve.polyline()) == pytest.approx(23.0, abs=0.02)
    assert ws.solve_ok


# -- relation names -------------------------------------------------------------------------------------


def test_point_on_a_spline_or_an_ellipse_is_named_after_its_target():
    ws = _ws()
    spline_id, _ = ws.sketch.add_spline_xy([(0, 0), (20, 15), (40, 0)])
    ellipse_id = ws.sketch.add_ellipse_xy((0, 40), (20, 40), (0, 50))
    on_spline = ws.sketch.add_point(20.0, 15.0)
    on_ellipse = ws.sketch.add_point(20.0, 40.0)
    from shincad.gui.sketch.relations import relation_label_for

    first = dict(ws.applicable_constraints([on_spline, spline_id]))
    assert "point_on" in first
    assert relation_label_for(ws.sketch, "point_on", (on_spline, spline_id)) == "點在雲形線上"
    second = dict(ws.applicable_constraints([on_ellipse, ellipse_id]))
    assert "point_on" in second
    assert relation_label_for(ws.sketch, "point_on", (on_ellipse, ellipse_id)) == "點在橢圓上"
    ws.add_constraint("point_on", (on_spline, spline_id))
    ws.add_constraint("point_on", (on_ellipse, ellipse_id))
    assert ws.solve_ok


def test_spline_end_on_a_circle_offers_tangent_and_a_free_end_explains():
    ws = _ws()
    circle_id, _centre = ws.sketch.add_circle_xy(0, 0, 10)
    spline_id, points = ws.sketch.add_spline_xy([(14, 0), (22, 8), (30, 3)])
    assert "tangent" not in dict(ws.applicable_constraints([spline_id, circle_id]))  # the end is not on the circle yet
    ws.add_constraint("point_on", (points[0], circle_id))
    assert "tangent" in dict(ws.applicable_constraints([spline_id, circle_id]))
    ws.add_constraint("tangent", (spline_id, circle_id))
    assert ws.solve_ok
    with pytest.raises(SketchError):
        far = _ws()
        c, _ = far.sketch.add_circle_xy(0, 0, 10)
        s, _ = far.sketch.add_spline_xy([(40, 0), (50, 8), (60, 3)])
        far.add_constraint("tangent", (s, c))


# -- the real window ---------------------------------------------------------------------------------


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


def _draw_spline(window, mouse, points):
    editor = window.sketch_editor
    editor.tool_actions["spline"].trigger()
    for u, v in points[:-1]:
        mouse.click(u, v)
    mouse.double_click(*points[-1])
    editor.tool_actions["select"].trigger()
    (spline,) = editor.ws.sketch.splines
    return spline


def test_spline_form_edits_points_closed_flag_and_tangent_weight(window, mouse):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    spline = _draw_spline(window, mouse, [(0, 0), (30, 20), (60, 0), (90, 15)])
    ws.selection = [spline.id]
    editor.refresh()
    panel = editor.panel
    assert panel.spline_box.isVisible() and panel.spline_table.rowCount() == 4
    assert panel.spline_table.columnCount() == 4
    assert float(panel.spline_table.item(1, 0).text()) == pytest.approx(30.0, abs=0.2)
    assert float(panel.spline_table.item(1, 1).text()) == pytest.approx(20.0, abs=0.2)
    # move the second through-point with the X / Y cells
    panel.spline_table.item(1, 0).setText("34")
    panel.spline_table.item(1, 1).setText("25")
    moved = ws.sketch.get(ws.sketch.get(spline.id).points[1])
    assert (moved.x, moved.y) == (pytest.approx(34.0), pytest.approx(25.0))
    # a tangent weight / angle on a point without a handle adds the handle
    assert not ws.sketch.get(spline.id).handle_of(2)
    panel.spline_table.item(2, 3).setText("0")
    spline_now = ws.sketch.get(spline.id)
    assert spline_now.handle_of(2)
    rows = ws.spline_rows(spline.id)
    assert rows[2]["angle"] == pytest.approx(0.0, abs=1e-6)
    panel.spline_table.item(2, 2).setText("2")
    assert ws.spline_rows(spline.id)[2]["weight"] == pytest.approx(2.0, rel=1e-6)
    assert ws.solve_ok
    # the closed toggle closes the curve (and opens it again)
    panel.spline_closed.setChecked(True)
    assert ws.sketch.get(spline.id).closed
    panel.spline_closed.setChecked(False)
    assert not ws.sketch.get(spline.id).closed
    # undo steps back one edit at a time
    before = len(ws.sketch.get(spline.id).points)
    editor.undo_action.trigger()
    assert len(ws.sketch.get(spline.id).points) == before
    # selecting something else hides the table
    ws.selection = []
    editor.refresh()
    assert not panel.spline_box.isVisible()


def test_ellipse_form_edits_centre_radii_and_angle(window, mouse):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    editor.tool_actions["ellipse"].trigger()
    mouse.click(30, 20)
    mouse.click(50, 20)
    mouse.click(30, 30)
    editor.tool_actions["select"].trigger()
    (ellipse,) = ws.sketch.ellipses
    ws.selection = [ellipse.id]
    editor.refresh()
    panel = editor.panel
    assert panel.form_mode == "ellipse" and set(panel.fields) == {"cx", "cy", "major", "minor", "angle"}
    values = panel.field_values()
    assert values["cx"] == pytest.approx(30.0, abs=0.2) and values["major"] == pytest.approx(20.0, abs=0.2)
    assert values["minor"] == pytest.approx(10.0, abs=0.2)
    panel.fields["cx"].setText("40")
    panel.fields["cx"].returnPressed.emit()
    assert ws.ellipse_values(ellipse.id)["cx"] == pytest.approx(40.0)
    panel.fields["major"].setText("25")
    panel.fields["major"].returnPressed.emit()
    assert ws.ellipse_values(ellipse.id)["major"] == pytest.approx(25.0)
    assert any(c.type == "distance" for c in ws.sketch.constraints)  # the radius is a dimension on the axis line
    panel.fields["angle"].setText("30")
    panel.fields["angle"].returnPressed.emit()
    assert ws.ellipse_values(ellipse.id)["angle"] == pytest.approx(30.0, abs=1e-6)
    assert ws.ellipse_values(ellipse.id)["major"] == pytest.approx(25.0)
    assert ws.solve_ok


def test_trim_a_spline_with_the_mouse_and_point_on_spline_in_the_menu(window, mouse):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    ws.sketch.add_spline_xy([(0, 0), (20, 16), (40, 6), (60, 20), (80, 0)])
    ws.sketch.add_line_xy(15, -10, 15, 30)
    ws.sketch.add_line_xy(65, -10, 65, 30)
    ws.solve()
    editor.refresh()
    editor.tool_actions["trim"].trigger()
    mouse.click(40, 6)
    assert len(ws.sketch.splines) == 2
    assert ws.solve_ok
    editor.tool_actions["select"].trigger()
    # a point on the remaining spline: the constraint list names it
    spline = ws.sketch.splines[0]
    spot = ws.sketch.add_point(0.0, -20.0)
    ws.selection = [spot, spline.id]
    editor.refresh()
    assert "點在雲形線上" in editor.panel.labels()


# -- linked converted ellipse edge ---------------------------------------------------------------------


def test_converted_ellipse_edge_stays_linked_to_the_cylinder(window, qapp):
    controller = window.controller
    base = Sketch(SketchPlane.named("top"))
    base.add_circle_xy(0, 0, 10)
    added = controller.execute(
        "feature_add", {"part_id": controller.part_id, "type": "sketch", "params": {"sketch": base.to_dict()}}
    )
    assert added.ok, added.message
    base_id = added.data["feature_id"]
    add_extrude(controller, base_id, 30)
    cut = Sketch(SketchPlane.named("front"))
    ids = [cut.add_point(*p) for p in [(-20, 10), (20, 30), (20, 40), (-20, 40)]]
    for i in range(4):
        cut.add_line(ids[i], ids[(i + 1) % 4])
    cut_sketch = controller.execute(
        "feature_add", {"part_id": controller.part_id, "type": "sketch", "params": {"sketch": cut.to_dict()}}
    )
    assert cut_sketch.ok, cut_sketch.message
    result = controller.execute(
        "feature_add",
        {
            "part_id": controller.part_id,
            "type": "extrude",
            "params": {"sketch": cut_sketch.data["feature_id"], "depth": 40, "end": "symmetric", "mode": "cut"},
        },
    )
    assert result.ok, result.message
    _pump(qapp)
    inclined = next(
        f for f in list_faces(controller.part.shape) if f.normal and 0.1 < abs(f.normal[0]) < 0.99 and abs(f.normal[2]) > 0.1
    )
    window.picker.click(Pick("face", inclined.index))
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active
    editor.tool_actions["convert_entities"].trigger()
    editor.panel.action_buttons["face"].click()
    editor.panel.action_buttons["apply"].click()
    ws = editor.ws
    assert len(ws.sketch.ellipses) == 1 and not ws.sketch.lines  # one ellipse, not a polyline copy
    (ellipse,) = ws.sketch.ellipses
    assert ellipse.id in ws.sketch.converted
    assert any(src["type"] == "edge" for src in ws.sketch.externals.values())
    before = ws.sketch.ellipse_geometry(ellipse)
    editor.tool_actions["select"].trigger()
    editor.confirm_action.trigger()
    converted = controller.part.features[-1]
    assert converted.type == "sketch"

    # the cylinder gets bigger: the converted ellipse follows on the rebuild
    wide = Sketch(SketchPlane.named("top"))
    wide.add_circle_xy(0, 0, 14.0)
    edit = controller.execute(
        "feature_edit", {"part_id": controller.part_id, "feature_id": base_id, "params": {"sketch": wide.to_dict()}}
    )
    assert edit.ok, edit.message
    part = controller.part
    followed = Sketch.from_dict(effective_sketch_data(part.find(converted.id).params, part.resolved.get(converted.id)))
    (new_ellipse,) = followed.ellipses
    assert followed.ellipse_geometry(new_ellipse).b == pytest.approx(before.b * 1.4, rel=1e-6)
    assert followed.ellipse_geometry(new_ellipse).a > before.a * 1.3
    assert math.isfinite(followed.ellipse_geometry(new_ellipse).a)
