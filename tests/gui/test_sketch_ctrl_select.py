"""Ctrl+click multi-select in the sketch editor (real window, real Qt mouse events).

SolidWorks users pick two items with Ctrl+click and then choose a relation in the PropertyManager.
These tests drive that gesture through the viewport's event filter.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.sketch.geometry2d import xy  # noqa: E402
from test_sketch_editor import Mouse, _pump, _start  # noqa: E402

CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    base = add_sketch(win.controller, "top")  # 40 x 30 rectangle
    add_extrude(win.controller, base, 10)
    win.base_sketch = base
    _pump(qapp, 4)
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


@pytest.fixture
def mouse(window, qapp):
    return Mouse(window, qapp)


def _line(window, mouse, a, b):
    """Draw one free line with the line tool and leave the line tool active (as a user would)."""
    window.sketch_editor.tool_actions["line"].trigger()
    mouse.click(*a)
    mouse.click(*b)
    window.sketch_editor.escape_action.trigger()  # ends the chain, the line tool stays active


def _labels(window):
    return window.sketch_editor.panel.labels()


def _ctrl_double_click(mouse, u, v):
    """What Qt delivers for the fast second click of a pair: double-click instead of press, then release."""
    mouse._send(QEvent.Type.MouseButtonDblClick, mouse.pos(u, v), mouse.LEFT, mouse.LEFT, CTRL)
    mouse.release(u, v, CTRL)


def test_ctrl_click_two_lines_offers_parallel_and_applying_it_works(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (0, 0.5), (30, 3))
    _line(window, mouse, (2, 8), (28, 20))
    editor.tool_actions["select"].trigger()
    first, second = ws.sketch.lines
    mouse.click(15, 1.75, CTRL)
    mouse.click(15, 14, CTRL)
    assert ws.selection == [first.id, second.id]
    assert "平行" in _labels(window)
    assert editor.panel.choose("平行")
    assert any(c.type == "parallel" for c in ws.sketch.constraints)


def test_ctrl_click_two_points_of_different_lines_offers_coincident(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (10, 10), (30, 12))
    _line(window, mouse, (10, 20), (30, 25))
    editor.tool_actions["select"].trigger()
    mouse.click(30, 12, CTRL)
    mouse.click(30, 25, CTRL)
    assert len(ws.selection) == 2
    assert "重合" in _labels(window)
    assert editor.panel.choose("重合")
    a, b = ws.sketch.lines
    assert xy(ws.sketch, a.p2) == pytest.approx(xy(ws.sketch, b.p2), abs=1e-6)


@pytest.mark.parametrize("tool", ["line", "rectangle", "circle", "arc"])
def test_ctrl_click_works_while_a_drawing_tool_is_idle(window, mouse, tool):
    """The tool stays active after a drawing; Ctrl+click must select, not draw a new shape."""
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (10, 10), (30, 12))
    _line(window, mouse, (10, 20), (30, 25))
    editor.tool_actions[tool].trigger()
    before = (len(ws.sketch.entities), len(ws.sketch.constraints))
    mouse.click(30, 12, CTRL)
    mouse.click(30, 25, CTRL)
    assert (len(ws.sketch.entities), len(ws.sketch.constraints)) == before  # nothing was drawn
    assert len(ws.selection) == 2
    assert "重合" in _labels(window)


def test_a_fast_second_ctrl_click_is_not_swallowed_as_a_double_click(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (10, 10), (30, 12))
    _line(window, mouse, (10, 14), (30, 16))
    editor.tool_actions["select"].trigger()
    first, second = ws.sketch.lines
    mouse.click(30, 12, CTRL)
    _ctrl_double_click(mouse, 30, 16)
    assert len(ws.selection) == 2, ws.selection
    assert {first.p2, second.p2} == set(ws.selection)


def test_ctrl_click_with_a_little_mouse_wobble_does_not_drag_the_geometry(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (10, 10), (30, 12))
    editor.tool_actions["select"].trigger()
    line = ws.sketch.lines[0]
    before = xy(ws.sketch, line.p2)
    mouse.press(30, 12, CTRL)
    mouse.move(30.4, 12.1, pressed=True)  # a few pixels at most
    mouse.release(30.4, 12.1, CTRL)
    assert xy(ws.sketch, line.p2) == pytest.approx(before, abs=1e-6)
    assert ws.selection == [line.p2]


def test_ctrl_click_on_a_relation_glyph_still_selects_the_line_below_it(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (10, 10), (30, 20))
    _line(window, mouse, (10, 30), (30, 40))
    editor.tool_actions["select"].trigger()
    first, second = ws.sketch.lines
    ws.add_constraint("parallel", (first.id, second.id))  # a glyph is drawn at the middle of each
    mouse.click(20, 15, CTRL)
    mouse.click(20, 35, CTRL)
    assert ws.selection == [first.id, second.id]


def test_ctrl_click_a_line_and_its_end_point_toggles_independently(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (10, 10), (30, 12))
    editor.tool_actions["select"].trigger()
    line = ws.sketch.lines[0]
    mouse.click(20, 11, CTRL)
    mouse.click(30, 12, CTRL)
    assert ws.selection == [line.id, line.p2]
    mouse.click(30, 12, CTRL)
    assert ws.selection == [line.id]
    mouse.click(20, 11, CTRL)
    assert ws.selection == []


def _circle(window, mouse, centre, edge):
    window.sketch_editor.tool_actions["circle"].trigger()
    mouse.click(*centre)
    mouse.move(*edge)
    mouse.click(*edge)


def test_ctrl_click_two_circles_offers_concentric_equal_and_tangent_rules(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _circle(window, mouse, (10, 20), (14, 20))
    _circle(window, mouse, (30, 20), (35, 20))
    editor.tool_actions["select"].trigger()
    mouse.click(14, 20, CTRL)
    mouse.click(35, 20, CTRL)
    labels = _labels(window)
    assert len(ws.selection) == 2
    assert {"同心", "相等", "相切"} <= set(labels), labels
    assert editor.panel.choose("同心")
    circles = ws.sketch.circles
    assert xy(ws.sketch, circles[0].center) == pytest.approx(xy(ws.sketch, circles[1].center), abs=1e-6)


def test_ctrl_click_a_circle_and_a_line_offers_tangent(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _circle(window, mouse, (20, 20), (24, 20))
    _line(window, mouse, (5, 30), (35, 32))
    editor.tool_actions["select"].trigger()
    mouse.click(24, 20, CTRL)
    mouse.click(20, 31, CTRL)
    assert "相切" in _labels(window)


def test_ctrl_click_collinear_is_offered_for_two_separate_lines(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (0, 14), (10, 15))
    _line(window, mouse, (20, 20), (30, 26))
    editor.tool_actions["select"].trigger()
    first, second = ws.sketch.lines
    mouse.click(5, 14.5, CTRL)
    mouse.click(25, 23, CTRL)
    assert "共線" in _labels(window)
    assert editor.panel.choose("共線")
    a, b = xy(ws.sketch, first.p1), xy(ws.sketch, first.p2)
    for end in (second.p1, second.p2):
        p = xy(ws.sketch, end)
        cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
        assert abs(cross) < 1e-6


def test_ctrl_click_arc_end_and_centre_points(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    editor.tool_actions["arc"].trigger()
    mouse.click(20, 20)
    mouse.click(30, 20)
    mouse.click(20, 30)
    editor.tool_actions["select"].trigger()
    arc = ws.sketch.arcs[0]
    mouse.click(*xy(ws.sketch, arc.center), CTRL)
    mouse.click(*xy(ws.sketch, arc.start), CTRL)
    assert ws.selection == [arc.center, arc.start]
    assert {"水平", "垂直"} <= set(_labels(window))


def test_ctrl_click_the_arc_itself_and_a_line(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    editor.tool_actions["arc"].trigger()
    mouse.click(20, 20)
    mouse.click(30, 20)
    mouse.click(20, 30)
    _line(window, mouse, (5, 5), (35, 6))
    editor.tool_actions["select"].trigger()
    arc = ws.sketch.arcs[0]
    mouse.click(20 + 10 * 0.7071, 20 + 10 * 0.7071, CTRL)  # on the arc
    mouse.click(20, 5.5, CTRL)
    assert ws.selection[0] == arc.id and len(ws.selection) == 2
    assert "相切" in _labels(window)


# -- model geometry without Shift ------------------------------------------------------------------


def test_ctrl_click_model_edge_and_a_sketch_line_offer_parallel(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (5, 3), (30, 6))
    editor.tool_actions["select"].trigger()
    line = ws.sketch.lines[-1]
    mouse.click(17, 4.5, CTRL)
    mouse.click(35, 10, CTRL)  # the block's top edge, no Shift
    assert len(ws.selection) == 2 and ws.selection[1] in ws.sketch.externals
    assert "平行" in _labels(window)
    assert editor.panel.choose("平行")
    a, b = xy(ws.sketch, line.p1), xy(ws.sketch, line.p2)
    assert abs(a[1] - b[1]) < 1e-6


def test_shift_click_still_selects_model_geometry(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (5, 3), (30, 6))
    editor.tool_actions["select"].trigger()
    mouse.click(17, 4.5)
    mouse.click(35, 10, SHIFT)
    assert len(ws.selection) == 2 and ws.selection[1] in ws.sketch.externals
    assert "平行" in _labels(window)


def test_ctrl_click_works_on_model_geometry_while_a_drawing_tool_is_idle(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (5, 3), (30, 6))
    mouse.click(17, 4.5, CTRL)  # the line tool is still active
    mouse.click(35, 10, CTRL)
    own = [ln for ln in ws.sketch.lines if not ws.sketch.is_external(ln.id)]
    assert len(own) == 1 and len(ws.selection) == 2
    assert "平行" in _labels(window)


def test_ctrl_click_model_vertex_and_a_sketch_point_offers_coincident(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (5, 3), (30, 6))
    editor.tool_actions["select"].trigger()
    line = ws.sketch.lines[-1]
    mouse.click(30, 6, CTRL)
    mouse.click(40, 10, CTRL)  # the block's top-right corner
    assert len(ws.selection) == 2
    assert "重合" in _labels(window)
    assert editor.panel.choose("重合")
    assert xy(ws.sketch, line.p2) == pytest.approx((40.0, 10.0), abs=1e-6)


def test_ctrl_hover_shows_model_geometry(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    mouse.move(35, 10)
    assert ws.hover_external is None  # nothing offered without a modifier
    mouse._send(QEvent.Type.MouseMove, mouse.pos(35, 10), mouse.NONE, mouse.NONE, CTRL)
    assert ws.hover_external is not None


def test_two_model_items_alone_offer_no_relation(window, mouse):
    """Both are fixed: a relation between them could only conflict."""
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    mouse.click(35, 10, CTRL)
    mouse.click(35, 0, CTRL)
    assert len(ws.selection) == 2
    assert _labels(window) == []


def test_selected_references_survive_the_panel_refresh_and_unused_ones_are_dropped(window, mouse):
    _start(window, "front")
    editor, ws = window.sketch_editor, window.sketch_editor.ws
    _line(window, mouse, (5, 3), (30, 6))
    editor.tool_actions["select"].trigger()
    mouse.click(17, 4.5, CTRL)
    mouse.click(35, 10, CTRL)
    assert len(ws.sketch.externals) == 1
    mouse.click(60, 40)  # empty space: the selection is cleared, the unused reference goes
    assert ws.selection == [] and not ws.sketch.externals
