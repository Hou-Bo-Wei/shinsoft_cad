"""Wave AR in the real app (real Qt platform, secondary screen): mold tab draft analysis and parting line in 3D,
forming tool click placement / rotation handle / custom dialog, block instance form, intersection curve limited to
picked faces, sketch pictures in the 3D view."""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.forming_ui import CustomFormingDialog, angle_on_plane  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.gui.sketch_picture_display import SKETCH_PICTURES_ITEM, picture_quads  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from test_sketch_editor import _pump, _start  # noqa: E402
from test_wave_ai_ui import _centered_block, _png, _tool  # noqa: E402

T, R, K = 1.5, 2.0, 0.4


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


def _add(win, type_name, params):
    c = win.controller
    result = c.execute("feature_add", {"part_id": c.part_id, "type": type_name, "params": params})
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _sheet(win, qapp):
    _add(win, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K})
    _add(win, "base_flange", {"sketch": add_sketch(win.controller)})
    _pump(qapp)


def _top_face(win):
    shape = win.controller.display_shape
    return next(i for i in list_faces(shape) if i.surface_type == "plane" and i.normal[2] > 0.99)


# -- mold tab -------------------------------------------------------------------------------------------------------


def test_mold_tab_has_the_draft_analysis_button(window, qapp):
    mold = window.mold
    assert [a.text() for a in mold.actions()][:2] == ["縮水率", "拔模分析"]
    assert not mold.draft_analysis_action.isEnabled() and not mold.draft_analysis_action.icon().isNull()
    _centered_block(window, qapp)
    assert mold.draft_analysis_action.isEnabled()
    mold.draft_analysis_action.trigger()
    _pump(qapp)
    assert window.analysis.mode == "draft" and window.analysis.panel is not None
    window.analysis.stop()


def test_draft_analysis_takes_the_pull_direction_of_the_parting_line(window, qapp):
    _centered_block(window, qapp)
    line = _add(window, "parting_line", {"neutral": "negative"})
    _pump(qapp)
    pull = window.controller.part.resolved[line]["pull"]
    assert window.mold.start_draft_analysis()
    panel = window.analysis.panel
    vector = panel.direction_choice()
    assert vector is not None and all(abs(a - b) < 1e-6 or abs(a + b) < 1e-6 for a, b in zip(vector, pull))
    assert window.analysis.last_result is not None
    window.analysis.stop()


def test_the_parting_line_is_drawn_in_3d_and_follows_suppression(window, qapp):
    _centered_block(window, qapp)
    display = window.mold.parting_display
    assert display is not None and not display.polylines
    line = _add(window, "parting_line", {"neutral": "negative"})
    _pump(qapp)
    assert display.polylines and display.actors
    assert all(len(p) >= 2 for p in display.polylines)
    result = window.controller.execute("feature_suppress", {"part_id": window.controller.part_id, "feature_id": line, "suppressed": True})
    assert result.ok, result.message
    _pump(qapp)
    assert not window.mold.parting_display.polylines


# -- sheet metal forming ----------------------------------------------------------------------------------------------


def test_clicking_a_face_places_the_forming_tool_and_shows_the_preview(window, qapp):
    _sheet(window, qapp)
    placement = window.forming_placement
    assert not placement.active and window.picker.point_placer is None
    assert window.sheetmetal.insert_forming("dimple", {"diameter": 8, "height": 2})
    _pump(qapp)
    assert placement.active and window.picker.point_placer is not None
    face = _top_face(window)
    assert placement.place(face.index, (30.0, 20.0, T))
    _pump(qapp)
    panel = window.property_panel
    assert panel.field_value("position") == pytest.approx([30.0, 20.0, T])
    assert placement.visible and placement.frame is not None
    # the knob sits on the ring at the rotation angle; dragging it sets the 旋轉角度
    knob = placement.knob()
    assert math.dist(knob[:2], (30.0, 20.0)) == pytest.approx(placement.radius, rel=1e-6)
    x, y = placement._display(knob)
    assert placement.begin_drag(x, y)
    origin, u0, v0, n = placement.frame
    target = tuple(origin[i] + 5.0 * v0[i] for i in range(3))  # straight along +v: 90 degrees
    tx, ty = placement._display(target)
    placement.drag_to(tx, ty, force_preview=True)
    placement.end_drag()
    assert panel.field_value("rotation") == pytest.approx(90.0, abs=1.0)
    window.property_panel.cancel()
    _pump(qapp)


def test_placement_rejects_curved_faces_and_goes_away_with_the_form(window, qapp):
    _sheet(window, qapp)
    placement = window.forming_placement
    assert window.sheetmetal.insert_forming("dimple", {})
    _pump(qapp)
    assert not placement.place(9999, (0, 0, 0))
    window.property_panel.cancel()
    _pump(qapp)
    assert not placement.active and window.picker.point_placer is None and not placement.visible


