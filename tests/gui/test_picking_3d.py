"""3D selection in the real main window: hover, click, Ctrl+click, Esc, tree sync.

Real Qt platform and real VTK window on the secondary screen (see conftest);
mouse input is sent as real Qt events to the viewport widget.
"""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.pick_scene import View  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_edges, list_faces  # noqa: E402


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
    """A 40 x 30 x 10 block in the iso view."""
    sketch_id = add_sketch(window.controller)
    extrude_id = add_extrude(window.controller, sketch_id, 10)
    _pump(qapp)
    window.viewport.iso_view()
    _pump(qapp)
    return window, sketch_id, extrude_id


class Mouse3D:
    """Real Qt mouse events at a world position of the 3D view."""

    def __init__(self, window, qapp) -> None:
        self.window = window
        self.qapp = qapp
        self.widget = window.viewport.input_widget

    def point(self, world) -> QPoint:
        view = View(self.window.viewport.scene.renderer)
        xy, _ = view.project(np.array([world], dtype=float))
        ratio = self.widget.devicePixelRatioF()
        return QPoint(round(xy[0, 0] / ratio), round((view.height - 1 - xy[0, 1]) / ratio))

    def _send(self, kind, point, button, buttons, modifier=Qt.KeyboardModifier.NoModifier) -> None:
        local = QPointF(point)
        event = QMouseEvent(kind, local, self.widget.mapToGlobal(local), button, buttons, modifier)
        QApplication.sendEvent(self.widget, event)
        _pump(self.qapp, 1)

    def move_to(self, point: QPoint) -> None:
        self._send(QEvent.Type.MouseMove, point, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton)

    def click_at(self, point: QPoint, ctrl: bool = False) -> None:
        modifier = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
        left = Qt.MouseButton.LeftButton
        self._send(QEvent.Type.MouseButtonPress, point, left, left, modifier)
        self._send(QEvent.Type.MouseButtonRelease, point, left, Qt.MouseButton.NoButton, modifier)

    def hover(self, world) -> None:
        self.move_to(self.point(world))

    def click(self, world, ctrl: bool = False) -> None:
        self.click_at(self.point(world), ctrl)


@pytest.fixture
def mouse(window, qapp):
    return Mouse3D(window, qapp)


def _top_face(window) -> int:
    return next(f.index for f in list_faces(window.controller.part.shape) if f.normal and f.normal[2] > 0.9)


def _near_camera(window, points):
    """The world point closest to the camera."""
    view = View(window.viewport.scene.renderer)
    _, depth = view.project(np.array(points, dtype=float))
    return points[int(np.argmin(depth))]


def _selected_layer_shows(window, part: str) -> bool:
    actors = {"fill": 0, "lines": 1, "points": 2}[part]
    return bool(window.picker._select_layer.actors()[actors].GetVisibility())


# -- hover ---------------------------------------------------------------------------------------------


def test_hovering_a_face_highlights_it_and_empty_space_clears_it(block, mouse):
    window, *_ = block
    top = _top_face(window)
    mouse.hover((20, 15, 10))
    assert window.picker.hover() == Pick("face", top)
    assert window.picker._hover_layer.actors()[0].GetVisibility()
    mouse.move_to(QPoint(3, 3))
    assert window.picker.hover() is None
    assert not window.picker._hover_layer.actors()[0].GetVisibility()
    assert len(window.selection) == 0  # hovering never selects


def test_hover_over_an_edge_and_a_vertex(block, mouse):
    window, *_ = block
    shape = window.controller.part.shape
    corner = _near_camera(window, [(v.X, v.Y, v.Z) for v in shape.Vertices()])
    mouse.hover(corner)
    pick = window.picker.hover()
    assert pick is not None and pick.kind == "vertex"
    vertex = shape.Vertices()[pick.index]
    assert (vertex.X, vertex.Y, vertex.Z) == pytest.approx(corner)
    edge = min(list_edges(shape), key=lambda e: View(window.viewport.scene.renderer).project(np.array([e.center]))[1][0])
    mouse.hover(edge.center)
    assert window.picker.hover() == Pick("edge", edge.index)


# -- click, Ctrl+click, Esc ----------------------------------------------------------------------------


def test_click_selects_a_face_and_highlights_it(block, mouse):
    window, *_ = block
    mouse.click((20, 15, 10))
    assert window.selection.items() == [Pick("face", _top_face(window))]
    assert _selected_layer_shows(window, "fill")
    assert not _selected_layer_shows(window, "points")


