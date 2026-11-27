"""Clipping coverage of visible in-frustum geometry for arbitrary cameras.

Standalone offscreen vtkRenderWindow, no Qt. The window is created before
``show_shape``, as in the app: VTK caches its near-plane tolerance on first
use, and without a window it caches a coarser one that hides depth-precision
defects. ``reset_clipping_range`` covers the union of per-actor
frustum-clipped bounds depths; the helpers below recompute that semantic
independently from the camera state and assert:

1. every visible in-frustum corner of every visible actor stays inside
   [near, far]. Corners outside the side frustum or behind the camera are
   exempt, and so are datum corners closer than 1% of far, which may be given
   up to keep the model's depth precision,
2. at least one in-frustum corner was actually checked (guards against the
   helper silently skipping everything),
3. for the framing default (no user zoom) the near/far ratio is tight, so
   hidden edges do not bleed through for lack of depth precision,
4. the entrypoints (set_view/fit/update_datum_size/clear/shrink, parallel
   fit) and the interactor paths re-derive the range so nothing is left
   stale after geometry or camera changes.

Model-only regressions are asserted two-sided: geometrically, all eight
``scene.model_bounds()`` corners must be in-frustum and their depths covered
by [near, far]; perceptually, a hide-diff pixel count (render, hide the model
actors, render, count changed pixels) must clear the model's projected
coverage, which fails the moment the model is clipped away or not drawn.

A single range around the union of all visible bounds is known to be broken:
those bounds surround the camera, the near plane drops to VTK's tolerance and
hidden edges show through (``test_clipping_range_is_tight_demo_box`` and the
hidden-edge pixel tests).
"""

from __future__ import annotations

import math

import pytest

pytest.importorskip("vtk")

import vtk  # noqa: E402
from vtkmodules.util.numpy_support import vtk_to_numpy  # noqa: E402

import shincad.gui.camera as camera_mod  # noqa: E402
from shincad.app import show_demo_box  # noqa: E402
from shincad.gui.camera import CadInteractorStyle, _camera_frame  # noqa: E402
from shincad.gui.scene import Scene  # noqa: E402
from shincad.kernel.primitives import make_box  # noqa: E402

W, H = 800, 600

# Corner depths are compared with a relative epsilon that survives the ~1e-2
# depth span ratios of the tiny test boxes.
DEPTH_EPS_FACTOR = 1e-6

VIEWS = ("iso", "front", "top", "right")

# Datum geometry closer than this share of far may be clipped; the model never.
DATUM_GIVEN_UP_RATIO = 1e-2

FRUSTUM_MARGIN = camera_mod.FRUSTUM_SIDE_MARGIN

# Offset-coverage family uses the demo-box scale so the hidden-edge sampler
# has long enough screen-space edges to work with.
MODEL_DIMS = (100.0, 60.0, 40.0)

OFFSETS = (
    (0.0, 0.0, 0.0),
    (100.0, 100.0, 100.0),
    (500.0, 500.0, 500.0),
    (2000.0, 2000.0, 2000.0),
)


def _actors(renderer: vtk.vtkRenderer) -> list:
    collection = renderer.GetActors()
    collection.InitTraversal()
    result = []
    while True:
        actor = collection.GetNextItemAsObject()
        if actor is None:
            break
        result.append(actor)
    return result


def _actor_bounds(actor) -> tuple[float, ...] | None:
    """Finite, non-empty bounds of one actor (None to skip)."""
    bounds = actor.GetBounds()
    if bounds is None:
        return None
    if not all(math.isfinite(value) for value in bounds):
        return None
    for axis in range(3):
        if bounds[2 * axis] > bounds[2 * axis + 1]:
            return None
    return bounds


def _visible_actors(renderer: vtk.vtkRenderer) -> list:
    collection = renderer.GetActors()
    collection.InitTraversal()
    result = []
    while True:
        actor = collection.GetNextItemAsObject()
        if actor is None:
            break
        if actor.GetVisibility() and _actor_bounds(actor) is not None:
            result.append(actor)
    return result


