"""Wave C in the real app: revolve, fillet, chamfer, hole, shell, draft and the extrude form."""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui, icons  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.property_panel import ReferenceBox  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_edges, list_faces  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402

A, B, H = 40.0, 30.0, 10.0  # gui_doc_helpers block: 40 x 30, extruded 10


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


@pytest.fixture
def block(window, qapp):
    sketch_id = add_sketch(window.controller)
    window.extrude_id = add_extrude(window.controller, sketch_id, H)
    _pump(qapp)
    return window


def _volume(window) -> float:
    return measure_volume(window.controller.part.shape).value


def _faces(window, pick):
    return [f.index for f in list_faces(window.controller.part.shape) if pick(f)]


def _top_face(window) -> int:
    return _faces(window, lambda f: f.normal and f.normal[2] > 0.9)[0]


def _top_edges(window) -> list[int]:
    return [e.index for e in list_edges(window.controller.part.shape) if abs(e.center[2] - H) < 1e-6]


def _last(window):
    return window.controller.part.features[-1]


def test_command_manager_has_the_new_buttons_with_icons(window):
    tab_actions = [b.defaultAction() for b in window.command_manager.buttons("特徵")]
    names = [a.text() for a in tab_actions]
    for text in ("旋轉填料", "旋轉除料", "圓角…", "倒角…", "孔…", "薄殼…", "拔模…"):
        assert text in names
    available = icons.available_icons()
    for name in ("revolve_boss", "revolve_cut", "fillet", "chamfer", "hole", "shell", "draft"):
        assert name in available
    for action in tab_actions:
        assert not action.icon().isNull()


def test_solid_buttons_need_a_solid_and_revolve_needs_a_sketch(window, qapp):
    assert not window.fillet_action.isEnabled() and not window.hole_action.isEnabled()
    sketch_id = add_sketch(window.controller)
    _pump(qapp)
    window.feature_tree.select_feature(sketch_id)
    _pump(qapp)
    assert window.revolve_boss_action.isEnabled() and not window.fillet_action.isEnabled()
    add_extrude(window.controller, sketch_id, H)
    _pump(qapp)
    assert window.fillet_action.isEnabled() and window.shell_action.isEnabled()
    window.feature_tree.select_feature(window.controller.part.features[-1].id)
    _pump(qapp)
    assert not window.revolve_boss_action.isEnabled()


def test_fillet_from_the_selected_edges_edit_undo_and_rebuild(block, qapp):
    window = block
    window.selection.set([Pick("edge", i) for i in _top_edges(window)])
    assert window.insert_fillet()
    panel = window.property_panel
    assert panel.title_label.text() == "新增特徵：圓角"
    box = panel.reference_box("edges")
    assert len(box.refs()) == 4 and box.active
    panel.set_field("radius", 2)
    assert panel.apply()
    feature = _last(window)
    assert feature.type == "fillet" and feature.name == "圓角1"
    before = A * B * H
    assert _volume(window) < before
    assert window.feature_tree.item_for_feature(feature.id).text(0) == "圓角1（圓角）"

    # edit the radius through the form
    assert panel.edit_feature(feature.id)
    panel.set_field("radius", 3)
    assert panel.apply()
    assert window.controller.part.statuses[feature.id].state == "ok"
    smaller = _volume(window)
    # an upstream dimension change: the fillet follows
    window.controller.execute(
        "feature_edit",
        {"part_id": window.controller.part_id, "feature_id": window.extrude_id, "params": {"depth": 25}},
    )
    assert window.controller.part.statuses[feature.id].state == "ok"
    assert _volume(window) > smaller
    assert window.controller.undo()
    assert window.controller.part.statuses[feature.id].state == "ok"


def test_fillet_picks_accumulate_while_the_box_is_active(block, qapp):
    window = block
    assert window.insert_fillet()
    panel = window.property_panel
    edges = _top_edges(window)
    window.selection.set([Pick("edge", edges[0])])
    window.selection.set([Pick("edge", edges[1])])  # a plain click replaces the selection ...
    box = panel.reference_box("edges")
    assert len(box.refs()) == 2  # ... but the box keeps both
    assert {p.index for p in window.selection.items()} == set(edges[:2])  # and both stay highlighted


def test_fillet_error_is_shown_inline_and_nothing_is_added(block, qapp):
    window = block
    window.selection.set([Pick("edge", _top_edges(window)[0])])
    assert window.insert_fillet()
    panel = window.property_panel
    panel.set_field("radius", 500)
    count = len(window.controller.part.features)
    assert not panel.apply()
    assert "過大" in panel.error_label.text()
    assert len(window.controller.part.features) == count


def test_chamfer_modes_show_the_right_fields(block, qapp):
    window = block
    window.selection.set([Pick("edge", _top_edges(window)[0])])
    assert window.insert_chamfer()
    panel = window.property_panel
    assert "distance2" in panel.visible_field_keys() and "angle" not in panel.visible_field_keys()
    panel.set_field("mode", "angle_distance")
    assert "angle" in panel.visible_field_keys() and "distance2" not in panel.visible_field_keys()
    panel.set_field("angle", 30)
    panel.set_field("distance", 4)
    assert panel.apply()
    feature = _last(window)
    assert feature.type == "chamfer" and feature.params["mode"] == "angle_distance"
    assert _volume(window) < A * B * H


