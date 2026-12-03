"""Wave AG in the real windows: 剖面視角 (part and assembly), the colour analyses, 幾何檢查 and 量測 with arc conditions.

The windows run on the secondary screen without stealing focus (see conftest).
"""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from vtkmodules.util import numpy_support  # noqa: E402

from assembly_helpers import make_part_file  # noqa: E402
from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui, vtk_api as vtk  # noqa: E402
from shincad.gui.assembly import window as window_module  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.analysis_check import CheckIssue, CheckResult  # noqa: E402
from shincad.kernel.analysis_section import SectionPlane  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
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


def box_part(window, qapp, depth: float = 10.0, plane: str = "top"):
    """40 x 30 x depth box with a corner at the origin."""
    sketch_id = add_sketch(window.controller, plane)
    extrude_id = add_extrude(window.controller, sketch_id, depth)
    _pump(qapp, 4)
    return sketch_id, extrude_id


def circles_part(window, qapp, circles, radius=5.0, depth=20.0):
    """Cylinders standing on the top plane at the given (x, y) centres."""
    sketch = Sketch(SketchPlane.named("top"))
    for x, y in circles:
        sketch.add_circle_xy(x, y, radius)
    result = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}, "name": ""}
    )
    assert result.ok, result.message
    sketch_id = result.data["feature_id"]
    add_extrude(window.controller, sketch_id, depth)
    _pump(qapp, 4)
    return sketch_id


def grab(viewport) -> np.ndarray:
    """Pixels of the viewport's render window, row 0 = bottom (VTK order)."""
    viewport.render()
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(viewport._vtk_widget.GetRenderWindow())
    grabber.ReadFrontBufferOff()
    grabber.Update()
    image = grabber.GetOutput()
    width, height, _ = image.GetDimensions()
    return numpy_support.vtk_to_numpy(image.GetPointData().GetScalars()).reshape(height, width, -1).astype(int)


def pixel_at(viewport, world) -> np.ndarray:
    renderer = viewport.scene.renderer
    renderer.SetWorldPoint(world[0], world[1], world[2], 1.0)
    renderer.WorldToDisplay()
    x, y, _ = renderer.GetDisplayPoint()
    return grab(viewport)[int(round(y)), int(round(x))][:3]


# -- 剖面視角 in the part window ----------------------------------------------------------------------------------


def test_section_action_is_in_the_evaluate_tab_the_menu_and_the_hud(window):
    names = [a.text() for a in window.command_manager.actions_in("評估")]
    assert names == ["量測", "質量屬性", "剖面視角", "拔模分析", "底切分析", "曲率", "斑馬紋", "厚度分析", "幾何檢查", "靜態應力分析"]
    action = window.analysis.section_tools.action
    assert any(button.defaultAction() is action for button in window.hud.buttons)
    assert action.isCheckable() and not action.isEnabled()  # nothing to cut yet


def test_section_clips_the_model_caps_the_cut_and_does_not_touch_the_document(window, qapp):
    box_part(window, qapp, 10)
    before = [(f.id, repr(f.params)) for f in window.controller.part.features]
    tools = window.analysis.section_tools
    view = tools.view
    assert tools.action.isEnabled()
    tools.action.trigger()
    _pump(qapp)
    panel = tools.panel
    assert panel is not None and panel.groups[0].isChecked() and tools.action.isChecked()
    # plane 1 is the front plane (normal -Y) through the middle of the 40 x 30 x 10 box: a 40 x 10 cap
    assert len(view.planes) == 1 and view.planes[0].point()[1] == pytest.approx(15.0)
    assert view.cap_actor_count == 1 and view.cap_areas() == pytest.approx([400.0], rel=1e-6)
    for actor in window.viewport.scene.surface_actors + window.viewport.scene.edge_actors:
        assert actor.GetMapper().GetNumberOfClippingPlanes() == 1
    # the document is untouched
    assert [(f.id, repr(f.params)) for f in window.controller.part.features] == before
    assert not window.controller.session.can_undo or window.controller.undo_text() != ""


