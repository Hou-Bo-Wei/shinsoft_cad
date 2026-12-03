"""Wave AK in the real app: windows inside the screen, task pane icon tabs, 1280 px CommandManager, units in the remaining
panels, lighting, section view in 另存影像 and in picking, naming. Real Qt windows on the secondary screen (see conftest)."""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QScrollArea, QWidget  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.core import doc_props  # noqa: E402
from shincad.gui import file_ui, image_export, window_fit  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.scroll_stack import ScrollStack  # noqa: E402
from shincad.gui.task_pane import TaskPane  # noqa: E402
from shincad.gui.unit_spin import UnitLabel, UnitSpinBox, unit_text  # noqa: E402
from shincad.kernel.analysis_section import SectionPlane  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 6) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture(autouse=True)
def never_ask_to_save(monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)


@pytest.fixture
def window(qapp):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    win.close()
    _pump(qapp)


@pytest.fixture
def assembly(qapp):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.show()
    _pump(qapp, 5)
    yield win
    win.close()
    _pump(qapp)


@pytest.fixture
def drawing(qapp):
    win = DrawingWindow()
    win.show()
    _pump(qapp, 5)
    yield win
    win.close()
    _pump(qapp)


@pytest.fixture
def block(window, qapp):
    sketch_id = add_sketch(window.controller)
    feature_id = add_extrude(window.controller, sketch_id, 10)
    _pump(qapp)
    window.feature_id = feature_id
    return window


def _inside_a_screen(widget: QWidget) -> bool:
    frame = widget.frameGeometry()
    screen = QGuiApplication.screenAt(frame.center())
    return screen is not None and screen.availableGeometry().contains(frame)


# -- 1. window sizing ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", ["window", "assembly", "drawing"])
def test_main_windows_fit_a_1280_by_720_screen_and_open_inside_their_screen(fixture, request, qapp):
    win = request.getfixturevalue(fixture)
    hint = win.minimumSizeHint()
    assert hint.width() <= 1280 and hint.height() <= 700, hint  # the tall left-pane panels used to force 800-1100 px
    _pump(qapp, 6)
    assert _inside_a_screen(win), (win.frameGeometry(), win.screen().availableGeometry())