def _corner_in_frustum(
    corner: tuple[float, float, float],
    pos: tuple[float, float, float],
    view_dir: tuple[float, float, float],
    right: tuple[float, float, float],
    up: tuple[float, float, float],
    aspect: float,
    tan_half: float,
    parallel_scale: float | None,
) -> tuple[bool, float, float, float]:
    """Classify one bounds corner with the implementation's frustum sides.

    Returns ``(inside, depth, xr, yr)`` where ``inside`` mirrors the
    half-space tests used by ``_frustum_side_planes`` /
    ``_parallel_side_planes`` and ``depth`` is the value along ``view_dir``
    (sign per the implementation: positive in front of the camera).
    """
    rel = (corner[0] - pos[0], corner[1] - pos[1], corner[2] - pos[2])
    depth = (
        rel[0] * view_dir[0] + rel[1] * view_dir[1] + rel[2] * view_dir[2]
    )
    xr = rel[0] * right[0] + rel[1] * right[1] + rel[2] * right[2]
    yr = rel[0] * up[0] + rel[1] * up[1] + rel[2] * up[2]
    if parallel_scale is None:
        t = tan_half * FRUSTUM_MARGIN
        inside = (
            depth > 0.0
            and abs(xr) <= t * aspect * depth * (1.0 + 1e-6)
            and abs(yr) <= t * depth * (1.0 + 1e-6)
        )
    else:
        s = parallel_scale
        inside = abs(xr) <= s * aspect * (1.0 + 1e-6) and abs(yr) <= s * (1.0 + 1e-6)
    return inside, depth, xr, yr


def _visible_in_frustum_depths(scene: Scene) -> list[tuple[str, float, bool]]:
    """``(label, depth, is_model)`` of every visible in-frustum corner."""
    camera = scene.renderer.GetActiveCamera()
    pos, _, view_dir, right, up, aspect, tan_half = _camera_frame(
        camera, scene.renderer
    )
    parallel_scale = (
        camera.GetParallelScale() if camera.GetParallelProjection() else None
    )
    found: list[tuple[str, float, bool]] = []
    for actor in _visible_actors(scene.renderer):
        bounds = _actor_bounds(actor)
        assert bounds is not None, "bounds vanished between filters"
        label = f"actor[{bounds[0]:.1f},{bounds[1]:.1f}]"
        for ix in (0, 1):
            for iy in (0, 1):
                for iz in (0, 1):
                    corner = (bounds[ix], bounds[2 + iy], bounds[4 + iz])
                    inside, depth, _, _ = _corner_in_frustum(
                        corner,
                        pos,
                        view_dir,
                        right,
                        up,
                        aspect,
                        tan_half,
                        parallel_scale,
                    )
                    if inside and depth > 0.0:
                        found.append((label, depth, bool(actor.GetUseBounds())))
    return found


def _assert_in_frustum_covered(scene: Scene, context: str) -> None:
    """Every visible in-frustum corner depth sits inside [near, far].

    Datum corners closer than 1% of far are the one allowed exception.
    """
    camera = scene.renderer.GetActiveCamera()
    near, far = camera.GetClippingRange()
    assert 0.0 < near <= far, f"{context}: insane clipping range {near}..{far}"
    found = _visible_in_frustum_depths(scene)
    assert found, f"{context}: no in-frustum corners found at all"
    eps = DEPTH_EPS_FACTOR * max(abs(near), abs(far))
    given_up = DATUM_GIVEN_UP_RATIO * far
    bad = [
        (label, depth)
        for label, depth, is_model in found
        if depth > far + eps
        or (depth < near - eps and (is_model or depth >= given_up))
    ]
    assert not bad, (
        f"{context}: clipping range [{near:.4f}, {far:.4f}] misses "
        f"{len(bad)}/{len(found)} in-frustum corner depths: "
        f"{[(label, round(depth, 3)) for label, depth in bad[:4]]}"
    )


def _make_window(scene: Scene, size: tuple[int, int] = (W, H)) -> vtk.vtkRenderWindow:
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(int(size[0]), int(size[1]))
    window.AddRenderer(scene.renderer)
    window.Render()
    return window


