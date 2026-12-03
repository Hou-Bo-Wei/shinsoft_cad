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

import numpy as np
from shincad.gui import vtk_api as vtk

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


def _add(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, float, float]:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(vec: tuple[float, ...], factor: float) -> tuple[float, float, float]:
    return (vec[0] * factor, vec[1] * factor, vec[2] * factor)


def _neg(vec: tuple[float, ...]) -> tuple[float, float, float]:
    return (-vec[0], -vec[1], -vec[2])


def _dot(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


# Corner index layout shared by box bounds and the face table below:
# index = (ix << 2) | (iy << 1) | iz, x = bounds[ix], y = bounds[2 + iy],
# z = bounds[4 + iz].
_CAMERA_BOX_FACES = (
    (1, 3, 7, 5),  # max Z
    (0, 4, 6, 2),  # min Z
    (0, 1, 3, 2),  # min X
    (4, 5, 7, 6),  # max X
    (2, 3, 7, 6),  # max Y
    (0, 1, 5, 4),  # min Y
)
# The same corner order as column indices into a bounds row.
_CAMERA_CORNER_COLUMNS = np.array(
    [(ix, 2 + iy, 4 + iz) for ix in (0, 1) for iy in (0, 1) for iz in (0, 1)]
)

# The perspective side planes used for clipping are opened by this factor
# beyond the real view volume, so geometry at the window border still counts.
FRUSTUM_SIDE_MARGIN = 1.05

# reset_clipping_range pads near and far by this share of the depth span...
CLIP_SPAN_MARGIN_RATIO = 0.02
# ...plus this share of the farthest depth, so that a flat face seen head-on
# (zero span) still lies strictly between the two planes.
CLIP_FAR_MARGIN_RATIO = 1e-3
# Smallest near/far ratio when there is no positive model depth to go by: the
# camera is inside a model actor's bounds, or no model is in view.
NEAR_FLOOR_RATIO = 1e-3
# Smallest near/far ratio while the in-view model is in front of the camera
# (lowered as far as needed to keep a closer model surface).
MODEL_NEAR_FLOOR_RATIO = 1e-2
# Relative gap kept between that lowered near plane and the model surface.
NEAR_MODEL_HEADROOM = 1e-3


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
    window = renderer.GetRenderWindow()
    width, height = window.GetSize() if window is not None else (0, 0)
    # No live window (e.g. camera set up before the widget is shown): fall
    # back to the 4:3 default so framing math still has a sane aspect.
    aspect = width / height if width > 0 and height > 0 else 4.0 / 3.0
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


def apply_normal_view(
    camera: vtk.vtkCamera,
    normal: tuple[float, float, float],
    up: tuple[float, float, float] | None = None,
) -> None:
    """Look straight at a plane (正視於): the camera sits on the ``normal`` side of the focal point.

    ``up`` is the preferred view-up (the plane's own y axis); without it Z is up, or Y when the
    plane is horizontal. Focal point and distance are kept.
    """
    direction = _norm(normal)
    if up is None or abs(_dot(_norm(up), direction)) > 0.999:
        up = (0.0, 1.0, 0.0) if abs(direction[2]) > 0.999 else (0.0, 0.0, 1.0)
    focal = tuple(camera.GetFocalPoint())
    distance = math.dist(tuple(camera.GetPosition()), focal)
    camera.SetPosition(*(focal[i] + direction[i] * distance for i in range(3)))
    camera.SetViewUp(*up)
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
    past a limit the effective zoom shrinks silently to hit the boundary (no
    error); if the view is already at a boundary nothing moves.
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


def _frustum_side_planes(
    pos: tuple[float, float, float],
    view_dir: tuple[float, float, float],
    right: tuple[float, float, float],
    up: tuple[float, float, float],
    tan_half: float,
    aspect: float,
) -> list[tuple[tuple[float, float, float], float]]:
    """Side planes ``(n, b)`` of the perspective view volume.

    A point ``v`` is inside when ``dot(n, v - pos) + b >= 0`` for all four.
    With the camera basis ``f``/``r``/``u`` and ``t = tan_half *
    FRUSTUM_SIDE_MARGIN``, the normals (not unit length) are
    ``t * aspect * f - r`` (right), ``t * aspect * f + r`` (left),
    ``t * f - u`` (top) and ``t * f + u`` (bottom). All four planes pass
    through the camera position, so every ``b`` is zero.
    """
    t = tan_half * FRUSTUM_SIDE_MARGIN
    planes: list[tuple[tuple[float, float, float], float]] = []
    planes.append((_sub(_scale(view_dir, t * aspect), right), 0.0))
    planes.append((_add(_scale(view_dir, t * aspect), right), 0.0))
    planes.append((_sub(_scale(view_dir, t), up), 0.0))
    planes.append((_add(_scale(view_dir, t), up), 0.0))
    return planes


def _parallel_side_planes(
    right: tuple[float, float, float],
    up: tuple[float, float, float],
    parallel_scale: float,
    aspect: float,
) -> list[tuple[tuple[float, float, float], float]]:
    """Side planes ``(n, b)`` of the parallel view volume.

    Same convention as :func:`_frustum_side_planes`: a point is inside when
    ``dot(n, v - pos) + b >= 0``. The half height is ``parallel_scale`` and
    the half width ``parallel_scale * aspect``; the planes run along the view
    axis and the normals are unit length, so ``b`` is that half size.
    """
    s = parallel_scale
    return [
        (_neg(right), s * aspect),
        (right, s * aspect),
        (_neg(up), s),
        (up, s),
    ]


def _clip_polygon_halfspace(
    polygon: list[tuple[float, float, float]],
    normal: tuple[float, float, float],
    offset: float,
) -> list[tuple[float, float, float]]:
    """Sutherland-Hodgman clip of a polygon, keeping ``n·v + offset >= 0``.

    ``n`` is ``normal`` scaled to unit length; ``offset`` is not rescaled, so
    pass a unit normal whenever the offset is not zero.
    """
    if not polygon:
        return []
    length = math.sqrt(_dot(normal, normal))
    if length == 0.0:
        raise ValueError("zero plane normal")
    n = _scale(normal, 1.0 / length)
    clipped: list[tuple[float, float, float]] = []
    for i, cur in enumerate(polygon):
        nxt = polygon[(i + 1) % len(polygon)]
        d_cur = _dot(n, cur) + offset
        d_nxt = _dot(n, nxt) + offset
        if d_cur >= 0.0:
            clipped.append(cur)
            if d_nxt < 0.0:
                t = d_cur / (d_cur - d_nxt)
                clipped.append(
                    (cur[0] + t * (nxt[0] - cur[0]), cur[1] + t * (nxt[1] - cur[1]), cur[2] + t * (nxt[2] - cur[2]))
                )
        elif d_nxt >= 0.0:
            t = d_cur / (d_cur - d_nxt)
            clipped.append(
                (cur[0] + t * (nxt[0] - cur[0]), cur[1] + t * (nxt[1] - cur[1]), cur[2] + t * (nxt[2] - cur[2]))
            )
    return clipped


def _clipped_bounds_depths(
    bounds: tuple[float, float, float, float, float, float],
    pos: tuple[float, float, float],
    view_dir: tuple[float, float, float],
    side_planes: list[tuple[tuple[float, float, float], float]],
) -> tuple[float, float] | None:
    """Depth range of a bounds box inside the side planes.

    The six faces of the box (given in world coordinates) are clipped to the
    half-spaces ``dot(n, v - pos) + b >= 0``; the depths of the surviving
    vertices along ``view_dir`` give ``(min, max)``. Returns ``None`` when no
    face survives, i.e. the box is outside the view volume. A camera position
    inside the box lies on no face, so the caller has to account for it.
    """
    corners: list[tuple[float, float, float]] = []
    for ix in (0, 1):
        for iy in (0, 1):
            for iz in (0, 1):
                corner = (bounds[ix], bounds[2 + iy], bounds[4 + iz])
                corners.append(_sub(corner, pos))

    polygons: list[list[tuple[float, float, float]]] = []
    for face in _CAMERA_BOX_FACES:
        poly = [corners[i] for i in face]
        for normal, offset in side_planes:
            poly = _clip_polygon_halfspace(poly, normal, offset)
            if not poly:
                break
        if poly:
            polygons.append(poly)
    if not polygons:
        return None

    lo = math.inf
    hi = -math.inf
    for poly in polygons:
        for vertex in poly:
            depth = _dot(vertex, view_dir)
            lo = min(lo, depth)
            hi = max(hi, depth)
    return lo, hi


def _visible_depths(
    renderer: vtk.vtkRenderer,
    pos: tuple[float, float, float],
    view_dir: tuple[float, float, float],
    side_planes: list[tuple[tuple[float, float, float], float]],
    perspective: bool,
) -> tuple[float, float, float, float]:
    """``(lo, hi, model_lo, model_hi)`` view depths of what is inside the side planes.

    ``lo``/``hi`` cover every visible actor, ``model_lo`` is the nearest depth
    among actors with ``UseBounds`` on (the model; datum actors switch it
    off). A value with nothing to report is ``inf`` (``hi``: ``-inf``).

    In perspective, a camera inside or on an actor's bounds may have geometry
    arbitrarily close to it, so that actor's nearest depth counts as zero.

    All box corners are tested against the planes in one array operation; only
    boxes that cross a plane and could still widen the result are polygon
    clipped, which keeps this cheap enough to run on every mouse move.
    """
    rows: list[tuple[float, ...]] = []
    model_flags: list[bool] = []
    collection = renderer.GetActors()
    collection.InitTraversal()
    while True:
        actor = collection.GetNextItemAsObject()
        if actor is None:
            break
        if not actor.GetVisibility():
            continue
        bounds = actor.GetBounds()
        if bounds is None:
            continue
        rows.append(bounds)
        model_flags.append(bool(actor.GetUseBounds()))
    boxes = np.array(rows, dtype=float).reshape(-1, 6)
    # Drops non-finite bounds and VTK's empty-data sentinel (min > max).
    valid = np.isfinite(boxes).all(axis=1) & (boxes[:, 0::2] <= boxes[:, 1::2]).all(axis=1)
    boxes = boxes[valid]
    is_model = np.array(model_flags, dtype=bool)[valid]

    corners = boxes[:, _CAMERA_CORNER_COLUMNS] - np.array(pos)  # (boxes, 8, 3)
    depths = corners @ np.array(view_dir)
    normals = np.array([normal for normal, _ in side_planes])
    offsets = np.array([offset for _, offset in side_planes])
    in_plane = corners @ normals.T + offsets >= 0.0  # (boxes, 8, planes)
    nearest = depths.min(axis=1)
    farthest = depths.max(axis=1)
    wholly_in = in_plane.all(axis=(1, 2))
    wholly_out = (~in_plane).all(axis=1).any(axis=1)
    camera_in = np.zeros(len(boxes), dtype=bool)
    if perspective:
        camera_in = ((boxes[:, 0::2] <= pos) & (pos <= boxes[:, 1::2])).all(axis=1)
        wholly_out |= farthest < 0.0  # behind the camera
        # Nothing inside a perspective view volume has a negative depth.
        nearest = np.maximum(nearest, 0.0)
    wholly_in &= ~camera_in
    wholly_out &= ~camera_in

    lo = float(nearest[wholly_in].min(initial=math.inf))
    hi = float(farthest[wholly_in].max(initial=-math.inf))
    model_lo = float(nearest[wholly_in & is_model].min(initial=math.inf))
    model_hi = float(farthest[wholly_in & is_model].max(initial=-math.inf))
    if camera_in.any():
        lo = min(lo, 0.0)
        if (camera_in & is_model).any():
            model_lo = min(model_lo, 0.0)

    for index in np.flatnonzero(~(wholly_in | wholly_out)):
        model = bool(is_model[index])
        # Clipping only narrows a box's corner depth range.
        if not (
            nearest[index] < lo
            or farthest[index] > hi
            or (model and (nearest[index] < model_lo or farthest[index] > model_hi))
        ):
            continue
        clipped = _clipped_bounds_depths(boxes[index].tolist(), pos, view_dir, side_planes)
        if clipped is None:
            continue
        lo = min(lo, clipped[0])
        hi = max(hi, clipped[1])
        if model:
            model_lo = min(model_lo, clipped[0])
            model_hi = max(model_hi, clipped[1])
    return lo, hi, model_lo, model_hi


def reset_clipping_range(renderer: vtk.vtkRenderer) -> None:
    """Set near/far from the visible geometry inside the view volume.

    The bounds of every visible actor are intersected with the camera's side
    planes (see :func:`_visible_depths`) and the resulting depth range is
    padded by a small margin, which keeps depth precision high.

    The near plane never drops below a floor. While the in-view model is in
    front of the camera the floor is ``MODEL_NEAR_FLOOR_RATIO * far`` (1% of
    far), lowered to just short of the nearest model depth when that is closer.
    Datum geometry nearer to the camera than 1% of far may therefore be
    clipped, which keeps hidden edges from showing through; the model is never
    clipped as long as the camera is outside every model actor's bounds. The
    price: with model bounds closer than about ``NEAR_FLOOR_RATIO * far`` the
    near plane follows them and depth precision degrades, so hidden geometry
    can show through. With the camera inside such bounds (or no model in view)
    there is no positive model depth to protect and the floor is
    ``NEAR_FLOOR_RATIO * far``, VTK's own tolerance; only surfaces closer than
    that are lost.

    Falls back to VTK's ``ResetCameraClippingRange()`` when nothing visible is
    in front of the camera.
    """
    camera = renderer.GetActiveCamera()
    pos, _, view_dir, right, up, aspect, tan_half = _camera_frame(camera, renderer)
    perspective = not camera.GetParallelProjection()
    if perspective:
        side_planes = _frustum_side_planes(pos, view_dir, right, up, tan_half, aspect)
    else:
        side_planes = _parallel_side_planes(right, up, camera.GetParallelScale(), aspect)

    lo, hi, model_lo, model_hi = _visible_depths(renderer, pos, view_dir, side_planes, perspective)
    if not math.isfinite(lo) or not math.isfinite(hi) or hi <= 0.0:
        renderer.ResetCameraClippingRange()
        return

    margin = CLIP_SPAN_MARGIN_RATIO * (hi - lo) + CLIP_FAR_MARGIN_RATIO * hi
    far = hi + margin
    # The datum may reach much farther than the model; it must not raise the
    # floor that applies with the camera inside the model bounds.
    near_floor = NEAR_FLOOR_RATIO * (model_hi if model_hi > 0.0 else far)
    if 0.0 < model_lo < math.inf:
        near_floor = min(MODEL_NEAR_FLOOR_RATIO * far, model_lo * (1.0 - NEAR_MODEL_HEADROOM))
    camera.SetClippingRange(max(lo - margin, near_floor), far)


class CadInteractorStyle(vtk.vtkInteractorStyleUser):
    """SolidWorks-like mouse bindings.

    - Middle drag: orbit; Ctrl+middle drag: pan; Shift+middle drag: zoom
      (drag up = zoom in, anchored at the press position).
    - Wheel: zoom about the cursor, ``WHEEL_ZOOM_STEP`` per notch.
    - Left/right buttons do nothing by default, but the optional callbacks
      ``on_left_click``/``on_right_click`` are invoked as ``f(x, y)`` (pixel
      coordinates, ``y`` counted from the top) when the button is pressed
      and released without a drag.

    Any camera change is followed by ``reset_clipping_range`` so the scene
    stays visible after zooming, then a render.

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
        #: Right-button drags (滑鼠手勢): ``f(dx, dy, final)`` with the drag so far in pixels (y grows downwards); ``final`` is
        #: True on release. While a drag is going on no right click is reported.
        self.on_right_drag: Callable[[float, float, bool], None] | None = None
        #: ``f(x, y)`` (y from the top) on the second press of a double click with the left button.
        self.on_double_click: Callable[[float, float], None] | None = None
        #: ``f(x, y)`` (y from the top) while the mouse moves with no camera drag.
        self.on_hover: Callable[[float, float], None] | None = None
        #: ``f()`` when the user starts to use the camera with the mouse (cancels a view animation).
        self.on_camera_input: Callable[[], None] | None = None
        #: Left-button drags (assembly: move a component). ``on_left_drag_begin(x, y)`` gets the press
        #: position (y from the top) once the mouse has moved past the click threshold and returns
        #: True to take the drag; then ``on_left_drag(x, y)`` follows every move and ``on_left_drag_end()``
        #: ends it (no click is reported). Without a begin hook a left drag does nothing, as before.
        self.on_left_drag_begin: Callable[[float, float], bool] | None = None
        self.on_left_drag: Callable[[float, float], None] | None = None
        self.on_left_drag_end: Callable[[], None] | None = None
        self._left_drag_state: str | None = None  # None | "declined" | "active"
        #: Right-button drags (assembly: turn a component / orbit). ``on_right_drag_begin(x, y)`` gets the press
        #: position (y from the top) once the mouse has moved past the click threshold and returns True to take the
        #: drag (then ``on_right_drag_move(x, y)`` / ``on_right_drag_end()`` follow), "orbit" to orbit the view
        #: with the right button, or False to fall back to ``on_right_drag`` (mouse gestures).
        self.on_right_drag_begin: Callable[[float, float], bool | str] | None = None
        self.on_right_drag_move: Callable[[float, float], None] | None = None
        self.on_right_drag_end: Callable[[], None] | None = None
        self._right_drag_state: str | None = None  # None | "declined" | "active" | "orbit"
        self._drag_mode: str | None = None
        self._last_pos: tuple[int, int] | None = None
        # Press positions are tracked per button so mixed presses (e.g.
        # pressing left while holding middle) do not clear each other.
        self._press_pos: dict[str, tuple[int, int]] = {}
        self._interactor: vtk.vtkRenderWindowInteractor | None = None
        self._renderer: vtk.vtkRenderer | None = None
        # Set by any real user camera manipulation (drag orbit/pan/zoom,
        # wheel); reset to False when the app moves the camera
        # programmatically, so resize-time refits do not fight the user.
        self.user_manipulated: bool = False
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
        # Swallow VTK's builtin char commands ('r' ResetCamera, 'w' wireframe,
        # 'e'/'q' exit...). The app owns keys via Qt shortcuts; nothing here
        # should move the camera or quit. VTK runs its C++ OnChar only while
        # the style has no CharEvent observer of its own (overriding OnChar in
        # Python has no effect), so an empty observer disables the commands.
        self.AddObserver("CharEvent", lambda obj, event: None)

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
            reset_clipping_range(self._renderer)
        self.render()

    def _on_configure(self, obj: vtk.vtkObject, event: str) -> None:
        self._right_drag_state = None
        self._drag_mode = None
        self._last_pos = None
        self._press_pos.clear()

    def _camera_input(self) -> None:
        if self.on_camera_input is not None:
            self.on_camera_input()

    def _on_middle_press(self, obj: vtk.vtkObject, event: str) -> None:
        self._camera_input()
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

    def control_down(self) -> bool:
        """True while Ctrl is held (for click callbacks)."""
        return bool(self._interactor is not None and self._interactor.GetControlKey())

    def shift_down(self) -> bool:
        """True while Shift is held (assembly: Shift-drag turns a component instead of moving it)."""
        return bool(self._interactor is not None and self._interactor.GetShiftKey())

    def alt_down(self) -> bool:
        """True while Alt is held (SmartMates: Alt-drag in the assembly)."""
        return bool(self._interactor is not None and self._interactor.GetAltKey())

    def _left_drag_move(self) -> bool:
        """Handle a mouse move while the left button is down; True when a custom drag consumed it."""
        press = self._press_pos.get("left")
        if self.on_left_drag_begin is None or press is None or self._interactor is None:
            return False
        if self._left_drag_state == "declined":
            return False
        x, _ = self._interactor.GetEventPosition()
        y_top = _event_y_top(self._interactor)
        if self._left_drag_state is None:
            current = tuple(self._interactor.GetEventPosition())
            if math.dist(current, press) <= self.DRAG_THRESHOLD_PX:
                return True
            height = self._interactor.GetRenderWindow().GetSize()[1]
            if self.on_left_drag_begin(press[0], height - 1 - press[1]):
                self._left_drag_state = "active"
            else:
                self._left_drag_state = "declined"
                return False
        if self.on_left_drag is not None:
            self.on_left_drag(x, y_top)
        return True

    def _right_drag_step(self) -> bool:
        """Handle a mouse move while the right button is down; True when a right drag (custom or orbit) consumed it."""
        press = self._press_pos.get("right")
        if self.on_right_drag_begin is None or press is None or self._interactor is None:
            return False
        if self._right_drag_state == "declined":
            return False
        current = tuple(self._interactor.GetEventPosition())
        if self._right_drag_state is None:
            if math.dist(current, press) <= self.DRAG_THRESHOLD_PX:
                return True
            height = self._interactor.GetRenderWindow().GetSize()[1]
            taken = self.on_right_drag_begin(press[0], height - 1 - press[1])
            if taken == "orbit":
                self._right_drag_state = "orbit"
                self._last_pos = press
                self._camera_input()
            elif taken:
                self._right_drag_state = "active"
            else:
                self._right_drag_state = "declined"
                return False
        if self._right_drag_state == "active":
            if self.on_right_drag_move is not None:
                self.on_right_drag_move(current[0], _event_y_top(self._interactor))
            return True
        if self._renderer is not None and self._last_pos is not None:
            dx, dy = current[0] - self._last_pos[0], current[1] - self._last_pos[1]
            self._last_pos = current
            if dx or dy:
                self.user_manipulated = True
                orbit(self._camera(), dx, dy)
                self._apply_camera_change()
        return True

    def _on_mouse_move(self, obj: vtk.vtkObject, event: str) -> None:
        if self._drag_mode is None:
            if self._left_drag_move():
                return
            if self._right_drag_step():
                return
            if self.on_right_drag is not None and "right" in self._press_pos and self._interactor is not None:
                press = self._press_pos["right"]
                x, y = self._interactor.GetEventPosition()
                self.on_right_drag(x - press[0], press[1] - y, False)  # VTK's y grows upwards
                return
            if self.on_hover is not None and self._interactor is not None and not self._press_pos:
                self.on_hover(self._interactor.GetEventPosition()[0], _event_y_top(self._interactor))
            return
        if self._renderer is None:
            return
        ex, ey = self._interactor.GetEventPosition()  # type: ignore[union-attr]
        dx = ex - self._last_pos[0]
        dy = ey - self._last_pos[1]
        self._last_pos = (ex, ey)
        if dx or dy:
            self.user_manipulated = True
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
        self._camera_input()
        ex, ey_bottom = self._interactor.GetEventPosition()  # type: ignore[union-attr]
        factor = 1.0 / WHEEL_ZOOM_STEP if backward else WHEEL_ZOOM_STEP
        zoom_at(self._camera(), self._renderer, ex, ey_bottom, factor)
        self.user_manipulated = True
        self._apply_camera_change()

    def _on_wheel_forward(self, obj: vtk.vtkObject, event: str) -> None:
        self._wheel(False)

    def _on_wheel_backward(self, obj: vtk.vtkObject, event: str) -> None:
        self._wheel(True)

    def _on_left_press(self, obj: vtk.vtkObject, event: str) -> None:
        self._left_drag_state = None
        self._press_pos["left"] = tuple(self._interactor.GetEventPosition())  # type: ignore[union-attr]
        if self.on_double_click is not None and self._interactor.GetRepeatCount() > 0:  # type: ignore[union-attr]
            x, _ = self._interactor.GetEventPosition()  # type: ignore[union-attr]
            self.on_double_click(x, _event_y_top(self._interactor))  # type: ignore[arg-type]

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
        state, self._left_drag_state = self._left_drag_state, None
        if state == "active":
            self._press_pos.pop("left", None)
            if self.on_left_drag_end is not None:
                self.on_left_drag_end()
            return
        self._dispatch_release("on_left_click", "left")

    def _on_right_press(self, obj: vtk.vtkObject, event: str) -> None:
        self._right_drag_state = None
        self._press_pos["right"] = tuple(self._interactor.GetEventPosition())  # type: ignore[union-attr]

    def _on_right_release(self, obj: vtk.vtkObject, event: str) -> None:
        state, self._right_drag_state = self._right_drag_state, None
        if state in ("active", "orbit"):
            self._press_pos.pop("right", None)
            self._last_pos = None
            if state == "active" and self.on_right_drag_end is not None:
                self.on_right_drag_end()
            return
        press = self._press_pos.get("right")
        if self.on_right_drag is not None and press is not None and self._interactor is not None:
            x, y = self._interactor.GetEventPosition()
            if math.dist((x, y), press) > self.DRAG_THRESHOLD_PX:
                self._press_pos.pop("right", None)
                self.on_right_drag(x - press[0], press[1] - y, True)
                return
        self._dispatch_release("on_right_click", "right")
