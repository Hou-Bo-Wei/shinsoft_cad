"""OpenCASCADE edges and wires of a 3D sketch (sweep paths, weldment members)."""

from __future__ import annotations

import math

import cadquery

from shincad.sketch3d import geometry
from shincad.sketch3d.model import Sketch3D, Sketch3DError

__all__ = ["edge_of", "sketch3d_edges", "sketch3d_to_wire", "chain_wires"]

JOIN_TOL = geometry.JOIN_TOL


def edge_of(sketch: Sketch3D, entity_id: str) -> cadquery.Edge:
    """The OCC edge of one line, arc or spline of the sketch."""
    if entity_id in sketch.lines:
        line = sketch.lines[entity_id]
        return cadquery.Edge.makeLine(
            cadquery.Vector(*sketch.points[line.p1].xyz), cadquery.Vector(*sketch.points[line.p2].xyz)
        )
    if entity_id in sketch.arcs:
        arc = sketch.arcs[entity_id]
        a, m, b = (cadquery.Vector(*sketch.points[i].xyz) for i in (arc.start, arc.mid, arc.end))
        if geometry.arc_center_radius(a.toTuple(), m.toTuple(), b.toTuple()) is None:
            return cadquery.Edge.makeLine(a, b)
        return cadquery.Edge.makeThreePointArc(a, m, b)
    if entity_id in sketch.splines:
        spline = sketch.splines[entity_id]
        return geometry.spline_edge([sketch.points[i].xyz for i in spline.points], spline.closed)
    raise Sketch3DError(f"找不到曲線 {entity_id!r}")


def sketch3d_edges(sketch: Sketch3D, include_construction: bool = False) -> list[cadquery.Edge]:
    ids = [
        e for e in (*sketch.lines, *sketch.arcs, *sketch.splines)
        if include_construction or not _construction(sketch, e)
    ]
    return [edge_of(sketch, e) for e in ids]


def _construction(sketch: Sketch3D, entity_id: str) -> bool:
    for table in (sketch.lines, sketch.arcs, sketch.splines):
        if entity_id in table:
            return table[entity_id].construction
    return False


def sketch3d_to_wire(sketch: Sketch3D) -> cadquery.Wire:
    """One wire through all the non-construction curves; it must be one connected, non-branching chain."""
    curves = sketch.curves()
    if not curves:
        raise Sketch3DError("3D 草圖沒有線、圓弧或雲形線可當路徑")
    chains = geometry.chains_of(curves)
    if len(chains) > 1:
        raise Sketch3DError("3D 草圖的曲線沒有連成一條連續的線（有斷開或分岔）")
    ends: list[tuple[float, float, float]] = []
    for c in curves:
        ends += [c.start, c.end]
    for p in ends:
        if sum(1 for q in ends if math.dist(p, q) <= JOIN_TOL) > 2:
            raise Sketch3DError("3D 草圖的曲線在某個點分岔，無法當成一條路徑")
    edges = [edge_of(sketch, c.id) for c in curves]
    try:
        return cadquery.Wire.assembleEdges(edges)
    except Exception as exc:  # noqa: BLE001
        raise Sketch3DError(f"3D 草圖的曲線無法接成一條線：{exc}") from None


def chain_wires(sketch: Sketch3D) -> list[cadquery.Wire]:
    """One wire per connected chain."""
    wires = []
    for chain in sketch.chains():
        wires.append(cadquery.Wire.assembleEdges([edge_of(sketch, c.id) for c in chain]))
    return wires