def test_click_selects_edges_and_vertices(block, mouse):
    window, *_ = block
    shape = window.controller.part.shape
    view = View(window.viewport.scene.renderer)
    edge = min(list_edges(shape), key=lambda e: view.project(np.array([e.center]))[1][0])
    mouse.click(edge.center)
    assert window.selection.items() == [Pick("edge", edge.index)]
    assert _selected_layer_shows(window, "lines")
    corner = _near_camera(window, [(v.X, v.Y, v.Z) for v in shape.Vertices()])
    mouse.click(corner)
    items = window.selection.items()
    assert len(items) == 1 and items[0].kind == "vertex"
    assert _selected_layer_shows(window, "points")


def test_ctrl_click_toggles_and_a_plain_click_replaces(block, mouse):
    window, *_ = block
    shape = window.controller.part.shape
    side = next(f for f in list_faces(shape) if f.normal and f.normal[1] < -0.9)
    top = _top_face(window)
    mouse.click((20, 15, 10))
    mouse.click(side.center, ctrl=True)
    kinds = {(p.kind, p.index) for p in window.selection.items()}
    assert kinds == {("face", top), ("face", side.index)}
    mouse.click(side.center, ctrl=True)
    assert window.selection.items() == [Pick("face", top)]
    mouse.click(side.center)
    assert window.selection.items() == [Pick("face", side.index)]


def test_click_on_empty_space_and_escape_clear_the_selection(block, mouse):
    window, *_ = block
    mouse.click((20, 15, 10))
    assert len(window.selection) == 1
    mouse.click_at(QPoint(3, 3))
    assert len(window.selection) == 0
    mouse.click((20, 15, 10))
    mouse.click_at(QPoint(3, 3), ctrl=True)  # Ctrl+click on nothing keeps the selection
    assert len(window.selection) == 1
    window.picker._escape.activated.emit()
    assert len(window.selection) == 0
    assert not _selected_layer_shows(window, "fill")


def test_faces_hide_the_edges_and_vertices_behind_them(block, mouse):
    window, *_ = block
    shape = window.controller.part.shape
    view = View(window.viewport.scene.renderer)
    far_edge = max(list_edges(shape), key=lambda e: view.project(np.array([e.center]))[1][0])
    pick = window.picker.pick_at(*_widget_xy(window, far_edge.center))
    assert pick is not None and pick.kind == "face"  # the block is in the way
    far_corner = max([(v.X, v.Y, v.Z) for v in shape.Vertices()], key=lambda p: view.project(np.array([p]))[1][0])
    pick = window.picker.pick_at(*_widget_xy(window, far_corner))
    assert pick is not None and pick.kind == "face"


def _widget_xy(window, world):
    view = View(window.viewport.scene.renderer)
    xy, _ = view.project(np.array([world], dtype=float))
    return float(xy[0, 0]), float(view.height - 1 - xy[0, 1])


def test_selection_is_dropped_when_the_model_is_rebuilt(block, mouse, qapp):
    window, _, extrude_id = block
    mouse.click((20, 15, 10))
    assert len(window.selection) == 1
    window.controller.execute(
        "feature_edit", {"part_id": window.controller.part_id, "feature_id": extrude_id, "params": {"depth": 12}}
    )
    _pump(qapp)
    assert len(window.selection) == 0


def test_picking_is_off_while_a_sketch_is_edited(block, mouse):
    window, *_ = block
    window.sketch_editor.begin_new("top")
    assert not window.picker.enabled
    window.picker.click(Pick("face", 0))
    window.picker._on_hover(10, 10)
    assert window.picker.hover() is None
    window.sketch_editor.cancel(ask=False)
    assert window.picker.enabled


# -- datum items, reference geometry, sketches --------------------------------------------------------


def _frame_empty_part(window, qapp) -> None:
    window.viewport.frame_bounds((-60, 60, -60, 60, -60, 60))
    _pump(qapp)