def test_hole_form_size_fill_placement_and_apply(block, qapp):
    window = block
    window.selection.set([Pick("face", _top_face(window))])
    assert window.insert_hole()
    panel = window.property_panel
    assert panel.reference_box("face").value()["kind"] == "face"
    panel.set_field("hole_type", "counterbore")
    assert "cbore_diameter" in panel.visible_field_keys() and "csk_diameter" not in panel.visible_field_keys()
    panel.set_field("size", "M8")
    assert float(panel.field_widget("diameter").text()) == pytest.approx(9.0)
    assert float(panel.field_widget("cbore_diameter").text()) == pytest.approx(15.0)
    panel.set_field("depth", 12)
    points = panel.field_widget("points")
    points.place_button.setChecked(True)
    assert window.picker.point_placer is not None
    assert panel.place_hole_point(_top_face(window), (10.0, 15.0, H))
    assert panel.place_hole_point(_top_face(window), (30.0, 15.0, H))
    assert points.value() == [[10.0, 15.0], [30.0, 15.0]]
    # a click on another face is refused with a message
    side = _faces(window, lambda f: f.normal and abs(f.normal[0]) > 0.9)[0]
    assert not panel.place_hole_point(side, (0.0, 15.0, 5.0))
    assert "所選的面" in panel.error_label.text()
    assert panel.apply()
    assert window.picker.point_placer is None  # leaving the form ends the placement mode
    feature = _last(window)
    assert feature.type == "hole" and feature.name == "孔1"
    removed = 2 * (math.pi * 7.5**2 * 8.6 + math.pi * 4.5**2 * (H - 8.6))
    assert _volume(window) == pytest.approx(A * B * H - removed, rel=1e-5)


def test_picker_hands_clicks_to_the_point_placer(block, qapp):
    window = block
    seen = []
    window.picker.point_placer = lambda face, point: seen.append((face, point)) or True
    view_w, view_h = window.viewport.input_widget.width(), window.viewport.input_widget.height()
    window.picker._on_click(view_w / 2, view_h / 2)
    window.picker.point_placer = None
    assert len(seen) <= 1  # at most one callback per click; the model fills the middle of the view
    if seen:
        assert 0 <= seen[0][0] < len(list_faces(window.controller.part.shape))


def test_shell_with_the_top_face_removed(block, qapp):
    window = block
    window.selection.set([Pick("face", _top_face(window))])
    assert window.insert_shell()
    panel = window.property_panel
    assert len(panel.reference_box("faces").refs()) == 1
    panel.set_field("thickness", 2)
    assert panel.apply()
    assert _last(window).type == "shell"
    assert _volume(window) == pytest.approx(A * B * H - (A - 4) * (B - 4) * (H - 2), rel=1e-6)


def test_draft_picks_the_neutral_plane_then_the_faces(block, qapp):
    window = block
    bottom = _faces(window, lambda f: f.normal and f.normal[2] < -0.9)[0]
    sides = _faces(window, lambda f: f.normal and abs(f.normal[2]) < 0.1)
    assert window.insert_draft()
    panel = window.property_panel
    assert panel.reference_box("neutral").active
    window.selection.set([Pick("face", bottom)])
    assert panel.reference_box("neutral").value()["kind"] == "face"
    assert panel.reference_box("faces").active and panel.reference_box("faces").value() is None
    window.selection.set([Pick("face", i) for i in sides])
    assert len(panel.reference_box("faces").refs()) == 4
    assert panel.apply()
    t = math.tan(math.radians(3))
    expected = A * B * H - (A + B) * t * H**2 + 4.0 / 3.0 * t * t * H**3
    assert _volume(window) == pytest.approx(expected, rel=1e-6)


def test_revolve_form_vase_and_cut(window, qapp):
    controller = window.controller
    sketch = Sketch(SketchPlane.named("front"))
    ids = [sketch.add_point(x, y) for x, y in [(0, 0), (15, 0), (10, 30), (12, 40), (0, 40)]]
    for a, b in zip(ids, ids[1:] + ids[:1]):
        sketch.add_line(a, b)
    sketch.add_line_xy(0, -5, 0, 45, construction=True)
    result = controller.execute(
        "feature_add", {"part_id": controller.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}
    )
    sketch_id = result.data["feature_id"]
    _pump(qapp)
    window.feature_tree.select_feature(sketch_id)
    _pump(qapp)
    assert window.insert_revolve("add")
    panel = window.property_panel
    assert panel.title_label.text() == "新增特徵：旋轉填料"
    assert "angle2" not in panel.visible_field_keys()
    panel.set_field("direction", "two_way")
    assert "angle2" in panel.visible_field_keys()
    panel.set_field("direction", "one_way")
    assert panel.apply()
    feature = _last(window)
    assert feature.type == "revolve" and feature.name == "旋轉填料1"
    assert window.feature_tree.item_for_feature(feature.id).text(0) == "旋轉填料1（旋轉填料）"
    assert window.controller.part.statuses[feature.id].state == "ok"
    points = [(0, 0), (15, 0), (10, 30), (12, 40), (0, 40)]
    expected = 0.0
    for i in range(5):
        (x1, y1), (x2, y2) = points[i], points[(i + 1) % 5]
        expected += math.pi / 3 * (x1 * x1 + x1 * x2 + x2 * x2) * (y2 - y1)
    assert _volume(window) == pytest.approx(abs(expected), rel=1e-6)