def test_section_really_removes_the_cut_half_from_the_picture(window, qapp):
    box_part(window, qapp, 10)
    viewport = window.viewport
    viewport.set_view("front")
    _pump(qapp, 3)
    background = pixel_at(viewport, (43.0, 0.0, 5.0))  # beside the model
    solid = pixel_at(viewport, (30.0, 0.0, 5.0))
    assert not np.allclose(solid, background, atol=12)
    tools = window.analysis.section_tools
    tools.view.set_planes([SectionPlane.standard("right", offset=20.0)])  # removes x > 20
    _pump(qapp, 2)
    assert np.allclose(pixel_at(viewport, (30.0, 0.0, 5.0)), pixel_at(viewport, (43.0, 0.0, 5.0)), atol=12)  # now empty
    assert np.allclose(pixel_at(viewport, (10.0, 0.0, 5.0)), solid, atol=40)  # the kept half is still shown
    tools.view.clear()
    _pump(qapp, 2)
    assert not np.allclose(pixel_at(viewport, (30.0, 0.0, 5.0)), background, atol=12)  # whole model again


def test_panel_edits_move_rotate_flip_and_add_planes(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis.section_tools
    tools.action.trigger()
    panel, view = tools.panel, tools.view
    first = panel.groups[0]
    first.reference.setCurrentIndex(first.reference.findData("top"))
    first.offset.setValue(5.0)
    assert view.planes[0].normal() == pytest.approx((0, 0, 1)) and view.cap_areas() == pytest.approx([1200.0])
    first.flip.setChecked(True)
    assert view.planes[0].normal() == pytest.approx((0, 0, -1))
    first.flip.setChecked(False)
    first.rotation_x.setValue(90.0)  # the top plane turned about X: it stands on the XZ plane now
    assert abs(view.planes[0].normal()[1]) == pytest.approx(1.0)
    first.rotation_x.setValue(0.0)
    second = panel.groups[1]  # a second plane switches on through the middle of the model
    second.setChecked(True)
    assert len(view.planes) == 2 and view.planes[1].point()[2] == pytest.approx(5.0)
    panel.groups[2].reference.setCurrentIndex(panel.groups[2].reference.findData("right"))
    panel.groups[2].setChecked(True)
    assert len(view.planes) == 3 and view.cap_actor_count == 3
    for actor in window.viewport.scene.surface_actors:
        assert actor.GetMapper().GetNumberOfClippingPlanes() == 3
    with pytest.raises(ValueError):
        view.set_planes([SectionPlane.standard("top")] * 4)
    panel.caps_check.setChecked(False)
    assert view.cap_actor_count == 0 and len(view.planes) == 3


def test_ok_keeps_the_section_cancel_undoes_it_and_the_button_toggles_it_off(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis.section_tools
    view = tools.view
    tools.action.trigger()
    tools.panel.reject()  # 取消 with nothing before: no section
    _pump(qapp)
    assert not view.active and not tools.action.isChecked() and tools.panel is None
    tools.action.trigger()
    tools.panel.groups[0].offset.setValue(10.0)
    tools.panel.accept()  # 確定: stays
    _pump(qapp)
    assert view.active and tools.action.isChecked() and tools.panel is None and not view.handle.visible
    tools.edit_action.trigger()  # reopen with the plane loaded
    assert tools.panel.groups[0].offset.value() == pytest.approx(10.0)
    tools.panel.groups[0].offset.setValue(2.0)
    tools.panel.reject()  # back to 10
    assert view.planes[0].offset == pytest.approx(10.0)
    tools.action.trigger()  # the toggle clears it
    assert not view.active and not tools.action.isChecked() and view.cap_actor_count == 0
    for actor in window.viewport.scene.surface_actors:
        assert actor.GetMapper().GetNumberOfClippingPlanes() == 0


def test_the_section_survives_model_edits(window, qapp):
    sketch_id, extrude_id = box_part(window, qapp, 10)
    tools = window.analysis.section_tools
    view = tools.view
    view.set_planes([SectionPlane.standard("right", offset=20.0)])
    assert view.cap_areas() == pytest.approx([300.0])  # 30 x 10
    result = window.controller.execute(
        "feature_edit", {"part_id": window.controller.part_id, "feature_id": extrude_id, "params": {"depth": 20}}
    )
    assert result.ok, result.message
    _pump(qapp, 4)
    assert view.active and view.cap_areas() == pytest.approx([600.0])  # rebuilt for the new depth
    for actor in window.viewport.scene.surface_actors + window.viewport.scene.edge_actors:
        assert actor.GetMapper().GetNumberOfClippingPlanes() == 1


def test_dragging_the_handle_moves_the_plane(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis.section_tools
    tools.action.trigger()
    panel, view = tools.panel, tools.view
    group = panel.groups[0]
    group.reference.setCurrentIndex(group.reference.findData("right"))
    group.offset.setValue(10.0)
    window.viewport.set_view("iso")
    _pump(qapp, 3)
    handle = view.handle
    assert handle.visible and handle.index == 0
    centre, tip = handle.arrow_ends()
    mid = tuple((a + b) / 2 for a, b in zip(centre, tip))
    x0, y0 = handle._display(mid)
    assert handle.distance_to_arrow(x0, y0) < 1.0 and handle.distance_to_arrow(x0 + 200, y0 + 200) > 50
    assert not handle.begin_drag(x0 + 200, y0 + 200)  # not on the arrow
    assert handle.begin_drag(x0, y0)
    x1, y1 = handle._display(tuple(m + 8.0 * n for m, n in zip(mid, view.planes[0].normal())))  # 8 mm along the normal
    handle.drag_to(x1, y1)
    assert view.planes[0].offset == pytest.approx(18.0, abs=0.3)
    assert group.offset.value() == pytest.approx(view.planes[0].offset)  # the panel follows the handle
    handle.drag_to(x1, y1, final=True)  # the same mouse position again: the plane stays where it is (fixed axis)
    handle.end_drag()
    assert not handle.dragging and view.planes[0].offset == pytest.approx(18.0, abs=0.3)
    assert view.cap_areas() == pytest.approx([300.0], rel=1e-3)


def test_dragging_the_handle_with_real_mouse_events(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis.section_tools
    tools.action.trigger()
    view = tools.view
    group = tools.panel.groups[0]
    group.reference.setCurrentIndex(group.reference.findData("right"))
    group.offset.setValue(10.0)
    window.viewport.set_view("iso")
    _pump(qapp, 3)
    handle = view.handle
    centre, tip = handle.arrow_ends()
    mid = tuple((a + b) / 2 for a, b in zip(centre, tip))
    widget = window.viewport.input_widget
    ratio = widget.devicePixelRatioF()

    def send(kind, x, y, button, buttons):
        pos = QPointF(x / ratio, widget.height() - 1 - y / ratio)
        QApplication.sendEvent(widget, QMouseEvent(kind, pos, widget.mapToGlobal(pos), button, buttons, Qt.KeyboardModifier.NoModifier))

    x0, y0 = handle._display(mid)
    x1, y1 = handle._display(tuple(m + 5.0 * n for m, n in zip(mid, view.planes[0].normal())))
    left = Qt.MouseButton.LeftButton
    send(QEvent.Type.MouseButtonPress, x0, y0, left, left)
    assert handle.dragging
    send(QEvent.Type.MouseMove, x1, y1, Qt.MouseButton.NoButton, left)
    send(QEvent.Type.MouseButtonRelease, x1, y1, left, Qt.MouseButton.NoButton)
    assert not handle.dragging and view.planes[0].offset == pytest.approx(15.0, abs=0.3)


# -- 剖面視角 in the assembly window -------------------------------------------------------------------------------


@pytest.fixture
def assembly(qapp, monkeypatch, tmp_path):
    win = AssemblyWindow()
    win._stale_check_enabled = False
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


def test_assembly_section_caps_each_component_in_its_own_colour(assembly, qapp):
    tools = assembly.section_tools
    assert tools.action in assembly.command_manager.actions_in("評估")
    view = tools.view
    assembly_plate, assembly_pin = (c.id for c in assembly.controller.assembly.components)
    colors = {cid: tuple(assembly.display._colors[cid]) for cid in (assembly_plate, assembly_pin)}
    assert colors[assembly_plate] != colors[assembly_pin]
    # a plane at x=30 cuts the plate only (60 x 40 x thickness, with the 5 mm hole centred on x=30), x=100 the pin only
    view.set_planes([SectionPlane.standard("right", offset=30.0)])
    assert view.cap_actor_count == 1 and view.cap_colors()[0] == pytest.approx(colors[assembly_plate])
    view.set_planes([SectionPlane.standard("right", offset=100.0)])
    assert view.cap_actor_count == 1 and view.cap_colors()[0] == pytest.approx(colors[assembly_pin])
    pin_cap = view.cap_areas()[0]
    assert pin_cap == pytest.approx(10.0 * 30.0, rel=0.02)  # the pin: diameter 10, height 30
    # both parts at once: two planes, each cutting one component
    view.set_planes([SectionPlane.standard("right", offset=30.0), SectionPlane.standard("right", offset=100.0)])
    assert sorted(view.cap_colors()) == sorted([colors[assembly_plate], colors[assembly_pin]])


def test_assembly_section_follows_a_moved_component(assembly, qapp):
    view = assembly.section_tools.view
    pin = assembly.controller.assembly.components[1].id
    view.set_planes([SectionPlane.standard("right", offset=100.0)])
    assert view.cap_actor_count == 1
    poses = assembly.display.poses()
    poses[pin][0, 3] += 50.0  # the pin moves out of the plane
    assembly.display.set_poses(poses)
    assert view.cap_actor_count == 0
    for _, surface, edges in assembly.display._items.values():
        assert surface.GetMapper().GetNumberOfClippingPlanes() == 1 and edges.GetMapper().GetNumberOfClippingPlanes() == 1
    poses[pin][0, 3] -= 50.0
    assembly.display.set_poses(poses)
    assert view.cap_actor_count == 1


def test_assembly_section_panel_toggles_with_the_action(assembly, qapp):
    tools = assembly.section_tools
    tools.action.trigger()
    _pump(qapp)
    assert tools.panel is not None and tools.view.active and tools.view.cap_actor_count >= 1
    tools.action.trigger()
    assert tools.panel is None and not tools.view.active


# -- colour analyses -----------------------------------------------------------------------------------------------


def surfaces_hidden(window) -> bool:
    return all(not actor.GetVisibility() for actor in window.viewport.scene.surface_actors)


def test_draft_analysis_colours_the_faces_and_counts_them(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis
    assert not surfaces_hidden(window)
    tools.actions["draft"].trigger()
    _pump(qapp)
    panel = tools.panel
    assert panel is not None and panel.windowTitle() == "拔模分析" and surfaces_hidden(window)
    assert tools.last_result.counts == {"positive": 1, "negative": 1, "requires": 4, "straddle": 0}
    assert panel.legend_texts() == ["正拔模：1 個面", "負拔模：1 個面", "需要拔模：4 個面", "跨立面：0 個面"]
    assert "需要拔模 4" in panel.result.text()
    assert tools.display.active and tools.display.actor in window.viewport.scene.overlay_actors
    panel.reverse.setChecked(True)  # the other way: the faces swap signs, still 1 / 1 / 4
    assert tools.last_result.direction == pytest.approx((0.0, 0.0, -1.0))
    panel.reverse.setChecked(False)
    panel.angle.setValue(0.0)
    assert tools.last_result.angle == 0.0
    # the colours really are in the picture: the top face is green (positive), the walls yellow
    window.viewport.set_view("iso")
    _pump(qapp, 3)
    top = pixel_at(window.viewport, (20.0, 15.0, 10.0))
    assert top[1] > top[0] and top[1] > top[2]  # green dominates
    panel.close()  # 關閉 gives the normal shading back
    _pump(qapp)
    assert not surfaces_hidden(window) and not tools.display.active and tools.mode is None
    assert not tools.actions["draft"].isChecked()


def test_pull_direction_can_come_from_the_selected_face_and_only_one_analysis_runs(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis
    shape = window.controller.part.shape
    side = max((f for f in list_faces(shape) if f.surface_type == "plane"), key=lambda f: f.center[0])
    tools.actions["draft"].trigger()
    panel = tools.panel
    panel.direction.setCurrentIndex(panel.direction.count() - 1)  # 所選的面…
    assert "請先選取" in panel.result.text()
    window.selection.set([Pick("face", index=side.index)])
    assert tools.last_result.direction == pytest.approx(tuple(side.normal), abs=1e-6)
    tools.actions["zebra"].trigger()  # another analysis replaces it
    assert tools.mode == "zebra" and not tools.actions["draft"].isChecked() and tools.display.kind == "zebra"
    assert tools.panel.windowTitle() == "斑馬紋"
    tools.actions["zebra"].trigger()  # clicking it again switches it off
    assert tools.mode is None and not tools.display.active and not surfaces_hidden(window)


def test_undercut_analysis_panel(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis
    tools.actions["undercut"].trigger()
    assert tools.panel.windowTitle() == "底切分析" and tools.last_result.counts["undercut"] == 0
    assert any("方向 1" in text for text in tools.panel.legend_texts())
    tools.stop()


def test_zebra_stripes_follow_the_view_and_curvature_shows_its_range(window, qapp):
    circles_part(window, qapp, [(0.0, 0.0)], radius=10.0, depth=20.0)
    tools = window.analysis
    tools.actions["zebra"].trigger()
    _pump(qapp)
    before = tools.display.zebra_values()
    assert len(before) > 50 and before.max() - before.min() > 1.0
    window.viewport.scene.renderer.GetActiveCamera().Azimuth(40.0)
    _pump(qapp, 2)
    after = tools.display.zebra_values()
    assert not np.allclose(before, after)
    tools.panel.stripes.setValue(30)
    assert tools.display.zebra_stripes == 30.0
    tools.actions["curvature"].trigger()
    assert tools.panel.windowTitle() == "曲率" and tools.display.bar is not None
    assert "色階範圍" in tools.panel.result.text()
    values = np.concatenate([f.values[np.isfinite(f.values)] for f in tools.last_result])
    assert values.max() == pytest.approx(0.05, abs=1e-6)  # the wall of a radius 10 cylinder: mean curvature 1 / (2 R)
    tools.panel.kind.setCurrentIndex(tools.panel.kind.findData("max"))
    assert max(np.nanmax(f.values) for f in tools.last_result) == pytest.approx(0.1, abs=1e-6)
    tools.stop()
    assert tools.display.bar is None


def test_thickness_analysis_finds_the_thin_plate_and_goes_stale_after_an_edit(window, qapp):
    box_part(window, qapp, 2.0)  # a 40 x 30 x 2 plate
    tools = window.analysis
    tools.actions["thickness"].trigger()
    _pump(qapp)
    panel = tools.panel
    assert panel.windowTitle() == "厚度分析" and tools.display.bar is not None and tools.display.kind == "thickness"
    assert "最薄處約 2.000 mm" in panel.result.text()
    assert "100.0%" not in panel.result.text() and "低於目標厚度 2 mm" in panel.result.text()
    panel.target.setValue(5.0)  # recoloured at once, without a new ray cast
    assert "低於目標厚度 5 mm" in panel.result.text()
    thin = float(panel.result.text().split("；")[1].split("%")[0])
    assert 30.0 < thin < 95.0  # the two big faces are thin, the four 2 mm-wide... edges are not
    _, extrude_id = None, [f.id for f in window.controller.part.features if f.type == "extrude"][0]
    assert window.controller.execute(
        "feature_edit", {"part_id": window.controller.part_id, "feature_id": extrude_id, "params": {"depth": 30}}
    ).ok
    _pump(qapp, 4)
    assert not tools.display.active and "重新計算" in panel.result.text()
    panel.run_button.click()
    assert tools.display.active and "最薄處約 30.000 mm" in panel.result.text() or "最薄處約 3" in panel.result.text()
    tools.stop()


def test_analysis_and_section_work_together(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis
    tools.section_tools.view.set_planes([SectionPlane.standard("right", offset=20.0)])
    tools.actions["draft"].trigger()
    overlay = tools.display.actor
    assert overlay.GetMapper().GetNumberOfClippingPlanes() == 1  # the coloured model is cut like the plain one
    assert tools.section_tools.view.cap_actor_count == 1
    tools.stop()
    assert not surfaces_hidden(window)
    for actor in window.viewport.scene.surface_actors:
        assert actor.GetMapper().GetNumberOfClippingPlanes() == 1


# -- 幾何檢查 ---------------------------------------------------------------------------------------------------


def test_geometry_check_dialog_lists_and_selects_problems(window, qapp):
    box_part(window, qapp, 10)
    tools = window.analysis
    assert tools.check_geometry()
    dialog = tools.check_dialog
    assert "通過" in dialog.summary.text() and dialog.texts() == []
    # a result with problems: the list shows them, choosing one selects the face or edge
    dialog.show_result(
        CheckResult(
            valid=False,
            issues=[
                CheckIssue("invalid_face", "face", 2, "面 3 無效"),
                CheckIssue("free_edge", "edge", 5, "邊 6 只屬於一個面"),
                CheckIssue("tiny_edge", "edge", 7, "邊 8 長度只有 0.001 mm"),
            ],
            faces=6,
            edges=12,
        )
    )
    assert len(dialog.texts()) == 3 and "無效的面：面 3 無效" == dialog.texts()[0]
    dialog.list.setCurrentRow(1)
    assert window.selection.items() == [Pick("edge", index=5)]
    dialog.list.setCurrentRow(0)
    assert window.selection.items() == [Pick("face", index=2)]
    dialog.filter.setCurrentIndex(dialog.filter.findData("tiny_edge"))
    assert dialog.texts() == ["過短的邊：邊 8 長度只有 0.001 mm"]
    dialog.close()


# -- 量測 with arc conditions ----------------------------------------------------------------------------------


def test_measure_dialog_switches_between_shortest_centre_and_longest_distance(window, qapp):
    circles_part(window, qapp, [(0.0, 0.0), (30.0, 0.0)], radius=5.0, depth=20.0)
    shape = window.controller.part.shape
    round_faces = [i for i, f in enumerate(shape.Faces()) if f.geomType() == "CYLINDER"]
    assert len(round_faces) == 2
    window.selection.set([Pick("face", index=i) for i in round_faces])
    evaluate = window.evaluate
    evaluate.measure_action.trigger()
    dialog = evaluate.measure_dialog
    assert dialog is not None and dialog.condition() == "min" and "最短距離：20.000 mm" in dialog.report.toPlainText()
    assert not dialog.radios["center"].isHidden()
    dialog.radios["center"].setChecked(True)
    text = dialog.report.toPlainText()
    assert "中心距離：30.000 mm" in text and "ΔX：30.000 mm" in text and "點 1" in text
    dialog.radios["max"].setChecked(True)
    assert "最長距離：44.7" in dialog.report.toPlainText()
    # one item: no conditions, the size and the centre
    window.selection.set([Pick("face", index=round_faces[0])])
    evaluate.measure_action.trigger()
    assert dialog.radios["min"].isHidden() and "半徑：5.000 mm" in dialog.report.toPlainText()
    dialog.close()


def test_a_selected_face_or_datum_plane_can_be_the_reference(window, qapp):
    sketch_id, _ = box_part(window, qapp, 10)
    tools = window.analysis.section_tools
    view = tools.view
    shape = window.controller.part.shape
    top = max((f for f in list_faces(shape) if f.surface_type == "plane"), key=lambda f: f.center[2])
    tools.action.trigger()
    panel = tools.panel
    group = panel.groups[0]
    group.reference.setCurrentIndex(group.reference.findData("selected"))
    assert "請先選取" in window.statusBar().currentMessage() and not view.active  # nothing selected: no plane yet
    window.selection.set([Pick("face", index=top.index)])
    group.reference.setCurrentIndex(group.reference.findData("front"))
    group.reference.setCurrentIndex(group.reference.findData("selected"))  # chosen again with the face selected
    group.offset.setValue(-4.0)  # 4 mm below the face, i.e. into the part
    assert view.active and view.planes[0].normal() == pytest.approx(tuple(top.normal), abs=1e-6)
    assert view.planes[0].point()[2] == pytest.approx(6.0)
    assert view.cap_areas() == pytest.approx([1200.0])
    # a datum plane works the same way
    window.selection.set([Pick("datum_plane", key="right")])
    group.reference.setCurrentIndex(group.reference.findData("front"))
    group.reference.setCurrentIndex(group.reference.findData("selected"))
    assert view.planes[0].normal() == pytest.approx((1.0, 0.0, 0.0))
    panel.reject()
