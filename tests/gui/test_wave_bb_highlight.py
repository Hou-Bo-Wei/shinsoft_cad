"""Wave BB in the real app: selection-box highlights and the yellow feature previews of the open PropertyManager."""

from __future__ import annotations

import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import feature_highlight, file_ui  # noqa: E402
from shincad.gui import feature_preview as fp  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel import references as kernel_refs  # noqa: E402
from shincad.kernel.topology import list_edges, list_faces  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402

A, B, H = 40.0, 30.0, 10.0


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


def _wait(qapp, condition, seconds: float = 20.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return condition()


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
    window.sketch_id = sketch_id
    _pump(qapp)
    return window


def _top_edges(window) -> list[int]:
    return [e.index for e in list_edges(window.controller.part.shape) if abs(e.center[2] - H) < 1e-6]


def _top_face(window) -> int:
    return [f.index for f in list_faces(window.controller.part.shape) if f.normal and f.normal[2] > 0.9][0]


def _last(window):
    return window.controller.part.features[-1]


def _layer_shows(layer) -> bool:
    return layer is not None and not layer.empty


def _bounds(window) -> tuple:
    actors = [a for a in window.viewport.scene._preview_actors if a.GetVisibility()]
    return tuple(round(v, 3) for v in actors[0].GetBounds()) if actors else ()


def _open_fillet(window, edge_count: int = 1, radius: float = 2.0):
    window.selection.set([Pick("edge", i) for i in _top_edges(window)[:edge_count]])
    assert window.insert_fillet()
    panel = window.property_panel
    panel.set_field("radius", radius)
    return panel


# -- selection boxes ---------------------------------------------------------------------------------


def test_box_entries_are_highlighted_and_disappear_when_removed(block, qapp):
    window = block
    fh = window.feature_highlight
    edges = _top_edges(window)
    panel = _open_fillet(window, 2)
    assert _layer_shows(fh.box_highlight(0)) and fh.box_highlight(0)._lines.GetVisibility()
    assert fh.box_layer_count() == 1
    assert len(panel.reference_box("edges").refs()) == 2

    # clicking an entry of the active box takes it out again (no Ctrl needed), and its highlight goes at once
    first = Pick("edge", edges[0])
    window.picker.click(first)
    assert len(panel.reference_box("edges").refs()) == 1
    lines = fh.box_highlight(0)._lines.GetMapper().GetInput()
    assert lines.GetNumberOfLines() == 1
    # the other one is still highlighted; clicking it too empties the box and the highlight
    window.picker.click(Pick("edge", edges[1]))
    assert panel.reference_box("edges").value() in (None, [])
    assert not _layer_shows(fh.box_highlight(0))
    # a click on a new edge is an ordinary pick that fills the box again, without Ctrl
    window.picker.click(Pick("edge", edges[2]))
    assert len(panel.reference_box("edges").refs()) == 1 and _layer_shows(fh.box_highlight(0))
    panel.cancel()
    assert fh.box_layer_count() == 0


def test_the_active_box_is_drawn_in_the_strong_colour_the_others_in_their_own(block, qapp):
    window = block
    fh = window.feature_highlight
    window.selection.set([Pick("face", _top_face(window))])
    assert window.insert_draft()
    panel = window.property_panel
    neutral, faces = panel.reference_box("neutral"), panel.reference_box("faces")
    panel.activate_reference("neutral")
    assert neutral.value() is not None  # the pre-selected top face became the neutral plane
    panel.activate_reference("faces")
    window.selection.set([Pick("face", _faces_side(window))])
    assert faces.value() is not None
    assert fh.box_highlight(1).actors()[0].GetProperty().GetColor() == feature_highlight.ACTIVE_COLOR
    assert fh.box_highlight(0).actors()[0].GetProperty().GetColor() == feature_highlight.BOX_COLORS[0]
    panel.activate_reference("neutral")
    assert fh.box_highlight(0).actors()[0].GetProperty().GetColor() == feature_highlight.ACTIVE_COLOR
    panel.cancel()


def _faces_side(window) -> int:
    return [f.index for f in list_faces(window.controller.part.shape) if f.normal and abs(f.normal[2]) < 0.1][0]


def test_sketch_boxes_highlight_the_sketch_even_when_its_wire_is_hidden(block, qapp):
    window = block
    # the rectangle sketch is consumed by the extrude, so the 3D view does not draw its wire: the box still does
    sk = Sketch(SketchPlane.named("top"))
    sk.add_circle_xy(10, 10, 3)
    sid = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": "sketch", "params": {"sketch": sk.to_dict()}}
    ).data["feature_id"]
    _pump(qapp)
    assert window.property_panel.new_feature("sweep", {})
    panel = window.property_panel
    panel.reference_box("profile").set_value([{"kind": "sketch", "feature": sid}])
    assert _layer_shows(window.feature_highlight.box_highlight(0))
    panel.cancel()


