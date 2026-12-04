"""Near-plane contracts: nothing of the model is cut away or bleeds through.

Offscreen vtkRenderWindow, no Qt. The window exists before show_shape, as in
the app: VTK caches its near-plane tolerance on first use, and without a
window it caches a coarser one that hides depth-precision defects.
"""

from __future__ import annotations

import itertools
import math
from contextlib import contextmanager

import pytest

pytest.importorskip("vtk")

import cadquery  # noqa: E402
import numpy as np  # noqa: E402
import vtk  # noqa: E402
from vtkmodules.util.numpy_support import vtk_to_numpy  # noqa: E402

from shincad.gui import camera as camera_mod  # noqa: E402
from shincad.gui.camera import CadInteractorStyle, reset_clipping_range  # noqa: E402
from shincad.gui.scene import Scene  # noqa: E402
from shincad.kernel.primitives import make_box  # noqa: E402

SIZE = (800, 600)
VIEWS = ("iso", "front", "top", "right")


@pytest.fixture
def open_view():
    """Factory for (scene, offscreen window) pairs, released after the test."""
    opened: list[tuple[Scene, vtk.vtkRenderWindow]] = []

    def factory(size: tuple[int, int] = SIZE) -> tuple[Scene, vtk.vtkRenderWindow]:
        scene = Scene()
        # These tests compare which geometry the near plane cuts, not shading: drop the light kit so VTK's single
        # automatic head light is used (with the key/fill lights, faces seen from inside the part are lit and tiny
        # near-plane differences that used to be dark-on-dark cross the colour threshold).
        scene.renderer.RemoveAllLights()
        window = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(1)
        window.SetSize(*size)
        window.AddRenderer(scene.renderer)
        window.Render()
        opened.append((scene, window))
        return scene, window

    yield factory
    for scene, window in opened:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


def _pixels(window: vtk.vtkRenderWindow) -> np.ndarray:
    window.Render()
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(window)
    grabber.Update()
    image = grabber.GetOutput()
    width, height, _ = image.GetDimensions()
    flat = vtk_to_numpy(image.GetPointData().GetScalars())
    return flat.reshape(height, width, -1)[:, :, :3].astype(int)


@contextmanager
def _hidden(actors: list):
    states = [actor.GetVisibility() for actor in actors]
    for actor in actors:
        actor.SetVisibility(False)
    try:
        yield
    finally:
        for actor, state in zip(actors, states):
            actor.SetVisibility(state)


def _model_depths(scene: Scene) -> list[float]:
    """View depths of the eight model-bounds corners."""
    camera = scene.renderer.GetActiveCamera()
    pos = np.array(camera.GetPosition())
    forward = np.array(camera.GetFocalPoint()) - pos
    forward /= np.linalg.norm(forward)
    bounds = scene.model_bounds()
    assert bounds is not None
    return [
        float(np.dot(np.array(corner) - pos, forward))
        for corner in itertools.product(bounds[0:2], bounds[2:4], bounds[4:6])
    ]


# ---------------------------------------------------------------------------
# Camera inside the bounds of a concave part
# ---------------------------------------------------------------------------

# A correct range differs from VTK's own only in how edge lines resolve
# against the faces they lie on; 0.05% of the frame allows for that.
WRONG_PIXEL_LIMIT = int(0.0005 * SIZE[0] * SIZE[1])


def _tray_with_post():
    tray = make_box(100.0, 100.0, 40.0).cut(
        make_box(80.0, 80.0, 30.0).translate((10.0, 10.0, 10.0))
    )
    post = cadquery.Solid.makeCylinder(
        12.0, 24.0, cadquery.Vector(50, 50, 10), cadquery.Vector(0, 0, 1)
    )
    return tray.fuse(post)


def _l_bracket():
    return make_box(100.0, 100.0, 8.0).fuse(make_box(8.0, 100.0, 100.0))


def _wrong_pixels_against_builtin(scene: Scene, window: vtk.vtkRenderWindow) -> int:
    """Current range vs VTK's built-in, model-only range; datum not drawn."""
    camera = scene.renderer.GetActiveCamera()
    current = camera.GetClippingRange()
    with _hidden(scene.datum.all_actors()):
        shown = _pixels(window)
        scene.renderer.ResetCameraClippingRange()
        reference = _pixels(window)
        camera.SetClippingRange(*current)
    return int((np.abs(shown - reference).sum(axis=2) > 30).sum())


