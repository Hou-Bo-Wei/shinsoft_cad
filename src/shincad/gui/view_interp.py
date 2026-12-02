"""Camera-state interpolation for animated view changes (no Qt, no VTK).

The orientation is interpolated as a quaternion (slerp along the shortest arc, so
there are no gimbal flips and a 180 degree turn is well defined), the focal point
and the distance to it linearly, the parallel scale geometrically. Changing
between perspective and parallel projection is a "dolly": the animation runs in
perspective with the distance that shows the same height as the parallel scale,
and switches projection at the end.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

Vec = tuple[float, float, float]
DEFAULT_VIEW_ANGLE = 30.0
_MIN_DISTANCE = 1e-9
_DEGENERATE_DOT = 0.9995


@dataclass(frozen=True)
class ViewState:
    """Everything that makes up the camera: pose, projection kind and zoom."""

    position: Vec
    focal: Vec
    up: Vec
    parallel: bool = False
    scale: float = 1.0
    view_angle: float = DEFAULT_VIEW_ANGLE

    @property
    def distance(self) -> float:
        return max(_MIN_DISTANCE, math.dist(self.position, self.focal))

    @property
    def direction(self) -> Vec:
        """Unit vector from the camera towards the focal point."""
        d = np.subtract(self.focal, self.position)
        return _vec(d / max(np.linalg.norm(d), _MIN_DISTANCE))


def _vec(a) -> Vec:  # type: ignore[no-untyped-def]
    return (float(a[0]), float(a[1]), float(a[2]))


def read_camera(camera) -> ViewState:  # type: ignore[no-untyped-def]
    """State of a ``vtkCamera`` (duck-typed: only getters are used)."""
    return ViewState(
        position=tuple(camera.GetPosition()),
        focal=tuple(camera.GetFocalPoint()),
        up=tuple(camera.GetViewUp()),
        parallel=bool(camera.GetParallelProjection()),
        scale=float(camera.GetParallelScale()),
        view_angle=float(camera.GetViewAngle()),
    )


def write_camera(camera, state: ViewState) -> None:  # type: ignore[no-untyped-def]
    camera.SetParallelProjection(state.parallel)
    camera.SetPosition(*state.position)
    camera.SetFocalPoint(*state.focal)
    camera.SetViewUp(*state.up)
    camera.SetParallelScale(state.scale)
    camera.SetViewAngle(state.view_angle)
    camera.OrthogonalizeViewUp()


def same_state(a: ViewState, b: ViewState, tol: float = 1e-6) -> bool:
    flat = lambda s: np.array([*s.position, *s.focal, *s.up, s.scale, s.view_angle])  # noqa: E731
    return a.parallel == b.parallel and bool(np.allclose(flat(a), flat(b), rtol=tol, atol=tol))


def ease_in_out(t: float) -> float:
    """Smooth start and stop (cubic smoothstep); 0 -> 0, 1 -> 1, monotonic."""
    t = min(1.0, max(0.0, t))
    return t * t * (3.0 - 2.0 * t)


# -- orientation ---------------------------------------------------------------------------------


def frame_matrix(direction: Vec, up: Vec) -> np.ndarray:
    """Rotation matrix with columns (right, up, -direction) of a camera looking along ``direction``."""
    d = np.asarray(direction, dtype=float)
    d = d / max(np.linalg.norm(d), _MIN_DISTANCE)
    u = np.asarray(up, dtype=float)
    right = np.cross(d, u)
    if np.linalg.norm(right) < 1e-9:  # view-up parallel to the view direction: any perpendicular will do
        right = np.cross(d, (0.0, 0.0, 1.0) if abs(d[2]) < 0.9 else (0.0, 1.0, 0.0))
    right = right / np.linalg.norm(right)
    true_up = np.cross(right, d)
    return np.column_stack([right, true_up, -d])


def matrix_to_quat(m: np.ndarray) -> np.ndarray:
    """Unit quaternion (w, x, y, z) of a rotation matrix."""
    trace = m[0, 0] + m[1, 1] + m[2, 2]
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        q = np.array([0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s])
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        q = np.array([(m[2, 1] - m[1, 2]) / s, 0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s])
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        q = np.array([(m[0, 2] - m[2, 0]) / s, (m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s])
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        q = np.array([(m[1, 0] - m[0, 1]) / s, (m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s])
    return q / np.linalg.norm(q)


def quat_to_matrix(q: np.ndarray) -> np.ndarray:
    w, x, y, z = q / np.linalg.norm(q)
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def slerp(q0: np.ndarray, q1: np.ndarray, t: float) -> np.ndarray:
    """Spherical interpolation along the shortest arc; always a unit quaternion."""
    dot = float(np.dot(q0, q1))
    if dot < 0.0:  # q and -q are the same rotation: take the short way round
        q1 = -q1
        dot = -dot
    if dot > _DEGENERATE_DOT:  # nearly equal: normalised lerp avoids dividing by ~0
        q = q0 + t * (q1 - q0)
        return q / np.linalg.norm(q)
    theta = math.acos(min(1.0, dot))
    sin_theta = math.sin(theta)
    q = (math.sin((1.0 - t) * theta) * q0 + math.sin(t * theta) * q1) / sin_theta
    return q / np.linalg.norm(q)


def view_quaternion(state: ViewState) -> np.ndarray:
    return matrix_to_quat(frame_matrix(state.direction, state.up))


# -- the interpolation -------------------------------------------------------------------------


def _perspective_equivalent(state: ViewState) -> ViewState:
    """The perspective camera that shows the same height at the focal plane as a parallel one."""
    if not state.parallel:
        return state
    distance = state.scale / math.tan(math.radians(state.view_angle) / 2.0)
    d = np.asarray(state.direction)
    position = _vec(np.asarray(state.focal) - d * distance)
    return replace(state, position=position, parallel=False)


def interpolate(a: ViewState, b: ViewState, t: float) -> ViewState:
    """State at fraction ``t`` (already eased) between ``a`` and ``b``; t<=0 gives ``a``, t>=1 gives ``b``."""
    if t <= 0.0:
        return a
    if t >= 1.0:
        return b
    mixed = a.parallel != b.parallel
    if mixed:
        a_eff, b_eff = _perspective_equivalent(a), _perspective_equivalent(b)
    else:
        a_eff, b_eff = a, b
    q = slerp(view_quaternion(a_eff), view_quaternion(b_eff), t)
    matrix = quat_to_matrix(q)
    direction = -matrix[:, 2]
    up = matrix[:, 1]
    focal = np.asarray(a_eff.focal) * (1.0 - t) + np.asarray(b_eff.focal) * t
    distance = a_eff.distance * (1.0 - t) + b_eff.distance * t
    position = focal - direction * distance
    if a.scale > 0.0 and b.scale > 0.0:
        scale = a.scale * (b.scale / a.scale) ** t
    else:
        scale = a.scale * (1.0 - t) + b.scale * t
    angle = a.view_angle * (1.0 - t) + b.view_angle * t
    return ViewState(_vec(position), _vec(focal), _vec(up), False if mixed else a.parallel, scale, angle)
