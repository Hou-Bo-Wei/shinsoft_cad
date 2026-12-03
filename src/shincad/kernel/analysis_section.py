"""剖面視角 plane math: a section plane from a reference plane, an offset and two rotations (no Qt, no VTK).

A section plane is the point ``origin`` and the unit ``normal``. The material on the *normal side*
(``normal . (x - origin) > 0``) is cut away, so a plane with normal +X at x=0 shows the half with x <= 0.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

Vec3 = tuple[float, float, float]

#: The standard planes as (origin, x_dir, y_dir); the normal is x_dir x y_dir (top +Z, front -Y, right +X).
STANDARD_FRAMES: dict[str, tuple[Vec3, Vec3, Vec3]] = {
    "front": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "top": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "right": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
}
#: zh-TW names of the standard planes (SolidWorks: 前視基準面, 上視基準面, 右視基準面).
STANDARD_NAMES: dict[str, str] = {"front": "前視基準面", "top": "上視基準面", "right": "右視基準面"}
MAX_SECTION_PLANES = 3


@dataclass(frozen=True)
class SectionPlane:
    """A section plane given by its reference frame plus offset, rotation and flip (``origin``/``normal`` are derived)."""

    origin: Vec3
    x_dir: Vec3
    y_dir: Vec3
    offset: float = 0.0
    rotation_x: float = 0.0  # degrees, about the frame's x axis
    rotation_y: float = 0.0  # degrees, about the frame's y axis
    flip: bool = False
    name: str = ""

    @staticmethod
    def standard(name: str, **kwargs) -> "SectionPlane":  # type: ignore[no-untyped-def]
        if name not in STANDARD_FRAMES:
            raise KeyError(f"unknown standard plane: {name!r}")
        origin, x_dir, y_dir = STANDARD_FRAMES[name]
        return SectionPlane(origin, x_dir, y_dir, name=name, **kwargs)

    def base_normal(self) -> np.ndarray:
        return _unit(np.cross(self.x_dir, self.y_dir))

    def normal(self) -> Vec3:
        """Unit normal after the rotations (about the frame's x, then its y axis) and the flip."""
        x, y, n = _unit(np.asarray(self.x_dir)), _unit(np.asarray(self.y_dir)), self.base_normal()
        n = _rotate(n, x, self.rotation_x)
        y_rot = _rotate(y, x, self.rotation_x)
        n = _rotate(n, y_rot, self.rotation_y)
        if self.flip:
            n = -n
        return tuple(float(v) for v in _unit(n))  # type: ignore[return-value]

    def point(self) -> Vec3:
        """A point on the plane: the reference origin moved ``offset`` along the reference normal."""
        p = np.asarray(self.origin, dtype=float) + self.offset * self.base_normal()
        return tuple(float(v) for v in p)  # type: ignore[return-value]

    def signed_distance(self, point: Vec3) -> float:
        """Distance of ``point`` from the plane, positive on the side that is cut away."""
        return float(np.dot(np.asarray(point, dtype=float) - np.asarray(self.point()), self.normal()))


def _unit(v: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(v))
    return v / length if length > 1e-12 else v


def _rotate(vector: np.ndarray, axis: np.ndarray, degrees: float) -> np.ndarray:
    """Rodrigues rotation of ``vector`` about the unit ``axis``."""
    if abs(degrees) < 1e-12:
        return vector
    angle = math.radians(degrees)
    axis = _unit(axis)
    return (
        vector * math.cos(angle)
        + np.cross(axis, vector) * math.sin(angle)
        + axis * float(np.dot(axis, vector)) * (1.0 - math.cos(angle))
    )


def offset_range(planes_bounds: tuple[float, float, float, float, float, float], plane: SectionPlane) -> tuple[float, float]:
    """The ``offset`` values over which ``plane`` crosses the box ``planes_bounds`` (xmin, xmax, ymin, ymax, zmin, zmax)."""
    corners = np.array(
        [(x, y, z) for x in planes_bounds[0:2] for y in planes_bounds[2:4] for z in planes_bounds[4:6]], dtype=float
    )
    n = np.asarray(plane.normal())
    base = plane.base_normal()
    # moving the offset by d moves the plane point by d * base_normal, i.e. d * (base . n) along the plane normal
    scale = float(np.dot(base, n))
    projections = (corners - np.asarray(plane.origin)) @ n
    if abs(scale) < 1e-9:
        return (-1.0, 1.0)
    low, high = float(projections.min()) / scale, float(projections.max()) / scale
    return (min(low, high), max(low, high))