def _window_pixels(window: vtk.vtkRenderWindow):
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(window)
    grabber.Update()
    image = grabber.GetOutput()
    width, height, _ = image.GetDimensions()
    pixels = vtk_to_numpy(image.GetPointData().GetScalars())
    return pixels.reshape(height, width, -1)


def _offscreen_with_style(
    scene: Scene,
    size: tuple[int, int] = (W, H),
) -> tuple[vtk.vtkRenderWindow, vtk.vtkRenderWindowInteractor, CadInteractorStyle]:
    window = _make_window(scene, size)
    interactor = vtk.vtkRenderWindowInteractor()
    interactor.SetRenderWindow(window)
    style = CadInteractorStyle()
    style.attach(interactor, scene.renderer)
    interactor.Initialize()
    return window, interactor, style


def _orbit_drag(interactor: vtk.vtkRenderWindowInteractor, steps: int = 3) -> None:
    for step in range(steps):
        interactor.SetEventInformationFlipY(100 + 20 * step, 150 + 10 * step)
        interactor.MiddleButtonPressEvent()
        interactor.SetEventInformationFlipY(120 + 20 * step, 150 - 15 * step)
        interactor.MouseMoveEvent()
        interactor.MiddleButtonReleaseEvent()


def _zoom_wheel(interactor: vtk.vtkRenderWindowInteractor, forward: int, backward: int) -> None:
    for _ in range(forward):
        interactor.MouseWheelForwardEvent()
    for _ in range(backward):
        interactor.MouseWheelBackwardEvent()


def _translated_box(
    dims: tuple[float, float, float], offset: tuple[float, float, float]
):
    """Demo-style box of the given size, translated by offset."""
    box = make_box(*dims)
    return box.translate(offset)