def test_a_drawing_with_views_still_fits_the_screen(drawing, qapp, tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drawing"))
    from drawing_helpers import make_dimensioned_plate

    drawing.controller.new(str(make_dimensioned_plate(tmp_path / "plate.shcad")))
    assert drawing.run("view_standard_add", {"scale": 1.0}).ok
    _pump(qapp, 8)
    assert drawing.minimumSizeHint().height() <= 700, drawing.minimumSizeHint()  # the properties form was 638 px tall
    assert _inside_a_screen(drawing)


@pytest.mark.parametrize("make", [MainWindow, AssemblyWindow, DrawingWindow])
def test_a_window_larger_than_the_screen_is_cut_down_to_it(make, qapp):
    win = make()
    try:
        win.resize(4000, 3000)  # what a restored geometry from a bigger monitor looks like
        win.show()
        _pump(qapp, 8)
        assert _inside_a_screen(win), (win.frameGeometry(), win.screen().availableGeometry())
    finally:
        win.close()
        _pump(qapp)


def test_fitted_geometry_shrinks_and_moves_a_frame_into_the_area():
    area = QRect(0, 0, 1280, 680)
    assert window_fit.fitted_geometry(QRect(100, 100, 600, 400), area) == QRect(100, 100, 600, 400)  # already inside: untouched
    assert window_fit.fitted_geometry(QRect(100, 100, 1500, 900), area) == QRect(0, 0, 1280, 680)
    assert window_fit.fitted_geometry(QRect(1000, 500, 600, 400), area) == QRect(680, 280, 600, 400)
    assert window_fit.fitted_geometry(QRect(-50, -20, 600, 400), area) == QRect(0, 0, 600, 400)


def test_dialogs_open_inside_the_screen(window, qapp, monkeypatch):
    from shincad.gui.assembly.mass_dialog import MassPropertiesDialog
    from shincad.gui.design_table_dialog import DesignTableDialog
    from shincad.gui.material_ui import MaterialDialog
    from shincad.gui.options_dialog import OptionsDialog

    host = window.productivity
    dialogs = [
        OptionsDialog(host.store.options, doc_props.get_properties(window.controller.document), window),
        MassPropertiesDialog(window),
        DesignTableDialog(window.controller, window),
        MaterialDialog(window.controller, window),
    ]
    for dialog in dialogs:
        dialog.resize(5000, 4000)
        dialog.show()
        _pump(qapp, 6)
        assert _inside_a_screen(dialog), (type(dialog).__name__, dialog.frameGeometry())
        assert dialog.minimumSizeHint().height() <= 640, type(dialog).__name__
        dialog.close()
        dialog.deleteLater()


def test_scroll_stack_keeps_the_stack_api_on_the_panels(qapp):
    stack = ScrollStack()
    tall, other = QWidget(), QWidget()
    for panel in (tall, other):
        layout_label = QLabel("tall", panel)
        layout_label.setMinimumHeight(900)
        panel.setMinimumHeight(900)
    first = stack.addWidget(tall)
    stack.addWidget(other)
    assert first == 0 and stack.count() == 2
    assert stack.currentWidget() is tall and stack.indexOf(other) == 1 and stack.widget(1) is other
    stack.setCurrentWidget(other)
    assert stack.currentWidget() is other and stack.currentIndex() == 1
    assert stack.minimumSizeHint().height() < 300  # the pages scroll: the stack no longer asks for 900 px
    stack.removeWidget(tall)
    assert stack.count() == 1 and stack.indexOf(tall) == -1 and tall.parent() is None
    stack.insertWidget(0, tall)
    assert stack.indexOf(tall) == 0 and stack.currentWidget() in (tall, other)
    scrolls = stack.findChildren(QScrollArea)
    assert len(scrolls) == 2


def test_the_left_panels_scroll_in_the_assembly_and_part_windows(window, assembly):
    stack = assembly.left_stack
    assert isinstance(stack, ScrollStack)
    for panel in (assembly.mate_panel, assembly.route_panel, assembly.explode_panel, assembly.af_panel):
        assert stack.indexOf(panel) >= 0
        assert isinstance(panel.parentWidget().parentWidget(), QScrollArea)
    assert stack.currentWidget() is assembly.tree  # the tree scrolls by itself: not wrapped
    assert isinstance(window.left_pane.property_stack, ScrollStack)


# -- 2. task pane --------------------------------------------------------------------------------------------------------


def test_task_pane_is_one_narrow_icon_column_with_tooltips(qapp):
    pane = TaskPane()
    for name in ("AI 助手", "設計庫", "最近文件", "文件復原", "自訂分頁"):
        pane.add_tab(name, QLabel(name))
    pane.resize(400, 300)
    assert pane.tab_names() == ["AI 助手", "設計庫", "最近文件", "文件復原", "自訂分頁"]
    buttons = pane.strip.buttons
    assert [b.toolTip() for b in buttons] == pane.tab_names()
    assert all(not b.icon().isNull() for b in buttons)  # the unknown name gets a letter icon
    assert pane.collapsed_width() <= 44
    assert pane.strip.sizeHint().height() <= 5 * 40 + 12  # one column, nothing to scroll
    pane.expand("設計庫")
    assert pane.expanded and pane.current_name() == "設計庫" and buttons[1].isChecked() and not buttons[0].isChecked()
    buttons[1].click()  # the open tab again closes it
    assert not pane.expanded and not any(b.isChecked() for b in buttons)
    buttons[2].click()
    assert pane.expanded and pane.stack.currentIndex() == 2
    assert pane.expand("不存在") is False


def test_task_pane_of_the_windows_fits_an_800_px_height(window, assembly, qapp):
    for win in (window, assembly):
        pane = win.task_pane
        assert pane.strip.sizeHint().height() <= 200
        assert pane.strip.height() >= pane.strip.sizeHint().height()  # fully shown: no cut labels or arrows
        assert all(b.toolTip() for b in pane.strip.buttons)
    assert "設計庫" in assembly.task_pane.tab_names()


# -- 3. CommandManager at 1280 px ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", ["window", "assembly", "drawing"])
def test_every_command_tab_shows_its_button_text_at_1280_px(fixture, request, qapp):
    win = request.getfixturevalue(fixture)
    win.resize(1280, 720)
    _pump(qapp, 8)
    manager = win.command_manager
    assert manager.width() >= 1270
    for tab in manager.tab_names():
        manager.set_current_tab(tab)
        _pump(qapp, 2)
        assert manager.mode_of(tab)[0] is True, (tab, manager.mode_of(tab))  # text under the icons, full size


def test_nothing_was_dropped_from_the_crowded_tabs(window, assembly, drawing):
    sketch = window.command_manager.actions_in("草圖")
    for name, action in window.sketch_editor.tool_actions.items():
        if name != "select":
            assert action in sketch, name
    assert window.sketch_editor.grid_action in sketch and window.sketch_editor.relations_action in sketch
    assembled = {a.text() for a in assembly.command_manager.actions_in("組合件")}
    for text in ("插入零組件", "結合", "移動零組件", "旋轉零組件", "干涉檢查", "動作研究", "旋轉馬達", "碰撞偵測"):
        assert any(text in t for t in assembled), text
    for action in (
        assembly.explode_action, assembly.explode_toggle_action, assembly.explode_animate_action, assembly.collision_stop_action,
        assembly.bom_action, assembly.mass_action, assembly.cut_action, assembly.hole_action, assembly.pattern_linear_action,
        assembly.pattern_circular_action, assembly.pattern_feature_action, assembly.mirror_action, assembly.fastener_action,
        assembly.curve_action,
    ):
        assert action in assembly.command_manager.actions_in("組合件")
    drawn = drawing.command_manager.actions_in("工程圖")
    for action in (
        drawing.model_view_action, drawing.standard_action, drawing.projected_action, drawing.section_action, drawing.detail_action,
        drawing.aux_view_action, drawing.aligned_section_action, drawing.broken_out_action, drawing.break_view_action,
        drawing.crop_action, drawing.dimension_action, drawing.model_items_action, drawing.center_mark_action,
        drawing.centerline_action, drawing.note_action, drawing.balloon_action, drawing.bom_action, drawing.harness_action,
        drawing.flat_view_action,
    ):
        assert action in drawn


# -- 4. units ------------------------------------------------------------------------------------------------------------


def _ips():
    return doc_props.DocumentProperties().units.preset("IPS")


def test_unit_spin_box_shows_and_takes_the_document_units_while_value_stays_mm(qapp):
    units = {"now": _ips()}
    box = UnitSpinBox("length", lambda: units["now"])
    box.setRange(-1000.0, 1000.0)
    box.setDecimals(3)
    box.setValue(25.4)
    assert box.value() == pytest.approx(25.4) and box.text() == "1.000 in"
    box.lineEdit().setText("0.25 in")
    box.interpretText()
    assert box.value() == pytest.approx(6.35)  # not rounded to 0.1 mm
    box.lineEdit().setText('2 1/2"')
    box.interpretText()
    assert box.value() == pytest.approx(63.5)
    box.lineEdit().setText("10mm")
    box.interpretText()
    assert box.value() == pytest.approx(10.0)
    units["now"] = doc_props.DocumentProperties().units  # back to millimetres
    box.refresh_text()
    assert box.text() == "10.000 mm" and box.suffix().strip() == "mm"
    box.set_kind("angle")
    box.setValue(45.0)
    assert box.text().startswith("45.000") and box.value() == 45.0
    plain = UnitSpinBox(None)
    plain.setRange(0, 10)
    plain.setValue(2.5)
    assert "in" not in plain.text() and plain.value() == 2.5


def test_unit_labels_follow_the_document_units(qapp):
    units = {"now": _ips()}
    label = UnitLabel("爆炸距離（mm）", lambda: units["now"])
    assert label.text() == "爆炸距離（in）"
    units["now"] = doc_props.DocumentProperties().units
    label.refresh_text()
    assert label.text() == "爆炸距離（mm）"
    assert unit_text("旋轉 (度)", _ips()) == "旋轉 (度)" and unit_text("寬度 (mm)", _ips()) == "寬度 (in)"


def test_property_panel_number_lists_use_the_document_units(block, qapp):
    block.productivity.set_unit_system("IPS")
    panel = block.property_panel
    # translate (dx, dy, dz) of a body move: stored in mm, shown in inches
    field = panel._number_list_field("translate", [25.4, 50.8, 0.0], "dx, dy, dz", size=3, units=_length_units(block))
    assert field.widget.text() == "1, 2, 0"
    assert field.read() == [25.4, 50.8, 0.0]  # untouched: exactly what it was given
    field.widget.setText("1, 1in, 0.5")
    assert field.read() == pytest.approx([25.4, 25.4, 12.7])
    fillet = panel._number_list_field("radii", [2.54], "r", units=_length_units(block))
    assert fillet.widget.text() == "0.1"
    points = panel._points3_field("pieces", [[25.4, 0.0, 0.0]], _length_units(block))
    assert points.widget.text() == "1, 0, 0" and points.read() == [[25.4, 0.0, 0.0]]
    points.widget.setText("2, 0, 0")
    assert points.read() == [[50.8, 0.0, 0.0]]
    holes = panel._points_field("points", [[25.4, 12.7]], _length_units(block))
    assert holes.widget.edit.toPlainText() == "1, 0.5" and holes.read() == [[25.4, 12.7]]
    holes.widget.append(25.4, 25.4)
    assert holes.widget.edit.toPlainText().splitlines()[-1] == "1, 1"
    assert holes.read() == [[25.4, 12.7], [25.4, 25.4]]
    block.productivity.set_unit_system("MMGS")
    assert panel._number_list_field("translate", [25.4, 0.0, 0.0], "dx", size=3).widget.text() == "25.4, 0, 0"


def _length_units(window):
    from shincad.gui import units_ui

    return units_ui.length_units(window.controller)


def test_a_vector_that_is_a_direction_stays_unitless(block):
    block.productivity.set_unit_system("IPS")
    panel = block.property_panel
    holder = panel._make_field("shut_off", "pull_direction", {"type": "array"}, [0.0, 0.0, 1.0])
    assert holder.widget.text() == "0, 0, 1"  # a direction: no conversion
    position = panel._make_field("forming_tool", "position", {"type": "array"}, [25.4, 0.0, 0.0])
    assert position.widget.text() == "1, 0, 0"  # a position: inches


def test_dimension_double_click_edit_uses_the_document_units(block, qapp, monkeypatch):
    from shincad.gui.sketch.inline_edit import InlineValueBox

    block.productivity.set_unit_system("IPS")
    overlay = block.dimension_overlay
    assert overlay.show_for(block.feature_id) >= 1
    item = overlay.label_for("param:depth").item
    assert item.text == "0.394"
    seen = {}

    def fake_exec(box, pos):
        seen["text"], seen["unit"] = box.edit.text(), box.unit_label.text()
        box.edit.setText("1")  # one inch
        box.apply()
        return box.answer()

    monkeypatch.setattr(InlineValueBox, "exec_at", fake_exec)
    assert overlay.edit(item)
    assert seen == {"text": "0.3937007874", "unit": "in"}
    assert block.controller.part.find(block.feature_id).params["depth"] == pytest.approx(25.4)
    overlay.hide()


def test_assembly_forms_show_the_document_units(assembly, qapp):
    assembly.productivity.set_unit_system("IPS")
    mate = assembly.mate_panel
    mate.value_spin.setValue(25.4)
    mate._type = "distance"
    mate._update_options()
    assert mate.value_spin.kind == "length" and "1.000" in mate.value_spin.text() and "in" in mate.value_spin.suffix()
    assert "（in）" in mate.value_label.text()
    mate._type = "angle"
    mate._update_options()
    assert mate.value_spin.kind == "angle" and "（度）" in mate.value_label.text()
    mate._type = "gear"
    mate._update_options()
    assert mate.value_spin.kind is None
    explode = assembly.explode_panel
    explode.distance_spin.setValue(50.8)
    explode.distance_spin.refresh_text()
    assert explode.distance_spin.text().startswith("2.00") and explode.distance_spin.value() == pytest.approx(50.8)
    af = assembly.af_panel
    af.spacing_spin.setValue(25.4)
    af.spacing_spin.refresh_text()
    assert af.spacing_spin.text().startswith("1.0") and af.spacing_spin.value() == pytest.approx(25.4)
    assert af.angle_spin.kind == "angle" and af.diameter_spin.kind == "length"
    route = assembly.route_panel
    route.clearance_spin.setValue(25.4)
    route.clearance_spin.refresh_text()
    assert route.clearance_spin.suffix().strip() == "in" and route.clearance_spin.value() == pytest.approx(25.4)
    labels = [lab.text() for lab in af.findChildren(UnitLabel)]
    assert any("(in)" in text for text in labels) and not any("(mm)" in text for text in labels)


def test_assembly_forms_stay_in_millimetres_by_default(assembly):
    assert assembly.route_panel.clearance_spin.suffix().strip() == "mm"  # the old " mm" suffix is kept for millimetre documents
    assembly.explode_panel.distance_spin.setValue(12.5)
    assert assembly.explode_panel.distance_spin.value() == 12.5


def test_drawing_forms_and_dimension_text_use_the_drawing_units(drawing, qapp, tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drawing"))
    from drawing_helpers import make_dimensioned_plate

    plate = make_dimensioned_plate(tmp_path / "plate.shcad")
    drawing.controller.new(str(plate))
    assert drawing.run("view_standard_add", {"scale": 1.0}).ok
    assert drawing.run("dimension_import_model", {}).ok
    drawing.productivity.set_unit_system("IPS")
    _pump(qapp)
    texts = [p.text for p in drawing.controller.render().prims if p.kind == "text"]
    assert any("3.94" in t or "0.39" in t for t in texts), texts  # millimetres would read 100 / 10
    from shincad.gui.drawing import forms_w

    panel = drawing.properties
    spin = forms_w._spin(panel, "tol_upper", 2.54, -1000.0, 1000.0)
    assert isinstance(spin, UnitSpinBox) and spin.kind == "length" and spin.value() == pytest.approx(2.54)
    assert spin.text().startswith("0.1") and spin.suffix().strip() == "in"
    angle = forms_w._spin(panel, "angle", 45.0, -360.0, 360.0, 1, "°")
    assert angle.kind == "angle" and angle.value() == 45.0
    drawing.productivity.set_unit_system("MMGS")


# -- 5. lighting ---------------------------------------------------------------------------------------------------------


def _sphere_picture(preset: str | None, color: str | None = None) -> np.ndarray:
    import cadquery as cq

    from shincad.core.appearance import LookSet, _Spec
    from shincad.gui.scene import Scene

    scene = Scene()
    spec = _Spec().apply({"preset": preset}) if preset else _Spec()
    if color:
        spec = spec.apply({"color": color})
    scene.show_shape(cq.Workplane("XY").sphere(20).val(), looks=LookSet(spec.look(), {}))
    scene.set_view("iso")
    scene.fit()
    options = image_export.ImageOptions(160, 160, "white", 1)
    return image_export.render_image_array(scene, options)[:, :, :3].astype(float)


def _sphere_pixels(picture: np.ndarray) -> np.ndarray:
    covered = np.any(picture < 250, axis=2)
    return picture[covered]


def test_scene_has_a_light_kit_and_metal_is_not_near_black(qapp):
    from shincad.gui.scene import Scene

    scene = Scene()
    assert scene.renderer.GetLights().GetNumberOfItems() >= 4  # key, fill, head and back lights
    for preset, floor in (("metal", 90.0), ("brushed_metal", 90.0), ("chrome", 110.0), ("plastic", 60.0)):
        pixels = _sphere_pixels(_sphere_picture(preset, "#8a8f98" if preset == "plastic" else None))
        assert len(pixels) > 1000
        assert pixels.mean() > floor, (preset, pixels.mean())  # metals used to render close to black
    glass = _sphere_pixels(_sphere_picture("glass"))
    assert glass.mean() > 150  # translucent over the white background
    default = _sphere_pixels(_sphere_picture(None))
    assert 90 < default.mean() < 235  # the default grey part is neither washed out nor dark
    assert default.std(axis=0).mean() > 12  # and has a light-to-dark gradient instead of one flat tone


# -- 6. section view in 另存影像 and picking --------------------------------------------------------------------------------


def test_save_image_includes_the_section_caps(block, qapp, tmp_path, monkeypatch):
    window = block
    seen = {}
    real = image_export.render_image

    def spy(scene, path, options=None, extra_actors=()):
        seen["extra"] = list(extra_actors)
        return real(scene, path, options, extra_actors)

    from shincad.gui import appearance_ui

    monkeypatch.setattr(appearance_ui, "render_image", spy)
    assert window.appearance.export_image(str(tmp_path / "plain"), image_export.ImageOptions(120, 90, "white", 1))
    assert seen["extra"] == [] or all(a not in window.analysis.section_tools.view.export_actors() for a in seen["extra"])
    view = window.analysis.section_tools.view
    view.set_planes([SectionPlane.standard("right", offset=20.0)])
    _pump(qapp, 2)
    caps = view.export_actors()
    assert caps and view.cap_actor_count == 1
    assert window.appearance.export_image(str(tmp_path / "cut"), image_export.ImageOptions(120, 90, "white", 1))
    assert all(cap in seen["extra"] for cap in caps)
    # the picture itself: the cut-away half is gone, the cap closes the kept half
    options = image_export.ImageOptions(200, 150, "white", 1)
    with_caps = image_export.render_image_array(window.viewport.scene, options, extra_actors=caps)
    without = image_export.render_image_array(window.viewport.scene, options)
    assert not np.array_equal(with_caps, without)
    view.clear()
    _pump(qapp, 2)
    whole = image_export.render_image_array(window.viewport.scene, options)
    assert (whole[:, :, :3] < 250).any(axis=2).sum() > (with_caps[:, :, :3] < 250).any(axis=2).sum()  # half the model is gone


def _top_down_scene():
    import vtk

    from shincad.gui.pick_scene import PickScene, View
    from shincad.kernel.primitives import make_box

    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(400, 300)
    renderer = vtk.vtkRenderer()
    window.AddRenderer(renderer)
    camera = renderer.GetActiveCamera()
    camera.SetFocalPoint(20, 15, 5)
    camera.SetPosition(20, 15, 500)
    camera.SetViewUp(0, 1, 0)
    camera.SetParallelProjection(True)
    camera.SetParallelScale(40.0)
    camera.SetClippingRange(1.0, 3000.0)
    scene = PickScene()
    scene.set_model(make_box(40, 30, 10))
    return window, scene, View(renderer)


def _pixel(view, world):
    xy, _ = view.project(np.array([world], dtype=float))
    return float(xy[0, 0]), float(xy[0, 1])


def test_picking_ignores_what_the_section_view_cuts_away():
    from shincad.gui.selection import Pick

    window, scene, view = _top_down_scene()
    centre = _pixel(view, (20, 15, 10))
    assert scene.pick(view, *centre) == Pick("face", 5)  # the top face
    corner = scene.pick(view, *_pixel(view, (0, 0, 10)))
    assert corner.kind == "vertex"
    # a section that removes everything above z = 5 (the side its normal points to)
    scene.cut_provider = lambda: [(np.array([0.0, 0.0, 5.0]), np.array([0.0, 0.0, 1.0]))]
    picked = scene.pick(view, *centre)
    assert picked is not None and picked.kind == "face" and picked.index != 5  # the face below the cut shows through
    corner = scene.pick(view, *_pixel(view, (0, 0, 10)))
    assert corner.kind == "vertex" and scene._vertices[corner.index][2] == pytest.approx(0.0)  # not the cut-away top corner
    hit = scene.face_point(view, *centre)
    assert hit is not None and hit[1][2] == pytest.approx(0.0)
    scene.cut_provider = lambda: [(np.array([0.0, 0.0, 5.0]), np.array([0.0, 0.0, -1.0]))]  # now the bottom half is cut
    assert scene.pick(view, *centre) == Pick("face", 5)
    scene.cut_provider = None
    assert scene.pick(view, *centre) == Pick("face", 5)
    del window


def test_the_pickers_read_the_section_planes_of_their_viewport(window, assembly, qapp):
    box = add_extrude(window.controller, add_sketch(window.controller), 10)
    assert box
    _pump(qapp)
    assert window.picker.scene.cut_provider() == []
    window.analysis.section_tools.view.set_planes([SectionPlane.standard("right", offset=20.0)])
    (origin, normal), = window.picker.scene.cut_provider()
    assert origin[0] == pytest.approx(20.0) and abs(normal[0]) == pytest.approx(1.0)
    window.analysis.section_tools.view.clear()
    assert window.picker.scene.cut_provider() == []
    assert assembly.picker.scene.cut_provider() == []


# -- 7. naming and the S bar ---------------------------------------------------------------------------------------------


def test_cut_list_items_use_the_solidworks_zh_tw_name():
    from shincad.core import cutlist

    row = cutlist.CutListRow(3, 4, "方管 40x40x3", 100.0, 90.0, 90.0)
    assert row.name == "除料清單項目3(4)"


def test_s_bar_buttons_are_wide_enough_for_every_name(qapp):
    from PySide6.QtGui import QAction, QFontMetrics

    from shincad.gui.s_toolbar import MAX_BUTTON_WIDTH, SToolbar

    bar = SToolbar()
    names = ["線性複製排列", "智慧型尺寸", "疊層拉伸填料/基材", "刪除", "異型孔精靈"]
    actions = [QAction(name, bar) for name in names]
    bar.populate("part", [(f"a{i}", action) for i, action in enumerate(actions)])
    bar.show()
    _pump(qapp, 3)
    for action_id, button in bar.buttons.items():
        text = button.defaultAction().text()
        need = QFontMetrics(button.font()).horizontalAdvance(text)
        assert button.width() >= min(need + 10, MAX_BUTTON_WIDTH), (text, button.width(), need)
        assert button.toolTip()
    assert len({b.width() for b in bar.buttons.values()}) == 1
    bar.close()


def test_no_simplified_chinese_in_the_ui_strings():
    """The characters that exist only in Simplified Chinese must not appear in the source (zh-TW UI)."""
    import pathlib

    simplified = set(
        "栏这个为对设显图层标说选编辑删复档开关点线体实现视样属间据转换终结构积时记录单击区确认变动压缩阵镜页机车过进运调导师库联连总类"
        "参软写须条约码离应将张径圆预览际隐锁载输缩种无与发当从后会么还经没见长门问题让谁请欢带装检颜质惯宽细灯营数项异场术绘状态骤阶报错误级帮组织"
        "汇讯货价费购买卖赠资账贴贷键钮钥铅钢铁铜铝锌镍钛镁锻铸钉垫轴轮齿链弹轨销紧脱铆们来闭择该"
    )
    root = pathlib.Path(__file__).resolve().parents[2] / "src" / "shincad"
    bad = []
    for path in root.rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            found = sorted({c for c in line if c in simplified})
            if found:
                bad.append(f"{path.relative_to(root)}:{number}: {''.join(found)}")
    assert not bad, "\n".join(bad[:20])