def _camera_inside_model_bounds(scene: Scene) -> bool:
    bounds = scene.model_bounds()
    position = scene.renderer.GetActiveCamera().GetPosition()
    return all(bounds[2 * i] <= position[i] <= bounds[2 * i + 1] for i in range(3))


@pytest.mark.parametrize("make_part", [_tray_with_post, _l_bracket])
def test_zoom_and_orbit_inside_a_concave_part_match_vtk_builtin(open_view, make_part):
    scene, window = open_view()
    interactor = vtk.vtkRenderWindowInteractor()
    interactor.SetRenderWindow(window)
    style = CadInteractorStyle()
    style.attach(interactor, scene.renderer)
    interactor.Initialize()
    scene.show_shape(make_part())
    scene.set_view("right")

    inside = 0
    wrong: list[tuple[str, int]] = []
    for notch in range(1, 31):
        interactor.SetEventInformationFlipY(352, 259)
        interactor.MouseWheelForwardEvent()
        inside += _camera_inside_model_bounds(scene)
        wrong.append((f"zoom {notch}", _wrong_pixels_against_builtin(scene, window)))
    for step in range(12):
        interactor.SetEventInformationFlipY(400, 300)
        interactor.MiddleButtonPressEvent()
        interactor.SetEventInformationFlipY(423, 309 if step % 4 < 2 else 291)
        interactor.MouseMoveEvent()
        interactor.MiddleButtonReleaseEvent()
        inside += _camera_inside_model_bounds(scene)
        wrong.append((f"orbit {step}", _wrong_pixels_against_builtin(scene, window)))

    assert inside >= 5, f"scenario broken: camera inside the bounds only {inside} times"
    bad = [entry for entry in wrong if entry[1] > WRONG_PIXEL_LIMIT]
    assert not bad, f"{len(bad)} frames differ from the built-in range: {bad[:6]}"


# ---------------------------------------------------------------------------
# Synthetic boxes: camera at the origin looking along +Y, Z up
# ---------------------------------------------------------------------------


def _look_along_y(scene: Scene, parallel_scale: float | None = None) -> vtk.vtkCamera:
    camera = scene.renderer.GetActiveCamera()
    camera.SetPosition(0.0, 0.0, 0.0)
    camera.SetFocalPoint(0.0, 100.0, 0.0)
    camera.SetViewUp(0.0, 0.0, 1.0)
    if parallel_scale is not None:
        camera.ParallelProjectionOn()
        camera.SetParallelScale(parallel_scale)
    for actor in scene.datum.all_actors():
        actor.SetVisibility(False)
    return camera


def _add_cube(scene: Scene, bounds: tuple[float, ...], model: bool = True) -> vtk.vtkActor:
    source = vtk.vtkCubeSource()
    source.SetBounds(*bounds)
    source.Update()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(source.GetOutput())
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.SetUseBounds(model)
    scene.renderer.AddActor(actor)
    return actor


@pytest.mark.parametrize("y_min", [-10.0, 0.0])
def test_camera_inside_or_on_actor_bounds_drops_near_to_the_floor(open_view, y_min):
    scene, _ = open_view()
    camera = _look_along_y(scene)
    _add_cube(scene, (-10.0, 10.0, y_min, 10.0, -10.0, 10.0))
    reset_clipping_range(scene.renderer)
    near, far = camera.GetClippingRange()
    # The floor scales with the farthest in-view model depth (the cube's y max).
    assert near == pytest.approx(camera_mod.NEAR_FLOOR_RATIO * 10.0, rel=0.05)


def test_far_datum_does_not_raise_the_near_floor_inside_the_model(open_view):
    """Camera inside the model bounds: the floor follows the model's far depth.

    A datum actor reaching 100x farther than the model must not lift near
    above the surfaces the camera sits close to (they would lose faces).
    """
    scene, _ = open_view()
    camera = _look_along_y(scene)
    _add_cube(scene, (-10.0, 10.0, -10.0, 60.0, -10.0, 10.0))
    _add_cube(scene, (-1.0, 1.0, 5000.0, 6000.0, -1.0, 1.0), model=False)
    reset_clipping_range(scene.renderer)
    near, far = camera.GetClippingRange()
    assert far > 6000.0
    assert near < 0.2, f"near {near} was raised by the datum extent"
    assert near == pytest.approx(camera_mod.NEAR_FLOOR_RATIO * 60.0 * 1.0, rel=0.1)


