"""Projection of model edges onto a sketch plane (the source of 「轉換圖元」).

Straight edges become lines, circles and circular arcs whose axis is perpendicular to the
plane stay circles and arcs; every other edge (ellipses, splines, tilted circles) is
approximated by a chain of short lines.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery

from shincad.kernel.errors import KernelError

Vec2 = tuple[float, float]
#: ("line", a, b) | ("circle", centre, r) | ("arc", centre, start, end) with a counterclockwise arc.
Curve2D = tuple

#: Number of line pieces used for an edge that is not a line or a circle.
APPROX_SEGMENTS = 24
_LEN_TOL = 1e-7


@dataclass(frozen=True)
class ModelEdge:
    """One model edge projected onto a plane."""

    index: int
    curves: tuple[Curve2D, ...]
    polyline: tuple[Vec2, ...]
    faces: tuple[int, ...]


def _dot(a, b) -> float:  # type: ignore[no-untyped-def]
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def project_edge(edge: cadquery.Edge, plane) -> list[Curve2D]:  # type: ignore[no-untyped-def]
    """The 2D curves of ``edge`` projected onto ``plane`` (a :class:`SketchPlane`); [] when it projects to a point."""
    s3, e3 = edge.startPoint(), edge.endPoint()
    start = plane.to_2d((s3.x, s3.y, s3.z))
    end = plane.to_2d((e3.x, e3.y, e3.z))
    kind = edge.geomType()
    if kind == "LINE":
        return [("line", start, end)] if math.dist(start, end) > _LEN_TOL else []
    if kind == "CIRCLE":
        try:
            axis = edge.normal()
            axis_dir = (axis.x, axis.y, axis.z)
        except Exception:  # noqa: BLE001  (OCC raises for degenerate circles)
            axis_dir = None
        if axis_dir is not None and abs(abs(_dot(axis_dir, plane.normal)) - 1.0) < 1e-9:
            c3 = edge.arcCenter()
            centre = plane.to_2d((c3.x, c3.y, c3.z))
            radius = float(edge.radius())
            if math.dist(start, end) <= _LEN_TOL:
                return [("circle", centre, radius)]
            m3 = edge.positionAt(0.5)
            mid = plane.to_2d((m3.x, m3.y, m3.z))
            cross = (start[0] - centre[0]) * (mid[1] - centre[1]) - (start[1] - centre[1]) * (mid[0] - centre[0])
            return [("arc", centre, start, end) if cross > 0.0 else ("arc", centre, end, start)]
    points = []
    for k in range(APPROX_SEGMENTS + 1):
        p3 = edge.positionAt(k / APPROX_SEGMENTS)
        points.append(plane.to_2d((p3.x, p3.y, p3.z)))
    return [("line", a, b) for a, b in zip(points, points[1:]) if math.dist(a, b) > _LEN_TOL]


def polyline_of(curves: list[Curve2D]) -> tuple[Vec2, ...]:
    pts: list[Vec2] = []
    for item in curves:
        if item[0] == "line":
            pts.extend([item[1], item[2]])
        elif item[0] == "circle":
            c, r = item[1], item[2]
            pts.extend((c[0] + r * math.cos(t * math.pi / 18), c[1] + r * math.sin(t * math.pi / 18)) for t in range(37))
        else:
            c, s, e = item[1], item[2], item[3]
            a0 = math.atan2(s[1] - c[1], s[0] - c[0])
            sweep = (math.atan2(e[1] - c[1], e[0] - c[0]) - a0) % (2 * math.pi)
            r = math.dist(c, s)
            pts.extend((c[0] + r * math.cos(a0 + sweep * k / 24), c[1] + r * math.sin(a0 + sweep * k / 24)) for k in range(25))
    return tuple(pts)


def project_shape_edges(shape: cadquery.Shape, plane) -> list[ModelEdge]:  # type: ignore[no-untyped-def]
    """Every edge of ``shape`` projected onto ``plane`` (edges that project to a point are left out)."""
    from shincad.kernel.topology import list_edges

    if shape is None:
        return []
    try:
        infos = list_edges(shape)
        edges = shape.Edges()
    except KernelError:
        return []
    out: list[ModelEdge] = []
    for info, edge in zip(infos, edges):
        curves = project_edge(edge, plane)
        if curves:
            out.append(ModelEdge(info.index, tuple(curves), polyline_of(curves), info.face_indices))
    return out