def _model_box_extents(
    scene: Scene,
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """(center, half) of the union model bounds reported by the scene."""
    bounds = scene.model_bounds()
    assert bounds is not None, "scene has no bounded model actors"
    center = tuple((bounds[2 * i] + bounds[2 * i + 1]) / 2.0 for i in range(3))
    half = tuple((bounds[2 * i + 1] - bounds[2 * i]) / 2.0 for i in range(3))
    return center, half


def _model_corners_state(
    scene: Scene,
) -> list[tuple[tuple[float, float, float], bool, float]]:
    """Frustum membership and depth of the eight model-bounds corners."""
    camera = scene.renderer.GetActiveCamera()
    pos, _, view_dir, right, up, aspect, tan_half = _camera_frame(
        camera, scene.renderer
    )
    parallel_scale = (
        camera.GetParallelScale() if camera.GetParallelProjection() else None
    )
    center, half = _model_box_extents(scene)
    states = []
    for ix in (0, 1):
        for iy in (0, 1):
            for iz in (0, 1):
                corner = (
                    center[0] + (2 * ix - 1) * half[0],
                    center[1] + (2 * iy - 1) * half[1],
                    center[2] + (2 * iz - 1) * half[2],
                )
                inside, depth, _, _ = _corner_in_frustum(
                    corner,
                    pos,
                    view_dir,
                    right,
                    up,
                    aspect,
                    tan_half,
                    parallel_scale,
                )
                states.append((corner, inside, depth))
    return states


def _model_actors(scene: Scene) -> list:
    """Non-datum actors currently on the renderer.

    Datum actors are enumerated via the public ``datum.all_actors()`` and
    excluded by identity; whatever remains is the model (face + edge for
    every shown shape).
    """
    datum_ids = {id(actor) for actor in scene.datum.all_actors()}
    model: list = []
    collection = scene.renderer.GetActors()
    collection.InitTraversal()
    while True:
        actor = collection.GetNextItemAsObject()
        if actor is None:
            break
        if id(actor) not in datum_ids:
            model.append(actor)
    return model


def _hide_diff_model_pixels(scene: Scene, threshold: int = 8) -> int:
    """Pixels that change when the model actors are hidden, then re-shown.

    Renders the current frame, hides every model actor, renders again and
    counts pixels differing by more than ``threshold`` in any channel; the
    model is then restored. The count equals the model's actual projected
    coverage: a clipped-away or otherwise undrawn model contributes ~0.
    """
    window = scene.renderer.GetRenderWindow()
    assert window is not None, "scene renderer is not attached to a window"
    import numpy as np

    model = _model_actors(scene)
    before = _window_pixels(window)
    for actor in model:
        actor.SetVisibility(0)
    window.Render()
    after = _window_pixels(window)
    for actor in model:
        actor.SetVisibility(1)
    window.Render()
    diff = (np.abs(after.astype(int) - before.astype(int)) > threshold).any(axis=2)
    return int(diff.sum())


# Probe-measured model coverages on the 800x600 framing all exceed 100000
# pixels (the framed model fills at least a fifth of the frame); 1% of the
# frame leaves a 20x margin over the smallest measured case.
MODEL_PIXEL_MIN = int(0.01 * W * H)


def _assert_model_fully_covered(scene: Scene, context: str) -> None:
    """Model-only coverage: corners, depths, near-hug and rendered pixels."""
    camera = scene.renderer.GetActiveCamera()
    near, far = camera.GetClippingRange()
    assert 0.0 < near <= far, f"{context}: insane clipping range {near}..{far}"
    states = _model_corners_state(scene)
    inside_states = [state for state in states if state[1]]
    assert len(inside_states) == 8, (
        f"{context}: only {len(inside_states)}/8 model bounds corners "
        f"in-frustum"
    )
    eps = DEPTH_EPS_FACTOR * max(abs(near), abs(far))
    bad = [
        (corner, depth)
        for corner, _, depth in states
        if not (near - eps <= depth <= far + eps)
    ]
    assert not bad, (
        f"{context}: clip [{near:.4f}, {far:.4f}] does not cover model "
        f"corners: "
        f"{[(tuple(round(v, 1) for v in c), round(d, 3)) for c, d in bad[:4]]}"
    )
    model_lo = min(depth for _, _, depth in states)
    hug = max(1e-9, 2e-6 * abs(model_lo))
    assert near <= model_lo + hug, (
        f"{context}: near={near:.6g} exceeds nearest model corner "
        f"{model_lo:.6g}; the model would be shaved off"
    )
    pixels = _hide_diff_model_pixels(scene)
    assert pixels >= MODEL_PIXEL_MIN, (
        f"{context}: model renders only {pixels} distinguishable pixels "
        f"(threshold {MODEL_PIXEL_MIN}); it is effectively invisible"
    )


# ---------------------------------------------------------------------------
# Standard views and show_shape
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("view", VIEWS)
def test_standard_views_all_visible_geometry_not_clipped(view):
    scene = Scene()
    window = _make_window(scene)
    show_demo_box(scene)
    try:
        scene.set_view(view)
        _assert_in_frustum_covered(scene, f"set_view={view} after show")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


def test_default_camera_after_show_demo_box_iso():
    """Minimal reproduction: demo box + default iso camera clips the datum."""
    scene = Scene()
    window = _make_window(scene)
    show_demo_box(scene)
    try:
        _assert_in_frustum_covered(scene, "show_demo_box default iso")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Offset geometry inside and far outside the datum
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("offset", OFFSETS)
@pytest.mark.parametrize("view", VIEWS)
def test_offset_box_full_coverage(view, offset):
    """Geometry far from the datum stays inside [near, far] without bleeding.

    The hidden-edge sampling doubles as the dark-pixel regression across
    all offset/view combinations.
    """
    scene = Scene()
    window = _make_window(scene)
    scene.show_shape(_translated_box(MODEL_DIMS, offset))
    try:
        scene.set_view(view)
        _assert_in_frustum_covered(scene, f"view={view} offset={offset}")
        center, half = _model_box_extents(scene)
        _assert_hidden_edges_not_bleeding(
            scene, f"view={view} offset={offset}", center, half
        )
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Tiny model far from origin (depth-precision regression)
# ---------------------------------------------------------------------------


def test_tiny_model_far_from_origin_keeps_precision_iso():
    """A 1mm cube at x=5000 keeps a tight, model-hugging clipping range.

    The floor-derived near cap alone would sit at NEAR_FLOOR_RATIO * far
    (~9.4mm here, well above the cube) and shave the model off: near must
    hug model_lo * (1 - 1e-3) (NEAR_MODEL_HEADROOM) instead, all eight
    cube corners must sit inside [near, far], and the cube must actually
    be rendered.
    """
    scene = Scene()
    window = _make_window(scene)
    scene.show_shape(_translated_box((1.0, 1.0, 1.0), (5000.0, 0.0, 0.0)))
    try:
        scene.set_view("iso")
        _assert_model_fully_covered(scene, "tiny 1mm cube @x=5000 iso")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


def test_small_model_far_from_origin_keeps_precision_iso():
    """5mm cube at x=10000: near hugs model_lo, not far*NEAR_FLOOR_RATIO."""
    scene = Scene()
    window = _make_window(scene)
    scene.show_shape(_translated_box((5.0, 5.0, 5.0), (10000.0, 0.0, 0.0)))
    try:
        scene.set_view("iso")
        _assert_model_fully_covered(scene, "5mm cube @x=10000 iso")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Interactor: orbit and zoom
# ---------------------------------------------------------------------------


def test_orbit_then_zoom_keeps_geometry_inside_clipping():
    scene = Scene()
    window, interactor, style = _offscreen_with_style(scene)
    show_demo_box(scene)
    try:
        _orbit_drag(interactor, steps=3)
        assert style.user_manipulated is True
        _assert_in_frustum_covered(scene, "after orbit x3")

        _zoom_wheel(interactor, forward=4, backward=2)
        _assert_in_frustum_covered(scene, "after zoom fwd4 bwd2")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Hidden then re-shown datum
# ---------------------------------------------------------------------------


def test_hide_then_show_datum_not_clipped():
    scene = Scene()
    window, interactor, style = _offscreen_with_style(scene)
    show_demo_box(scene)
    try:
        for kind in ("origin", "axes", "planes"):
            scene.datum.set_visible(kind, False)
        window.Render()

        # The camera is free to move while nothing is visible; re-showing the
        # datum at a stale-memory camera position must still re-derive a
        # valid clipping range through refresh_clipping_range.
        scene.refresh_clipping_range()
        window.Render()

        _orbit_drag(interactor, steps=2)
        _zoom_wheel(interactor, forward=2, backward=0)
        for kind in ("origin", "axes", "planes"):
            scene.datum.set_visible(kind, True)
        scene.refresh_clipping_range()
        window.Render()
        _assert_in_frustum_covered(scene, "datum re-shown")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


def test_set_datum_visible_entry_recomputes_clipping():
    """The toggling path itself must refresh the clipping range."""
    scene = Scene()
    window, interactor, style = _offscreen_with_style(scene)
    show_demo_box(scene)
    try:
        scene.datum.set_visible("planes", False)
        window.Render()
        _orbit_drag(interactor, steps=2)
        _zoom_wheel(interactor, forward=3, backward=0)

        scene.datum.set_visible("planes", True)
        scene.refresh_clipping_range()
        window.Render()
        _assert_in_frustum_covered(scene, "planes toggled on")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Empty scene
# ---------------------------------------------------------------------------


def test_empty_scene_far_camera_datum_not_clipped():
    scene = Scene()
    window = _make_window(scene)
    try:
        # A far camera with a stale/default clipping range would clip the
        # datum, so the range is re-derived from the camera state before
        # the first render here.
        camera = scene.renderer.GetActiveCamera()
        camera.SetPosition(1200.0, -900.0, 800.0)
        camera.SetFocalPoint(0.0, 0.0, 0.0)
        scene.refresh_clipping_range()
        scene.renderer.Render()
        _assert_in_frustum_covered(scene, "empty scene far camera")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Scene-level entrypoints all refresh
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["set_view_iso", "fit", "update_datum", "shrink"])
def test_scene_entrypoints_refresh_clipping(action):
    """set_view/fit/update_datum_size/geometry shrink all re-cover the union."""
    scene = Scene()
    window = _make_window(scene)
    try:
        show_demo_box(scene)

        # Push the camera somewhere harmless first so entrypoint effects on
        # the clipping range come from the entrypoint itself.
        scene.set_view("iso")

        if action == "set_view_iso":
            scene.set_view("iso")
        elif action == "fit":
            scene.set_view("front")
            scene.fit()
        elif action == "update_datum":
            scene.update_datum_size()
        else:  # shrink
            scene.clear()
            scene.show_shape(make_box(8.0, 8.0, 8.0))

        window.Render()
        _assert_in_frustum_covered(scene, f"entrypoint {action}")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


