"""Sketch on a model face in the real app: pick a face, draw, cut, change the block."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from test_sketch_editor import Mouse  # noqa: E402

POCKET_R = 5.0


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
    sketch_id = add_sketch(win.controller)
    win.extrude_id = add_extrude(win.controller, sketch_id, 10)
    _pump(qapp)
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


def _volume(window) -> float:
    return measure_volume(window.controller.part.shape).value


def _face(window, nx=0, ny=0, nz=0) -> int:
    for info in list_faces(window.controller.part.shape):
        n = info.normal
        if n and abs(n[0] - nx) < 1e-6 and abs(n[1] - ny) < 1e-6 and abs(n[2] - nz) < 1e-6:
            return info.index
    raise AssertionError("no such face")


def _sketch_circle_on_top_face(window, qapp):
    window.picker.click(Pick("face", _face(window, nz=1)))
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active
    editor.tool_actions["circle"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(20, 15)
    mouse.click(20 + POCKET_R, 15)
    return editor


def test_sketch_on_the_selected_top_face_uses_the_face_plane(window, qapp):
    window.picker.click(Pick("face", _face(window, nz=1)))
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active
    plane = editor.ws.sketch.plane
    assert plane.origin == pytest.approx((0, 0, 10))
    assert plane.normal == pytest.approx((0, 0, 1))
    assert plane.x_dir == pytest.approx((1, 0, 0))
    camera = window.viewport.scene.renderer.GetActiveCamera()
    assert camera.GetParallelProjection() and camera.GetPosition()[2] > 10  # looking down onto the face
    assert editor.face_ref["kind"] == "face"


def test_pocket_cut_from_a_face_sketch_follows_the_block_depth(window, qapp):
    editor = _sketch_circle_on_top_face(window, qapp)
    editor.confirm_action.trigger()
    assert not editor.active
    controller = window.controller
    sketch = controller.part.features[-1]
    assert sketch.type == "sketch" and sketch.params["face_ref"]["kind"] == "face"
    assert window.feature_tree.selected_feature_id() == sketch.id
    # 伸長除料 into the face: reverse is preselected and the pocket is cut
    window.extrude_cut_action.trigger()
    panel = window.property_panel
    assert panel.mode == "new" and panel.field_widget("reverse").isChecked()
    panel.set_field("depth", 4)
    assert panel.apply()
    pocket = 3.141592653589793 * POCKET_R**2 * 4
    # The circle is picked in screen pixels, so its radius is quantised by the viewport size.
    assert _volume(window) == pytest.approx(40 * 30 * 10 - pocket, rel=5e-3)
    # change the block's depth in the property panel: the pocket follows the top face
    assert panel.edit_feature(window.extrude_id)
    panel.set_field("depth", 20)
    assert panel.apply()
    assert [e for e in controller.rebuild_errors()] == []
    assert _volume(window) == pytest.approx(40 * 30 * 20 - pocket, rel=5e-3)
    assert controller.part.shape.BoundingBox().zmax == pytest.approx(20, abs=0.01)


def test_a_boss_on_a_face_keeps_the_default_direction(window, qapp):
    editor = _sketch_circle_on_top_face(window, qapp)
    editor.confirm_action.trigger()
    window.extrude_boss_action.trigger()
    panel = window.property_panel
    assert not panel.field_widget("reverse").isChecked()
    panel.set_field("depth", 6)
    assert panel.apply()
    assert window.controller.part.shape.BoundingBox().zmax == pytest.approx(16, abs=0.01)


def test_edit_a_face_sketch_keeps_its_face_reference_and_resolved_plane(window, qapp):
    editor = _sketch_circle_on_top_face(window, qapp)
    editor.confirm_action.trigger()
    sketch_id = window.controller.part.features[-1].id
    window.controller.execute(
        "feature_edit",
        {"part_id": window.controller.part_id, "feature_id": window.extrude_id, "params": {"depth": 15}},
    )
    assert editor.begin_edit(sketch_id)
    assert editor.ws.sketch.plane.origin == pytest.approx((0, 0, 15))  # not the stored z = 10
    assert editor.face_ref is not None
    editor.tool_actions["circle"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(5, 5)
    mouse.click(7, 5)
    editor.confirm_action.trigger()
    feature = window.controller.part.find(sketch_id)
    assert feature.params["face_ref"]["kind"] == "face"
    assert len(feature.params["sketch"]["entities"]) > 3
    assert window.controller.part.statuses[sketch_id].state == "ok"


def test_unchanged_face_sketch_edit_is_a_no_op(window, qapp):
    editor = _sketch_circle_on_top_face(window, qapp)
    editor.confirm_action.trigger()
    sketch_id = window.controller.part.features[-1].id
    window.controller.execute(
        "feature_edit",
        {"part_id": window.controller.part_id, "feature_id": window.extrude_id, "params": {"depth": 15}},
    )
    label = window.controller.session.undo_label
    assert editor.begin_edit(sketch_id)
    editor.confirm_action.trigger()
    assert window.controller.session.undo_label == label


def test_a_curved_face_is_refused_with_a_message(window, qapp):
    controller = window.controller
    controller.execute("feature_delete", {"part_id": controller.part_id, "feature_id": window.extrude_id})
    cylinder = controller.execute(
        "feature_add", {"part_id": controller.part_id, "type": "cylinder", "params": {"radius": 5, "height": 10}}
    )
    assert cylinder.ok
    _pump(qapp)
    wall = next(f.index for f in list_faces(controller.part.shape) if f.surface_type == "cylinder")
    window.picker.click(Pick("face", wall))
    window.sketch_action.trigger()
    assert not window.sketch_editor.active
    assert "不是平面" in window.statusBar().currentMessage()


def test_a_selected_datum_plane_still_gives_a_plain_datum_sketch(window, qapp):
    window.picker.click(Pick("datum_plane", key="front"))
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active and editor.plane_name == "front" and editor.face_ref is None
    editor.ws.sketch.add_circle_xy(5, 5, 2)
    editor.confirm_action.trigger()
    assert "face_ref" not in window.controller.part.features[-1].params


def test_face_sketch_survives_save_and_open(window, qapp, tmp_path):
    editor = _sketch_circle_on_top_face(window, qapp)
    editor.confirm_action.trigger()
    path = tmp_path / "face.shcad"
    window.controller.save(path)
    window.controller.open(path)
    _pump(qapp)
    part = window.controller.part
    sketch = part.features[-1]
    assert sketch.params["face_ref"]["kind"] == "face"
    assert part.statuses[sketch.id].state == "ok"
    assert part.resolved[sketch.id]["plane"]["origin"] == pytest.approx([0, 0, 10])


def test_sketch_on_a_side_face_looks_straight_at_it_and_cuts_into_the_block(window, qapp):
    window.picker.click(Pick("face", _face(window, ny=-1)))
    window.sketch_action.trigger()
    editor = window.sketch_editor
    assert editor.active
    plane = editor.ws.sketch.plane
    assert plane.normal == pytest.approx((0, -1, 0))
    assert plane.y_dir == pytest.approx((0, 0, 1))  # vertical faces keep Z up
    camera = window.viewport.scene.renderer.GetActiveCamera()
    assert camera.GetPosition()[1] < camera.GetFocalPoint()[1]  # in front of the face
    assert tuple(round(c, 6) for c in camera.GetViewUp()) == (0.0, 0.0, 1.0)
    editor.tool_actions["circle"].trigger()
    mouse = Mouse(window, qapp)
    mouse.click(20, 5)
    mouse.click(23, 5)
    sketch_circle = editor.ws.sketch.circles[0]
    assert sketch_circle.radius == pytest.approx(3, abs=0.2)
    editor.confirm_action.trigger()
    window.extrude_cut_action.trigger()
    panel = window.property_panel
    assert panel.field_widget("reverse").isChecked()
    panel.set_field("depth", 8)
    assert panel.apply()
    removed = 40 * 30 * 10 - _volume(window)
    assert removed == pytest.approx(3.141592653589793 * sketch_circle.radius**2 * 8, rel=1e-3)