def test_angle_on_plane_is_the_polar_angle_of_the_ray_hit():
    angle = angle_on_plane((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (3, 3, 10), (3, 3, 0))
    assert angle == pytest.approx(45.0)
    assert angle_on_plane((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0, 1), (5, 0, 1)) is None


def _tool_part(window):
    session = window.controller.session
    pid = session.execute("part_create", {"name": "tool"}).data["part_id"]
    sk = Sketch(SketchPlane(origin=(0, 0, 0), x_dir=(1, 0, 0), y_dir=(0, 1, 0)))
    sk.add_circle_xy(0, 0, 5)
    sid = session.execute("feature_add", {"part_id": pid, "type": "sketch", "params": {"sketch": sk.to_dict()}}).data["feature_id"]
    assert session.execute("feature_add", {"part_id": pid, "type": "extrude", "params": {"sketch": sid, "depth": 4}}).data["state"] == "ok"
    return pid, sid


def test_custom_forming_dialog_runs_the_command(window, qapp):
    _sheet(window, qapp)
    tool_id, sketch_id = _tool_part(window)
    assert window.sheetmetal.custom_forming_action.isEnabled()
    assert window.sheetmetal.insert_custom_forming() is False  # no face selected yet: only a message
    face = _top_face(window)
    window.selection.set([Pick("face", face.index)])
    dialog = CustomFormingDialog(window)
    assert dialog.source is not None and dialog.source.id == tool_id
    assert dialog.sketch_combo.count() >= 2 and dialog.faces.count() >= 3
    params = dialog.params()
    assert params["source_part_id"] == tool_id and params["face"]["kind"] == "face"
    dialog.sketch_combo.setCurrentIndex(1)
    assert dialog.params()["locating_sketch"] == sketch_id
    assert dialog.buttons.button(dialog.buttons.StandardButton.Ok).isEnabled()
    result = window.controller.execute_checked("forming_tool_from_part", dialog.params())
    assert result.ok, result.message
    _pump(qapp)
    assert window.controller.part.features[-1].type == "forming_tool"
    assert window.controller.part.features[-1].params["tool"] == "custom"
    dialog.deleteLater()


# -- sketch: block instance form, intersection by faces, pictures in 3D ---------------------------------------------


def test_block_instance_form_edits_angle_and_scale_and_explodes(window, qapp):
    _start(window, "front")
    editor = window.sketch_editor
    ws = editor.ws
    ws.add_rectangle((0.0, 0.0), (10.0, 6.0))
    ws.selection = [e.id for e in ws.sketch.lines]
    _tool(window, "make_block")
    editor._on_tool_action("make")
    (inst,) = ws.instances
    anchor = ws.instances[inst]["anchor"]
    ws.selection = [anchor]
    editor._refresh_properties([anchor])
    panel = editor.panel
    assert panel.instance_box.isVisibleTo(panel) and panel.instance_angle.value() == 0 and panel.instance_scale.value() == 1
    panel.instance_angle.setValue(90.0)
    panel.instance_angle.editingFinished.emit()
    assert panel.instance_angle.value() == 90.0  # the form is refilled from the stored value
    panel.instance_scale.setValue(2.0)
    panel.instance_scale.editingFinished.emit()
    assert ws.instances[inst]["angle"] == 90.0 and ws.instances[inst]["scale"] == 2.0
    box = ws.sketch.bounding_box()
    assert (box[2] - box[0], box[3] - box[1]) == pytest.approx((12.0, 20.0), abs=1e-6)
    panel.instance_explode_button.click()
    assert not ws.instances and len(ws.sketch.lines) == 4
    ws.selection = []
    editor._refresh_properties([])
    assert not panel.instance_box.isVisibleTo(panel)
    assert editor.confirm()
    _pump(qapp)


def test_intersection_curve_tool_can_be_limited_to_the_selected_faces(window, qapp):
    _centered_block(window, qapp)
    shape = window.controller.display_shape
    sides = [i for i in list_faces(shape) if i.normal is not None and abs(i.normal[2]) < 0.1]
    _start(window, "front")
    window.selection.set([Pick("face", sides[0].index), Pick("face", sides[1].index)])
    editor = window.sketch_editor
    _tool(window, "intersection_curve")
    assert [key for key, _ in editor.tool.actions()][0] == "faces"
    editor._on_tool_action("faces")
    ws = editor.ws
    assert 1 <= len(ws.sketch.lines) <= 2
    assert all(ws.sketch.external_source(l.id)["type"] == "section" for l in ws.sketch.lines)
    assert editor.cancel()


def _picture_sketch(window, qapp):
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, 20, 10)
    from shincad.sketch import extras

    extras.add_picture(sk, _png(size=40), name="底圖", x=15, y=5, width=30)
    return _add(window, "sketch", {"sketch": sk.to_dict()})


def test_sketch_pictures_show_in_the_3d_view_and_can_be_switched_off(window, qapp):
    sid = _picture_sketch(window, qapp)
    _pump(qapp)
    view = window.sketch_pictures
    assert window.sketch_pictures.action.isChecked() and len(view.display.shown) == 1
    (key,) = view.display.shown
    assert key.startswith(sid + "/")
    sprite = view.display._sprites[key]
    assert sprite.actor.GetVisibility()
    bounds = sprite.actor.GetMapper().GetInput().GetBounds()
    assert (bounds[0], bounds[1]) == pytest.approx((0.0, 30.0)) and bounds[4] == pytest.approx(0.0)
    # off: the pictures go, the state lives in the document and the menu switch follows
    view.action.trigger()
    _pump(qapp)
    assert window.controller.document.is_hidden(SKETCH_PICTURES_ITEM) and not view.display.shown
    view.action.trigger()
    _pump(qapp)
    assert len(view.display.shown) == 1 and not window.controller.document.is_hidden(SKETCH_PICTURES_ITEM)


def test_pictures_are_not_drawn_in_3d_while_their_sketch_is_edited_or_hidden(window, qapp):
    sid = _picture_sketch(window, qapp)
    part = window.controller.part
    assert len(picture_quads(part)) == 1 and picture_quads(part, hidden_sketch=sid) == []
    window.sketch_pictures.refresh()
    assert window.sketch_pictures.display.shown
    assert window.sketch_editor.begin_edit(sid)
    _pump(qapp)
    assert window.sketch_editor.active and not window.sketch_pictures.display.shown
    assert window.sketch_editor.cancel()
    _pump(qapp)
    assert window.sketch_pictures.display.shown  # back in the model view, the picture is there again