def test_origin_and_datum_planes_are_pickable_on_an_empty_part(window, mouse, qapp):
    _frame_empty_part(window, qapp)
    scene = window.viewport.scene
    mouse.click((0, 0, 0))
    assert window.selection.items() == [Pick("origin")]
    corners = scene.datum.plane_corners("top")
    # a quarter along the edge: the middle of an edge is shared with the border of another datum plane
    on_border = tuple(np.array(corners[0]) * 0.75 + np.array(corners[1]) * 0.25)
    mouse.click(on_border)
    assert window.selection.items() == [Pick("datum_plane", key="top")]
    # selecting a datum plane selects its tree item, and the other way round
    assert window.feature_tree.selected_plane() == "top"
    window.feature_tree.setCurrentItem(window.feature_tree.topLevelItem(0).child(3))
    assert window.selection.items() == [Pick("datum_plane", key="right")]
    assert _selected_layer_shows(window, "fill")
    # the fill of a plane is not clickable: it would swallow every click on empty space
    mouse.click_at(QPoint(3, 3))
    assert len(window.selection) == 0


def test_a_hidden_plane_and_the_hidden_origin_cannot_be_picked(window, mouse, qapp):
    _frame_empty_part(window, qapp)
    corners = window.viewport.scene.datum.plane_corners("top")
    border = tuple((np.array(corners[0]) + np.array(corners[1])) / 2)
    window.visibility_actions["top"].trigger()
    window.visibility_actions["origin"].trigger()
    mouse.click(border)
    assert Pick("datum_plane", key="top") not in window.selection
    mouse.click((0, 0, 0))
    assert Pick("origin") not in window.selection


def test_reference_plane_and_axis_are_drawn_pickable_and_linked_to_the_tree(window, mouse, qapp):
    _frame_empty_part(window, qapp)
    controller = window.controller
    plane = controller.execute(
        "feature_add",
        {"part_id": controller.part_id, "type": "ref_plane", "params": {"base": {"kind": "datum", "name": "top"}, "offset": 20}},
    ).data["feature_id"]
    axis = controller.execute(
        "feature_add",
        {
            "part_id": controller.part_id,
            "type": "ref_axis",
            "params": {"mode": "planes", "planes": [{"kind": "datum", "name": "front"}, {"kind": "datum", "name": "right"}]},
        },
    ).data["feature_id"]
    _pump(qapp)
    reference = window.viewport.scene.reference
    assert set(reference.planes) == {plane} and set(reference.axes) == {axis}
    corners = reference.planes[plane]
    assert all(c[2] == pytest.approx(20) for c in corners)
    # a quarter along the border: the middle of an edge lies on a standard plane's border too
    border = tuple(np.array(corners[1]) * 0.75 + np.array(corners[2]) * 0.25)
    mouse.click(border)
    assert window.selection.items() == [Pick("ref_plane", key=plane)]
    assert window.feature_tree.selected_feature_id() == plane
    segment = reference.axes[axis]
    mouse.click(tuple((np.array(segment[0]) + np.array(segment[1])) * 0.75))
    assert window.selection.items() == [Pick("ref_axis", key=axis)]
    assert window.feature_tree.selected_feature_id() == axis
    # the tree drives the 3D selection too
    window.feature_tree.select_feature(plane)
    assert window.selection.items() == [Pick("ref_plane", key=plane)]


def test_sketch_wires_are_pickable_and_select_their_feature(window, mouse, qapp):
    sketch_id = add_sketch(window.controller)  # 40 x 30 rectangle on top, no extrude yet
    _frame_empty_part(window, qapp)
    mouse.click((20, 0, 0))  # the middle of the rectangle's lower edge
    assert window.selection.items() == [Pick("sketch", key=sketch_id)]
    assert window.feature_tree.selected_feature_id() == sketch_id
    assert window.extrude_boss_action.isEnabled()


def test_face_pick_clears_the_tree_item_and_other_features_clear_the_selection(block, mouse):
    window, sketch_id, extrude_id = block
    window.feature_tree.select_feature(sketch_id)
    assert window.selection.items() == [Pick("sketch", key=sketch_id)]
    mouse.click((20, 15, 10))
    assert window.feature_tree.selected_key() is None
    window.feature_tree.select_feature(extrude_id)  # nothing to show in 3D for an extrude: a feature pick only
    assert window.selection.items() == [Pick("feature", key=extrude_id)]
    assert not window.picker.scene.has(Pick("feature", key=extrude_id))


def test_the_hover_highlight_is_not_drawn_on_something_already_selected(block, mouse):
    window, *_ = block
    mouse.click((20, 15, 10))
    mouse.hover((20, 15, 10))
    assert window.picker.hover() is None
    assert not window.picker._hover_layer.actors()[0].GetVisibility()
