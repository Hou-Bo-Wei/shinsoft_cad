"""SolidWorks-like camera operations and interaction style.

Pure VTK, no Qt. Units are millimeters, Z axis is up.

Coordinate conventions used in this module:

- Pixel positions handed to :func:`orbit`/:func:`pan`/:func:`zoom_at` and the
  event delta bookkeeping of :class:`CadInteractorStyle` are display
  coordinates with ``y = 0`` at the bottom of the window (VTK's own event
  convention).
- ``STANDARD_VIEWS`` directions are the vectors from the focal point to the
  camera position (``pos = focal + direction * distance``): ``front`` puts
  the camera at -Y looking back at the focal point, ``top`` puts it above
  (+Z) looking down.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import vtk

# Wheel zoom step per wheel notch, matching typical VTK-based CAD viewers.
WHEEL_ZOOM_STEP = 1.1

# Orbit sensitivity in degrees per pixel of drag, close to VTK's trackball
# rotate speed (~180 deg / 400 px window).
ORBIT_SENSITIVITY = 0.4

# English identifiers for standard view names.
STANDARD_VIEWS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {
    "front": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    "back": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "left": ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "right": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "top": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "bottom": ((0.0, 0.0, -1.0), (0.0, -1.0, 0.0)),
    "iso": ((1.0, -1.0, 1.0), (0.0, 0.0, 1.0)),
}

VIEW_LABELS: dict[str, str] = {
    "front": "前視",
    "back": "後視",
    "left": "左視",
    "right": "右視",
    "top": "上視",
    "bottom": "下視",
    "iso": "等角視圖",
}


def _norm(vec: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(vec[0] ** 2 + vec[1] ** 2 + vec[2] ** 2)
    if length == 0.0:
        raise ValueError("zero vector")
    return (vec[0] / length, vec[1] / length, vec[2] / length)


def _cross(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _sub(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _camera_frame(camera: vtk.vtkCamera, renderer: vtk.vtkRenderer) -> tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
    float,
    float,
]:
    """Orthonormal frame and view sizes at the focal plane.

    Returns (position, focal_point, view_direction, right, up, aspect,
    tan_half_view). ``up`` is the orthogonalized effective view-up actually
    used by VTK's projection matrices (not the raw hint returned by
    GetViewUp()).
    """
    pos = tuple(camera.GetPosition())
    focal = tuple(camera.GetFocalPoint())
    view_dir = _norm(_sub(focal, pos))
    up_hint = tuple(camera.GetViewUp())
    right = _norm(_cross(view_dir, up_hint))
    up = _cross(right, view_dir)
    width, height = renderer.GetRenderWindow().GetSize()
    aspect = width / height
    tan_half = math.tan(math.radians(camera.GetViewAngle()) / 2.0)
    return pos, focal, view_dir, right, up, aspect, tan_half


def apply_standard_view(camera: vtk.vtkCamera, name: str) -> None:
    """Point the camera along a standard view direction.

    ``STANDARD_VIEWS[name][0]`` is the direction from the focal point to the
    camera position (``pos = focal + direction * distance``): ``front`` puts
    the camera on the -Y side, ``top`` above at +Z. Keeps the focal point
    and the distance to it; raises ``KeyError`` for an unknown name.
    """
    try:
        direction, view_up = STANDARD_VIEWS[name]
    except KeyError as exc:
        raise KeyError(f"unknown standard view: {name!r}") from exc
    direction = _norm(direction)
    focal = tuple(camera.GetFocalPoint())
    pos = tuple(camera.GetPosition())
    distance = math.dist(pos, focal)
    camera.SetPosition(
        focal[0] + direction[0] * distance,
        focal[1] + direction[1] * distance,
        focal[2] + direction[2] * distance,
    )
    camera.SetViewUp(*view_up)
    camera.OrthogonalizeViewUp()


def orbit(
    camera: vtk.vtkCamera,
    dx_pixels: float,
    dy_pixels: float,
    sensitivity: float = ORBIT_SENSITIVITY,
) -> None:
    """Rotate the camera about its focal point (trackball-style orbit).

    ``dx_pixels``/``dy_pixels`` are signed drag deltas in bottom-origin
    window coordinates: dragging right gives ``dx > 0``, dragging up gives
    ``dy > 0``. The rotation is ``sensitivity`` degrees per pixel, which at
    the default 0.4 matches VTK's own trackball rotate speed; the model
    follows the pointer (drag right spins the model right, dragging up
    lowers the camera so the near-side surface of the model rises with the
    pointer).
    """
    # VTK's Azimuth sign is opposite of the SolidWorks feel for horizontal
    # orbit, so only dx is negated; dragging up (dy > 0) moves the near-side
    # model surface up, which requires lowering the camera, hence the
    # negated Elevation too. Zero-delta calls must not touch the camera at
    # all: even Elevation(0) rewrites the position bits and
    # OrthogonalizeViewUp() changes the stored view-up, which made identical
    # calls diverge.
    if dx_pixels:
        camera.Azimuth(-dx_pixels * sensitivity)
    if dy_pixels:
        camera.Elevation(-dy_pixels * sensitivity)
        camera.OrthogonalizeViewUp()


def _half_view_sizes(camera: vtk.vtkCamera, renderer: vtk.vtkRenderer) -> tuple[float, float]:
    """Half width/height of the visible volume at the focal plane, in mm."""
    _, _, _, _, _, aspect, tan_half = _camera_frame(camera, renderer)
    if camera.GetParallelProjection():
        height = camera.GetParallelScale()
    else:
        distance = math.dist(
            tuple(camera.GetPosition()), tuple(camera.GetFocalPoint())
        )
        height = distance * tan_half
    return height * aspect, height


def pan(camera: vtk.vtkCamera, renderer: vtk.vtkRenderer, dx_pixels: float, dy_pixels: float) -> None:
    """Pan so the world point under the cursor follows the cursor.

    ``dx_pixels``/``dy_pixels`` are signed drag deltas in bottom-origin
    window coordinates; the scene moves with the pointer.
    """
    width, height = renderer.GetRenderWindow().GetSize()
    if width <= 0 or height <= 0:
        return
    half_w, half_h = _half_view_sizes(camera, renderer)
    pos, focal, _, right, up, _, _ = _camera_frame(camera, renderer)
    # Bottom-origin pixels with NDC y rising upward: dragging up (dy > 0)
    # must move the scene content up with the cursor, which means the
    # camera moves DOWN in view space (and right for dx > 0).
    shift_right = -half_w * 2.0 * dx_pixels / width
    shift_up = -half_h * 2.0 * dy_pixels / height
    new_focal = tuple(
        focal[i] + right[i] * shift_right + up[i] * shift_up for i in range(3)
    )
    new_pos = tuple(
        pos[i] + right[i] * shift_right + up[i] * shift_up for i in range(3)
    )
    camera.SetFocalPoint(*new_focal)
    camera.SetPosition(*new_pos)


# Zoom clamps: perspective camera distance limits in mm, and the matching
# parallel-projection limits for the parallel scale.
MIN_CAMERA_DISTANCE = 1e-2
MAX_CAMERA_DISTANCE = 1e7
MIN_PARALLEL_SCALE = 1e-3
MAX_PARALLEL_SCALE = 1e7


def zoom_at(
    camera: vtk.vtkCamera,
    renderer: vtk.vtkRenderer,
    x_pixel: float,
    y_pixel: float,
    factor: float,
) -> None:
    """Zoom around the world point under the given cursor pixel.

    ``x_pixel``/``y_pixel`` are window coordinates with ``y = 0`` at the
    bottom (VTK event convention). ``factor > 1`` zooms in. The world point
    under the cursor stays fixed on screen: the focal point and the camera
    position both move by the offset between the cursor's focal-plane point
    at the old view size and at the new one.

    The result distance is clamped: perspective view keeps the camera-to-
    focal distance within ``[MIN_CAMERA_DISTANCE, MAX_CAMERA_DISTANCE]`` and
    parallel projection keeps ``GetParallelScale()`` within
    ``[MIN_PARALLEL_SCALE, MAX_PARALLEL_SCALE]``. When ``factor`` would push
    past a limit the effective zoom shrinks silently to hit the boundary
    (    no error); if the view is already at a boundary nothing moves.
    """
    width, height = renderer.GetRenderWindow().GetSize()
    if width <= 0 or height <= 0 or factor <= 0.0:
        return
    pos, focal, _, right, up, aspect, tan_half = _camera_frame(camera, renderer)
    ndc_x = 2.0 * x_pixel / width - 1.0
    ndc_y = 2.0 * y_pixel / height - 1.0
    distance = math.dist(pos, focal)

    if camera.GetParallelProjection():
        old_half = camera.GetParallelScale()
        # Effective zoom = current scale / clamped new scale.
        new_half = min(MAX_PARALLEL_SCALE, max(MIN_PARALLEL_SCALE, old_half / factor))
        effective_factor = old_half / new_half
        if effective_factor == 1.0:
            return
        camera.SetParallelScale(new_half)
        # Parallel: the focal plane does not move, only the extent it covers
        # shrinks/grows; the cursor offset shrinks by 1/effective_factor, so
        # shift by the difference to keep the same world point under the
        # cursor.
        move_x = ndc_x * old_half * aspect - ndc_x * new_half * aspect
        move_y = ndc_y * old_half - ndc_y * new_half
        shift = tuple(right[i] * move_x + up[i] * move_y for i in range(3))
        camera.SetPosition(tuple(pos[i] + shift[i] for i in range(3)))
        camera.SetFocalPoint(tuple(focal[i] + shift[i] for i in range(3)))
        return
    # Perspective: dolly toward the cursor's focal-plane point. The ray
    # through the pixel hits the focal plane at
    #   cursor = focal + right * ndc_x * half_w + up * ndc_y * half_h
    # (half sizes at the focal plane); after dollying by ``factor`` that
    # same world point must still be under the cursor, which holds exactly
    # when both position and focal point scale toward the cursor point.
    new_distance = min(MAX_CAMERA_DISTANCE, max(MIN_CAMERA_DISTANCE, distance / factor))
    effective_factor = distance / new_distance
    if effective_factor == 1.0:
        return
    old_half = distance * tan_half
    cursor_world = tuple(
        focal[i]
        + right[i] * (ndc_x * old_half * aspect)
        + up[i] * (ndc_y * old_half)
        for i in range(3)
    )
    camera.SetPosition(
        pos[0] + (cursor_world[0] - pos[0]) * (1.0 - 1.0 / effective_factor),
        pos[1] + (cursor_world[1] - pos[1]) * (1.0 - 1.0 / effective_factor),
        pos[2] + (cursor_world[2] - pos[2]) * (1.0 - 1.0 / effective_factor),
    )
    camera.SetFocalPoint(
        focal[0] + (cursor_world[0] - focal[0]) * (1.0 - 1.0 / effective_factor),
        focal[1] + (cursor_world[1] - focal[1]) * (1.0 - 1.0 / effective_factor),
        focal[2] + (cursor_world[2] - focal[2]) * (1.0 - 1.0 / effective_factor),
    )


def _event_y_top(interactor: vtk.vtkRenderWindowInteractor) -> int:
    """Y coordinate of the current event counted from the top of the window."""
    _, height = interactor.GetRenderWindow().GetSize()
    return height - 1 - interactor.GetEventPosition()[1]


class CadInteractorStyle(vtk.vtkInteractorStyleUser):
    """SolidWorks-like mouse bindings.

    - Middle drag: orbit; Ctrl+middle drag: pan; Shift+middle drag: zoom
      (drag up = zoom in, anchored at the press position).
    - Wheel: zoom about the cursor, ``WHEEL_ZOOM_STEP`` per notch.
    - Left/right buttons do nothing by default, but the optional callbacks
      ``on_left_click``/``on_right_click`` are invoked as ``f(x, y)`` (pixel
      coordinates, ``y`` counted from the top) when the button is pressed
      and released without a drag.

    Any camera change is followed by ``ResetCameraClippingRange()`` so the
    scene stays visible after zooming, then a render.

    The style can be driven programmatically on an offscreen window by
    calling the interactor's ``SetEventInformationFlipY`` / event methods,
    no Qt required.
    """

    DRAG_THRESHOLD_PX = 3.0
    # Sensitivity of Shift+middle zoom: multiplier per pixel of vertical
    # drag (1.01 ** 100 == 2.7x over a 100 px drag).
    DRAG_ZOOM_STEP = 1.01

    def __init__(self) -> None:
        super().__init__()
        self.on_left_click: Callable[[float, float], None] | None = None
        self.on_right_click: Callable[[float, float], None] | None = None
        self._drag_mode: str | None = None
        self._last_pos: tuple[int, int] | None = None
        # Press positions are tracked per button so mixed presses (e.g.
        # pressing left while holding middle) do not clear each other.
        self._press_pos: dict[str, tuple[int, int]] = {}
        self._interactor: vtk.vtkRenderWindowInteractor | None = None
        self._renderer: vtk.vtkRenderer | None = None
        for event, handler in (
            ("MouseMoveEvent", self._on_mouse_move),
            ("MiddleButtonPressEvent", self._on_middle_press),
            ("MiddleButtonReleaseEvent", self._on_middle_release),
            ("LeftButtonPressEvent", self._on_left_press),
            ("LeftButtonReleaseEvent", self._on_left_release),
            ("RightButtonPressEvent", self._on_right_press),
            ("RightButtonReleaseEvent", self._on_right_release),
            ("MouseWheelForwardEvent", self._on_wheel_forward),
            ("MouseWheelBackwardEvent", self._on_wheel_backward),
            ("ConfigureEvent", self._on_configure),
        ):
            self.AddObserver(event, handler)

    def attach(self, interactor: vtk.vtkRenderWindowInteractor, renderer: vtk.vtkRenderer) -> None:
        self._interactor = interactor
        self._renderer = renderer
        interactor.SetInteractorStyle(self)

    def _camera(self) -> vtk.vtkCamera:
        return self._renderer.GetActiveCamera()  # type: ignore[union-attr]

    def render(self) -> None:
        if self._interactor is not None:
            self._interactor.GetRenderWindow().Render()

    def _apply_camera_change(self) -> None:
        """Update the clipping range after a camera change, then render."""
        if self._renderer is not None:
            self._renderer.ResetCameraClippingRange()
        self.render()

    def _on_configure(self, obj: vtk.vtkObject, event: str) -> None:
        self._drag_mode = None
        self._last_pos = None
        self._press_pos.clear()

    def _on_middle_press(self, obj: vtk.vtkObject, event: str) -> None:
        if self._interactor.GetControlKey():  # type: ignore[union-attr]
            self._drag_mode = "pan"
        elif self._interactor.GetShiftKey():  # type: ignore[union-attr]
            self._drag_mode = "zoom"
        else:
            self._drag_mode = "orbit"
        self._last_pos = tuple(self._interactor.GetEventPosition())  # type: ignore[union-attr]
        self._press_pos["middle"] = self._last_pos

    def _on_middle_release(self, obj: vtk.vtkObject, event: str) -> None:
        self._drag_mode = None
        self._last_pos = None
        self._press_pos.pop("middle", None)

    def _on_mouse_move(self, obj: vtk.vtkObject, event: str) -> None:
        if self._drag_mode is None or self._renderer is None:
            return
        ex, ey = self._interactor.GetEventPosition()  # type: ignore[union-attr]
        dx = ex - self._last_pos[0]
        dy = ey - self._last_pos[1]
        self._last_pos = (ex, ey)
        camera = self._camera()
        if self._drag_mode == "orbit":
            orbit(camera, dx, dy)
        elif self._drag_mode == "pan":
            pan(camera, self._renderer, dx, dy)
        elif self._drag_mode == "zoom":
            # dy > 0 is dragging up (bottom-origin coords): pull closer.
            # The anchor is the press position, so the world point under the
            # press pixel stays put while zooming (no focal drift).
            zoom_at(camera, self._renderer, *self._press_pos["middle"], self.DRAG_ZOOM_STEP ** dy)
        self._apply_camera_change()

    def _wheel(self, backward: bool) -> None:
        if self._renderer is None:
            return
        ex, ey_bottom = self._interactor.GetEventPosition()  # type: ignore[union-attr]
        factor = 1.0 / WHEEL_ZOOM_STEP if backward else WHEEL_ZOOM_STEP
        zoom_at(self._camera(), self._renderer, ex, ey_bottom, factor)
        self._apply_camera_change()

    def _on_wheel_forward(self, obj: vtk.vtkObject, event: str) -> None:
        self._wheel(False)

    def _on_wheel_backward(self, obj: vtk.vtkObject, event: str) -> None:
        self._wheel(True)

    def _on_left_press(self, obj: vtk.vtkObject, event: str) -> None:
        self._press_pos["left"] = tuple(self._interactor.GetEventPosition())  # type: ignore[union-attr]

    def _dispatch_release(self, callback_attr: str, button: str) -> None:
        press_pos = self._press_pos.pop(button, None)
        if press_pos is None or self._interactor is None:
            return
        end_pos = tuple(self._interactor.GetEventPosition())  # type: ignore[union-attr]
        moved = math.dist(end_pos, press_pos) > self.DRAG_THRESHOLD_PX
        callback: Callable[[float, float], None] | None = getattr(self, callback_attr)
        if callback is not None and not moved:
            callback(end_pos[0], _event_y_top(self._interactor))

    def _on_left_release(self, obj: vtk.vtkObject, event: str) -> None:
        self._dispatch_release("on_left_click", "left")

    def _on_right_press(self, obj: vtk.vtkObject, event: str) -> None:
        self._press_pos["right"] = tuple(self._interactor.GetEventPosition())  # type: ignore[union-attr]

    def _on_right_release(self, obj: vtk.vtkObject, event: str) -> None:
        self._dispatch_release("on_right_click", "right")
