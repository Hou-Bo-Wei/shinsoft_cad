"""Wave G: dimensions from a sketch to model geometry (real window, real mouse events)."""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch, rect_sketch_params  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.sketch.geometry2d import xy  # noqa: E402
from shincad.sketch.features import effective_sketch_data  # noqa: E402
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


def _answers(window, values):
    asked = []

    def ask(spec, existing):
        asked.append((spec.type, round(spec.value, 3)))
        return values.pop(0) if values else None

    window.sketch_editor.ask_value = ask
    return asked


def _draw_circle(window, mouse, centre, edge):
    window.sketch_editor.tool_actions["circle"].trigger()
    mouse.click(*centre)
    mouse.move(*edge)
    mouse.click(*edge)
    window.sketch_editor.tool_actions["select"].trigger()
    return window.sketch_editor.ws.sketch.circles[-1]


def _saved_sketch(window, feature_id):
    part = window.controller.part
    return Sketch.from_dict(effective_sketch_data(part.find(feature_id).params, part.resolved.get(feature_id)))


def test_hover_in_the_dimension_tool_highlights_model_geometry_apart_from_the_sketch(window, mouse):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    _draw_circle(window, mouse, (20, 5), (22, 5))
    editor.tool_actions["dimension"].trigger()
    mouse.move(40, 4)  # the block's right edge in the front view
    assert ws.hover is None and ws.hover_external is not None and ws.hover_external.kind == "line"
    assert ws.hover_external.label == "模型邊線"
    # it is drawn with the highlight layer, not as a sketch entity: nothing was added yet
    assert not ws.sketch.externals
    mouse.move(0, 0)
    assert ws.hover_external is not None and ws.hover_external.label == "原點"
    mouse.move(80, 80)
    assert ws.hover_external is None
    editor.on_escape()
    assert not ws.sketch.externals