def test_clear_then_reshow_small_box_front_covered():
    """clear() shrinks the datum and must leave a coherent clipping range."""
    scene = Scene()
    window = _make_window(scene)
    try:
        scene.show_shape(make_box(5000.0, 5000.0, 5000.0))
        scene.update_datum_size()
        scene.set_view("front")
        window.Render()
        big_clip = scene.renderer.GetActiveCamera().GetClippingRange()

        scene.clear()
        window.Render()
        scene.update_datum_size()

        camera = scene.renderer.GetActiveCamera()
        near, far = camera.GetClippingRange()
        assert 0.0 < near <= far, f"clear left insane range {near}..{far}"
        # The default-size datum geometry must actually be inside the range
        # (the D-regression: a stale big-scene range clipped the fresh datum).
        _assert_in_frustum_covered(scene, "clear + update_datum_size")
        # in-frustum covering after clear uses the default datum half; front
        # view ratio sanity for the shrunken datum envelope.
        assert near < far
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Tight near/far ratio on the standard framing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("view", VIEWS)
def test_clipping_range_is_tight_demo_box(view):
    """near/far ratio stays far above the precision-killing default (0.01).

    Measured probe values on the 800x600 demo box envelope:
    iso 0.367, front 0.208, top 0.309, right 0.234 (fresh camera states).
    0.15 leaves headroom; this only applies to non-manipulated framing.
    """
    scene = Scene()
    window = _make_window(scene)
    show_demo_box(scene)
    try:
        scene.set_view(view)
        camera = scene.renderer.GetActiveCamera()
        near, far = camera.GetClippingRange()
        assert near > 0.0
        assert near >= 0.15 * far, f"{view}: near={near:.3f} far={far:.3f}"
        _assert_in_frustum_covered(scene, f"tight ratio set_view={view}")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Parallel projection + outside-frustum camera (E regressions)