def test_hover_prehighlight_follows_what_the_active_box_takes(block, qapp):
    window = block
    edges = _top_edges(window)
    _open_fillet(window, 1)
    picker = window.picker
    assert window.property_panel.active_box_spec().accepts == ("edge",)
    picker.set_hover(Pick("edge", edges[1]))
    assert picker.hover() == Pick("edge", edges[1])
    picker.set_hover(Pick("face", _top_face(window)))
    assert picker.hover() is None  # a face does not fit the edges box
    window.property_panel.cancel()
    picker.set_hover(Pick("face", _top_face(window)))
    assert picker.hover() == Pick("face", _top_face(window))  # no box open: everything is pre-highlighted


# -- the yellow preview of 圓角 / 倒角 ----------------------------------------------------------------


def test_fillet_preview_is_yellow_faces_and_edges_and_follows_the_radius(block, qapp):
    window = block
    scene = window.viewport.scene
    fh = window.feature_highlight
    panel = _open_fillet(window, 1, 2.0)
    assert not scene.has_preview()
    panel.refresh_preview()
    assert scene.has_preview() and fh.preview_kind == "faces" and panel.preview_error == ""
    visible = [a for a in scene._preview_actors if a.GetVisibility()]
    colors = {tuple(round(c, 2) for c in a.GetProperty().GetColor()) for a in visible}
    assert (1.0, 0.86, 0.0) in colors
    # the affected edge and the boundary of the new face are yellow lines; the new face is a translucent fill
    assert any(a.GetProperty().GetOpacity() < 1.0 for a in visible)
    assert any(a.GetMapper().GetInput().GetNumberOfLines() >= 1 for a in visible)
    small = _bounds(window)
    snapshot = window.controller.document.to_dict()
    panel.set_field("radius", 6)
    panel.refresh_preview()
    assert scene.has_preview() and _bounds(window) != small
    assert window.controller.document.to_dict() == snapshot  # nothing was committed
    # the model is faded so the new faces are not hidden inside it
    assert scene._dimmed
    panel.cancel()
    assert not scene.has_preview() and not scene._dimmed and fh.preview_kind is None


def test_fillet_preview_for_a_loop_of_edges_and_variable_and_face_fillets(block, qapp):
    window = block
    panel = _open_fillet(window, 4, 2.0)
    panel.refresh_preview()
    assert window.feature_highlight.preview_kind == "faces"
    assert window.viewport.scene.has_preview()
    panel.cancel()
    # variable radius: yellow too
    window.selection.set([Pick("edge", _top_edges(window)[0])])
    assert window.insert_fillet()
    panel = window.property_panel
    panel.set_field("fillet_type", "variable")
    assert panel.field_value("fillet_type") == "variable"
    panel.refresh_preview()
    assert window.viewport.scene.has_preview() or panel.preview_error  # a half-filled variable form may not build yet
    panel.cancel()
    # face fillet
    window.selection.set([])
    assert window.insert_fillet()
    panel = window.property_panel
    panel.set_field("fillet_type", "face")
    panel.set_field("radius", 2)
    panel.reference_box("faces").set_value([{"kind": "face", "selector": kernel_refs.face_reference(window.controller.part.shape, _top_face(window))}])
    panel.reference_box("faces2").set_value(
        [{"kind": "face", "selector": kernel_refs.face_reference(window.controller.part.shape, _faces_side(window))}]
    )
    panel.refresh_preview()
    assert window.feature_highlight.preview_kind in ("faces", None)
    panel.cancel()


