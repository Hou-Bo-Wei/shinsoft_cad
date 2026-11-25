"""Tests for camera math: standard views, orbit, pan, zoom_at."""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("vtk")

import vtk  # noqa: E402
from vtkmodules.util.numpy_support import vtk_to_numpy  # noqa: E402

from shincad.gui.camera import (  # noqa: E402
    ORBIT_SENSITIVITY,
    STANDARD_VIEWS,
    VIEW_LABELS,
    apply_standard_view,
    orbit,
    pan,
    zoom_at,
)


def norm(vec):
    length = math.sqrt(sum(c * c for c in vec))
    return tuple(c / length for c in vec)


def sub(a, b):
    return tuple(a[i] - b[i] for i in range(3))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def make_renderer(size=(400, 300)):
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(int(size[0]), int(size[1]))
    renderer = vtk.vtkRenderer()
    window.AddRenderer(renderer)
    return renderer, window


def reset_camera(renderer, window, parallel=False, up=(0.0, 0.0, 1.0)):
    camera = renderer.GetActiveCamera()
    camera.SetPosition(30.0, -40.0, 25.0)
    camera.SetFocalPoint(5.0, 6.0, 7.0)
    camera.SetViewUp(*up)
    camera.ParallelProjectionOn() if parallel else camera.ParallelProjectionOff()
    if parallel:
        camera.SetParallelScale(12.0)
    window.Render()
    return camera


def camera_frame(camera):
    pos = tuple(camera.GetPosition())
    foc = tuple(camera.GetFocalPoint())
    # View direction: where the camera looks (focal - position).
    return pos, foc, norm(sub(foc, pos))


def world_to_display(renderer, point):
    """Display coordinates (y = 0 at the bottom) of a world point."""
    renderer.GetRenderWindow().Render()
    renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
    renderer.WorldToDisplay()
    dx, dy, _ = renderer.GetDisplayPoint()
    return dx, dy


def orthogonalized_up(direction, up_hint):
    """Effective view-up VTK uses: hint minus its view-axis component."""
    axis = tuple(up_hint[i] - dot(up_hint, direction) * direction[i] for i in range(3))
    return norm(axis)


def cursor_focal_point(camera, renderer, x_pixel, y_pixel):
    """World point under the cursor on the focal plane (analytic, per spec)."""
    renderer.GetRenderWindow().Render()
    pos, foc, direction = camera_frame(camera)
    up_hint = tuple(camera.GetViewUp())
    right = norm(cross(direction, up_hint))
    up = cross(right, direction)
    width, height = renderer.GetRenderWindow().GetSize()
    aspect = width / height
    if camera.GetParallelProjection():
        half_h = camera.GetParallelScale()
        half_w = half_h * aspect
        return tuple(
            foc[i] + right[i] * (2.0 * x_pixel / width - 1.0) * half_w
            + up[i] * (2.0 * y_pixel / height - 1.0) * half_h
            for i in range(3)
        )
    distance = math.dist(pos, foc)
    tan_half = math.tan(math.radians(camera.GetViewAngle()) / 2.0)
    distance_plane = distance
    ndc_x = 2.0 * x_pixel / width - 1.0
    ndc_y = 2.0 * y_pixel / height - 1.0
    return tuple(
        foc[i] + right[i] * (ndc_x * tan_half * aspect * distance_plane)
        + up[i] * (ndc_y * tan_half * distance_plane)
        for i in range(3)
    )


def test_standard_views_table_matches_spec():
    assert STANDARD_VIEWS["front"] == ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0))
    assert STANDARD_VIEWS["back"] == ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    assert STANDARD_VIEWS["left"] == ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    assert STANDARD_VIEWS["right"] == ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    assert STANDARD_VIEWS["top"] == ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0))
    assert STANDARD_VIEWS["bottom"] == ((0.0, 0.0, -1.0), (0.0, -1.0, 0.0))
    assert STANDARD_VIEWS["iso"] == ((1.0, -1.0, 1.0), (0.0, 0.0, 1.0))
    assert set(VIEW_LABELS) == set(STANDARD_VIEWS)
    assert VIEW_LABELS["iso"] == "等角視圖"
    assert VIEW_LABELS["front"] == "前視"