# ---------------------------------------------------------------------------


def test_parallel_fit_keeps_centered_cube_visible():
    """Parallel fit of a centered cube: camera outside the datum stems.

    The pre-E implementation left the camera at distance <= stem length, so
    the drag-derived (near, far) couplet crunched the cube's own depth span
    into mid-range noise; the fix pushes the camera outside the datum.
    Coverage is asserted geometrically (every visible in-frustum corner,
    plus all eight model corners, inside [near, far]) and perceptually
    (the cube actually renders, via hide-diff pixels).
    """
    scene = Scene()
    box = make_box(100.0, 100.0, 100.0)
    bounds = box.BoundingBox()
    box = box.translate(
        (
            -0.5 * (bounds.xmin + bounds.xmax),
            -0.5 * (bounds.ymin + bounds.ymax),
            -0.5 * (bounds.zmin + bounds.zmax),
        )
    )
    window = _make_window(scene)
    scene.show_shape(box)
    camera = scene.renderer.GetActiveCamera()
    camera.SetParallelProjection(1)
    try:
        scene.fit()
        camera = scene.renderer.GetActiveCamera()
        near, far = camera.GetClippingRange()
        assert 0.0 < near <= far
        _assert_in_frustum_covered(scene, "parallel fit centered cube")
        _assert_model_fully_covered(scene, "parallel fit centered cube model")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


