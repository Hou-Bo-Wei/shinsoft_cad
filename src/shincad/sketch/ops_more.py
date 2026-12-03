"""More sketch operations (Wave AI): equation curves, intersection curves, splitting entities and slot variants.

Like :mod:`shincad.sketch.ops` every function mutates the sketch it is given and raises :class:`SketchError` with a
Chinese message when it does not apply; the editor runs them inside a workspace transaction.
"""

from __future__ import annotations

import math
from typing import Any

from shincad.sketch import curves as cv
from shincad.sketch import equation, ops
from shincad.sketch.curves import LEN_TOL, Vec2
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Arc, Circle, Ellipse, Line, Point, Sketch, Spline

__all__ = [
    "add_arc_slot",
    "add_center_arc_slot",
    "add_center_slot",
    "add_equation_curve",
    "add_intersection_curves",
    "replace_equation_curve",
    "split_entity",
]

TWO_PI = 2.0 * math.pi


# -- equation curves ---------------------------------------------------------------------------------------


def add_equation_curve(sketch: Sketch, spec: dict[str, Any]) -> str:
    """Add the curve of ``spec`` (see :mod:`shincad.sketch.equation`) as a linked spline; returns its id."""
    source = equation.make_source(spec)
    points, closed = equation.curve_points(source)
    return sketch.add_external(("spline", tuple(points), closed), source, convert=True)


def replace_equation_curve(sketch: Sketch, entity_id: str, spec: dict[str, Any]) -> str:
    """Give an equation curve a new equation (the old spline is deleted, so are its dimensions); returns the new id."""
    source = sketch.external_source(entity_id)
    if source is None or source.get("type") != "equation":
        raise SketchError("選取的圖元不是方程式曲線")
    new_source = equation.make_source(spec)
    points, closed = equation.curve_points(new_source)
    sketch.remove_entity(entity_id)
    return sketch.add_external(("spline", tuple(points), closed), new_source, convert=True)


# -- intersection curves ---------------------------------------------------------------------------------------


def add_intersection_curves(sketch: Sketch, shape: Any, face_spec: object | None = None) -> list[str]:
    """交叉曲線: where the sketch plane cuts ``shape`` (or only its face ``face_spec``), as linked entities."""
    from shincad.sketch.external import ExternalReferenceError
    from shincad.sketch.intersect import section_items

    try:
        items = section_items(shape, sketch.plane, face_spec)
    except ExternalReferenceError as exc:
        raise SketchError(str(exc)) from None
    created = ops.add_linked_curves(sketch, items)
    if not created:
        raise SketchError("這些交叉曲線已經在草圖裡了")
    return created


# -- splitting ---------------------------------------------------------------------------------------------------


def _drop_dimensions(sketch: Sketch, entity_id: str) -> None:
    """After a split a dimension on the whole entity would measure a half only: remove those."""
    for c in list(sketch.constraints):
        if entity_id in c.refs and (c.value is not None or c.type == "equal"):
            sketch.remove_constraint(c.id)


def _retarget_tangents(sketch: Sketch, old_id: str, halves: list[str]) -> None:
    for c in list(sketch.constraints):
        if c.type != "tangent" or old_id not in c.refs:
            continue
        sketch.remove_constraint(c.id)
        other = c.refs[1] if c.refs[0] == old_id else c.refs[0]
        for half in halves:
            if ops._try_add(sketch, "tangent", [half, other]) is not None:
                break


def split_entity(sketch: Sketch, entity_id: str, pos: Vec2) -> list[str]:
    """分割圖元: cut a line, arc, circle or spline at the point of it nearest to ``pos``.

    A line or an arc becomes two pieces that share a new point; a spline is cut at the through-point nearest to
    ``pos``. A whole circle cannot be split (use trim). Returns the ids of the pieces.
    """
    entity = sketch.get(entity_id)
    if isinstance(entity, Point):
        raise SketchError("點不能分割")
    if isinstance(entity, Ellipse):
        raise SketchError("橢圓不能分割（可先用修剪圖元切開）")
    if isinstance(entity, Spline):
        return _split_spline(sketch, entity, pos)
    curve = ops.curve_of(sketch, entity_id)
    assert curve is not None
    if isinstance(entity, Circle):
        # two arcs of one circle share centre and end points, which the solver counts as a redundant pair
        raise SketchError("整個圓不能分割（兩段圓弧會互相多餘）；請用修剪圖元切出圓弧")
    assert isinstance(entity, (Line, Arc))
    t = cv.closest_param(curve, pos)
    span = cv.param_span(curve)
    tol = cv.param_tolerance(curve) * 10.0
    if t <= tol or t >= span - tol:
        raise SketchError("分割位置太靠近端點，請點在線上或弧上的中間位置")
    where = cv.point_at(curve, t)
    existing = ops.point_near(sketch, where)
    new_point = existing if existing is not None else sketch.add_point(*where)
    if existing is not None and existing in sketch.point_ids_of(entity_id):
        raise SketchError("分割位置太靠近端點，請點在線上或弧上的中間位置")
    if isinstance(entity, Line):
        last = entity.p2
        sketch.replace_entity(Line(entity.id, entity.p1, new_point, entity.construction))
        second = sketch.add_line(new_point, last, entity.construction)
    else:
        last = entity.end
        sketch.replace_entity(Arc(entity.id, entity.center, entity.start, new_point, entity.construction))
        second = sketch.add_arc(entity.center, new_point, last, entity.construction)
    ops._carry_constraints(sketch, entity.id, curve, [(0.0, t, entity.id), (t, span, second)])
    _drop_dimensions(sketch, entity.id)
    _retarget_tangents(sketch, entity.id, [entity.id, second])
    ops._drop_self_point_on(sketch)
    return [entity.id, second]


