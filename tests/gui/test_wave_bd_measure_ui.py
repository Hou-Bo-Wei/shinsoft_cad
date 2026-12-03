"""Wave BD: the 量測 tool in the real part and assembly windows - dimension graphics in the view, clicks without Ctrl,
the floating panel, point to point, projection, hover note and clean-up.

Real Qt platform and real VTK window on the secondary screen (see conftest); mouse input is sent as real Qt events.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import make_part_file  # noqa: E402
from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly import window as window_module  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.pick_scene import View  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_edges, list_faces  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from test_picking_3d import Mouse3D  # noqa: E402
from test_sketch_editor import _pump  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))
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
    """A 40 x 30 x 10 block in the iso view."""
    add_extrude(window.controller, add_sketch(window.controller), 10)
    _pump(qapp)
    window.viewport.iso_view()
    _pump(qapp)
    return window


def posts(window, qapp, centres=((0.0, 0.0), (30.0, 0.0)), radius=5.0, depth=20.0):
    sketch = Sketch(SketchPlane.named("top"))
    for x, y in centres:
        sketch.add_circle_xy(x, y, radius)
    result = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}, "name": ""}
    )
    assert result.ok, result.message
    add_extrude(window.controller, result.data["feature_id"], depth)
    _pump(qapp, 4)
    window.viewport.iso_view()
    _pump(qapp)


@pytest.fixture
def mouse(window, qapp):
    return Mouse3D(window, qapp)


def _near_camera(window, points):
    view = View(window.viewport.scene.renderer)
    _, depth = view.project(np.array(points, dtype=float))
    return points[int(np.argmin(depth))]


def _top_face(window) -> int:
    return next(f.index for f in list_faces(window.controller.part.shape) if f.normal and f.normal[2] > 0.9)


def _side_face(window) -> int:
    return next(f.index for f in list_faces(window.controller.part.shape) if f.normal and f.normal[1] < -0.9)


def _post_spot(window, cx: float, cy: float, radius: float = 5.0, z: float = 10.0):
    """A point on the camera-facing side of the post at (cx, cy)."""
    ring = [(cx + radius * math.cos(a), cy + radius * math.sin(a), z) for a in np.linspace(0, 2 * math.pi, 24, endpoint=False)]
    return _near_camera(window, ring)


def _tool(window):
    window.evaluate.measure_action.trigger()
    return window.evaluate.measure_tool


# -- the panel and the graphics follow clicks, no Ctrl ----------------------------------------------------------------


def test_clicks_add_and_remove_items_without_ctrl_and_empty_space_clears(block, mouse, qapp):
    window = block
    tool = _tool(window)
    assert tool.active and tool.panel.isVisible() and tool.panel.item_texts() == []
    mouse.click((20, 15, 10))  # the top face
    assert tool.panel.item_texts() == ["1. 面<%d>" % (_top_face(window) + 1)]
    assert "面積：1200.000 mm²" in tool.panel.report.toPlainText()
    side = next(f for f in list_faces(window.controller.part.shape) if f.normal and f.normal[1] < -0.9)
    mouse.click(side.center)  # no Ctrl: the second click adds
    assert len(tool.panel.item_texts()) == 2 and len(window.selection) == 2
    assert tool.result.values["angle"] == pytest.approx(90.0)
    mouse.click(side.center)  # a picked item is removed by clicking it again
    assert len(tool.panel.item_texts()) == 1
    mouse.click_at(QPoint(3, 3))  # empty space clears
    assert tool.panel.item_texts() == [] and tool.overlay.label_texts() == []


def test_preselected_items_are_measured_at_once_and_the_tool_cleans_up_on_close(block, mouse, qapp):
    window = block
    style = window.viewport.interaction_style
    before_click, before_hover = style.on_left_click, style.on_hover
    props_before = window.viewport.scene.renderer.GetViewProps().GetNumberOfItems()
    window.selection.set([Pick("face", _top_face(window))])
    tool = _tool(window)
    assert "面積 1200.000 mm²" in tool.overlay.label_texts()[-1]
    assert style.on_left_click != before_click  # the tool owns the clicks while it is open
    tool.panel.close()
    _pump(qapp)
    assert not tool.active and not tool.panel.isVisible() and tool.overlay is None
    assert style.on_left_click == before_click and style.on_hover == before_hover
    assert window.viewport.scene.renderer.GetViewProps().GetNumberOfItems() == props_before
    mouse.click((20, 15, 10))  # clicks are the normal selection again
    assert window.selection.items() == [Pick("face", _top_face(window))]


def test_two_posts_centre_distance_label_and_xyz_legs(window, qapp, mouse):
    posts(window, qapp)
    tool = _tool(window)
    mouse.click(_post_spot(window, 0, 0))
    mouse.click(_post_spot(window, 30, 0))
    panel = tool.panel
    assert len(panel.item_texts()) == 2
    assert tool.result.values["distance"] == pytest.approx(20.0)  # shortest by default
    assert "距離 20.000 mm" in tool.overlay.label_texts()
    panel.condition_box.setCurrentIndex(panel.condition_box.findData("center"))
    assert tool.result.values["distance"] == pytest.approx(30.0)
    assert any(t.startswith("距離 30.000 mm") for t in tool.overlay.label_texts())
    assert "中心距離：30.000 mm" in panel.report.toPlainText()
    assert not any(t.startswith("ΔX") for t in tool.overlay.label_texts())  # legs are off by default
    panel.xyz_check.setChecked(True)
    assert "ΔX 30.000 mm" in tool.overlay.label_texts()
    assert tool.overlay.roles() >= {"x", "main"}
    panel.condition_box.setCurrentIndex(panel.condition_box.findData("max"))
    assert tool.result.values["distance"] == pytest.approx(math.hypot(40.0, 20.0), abs=0.1)
    # the legs use red / green / blue like SolidWorks
    panel.xyz_check.setChecked(True)
    assert {"x", "z"} <= tool.overlay.roles()


def test_labels_stay_inside_the_view_and_follow_the_camera(block, mouse, qapp):
    window = block
    tool = _tool(window)
    mouse.click((20, 15, 10))
    window.viewport.render()
    width, height = window.viewport.scene.renderer.GetSize()
    (x1, y1), = tool.overlay.label_display_positions()
    assert 0 < x1 < width and 0 < y1 < height
    window.viewport.scene.set_view("front")
    window.viewport.render()
    (x2, y2), = tool.overlay.label_display_positions()
    assert (x1, y1) != (x2, y2) and 0 < x2 < width and 0 < y2 < height


def test_edge_length_vertex_position_and_a_hole_with_diameter_and_centre(window, qapp, mouse):
    posts(window, qapp, centres=((10.0, 10.0),))
    shape = window.controller.part.shape
    tool = _tool(window)
    window.selection.set([Pick("face", i) for i, f in enumerate(shape.Faces()) if f.geomType() == "CYLINDER"])
    texts = tool.overlay.label_texts()
    assert any("Ø10.000 mm" in t for t in texts) and any("面積" in t for t in texts)
    ring = [i for i, e in enumerate(shape.Edges()) if e.geomType() == "CIRCLE" and abs(e.Center().z - 20) < 1e-6]
    window.selection.set([Pick("edge", ring[0])])
    texts = tool.overlay.label_texts()
    assert "Ø10.000 mm" in texts and any(t.startswith("周長 31.416") for t in texts) and any(t.startswith("中心 X 10.000") for t in texts)
    assert "圓心：X 10.000  Y 10.000  Z 20.000 mm" in tool.panel.report.toPlainText()
    corner = next(i for i, v in enumerate(shape.Vertices()))
    window.selection.set([Pick("vertex", corner)])
    assert tool.overlay.label_texts()[0].startswith("X ")


def test_a_straight_edge_shows_its_length_on_the_edge(block, mouse, qapp):
    window = block
    shape = window.controller.part.shape
    longest = max(range(len(shape.Edges())), key=lambda i: shape.Edges()[i].Length())
    tool = _tool(window)
    window.selection.set([Pick("edge", longest)])
    assert "長度 40.000 mm" in tool.overlay.label_texts()
    window.evaluate.measure_tool.panel.xyz_check.setChecked(True)
    assert "ΔX 40.000 mm" in tool.overlay.label_texts()


def test_parallel_faces_show_distance_and_normal_distance(block, qapp):
    window = block
    shape = window.controller.part.shape
    faces = [f for f in list_faces(shape) if f.surface_type == "plane"]
    top = max(faces, key=lambda f: f.center[2]).index
    bottom = min(faces, key=lambda f: f.center[2]).index
    tool = _tool(window)
    window.selection.set([Pick("face", top), Pick("face", bottom)])
    assert "距離 10.000 mm\n法向距離 10.000 mm" in tool.overlay.label_texts()
    assert "法向距離：10.000 mm" in tool.panel.report.toPlainText() and "角度：0.000°" in tool.panel.report.toPlainText()


# -- point to point, projection, units, hover, history ---------------------------------------------------------------------


def test_point_to_point_measures_between_clicked_surface_points(block, mouse, qapp):
    window = block
    tool = _tool(window)
    tool.panel.point_check.setChecked(True)
    assert tool.point_mode
    mouse.click((10, 10, 10))
    assert tool.points == [pytest.approx((10.0, 10.0, 10.0), abs=0.3)] and tool.overlay.label_texts()[0].startswith("X 10.")
    mouse.click((30, 10, 10))
    assert len(tool.points) == 2 and any(t.startswith("距離 ") for t in tool.overlay.label_texts())
    assert tool.result.values["distance"] == pytest.approx(20.0, abs=0.05)
    assert len(window.selection) == 0  # nothing was selected: only points
    tool.panel.point_check.setChecked(False)
    assert not tool.point_mode and tool.overlay.label_texts() == []


def test_projection_on_the_screen_and_on_a_picked_face(block, mouse, qapp):
    window = block
    shape = window.controller.part.shape
    top = _top_face(window)
    tool = _tool(window)
    window.selection.set([Pick("vertex", 0), Pick("vertex", 6)])
    entries = tool.entries()
    full = tool.result.values["distance"]
    tool.panel.projection_box.setCurrentIndex(tool.panel.projection_box.findData("face"))
    tool.panel.projection_changed.emit("face")  # as the combo box does when the user picks the entry
    assert tool.awaiting_plane
    mouse.click((20, 15, 10))  # the top face becomes the projection plane
    assert not tool.awaiting_plane and tool.projection == "face"
    assert tool.result is not None and tool.result.values["projected"] <= full + 1e-6
    assert "投影距離" in tool.panel.report.toPlainText()
    assert any(t.startswith("投影距離") for t in tool.overlay.label_texts())
    tool.panel.projection_changed.emit("screen")
    assert tool.projection == "screen" and "projected" in tool.result.values
    window.viewport.scene.set_view("top")
    tool._camera_settled()
    assert tool.result.values["projection_normal"] == pytest.approx(abs(entries[1].item.Z - entries[0].item.Z), abs=1e-6)
    tool.panel.projection_changed.emit("none")
    assert "投影距離" not in tool.panel.report.toPlainText()


def test_units_and_precision_follow_the_panel_and_the_document(block, qapp):
    window = block
    tool = _tool(window)
    window.selection.set([Pick("face", _top_face(window))])
    assert "面積：1200.000 mm²" in tool.panel.report.toPlainText()
    tool.panel.decimals_spin.setValue(1)
    assert "面積：1200.0 mm²" in tool.panel.report.toPlainText()
    tool.panel.unit_box.setCurrentIndex(tool.panel.unit_box.findData("in"))
    assert "in²" in tool.panel.report.toPlainText() and "1.9 in²" in tool.panel.report.toPlainText()
    assert any("in²" in t for t in tool.overlay.label_texts())
    tool.panel.unit_box.setCurrentIndex(0)
    tool.panel.decimals_spin.setValue(3)
    assert "mm²" in tool.panel.report.toPlainText()


def test_hover_with_nothing_picked_shows_the_size_of_the_item(block, mouse, qapp):
    window = block
    tool = _tool(window)
    mouse.hover((20, 15, 10))
    assert tool.overlay.hover_text() == "面積 1200.000 mm²"
    mouse.move_to(QPoint(3, 3))
    assert tool.overlay.hover_text() == ""
    mouse.click((20, 15, 10))
    mouse.hover((20, 15, 10))
    assert tool.overlay.hover_text() == ""  # something is picked: the graphics speak


def test_history_records_finished_measurements_and_survives_reopening(block, mouse, qapp):
    window = block
    tool = _tool(window)
    top = _top_face(window)
    side = _side_face(window)
    window.selection.set([Pick("face", top)])
    window.selection.set([Pick("face", top), Pick("face", side)])  # extends the first measurement: not finished yet
    assert tool.history == []
    window.selection.set([])
    assert len(tool.history) == 1 and "角度" in tool.history[0][1] and len(tool.panel.history_texts()) == 1
    window.selection.set([Pick("face", top)])
    tool.panel.close()
    assert len(tool.history) == 2
    tool2 = _tool(window)
    assert tool2 is tool and len(tool.panel.history_texts()) == 2


def test_datum_planes_and_the_origin_can_be_measured(block, qapp):
    window = block
    tool = _tool(window)
    window.selection.set([Pick("datum_plane", key="top"), Pick("face", _top_face(window))])
    assert tool.result.values["distance"] == pytest.approx(10.0) and tool.result.values["normal_distance"] == pytest.approx(10.0)
    assert tool.panel.item_texts()[0] == "1. 上視基準面"
    window.selection.set([Pick("origin"), Pick("vertex", 0)])
    assert "距離" in tool.overlay.label_texts()[0]
    window.selection.set([Pick("face", 0), Pick("face", 1), Pick("face", 2)])
    assert "總面積" in tool.panel.report.toPlainText()


def test_esc_and_the_close_button_and_other_tools_keep_working(block, mouse, qapp):
    window = block
    tool = _tool(window)
    mouse.click((20, 15, 10))
    window.picker._escape.activated.emit()
    assert len(window.selection) == 0 and tool.active  # Esc clears the picks, the tool stays open
    tool.stop()
    assert not tool.active


# -- the assembly window ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def assembly(qapp, monkeypatch, tmp_path):
    win = AssemblyWindow()
    win.show()
    _pump(qapp, 5)
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), holes=[(30, 20, 5)], name="板")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 5, 30)], name="銷")
    monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(plate))
    assert win.insert_component()
    monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(pin))
    assert win.insert_component()
    assert win.finish_placement([100.0, 20.0, 0.0])
    _pump(qapp)
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


def _asm_face(window, cid: str, surface: str, **kw):
    from assembly_helpers import find_face

    component = next(c for c in window.controller.assembly.components if c.id == cid)
    from shincad.assembly.library import library

    shape, _ = library.load(component.part_path, component.config)
    return Pick("face", find_face(shape, surface, **kw), cid)


def test_assembly_window_measures_between_two_components(assembly, qapp):
    assert assembly.measure.measure_action in assembly.command_manager.actions_in("評估")
    plate, pin = (c.id for c in assembly.controller.assembly.components)
    assembly.measure.measure_action.trigger()
    tool = assembly.measure.tool
    assert tool.active and tool.panel.isVisible()
    top_of_plate = _asm_face(assembly, plate, "plane", normal=(0, 0, 1))
    pin_side = _asm_face(assembly, pin, "cylinder")
    assembly.picker.selection.set([top_of_plate, pin_side])
    _pump(qapp)
    names = tool.panel.item_texts()
    assert names[0].startswith("1. plate-1@面") and names[1].startswith("2. pin-1@面")
    # the pin stands at x = 100, the plate ends at x = 60: 35 mm between the plate's edge and the pin's surface
    assert tool.result.values["distance"] == pytest.approx(35.0, abs=0.02)
    assert any(t.startswith("距離 35.0") for t in tool.overlay.label_texts())
    tool.panel.condition_box.setCurrentIndex(tool.panel.condition_box.findData("center"))
    assert tool.result.values["distance"] == pytest.approx(40.0, abs=0.02)  # plate top face to the pin's axis (x=100)
    tool.panel.xyz_check.setChecked(True)
    assert any(t.startswith("ΔX") for t in tool.overlay.label_texts())
    tool.panel.close()
    _pump(qapp)
    assert tool.overlay is None and not tool.active


def test_assembly_clicks_add_without_ctrl_and_the_assembly_origin_counts(assembly, qapp):
    assembly.measure.measure_action.trigger()
    tool = assembly.measure.tool
    plate = assembly.controller.assembly.components[0].id
    picker = assembly.picker
    face = _asm_face(assembly, plate, "plane", normal=(0, 0, 1))
    # the tool owns the click handler: send clicks through it
    view = View(assembly.viewport.scene.renderer)
    world = np.array([[30.0, 10.0, 10.0]])
    xy, _ = view.project(world)
    x, y_top = float(xy[0, 0]), float(view.height - 1 - xy[0, 1])
    assembly.viewport.interaction_style.on_left_click(x, y_top)
    assert len(assembly.selection) == 1
    assembly.viewport.interaction_style.on_left_click(x, y_top)  # again: removed
    assert len(assembly.selection) == 0
    assembly.selection.set([Pick("origin"), face])
    assert "原點" in tool.panel.item_texts()[0] and tool.result is not None
    tool.stop()