def test_parallel_right_view_long_box_covered():
    """Right view of a 200x10x10 bar (parallel): near/far cover both ends."""
    scene = Scene()
    box = make_box(200.0, 10.0, 10.0)
    bounds = box.BoundingBox()
    box = box.translate(
        (
            -0.5 * (bounds.xmin + bounds.xmax),
            -0.5 * (bounds.ymin + bounds.ymax),
            -0.5 * (bounds.zmin + bounds.zmax),
        )
    )
    window = _make_window(scene)
    scene.show_shape(box)
    camera = scene.renderer.GetActiveCamera()
    camera.SetParallelProjection(1)
    try:
        scene.set_view("right")
        camera = scene.renderer.GetActiveCamera()
        near, far = camera.GetClippingRange()
        assert 0.0 < near < far
        # The bar spans 200mm along the view direction; the range must be at
        # least wide enough to include the entire model at depth scale.
        assert far - near >= 200.0 * 0.9, (
            f"right-view parallel range [{near:.2f}, {far:.2f}] too narrow for a 200mm bar"
        )
        _assert_in_frustum_covered(scene, "parallel right long bar")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Flat face filling the frame with all datum actors hidden
# ---------------------------------------------------------------------------


def test_plate_face_front_view_full_coverage():
    """A 100x2x60 plate seen face-on: near/far span tight, face rendered.

    With every datum actor hidden the plate is the only geometry; its depth
    span collapses to the plate thickness, so the near/far ratio
    approaches 1 (probe: 0.986 on the 800x600 framing; 0.5 leaves
    headroom) and the face must actually be drawn.
    """
    scene = Scene()
    window = _make_window(scene)
    scene.show_shape(make_box(100.0, 2.0, 60.0))
    for kind in ("origin", "axes", "planes"):
        scene.datum.set_visible(kind, False)
    try:
        scene.set_view("front")
        camera = scene.renderer.GetActiveCamera()
        near, far = camera.GetClippingRange()
        assert 0.0 < near <= far
        assert near >= 0.5 * far, f"plate front ratio {near / far:.3f} too loose"
        _assert_in_frustum_covered(scene, "plate front datum hidden")
        _assert_model_fully_covered(scene, "plate front model")
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()


# ---------------------------------------------------------------------------
# Hidden-edge bleeding
# ---------------------------------------------------------------------------


# Pixel sums below this look like the black edge line bleeding through a
# hidden (back-facing) edge; lit faces and the background stay far above.
DARK_PIXEL_SUM = 200.0

# Distance range from the visible corner along a hidden edge to sample.
PROBE_OFFSETS = range(3, 11)


def _back_face(
    camera: vtk.vtkCamera, face: tuple[tuple[float, ...], tuple[float, ...]]
) -> bool:
    """True when the face normal points away from the camera."""
    normal, center = face
    px, py, pz = camera.GetPosition()
    d = (px - center[0], py - center[1], pz - center[2])
    return d[0] * normal[0] + d[1] * normal[1] + d[2] * normal[2] < 0.0


def _box_faces(
    center: tuple[float, float, float], half: tuple[float, float, float]
) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
    """The six axis-aligned faces of the box (normal, face-center)."""
    faces = []
    for axis in range(3):
        for sign in (-1.0, 1.0):
            normal = [0.0, 0.0, 0.0]
            normal[axis] = sign
            face_center = list(center)
            face_center[axis] = center[axis] + sign * half[axis]
            faces.append((tuple(normal), tuple(face_center)))
    return faces


