"""The origin sphere is sized after the part, so it never swallows a small one.

Offscreen vtkRenderWindow, no Qt, every datum group visible as in the app.
"""

from __future__ import annotations

import pytest

pytest.importorskip("vtk")

import numpy as np  # noqa: E402
import vtk  # noqa: E402
from vtkmodules.util.numpy_support import vtk_to_numpy  # noqa: E402

from shincad.gui.datum import DEFAULT_HALF_EXTENT, DatumDisplay  # noqa: E402
from shincad.gui.scene import Scene  # noqa: E402
from shincad.kernel.primitives import make_box  # noqa: E402

SIZE = (800, 600)


def _pixels(window: vtk.vtkRenderWindow) -> np.ndarray:
    window.Render()
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(window)
    grabber.Update()
    image = grabber.GetOutput()
    width, height, _ = image.GetDimensions()
    flat = vtk_to_numpy(image.GetPointData().GetScalars())
    return flat.reshape(height, width, -1)[:, :, :3].astype(int)


def _model_pixels(scene: Scene, window: vtk.vtkRenderWindow) -> int:
    """Pixels that change when the model is hidden (datum and range kept)."""
    shown = _pixels(window)
    for actor in scene._actors:
        actor.SetVisibility(False)
    hidden = _pixels(window)
    for actor in scene._actors:
        actor.SetVisibility(True)
    return int((np.abs(shown - hidden).sum(axis=2) > 8).sum())


def _radius(display: DatumDisplay) -> float:
    bounds = display.group_actors("origin")[0].GetMapper().GetInput().GetBounds()
    return (bounds[1] - bounds[0]) / 2.0


@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize(
    ("offset", "view"),
    [
        (0.0, "iso"),
        (0.0, "front"),
        (0.0, "top"),
        (0.0, "left"),
        # The origin lies on the line of sight, in front of the part.
        (5.0, "left"),
    ],
)
def test_tiny_part_stays_visible_with_the_default_datum(parallel, offset, view):
    scene = Scene()
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(*SIZE)
    window.AddRenderer(scene.renderer)
    window.Render()
    try:
        scene.renderer.GetActiveCamera().SetParallelProjection(parallel)
        scene.show_shape(make_box(0.05, 0.05, 0.05).translate((offset, 0.0, 0.0)))
        scene.set_view(view)
        assert scene.datum.is_visible("origin")
        with_marker = _model_pixels(scene, window)
        scene.datum.set_visible("origin", False)
        scene.refresh_clipping_range()
        without_marker = _model_pixels(scene, window)
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()
    assert without_marker > 0.05 * SIZE[0] * SIZE[1], "scenario broken: part not framed"
    assert with_marker >= 0.9 * without_marker, (
        f"origin marker hides the part: {with_marker} of {without_marker} pixels left"
    )


def test_marker_follows_the_part_while_the_planes_keep_their_floor():
    scene = Scene()
    scene.show_shape(make_box(0.05, 0.05, 0.05))
    assert scene.datum.half_extent == pytest.approx(10.0)
    assert _radius(scene.datum) == pytest.approx(0.018 * 1.1 * 0.05, rel=2e-2)


def test_marker_follows_part_size_not_its_distance_from_the_origin():
    scene = Scene()
    scene.show_shape(make_box(2.0, 1.0, 1.0).translate((500.0, 0.0, 0.0)))
    assert scene.datum.half_extent == pytest.approx(1.1 * 502.0)
    assert _radius(scene.datum) == pytest.approx(0.018 * 1.1 * 2.0, rel=2e-2)


def test_marker_of_an_ordinary_part_still_follows_the_datum_size():
    scene = Scene()
    scene.show_shape(make_box(100.0, 60.0, 40.0))
    assert _radius(scene.datum) == pytest.approx(0.018 * 110.0, rel=2e-2)


def test_marker_is_rebuilt_when_only_the_part_size_changes():
    scene = Scene()
    scene.show_shape(make_box(4.0, 4.0, 4.0))
    first = _radius(scene.datum)
    scene.clear()
    scene.show_shape(make_box(0.5, 0.5, 0.5))
    assert scene.datum.half_extent == pytest.approx(10.0)
    assert _radius(scene.datum) < first / 4.0


def test_clearing_the_scene_restores_the_default_marker():
    scene = Scene()
    scene.show_shape(make_box(0.05, 0.05, 0.05))
    scene.clear()
    assert _radius(scene.datum) == pytest.approx(0.018 * DEFAULT_HALF_EXTENT, rel=2e-2)


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf")])
def test_invalid_marker_extent_is_rejected_without_side_effects(bad):
    display = DatumDisplay(vtk.vtkRenderer())
    before = _radius(display)
    with pytest.raises(ValueError):
        display.set_size(80.0, marker_extent=bad)
    assert display.half_extent == DEFAULT_HALF_EXTENT
    assert _radius(display) == before