def test_dimension_circle_centre_to_block_edges_then_the_circle_follows_the_block(window, mouse, qapp):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    circle = _draw_circle(window, mouse, (20, 5), (22, 5))
    asked = _answers(window, [15.0, 4.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(20, 5)  # the circle's centre ...
    assert editor.tool.picked == [circle.center]
    mouse.click(40, 3)  # ... and the block's vertical edge (x = 40): a linked reference is made
    assert len(ws.sketch.externals) == 1
    ext_id = next(iter(ws.sketch.externals))
    assert ws.sketch.externals[ext_id]["type"] == "edge"
    assert ws.sketch.get(ext_id).construction
    mouse.click(30, -6)  # empty space: place the dimension
    assert asked[0][0] == "distance" and asked[0][1] == pytest.approx(20.0, abs=0.5)
    centre = ws.sketch.get(circle.center)
    assert centre.x == pytest.approx(25.0, abs=1e-6) and centre.y == pytest.approx(5.0, abs=0.3)  # 15 from x = 40, same side
    # second dimension: to the top edge (z = 10)
    editor.tool_actions["dimension"].trigger()
    mouse.click(25, 5)
    mouse.click(10, 10)
    mouse.click(10, 20)
    assert asked[1][0] == "distance" and asked[1][1] == pytest.approx(5.0, abs=0.5)
    centre = ws.sketch.get(circle.center)
    assert (centre.x, centre.y) == pytest.approx((25.0, 6.0), abs=1e-6)
    assert len(ws.sketch.externals) == 2
    assert editor.confirm()
    sketch_id = window.controller.part.features[-1].id
    assert window.controller.part.statuses[sketch_id].state == "ok"
    # purple dashed styling is a render concern; the data side: references are stored in the file format
    stored = window.controller.part.find(sketch_id).params["sketch"]
    assert len(stored["externals"]) == 2 and stored["externals"][0]["source"]["type"] == "edge"

    # edit the block: the vertical edge moves from x = 40 to x = 70 and the top edge up to z = 14
    window.controller.execute(
        "feature_edit",
        {"part_id": window.controller.part_id, "feature_id": window.base_sketch,
         "params": {"sketch": Sketch.from_dict(rect_sketch_params(70.0, 30.0)["sketch"]).to_dict()}},
    )
    extrude = next(f for f in window.controller.part.features if f.type == "extrude")
    window.controller.execute(
        "feature_edit", {"part_id": window.controller.part_id, "feature_id": extrude.id, "params": {"depth": 14}}
    )
    assert window.controller.part.statuses[sketch_id].state == "ok", window.controller.part.statuses[sketch_id].message
    moved = _saved_sketch(window, sketch_id)
    point = moved.get(circle.center)
    assert (point.x, point.y) == pytest.approx((55.0, 10.0), abs=1e-6)
    # reopening the sketch shows it in the new place (the editor uses the followed geometry)
    assert editor.begin_edit(sketch_id)
    p = editor.ws.sketch.get(circle.center)
    assert (p.x, p.y) == pytest.approx((55.0, 10.0), abs=1e-6)
    editor.cancel(ask=False)


def test_angle_between_a_sketch_line_and_a_model_edge(window, mouse):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    editor.tool_actions["line"].trigger()
    mouse.click(5, 3)
    mouse.move(30, 6)
    mouse.click(30, 6)
    mouse.double_click(30, 6)
    editor.tool_actions["select"].trigger()
    line = ws.sketch.lines[-1]
    asked = _answers(window, [30.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(17, 4.5)
    assert editor.tool.picked == [line.id]
    mouse.click(35, 10)  # the top edge of the block: a horizontal model edge
    assert editor.tool.picked[1] in ws.sketch.externals
    assert editor.tool.spec is not None and editor.tool.spec.type == "angle"
    mouse.click(38, 14)
    assert asked and asked[0][0] == "angle"
    # the sector at the placement decides which of the two supplementary angles is shown
    assert min(asked[0][1], 180.0 - asked[0][1]) == pytest.approx(math.degrees(math.atan2(3, 25)), abs=1.0)
    a, b = xy(ws.sketch, line.p1), xy(ws.sketch, line.p2)
    angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0
    assert min(angle, 180.0 - angle) == pytest.approx(30.0, abs=1e-4)


def test_dimension_to_the_origin_and_a_vertex_and_nothing_left_over_when_cancelled(window, mouse):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    circle = _draw_circle(window, mouse, (12, 6), (14, 6))
    asked = _answers(window, [20.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(12, 6)
    mouse.click(0, 0)  # the part origin
    assert any(s["type"] == "origin" for s in ws.sketch.externals.values())
    mouse.click(6, 14)
    assert asked and asked[0][0] in ("distance", "hdistance", "vdistance")
    assert ws.sketch.constraints
    # a pick that is abandoned leaves no reference behind
    before = dict(ws.sketch.externals)
    editor.tool_actions["dimension"].trigger()
    mouse.click(12, 6)
    mouse.click(40, 10)  # the top-right vertex of the block
    assert len(ws.sketch.externals) > len(before)
    editor.on_escape()
    assert ws.sketch.externals == before


def test_deleting_a_reference_removes_its_dimensions(window, mouse):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    _draw_circle(window, mouse, (20, 5), (22, 5))
    _answers(window, [15.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(20, 5)
    mouse.click(40, 3)
    mouse.click(30, -6)
    (ext_id,) = ws.sketch.externals
    assert ws.sketch.constraints
    editor.tool_actions["select"].trigger()
    ws.selection = [ext_id]
    ws.delete_selected()
    assert not ws.sketch.externals and not ws.sketch.constraints


def test_shift_click_selects_model_geometry_for_constraints(window, mouse):
    from PySide6.QtCore import Qt

    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    editor.tool_actions["line"].trigger()
    mouse.click(5, 3)
    mouse.move(30, 6)
    mouse.click(30, 6)
    mouse.double_click(30, 6)
    editor.tool_actions["select"].trigger()
    line = ws.sketch.lines[-1]
    mouse.click(17, 4.5)
    assert ws.selection == [line.id]
    mouse.click(35, 10, Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier)
    assert len(ws.selection) == 2 and ws.selection[1] in ws.sketch.externals
    kinds = [name for name, _refs in ws.applicable_constraints(ws.selection)]
    assert "parallel" in kinds
    ws.add_constraint("parallel", tuple(ws.selection))
    a, b = xy(ws.sketch, line.p1), xy(ws.sketch, line.p2)
    assert abs(a[1] - b[1]) < 1e-6  # parallel to the horizontal top edge
    # references that nothing uses are dropped when the selection moves on
    mouse.click(60, 40)
    assert len(ws.sketch.externals) == 1  # the used one stays
