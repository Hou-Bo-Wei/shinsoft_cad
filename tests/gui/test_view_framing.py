"""Tests for model framing margins in standard and fit views.

Standalone offscreen vtkRenderWindow, no Qt: for several window sizes and
view directions the projected corners of the model bounds must stay at
least 6% of the window dimension away from every edge, and the framing
must be maximal: the most extreme projected bounds corner over all 8
corners and both axes sits at exactly FRAMING_FILL (0.80) of the half
window extent (fill cannot be increased without clipping a corner).
Datum size for a 200-long model pins the 1.1 multiplier.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("vtk")

import vtk  # noqa: E402

from shincad.app import show_demo_box  # noqa: E402
from shincad.gui.scene import Scene  # noqa: E402
from shincad.kernel.primitives import make_box  # noqa: E402

MARGIN_RATIO = 0.06
FRAMING_FILL = 0.80
FILL_EPS = 1e-6
SIZES = [(800, 600), (600, 800), (760, 750)]
VIEWS = ("iso", "front", "top", "right")


def _load_png(path):
    reader = vtk.vtkPNGReader()
    reader.SetFileName(str(path))
    reader.Update()
    data = reader.GetOutput()
    dims = data.GetDimensions()
    arr = np.frombuffer(data.GetPointData().GetScalars(), dtype=np.uint8)
    return dims, arr.reshape(dims[1], dims[0], -1)


def _empty_pixels(width: int, height: int) -> np.ndarray:
    """Render the bare (datum-free) background at the given size."""
    empty = Scene()
    for actor in list(empty.datum.all_actors()):
        empty.renderer.RemoveActor(actor)
    window = _make_window(empty, (width, height))
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(window)
    grabber.Update()
    image = grabber.GetOutput()
    dims = image.GetDimensions()
    arr = np.frombuffer(image.GetPointData().GetScalars(), dtype=np.uint8)
    empty.renderer.SetRenderWindow(None)
    window.Finalize()
    return arr.reshape(dims[1], dims[0], -1)


def _projected_extents(
    renderer: vtk.vtkRenderer,
    bounds: tuple[float, float, float, float, float, float],
    width: int,
    height: int,
) -> tuple[float, float, float, float, float]:
    """Project all 8 bound corners: left, right, bottom, top, max |NDC|.

    ``max_ndc`` is the maximum over all corners and both axes of
    ``abs(2*px/width - 1)`` / ``abs(2*py/height - 1)``, i.e. how far the
    most extreme projected point reaches toward a window edge, normalized
    so that 0.80 == FRAMING_FILL.
    """
    xs = (bounds[0], bounds[1])
    ys = (bounds[2], bounds[3])
    zs = (bounds[4], bounds[5])
    min_x = max_x = min_y = max_y = None
    max_ndc = 0.0
    for x in xs:
        for y in ys:
            for z in zs:
                renderer.SetWorldPoint(x, y, z, 1.0)
                renderer.WorldToDisplay()
                px, py, _ = renderer.GetDisplayPoint()
                min_x = px if min_x is None else min(min_x, px)
                max_x = px if max_x is None else max(max_x, px)
                min_y = py if min_y is None else min(min_y, py)
                max_y = py if max_y is None else max(max_y, py)
                max_ndc = max(max_ndc, abs(2.0 * px / width - 1.0), abs(2.0 * py / height - 1.0))
    return (min_x, min_y, max_x, max_y, max_ndc)


def _assert_framing(
    scene: Scene,
    window: vtk.vtkRenderWindow,
    width: int,
    height: int,
    context: str,
) -> None:
    renderer = scene.renderer
    bounds = scene.model_bounds()
    assert bounds is not None, f"{context}: no model bounds"
    min_x, min_y, max_x, max_y, max_ndc = _projected_extents(renderer, bounds, width, height)

    left, right = min_x, width - max_x
    bottom, top = min_y, height - max_y
    label = f"{context} margins (left,right,bottom,top)=({left:.1f},{right:.1f},{bottom:.1f},{top:.1f})"
    assert left >= MARGIN_RATIO * width - 1e-6, label
    assert right >= MARGIN_RATIO * width - 1e-6, label
    assert bottom >= MARGIN_RATIO * height - 1e-6, label
    assert top >= MARGIN_RATIO * height - 1e-6, label

    # Maximization: fill cannot be increased without clipping the extreme
    # corner, so the extreme projection must land exactly on FILL.
    assert max_ndc == pytest.approx(FRAMING_FILL, abs=FILL_EPS), (
        f"{context}: max_ndc {max_ndc:.9f} != {FRAMING_FILL}"
    )


def _render_and_assert(scene: Scene, size: tuple[int, int], view: str | None, tag: str) -> None:
    window = _make_window(scene, size)
    try:
        if view is None:
            scene.fit()
        else:
            scene.set_view(view)
        _assert_framing(scene, window, size[0], size[1], f"{tag} size={size} view={view or 'fit'}")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


def _make_window(scene: Scene, size: tuple[int, int]) -> vtk.vtkRenderWindow:
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(int(size[0]), int(size[1]))
    window.AddRenderer(scene.renderer)
    window.Render()
    return window


CASES = [
    ("demo100x60x40", True, (0.0, 0.0, 0.0)),
    ("slender200x10x10", False, (0.0, 0.0, 0.0)),
    ("offset80x80x80", False, (500.0, 0.0, 0.0)),
]


def _build_scene(which: str, demo: bool, translate: tuple[float, float, float]) -> Scene:
    scene = Scene()
    if demo:
        show_demo_box(scene)
    else:
        shape = make_box(200.0, 10.0, 10.0) if which == "slender200x10x10" else make_box(80.0, 80.0, 80.0)
        if translate != (0.0, 0.0, 0.0):
            shape = shape.translate(translate)
        scene.show_shape(shape)
        scene.reset_camera_iso()
    return scene


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(("which", "demo", "translate"), CASES)
@pytest.mark.parametrize("view", VIEWS)
def test_set_view_margins(size, which, demo, translate, view):
    scene = _build_scene(which, demo, translate)
    _render_and_assert(scene, size, view, which)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(("which", "demo", "translate"), CASES)
def test_fit_margins(size, which, demo, translate):
    scene = _build_scene(which, demo, translate)
    # fit() keeps the current direction: first point the camera somewhere
    # meaningful, then fit must give the same margins as set_view would.
    scene.set_view("iso")
    _render_and_assert(scene, size, None, which)
    scene.set_view("front")
    _render_and_assert(scene, size, None, which)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(("which", "demo", "translate"), CASES)
@pytest.mark.parametrize("view", VIEWS)
def test_parallel_projection_margins(size, which, demo, translate, view):
    """D1: the parallel (orthographic) branch of _frame_camera must land the
    most extreme projection exactly on FRAMING_FILL for every aspect ratio."""
    scene = _build_scene(which, demo, translate)
    scene.renderer.GetActiveCamera().ParallelProjectionOn()
    _render_and_assert(scene, size, view, which)


def test_datum_size_multiplier_after_show_shape():
    scene = Scene()
    scene.show_shape(make_box(200.0, 10.0, 10.0))
    assert scene.datum.half_extent == pytest.approx(1.1 * 200.0)


TINY_EDGES = (0.05, 0.2, 1.0)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("edge", TINY_EDGES)
@pytest.mark.parametrize("parallel", [False, True])
def test_tiny_model_framing_reaches_full_fill(size, edge, parallel, tmp_path):
    """A 1.0 mm framing floor crushed 0.2 mm models to ~16% and 0.05 mm to
    ~4% of the window; framing must instead honor the camera module's own
    minimum-distance clamp, so the extreme projection lands exactly on
    FRAMING_FILL for every tiny size in both projections."""
    scene = Scene()
    scene.show_shape(make_box(edge, edge, edge))
    window = _make_window(scene, size)
    try:
        if parallel:
            scene.renderer.GetActiveCamera().ParallelProjectionOn()
        scene.set_view("iso")
        _assert_framing(scene, window, size[0], size[1], f"tiny edge={edge}")

        camera = scene.renderer.GetActiveCamera()
        pos = tuple(camera.GetPosition())
        focal = tuple(camera.GetFocalPoint())
        distance = math.dist(pos, focal)
        direction = tuple((focal[i] - pos[i]) / distance for i in range(3))
        bounds = scene.model_bounds()
        depths = []
        for x in (bounds[0], bounds[1]):
            for y in (bounds[2], bounds[3]):
                for z in (bounds[4], bounds[5]):
                    depths.append(
                        (x - pos[0]) * direction[0]
                        + (y - pos[1]) * direction[1]
                        + (z - pos[2]) * direction[2]
                    )
        near, far = camera.GetClippingRange()
        assert near <= min(depths) + 1e-9 and max(depths) <= far, (
            f"corners outside clipping range: near={near} far={far} depths=({min(depths)}, {max(depths)})"
        )

        scene.datum.set_visible("origin", False)
        scene.datum.set_visible("axes", False)
        scene.datum.set_visible("planes", False)
        rendered = tmp_path / f"tiny_{edge}_{parallel}.png"
        scene.render_to_png(rendered, size=size)
        _, pixels = _load_png(rendered)
        background = _empty_pixels(size[0], size[1])
        differing = np.any(pixels[:, :, :3] != background[:, :, :3], axis=2)
        assert differing.mean() > 0.005, (
            f"tiny box must be drawn: only {differing.mean():.4%} pixels differ"
        )
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


def test_datum_plane_fill_opacity():
    scene = Scene()
    display = scene.datum
    fills = [
        actor
        for actor in display.group_actors("planes")
        if actor.GetMapper().GetInput().GetPolys().GetNumberOfCells() > 0
    ]
    assert len(fills) == 3
    for actor in fills:
        assert actor.GetProperty().GetOpacity() == pytest.approx(0.07)


def test_datum_plane_border_width_and_opacity():
    scene = Scene()
    display = scene.datum
    borders = [
        actor
        for actor in display.group_actors("planes")
        if actor.GetMapper().GetInput().GetLines().GetNumberOfCells() > 0
    ]
    assert len(borders) == 3
    for actor in borders:
        props = actor.GetProperty()
        assert props.GetLineWidth() == pytest.approx(1.0)
        assert props.GetOpacity() == pytest.approx(0.55)


def test_datum_origin_sphere_radius():
    scene = Scene()
    display = scene.datum
    actor = display.group_actors("origin")[0]
    bounds = actor.GetMapper().GetInput().GetBounds()
    expected = 2 * 0.018 * display.half_extent
    for axis in range(3):
        assert (bounds[2 * axis + 1] - bounds[2 * axis]) == pytest.approx(expected, rel=2e-2)