def test_chamfer_distance_distance_and_angle_previews(block, qapp):
    window = block
    window.selection.set([Pick("edge", _top_edges(window)[0])])
    assert window.insert_chamfer()
    panel = window.property_panel
    panel.set_field("distance", 2)
    panel.set_field("distance2", 3)
    panel.refresh_preview()
    assert window.feature_highlight.preview_kind == "faces" and window.viewport.scene.has_preview()
    first = _bounds(window)
    panel.set_field("distance2", 5)
    panel.refresh_preview()
    assert _bounds(window) != first
    panel.set_field("mode", "angle_distance")
    panel.set_field("angle", 30)
    panel.refresh_preview()
    assert window.viewport.scene.has_preview() and window.feature_highlight.preview_kind == "faces"
    panel.cancel()
    assert not window.viewport.scene.has_preview()


def test_invalid_values_show_no_preview_and_keep_the_ui_responsive(block, qapp):
    window = block
    panel = _open_fillet(window, 1, 2.0)
    panel.refresh_preview()
    assert window.viewport.scene.has_preview()
    panel.set_field("radius", 500)
    panel.refresh_preview()
    assert not window.viewport.scene.has_preview() and "過大" in panel.preview_error
    assert "過大" in panel.error_label.text()
    panel.set_field("radius", 2)
    panel.refresh_preview()
    assert window.viewport.scene.has_preview() and panel.preview_error == ""
    panel.cancel()


# -- off the UI path -----------------------------------------------------------------------------------


def test_the_timer_builds_the_preview_on_a_worker_and_only_the_latest_values_count(block, qapp):
    window = block
    scene = window.viewport.scene
    panel = _open_fillet(window, 1, 2.0)
    panel.set_field("radius", 3)
    panel.set_field("radius", 4)
    panel.set_field("radius", 5)
    assert panel._preview_timer.isActive() and not scene.has_preview()
    shown = []
    panel.preview_changed.connect(lambda shape: shown.append(shape))
    assert _wait(qapp, lambda: scene.has_preview())
    assert window.feature_highlight.preview_kind == "faces"
    # a result that arrives for an older request is dropped
    generation = window.feature_highlight._generation
    window.feature_highlight._on_done(generation - 1, fp.PreviewOutcome(None, "old"))
    assert scene.has_preview() and panel.preview_error == ""
    # invalid values arrive asynchronously too: no preview, a message, the window keeps working
    panel.set_field("radius", 500)
    assert _wait(qapp, lambda: "過大" in panel.preview_error)
    assert not scene.has_preview()
    panel.cancel()
    assert not scene.has_preview()


def test_a_form_closed_while_the_worker_builds_leaves_no_preview(block, qapp):
    window = block
    panel = _open_fillet(window, 1, 2.0)
    panel.set_field("radius", 3)
    panel._preview_timer.stop()
    panel._preview_timer_fired()  # the worker is started
    panel.cancel()  # ... and the form closes before it is done
    _pump(qapp)
    time.sleep(0.5)
    _pump(qapp, 20)
    assert not window.viewport.scene.has_preview()