@pytest.mark.parametrize("with_model", [True, False])
def test_near_floor_also_raises_a_small_positive_near(open_view, with_model):
    scene, _ = open_view()
    camera = _look_along_y(scene)
    _add_cube(scene, (-0.01, 0.01, 2.1, 100.0, -0.01, 0.01), model=False)
    if with_model:
        _add_cube(scene, (-1.0, 1.0, 50.0, 60.0, -1.0, 1.0))
    reset_clipping_range(scene.renderer)
    near, far = camera.GetClippingRange()

    unfloored = 2.1 - (far - 100.0)  # nearest depth minus the same margin as far
    ratio = 1e-2 if with_model else 1e-3
    assert 0.0 < unfloored < ratio * far, "scenario broken: near is not small positive"
    assert near == pytest.approx(ratio * far)


@pytest.mark.parametrize("model_depth", [0.5, 0.02])
def test_model_closer_than_the_raised_floor_is_not_clipped(open_view, model_depth):
    scene, _ = open_view()
    camera = _look_along_y(scene)
    _add_cube(scene, (-0.001, 0.001, model_depth, model_depth + 0.001, -0.001, 0.001))
    _add_cube(scene, (-1.0, 1.0, 99.0, 100.0, -1.0, 1.0))
    _add_cube(scene, (-0.001, 0.001, 0.001, 100.0, -0.001, 0.001), model=False)
    reset_clipping_range(scene.renderer)
    near, far = camera.GetClippingRange()
    assert model_depth < 1e-2 * far, "scenario broken: model beyond the raised floor"
    assert near <= model_depth
    assert near == pytest.approx(model_depth, rel=2 * camera_mod.NEAR_MODEL_HEADROOM)


def test_parallel_view_uses_parallel_side_planes(open_view):
    """A box off to the side and close to a parallel camera is on screen,
    although a perspective frustum would not contain it."""
    scene, window = open_view()
    camera = _look_along_y(scene, parallel_scale=50.0)
    _add_cube(scene, (-5.0, 5.0, 200.0, 210.0, -5.0, 5.0))
    aside = _add_cube(scene, (40.0, 50.0, 20.0, 30.0, -5.0, 5.0))
    reset_clipping_range(scene.renderer)
    near, far = camera.GetClippingRange()
    assert near <= 20.0 and far >= 210.0, f"range [{near}, {far}]"
    with_box = _pixels(window)
    with _hidden([aside]):
        without_box = _pixels(window)
    assert (np.abs(with_box - without_box).sum(axis=2) > 8).sum() > 1000


@pytest.mark.parametrize("parallel", [False, True])
def test_flat_face_seen_head_on_stays_inside_the_range(open_view, parallel):
    """A zero-thickness part with the datum hidden still needs near < far."""
    scene, window = open_view()
    for kind in ("origin", "axes", "planes"):
        scene.datum.set_visible(kind, False)
    camera = scene.renderer.GetActiveCamera()
    if parallel:
        camera.ParallelProjectionOn()
    face = cadquery.Face.makePlane(
        60.0, 40.0, basePnt=cadquery.Vector(0, 0, 0), dir=cadquery.Vector(0, -1, 0)
    )
    scene.show_shape(face)
    scene.set_view("front")
    near, far = camera.GetClippingRange()
    depths = _model_depths(scene)
    assert max(depths) - min(depths) < 1e-6, "scenario broken: face has depth"
    assert near < min(depths) * (1.0 - 1e-4)
    assert far > max(depths) * (1.0 + 1e-4)
    with_face = _pixels(window)
    with _hidden([a for a in _all_actors(scene) if a.GetUseBounds()]):
        without_face = _pixels(window)
    drawn = int((np.abs(with_face - without_face).sum(axis=2) > 8).sum())
    assert drawn > 0.2 * SIZE[0] * SIZE[1], f"face covers only {drawn} pixels"


def _all_actors(scene: Scene) -> list:
    collection = scene.renderer.GetActors()
    collection.InitTraversal()
    actors = []
    while (actor := collection.GetNextItemAsObject()) is not None:
        actors.append(actor)
    return actors


# ---------------------------------------------------------------------------
# Datum geometry close to the camera must not cost the model its precision
# ---------------------------------------------------------------------------