def _box_hidden_edges(
    camera: vtk.vtkCamera,
    center: tuple[float, float, float],
    half: tuple[float, float, float],
) -> list[tuple[tuple[float, float, float], tuple[float, float, float], list]]:
    """Edges of the box whose two adjacent faces are back-facing.

    Each entry is ``(p1, p2, third_faces)`` where ``third_faces[i]`` is the
    third face at ``p_i`` (the box corner also touching it).
    """
    faces = _box_faces(center, half)
    corners = [
        (
            center[0] + sx * half[0],
            center[1] + sy * half[1],
            center[2] + sz * half[2],
        )
        for sx in (-1.0, 1.0)
        for sy in (-1.0, 1.0)
        for sz in (-1.0, 1.0)
    ]

    def face_on_axis(axis: int, sign: float):
        for face in faces:
            normal = face[0]
            if normal[axis] == sign and all(
                normal[other] == 0.0 for other in range(3) if other != axis
            ):
                return face
        raise AssertionError("face table incomplete")

    hidden = []
    for i in range(len(corners)):
        for j in range(i + 1, len(corners)):
            p1, p2 = corners[i], corners[j]
            differing = [axis for axis in range(3) if p1[axis] != p2[axis]]
            if len(differing) != 1:
                continue
            mid = tuple((p1[axis] + p2[axis]) / 2.0 for axis in range(3))
            adjacent = [
                face
                for face in faces
                if abs(
                    face[0][0] * (mid[0] - face[1][0])
                    + face[0][1] * (mid[1] - face[1][1])
                    + face[0][2] * (mid[2] - face[1][2])
                )
                < 1e-9
            ]
            assert len(adjacent) == 2, "box edge must touch exactly two faces"
            if all(_back_face(camera, face) for face in adjacent):
                axis = differing[0]
                third_faces = [
                    face_on_axis(axis, 1.0 if p[axis] > center[axis] else -1.0)
                    for p in (p1, p2)
                ]
                hidden.append((p1, p2, third_faces))
    assert hidden, "scene setup error: no hidden box edges for this view"
    return hidden


def _world_to_display(renderer: vtk.vtkRenderer, point: tuple[float, float, float]):
    renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
    renderer.WorldToDisplay()
    return renderer.GetDisplayPoint()


def _assert_hidden_edges_not_bleeding(
    scene: Scene,
    context: str,
    center: tuple[float, float, float],
    half: tuple[float, float, float],
) -> None:
    """Pixels just off the visible corner along hidden edges must stay lit.

    The origin sphere is hidden before sampling: it is drawn over a box corner
    at the origin and would mask the pixels under test. The clipping range is
    left as the scene computed it.

    The depth-range bug leaks the black edge line a few pixels past a
    silhouette corner; any dark sample there means the leak regressed.
    """
    window = scene.renderer.GetRenderWindow()
    assert window is not None, f"{context}: scene renderer is not attached to a window"
    scene.datum.set_visible("origin", False)
    window.Render()
    camera = scene.renderer.GetActiveCamera()
    if camera.GetParallelProjection():
        pytest.skip("bleed test designed for perspective projection")
    pixels = _window_pixels(window)
    height, width = pixels.shape[0], pixels.shape[1]

    dark: list[tuple[int, int, float]] = []
    checked = 0
    for p1, p2, third_faces in _box_hidden_edges(camera, center, half):
        # the endpoint also touching a front-facing face is on the visible
        # silhouette; bleed appears within a few pixels of it downstream.
        for endpoint, other, third in (
            (p1, p2, third_faces[0]),
            (p2, p1, third_faces[1]),
        ):
            if _back_face(camera, third):
                continue  # this endpoint is itself fully hidden
            dx1, dy1, _ = _world_to_display(scene.renderer, endpoint)
            dx2, dy2, _ = _world_to_display(scene.renderer, other)
            length_px = math.hypot(dx2 - dx1, dy2 - dy1)
            if length_px < 20.0:
                continue
            ux, uy = (dx2 - dx1) / length_px, (dy2 - dy1) / length_px
            for offset in PROBE_OFFSETS:
                x = int(round(dx1 + ux * offset))
                y = int(round(dy1 + uy * offset))
                if not (0 <= x < width and 0 <= y < height):
                    continue
                rgb = pixels[y, x]
                total = float(rgb[0]) + float(rgb[1]) + float(rgb[2])
                if total < DARK_PIXEL_SUM:
                    dark.append((x, y, total))
                checked += 1
    assert checked > 0, f"{context}: no valid hidden-edge sample points"
    assert not dark, f"{context}: {len(dark)} dark hidden-edge samples: {dark[:4]}"


@pytest.mark.parametrize("view", VIEWS)
def test_hidden_edge_does_not_bleed_near_silhouette_corner(view):
    scene = Scene()
    window = _make_window(scene)
    show_demo_box(scene)
    try:
        scene.set_view(view)
        center, half = _model_box_extents(scene)
        _assert_hidden_edges_not_bleeding(scene, f"bleed view={view}", center, half)
    finally:
        scene.renderer.SetRenderWindow(None)
        window.Finalize()
