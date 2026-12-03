"""Wave AI in the real app: the new sketch tools (slots, split, equation / intersection curves, picture, blocks)
and the 特徵 commands wrap, scale, flex and split line. Real Qt platform on the secondary screen."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSettings  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.sketch.editor import TOOL_INFO, TOOL_LAYOUT  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from test_sketch_editor import Mouse, _pump, _start  # noqa: E402

NEW_TOOLS = (
    "slot_center", "slot_arc3", "slot_arc_center", "split_entity", "equation_curve", "intersection_curve",
    "sketch_picture", "make_block", "insert_block", "edit_block", "explode_block",
)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    win = MainWindow(QSettings(str(tmp_path / "shincad.ini"), QSettings.Format.IniFormat))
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


def _png(color: str = "#3366cc", size: int = 40) -> bytes:
    image = QImage(size, size // 2, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(QByteArray(buffer.data()))


def _volume(window) -> float:
    return measure_volume(window.controller.part.shape).value


def _centered_block(window, qapp, w=40.0, h=30.0, depth=10.0) -> str:
    c = window.controller
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(-w / 2, -h / 2, w / 2, h / 2)
    result = c.execute("feature_add", {"part_id": c.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}})
    assert result.ok, result.message
    sid = result.data["feature_id"]
    add_extrude(c, sid, depth)
    _pump(qapp)
    return sid


# -- layout and icons ------------------------------------------------------------------------------------------


def test_new_sketch_tools_are_registered_with_icons_and_sit_in_dropdowns(window):
    editor = window.sketch_editor
    laid_out = {name for entry in TOOL_LAYOUT if entry for name in entry}
    for name in NEW_TOOLS:
        assert name in TOOL_INFO and name in editor.tool_actions, name
        assert name in laid_out, name  # in a drop-down group: no extra width on the 草圖 tab
        assert not editor.tool_actions[name].icon().isNull(), name
    assert all(len(entry) <= 4 for entry in TOOL_LAYOUT if entry)


def test_feature_commands_are_enabled_only_with_a_solid(window, qapp):
    tools = window.shape_tools
    assert len(tools.actions()) == 4 and all(not a.icon().isNull() for a in tools.actions())
    assert not any(a.isEnabled() for a in tools.actions())
    _centered_block(window, qapp)
    window._refresh_state()
    assert all(a.isEnabled() for a in tools.actions())
    insert = next(m.menu() for m in window.menuBar().actions() if m.text().startswith("插入"))
    shown = {a.text() for a in insert.actions()}
    assert {"包覆", "分割線", "比例縮放", "彎曲"} <= shown


# -- features through the property forms -------------------------------------------------------------------------


def test_scale_form_scales_the_body(window, qapp):
    _centered_block(window, qapp)
    before = _volume(window)
    assert window.shape_tools.insert_scale()
    panel = window.property_panel
    panel.set_field("factor", 2.0)
    assert panel.apply()
    _pump(qapp)
    assert _volume(window) == pytest.approx(before * 8, rel=1e-6)
    last = window.controller.part.features[-1]
    assert last.type == "scale" and window.feature_tree.selected_feature() is not None


def test_flex_form_bends_the_body(window, qapp):
    _centered_block(window, qapp, w=60.0, h=10.0, depth=4.0)
    assert window.shape_tools.insert_flex()
    panel = window.property_panel
    panel.set_field("axis", "x")
    panel.set_field("bend_axis", "z")
    panel.set_field("angle", 30.0)
    assert panel.apply()
    _pump(qapp)
    last = window.controller.part.features[-1]
    assert last.type == "flex"
    assert window.controller.part.statuses[last.id].state == "ok"


def test_wrap_and_split_line_forms_work_on_a_cylinder(window, qapp):
    c = window.controller
    disc = Sketch(SketchPlane.named("top"))
    disc.add_circle_xy(0, 0, 20.0)
    sid = c.execute("feature_add", {"part_id": c.part_id, "type": "sketch", "params": {"sketch": disc.to_dict()}}).data["feature_id"]
    add_extrude(c, sid, 60.0)
    label = Sketch(SketchPlane.named("front"))
    label.add_rectangle(-10, 25, 10, 35)
    lid = c.execute("feature_add", {"part_id": c.part_id, "type": "sketch", "params": {"sketch": label.to_dict()}}).data["feature_id"]
    _pump(qapp)
    from shincad.kernel.references import face_reference
    from shincad.kernel.topology import list_faces

    shape = c.part.shape
    face = next(f for f in list_faces(shape) if f.surface_type == "cylinder")
    ref = {"kind": "face", "selector": face_reference(shape, face.index)}
    before = _volume(window)
    window.feature_tree.select_feature(lid)
    assert window.shape_tools.insert_wrap()
    panel = window.property_panel
    panel.set_field("face", ref)
    panel.set_field("depth", 2.0)
    assert panel.apply()
    _pump(qapp)
    wrap = c.part.features[-1]
    assert wrap.type == "wrap" and c.part.statuses[wrap.id].state == "ok"
    assert _volume(window) > before + 100
    other = Sketch(SketchPlane.named("front"))
    other.add_rectangle(-10, 5, 10, 15)  # away from the embossed label
    oid = c.execute("feature_add", {"part_id": c.part_id, "type": "sketch", "params": {"sketch": other.to_dict()}}).data["feature_id"]
    _pump(qapp)
    window.feature_tree.select_feature(oid)
    assert window.shape_tools.insert_split_line()
    assert window.property_panel.apply(), window.property_panel.error_label.text()
    _pump(qapp)
    split = c.part.features[-1]
    assert split.type == "split_line" and c.part.statuses[split.id].state == "ok"


# -- sketch tools by mouse ---------------------------------------------------------------------------------------


def _tool(window, name: str) -> None:
    window.sketch_editor.set_tool(name)
    assert window.sketch_editor.tool_name == name


def test_center_slot_by_mouse(window, mouse):
    _start(window, "front")
    _tool(window, "slot_center")
    mouse.click(0, 0)
    mouse.click(15, 0)
    mouse.move(0, 4)
    mouse.click(0, 4)
    ws = window.sketch_editor.ws
    assert len(ws.sketch.arcs) == 2 and len([l for l in ws.sketch.lines if not l.construction]) == 2
    assert ws.solve_ok


def test_arc_slots_by_mouse(window, mouse):
    _start(window, "front")
    _tool(window, "slot_arc3")
    mouse.click(20, 0)
    mouse.click(0, 20)
    mouse.click(14.1, 14.1)
    ws = window.sketch_editor.ws
    assert not ws.sketch.arcs  # the width click is still to come
    mouse.move(15.5, 15.5)
    mouse.click(15.5, 15.5)
    assert len(ws.sketch.arcs) == 4 and ws.solve_ok
    ws.undo()
    _tool(window, "slot_arc_center")
    mouse.click(0, 0)
    mouse.click(20, 0)
    mouse.click(0, 20)
    mouse.click(24, 0)
    assert len(ws.sketch.arcs) == 4  # the first slot was undone
    assert ws.solve_ok


def test_split_entity_by_mouse(window, mouse):
    _start(window, "front")
    ws = window.sketch_editor.ws
    ws.add_line((0.0, 0.0), (40.0, 0.0))
    _tool(window, "split_entity")
    mouse.click(15, 0)
    assert len(ws.sketch.lines) == 2
    assert ws.solve_ok


def test_equation_curve_create_update_and_survive_confirm(window, mouse, qapp):
    _start(window, "front")
    editor = window.sketch_editor
    _tool(window, "equation_curve")
    editor.set_tool_option("expr", "5*sin(x*6)")
    editor.set_tool_option("start", 0.0)
    editor.set_tool_option("end", 60.0)
    editor._on_tool_action("create")
    ws = editor.ws
    curves = [e for e in ws.sketch.splines]
    assert len(curves) == 1 and ws.equation_source(curves[0].id)["expr"] == "5*sin(x*6)"
    assert editor.tool_name == "select"
    # update through the tool: the selected curve's equation is loaded
    _tool(window, "equation_curve")
    assert editor.tool.options["expr"] == "5*sin(x*6)"
    editor.set_tool_option("expr", "10*sin(x*6)")
    editor._on_tool_action("update")
    (curve,) = ws.sketch.splines
    assert ws.equation_source(curve.id)["expr"] == "10*sin(x*6)"
    # bad equations are reported, not raised
    _tool(window, "equation_curve")
    editor.set_tool_option("expr", "foo(")
    editor._on_tool_action("create")
    assert len(ws.sketch.splines) == 1
    assert editor.window.statusBar().currentMessage()  # the error is shown
    assert editor.confirm()
    _pump(qapp)
    stored = window.controller.part.features[-1]
    assert stored.params["sketch"]["externals"]


def test_intersection_curve_cuts_the_model(window, mouse, qapp):
    _centered_block(window, qapp)
    _start(window, "front")
    editor = window.sketch_editor
    _tool(window, "intersection_curve")
    editor._on_tool_action("create")
    ws = editor.ws
    assert len(ws.sketch.lines) >= 4
    assert all(ws.sketch.external_source(l.id)["type"] == "section" for l in ws.sketch.lines)
    assert editor.confirm()
    _pump(qapp)


def test_intersection_curve_without_a_model_says_so(window):
    _start(window, "front")
    editor = window.sketch_editor
    _tool(window, "intersection_curve")
    editor._on_tool_action("create")
    assert not editor.ws.sketch.entities
    assert "實體" in editor.window.statusBar().currentMessage()


def test_sketch_picture_is_stored_with_the_sketch_and_drawn(window, mouse, qapp):
    _start(window, "front")
    editor = window.sketch_editor
    editor.ws.ask_image = lambda: (_png(), "底圖")
    _tool(window, "sketch_picture")
    editor.tool.set_option("width", 80.0)
    editor._on_tool_action("add")
    ws = editor.ws
    (pid,) = ws.pictures
    assert ws.pictures[pid]["width"] == 80.0 and ws.pictures[pid]["height"] == pytest.approx(40.0)
    editor.refresh()
    assert editor.renderer._pictures[pid].actor.GetVisibility()
    editor.set_tool_option("opacity", 0.8)
    assert ws.pictures[pid]["opacity"] == 0.8
    mouse.click(30, 20)
    assert (ws.pictures[pid]["x"], ws.pictures[pid]["y"]) == pytest.approx((30, 20), abs=0.5)
    ws.sketch.add_line(ws.sketch.add_point(0, 0), ws.sketch.add_point(10, 0))
    assert editor.confirm()
    _pump(qapp)
    stored = window.controller.part.features[-1].params["sketch"]
    assert stored["pictures"] and len(stored["pictures"][0]["data"]) > 100


def test_blocks_make_insert_edit_and_explode(window, mouse, qapp):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    ws.add_rectangle((0.0, 0.0), (10.0, 6.0))
    ws.selection = [e.id for e in ws.sketch.lines]
    _tool(window, "make_block")
    editor.set_tool_option("name", "矩形零件")
    editor._on_tool_action("make")
    assert editor.tool_name == "select"
    (block_id,) = ws.blocks
    assert ws.blocks[block_id]["name"] == "矩形零件" and len(ws.instances) == 1
    # insert two more instances with a click each
    _tool(window, "insert_block")
    assert editor.tool.options["block"] == block_id
    editor.set_tool_option("angle", 90.0)
    mouse.click(40, 0)
    mouse.click(70, 0)
    assert len(ws.instances) == 3
    assert len(ws.sketch.expanded().lines) == 12
    # edit the block: a diagonal line inside it shows up in every instance
    _tool(window, "edit_block")
    mouse.click(10, 3)  # the right edge of the first instance
    assert ws.block_editing == block_id
    assert "編輯區塊" in ws.status_text()
    ws.add_line((0.0, 0.0), (10.0, 6.0))
    assert editor.confirm()  # 確認 closes the block, not the sketch
    assert ws.block_editing is None and editor.active
    assert len(ws.sketch.expanded().lines) == 15
    # abandoning keeps the old definition
    _tool(window, "edit_block")
    ws.selection = [ws.instances[next(iter(ws.instances))]["anchor"]]
    editor._on_tool_action("edit")
    ws.add_line((0.0, 0.0), (3.0, 3.0))
    assert editor.cancel()
    assert ws.block_editing is None and len(ws.sketch.expanded().lines) == 15
    # explode one instance
    _tool(window, "explode_block")
    mouse.click(73, 0)
    assert len(ws.instances) == 2
    assert len(ws.sketch.lines) == 5
    # the stored sketch keeps blocks and instances
    assert editor.confirm()
    _pump(qapp)
    stored = window.controller.part.features[-1].params["sketch"]
    assert stored["blocks"] and len(stored["instances"]) == 2


def test_block_instances_give_profiles_for_extrusion(window, mouse, qapp):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    ws.add_rectangle((0.0, 0.0), (10.0, 6.0))
    ws.selection = [e.id for e in ws.sketch.lines]
    ws.make_block(ws.selected_entities(), "r")
    block_id = next(iter(ws.blocks))
    ws.insert_block(block_id, 30.0, 0.0)
    assert editor.confirm()
    _pump(qapp)
    sketch_id = window.controller.part.features[-1].id
    add_extrude(window.controller, sketch_id, 5.0)
    _pump(qapp)
    assert _volume(window) == pytest.approx(2 * 10 * 6 * 5, rel=1e-6)
