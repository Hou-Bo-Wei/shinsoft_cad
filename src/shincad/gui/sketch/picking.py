"""Display pixel <-> sketch plane mapping (VTK camera math, no Qt)."""

from __future__ import annotations

import math

from shincad.gui import vtk_api as vtk

from shincad.sketch.plane import SketchPlane

Vec3 = tuple[float, float, float]


def ray_plane_intersection(
    origin: Vec3, direction: Vec3, plane_origin: Vec3, plane_normal: Vec3
) -> Vec3 | None:
    """Point where the ray hits the plane, or None when parallel / pointing away."""
    denom = sum(direction[i] * plane_normal[i] for i in range(3))
    if abs(denom) < 1e-12:
        return None
    t = sum((plane_origin[i] - origin[i]) * plane_normal[i] for i in range(3)) / denom
    if not math.isfinite(t):
        return None
    return (
        origin[0] + t * direction[0],
        origin[1] + t * direction[1],
        origin[2] + t * direction[2],
    )


class PlaneProjector:
    """Maps VTK display coordinates (origin bottom-left) to a sketch plane and back."""

    def __init__(self, renderer: vtk.vtkRenderer, plane: SketchPlane) -> None:
        self.renderer = renderer
        self.plane = plane

    def _world(self, x: float, y: float, z: float) -> Vec3:
        self.renderer.SetDisplayPoint(x, y, z)
        self.renderer.DisplayToWorld()
        wx, wy, wz, ww = self.renderer.GetWorldPoint()
        if ww == 0.0:
            return (wx, wy, wz)
        return (wx / ww, wy / ww, wz / ww)

    def ray(self, x: float, y: float) -> tuple[Vec3, Vec3]:
        near = self._world(x, y, 0.0)
        far = self._world(x, y, 1.0)
        direction = (far[0] - near[0], far[1] - near[1], far[2] - near[2])
        length = math.sqrt(sum(c * c for c in direction))
        if length == 0.0:
            return near, direction
        return near, (direction[0] / length, direction[1] / length, direction[2] / length)

    def to_plane(self, x: float, y: float) -> tuple[float, float] | None:
        origin, direction = self.ray(x, y)
        hit = ray_plane_intersection(origin, direction, self.plane.origin, self.plane.normal)
        if hit is None:
            return None
        return self.plane.to_2d(hit)

    def to_display(self, u: float, v: float) -> tuple[float, float]:
        wx, wy, wz = self.plane.to_3d(u, v)
        self.renderer.SetWorldPoint(wx, wy, wz, 1.0)
        self.renderer.WorldToDisplay()
        dx, dy, _ = self.renderer.GetDisplayPoint()
        return (dx, dy)

    def mm_per_pixel(self) -> float:
        """Plane millimetres per display pixel near the middle of the view."""
        width, height = self.renderer.GetSize()
        cx, cy = width / 2.0, height / 2.0
        a = self.to_plane(cx, cy)
        b = self.to_plane(cx + 1.0, cy)
        if a is None or b is None:
            return 1.0
        return max(math.hypot(b[0] - a[0], b[1] - a[1]), 1e-9)
