"""量測 between two items with an arc condition: minimum, centre to centre or maximum distance.

SolidWorks' Measure lets a circular edge or a round face count by its centre, by its nearest point or by its
farthest point. The centre of a cylinder or cone is its axis, that of a sphere or torus its centre point.
"""

from __future__ import annotations

import math

import cadquery
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepTools import BRepTools

from shincad.kernel.errors import KernelError
from shincad.kernel.mesh import discretize_edges, tessellate_faces

#: Arc conditions with their zh-TW names.
CONDITIONS: dict[str, str] = {
    "min": "最短距離",
    "center": "中心距離",
    "max": "最長距離",
}
#: Deflection (mm) of the sample points of the maximum distance.
SAMPLE_TOLERANCE = 0.01


def _vertex(point: tuple[float, float, float]) -> cadquery.Vertex:
    return cadquery.Vertex.makeVertex(*point)


def circle_center(shape: cadquery.Shape) -> tuple[float, float, float] | None:
    """Centre of a circular edge or a spherical / toroidal face (None for anything else)."""
    kind = shape.geomType()
    if isinstance(shape, cadquery.Edge) and kind == "CIRCLE":
        c = shape.arcCenter()
        return (c.x, c.y, c.z)
    if isinstance(shape, cadquery.Face) and kind in ("SPHERE", "TORUS"):
        surface = BRepAdaptor_Surface(shape.wrapped)
        loc = surface.Sphere().Location() if kind == "SPHERE" else surface.Torus().Location()
        return (loc.X(), loc.Y(), loc.Z())
    return None


def _axis_edge(face: cadquery.Face) -> cadquery.Edge | None:
    """The axis of a cylindrical or conical face, as a segment over the face's extent."""
    kind = face.geomType()
    if kind not in ("CYLINDER", "CONE"):
        return None
    surface = BRepAdaptor_Surface(face.wrapped)
    axis = surface.Cylinder().Axis() if kind == "CYLINDER" else surface.Cone().Axis()
    loc, direction = axis.Location(), axis.Direction()
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face.wrapped)
    if kind == "CYLINDER":
        lo, hi = vmin, vmax
    else:  # on a cone v runs along the generatrix; the axis position is v * cos(half angle)
        half = surface.Cone().SemiAngle()
        lo, hi = vmin * math.cos(half), vmax * math.cos(half)
    if not (math.isfinite(lo) and math.isfinite(hi)) or abs(hi - lo) < 1e-9:
        return None
    start = cadquery.Vector(loc.X() + lo * direction.X(), loc.Y() + lo * direction.Y(), loc.Z() + lo * direction.Z())
    end = cadquery.Vector(loc.X() + hi * direction.X(), loc.Y() + hi * direction.Y(), loc.Z() + hi * direction.Z())
    return cadquery.Edge.makeLine(start, end)


def centre_geometry(shape: cadquery.Shape) -> cadquery.Shape:
    """What counts as the item under 中心距離 (the item itself when it has no centre)."""
    point = circle_center(shape)
    if point is not None:
        return _vertex(point)
    if isinstance(shape, cadquery.Face):
        axis = _axis_edge(shape)
        if axis is not None:
            return axis
    return shape


def sample_points(shape: cadquery.Shape) -> np.ndarray:
    """Points on ``shape`` (vertex itself, discretised edge, face mesh with its boundary) for the maximum distance."""
    if isinstance(shape, cadquery.Vertex):
        return np.array([[shape.X, shape.Y, shape.Z]])
    if isinstance(shape, cadquery.Edge):
        return np.vstack([line.points for line in discretize_edges(shape, SAMPLE_TOLERANCE)])
    if isinstance(shape, cadquery.Face):
        meshes = [m.vertices for m in tessellate_faces(shape, SAMPLE_TOLERANCE, 0.05) if len(m.vertices)]
        edges = [line.points for line in discretize_edges(shape, SAMPLE_TOLERANCE)] if shape.Edges() else []
        return np.vstack([*meshes, *edges])
    raise KernelError("不支援的量測對象（請選面、邊或頂點）")


def _farthest(a: np.ndarray, b: np.ndarray, budget: int = 2_000_000) -> tuple[float, np.ndarray, np.ndarray]:
    best = (-1.0, a[0], b[0])
    chunk = max(1, budget // max(1, len(b)))
    for start in range(0, len(a), chunk):
        part = a[start : start + chunk]
        dist = np.linalg.norm(part[:, None, :] - b[None, :, :], axis=2)
        i, j = np.unravel_index(int(np.argmax(dist)), dist.shape)
        if dist[i, j] > best[0]:
            best = (float(dist[i, j]), part[i], b[j])
    return best


def _fmt_point(p) -> str:  # type: ignore[no-untyped-def]
    return f"X {p[0]:.3f}  Y {p[1]:.3f}  Z {p[2]:.3f} mm"


def pair_distance(
    a: cadquery.Shape, b: cadquery.Shape, condition: str = "min"
) -> tuple[float, tuple[float, float, float], tuple[float, float, float]]:
    """(distance, point on a, point on b) of two items under an arc ``condition``."""
    if condition not in CONDITIONS:
        raise KernelError(f"未知的量測條件：{condition}")
    if condition == "max":
        dist, p1, p2 = _farthest(sample_points(a), sample_points(b))
        return dist, tuple(float(x) for x in p1), tuple(float(x) for x in p2)  # type: ignore[return-value]
    ra, rb = (centre_geometry(a), centre_geometry(b)) if condition == "center" else (a, b)
    extrema = BRepExtrema_DistShapeShape(ra.wrapped, rb.wrapped)
    if not extrema.IsDone() or extrema.NbSolution() < 1:
        raise KernelError("無法計算兩個項目之間的距離")
    q1, q2 = extrema.PointOnShape1(1), extrema.PointOnShape2(1)
    return float(extrema.Value()), (q1.X(), q1.Y(), q1.Z()), (q2.X(), q2.Y(), q2.Z())


def distance_lines(
    a: cadquery.Shape, b: cadquery.Shape, condition: str = "min"
) -> list[tuple[str, str]]:
    """Result lines of a two-item measurement: distance, projected dX dY dZ, the two end points."""
    distance, p1, p2 = pair_distance(a, b, condition)
    return [
        (CONDITIONS[condition], f"{distance:.3f} mm"),
        ("ΔX", f"{abs(p2[0] - p1[0]):.3f} mm"),
        ("ΔY", f"{abs(p2[1] - p1[1]):.3f} mm"),
        ("ΔZ", f"{abs(p2[2] - p1[2]):.3f} mm"),
        ("點 1", _fmt_point(p1)),
        ("點 2", _fmt_point(p2)),
    ]
