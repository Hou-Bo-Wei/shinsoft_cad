"""Cost of reset_clipping_range, which runs on every mouse move.

Boxes wholly inside the view frustum must take the corner-depth shortcut, and
the shortcut must give the same range as clipping every box would.
"""

from __future__ import annotations

import math
import random
import time

import pytest

pytest.importorskip("vtk")

import vtk  # noqa: E402

from shincad.gui import camera as camera_mod  # noqa: E402
from shincad.gui.camera import reset_clipping_range, zoom_at  # noqa: E402
from shincad.gui.scene import Scene  # noqa: E402

ACTOR_COUNT = 2000
# The target is 30 ms; the assertion leaves room for a loaded machine.
TIME_LIMIT_S = 0.100


@pytest.fixture
def grid_view():
    scene = Scene()
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(800, 600)
    window.AddRenderer(scene.renderer)
    window.Render()

    source = vtk.vtkCubeSource()
    source.Update()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(source.GetOutput())
    for index in range(ACTOR_COUNT):
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.SetPosition(3.0 * (index % 20), 3.0 * (index // 20 % 10), 3.0 * (index // 200))
        scene.renderer.AddActor(actor)
        scene._actors.append(actor)
    scene.update_datum_size()
    scene.set_view("iso")
    yield scene, window
    scene.renderer.SetRenderWindow(None)
    window.Finalize()


def _best_time(renderer: vtk.vtkRenderer, repeats: int = 7) -> float:
    best = math.inf
    for _ in range(repeats):
        start = time.perf_counter()
        reset_clipping_range(renderer)
        best = min(best, time.perf_counter() - start)
    return best


def _zoom_in(scene: Scene, notches: int) -> None:
    camera = scene.renderer.GetActiveCamera()
    for _ in range(notches):
        zoom_at(camera, scene.renderer, 400, 300, 1.1)


def _count_polygon_clips(scene: Scene, monkeypatch) -> int:
    calls = []
    original = camera_mod._clipped_bounds_depths

    def counting(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(camera_mod, "_clipped_bounds_depths", counting)
    reset_clipping_range(scene.renderer)
    return len(calls)


def test_boxes_wholly_in_view_are_not_polygon_clipped(grid_view, monkeypatch):
    scene, _ = grid_view
    clips = _count_polygon_clips(scene, monkeypatch)
    # Only datum actors may reach beyond the frustum in the framed view.
    assert clips <= len(scene.datum.all_actors()), f"{clips} boxes clipped"


def test_crossing_boxes_that_cannot_widen_the_range_are_skipped(grid_view, monkeypatch):
    """Zoomed in, well over a hundred boxes cross the frustum sides, but only
    the few at the ends of the depth range matter."""
    scene, _ = grid_view
    _zoom_in(scene, 12)
    clips = _count_polygon_clips(scene, monkeypatch)
    assert 0 < clips <= 40, f"{clips} boxes clipped"


@pytest.mark.parametrize("notches", [0, 12])
def test_two_thousand_actors_stay_fast(grid_view, notches, record_property):
    """notches > 0 zooms in so that many boxes cross the frustum sides."""
    scene, _ = grid_view
    _zoom_in(scene, notches)
    best = _best_time(scene.renderer)
    record_property("reset_clipping_range_ms", best * 1000.0)
    print(f"\nreset_clipping_range, {ACTOR_COUNT} actors, {notches} notches: {best * 1000:.1f} ms")
    assert best < TIME_LIMIT_S, f"{best * 1000:.1f} ms"


# ---------------------------------------------------------------------------
# Shortcut equivalence
# ---------------------------------------------------------------------------


def _range_by_clipping_every_box(renderer: vtk.vtkRenderer) -> tuple[float, float]:
    """The documented range, computed the slow way: polygon-clip every actor."""
    camera = renderer.GetActiveCamera()
    pos, _, view_dir, right, up, aspect, tan_half = camera_mod._camera_frame(camera, renderer)
    parallel = bool(camera.GetParallelProjection())
    if parallel:
        planes = camera_mod._parallel_side_planes(right, up, camera.GetParallelScale(), aspect)
    else:
        planes = camera_mod._frustum_side_planes(pos, view_dir, right, up, tan_half, aspect)
    lo, hi, model_lo, model_hi = math.inf, -math.inf, math.inf, -math.inf
    collection = renderer.GetActors()
    collection.InitTraversal()
    while (actor := collection.GetNextItemAsObject()) is not None:
        if not actor.GetVisibility():
            continue
        bounds = actor.GetBounds()
        depths = camera_mod._clipped_bounds_depths(bounds, pos, view_dir, planes)
        if depths is None:
            continue
        near_depth, far_depth = depths
        if not parallel and all(bounds[2 * i] <= pos[i] <= bounds[2 * i + 1] for i in range(3)):
            near_depth = 0.0
        lo, hi = min(lo, near_depth), max(hi, far_depth)
        if actor.GetUseBounds():
            model_lo = min(model_lo, near_depth)
            model_hi = max(model_hi, far_depth)
    if not (math.isfinite(lo) and math.isfinite(hi) and hi > 0.0):
        return None
    margin = camera_mod.CLIP_SPAN_MARGIN_RATIO * (hi - lo) + camera_mod.CLIP_FAR_MARGIN_RATIO * hi
    far = hi + margin
    cap = camera_mod.NEAR_FLOOR_RATIO * (model_hi if model_hi > 0.0 else far)
    if 0.0 < model_lo < math.inf:
        cap = min(
            camera_mod.MODEL_NEAR_FLOOR_RATIO * far,
            model_lo * (1.0 - camera_mod.NEAR_MODEL_HEADROOM),
        )
    return max(lo - margin, cap), far


def test_shortcut_matches_clipping_every_box():
    rng = random.Random(24)
    scene = Scene()
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(640, 480)
    window.AddRenderer(scene.renderer)
    for actor in scene.datum.all_actors():
        scene.renderer.RemoveActor(actor)
    camera = scene.renderer.GetActiveCamera()
    compared = 0
    try:
        for trial in range(400):
            scene.renderer.RemoveAllViewProps()
            for _ in range(rng.randint(1, 25)):
                low = [rng.uniform(-60, 60) for _ in range(3)]
                size = [rng.choice([0.0, rng.uniform(0.1, 8), rng.uniform(8, 90)]) for _ in range(3)]
                source = vtk.vtkCubeSource()
                source.SetBounds(
                    low[0], low[0] + size[0], low[1], low[1] + size[1], low[2], low[2] + size[2]
                )
                source.Update()
                mapper = vtk.vtkPolyDataMapper()
                mapper.SetInputData(source.GetOutput())
                actor = vtk.vtkActor()
                actor.SetMapper(mapper)
                actor.SetUseBounds(rng.random() < 0.7)
                scene.renderer.AddActor(actor)
            camera.SetParallelProjection(trial % 3 == 0)
            camera.SetParallelScale(rng.uniform(2, 80))
            reach = rng.choice([10.0, 60.0, 400.0])
            camera.SetPosition(*[rng.uniform(-reach, reach) for _ in range(3)])
            camera.SetFocalPoint(*[rng.uniform(-30, 30) for _ in range(3)])
            camera.SetViewUp(0.0, 0.0, 1.0)
            camera.OrthogonalizeViewUp()
            expected = _range_by_clipping_every_box(scene.renderer)
            if expected is None:
                continue
            reset_clipping_range(scene.renderer)
            compared += 1
            assert camera.GetClippingRange() == pytest.approx(expected, rel=1e-9, abs=1e-9), (
                f"trial {trial}"
            )
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()
    assert compared > 300
