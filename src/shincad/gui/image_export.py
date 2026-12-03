"""輸出影像: render the model of a scene into a PNG at a chosen size, offscreen.

A fresh renderer shows copies of the scene's model actors (the live window is never touched), the camera is the
scene's own, widened or narrowed so that the picture keeps the horizontal extent of the live view. Anti-aliasing is
supersampling: the picture is rendered at ``antialias`` times the size and averaged down, which does not depend on
the graphics driver's multisampling.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from vtkmodules.util import numpy_support

from shincad.gui import vtk_api as vtk
from shincad.gui.scene import Scene, add_light_kit

__all__ = ["BACKGROUNDS", "MAX_SIZE", "ImageOptions", "render_image", "render_image_array"]

#: Background choices: key -> menu text.
BACKGROUNDS = {
    "white": "白色",
    "gradient": "漸層（淺藍）",
    "current": "與視圖相同",
    "transparent": "透明",
}
MAX_SIZE = 8192
_GRADIENT = ((1.0, 1.0, 1.0), (0.70, 0.77, 0.88))  # bottom, top


@dataclass(frozen=True)
class ImageOptions:
    """Size in pixels, background (a key of :data:`BACKGROUNDS`) and the anti-aliasing factor (1 = off, up to 4)."""

    width: int = 1920
    height: int = 1080
    background: str = "white"
    antialias: int = 3

    def validated(self) -> "ImageOptions":
        if not (16 <= self.width <= MAX_SIZE and 16 <= self.height <= MAX_SIZE):
            raise ValueError(f"影像大小必須在 16～{MAX_SIZE} 像素之間，收到 {self.width} x {self.height}")
        if self.background not in BACKGROUNDS:
            raise ValueError(f"背景必須是 {'、'.join(BACKGROUNDS)} 之一，收到 {self.background!r}")
        factor = max(1, min(int(self.antialias), 4))
        while factor > 1 and max(self.width, self.height) * factor > MAX_SIZE * 2:
            factor -= 1
        return ImageOptions(int(self.width), int(self.height), self.background, factor)


def _live_aspect(scene: Scene) -> float:
    width, height = scene.renderer.GetSize()
    return width / height if width > 0 and height > 0 else 4.0 / 3.0


def render_image_array(scene: Scene, options: ImageOptions, extra_actors=(), extra_props=()) -> np.ndarray:  # type: ignore[no-untyped-def]
    """The picture as an (height, width, 4) uint8 RGBA array, top row first."""
    options = options.validated()
    factor = options.antialias
    transparent = options.background == "transparent"
    renderer = vtk.vtkRenderer()
    add_light_kit(renderer)  # the same lighting as the live view
    for actor in [*scene.export_actors(), *extra_actors]:
        copy = vtk.vtkActor()
        copy.ShallowCopy(actor)
        renderer.AddActor(copy)
    for prop in extra_props:  # props that cannot be copied as a vtkActor (scalar bars, billboard text) are shared
        renderer.AddViewProp(prop)
    if options.background == "current":
        renderer.SetBackground(scene.renderer.GetBackground())
        renderer.SetBackground2(scene.renderer.GetBackground2())
        renderer.SetGradientBackground(scene.renderer.GetGradientBackground())
    elif options.background == "gradient":
        renderer.SetBackground(*_GRADIENT[0])
        renderer.SetBackground2(*_GRADIENT[1])
        renderer.GradientBackgroundOn()
    else:
        renderer.SetBackground(1.0, 1.0, 1.0)
        if transparent:
            renderer.SetBackgroundAlpha(0.0)

    camera = vtk.vtkCamera()
    camera.DeepCopy(scene.renderer.GetActiveCamera())
    ratio = _live_aspect(scene) / (options.width / options.height)
    if ratio > 1.0:  # narrower than the live view: keep its horizontal extent
        if camera.GetParallelProjection():
            camera.SetParallelScale(camera.GetParallelScale() * ratio)
        else:
            half = math.tan(math.radians(camera.GetViewAngle()) / 2.0) * ratio
            camera.SetViewAngle(min(math.degrees(2.0 * math.atan(half)), 170.0))
    renderer.SetActiveCamera(camera)
    renderer.ResetCameraClippingRange()

    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetMultiSamples(0)
    if transparent:
        window.SetAlphaBitPlanes(1)
    window.SetSize(options.width * factor, options.height * factor)
    window.AddRenderer(renderer)
    window.Render()
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(window)
    grabber.SetInputBufferTypeToRGBA()
    grabber.ReadFrontBufferOff()
    grabber.Update()
    image = grabber.GetOutput()
    width, height, _ = image.GetDimensions()
    raw = numpy_support.vtk_to_numpy(image.GetPointData().GetScalars()).reshape(height, width, -1)
    if raw.shape[2] == 3:
        raw = np.concatenate([raw, np.full((height, width, 1), 255, dtype=raw.dtype)], axis=2)
    pixels = raw[::-1]  # VTK's first row is the bottom one
    if not transparent:
        pixels = pixels.copy()
        pixels[:, :, 3] = 255
    if factor > 1:
        h, w = (height // factor) * factor, (width // factor) * factor
        pixels = pixels[:h, :w].reshape(h // factor, factor, w // factor, factor, 4).mean(axis=(1, 3))
    window.Finalize()
    return np.ascontiguousarray(np.clip(np.rint(pixels), 0, 255).astype(np.uint8))


def render_image(scene: Scene, path: str, options: ImageOptions | None = None, extra_actors=()) -> tuple[int, int]:  # type: ignore[no-untyped-def]
    """Render ``scene`` into the PNG ``path``; returns the (width, height) written."""
    options = (options or ImageOptions()).validated()
    pixels = render_image_array(scene, options, extra_actors)
    height, width, _ = pixels.shape
    image = vtk.vtkImageData()
    image.SetDimensions(width, height, 1)
    flat = np.ascontiguousarray(pixels[::-1]).reshape(-1, 4)  # bottom row first again for VTK
    scalars = numpy_support.numpy_to_vtk(flat, deep=True, array_type=vtk.VTK_UNSIGNED_CHAR)
    scalars.SetNumberOfComponents(4)
    image.GetPointData().SetScalars(scalars)
    writer = vtk.vtkPNGWriter()
    writer.SetFileName(str(path))
    writer.SetInputData(image)
    writer.Write()
    return width, height