@pytest.mark.parametrize(
    "name", ["front", "back", "left", "right", "top", "bottom", "iso"]
)
def test_apply_standard_view_direction_and_distance(name):
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window)
    pos0, foc0, _ = camera_frame(camera)
    distance0 = math.dist(pos0, foc0)

    apply_standard_view(camera, name)
    pos, foc, _ = camera_frame(camera)
    up = tuple(camera.GetViewUp())
    # STANDARD_VIEWS directions go focal -> camera (pos = focal + dir*dist).
    direction = norm(sub(pos, foc))

    assert math.dist(foc, foc0) < 1e-9  # focal point unchanged
    assert abs(math.dist(pos, foc) - distance0) < 1e-9 * distance0  # distance kept
    expected_dir = norm(STANDARD_VIEWS[name][0])
    for i in range(3):
        assert direction[i] == pytest.approx(expected_dir[i], abs=1e-9)
    # For oblique directions the effective view-up is the orthogonalized
    # hint, not the table entry (VTK stores the orthogonalized value).
    expected_up = orthogonalized_up(expected_dir, STANDARD_VIEWS[name][1])
    for i in range(3):
        assert up[i] == pytest.approx(expected_up[i], abs=1e-9)
    # view-up must stay orthogonal to the view direction and keep its
    # orientation towards the requested hint
    assert abs(dot(direction, up)) < 1e-9
    assert dot(up, STANDARD_VIEWS[name][1]) > 0.0


def test_apply_standard_view_unknown_name_raises():
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window)
    pos0, foc0 = tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())
    with pytest.raises(KeyError, match="unknown standard view"):
        apply_standard_view(camera, "not-a-view")
    assert tuple(camera.GetPosition()) == pos0
    assert tuple(camera.GetFocalPoint()) == foc0


def _window_pixels(window):
    """Rasterize the current window contents as (height, width, channels)."""
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(window)
    grabber.Update()
    image = grabber.GetOutput()
    width, height, _ = image.GetDimensions()
    pixels = vtk_to_numpy(image.GetPointData().GetScalars())
    return pixels.reshape(height, width, -1)


def _model_bbox_pixels(baseline, pixels):
    """Bounding box of pixels differing from the empty-scene baseline."""
    mask = (np.abs(pixels.astype(int) - baseline.astype(int)) > 8).any(axis=2)
    ys, xs = np.nonzero(mask)
    assert ys.size > 0, "model not visible in rendered image"
    return xs.min(), xs.max(), ys.min(), ys.max()


def _scene_with_box_viewport_pixels(view):
    """Render a 100x60x40 box with a standard view; return its pixel bbox."""
    from shincad.gui.scene import Scene
    from shincad.kernel.primitives import make_box

    scene = Scene()
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(400, 300)
    # Attach the window and render it before set_view: ResetCamera needs the
    # final window aspect ratio.
    window.AddRenderer(scene.renderer)
    # Datum actors (on by default, later resized to the model) must be absent
    # from both baseline and model renders.
    for kind in ("origin", "planes", "axes"):
        scene.datum.set_visible(kind, False)
    window.Render()
    baseline = _window_pixels(window)

    scene.show_shape(make_box(100.0, 60.0, 40.0))
    scene.set_view(view)
    window.Render()
    return _model_bbox_pixels(baseline, _window_pixels(window))


def test_scene_set_view_iso_fit_keeps_model_in_window():
    x0, x1, y0, y1 = _scene_with_box_viewport_pixels("iso")
    assert x0 >= 0 and y0 >= 0
    assert x1 <= 399 and y1 <= 299
    assert (x1 - x0 + 1) >= 0.15 * 400
    assert (y1 - y0 + 1) >= 0.15 * 300


@pytest.mark.parametrize(
    ("view", "expected_ratio"),
    [("front", 100.0 / 40.0), ("top", 100.0 / 60.0), ("right", 60.0 / 40.0)],
)
def test_scene_set_view_silhouette_matches_box_projection(view, expected_ratio):
    x0, x1, y0, y1 = _scene_with_box_viewport_pixels(view)
    ratio = (x1 - x0 + 1) / (y1 - y0 + 1)
    assert ratio == pytest.approx(expected_ratio, rel=0.15)


def test_orbit_horizontal_moves_camera_keeps_focus_distance():
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window)
    pos0, foc0, _ = camera_frame(camera)
    distance0 = math.dist(pos0, foc0)
    # Near-side surface point: toward the camera's side (-Y here).
    near_point = (foc0[0], foc0[1] - 10.0, foc0[2])
    before_x = world_to_display(renderer, near_point)[0]

    orbit(camera, 60.0, 0.0)
    pos1, foc1, _ = camera_frame(camera)
    assert math.dist(foc1, foc0) < 1e-9
    assert abs(math.dist(pos1, foc1) - distance0) < 1e-9 * distance0
    assert math.dist(pos1, pos0) > 1e-3
    after_x = world_to_display(renderer, near_point)[0]
    assert after_x > before_x, "dragging right must move the near-side surface right"


