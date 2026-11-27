"""PickScene: screen-space picking math on an offscreen VTK renderer (no Qt)."""

from __future__ import annotations

import numpy as np
import pytest
import vtk

from shincad.gui.pick_scene import PickScene, View
from shincad.gui.selection import Pick
from shincad.kernel.primitives import make_box

WIDTH, HEIGHT = 400, 300


def _renderer(position, view_up=(0, 1, 0), parallel=True, scale=40.0):
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(WIDTH, HEIGHT)
    renderer = vtk.vtkRenderer()
    window.AddRenderer(renderer)
    camera = renderer.GetActiveCamera()
    camera.SetFocalPoint(20, 15, 5)
    camera.SetPosition(*position)
    camera.SetViewUp(*view_up)
    camera.SetParallelProjection(parallel)
    camera.SetParallelScale(scale)
    camera.SetClippingRange(1.0, 3000.0)
    return window, renderer


@pytest.fixture
def top_down():
    window, renderer = _renderer((20, 15, 500))
    scene = PickScene()
    scene.set_model(make_box(40, 30, 10))
    yield scene, View(renderer)
    del window


def _pixel(view, world):
    xy, _ = view.project(np.array([world], dtype=float))
    return float(xy[0, 0]), float(xy[0, 1])


def test_view_projects_and_unprojects_consistently(top_down):
    _, view = top_down
    x, y = _pixel(view, (20, 15, 10))
    assert (x, y) == pytest.approx((WIDTH / 2, HEIGHT / 2), abs=1.0)
    origin, direction = view.ray(x, y)
    assert direction == pytest.approx((0, 0, -1), abs=1e-6)
    assert origin[:2] == pytest.approx((20, 15), abs=0.1)


def test_face_vertex_edge_priority_and_misses(top_down):
    scene, view = top_down
    assert scene.pick(view, *_pixel(view, (20, 15, 10))) == Pick("face", 5)
    corner = scene.pick(view, *_pixel(view, (0, 0, 10)))
    assert corner is not None and corner.kind == "vertex"
    # 3 px off a corner is still the vertex, 12 px off along the edge is the edge
    x, y = _pixel(view, (0, 0, 10))
    assert scene.pick(view, x + 3, y + 3).kind == "vertex"
    mid = scene.pick(view, *_pixel(view, (20, 0, 10)))
    assert mid is not None and mid.kind == "edge"
    assert scene.pick(view, 3, 3) is None


def test_the_top_edge_wins_over_the_bottom_edge_it_hides(top_down):
    scene, view = top_down
    edge = scene.pick(view, *_pixel(view, (20, 0, 10)))
    center = np.array(scene.geometry(edge).lines[0]).mean(axis=0)
    assert center[2] == pytest.approx(10)  # the edge on the top face, not the one below it
    vertex = scene.pick(view, *_pixel(view, (0, 0, 10)))
    assert scene.geometry(vertex).points[0][2] == pytest.approx(10)


def test_edges_and_vertices_behind_the_block_are_not_pickable():
    window, renderer = _renderer((500, -300, 400), view_up=(0, 0, 1), scale=60.0)
    renderer.GetActiveCamera().SetFocalPoint(20, 15, 5)
    scene = PickScene()
    scene.set_model(make_box(40, 30, 10))
    view = View(renderer)
    back_corner = (0, 30, 0)  # hidden behind the block seen from +X -Y +Z
    pick = scene.pick(view, *_pixel(view, back_corner))
    assert pick is not None and pick.kind == "face"
    near_corner = scene.pick(view, *_pixel(view, (40, 0, 10)))
    assert near_corner is not None and near_corner.kind == "vertex"
    del window


def test_perspective_views_work_too():
    window, renderer = _renderer((120, -150, 140), view_up=(0, 0, 1), parallel=False)
    scene = PickScene()
    scene.set_model(make_box(40, 30, 10))
    view = View(renderer)
    assert scene.pick(view, *_pixel(view, (20, 15, 10))) == Pick("face", 5)
    assert scene.pick(view, 2, 2) is None
    del window


def test_thin_items_beat_faces_and_planes_are_picked_by_border(top_down):
    scene, view = top_down
    square = [(-20, -20, 0), (60, -20, 0), (60, 50, 0), (-20, 50, 0)]
    scene.set_planes({Pick("datum_plane", key="top"): square})
    scene.set_axes({Pick("ref_axis", key="f2"): ((20, 15, 12), (20, 40, 12))})
    scene.set_wires({"f1": [np.array([(5, 5, 10), (35, 5, 10)], dtype=float)]})
    scene.set_origin((50, 40, 0))
    assert scene.pick(view, *_pixel(view, (60, 15, 0))) == Pick("datum_plane", key="top")
    assert scene.pick(view, *_pixel(view, (20, 36, 12))) == Pick("ref_axis", key="f2")
    assert scene.pick(view, *_pixel(view, (20, 5, 10))) == Pick("sketch", key="f1")
    assert scene.pick(view, *_pixel(view, (50, 40, 0))) == Pick("origin")
    # inside the plane, away from its border and from the model: nothing (fills are not pickable)
    assert scene.pick(view, *_pixel(view, (50, 10, 0))) is None


def test_geometry_and_has_describe_the_picks(top_down):
    scene, view = top_down
    scene.set_planes({Pick("ref_plane", key="f3"): [(0, 0, 3), (4, 0, 3), (4, 4, 3), (0, 4, 3)]})
    face = scene.geometry(Pick("face", 5))
    assert face.triangles is not None and len(face.triangles) == 2
    assert scene.has(Pick("face", 5)) and not scene.has(Pick("face", 99))
    assert scene.has(Pick("edge", 0)) and scene.has(Pick("vertex", 7)) and not scene.has(Pick("vertex", 8))
    plane = scene.geometry(Pick("ref_plane", key="f3"))
    assert len(plane.triangles) == 2 and len(plane.lines[0]) == 5
    assert not scene.has(Pick("ref_plane", key="missing"))
    assert not scene.has(Pick("origin"))  # no origin set
    scene.set_model(None)
    assert scene.pick(view, 200, 150) is None and scene.face_count == 0
