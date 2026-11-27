"""Scene.render_to_png clips for the exported size, not the previous one.

Offscreen vtkRenderWindow, no Qt.
"""

from __future__ import annotations

import pytest

pytest.importorskip("vtk")

import numpy as np  # noqa: E402
import vtk  # noqa: E402
from vtkmodules.util.numpy_support import vtk_to_numpy  # noqa: E402

from shincad.gui.scene import Scene  # noqa: E402
from shincad.kernel.primitives import make_box  # noqa: E402


def _image_pixels(image: vtk.vtkImageData) -> np.ndarray:
    width, height, _ = image.GetDimensions()
    flat = vtk_to_numpy(image.GetPointData().GetScalars())
    return flat.reshape(height, width, -1)[:, :, :3].astype(int)


def _offset_scene() -> Scene:
    scene = Scene()
    scene.show_shape(make_box(100.0, 60.0, 40.0).translate((0.0, 0.0, 300.0)))
    scene.set_view("iso")
    return scene


def _reference(size: tuple[int, int]) -> np.ndarray:
    """The same scene drawn with the range computed for a window of ``size``."""
    scene = _offset_scene()
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(*size)
    window.AddRenderer(scene.renderer)
    window.Render()
    scene.refresh_clipping_range()
    window.Render()
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(window)
    grabber.Update()
    pixels = _image_pixels(grabber.GetOutput()).copy()
    scene.renderer.SetRenderWindow(None)
    window.Finalize()
    return pixels


@pytest.mark.parametrize("size", [(1600, 600), (1600, 400)])
def test_export_clips_for_the_output_size(tmp_path, size):
    scene = _offset_scene()
    camera = scene.renderer.GetActiveCamera()
    before = camera.GetClippingRange()
    path = tmp_path / "export.png"
    scene.render_to_png(path, size=size)
    # Exporting must not leave the camera with the export's range.
    assert camera.GetClippingRange() == before

    reader = vtk.vtkPNGReader()
    reader.SetFileName(str(path))
    reader.Update()
    exported = _image_pixels(reader.GetOutput())
    reference = _reference(size)
    assert exported.shape == reference.shape
    wrong = int((np.abs(exported - reference).sum(axis=2) > 8).sum())
    assert wrong == 0, f"{wrong} pixels differ from a render clipped for {size}"