def test_orbit_vertical_moves_camera_keeps_focus_distance():
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window)
    pos0, foc0, _ = camera_frame(camera)
    distance0 = math.dist(pos0, foc0)
    # Near-side surface point: toward the camera's side (-Y here) and above
    # the focal plane.
    near_point = (foc0[0], foc0[1] - 10.0, foc0[2] + 10.0)
    before_y = world_to_display(renderer, near_point)[1]

    orbit(camera, 0.0, 50.0)
    pos1, foc1, _ = camera_frame(camera)
    assert math.dist(foc1, foc0) < 1e-9
    assert abs(math.dist(pos1, foc1) - distance0) < 1e-9 * distance0
    assert math.dist(pos1, pos0) > 1e-3
    # Dragging up must LOWER the camera so the near-side surface follows
    # the pointer upward on screen.
    assert pos1[2] < pos0[2], "dragging up must lower the camera"
    # The stored view-up must stay orthogonal to the finalized view
    # direction (focal - position), so vertical orbits do not tilt.
    view_dir = norm(sub(foc1, pos1))
    assert abs(dot(view_dir, tuple(camera.GetViewUp()))) < 1e-9
    after_y = world_to_display(renderer, near_point)[1]
    assert after_y > before_y, "near-side surface must rise on screen"


@pytest.mark.parametrize("parallel", [False, True])
def test_orbit_zero_delta_no_change(parallel):
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window, parallel=parallel)
    pos0, foc0, up0 = tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()), tuple(camera.GetViewUp())
    orbit(camera, 0.0, 0.0)
    assert tuple(camera.GetPosition()) == pos0
    assert tuple(camera.GetFocalPoint()) == foc0
    assert tuple(camera.GetViewUp()) == up0


def test_orbit_sensitivity_scales_rotation():
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window)
    pos0 = tuple(camera.GetPosition())
    orbit(camera, 100.0, 0.0, sensitivity=0.2)
    pos_small = tuple(camera.GetPosition())
    camera.SetPosition(*pos0)
    window.Render()
    orbit(camera, 100.0, 0.0, sensitivity=0.4)
    pos_big = tuple(camera.GetPosition())
    assert math.dist(pos_big, pos0) > math.dist(pos_small, pos0)
    # default constant used when omitted
    renderer.ResetCamera()
    window.Render()
    camera = reset_camera(renderer, window)
    pos0 = tuple(camera.GetPosition())
    orbit(camera, 100.0, 0.0)
    assert math.dist(tuple(camera.GetPosition()), pos0) == pytest.approx(
        math.dist(pos_big, pos0), rel=1e-9
    )
    assert ORBIT_SENSITIVITY == 0.4


@pytest.mark.parametrize("parallel", [False, True])
def test_pan_moves_focus_and_position_together(parallel):
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window, parallel=parallel)
    pos0, foc0, direction0 = camera_frame(camera)

    pan(renderer.GetActiveCamera(), renderer, 25.0, -15.0)
    pos1, foc1, direction1 = camera_frame(camera)

    shift_foc = sub(foc1, foc0)
    shift_pos = sub(pos1, pos0)
    assert math.dist(shift_pos, shift_foc) < 1e-9
    assert math.dist(shift_foc, (0.0, 0.0, 0.0)) > 1e-3
    assert abs(dot(shift_foc, direction0)) < 1e-9 * math.dist(shift_foc, (0, 0, 0)) + 1e-12
    # panning must not rotate the camera: view direction unchanged
    for i in range(3):
        assert direction1[i] == pytest.approx(direction0[i], abs=1e-9)


def test_pan_moves_cursor_world_point_with_cursor():
    """The world point that the cursor grabbed must follow the pointer.

    Pan moves the scene with the cursor: the world content that was under
    the pixel at drag start sits at pixel + (dx, dy) afterwards.
    """
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window)
    window.Render()
    x_pix, y_pix = 250.0, 100.0
    dx_pix, dy_pix = 40.0, 30.0
    grabbed = cursor_focal_point(camera, renderer, x_pix, y_pix)
    pan(camera, renderer, dx_pix, dy_pix)
    window.Render()
    follows = cursor_focal_point(camera, renderer, x_pix + dx_pix, y_pix + dy_pix)
    assert math.dist(grabbed, follows) / max(1e-9, math.dist(grabbed, tuple(camera.GetFocalPoint()))) < 1e-6, (
        "pan must move the grabbed world point with the cursor"
    )


@pytest.mark.parametrize("parallel", [False, True])
def test_zoom_at_cursor_point_invariant(parallel):
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window, parallel=parallel)
    window.Render()
    x_pix, y_pix = 317.0, 88.0
    before = cursor_focal_point(camera, renderer, x_pix, y_pix)
    zoom_at(camera, renderer, x_pix, y_pix, 2.5)
    window.Render()
    after = cursor_focal_point(camera, renderer, x_pix, y_pix)
    relative_err = math.dist(before, after) / max(1e-9, math.dist(before, tuple(camera.GetFocalPoint())))
    assert relative_err < 1e-6, f"cursor point moved: err={relative_err:.3e}"