def _split_spline(sketch: Sketch, spline: Spline, pos: Vec2) -> list[str]:
    pts = [ops.xy(sketch, p) for p in spline.points]
    index = min(range(len(pts)), key=lambda i: cv.dist(pts[i], pos))
    if spline.closed:
        # open the loop at that point: the spline now runs from it all the way around back to it
        raise SketchError("封閉的雲形線請先在別處開啟（取消「封閉」）再分割")
    if index in (0, len(pts) - 1):
        raise SketchError("雲形線只能在中間的通過點分割（把游標移到端點以外的通過點上）")
    keep = spline.points[: index + 1]
    rest = spline.points[index:]
    tangents = list(spline.tangents) if spline.tangents else [""] * len(spline.points)
    first_tan, second_tan = tuple(tangents[: index + 1]), tuple(tangents[index:])
    # the shared point keeps its tangent handle on the first piece only; the second piece needs its own point
    sketch.replace_entity(Spline(spline.id, tuple(keep), False, first_tan if any(first_tan) else (), spline.construction))
    second = sketch.add_spline(list(rest), False, [t if i else "" for i, t in enumerate(second_tan)] if any(second_tan[1:]) else None, spline.construction)
    return [spline.id, second]


# -- slot variants ---------------------------------------------------------------------------------------


def add_center_slot(
    sketch: Sketch, center: Vec2, end: Vec2, width: float, *, center_id: str | None = None
) -> dict:
    """中心點直槽口: the middle of the slot and the centre of one end cap (the other end mirrors it), then the width."""
    other = (2.0 * center[0] - end[0], 2.0 * center[1] - end[1])
    result = ops.add_slot(sketch, other, end, width)
    pc = center_id or sketch.add_point(*center)
    ops._try_add(sketch, "midpoint", [pc, result["construction"]])
    result["center"] = pc
    return result


def _arc_slot(
    sketch: Sketch, o: Vec2, radius: float, a0: float, sweep: float, width: float, *, center_id: str | None = None
) -> dict:
    """The slot round a centre-line arc: outer and inner arcs and a half circle at each end."""
    if width <= 0.0:
        raise SketchError("槽口寬度必須大於 0")
    half = width / 2.0
    if radius - half <= LEN_TOL:
        raise SketchError("槽口寬度太大：內側圓弧的半徑會變成 0 或負值（寬度要小於兩倍的中心弧半徑）")
    if not LEN_TOL < sweep < TWO_PI - 1e-6:
        raise SketchError("圓弧槽口的中心弧角度必須大於 0 且小於 360°")
    a1 = a0 + sweep
    ds, de = cv.point_on_circle((0.0, 0.0), 1.0, a0), cv.point_on_circle((0.0, 0.0), 1.0, a1)
    s = cv.add(o, cv.scale(ds, radius))
    e = cv.add(o, cv.scale(de, radius))
    so, si = cv.add(o, cv.scale(ds, radius + half)), cv.add(o, cv.scale(ds, radius - half))
    eo, ei = cv.add(o, cv.scale(de, radius + half)), cv.add(o, cv.scale(de, radius - half))
    po = center_id or sketch.add_point(*o)
    ps, pe = sketch.add_point(*s), sketch.add_point(*e)
    pso, psi = sketch.add_point(*so), sketch.add_point(*si)
    peo, pei = sketch.add_point(*eo), sketch.add_point(*ei)
    outer = sketch.add_arc(po, pso, peo)
    inner = sketch.add_arc(po, psi, pei)
    cap_s = sketch.add_arc(ps, psi, pso)
    cap_e = sketch.add_arc(pe, peo, pei)
    # (no construction arc through the cap centres: SolveSpace reports a centre arc that shares both cap
    # centres and the centre point of the other arcs as inconsistent)
    for arc in (outer, inner):
        for cap in (cap_s, cap_e):
            ops._try_add(sketch, "tangent", [arc, cap])
    # no "equal" between the caps: the four tangencies already force it (adding it makes the solver report a conflict)
    return {"arcs": [outer, inner, cap_s, cap_e], "lines": [], "construction": None, "center": po, "cap_centers": [ps, pe]}


def add_center_arc_slot(
    sketch: Sketch, center: Vec2, start: Vec2, end: Vec2, width: float, *, center_id: str | None = None
) -> dict:
    """中心點圓弧槽口: the centre of the arc, the start of the centre-line arc (gives the radius), its direction end, the width."""
    radius = cv.dist(center, start)
    if radius < LEN_TOL:
        raise SketchError("起點不可與圓心重合")
    a0 = cv.angle_of(center, start)
    sweep = (cv.angle_of(center, end) - a0) % TWO_PI
    return _arc_slot(sketch, center, radius, a0, sweep, width, center_id=center_id)


def add_arc_slot(sketch: Sketch, start: Vec2, end: Vec2, via: Vec2, width: float) -> dict:
    """3 點圓弧槽口: the two ends of the centre-line arc and a point on it, then the width."""
    found = cv.circumcircle(start, via, end)
    if found is None:
        raise SketchError("三點共線，無法畫圓弧槽口")
    center, radius = found
    # counterclockwise from ``start`` to ``end`` must pass ``via``
    a0 = cv.angle_of(center, start)
    sweep_via = (cv.angle_of(center, via) - a0) % TWO_PI
    sweep_end = (cv.angle_of(center, end) - a0) % TWO_PI
    if sweep_via < sweep_end:
        return _arc_slot(sketch, center, radius, a0, sweep_end, width)
    a0 = cv.angle_of(center, end)
    return _arc_slot(sketch, center, radius, a0, (cv.angle_of(center, start) - a0) % TWO_PI, width)
