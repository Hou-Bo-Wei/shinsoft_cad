"""Tests for the VTK Scene offscreen rendering."""

from __future__ import annotations

import numpy as np
import pytest

from shincad.gui.scene import Scene, to_polydata
from shincad.kernel.mesh import tessellate
from shincad.kernel.primitives import make_box


def _load_png(path):
    import vtk

    reader = vtk.vtkPNGReader()
    reader.SetFileName(str(path))
    reader.Update()
    data = reader.GetOutput()
    dims = data.GetDimensions()
    arr = np.frombuffer(data.GetPointData().GetScalars(), dtype=np.uint8)
    return dims, arr.reshape(dims[1], dims[0], -1)


def _render_scene_png(scene: Scene, path, size=(800, 600)):
    scene.render_to_png(path, size=size)
    return _load_png(path)


def test_to_polydata_builds_geometry():
    vertices, triangles = tessellate(make_box(10, 20, 30), 0.1, 0.1)
    poly = to_polydata(vertices, triangles)
    assert poly.GetNumberOfPoints() == vertices.shape[0]
    assert poly.GetNumberOfCells() == triangles.shape[0]


def test_show_shape_actor_count():
    scene = Scene()
    assert scene.actor_count() == 0
    scene.show_shape(make_box(10, 20, 30))
    assert scene.actor_count() == 2  # surface + feature edges
    scene.clear()
    assert scene.actor_count() == 0


def test_show_shape_duplicates_accumulate():
    scene = Scene()
    scene.show_shape(make_box(10, 10, 10))
    scene.show_shape(make_box(5, 5, 5))
    assert scene.actor_count() == 4


def test_render_to_png_proves_box_drawn(tmp_path):
    empty = Scene()
    _, empty_pixels = _render_scene_png(empty, tmp_path / "empty.png", size=(800, 600))

    scene = Scene()
    scene.show_shape(make_box(100, 60, 40))
    scene.reset_camera_iso()
    dims, box_pixels = _render_scene_png(scene, tmp_path / "box.png", size=(800, 600))

    assert (dims[0], dims[1]) == (800, 600)
    assert dims[2] == 1

    # The box image must differ from the empty background on a large fraction
    # of pixels - proves geometry was actually drawn, not just a gradient.
    diff = np.any(box_pixels[:, :, :3] != empty_pixels[:, :, :3], axis=2)
    assert diff.mean() > 0.05, f"only {diff.mean():.4%} pixels differ from empty scene"

    # Center pixel differs from background on the same horizontal row (x=5
    # stays background with this camera) - another proof the box is drawn.
    center = box_pixels[300, 400, :3].astype(int)
    same_row_bg = box_pixels[300, 5, :3].astype(int)
    assert not np.array_equal(center, same_row_bg)


@pytest.mark.parametrize(
    "size",
    [(640, 480), (512, 384)],
)
def test_render_custom_sizes(tmp_path, size):
    scene = Scene()
    scene.show_shape(make_box(50, 50, 50))
    scene.reset_camera_iso()
    path = tmp_path / f"s{size[0]}.png"
    scene.render_to_png(path, size=size)
    dims, _ = _load_png(path)
    assert (dims[0], dims[1]) == size