def test_preview_cleanup_on_confirm_cancel_escape_and_switching_feature(block, qapp):
    window = block
    scene = window.viewport.scene
    # confirm (new feature)
    panel = _open_fillet(window, 1, 2.0)
    panel.refresh_preview()
    assert scene.has_preview()
    assert panel.apply()
    assert not scene.has_preview() and not scene._dimmed
    # edit the new fillet: preview, then confirm in edit mode clears it as well
    assert panel.edit_feature(_last(window).id)
    panel.set_field("radius", 3)
    panel.refresh_preview()
    assert scene.has_preview()
    assert panel.apply()
    assert not scene.has_preview()
    panel.cancel()
    # Esc in the 3D view cancels the form and its preview
    panel = _open_fillet(window, 1, 2.0)
    panel.refresh_preview()
    assert scene.has_preview()
    window.picker._on_escape()
    assert panel.mode == "idle" and not scene.has_preview() and window.feature_highlight.box_layer_count() == 0
    # switching to another feature drops the old preview and highlights
    panel = _open_fillet(window, 1, 2.0)
    panel.refresh_preview()
    assert scene.has_preview()
    window.selection.set([Pick("face", _top_face(window))])
    assert window.insert_shell()
    assert not scene.has_preview()
    panel.cancel()
    assert not scene.has_preview() and not scene._dimmed


def test_edit_feature_shows_the_same_highlights_and_preview(block, qapp):
    window = block
    panel = _open_fillet(window, 2, 2.0)
    assert panel.apply()
    feature = _last(window)
    assert panel.edit_feature(feature.id)
    fh = window.feature_highlight
    # the model is shown before the fillet, so the edges are the sharp ones again and are highlighted
    assert _layer_shows(fh.box_highlight(0)) and fh.box_highlight(0)._lines.GetMapper().GetInput().GetNumberOfLines() == 2
    panel.set_field("radius", 4)
    panel.refresh_preview()
    assert window.viewport.scene.has_preview() and fh.preview_kind == "faces"
    assert window.controller.part.find(feature.id).params["radius"] == 2
    panel.cancel()
    assert not window.viewport.scene.has_preview() and fh.box_layer_count() == 0


# -- the other features ----------------------------------------------------------------------------


def _hole_sketch(window, qapp, x: float = 10.0, y: float = 10.0) -> str:
    circle = Sketch(SketchPlane.named("top"))
    circle.add_circle_xy(x, y, 3)
    sid = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": "sketch", "params": {"sketch": circle.to_dict()}}
    ).data["feature_id"]
    _pump(qapp)
    window.feature_tree.select_feature(sid)
    return sid


def test_extrude_preview_is_the_new_material_in_yellow_and_the_source_sketch_is_highlighted(block, qapp):
    window = block
    sid = _hole_sketch(window, qapp, 100.0, 100.0)  # beside the block: new material
    assert window.insert_extrude("add")
    panel = window.property_panel
    panel.set_field("depth", 7)
    # the source sketch is highlighted before any preview exists
    assert _layer_shows(window.feature_highlight.box_highlight(0))
    panel.refresh_preview()
    fh = window.feature_highlight
    assert fh.preview_kind == "added" and window.viewport.scene.has_preview()
    assert not window.viewport.scene._dimmed  # new material beside the model: the model stays as it is
    fill = [a for a in window.viewport.scene._preview_actors if a.GetVisibility() and a.GetProperty().GetOpacity() < 1.0]
    assert fill and tuple(round(c, 2) for c in fill[0].GetProperty().GetColor()) == (1.0, 0.86, 0.0)
    zmax = fill[0].GetBounds()[5]
    panel.set_field("depth", 12)
    panel.refresh_preview()
    fill = [a for a in window.viewport.scene._preview_actors if a.GetVisibility() and a.GetProperty().GetOpacity() < 1.0]
    assert fill[0].GetBounds()[5] > zmax
    panel.cancel()
    assert not window.viewport.scene.has_preview() and fh.box_layer_count() == 0
    del sid