def test_zoom_at_parallel_scales_down():
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window, parallel=True)
    window.Render()
    scale0 = camera.GetParallelScale()
    zoom_at(camera, renderer, 200.0, 150.0, 4.0)
    assert camera.GetParallelScale() == pytest.approx(scale0 / 4.0, rel=1e-9)


def test_zoom_at_stays_center_anchor_when_cursor_center():
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window)
    window.Render()
    foc0 = tuple(camera.GetFocalPoint())
    pos0 = tuple(camera.GetPosition())
    direction0 = camera_frame(camera)[2]
    zoom_at(camera, renderer, 200.0, 150.0, 2.0)
    window.Render()
    foc1 = tuple(camera.GetFocalPoint())
    pos1 = tuple(camera.GetPosition())
    # center pixel: the ray through it is the camera axis, so position and
    # focal point both move forward along it by the same amount
    t = dot(sub(pos1, pos0), direction0)
    assert t > 0.0
    pos_pred = tuple(pos0[i] + direction0[i] * t for i in range(3))
    assert math.dist(pos_pred, pos1) < 1e-9
    assert math.dist(foc1, pos1) == pytest.approx(math.dist(foc0, pos0) / 2.0, rel=1e-9)


def test_zoom_at_invalid_factor_is_noop():
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window)
    pos0, foc0 = tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())
    zoom_at(camera, renderer, 250.0, 100.0, 0.0)
    assert tuple(camera.GetPosition()) == pos0
    assert tuple(camera.GetFocalPoint()) == foc0


@pytest.mark.parametrize("size", [(400, 0), (0, 300), (0, 0)])
def test_zoom_at_zero_size_window_is_noop(size):
    """Invalid window size must not raise (height 0 divides in aspect)."""
    renderer, window = make_renderer()
    # A render clamps the window to VTK's minimum size, so honor the size
    # only pre-render and configure the camera without rendering.
    window.SetSize(*size)
    camera = renderer.GetActiveCamera()
    camera.SetPosition(30.0, -40.0, 25.0)
    camera.SetFocalPoint(5.0, 6.0, 7.0)
    camera.SetViewUp(0.0, 0.1, 1.0)
    assert tuple(window.GetSize()) == size
    pos0, foc0 = tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())
    zoom_at(camera, renderer, 200.0, 150.0, 2.0)
    assert tuple(camera.GetPosition()) == pos0
    assert tuple(camera.GetFocalPoint()) == foc0


def test_zoom_at_perspective_distance_clamped_at_boundaries():
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window)
    assert math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())) > (
        1e-2 * 4.0
    )

    # Repeated zoom-in converges onto the 1e-2 mm lower limit, never past it.
    for _ in range(60):
        zoom_at(camera, renderer, 200.0, 150.0, 2.0)
    assert math.dist(
        tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())
    ) == pytest.approx(1e-2, rel=1e-6)

    # Already at the limit: further zoom-in attempts move nothing (at
    # float tolerance; 0.01 mm is not exactly representable).
    frozen = (tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
    zoom_at(camera, renderer, 200.0, 150.0, 2.0)
    assert math.dist(tuple(camera.GetPosition()), frozen[0]) < 1e-9
    assert math.dist(tuple(camera.GetFocalPoint()), frozen[1]) < 1e-9

    # Zooming way out clamps at 1e7 mm...
    zoom_at(camera, renderer, 200.0, 150.0, 1e-9)
    assert math.dist(
        tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())
    ) == pytest.approx(1e7, rel=1e-6)

    # ... and the camera remains usable afterwards (zooming back in works).
    zoom_at(camera, renderer, 200.0, 150.0, 2.0)
    recovered = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
    assert 1e-2 < recovered < 1e7


def test_zoom_at_parallel_scale_clamped_at_boundaries():
    renderer, window = make_renderer()
    camera = reset_camera(renderer, window, parallel=True)
    assert camera.GetParallelScale() == pytest.approx(12.0)

    for _ in range(60):
        zoom_at(camera, renderer, 200.0, 150.0, 2.0)
    assert camera.GetParallelScale() == pytest.approx(1e-3, rel=1e-6)

    # Already at the limit: further zoom-in attempts move nothing.
    scale_frozen = camera.GetParallelScale()
    zoom_at(camera, renderer, 200.0, 150.0, 2.0)
    assert abs(camera.GetParallelScale() - scale_frozen) < 1e-12

    # Zooming way out clamps at 1e7 mm...
    zoom_at(camera, renderer, 200.0, 150.0, 1e-10)
    assert camera.GetParallelScale() == pytest.approx(1e7, rel=1e-6)

    # ... and the scale remains usable afterwards (zooming back in works).
    zoom_at(camera, renderer, 200.0, 150.0, 2.0)
    assert 1e-3 < camera.GetParallelScale() < 1e7
