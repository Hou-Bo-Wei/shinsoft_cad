"""Angle 0 / distance 0 in the real sketch editor: cross-sketch parallel, model-edge collinear, undo, save/open."""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.sketch.geometry2d import xy  # noqa: E402
from shincad.sketch.features import effective_sketch_data  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from test_sketch_editor import Mouse, _pump  # noqa: E402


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


def _line_sketch(p1, p2, plane="front") -> dict:
    sketch = Sketch(SketchPlane.named(plane))
    sketch.add_line_xy(*p1, *p2)
    return sketch.to_dict()


def _add_line_sketch(window, p1, p2) -> str:
    result = window.controller.execute(
        "feature_add",
        {"part_id": window.controller.part_id, "type": "sketch", "params": {"sketch": _line_sketch(p1, p2)}},
    )
    assert result.ok, result.message
    return result.data["feature_id"]


def _saved(window, feature_id) -> Sketch:
    part = window.controller.part
    return Sketch.from_dict(effective_sketch_data(part.find(feature_id).params, part.resolved.get(feature_id)))


def _own_lines(sketch: Sketch):
    return [ln for ln in sketch.lines if not sketch.is_external(ln.id)]


def _angle_of(sketch: Sketch, line) -> float:
    a, b = xy(sketch, line.p1), xy(sketch, line.p2)
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0


def _answers(window, values):
    asked = []

    def ask(spec, existing):
        asked.append((spec.type, round(spec.value, 3)))
        return values.pop(0) if values else None

    window.sketch_editor.ask_value = ask
    return asked


def test_angle_zero_to_a_line_of_another_sketch_stays_parallel_after_that_sketch_changes(window, mouse, tmp_path):
    first = _add_line_sketch(window, (0, 0), (30, 10))  # about 18.4 degrees
    second = _add_line_sketch(window, (10, 5), (10 + 10, 5 + 10 * math.tan(math.radians(70))))
    editor = window.sketch_editor
    assert editor.begin_edit(second)
    ws = editor.ws
    line = _own_lines(ws.sketch)[0]
    asked = _answers(window, [0.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(15, 5 + 5 * math.tan(math.radians(70)))
    assert editor.tool.picked == [line.id]
    mouse.click(15, 5)  # the other sketch's line, taken as a linked reference
    assert len(ws.sketch.externals) == 1 and editor.tool.spec.type == "angle"
    mouse.click(40, 30)
    assert asked and asked[0][0] == "angle"
    assert "角度 0° 已改為平行限制條件" in window.statusBar().currentMessage()
    types = [c.type for c in ws.sketch.constraints]
    assert types == ["parallel"], types
    assert _angle_of(ws.sketch, line) == pytest.approx(math.degrees(math.atan2(10, 30)), abs=1e-4)

    # Ctrl+Z reverts the conversion in one step, redo brings it back
    editor.undo_action.trigger()
    assert not editor.ws.sketch.constraints
    ws = editor.ws
    assert _angle_of(ws.sketch, _own_lines(ws.sketch)[0]) == pytest.approx(70.0, abs=0.5)
    editor.redo_action.trigger()
    ws = editor.ws
    assert [c.type for c in ws.sketch.constraints] == ["parallel"]

    assert editor.confirm()
    assert window.controller.part.statuses[second].state == "ok"
    # save / open keeps the relation
    path = window.controller.save(tmp_path / "parallel.shcad")
    window.controller.open(path)
    reopened = _saved(window, second)
    assert [c.type for c in reopened.constraints] == ["parallel"]
    assert _angle_of(reopened, _own_lines(reopened)[0]) == pytest.approx(math.degrees(math.atan2(10, 30)), abs=1e-4)

    # the other sketch changes: this line follows and stays parallel
    window.controller.execute(
        "feature_edit",
        {"part_id": window.controller.part_id, "feature_id": first, "params": {"sketch": _line_sketch((0, 0), (30, 25))}},
    )
    assert window.controller.part.statuses[second].state == "ok", window.controller.part.statuses[second].message
    moved = _saved(window, second)
    assert _angle_of(moved, _own_lines(moved)[0]) == pytest.approx(math.degrees(math.atan2(25, 30)), abs=1e-4)


def test_distance_zero_to_a_model_edge_is_collinear_and_follows_the_model(window, mouse, qapp):
    base = add_sketch(window.controller, "top")  # 40 x 30 rectangle
    extrude = add_extrude(window.controller, base, 10)
    _pump(qapp, 4)
    window.feature_tree.setCurrentItem(window.feature_tree.topLevelItem(0).child(2))  # front plane
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active
    ws = editor.ws
    editor.tool_actions["line"].trigger()
    mouse.click(5, 5)
    mouse.click(30, 5)
    editor.escape_action.trigger()
    editor.tool_actions["select"].trigger()
    line = ws.sketch.lines[-1]
    asked = _answers(window, [0.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(17, 5)
    mouse.click(20, 10)  # the block's top edge (z = 10)
    assert editor.tool.spec is not None and editor.tool.spec.type == "distance"
    mouse.click(50, 8)
    assert asked and asked[0][0] == "distance" and asked[0][1] == pytest.approx(5.0, abs=0.3)
    assert "共線限制條件" in window.statusBar().currentMessage()
    for end in (line.p1, line.p2):
        assert xy(ws.sketch, end)[1] == pytest.approx(10.0, abs=1e-6)
    assert not any(c.type == "distance" for c in ws.sketch.constraints)
    assert ws.solve_ok

    editor.undo_action.trigger()
    assert xy(editor.ws.sketch, line.p1)[1] == pytest.approx(5.0, abs=0.3)
    editor.redo_action.trigger()
    assert editor.confirm()
    sketch_id = window.controller.part.features[-1].id
    assert window.controller.part.statuses[sketch_id].state == "ok"

    # the block gets taller: the line rides on the new top edge
    window.controller.execute(
        "feature_edit", {"part_id": window.controller.part_id, "feature_id": extrude, "params": {"depth": 14}}
    )
    assert window.controller.part.statuses[sketch_id].state == "ok", window.controller.part.statuses[sketch_id].message
    moved = _saved(window, sketch_id)
    mine = _own_lines(moved)[0]
    assert xy(moved, mine.p1)[1] == pytest.approx(14.0, abs=1e-6) and xy(moved, mine.p2)[1] == pytest.approx(14.0, abs=1e-6)


def test_negative_distance_in_the_modify_box_is_refused_with_a_chinese_message(window, mouse):
    first = _add_line_sketch(window, (0, 0), (30, 0))
    assert window.sketch_editor.begin_edit(first)
    editor = window.sketch_editor
    ws = editor.ws
    _answers(window, [-4.0])
    editor.tool_actions["dimension"].trigger()
    mouse.click(15, 0)
    mouse.click(15, 10)  # place
    assert "不可為負值" in window.statusBar().currentMessage()
    assert not ws.sketch.constraints