BLEED_SIZE = (760, 747)
# Dark pixels away from every visible edge: lines on hidden edges showing
# through faces. A couple of pixels of rasterisation noise pass.
BLEED_LIMIT = 2
DARK_PIXEL_SUM = 200


def _bleed_pixels(scene: Scene, window: vtk.vtkRenderWindow) -> int:
    """Hidden-edge pixels of the model drawn at the app's clipping range.

    Where the visible edges lie is taken from a render at a model-hugging
    range, by hiding the edge actors there. The datum is not drawn.
    """
    camera = scene.renderer.GetActiveCamera()
    current = camera.GetClippingRange()
    depths = _model_depths(scene)
    assert min(depths) > 0.0, "scenario broken: model not in front of the camera"
    assert current[0] <= min(depths), f"model clipped: near={current[0]} {min(depths)}"
    assert current[1] >= max(depths) or _partly_off_screen(scene)
    edges = scene._actors[1::2]
    with _hidden(scene.datum.all_actors()):
        shown = _pixels(window)
        camera.SetClippingRange(0.95 * min(depths), 1.05 * max(depths))
        with_edges = _pixels(window)
        with _hidden(edges):
            faces_only = _pixels(window)
        camera.SetClippingRange(*current)
    visible_edges = np.abs(with_edges - faces_only).sum(axis=2) > 8
    assert visible_edges.sum() > 100, "scenario broken: no edges drawn"
    grown = np.zeros_like(visible_edges)
    for dy, dx in itertools.product(range(-1, 2), repeat=2):
        grown |= np.roll(visible_edges, (dy, dx), axis=(0, 1))
    dark = (shown.sum(axis=2) < DARK_PIXEL_SUM) & (faces_only.sum(axis=2) >= DARK_PIXEL_SUM)
    return int((dark & ~grown).sum())


def _partly_off_screen(scene: Scene) -> bool:
    bounds = scene.model_bounds()
    renderer = scene.renderer
    width, height = renderer.GetRenderWindow().GetSize()
    for corner in itertools.product(bounds[0:2], bounds[2:4], bounds[4:6]):
        renderer.SetWorldPoint(*corner, 1.0)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        if not (0 <= x <= width and 0 <= y <= height):
            return True
    return False


def _centred_demo_box(centre: tuple[float, float, float]):
    return make_box(100.0, 60.0, 40.0).translate(
        (centre[0] - 50.0, centre[1] - 30.0, centre[2] - 20.0)
    )


def test_datum_near_the_camera_does_not_make_hidden_edges_show(open_view):
    scene, window = open_view(BLEED_SIZE)
    scene.show_shape(_centred_demo_box((0.0, 0.0, -150.0)))
    scene.set_view("top")
    bleed = _bleed_pixels(scene, window)
    assert bleed <= BLEED_LIMIT, f"{bleed} pixels of hidden edges show through"


PLACEMENTS = list(
    itertools.product((-500.0, -150.0, 150.0, 500.0), (-150.0, 0.0, 150.0), (-150.0, 0.0, 500.0))
)


def test_placement_scan_has_no_hidden_edges_showing(open_view):
    scene, window = open_view(BLEED_SIZE)
    assert len(PLACEMENTS) * len(VIEWS) >= 60
    bad = []
    for centre, view in itertools.product(PLACEMENTS, VIEWS):
        scene.clear()
        scene.show_shape(_centred_demo_box(centre))
        scene.set_view(view)
        bleed = _bleed_pixels(scene, window)
        if bleed > BLEED_LIMIT:
            bad.append((bleed, centre, view))
    bad.sort(reverse=True)
    assert not bad, f"{len(bad)} placements show hidden edges: {bad[:8]}"


def test_only_datum_geometry_closer_than_one_percent_of_far_is_given_up(open_view):
    scene, _ = open_view()
    camera = _look_along_y(scene)
    _add_cube(scene, (-1.0, 1.0, 400.0, 500.0, -1.0, 1.0))
    _add_cube(scene, (-0.01, 0.01, 20.0, 30.0, -0.01, 0.01), model=False)
    reset_clipping_range(scene.renderer)
    near, far = camera.GetClippingRange()
    # 20 is beyond 1% of far, so this datum geometry must survive.
    assert 1e-2 * far < 20.0
    assert near <= 20.0
    assert math.isfinite(far) and far >= 500.0