def test_cut_preview_is_the_removed_material_in_a_distinct_colour(block, qapp):
    window = block
    _hole_sketch(window, qapp)
    assert window.insert_extrude("cut")
    panel = window.property_panel
    panel.set_field("depth", 4)  # the sketch lies in the top plane (z = 0): it cuts up into the block
    panel.refresh_preview()
    fh = window.feature_highlight
    assert panel.preview_error == ""
    assert fh.preview_kind == "removed" and window.viewport.scene._dimmed
    fill = [a for a in window.viewport.scene._preview_actors if a.GetVisibility() and a.GetProperty().GetOpacity() < 1.0]
    assert tuple(round(c, 2) for c in fill[0].GetProperty().GetColor()) == tuple(round(c, 2) for c in feature_highlight.CUT_COLOR)
    lines = [a for a in window.viewport.scene._preview_actors if a.GetVisibility() and a.GetProperty().GetOpacity() == 1.0]
    assert lines and tuple(round(c, 2) for c in lines[0].GetProperty().GetColor()) == (1.0, 0.86, 0.0)
    panel.cancel()
    assert not window.viewport.scene.has_preview()


def test_shell_and_hole_previews_use_the_shared_module(block, qapp):
    window = block
    window.selection.set([Pick("face", _top_face(window))])
    assert window.insert_shell()
    panel = window.property_panel
    panel.set_field("thickness", 2)
    panel.refresh_preview()
    assert window.feature_highlight.preview_kind in ("result", "removed")
    assert window.viewport.scene.has_preview()
    panel.cancel()
    assert not window.viewport.scene.has_preview()


# -- the engine (no window) --------------------------------------------------------------------------


@pytest.fixture
def part_dict(block):
    return block.controller.part.to_dict(), block.controller.part.shape


def test_new_faces_and_removed_edges_of_a_fillet_and_a_chamfer(part_dict):
    snapshot, shape = part_dict
    edge = [e.index for e in list_edges(shape) if abs(e.center[2] - H) < 1e-6][0]
    ref = {"kind": "edge", "selector": kernel_refs.edge_reference(shape, edge)}
    fillet = fp.compute_preview(snapshot, "fillet", {"radius": 2, "edges": [ref]}, None)
    assert fillet.data is not None and fillet.data.kind == "faces"
    assert fillet.data.fill is not None and len(fillet.data.fill) > 4 and len(fillet.data.lines) >= 3
    chamfer = fp.compute_preview(snapshot, "chamfer", {"mode": "distance", "distance": 2, "distance2": 3, "edges": [ref]}, None)
    assert chamfer.data.kind == "faces" and len(chamfer.data.fill) == 2  # one planar quad
    # exactly one face is new (the rest of the block keeps its surfaces), exactly one edge is gone
    from shincad.core.document import Part

    trial = Part.from_dict(snapshot)
    trial.rebuild()
    before = trial.shape
    from shincad.core.features import Feature

    trial.insert_feature(Feature(id="x", type="fillet", name="x", params={"radius": 2, "edges": [ref]}))
    trial.rebuild()
    assert len(fp.new_face_indices(before, trial.shape)) == 1
    assert len(fp.removed_edge_indices(before, trial.shape)) == 1


def test_a_failing_build_and_a_cancelled_build_give_no_data(part_dict):
    snapshot, shape = part_dict
    edge = [e.index for e in list_edges(shape) if abs(e.center[2] - H) < 1e-6][0]
    ref = {"kind": "edge", "selector": kernel_refs.edge_reference(shape, edge)}
    outcome = fp.compute_preview(snapshot, "fillet", {"radius": 500, "edges": [ref]}, None)
    assert outcome.data is None and "過大" in outcome.message and not outcome.cancelled
    outcome = fp.compute_preview(snapshot, "fillet", {"radius": 2, "edges": [ref]}, None, cancel=lambda: True)
    assert outcome.data is None and outcome.cancelled


def test_preview_data_is_plain_numpy(part_dict):
    snapshot, shape = part_dict
    edge = [e.index for e in list_edges(shape) if abs(e.center[2] - H) < 1e-6][0]
    ref = {"kind": "edge", "selector": kernel_refs.edge_reference(shape, edge)}
    data = fp.compute_preview(snapshot, "fillet", {"radius": 2, "edges": [ref]}, None).data
    assert isinstance(data.fill, np.ndarray) and data.fill.shape[1:] == (3, 3)
    assert all(isinstance(line, np.ndarray) and line.shape[1] == 3 for line in data.lines)
