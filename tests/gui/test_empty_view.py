"""An empty document must show a sensible default view (regression: solid yellow screen)."""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("vtk")

import vtk  # noqa: E402

from shincad.gui.datum import DEFAULT_HALF_EXTENT  # noqa: E402
from shincad.gui.scene import Scene  # noqa: E402


def _distance(scene: Scene) -> float:
    camera = scene.renderer.GetActiveCamera()
    return math.dist(camera.GetPosition(), camera.GetFocalPoint())


def _yellow_fraction(path) -> float:
    reader = vtk.vtkPNGReader()
    reader.SetFileName(str(path))
    reader.Update()
    data = reader.GetOutput()
    w, h, _ = data.GetDimensions()
    arr = np.frombuffer(data.GetPointData().GetScalars(), dtype=np.uint8).reshape(h, w, -1).astype(int)
    yellow = (arr[..., 0] > 180) & (arr[..., 1] > 150) & (arr[..., 2] < 120)
    return float(yellow.mean())


def test_empty_scene_fit_frames_default_extent() -> None:
    scene = Scene()
    scene.set_view("iso")
    assert _distance(scene) > DEFAULT_HALF_EXTENT
    scene.fit()
    assert _distance(scene) > DEFAULT_HALF_EXTENT


def test_empty_scene_render_is_not_filled_with_the_origin_marker(tmp_path) -> None:
    scene = Scene()
    scene.reset_camera_iso()
    path = tmp_path / "empty.png"
    scene.render_to_png(str(path))
    assert _yellow_fraction(path) < 0.05


def test_empty_scene_fit_is_independent_of_plane_visibility() -> None:
    scene = Scene()
    for name in ("top", "front", "right"):
        scene.datum.set_plane_visible(name, False)
    scene.fit()
    assert _distance(scene) > DEFAULT_HALF_EXTENT


def test_fresh_main_window_and_cleared_document_have_a_sane_camera() -> None:
    from PySide6.QtWidgets import QApplication

    from shincad.gui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        window.show()
        app.processEvents()
        assert _distance(window.viewport.scene) > DEFAULT_HALF_EXTENT
        window.viewport.set_view("front")
        window.viewport.fit_all()
        assert _distance(window.viewport.scene) > DEFAULT_HALF_EXTENT
    finally:
        window.viewport.finalize()
        window.close()
