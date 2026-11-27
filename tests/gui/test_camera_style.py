"""Tests for CadInteractorStyle using an offscreen vtkRenderWindow.

Events are driven programmatically through the interactor's event methods
(SetEventInformationFlipY + MiddleButtonPressEvent etc.), no Qt required.
``SetEventInformationFlipY(x, y, ...)`` takes the ``y`` coordinate counted
from the top of the window, mirroring what real GUI backends deliver.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("vtk")

import vtk  # noqa: E402
from vtkmodules.util.numpy_support import vtk_to_numpy  # noqa: E402

from shincad.gui.camera import (  # noqa: E402
    CadInteractorStyle,
    WHEEL_ZOOM_STEP,
)

W, H = 400, 300


def make_offscreen_view(parallel=False):
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetSize(W, H)
    renderer = vtk.vtkRenderer()
    window.AddRenderer(renderer)
    camera = renderer.GetActiveCamera()
    camera.SetPosition(30.0, -40.0, 25.0)
    camera.SetFocalPoint(5.0, 6.0, 7.0)
    camera.SetViewUp(0.0, 0.1, 1.0)
    if parallel:
        camera.ParallelProjectionOn()
        camera.SetParallelScale(12.0)
    window.Render()

    interactor = vtk.vtkRenderWindowInteractor()
    interactor.SetRenderWindow(window)
    style = CadInteractorStyle()
    style.attach(interactor, renderer)
    interactor.Initialize()
    return interactor, style, renderer, camera


def cam_state(camera):
    return (
        tuple(camera.GetPosition()),
        tuple(camera.GetFocalPoint()),
        tuple(camera.GetViewUp()),
    )


def flip(iren, x, y_top, ctrl=0, shift=0):
    iren.SetEventInformationFlipY(int(x), int(y_top), ctrl, shift)


def press_char(iren, ch):
    """Deliver a keycode like QVTKRenderWindowInteractor.keyPressEvent."""
    iren.SetEventInformationFlipY(W // 2, H // 2, 0, 0, ch)
    iren.KeyPressEvent()
    iren.CharEvent()


def test_builtin_char_keys_do_nothing():
    """VTK builtin char commands must be swallowed: 'r' must not ResetCamera,
    'w' must not flip the representation to wireframe, 'e'/'q' must not fire
    ExitEvent, and ``user_manipulated`` must stay untouched. The app owns
    keys through Qt shortcuts, not through the VTK style."""
    iren, style, renderer, camera = make_offscreen_view()
    # An actor is required: ResetCamera is a no-op on an empty renderer, so
    # only with geometry does the builtin 'r' actually move the camera.
    cube = vtk.vtkCubeSource()
    cube.SetXLength(40.0)
    cube.SetYLength(40.0)
    cube.SetZLength(40.0)
    cube.SetCenter(5.0, 6.0, 7.0)
    cube.Update()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(cube.GetOutputPort())
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    renderer.AddActor(actor)
    renderer.GetRenderWindow().Render()
    exits = []
    iren.AddObserver("ExitEvent", lambda o, e: exits.append(True))
    before = cam_state(camera)
    press_char(iren, "r")
    assert cam_state(camera) == before, "builtin 'r' must not reset the camera"
    press_char(iren, "w")
    assert actor.GetProperty().GetRepresentation() == 2, (
        "builtin 'w' must not change the representation")
    for ch in ("e", "q", "f", "3"):
        press_char(iren, ch)
    assert exits == [], "builtin 'e'/'q' must not fire ExitEvent"
    assert not style.user_manipulated


def cursor_focal_point(renderer, camera, x_pix, y_bottom):
    """Analytic focal-plane world point under a bottom-origin pixel."""
    renderer.GetRenderWindow().Render()
    pos = tuple(camera.GetPosition())
    foc = tuple(camera.GetFocalPoint())
    distance = math.dist(pos, foc)
    direction = tuple((foc[i] - pos[i]) / distance for i in range(3))
    up_hint = tuple(camera.GetViewUp())
    rx = direction[1] * up_hint[2] - direction[2] * up_hint[1]
    ry = direction[2] * up_hint[0] - direction[0] * up_hint[2]
    rz = direction[0] * up_hint[1] - direction[1] * up_hint[0]
    rl = math.sqrt(rx * rx + ry * ry + rz * rz)
    right = (rx / rl, ry / rl, rz / rl)
    up = (
        right[1] * direction[2] - right[2] * direction[1],
        right[2] * direction[0] - right[0] * direction[2],
        right[0] * direction[1] - right[1] * direction[0],
    )
    width, height = renderer.GetRenderWindow().GetSize()
    aspect = width / height
    ndc_x = 2.0 * x_pix / width - 1.0
    ndc_y = 2.0 * y_bottom / height - 1.0
    if camera.GetParallelProjection():
        half_h = camera.GetParallelScale()
        return tuple(
            foc[i] + right[i] * (ndc_x * half_h * aspect)
            + up[i] * (ndc_y * half_h)
            for i in range(3)
        )
    tan_half = math.tan(math.radians(camera.GetViewAngle()) / 2.0)
    return tuple(
        foc[i] + right[i] * (ndc_x * tan_half * aspect * distance)
        + up[i] * (ndc_y * tan_half * distance)
        for i in range(3)
    )


def test_middle_drag_orbits_camera():
    iren, style, renderer, camera = make_offscreen_view()
    before = cam_state(camera)
    flip(iren, 200, 150)
    iren.MiddleButtonPressEvent()
    flip(iren, 140, 150)
    iren.MouseMoveEvent()
    iren.MiddleButtonReleaseEvent()
    after = cam_state(camera)
    assert math.dist(after[0], before[0]) > 1e-3, "middle drag must orbit (move the camera)"
    assert math.dist(after[1], before[1]) < 1e-9, "orbit keeps the focal point"
    assert abs(math.dist(after[0], after[1]) - math.dist(before[0], before[1])) < 1e-6


def test_ctrl_middle_drag_pans_camera():
    iren, style, renderer, camera = make_offscreen_view()
    before = cam_state(camera)
    flip(iren, 200, 150, ctrl=1)
    iren.MiddleButtonPressEvent()
    flip(iren, 240, 130, ctrl=1)
    iren.MouseMoveEvent()
    iren.MiddleButtonReleaseEvent()
    after = cam_state(camera)
    shift_pos = tuple(after[0][i] - before[0][i] for i in range(3))
    shift_foc = tuple(after[1][i] - before[1][i] for i in range(3))
    assert math.dist(shift_pos, shift_foc) < 1e-9, "pan moves position and focal point together"
    assert math.dist(shift_foc, (0.0, 0.0, 0.0)) > 1e-4, "Ctrl+middle drag must pan"


def test_shift_middle_drag_zooms_in_on_upward_drag():
    iren, style, renderer, camera = make_offscreen_view()
    before = cam_state(camera)
    flip(iren, 200, 150, shift=1)
    iren.MiddleButtonPressEvent()
    flip(iren, 200, 130, shift=1)  # drag up (y_top decreases) = zoom in
    iren.MouseMoveEvent()
    iren.MiddleButtonReleaseEvent()
    after = cam_state(camera)
    d0 = math.dist(before[0], before[1])
    d1 = math.dist(after[0], after[1])
    # 20 px up: distance must shrink by the literal 1.01**20, pinning
    # DRAG_ZOOM_STEP == 1.01 (mutating the constant breaks this).
    assert d1 == pytest.approx(d0 / 1.22, rel=0.05)
    assert not camera.GetParallelProjection()


def test_shift_middle_drag_zooms_out_on_downward_drag():
    iren, style, renderer, camera = make_offscreen_view()
    before = cam_state(camera)
    flip(iren, 200, 150, shift=1)
    iren.MiddleButtonPressEvent()
    flip(iren, 200, 170, shift=1)  # drag down (y_top increases) = zoom out
    iren.MouseMoveEvent()
    iren.MiddleButtonReleaseEvent()
    d0 = math.dist(before[0], before[1])
    d1 = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
    assert d1 == pytest.approx(d0 * 1.22, rel=0.05)


def test_shift_middle_zoom_anchor_is_press_position():
    """While zooming, the world point under the press pixel must stay put."""
    iren, style, renderer, camera = make_offscreen_view()
    x_pix, y_bottom = 150.0, 80.0
    before_point = cursor_focal_point(renderer, camera, x_pix, y_bottom)
    d0 = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))

    flip(iren, x_pix, H - 1 - y_bottom, shift=1)
    iren.MiddleButtonPressEvent()
    flip(iren, x_pix, H - 1 - (y_bottom + 20), shift=1)  # drag up 20 px
    iren.MouseMoveEvent()
    iren.MiddleButtonReleaseEvent()

    after_point = cursor_focal_point(renderer, camera, x_pix, y_bottom)
    relative = math.dist(before_point, after_point) / max(
        1e-9, math.dist(before_point, tuple(camera.GetFocalPoint()))
    )
    assert relative < 1e-6, "zoom anchor must be the press position, not the focal point"
    d1 = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
    assert d1 == pytest.approx(d0 / 1.22, rel=0.05)


def test_shift_middle_drag_zoom_100px_totals_2_7x():
    """A 100 px drag zooms by the literal 1.01**100 == 2.7x."""
    iren, style, renderer, camera = make_offscreen_view()
    before = cam_state(camera)
    flip(iren, 200, 230, shift=1)
    iren.MiddleButtonPressEvent()
    flip(iren, 200, 130, shift=1)  # drag up 100 px = zoom in
    iren.MouseMoveEvent()
    iren.MiddleButtonReleaseEvent()
    d0 = math.dist(before[0], before[1])
    d1 = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
    assert d1 == pytest.approx(d0 / 2.7, rel=0.05)


def test_wheel_forward_zooms_in_backward_zooms_out():
    iren, style, renderer, camera = make_offscreen_view()
    d0 = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
    flip(iren, 123, 77)
    iren.MouseWheelForwardEvent()
    d1 = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
    assert d1 == pytest.approx(d0 / WHEEL_ZOOM_STEP, rel=1e-6)
    flip(iren, 123, 77)
    iren.MouseWheelBackwardEvent()
    d2 = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
    assert d2 == pytest.approx(d0, rel=1e-6)


def test_wheel_zoom_is_cursor_anchored():
    iren, style, renderer, camera = make_offscreen_view()
    x_pix, y_pix = 317.0, 200.0
    flips = H - 1 - y_pix
    before = cursor_focal_point(renderer, camera, x_pix, y_pix)
    flip(iren, x_pix, flips)
    iren.MouseWheelForwardEvent()
    after = cursor_focal_point(renderer, camera, x_pix, y_pix)
    assert math.dist(before, after) < 1e-6, "wheel zoom must keep the cursor world point"


def test_left_drag_does_not_change_camera():
    iren, style, renderer, camera = make_offscreen_view()
    before = cam_state(camera)
    flip(iren, 100, 100)
    iren.LeftButtonPressEvent()
    flip(iren, 300, 100)
    iren.MouseMoveEvent()
    flip(iren, 300, 250)
    iren.MouseMoveEvent()
    iren.LeftButtonReleaseEvent()
    after = cam_state(camera)
    assert before == after, "left drag must not change the camera"


def test_left_click_callback_fires_without_drag_only():
    iren, style, renderer, camera = make_offscreen_view()
    clicks = []
    style.on_left_click = lambda x, y: clicks.append((x, y))
    flip(iren, 111, 115)
    iren.LeftButtonPressEvent()
    iren.LeftButtonReleaseEvent()
    assert clicks == [(111, 115)], (clicks,)
    # dragging suppresses the click callback
    flip(iren, 111, 115)
    iren.LeftButtonPressEvent()
    flip(iren, 150, 115)
    iren.MouseMoveEvent()
    iren.LeftButtonReleaseEvent()
    assert len(clicks) == 1, (clicks,)


def test_left_click_below_threshold_still_fires():
    iren, style, renderer, camera = make_offscreen_view()
    clicks = []
    style.on_left_click = lambda x, y: clicks.append((x, y))
    flip(iren, 200, 150)
    iren.LeftButtonPressEvent()
    flip(iren, 201, 151)  # 1px jitter, not a drag
    iren.MouseMoveEvent()
    iren.LeftButtonReleaseEvent()
    assert clicks == [(201, 151)]


def test_left_click_during_middle_orbit_still_fires_and_orbit_continues():
    """Per-button press slots: left press/release inside a middle drag."""
    iren, style, renderer, camera = make_offscreen_view()
    clicks = []
    style.on_left_click = lambda x, y: clicks.append((x, y))
    focal0 = tuple(camera.GetFocalPoint())
    # start a middle drag (orbit)
    flip(iren, 200, 150)
    iren.MiddleButtonPressEvent()
    flip(iren, 140, 150)
    iren.MouseMoveEvent()
    mid_orbit_state = cam_state(camera)

    # left press+release at one spot must still register as a click
    flip(iren, 140, 150)
    iren.LeftButtonPressEvent()
    iren.LeftButtonReleaseEvent()
    assert clicks == [(140, 150)], (clicks,)

    # middle drag must keep orbiting after the interleaved left click
    flip(iren, 120, 150)
    iren.MouseMoveEvent()
    iren.MiddleButtonReleaseEvent()
    after = cam_state(camera)
    assert after != mid_orbit_state, "middle drag must keep orbiting after a left click"
    assert math.dist(tuple(camera.GetFocalPoint()), focal0) < 1e-9


def test_right_click_callback_and_no_camera_change():
    iren, style, renderer, camera = make_offscreen_view()
    rights = []
    style.on_right_click = lambda x, y: rights.append((x, y))
    before = cam_state(camera)
    flip(iren, 88, 66)
    iren.RightButtonPressEvent()
    iren.RightButtonReleaseEvent()
    assert rights == [(88, 66)]
    assert cam_state(camera) == before


def test_callbacks_none_by_default_no_crash():
    iren, style, renderer, camera = make_offscreen_view()
    assert style.on_left_click is None
    assert style.on_right_click is None
    flip(iren, 50, 50)
    iren.LeftButtonPressEvent()
    iren.LeftButtonReleaseEvent()
    iren.RightButtonPressEvent()
    iren.RightButtonReleaseEvent()


def test_interleaved_left_middle_press_keeps_left_press_position():
    """Middle press+release must not consume the pending left press slot."""
    iren, style, renderer, camera = make_offscreen_view()
    clicks = []
    style.on_left_click = lambda x, y: clicks.append((x, y))
    flip(iren, 111, 115)
    iren.LeftButtonPressEvent()
    # middle click in between (press+release without drag)
    flip(iren, 222, 130)
    iren.MiddleButtonPressEvent()
    iren.MiddleButtonReleaseEvent()
    flip(iren, 111, 115)
    iren.LeftButtonReleaseEvent()
    assert clicks == [(111, 115)], (clicks,)


def _window_pixels(window):
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(window)
    grabber.Update()
    image = grabber.GetOutput()
    width, height, _ = image.GetDimensions()
    pixels = vtk_to_numpy(image.GetPointData().GetScalars())
    return pixels.reshape(height, width, -1)


@pytest.mark.parametrize(("notches", "backward"), [(25, True), (12, False)])
def test_wheel_zoom_updates_clipping_range(notches, backward):
    """After big wheel zooms the cube stays visible and clipping sane."""
    iren, style, renderer, camera = make_offscreen_view()
    window = iren.GetRenderWindow()
    window.Render()
    baseline = _window_pixels(window)
    cube = vtk.vtkCubeSource()
    cube.SetXLength(40.0)
    cube.SetYLength(40.0)
    cube.SetZLength(40.0)
    cube.SetCenter(5.0, 6.0, 7.0)
    cube.Update()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(cube.GetOutputPort())
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    renderer.AddActor(actor)
    renderer.ResetCamera()
    window.Render()
    visible_pixels = (np.abs(_window_pixels(window).astype(int) - baseline.astype(int)) > 8).any(axis=2).sum()
    assert visible_pixels > 50, "sanity: cube is on screen before zooming"

    flip(iren, 200, 150)
    for _ in range(notches):
        if backward:
            iren.MouseWheelBackwardEvent()
        else:
            iren.MouseWheelForwardEvent()

    after_pixels = (np.abs(_window_pixels(window).astype(int) - baseline.astype(int)) > 8).any(axis=2).sum()
    assert after_pixels > 50, "model must stay visible after zooming"
    near, far = camera.GetClippingRange()
    assert 0.0 < near < far
    # The cube must be rendered: directly compare against a camera that clips
    # everything, instead of assuming the camera distance is bracketed (the
    # camera may legitimately sit inside datum/near geometry depth range).
    saved = camera.GetClippingRange()
    camera.SetClippingRange(0.0, 1e-6)
    window.Render()
    clipped_pixels = (np.abs(_window_pixels(window).astype(int) - baseline.astype(int)) > 8).any(axis=2).sum()
    camera.SetClippingRange(*saved)
    window.Render()
    assert abs(int(clipped_pixels) - int(after_pixels)) > 50, (
        "clipping range actually clips the cube: zeroing it must blank the view"
    )


def test_wheel_zoom_parallel_keeps_projection_and_scale():
    iren, style, renderer, camera = make_offscreen_view(parallel=True)
    flip(iren, 200, 150)
    iren.MouseWheelForwardEvent()
    assert camera.GetParallelProjection()
    scale0 = camera.GetParallelScale()
    flip(iren, 200, 150)
    iren.MouseWheelForwardEvent()
    assert camera.GetParallelScale() == pytest.approx(scale0 / WHEEL_ZOOM_STEP, rel=1e-6)


def test_render_called_on_camera_change():
    iren, style, renderer, camera = make_offscreen_view()
    window = iren.GetRenderWindow()
    renders = []
    window.AddObserver("RenderEvent", lambda o, e: renders.append(True))
    n0 = len(renders)
    flip(iren, 200, 150)
    iren.MiddleButtonPressEvent()
    flip(iren, 210, 150)
    iren.MouseMoveEvent()
    assert len(renders) > n0, "style must re-render after camera changes"


def test_wheel_zoom_parallel_is_cursor_anchored():
    iren, style, renderer, camera = make_offscreen_view(parallel=True)
    window = renderer.GetRenderWindow()
    window.Render()
    x_pix, y_pix = 122.0, 66.0
    y_top = H - 1 - y_pix
    scale0 = camera.GetParallelScale()
    before = cursor_focal_point(renderer, camera, x_pix, y_pix)
    flip(iren, x_pix, y_top)
    iren.MouseWheelForwardEvent()
    after = cursor_focal_point(renderer, camera, x_pix, y_pix)
    assert camera.GetParallelScale() == pytest.approx(scale0 / WHEEL_ZOOM_STEP, rel=1e-9)
    assert math.dist(before, after) < 1e-6, "parallel wheel zoom must keep the cursor world point"


def test_resize_honored_and_wheel_still_cursor_anchored():
    """After SetSize+render the style uses the new pixels for the anchor."""
    iren, style, renderer, camera = make_offscreen_view()
    window = renderer.GetRenderWindow()
    window.SetSize(600, 450)
    window.Render()
    assert tuple(window.GetSize()) == (600, 450)

    x_pix, y_pix = 595.0, 225.0
    before = cursor_focal_point(renderer, camera, x_pix, y_pix)
    d_before = math.dist(tuple(camera.GetPosition()), tuple(camera.GetFocalPoint()))
    flip(iren, x_pix, 450 - 1 - int(y_pix))
    iren.MouseWheelForwardEvent()
    after = cursor_focal_point(renderer, camera, x_pix, y_pix)
    assert math.dist(before, after) < 1e-6, (
        "wheel zoom must stay cursor-anchored at the resized 600x450 window"
    )
    assert math.dist(
        tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())
    ) == pytest.approx(d_before / WHEEL_ZOOM_STEP, rel=1e-9), "wheel must actually zoom in"


def test_configure_event_clears_stale_drag_and_click_state():
    """A resize (ConfigureEvent) must cancel an in-flight drag."""
    iren, style, renderer, camera = make_offscreen_view()
    window = renderer.GetRenderWindow()
    # start a middle drag
    flip(iren, 200, 150)
    iren.MiddleButtonPressEvent()
    flip(iren, 140, 150)
    iren.MouseMoveEvent()
    mid_state = cam_state(camera)
    # resize: new size then ConfigureEvent (as a real GUI delivers)
    window.SetSize(600, 450)
    window.Render()
    style.InvokeEvent("ConfigureEvent")
    assert style._drag_mode is None and not style._press_pos
    # stale move from the pre-resize drag must do nothing
    flip(iren, 120, 150)
    iren.MouseMoveEvent()
    assert cam_state(camera) == mid_state
    # clicking still works normally afterwards
    clicks = []
    style.on_left_click = lambda x, y: clicks.append((x, y))
    flip(iren, 120, 150)
    iren.LeftButtonPressEvent()
    iren.LeftButtonReleaseEvent()
    assert clicks == [(120, 150)]