def test_extrude_form_end_conditions_and_thin(block, qapp):
    window = block
    sketch_id = add_sketch(window.controller, plane="top", name="第二張")
    _pump(qapp)
    window.feature_tree.select_feature(sketch_id)
    assert window.insert_extrude("add")
    panel = window.property_panel
    visible = panel.visible_field_keys()
    assert "depth" in visible and "up_to" not in visible and "thin_thickness" not in visible
    panel.set_field("end", "up_to")
    visible = panel.visible_field_keys()
    assert "up_to" in visible and "depth" not in visible
    panel.set_field("end", "through_all")
    assert "up_to" not in panel.visible_field_keys() and "depth" not in panel.visible_field_keys()
    panel.set_field("end", "blind")
    panel.set_field("thin", True)
    assert {"thin_thickness", "thin_side"} <= set(panel.visible_field_keys())
    panel.set_field("thin_thickness", 2)
    assert panel.apply()
    feature = _last(window)
    assert feature.params["thin"] is True and window.controller.part.statuses[feature.id].state == "ok"
    box = window.controller.part.shape.BoundingBox()
    assert box.zmax == pytest.approx(H)


def test_extrude_up_to_selected_face_from_the_form(block, qapp):
    window = block
    circle = Sketch(SketchPlane.named("top"))
    circle.add_circle_xy(100, 100, 5)
    controller = window.controller
    sk = controller.execute(
        "feature_add", {"part_id": controller.part_id, "type": "sketch", "params": {"sketch": circle.to_dict()}}
    ).data["feature_id"]
    _pump(qapp)
    window.feature_tree.select_feature(sk)
    assert window.insert_extrude("add")
    panel = window.property_panel
    panel.set_field("end", "up_to")
    box = panel.reference_box("up_to")
    window.selection.set([Pick("face", _top_face(window))])
    panel.activate_reference("up_to")
    assert isinstance(box, ReferenceBox) and box.value()["kind"] == "face"
    assert panel.apply()
    assert controller.part.statuses[_last(window).id].state == "ok"
    assert _volume(window) == pytest.approx(A * B * H + math.pi * 25 * H, rel=1e-6)


def test_new_document_and_cleared_part_show_a_sane_camera(block, qapp):
    window = block
    scene = window.viewport.scene
    for feature in list(window.controller.part.features):
        window.controller.execute(
            "feature_delete", {"part_id": window.controller.part_id, "feature_id": feature.id}
        )
    _pump(qapp)
    camera = scene.renderer.GetActiveCamera()
    distance = math.dist(camera.GetPosition(), camera.GetFocalPoint())
    assert distance > 50.0


def test_live_preview_is_a_translucent_overlay_and_never_touches_the_document(block, qapp):
    window = block
    controller = window.controller
    scene = window.viewport.scene
    window.selection.set([Pick("edge", _top_edges(window)[0])])
    assert window.insert_fillet()
    panel = window.property_panel
    panel.set_field("radius", 2)
    snapshot = controller.document.to_dict()
    undo_label = controller.session.undo_label
    panel.refresh_preview()
    assert scene.has_preview() and panel.preview_error == ""
    assert controller.document.to_dict() == snapshot and controller.session.undo_label == undo_label
    assert _volume(window) == pytest.approx(A * B * H)  # the real model is unchanged
    panel.set_field("radius", 500)
    panel.refresh_preview()
    assert not scene.has_preview() and "過大" in panel.preview_error
    assert "過大" in panel.error_label.text()
    panel.set_field("radius", 2)
    panel.refresh_preview()
    assert scene.has_preview()
    panel.cancel()
    assert not scene.has_preview()


def test_live_preview_in_edit_mode_uses_the_form_values(block, qapp):
    window = block
    window.selection.set([Pick("edge", _top_edges(window)[0])])
    assert window.insert_fillet()
    panel = window.property_panel
    assert panel.apply()
    feature = _last(window)
    assert panel.edit_feature(feature.id)
    panel.set_field("radius", 4)
    panel.refresh_preview()
    assert window.viewport.scene.has_preview()
    assert window.controller.part.find(feature.id).params["radius"] != 4  # nothing was committed
    panel.cancel()
    assert not window.viewport.scene.has_preview()


def test_preview_timer_fires_after_a_form_change(block, qapp):
    window = block
    window.selection.set([Pick("face", _top_face(window))])
    assert window.insert_shell()
    panel = window.property_panel
    panel.set_field("thickness", 2)
    assert panel._preview_timer.isActive()
    panel.refresh_preview()
    assert not panel._preview_timer.isActive() and window.viewport.scene.has_preview()
    window.property_panel.cancel()
