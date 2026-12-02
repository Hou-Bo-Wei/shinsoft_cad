"""Sketch editing operations on a :class:`Sketch` (no GUI): trim, extend, offset, mirror,
fillet, chamfer, patterns and transforms of entities, converted model edges, creators of
compound shapes (slot, polygon, ...).

Every function mutates the sketch it is given and raises :class:`SketchError` (with a
user-facing Chinese message) when the operation does not apply. The editor wraps calls in a
workspace transaction, so a failure rolls the sketch back.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from shincad.sketch import curves as cv
from shincad.sketch.curves import (
    LEN_TOL,
    ArcCurve,
    Circ,
    Curve,
    Seg,
    Vec2,
)
from shincad.sketch.errors import SketchError
from shincad.sketch import curve_ops, pcurve
from shincad.sketch import spline as spl
from shincad.sketch.model import Arc, Circle, Constraint, Ellipse, Line, Point, Sketch, Spline

#: Constraint types that carry a number and measure a length.
LENGTH_DIMENSIONS = frozenset({"distance", "hdistance", "vdistance", "radius", "diameter"})
DIMENSIONS = LENGTH_DIMENSIONS | {"angle"}


# -- small helpers --------------------------------------------------------------------------------


def xy(sketch: Sketch, point_id: str) -> Vec2:
    point = sketch.get(point_id)
    assert isinstance(point, Point)
    return (point.x, point.y)


def _owned_axes(sketch: Sketch, ids: Iterable[str]) -> set[str]:
    """Axis lines of the selected ellipses (they travel with their ellipse)."""
    out: set[str] = set()
    for i in ids:
        entity = sketch.entities.get(i)
        if isinstance(entity, Ellipse):
            out.update(l for l in (entity.major_axis, entity.minor_axis) if l)
    return out


def curve_of(sketch: Sketch, entity_id: str) -> Curve | None:
    """The geometry of a line, circle or arc (None for a point, a spline or an ellipse)."""
    entity = sketch.get(entity_id)
    if isinstance(entity, Line):
        return Seg(xy(sketch, entity.p1), xy(sketch, entity.p2))
    if isinstance(entity, Circle):
        return Circ(xy(sketch, entity.center), entity.radius)
    if isinstance(entity, Arc):
        return cv.arc_from_points(xy(sketch, entity.center), xy(sketch, entity.start), xy(sketch, entity.end))
    return None


def _try_add(sketch: Sketch, type_name: str, refs: Sequence[str], value: float | None = None, **kwargs) -> str | None:  # type: ignore[no-untyped-def]
    try:
        return sketch.add_constraint(type_name, list(refs), value, **kwargs)
    except SketchError:
        return None


def entity_users(sketch: Sketch, point_id: str, exclude: Iterable[str] = ()) -> list[str]:
    """Ids of the lines, circles and arcs that use ``point_id`` (as an end or as a centre)."""
    skip = set(exclude)
    return [
        e.id
        for e in sketch.entities.values()
        if not isinstance(e, Point) and e.id not in skip and point_id in sketch.point_ids_of(e.id)
    ]


def drop_if_orphan(sketch: Sketch, point_id: str) -> None:
    """Remove a point nothing draws on any more (with the constraints that mention it)."""
    if point_id in sketch.entities and not entity_users(sketch, point_id):
        sketch.remove_entity(point_id)


def point_near(sketch: Sketch, p: Vec2, tol: float = LEN_TOL, exclude: Iterable[str] = ()) -> str | None:
    skip = set(exclude)
    for point in sketch.points:
        if point.id not in skip and cv.dist((point.x, point.y), p) <= tol:
            return point.id
    return None


def _point_at(sketch: Sketch, p: Vec2, on: str | None = None) -> str:
    """The point at ``p`` (an existing one, else a new one lying on entity ``on``)."""
    found = point_near(sketch, p)
    if found is not None:
        return found
    pid = sketch.add_point(p[0], p[1])
    if on is not None:
        _try_add(sketch, "point_on", [pid, on])
    return pid


def _kind_prefix(entity: Line | Arc) -> str:
    return "ln" if isinstance(entity, Line) else "ar"


def _transfer_constraints(sketch: Sketch, old_id: str, new_id: str) -> None:
    """Re-attach the constraints of ``old_id`` to ``new_id`` (those the new kind cannot take are dropped)."""
    for c in list(sketch.constraints):
        if old_id not in c.refs:
            continue
        sketch.remove_constraint(c.id)
        refs = [new_id if r == old_id else r for r in c.refs]
        new_entity = sketch.entities.get(new_id)
        if c.type == "point_on" and isinstance(new_entity, Arc) and refs[0] in (new_entity.start, new_entity.end):
            continue  # an end of the arc is on it by construction
        _try_add(sketch, c.type, refs, c.value, placement=c.placement, reference=c.reference)


# -- trim ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Cut:
    param: float
    point: Vec2
    cutter: str


def _cutters(sketch: Sketch, entity_id: str, construction: bool) -> list[tuple[str, Curve | pcurve.PCurve]]:
    """Geometry that can cut ``entity_id``: lines, circles and arcs as plain curves, splines and ellipses as ``PCurve``."""
    out: list[tuple[str, Curve | pcurve.PCurve]] = []
    for other in sketch.entities.values():
        if isinstance(other, Point) or other.id == entity_id:
            continue
        if other.construction and not construction:
            continue
        if isinstance(other, (Spline, Ellipse)):
            try:
                out.append((other.id, curve_ops.pcurve_of(sketch, other.id)))  # type: ignore[arg-type]
            except SketchError:
                pass
            continue
        curve = curve_of(sketch, other.id)
        if curve is not None:
            out.append((other.id, curve))
    return out


def _hits(curve: Curve, other: Curve | pcurve.PCurve, ext: bool = False) -> list[Vec2]:
    """Crossings of a line / circle / arc with any cutter (``ext`` extends the line or arc)."""
    if isinstance(other, pcurve.PCurve):
        return curve_ops.crossings(curve, other, ext)
    return cv.intersect(curve, other, ext_a=ext)


def _cuts_of(sketch: Sketch, entity: Line | Circle | Arc, curve: Curve) -> list[_Cut]:
    """Where other geometry crosses the entity, in parameter order (end points are not cuts)."""
    tol = cv.param_tolerance(curve)
    span = cv.param_span(curve)
    found: list[_Cut] = []
    for cutter_id, other in _cutters(sketch, entity.id, entity.construction):
        for p in _hits(curve, other):
            t = cv.param_on(curve, p)
            if not isinstance(curve, Circ) and not (tol < t < span - tol):
                continue
            if any(abs(t - f.param) <= tol or abs(abs(t - f.param) - cv.TWO_PI) <= tol for f in found):
                continue
            found.append(_Cut(t, p, cutter_id))
    found.sort(key=lambda c: c.param)
    return found


def delete_entity(sketch: Sketch, entity_id: str) -> None:
    sketch.remove_entity(entity_id)


def _sample(curve: Curve, t0: float, t1: float) -> list[Vec2]:
    if isinstance(curve, Seg):
        return [cv.point_at(curve, t0), cv.point_at(curve, t1)]
    if t1 < t0:
        t1 += cv.TWO_PI
    steps = max(2, int((t1 - t0) / (math.pi / 48)) + 1)
    return [cv.point_at(curve, t0 + (t1 - t0) * k / steps) for k in range(steps + 1)]


def trim_span(sketch: Sketch, entity_id: str, pos: Vec2) -> list[Vec2] | None:
    """The polyline that ``trim_at`` would remove (None when the trim is not possible)."""
    entity = sketch.entities.get(entity_id)
    if isinstance(entity, (Spline, Ellipse)):
        return curve_ops.trim_span_curved(sketch, entity_id, pos)
    if not isinstance(entity, (Line, Arc, Circle)):
        return None
    curve = curve_of(sketch, entity_id)
    assert curve is not None
    cuts = _cuts_of(sketch, entity, curve)
    span = cv.param_span(curve)
    if not cuts:
        return _sample(curve, 0.0, span)
    tc = cv.closest_param(curve, pos)
    before = [c for c in cuts if c.param < tc]
    after = [c for c in cuts if c.param > tc]
    if isinstance(entity, Circle):
        if len(cuts) < 2:
            return None
        lo = before[-1] if before else cuts[-1]
        hi = after[0] if after else cuts[0]
        return _sample(curve, lo.param, hi.param)
    t0 = before[-1].param if before else 0.0
    t1 = after[0].param if after else span
    return _sample(curve, t0, t1)


def _drop_self_point_on(sketch: Sketch) -> None:
    """Remove "point on entity" relations whose point is a defining point of that entity (always true: only redundant)."""
    for c in list(sketch.constraints):
        if c.type != "point_on":
            continue
        target = sketch.entities.get(c.refs[1])
        if target is not None and c.refs[0] in sketch.point_ids_of(target.id):
            sketch.remove_constraint(c.id)


def trim_at(sketch: Sketch, entity_id: str, pos: Vec2) -> str:
    """Trim the part of the entity near ``pos`` away, between the neighbouring crossings.

    Returns a short description ("刪除", "修剪"). An entity nobody crosses is deleted.
    """
    what = _trim_at(sketch, entity_id, pos)
    _drop_self_point_on(sketch)
    return what


def _trim_at(sketch: Sketch, entity_id: str, pos: Vec2) -> str:
    entity = sketch.get(entity_id)
    if isinstance(entity, Point):
        raise SketchError("點不能修剪")
    if isinstance(entity, (Spline, Ellipse)):
        return curve_ops.trim_curved(sketch, entity_id, pos)
    curve = curve_of(sketch, entity_id)
    assert curve is not None
    cuts = _cuts_of(sketch, entity, curve)
    if not cuts:
        sketch.remove_entity(entity_id)
        return "刪除"
    tc = cv.closest_param(curve, pos)
    if isinstance(entity, Circle):
        return _trim_circle(sketch, entity, curve, cuts, tc)  # type: ignore[arg-type]
    assert isinstance(entity, (Line, Arc))
    before = [c for c in cuts if c.param < tc]
    after = [c for c in cuts if c.param > tc]
    lo = before[-1] if before else None
    hi = after[0] if after else None
    return _trim_open(sketch, entity, curve, lo, hi)


def _trim_open(sketch: Sketch, entity: Line | Arc, curve: Curve, lo: _Cut | None, hi: _Cut | None) -> str:
    span = cv.param_span(curve)
    if isinstance(entity, Line):
        first, last = entity.p1, entity.p2
    else:
        first, last = entity.start, entity.end

    def piece(eid: str, s: str, e: str) -> Line | Arc:
        if isinstance(entity, Line):
            return Line(eid, s, e, entity.construction)
        return Arc(eid, entity.center, s, e, entity.construction)

    x_lo = _point_at(sketch, lo.point, lo.cutter) if lo is not None else None
    x_hi = _point_at(sketch, hi.point, hi.cutter) if hi is not None else None
    intervals: list[tuple[float, float, str]] = []
    new_id: str | None = None
    if lo is not None and hi is not None:
        assert x_lo is not None and x_hi is not None
        sketch.replace_entity(piece(entity.id, first, x_lo))
        if isinstance(entity, Line):
            new_id = sketch.add_line(x_hi, last, entity.construction)
        else:
            new_id = sketch.add_arc(entity.center, x_hi, last, entity.construction)
        intervals = [(0.0, lo.param, entity.id), (hi.param, span, new_id)]
    elif lo is not None:
        assert x_lo is not None
        sketch.replace_entity(piece(entity.id, first, x_lo))
        intervals = [(0.0, lo.param, entity.id)]
    else:
        assert hi is not None and x_hi is not None
        sketch.replace_entity(piece(entity.id, x_hi, last))
        intervals = [(hi.param, span, entity.id)]
    _carry_constraints(sketch, entity.id, curve, intervals)
    if lo is not None and hi is None:
        drop_if_orphan(sketch, last)
    elif hi is not None and lo is None:
        drop_if_orphan(sketch, first)
    return "修剪"


def _carry_constraints(sketch: Sketch, old_id: str, curve: Curve, intervals: list[tuple[float, float, str]]) -> None:
    """After an entity was cut into pieces: keep the relations that still make sense."""
    tol = cv.param_tolerance(curve) * 10.0
    others = [target for _lo, _hi, target in intervals if target != old_id]
    for c in list(sketch.constraints):
        if old_id not in c.refs:
            continue
        if c.type in ("horizontal", "vertical") and c.refs == (old_id,):
            for target in others:
                _try_add(sketch, c.type, [target])
        elif c.type in ("parallel", "perpendicular"):
            other = c.refs[1] if c.refs[0] == old_id else c.refs[0]
            for target in others:
                _try_add(sketch, c.type, [target, other])
        elif c.type in ("point_on", "midpoint"):
            point_id = next((r for r in c.refs if isinstance(sketch.entities.get(r), Point)), None)
            if point_id is None:
                continue
            sketch.remove_constraint(c.id)
            if c.type == "midpoint":
                continue
            t = cv.param_on(curve, xy(sketch, point_id))
            for lo, hi, target in intervals:
                if lo - tol <= t <= hi + tol:
                    _try_add(sketch, "point_on", [point_id, target])
                    break
        elif c.type == "equal" and isinstance(sketch.entities.get(old_id), Line):
            sketch.remove_constraint(c.id)


def _trim_circle(sketch: Sketch, circle: Circle, curve: Circ, cuts: list[_Cut], tc: float) -> str:
    if len(cuts) < 2:
        raise SketchError("圓只有一個交點，無法修剪（至少要兩個交點）")
    before = [c for c in cuts if c.param < tc]
    after = [c for c in cuts if c.param > tc]
    lo = before[-1] if before else cuts[-1]
    hi = after[0] if after else cuts[0]
    x_lo = _point_at(sketch, lo.point, lo.cutter)
    x_hi = _point_at(sketch, hi.point, hi.cutter)
    arc_id = sketch.add_arc(circle.center, x_hi, x_lo, circle.construction)
    _transfer_constraints(sketch, circle.id, arc_id)
    sketch.remove_entity(circle.id, remove_orphan_points=False)
    return "修剪"


# -- extend ----------------------------------------------------------------------------------------


def extend_target(sketch: Sketch, entity_id: str, pos: Vec2) -> tuple[str, Vec2, str, Curve, bool]:
    """Where ``extend_at`` would take the end near ``pos``: (end point id, new position, cutter id, curve, at_end)."""
    entity = sketch.get(entity_id)
    if not isinstance(entity, (Line, Arc)):
        raise SketchError("只有直線、圓弧、雲形線與部分橢圓可以延伸")
    curve = curve_of(sketch, entity_id)
    assert curve is not None
    tc = cv.closest_param(curve, pos)
    span = cv.param_span(curve)
    at_end = tc >= span / 2.0
    pid = (entity.p2 if at_end else entity.p1) if isinstance(entity, Line) else (entity.end if at_end else entity.start)
    if entity_users(sketch, pid, exclude=[entity_id]):
        raise SketchError("這個端點與其他圖元相連，無法延伸")
    tol = cv.param_tolerance(curve)
    best: tuple[float, Vec2, str] | None = None
    for cutter_id, other in _cutters(sketch, entity_id, entity.construction):
        for p in _hits(curve, other, ext=True):
            t = cv.param_on(curve, p)
            if isinstance(curve, Seg):
                gap = (t - 1.0) if at_end else -t
            elif t <= span + tol * 10.0:
                continue  # on the arc itself
            else:
                gap = (t - span) if at_end else (cv.TWO_PI - t)
            if gap <= tol * 10.0:
                continue
            if best is None or gap < best[0]:
                best = (gap, p, cutter_id)
    if best is None:
        raise SketchError("延伸方向上沒有可以接觸的圖元")
    return pid, best[1], best[2], curve, at_end


def extend_span(sketch: Sketch, entity_id: str, pos: Vec2) -> list[Vec2] | None:
    """The stretch ``extend_at`` would add (None when nothing can be extended)."""
    if isinstance(sketch.entities.get(entity_id), (Spline, Ellipse)):
        return curve_ops.extend_span_curved(sketch, entity_id, pos)
    try:
        pid, target, _cutter, curve, at_end = extend_target(sketch, entity_id, pos)
    except SketchError:
        return None
    start = xy(sketch, pid)
    if isinstance(curve, Seg):
        return [start, target]
    t_end = cv.param_on(curve, target)
    span = cv.param_span(curve)
    if at_end:
        return _sample(curve, span, t_end)
    return _sample(curve, t_end, cv.TWO_PI)


def extend_at(sketch: Sketch, entity_id: str, pos: Vec2) -> str:
    """Extend the end of a line or arc nearest to ``pos`` to the first geometry it would meet."""
    entity = sketch.get(entity_id)
    if isinstance(entity, (Spline, Ellipse)):
        return curve_ops.extend_curved(sketch, entity_id, pos)
    pid, target, cutter_id, _curve, _at_end = extend_target(sketch, entity_id, pos)
    for c in list(sketch.constraints):
        if pid in c.refs and c.type != "horizontal" and c.type != "vertical":
            sketch.remove_constraint(c.id)
    if isinstance(entity, Line):
        for c in list(sketch.constraints):
            if entity_id in c.refs and c.type in ("distance", "equal"):
                sketch.remove_constraint(c.id)
    sketch.set_geometry(points={pid: target})
    _try_add(sketch, "point_on", [pid, cutter_id])
    return "延伸"


def trim_corner(sketch: Sketch, first: tuple[str, Vec2], second: tuple[str, Vec2]) -> str:
    """修剪到邊角: lengthen or shorten two lines so they meet at their intersection.

    Each ``(line id, clicked position)`` keeps the side of the line that was clicked.
    """
    (id_a, pos_a), (id_b, pos_b) = first, second
    if id_a == id_b:
        raise SketchError("請選兩條不同的線")
    la, lb = sketch.get(id_a), sketch.get(id_b)
    if not isinstance(la, Line) or not isinstance(lb, Line):
        raise SketchError("修剪到邊角只能用在兩條直線")
    ca, cb = curve_of(sketch, id_a), curve_of(sketch, id_b)
    assert isinstance(ca, Seg) and isinstance(cb, Seg)
    hits = cv.intersect(ca, cb, ext_a=True, ext_b=True)
    if not hits:
        raise SketchError("兩條線平行，沒有交點")
    corner = hits[0]
    plan: list[tuple[Line, str, str]] = []
    for line, seg, pos in ((la, ca, pos_a), (lb, cb, pos_b)):
        # the end on the far side of the click from the corner is the one that moves
        move_end = "p2" if cv.seg_param(seg, corner) >= cv.closest_param(seg, pos) else "p1"
        pid = line.p2 if move_end == "p2" else line.p1
        if entity_users(sketch, pid, exclude=[line.id]):
            raise SketchError("這個端點與其他圖元相連，無法修剪到邊角")
        plan.append((line, move_end, pid))
    shared = point_near(sketch, corner)
    for line, move_end, pid in plan:
        if pid == shared:
            continue
        for c in list(sketch.constraints):
            if pid in c.refs and c.type not in ("horizontal", "vertical"):
                sketch.remove_constraint(c.id)
        if shared is None:
            sketch.set_geometry(points={pid: corner})
            shared = pid
            continue
        p1, p2 = (line.p1, shared) if move_end == "p2" else (shared, line.p2)
        sketch.replace_entity(Line(line.id, p1, p2, line.construction))
        drop_if_orphan(sketch, pid)
    return "邊角"


# -- chains and offset -----------------------------------------------------------------------------


def _ends_of(entity: Line | Arc) -> tuple[str, str]:
    return (entity.p1, entity.p2) if isinstance(entity, Line) else (entity.start, entity.end)


@dataclass(frozen=True)
class ChainItem:
    entity_id: str
    #: True when the chain walks the entity from its first end to its second one.
    forward: bool


@dataclass(frozen=True)
class Chain:
    items: tuple[ChainItem, ...]
    closed: bool


def chains_of(sketch: Sketch, ids: Iterable[str]) -> list[Chain]:
    """Order lines and arcs into chains that follow shared end points."""
    members = [i for i in ids if isinstance(sketch.entities.get(i), (Line, Arc))]
    degree: dict[str, int] = {}
    for i in members:
        for end in _ends_of(sketch.get(i)):  # type: ignore[arg-type]
            degree[end] = degree.get(end, 0) + 1
    remaining = list(dict.fromkeys(members))
    chains: list[Chain] = []
    while remaining:
        start = next(
            (i for i in remaining if any(degree[e] == 1 for e in _ends_of(sketch.get(i)))),  # type: ignore[arg-type]
            remaining[0],
        )
        a, b = _ends_of(sketch.get(start))  # type: ignore[arg-type]
        forward = not (degree[b] == 1 and degree[a] != 1)
        items = [ChainItem(start, forward)]
        remaining.remove(start)
        current = b if forward else a
        first_point = a if forward else b
        closed = False
        while True:
            nxt = None
            for i in remaining:
                ends = _ends_of(sketch.get(i))  # type: ignore[arg-type]
                if current in ends:
                    nxt = i
                    break
            if nxt is None:
                closed = current == first_point and len(items) > 1
                break
            ends = _ends_of(sketch.get(nxt))  # type: ignore[arg-type]
            fwd = ends[0] == current
            items.append(ChainItem(nxt, fwd))
            remaining.remove(nxt)
            current = ends[1] if fwd else ends[0]
            if current == first_point:
                closed = len(items) > 1
                break
        chains.append(Chain(tuple(items), closed))
    return chains


def expand_chain(sketch: Sketch, entity_id: str) -> list[str]:
    """All lines and arcs connected to ``entity_id`` through shared end points."""
    seen = [entity_id]
    queue = [entity_id]
    while queue:
        current = sketch.entities.get(queue.pop())
        if not isinstance(current, (Line, Arc)):
            continue
        for end in _ends_of(current):
            for other in entity_users(sketch, end):
                entity = sketch.get(other)
                if other not in seen and isinstance(entity, (Line, Arc)) and end in _ends_of(entity):
                    seen.append(other)
                    queue.append(other)
    return seen


def _walk(curve: Curve, forward: bool) -> tuple[Vec2, Vec2]:
    if isinstance(curve, Seg):
        a, b = curve.a, curve.b
    else:
        assert isinstance(curve, ArcCurve)
        a, b = curve.start, curve.end
    return (a, b) if forward else (b, a)


def _offset_curve(curve: Curve, forward: bool, signed: float) -> Curve:
    """The curve moved ``signed`` mm to the left of its direction of travel."""
    if isinstance(curve, Seg):
        a, b = _walk(curve, forward)
        n = cv.left_normal(cv.sub(b, a))
        shift = cv.scale(n, signed)
        return Seg(cv.add(a, shift), cv.add(b, shift))
    assert isinstance(curve, ArcCurve)
    radius = curve.r - signed if forward else curve.r + signed
    if radius <= LEN_TOL:
        raise SketchError("偏移距離大於圓弧半徑，無法偏移")
    return ArcCurve(curve.c, radius, curve.a0, curve.sweep)


def _offset_end(curve: Curve, forward: bool, signed: float, at_start: bool) -> Vec2:
    off = _offset_curve(curve, forward, signed)
    a, b = _walk(off, forward)
    return a if at_start else b


def offset_entities(
    sketch: Sketch,
    ids: Sequence[str],
    distance: float,
    side: Vec2,
    *,
    reverse: bool = False,
    bidirectional: bool = False,
    construction: bool = False,
    add_dimension: bool = True,
) -> list[str]:
    """Copy lines, arcs and circles ``distance`` mm away, on the side of ``side``.

    Connected lines and arcs are offset as chains whose corners are joined. The copies of
    lines are made parallel to their originals (and the first one gets the distance as a
    dimension); an offset arc or circle shares the centre point of its original.
    """
    if distance <= 0.0:
        raise SketchError("偏移距離必須大於 0")
    members = [i for i in ids if isinstance(sketch.entities.get(i), (Line, Arc, Circle))]
    curved = [i for i in ids if isinstance(sketch.entities.get(i), (Spline, Ellipse))]
    if not members and not curved:
        raise SketchError("請先選取要偏移的線、弧、圓、雲形線或橢圓")
    created: list[str] = []
    if curved:
        created.extend(
            curve_ops.offset_curved(
                sketch, curved, distance, side, reverse=reverse, bidirectional=bidirectional, construction=construction
            )
        )
    circles = [i for i in members if isinstance(sketch.get(i), Circle)]
    for circle_id in circles:
        circle = sketch.get(circle_id)
        assert isinstance(circle, Circle)
        center = xy(sketch, circle.center)
        inside = cv.dist(center, side) < circle.radius
        signs = [1, -1] if bidirectional else [(-1 if inside else 1) * (-1 if reverse else 1)]
        for s in signs:
            radius = circle.radius + s * distance
            if radius <= LEN_TOL:
                raise SketchError("偏移距離大於圓的半徑，無法向內偏移")
            created.append(sketch.add_circle(circle.center, radius, construction or circle.construction))
    for chain in chains_of(sketch, members):
        signs = _chain_signs(sketch, chain, distance, side, reverse, bidirectional)
        for s in signs:
            created.extend(_offset_chain(sketch, chain, s * distance, construction, add_dimension, distance))
    return created


def _polygon_of(sketch: Sketch, chain: Chain) -> list[Vec2]:
    pts: list[Vec2] = []
    for item in chain.items:
        curve = curve_of(sketch, item.entity_id)
        assert curve is not None
        a, b = _walk(curve, item.forward)
        if isinstance(curve, Seg):
            pts.append(a)
        else:
            assert isinstance(curve, ArcCurve)
            steps = 16
            for k in range(steps):
                t = k / steps
                s = t * curve.sweep if item.forward else curve.sweep * (1.0 - t)
                pts.append(cv.point_at(curve, s))
    return pts


def _inside_polygon(poly: list[Vec2], p: Vec2) -> bool:
    inside = False
    n = len(poly)
    for k in range(n):
        a, b = poly[k], poly[(k + 1) % n]
        if (a[1] > p[1]) != (b[1] > p[1]):
            x = a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if x > p[0]:
                inside = not inside
    return inside


def _signed_area(poly: list[Vec2]) -> float:
    return 0.5 * sum(cv.cross(poly[k], poly[(k + 1) % len(poly)]) for k in range(len(poly)))


def _side_sign(curve: Curve, forward: bool, side: Vec2) -> int:
    """+1 when ``side`` is to the left of the curve's direction of travel, else -1."""
    if isinstance(curve, Seg):
        a, b = _walk(curve, forward)
        return 1 if cv.cross(cv.sub(b, a), cv.sub(side, a)) >= 0.0 else -1
    inside = cv.dist(side, curve.c) < curve.r  # type: ignore[union-attr]
    return (1 if inside else -1) if forward else (-1 if inside else 1)


def _chain_signs(sketch: Sketch, chain: Chain, distance: float, side: Vec2, reverse: bool, both: bool) -> list[int]:
    """Which side(s) of the travel direction to offset to (+1 left, -1 right)."""
    if both:
        return [1, -1]
    if chain.closed:
        poly = _polygon_of(sketch, chain)
        left_is_inside = _signed_area(poly) > 0.0
        sign = 1 if left_is_inside == _inside_polygon(poly, side) else -1
    else:
        nearest = min(
            chain.items,
            key=lambda it: cv.distance_to(curve_of(sketch, it.entity_id), side),  # type: ignore[arg-type]
        )
        sign = _side_sign(curve_of(sketch, nearest.entity_id), nearest.forward, side)  # type: ignore[arg-type]
    return [-sign if reverse else sign]


def _offset_chain(
    sketch: Sketch, chain: Chain, signed: float, construction: bool, add_dimension: bool, distance: float
) -> list[str]:
    items = chain.items
    n = len(items)
    base = [curve_of(sketch, it.entity_id) for it in items]
    offs = [_offset_curve(c, it.forward, signed) for c, it in zip(base, items)]  # type: ignore[arg-type]

    def joint(k: int) -> Vec2:
        """Corner between item k and item k+1 (indices modulo n)."""
        a, b = k % n, (k + 1) % n
        original = _walk(base[a], items[a].forward)[1]  # type: ignore[arg-type]
        hits = cv.intersect(offs[a], offs[b], ext_a=True, ext_b=True)
        if hits:
            return min(hits, key=lambda p: cv.dist(p, original))
        return _offset_end(base[a], items[a].forward, signed, at_start=False)  # type: ignore[arg-type]

    first_pt: Vec2 = _offset_end(base[0], items[0].forward, signed, at_start=True)  # type: ignore[arg-type]
    last_pt: Vec2 = _offset_end(base[-1], items[-1].forward, signed, at_start=False)  # type: ignore[arg-type]
    if chain.closed:
        corners = [joint(k) for k in range(n)]  # corners[k] = joint after item k
        starts = [corners[(k - 1) % n] for k in range(n)]
        ends = corners
    else:
        corners = [joint(k) for k in range(n - 1)]
        starts = [first_pt, *corners]
        ends = [*corners, last_pt]
    # validate: nothing may flip over or collapse
    for k, item in enumerate(items):
        s, e = starts[k], ends[k]
        orig = base[k]
        if isinstance(orig, Seg):
            o_dir = cv.sub(*_walk(orig, item.forward)[::-1])
            if cv.dot(cv.sub(e, s), o_dir) <= LEN_TOL:
                raise SketchError("偏移距離太大，線段會翻轉或消失")
        else:
            assert isinstance(orig, ArcCurve)
            off = offs[k]
            assert isinstance(off, ArcCurve)
            a0 = cv.angle_of(off.c, s if item.forward else e)
            a1 = cv.angle_of(off.c, e if item.forward else s)
            sweep = (a1 - a0) % cv.TWO_PI
            if sweep < 1e-9 or abs(sweep - orig.sweep) > math.pi:
                raise SketchError("偏移距離太大，圓弧會翻轉或消失")
    if chain.closed:
        slot_points = [sketch.add_point(*p) for p in ends]  # slot k = corner after item k
        start_slot = lambda k: (k - 1) % n  # noqa: E731
        end_slot = lambda k: k  # noqa: E731
    else:
        slot_points = [sketch.add_point(*p) for p in (starts[0], *ends)]
        start_slot = lambda k: k  # noqa: E731
        end_slot = lambda k: k + 1  # noqa: E731
    created: list[str] = []
    dimensioned = False
    for k, item in enumerate(items):
        orig_entity = sketch.get(item.entity_id)
        assert isinstance(orig_entity, (Line, Arc))
        s_id, e_id = slot_points[start_slot(k)], slot_points[end_slot(k)]
        flag = construction or orig_entity.construction
        if isinstance(orig_entity, Line):
            new_id = sketch.add_line(s_id, e_id, flag) if item.forward else sketch.add_line(e_id, s_id, flag)
            _try_add(sketch, "parallel", [new_id, orig_entity.id])
            if add_dimension and not dimensioned:
                dimensioned = True
                new_line = sketch.get(new_id)
                assert isinstance(new_line, Line)
                _try_add(sketch, "distance", [new_line.p1, orig_entity.id], distance)
        else:
            new_id = (
                sketch.add_arc(orig_entity.center, s_id, e_id, flag)
                if item.forward
                else sketch.add_arc(orig_entity.center, e_id, s_id, flag)
            )
        created.append(new_id)
    return created


# -- mirror ----------------------------------------------------------------------------------------


def _points_of_selection(sketch: Sketch, ids: Iterable[str]) -> list[str]:
    seen: list[str] = []
    for i in ids:
        entity = sketch.entities.get(i)
        if entity is None:
            continue
        for pid in ([i] if isinstance(entity, Point) else sketch.point_ids_of(i)):
            if pid not in seen:
                seen.append(pid)
    return seen


def mirror_entities(sketch: Sketch, ids: Sequence[str], axis_id: str) -> list[str]:
    """Mirror entities about the line ``axis_id``; mirrored points are tied with symmetric constraints."""
    axis = sketch.entities.get(axis_id)
    if not isinstance(axis, Line):
        raise SketchError("鏡射軸必須是一條直線或中心線")
    a, b = xy(sketch, axis.p1), xy(sketch, axis.p2)
    if cv.dist(a, b) < LEN_TOL:
        raise SketchError("鏡射軸的長度為 0")
    members = [i for i in ids if i != axis_id and i in sketch.entities]
    if not members:
        raise SketchError("請先選取要鏡射的圖元")
    mapping: dict[str, str] = {}

    def on_axis(pid: str) -> bool:
        return pid in (axis.p1, axis.p2) or abs(cv.cross(cv.sub(b, a), cv.sub(xy(sketch, pid), a))) / cv.dist(a, b) < LEN_TOL

    # An arc keeps "centre is as far from the start as from the end" by itself. Tying all three
    # of its points by symmetry would state that twice (the solver calls that redundant), so the
    # end point of a mirrored arc is left to that rule: it can still slide along the arc.
    selected_arcs = [e for e in (sketch.get(i) for i in members) if isinstance(e, Arc)]
    pinned_by_other_arc = {pid for arc in selected_arcs for pid in (arc.center, arc.start)}
    loose_ends = {arc.end for arc in selected_arcs if arc.end not in pinned_by_other_arc and not on_axis(arc.end)}
    for pid in _points_of_selection(sketch, members):
        p = xy(sketch, pid)
        if on_axis(pid):
            mapping[pid] = pid
            continue
        image = cv.reflect(p, a, b)
        existing = point_near(sketch, image)
        if existing is not None and existing not in mapping.values() and existing != pid:
            mapping[pid] = existing
            _try_add(sketch, "symmetric", [pid, existing, axis_id])
            continue
        new_pid = sketch.add_point(image[0], image[1])
        mapping[pid] = new_pid
        if pid not in loose_ends:
            _try_add(sketch, "symmetric", [pid, new_pid, axis_id])
    created: list[str] = []
    axes = _owned_axes(sketch, members)
    for i in members:
        entity = sketch.get(i)
        if i in axes:
            continue
        if isinstance(entity, Point):
            if mapping[i] != i and mapping[i] not in created:
                created.append(mapping[i])
        elif isinstance(entity, Spline):
            new_points = [mapping[p] for p in entity.points]
            if new_points == list(entity.points):
                continue
            handles = [mapping[t] if t else "" for t in entity.tangents]
            created.append(sketch.add_spline(new_points, entity.closed, handles, entity.construction))
        elif isinstance(entity, Ellipse):
            c, a, b = mapping[entity.center], mapping[entity.major], mapping[entity.minor]
            if (c, a, b) == (entity.center, entity.major, entity.minor):
                continue
            start = mapping[entity.start] if entity.partial else ""
            end = mapping[entity.end] if entity.partial else ""
            created.append(sketch.add_ellipse(c, a, b, start=end, end=start, axes=bool(entity.major_axis), construction=entity.construction))
        elif isinstance(entity, Line):
            if mapping[entity.p1] == entity.p1 and mapping[entity.p2] == entity.p2:
                continue
            if mapping[entity.p1] == mapping[entity.p2]:
                continue
            created.append(sketch.add_line(mapping[entity.p1], mapping[entity.p2], entity.construction))
        elif isinstance(entity, Circle):
            if mapping[entity.center] == entity.center:
                continue
            new_id = sketch.add_circle(mapping[entity.center], entity.radius, entity.construction)
            _try_add(sketch, "equal", [new_id, i])
            created.append(new_id)
        elif isinstance(entity, Arc):
            c, s, e = mapping[entity.center], mapping[entity.start], mapping[entity.end]
            if (c, s, e) == (entity.center, entity.end, entity.start) or (c, s, e) == (entity.center, entity.start, entity.end):
                continue
            created.append(sketch.add_arc(c, e, s, entity.construction))
    return created


# -- copying and transforming ----------------------------------------------------------------------


def _scaled_value(c: Constraint, factor: float) -> float | None:
    if c.value is None:
        return None
    return c.value * factor if c.type in LENGTH_DIMENSIONS else c.value


def copy_entities(
    sketch: Sketch,
    ids: Sequence[str],
    fn: Callable[[Vec2], Vec2],
    *,
    factor: float = 1.0,
    rotated: bool = False,
) -> list[str]:
    """Add a transformed copy (``fn`` maps points; circles' radii scale by ``factor``).

    The relations among the copied entities (not ``fixed``) are repeated on the copy; a
    transform that turns things (``rotated``) leaves out horizontal / vertical ones.
    """
    members = [i for i in dict.fromkeys(ids) if i in sketch.entities]
    if not members:
        raise SketchError("請先選取要複製的圖元")
    pmap: dict[str, str] = {}
    for pid in _points_of_selection(sketch, members):
        p = fn(xy(sketch, pid))
        pmap[pid] = sketch.add_point(p[0], p[1])
    emap: dict[str, str] = {}
    created: list[str] = []
    axes = _owned_axes(sketch, members)
    for i in members:
        entity = sketch.get(i)
        if i in axes:
            continue
        if isinstance(entity, Point):
            emap[i] = pmap[i]
            created.append(pmap[i])
        elif isinstance(entity, Spline):
            emap[i] = sketch.add_spline(
                [pmap[p] for p in entity.points], entity.closed, [pmap[t] if t else "" for t in entity.tangents], entity.construction
            )
            created.append(emap[i])
        elif isinstance(entity, Ellipse):
            emap[i] = sketch.add_ellipse(
                pmap[entity.center], pmap[entity.major], pmap[entity.minor],
                start=pmap[entity.start] if entity.partial else "", end=pmap[entity.end] if entity.partial else "",
                axes=bool(entity.major_axis), construction=entity.construction,
            )
            new_ellipse = sketch.get(emap[i])
            assert isinstance(new_ellipse, Ellipse)
            if entity.major_axis:
                emap[entity.major_axis], emap[entity.minor_axis] = new_ellipse.major_axis, new_ellipse.minor_axis
            created.append(emap[i])
        elif isinstance(entity, Line):
            emap[i] = sketch.add_line(pmap[entity.p1], pmap[entity.p2], entity.construction)
            created.append(emap[i])
        elif isinstance(entity, Circle):
            emap[i] = sketch.add_circle(pmap[entity.center], entity.radius * factor, entity.construction)
            created.append(emap[i])
        elif isinstance(entity, Arc):
            emap[i] = sketch.add_arc(pmap[entity.center], pmap[entity.start], pmap[entity.end], entity.construction)
            created.append(emap[i])
    lookup = {**pmap, **emap}
    for c in sketch.constraints:
        if c.type == "fixed" or any(r not in lookup for r in c.refs):
            continue
        if rotated and c.type in ("horizontal", "vertical", "hdistance", "vdistance"):
            continue
        if c.reference:
            continue
        placement = fn(c.placement) if c.placement is not None else None
        _try_add(sketch, c.type, [lookup[r] for r in c.refs], _scaled_value(c, factor), placement=placement)
    return created


def transform_entities(
    sketch: Sketch,
    ids: Sequence[str],
    fn: Callable[[Vec2], Vec2],
    *,
    factor: float = 1.0,
    rotated: bool = False,
) -> None:
    """Move the selected entities in place (a copy-less ``copy_entities``).

    Relations to geometry that stays behind (and ``fixed``) cannot hold any more and are
    removed; relations among the moved entities stay if the transform keeps them true.
    """
    members = [i for i in dict.fromkeys(ids) if i in sketch.entities]
    if not members:
        raise SketchError("請先選取要變更的圖元")
    points = _points_of_selection(sketch, members)
    moved = set(points) | set(members)
    updates = {pid: fn(xy(sketch, pid)) for pid in points}
    radii = {
        i: sketch.get(i).radius * factor  # type: ignore[union-attr]
        for i in members
        if isinstance(sketch.get(i), Circle)
    }
    for c in list(sketch.constraints):
        touched = any(
            r in moved or (r in sketch.entities and any(pid in moved for pid in sketch.point_ids_of(r)))
            for r in c.refs
        )
        if not touched:
            continue
        inside = all(r in moved for r in c.refs)
        breaks = c.type == "fixed" or (rotated and c.type in ("horizontal", "vertical", "hdistance", "vdistance"))
        if not inside or breaks:
            sketch.remove_constraint(c.id)
        elif factor != 1.0 and c.value is not None and c.type in LENGTH_DIMENSIONS:
            sketch.set_constraint_value(c.id, c.value * factor)
    for c in sketch.constraints:
        if c.placement is not None and any(r in moved for r in c.refs):
            sketch.set_constraint_placement(c.id, fn(c.placement))
    sketch.set_geometry(points=updates, radii=radii)


def translate(dx: float, dy: float) -> Callable[[Vec2], Vec2]:
    return lambda p: (p[0] + dx, p[1] + dy)


def rotation(center: Vec2, degrees: float) -> Callable[[Vec2], Vec2]:
    angle = math.radians(degrees)
    return lambda p: cv.rotate(p, center, angle)


def scaling(center: Vec2, factor: float) -> Callable[[Vec2], Vec2]:
    return lambda p: (center[0] + (p[0] - center[0]) * factor, center[1] + (p[1] - center[1]) * factor)


def move_entities(sketch: Sketch, ids: Sequence[str], dx: float, dy: float, *, copy: bool = False) -> list[str]:
    if abs(dx) < 1e-12 and abs(dy) < 1e-12:
        raise SketchError("移動距離為 0")
    if copy:
        return copy_entities(sketch, ids, translate(dx, dy))
    transform_entities(sketch, ids, translate(dx, dy))
    return list(ids)


def rotate_entities(sketch: Sketch, ids: Sequence[str], center: Vec2, degrees: float, *, copy: bool = False) -> list[str]:
    if abs(degrees % 360.0) < 1e-12:
        raise SketchError("旋轉角度為 0")
    if copy:
        return copy_entities(sketch, ids, rotation(center, degrees), rotated=True)
    transform_entities(sketch, ids, rotation(center, degrees), rotated=True)
    return list(ids)


def scale_entities(sketch: Sketch, ids: Sequence[str], center: Vec2, factor: float, *, copy: bool = False) -> list[str]:
    if factor <= 0.0:
        raise SketchError("縮放比例必須大於 0")
    if abs(factor - 1.0) < 1e-12:
        raise SketchError("縮放比例為 1，沒有變化")
    if copy:
        return copy_entities(sketch, ids, scaling(center, factor), factor=factor)
    transform_entities(sketch, ids, scaling(center, factor), factor=factor)
    return list(ids)


def linear_pattern(
    sketch: Sketch,
    ids: Sequence[str],
    *,
    spacing: float,
    count: int,
    angle: float = 0.0,
    spacing2: float = 0.0,
    count2: int = 1,
    angle2: float | None = None,
) -> list[str]:
    """Copies of the entities along a direction (``angle`` degrees from +X), the original is instance 1.

    A second direction (``count2`` > 1) makes a grid; its angle defaults to ``angle`` + 90 degrees.
    """
    if count < 1 or count2 < 1:
        raise SketchError("實例數至少為 1")
    if count * count2 < 2:
        raise SketchError("實例數至少要 2 才會產生複製")
    if (count > 1 and abs(spacing) < 1e-9) or (count2 > 1 and abs(spacing2) < 1e-9):
        raise SketchError("間距必須大於 0")
    u = (math.cos(math.radians(angle)), math.sin(math.radians(angle)))
    a2 = angle + 90.0 if angle2 is None else angle2
    v = (math.cos(math.radians(a2)), math.sin(math.radians(a2)))
    created: list[str] = []
    for i in range(count):
        for j in range(count2):
            if i == 0 and j == 0:
                continue
            dx = i * spacing * u[0] + j * spacing2 * v[0]
            dy = i * spacing * u[1] + j * spacing2 * v[1]
            created.extend(copy_entities(sketch, ids, translate(dx, dy)))
    return created


def circular_pattern(
    sketch: Sketch,
    ids: Sequence[str],
    center: Vec2,
    *,
    count: int,
    angle: float = 360.0,
    equal_spacing: bool = True,
) -> list[str]:
    """Copies of the entities turned around ``center``; the original counts as instance 1."""
    if count < 2:
        raise SketchError("實例數至少要 2")
    if angle <= 0.0:
        raise SketchError("總角度必須大於 0")
    if equal_spacing:
        step = angle / count if abs(angle - 360.0) < 1e-9 else angle / (count - 1)
    else:
        step = angle
    created: list[str] = []
    for k in range(1, count):
        created.extend(copy_entities(sketch, ids, rotation(center, step * k), rotated=True))
    return created


# -- fillet and chamfer ----------------------------------------------------------------------------


def _corner_lines(sketch: Sketch, point_id: str) -> tuple[Line, Line]:
    lines = [e for e in sketch.lines if point_id in (e.p1, e.p2)]
    if len(lines) != 2:
        raise SketchError("圓角／倒角需要剛好兩條直線在這個角點相接")
    a, b = lines
    return a, b


def _corner_geometry(sketch: Sketch, point_id: str) -> tuple[Line, Line, Vec2, Vec2, Vec2, float, float, float]:
    la, lb = _corner_lines(sketch, point_id)
    p = xy(sketch, point_id)
    far_a = xy(sketch, la.p2 if la.p1 == point_id else la.p1)
    far_b = xy(sketch, lb.p2 if lb.p1 == point_id else lb.p1)
    ua, ub = cv.unit(cv.sub(far_a, p)), cv.unit(cv.sub(far_b, p))
    cos_t = max(-1.0, min(1.0, cv.dot(ua, ub)))
    theta = math.acos(cos_t)
    if theta < 1e-6 or theta > math.pi - 1e-6:
        raise SketchError("兩條線共線，無法做圓角／倒角")
    return la, lb, p, ua, ub, theta, cv.dist(p, far_a), cv.dist(p, far_b)


def _cut_corner(sketch: Sketch, line: Line, corner_id: str, new_point: str) -> None:
    ends = (new_point, line.p2) if line.p1 == corner_id else (line.p1, new_point)
    sketch.replace_entity(Line(line.id, ends[0], ends[1], line.construction))


def fillet_corner(sketch: Sketch, point_id: str, radius: float, *, add_dimension: bool = True) -> str:
    """Round the corner of two lines that meet at ``point_id`` with a tangent arc; returns the arc id."""
    if radius <= 0.0:
        raise SketchError("圓角半徑必須大於 0")
    la, lb, p, ua, ub, theta, len_a, len_b = _corner_geometry(sketch, point_id)
    tangent_len = radius / math.tan(theta / 2.0)
    limit = min(len_a, len_b)
    if tangent_len >= limit - LEN_TOL:
        raise SketchError(f"圓角半徑太大，最大約 {limit * math.tan(theta / 2.0):.3f} mm")
    bis = cv.unit(cv.add(ua, ub))
    center = cv.add(p, cv.scale(bis, radius / math.sin(theta / 2.0)))
    ta = cv.add(p, cv.scale(ua, tangent_len))
    tb = cv.add(p, cv.scale(ub, tangent_len))
    pa = sketch.add_point(ta[0], ta[1])
    pb = sketch.add_point(tb[0], tb[1])
    pc = sketch.add_point(center[0], center[1])
    _cut_corner(sketch, la, point_id, pa)
    _cut_corner(sketch, lb, point_id, pb)
    if cv.cross(cv.sub(ta, center), cv.sub(tb, center)) > 0.0:
        arc_id = sketch.add_arc(pc, pa, pb)
    else:
        arc_id = sketch.add_arc(pc, pb, pa)
    _try_add(sketch, "tangent", [la.id, arc_id])
    _try_add(sketch, "tangent", [lb.id, arc_id])
    if add_dimension:
        _try_add(sketch, "radius", [arc_id], radius)
    drop_if_orphan(sketch, point_id)
    return arc_id


def chamfer_corner(
    sketch: Sketch,
    point_id: str,
    distance: float,
    distance2: float | None = None,
    *,
    angle: float | None = None,
) -> str:
    """Cut the corner with a straight line; returns its id.

    ``distance`` is measured along the first line; the second distance is ``distance2``
    (default: equal), or follows from the ``angle`` (degrees) the chamfer makes with the first line.
    """
    if distance <= 0.0:
        raise SketchError("倒角距離必須大於 0")
    la, lb, p, ua, ub, theta, len_a, len_b = _corner_geometry(sketch, point_id)
    if angle is not None:
        alpha = math.radians(angle)
        third = math.pi - theta - alpha
        if alpha <= 0.0 or third <= 1e-9:
            raise SketchError("倒角角度不合理")
        d2 = distance * math.sin(alpha) / math.sin(third)
    else:
        d2 = distance if distance2 is None else distance2
    if d2 <= 0.0:
        raise SketchError("倒角距離必須大於 0")
    if distance >= len_a - LEN_TOL or d2 >= len_b - LEN_TOL:
        raise SketchError(f"倒角距離太大，最大約 {min(len_a, len_b):.3f} mm")
    ta = cv.add(p, cv.scale(ua, distance))
    tb = cv.add(p, cv.scale(ub, d2))
    pa = sketch.add_point(ta[0], ta[1])
    pb = sketch.add_point(tb[0], tb[1])
    _cut_corner(sketch, la, point_id, pa)
    _cut_corner(sketch, lb, point_id, pb)
    line_id = sketch.add_line(pa, pb)
    drop_if_orphan(sketch, point_id)
    return line_id


def corner_points(sketch: Sketch) -> list[str]:
    """Points where exactly two lines meet."""
    return [pt.id for pt in sketch.points if sum(1 for ln in sketch.lines if pt.id in (ln.p1, ln.p2)) == 2]


# -- compound shapes -------------------------------------------------------------------------------


def add_slot(sketch: Sketch, c1: Vec2, c2: Vec2, width: float, *, c1_id: str | None = None, c2_id: str | None = None) -> dict:
    """Straight slot: two semicircle arcs joined by two tangent lines, centres tied by a construction line.

    Returns the ids ``{"arcs": [...], "lines": [...], "construction": id}``.
    """
    if width <= 0.0:
        raise SketchError("槽口寬度必須大於 0")
    length = cv.dist(c1, c2)
    if length < LEN_TOL:
        raise SketchError("槽口兩端中心點不可重合")
    r = width / 2.0
    n = cv.left_normal(cv.sub(c2, c1))
    off = cv.scale(n, r)
    a1, b1 = cv.add(c1, off), cv.sub(c1, off)
    a2, b2 = cv.add(c2, off), cv.sub(c2, off)
    pc1 = c1_id or sketch.add_point(*c1)
    pc2 = c2_id or sketch.add_point(*c2)
    pa1, pb1 = sketch.add_point(*a1), sketch.add_point(*b1)
    pa2, pb2 = sketch.add_point(*a2), sketch.add_point(*b2)
    top = sketch.add_line(pa1, pa2)
    bottom = sketch.add_line(pb1, pb2)
    arc2 = sketch.add_arc(pc2, pb2, pa2)  # right end, counterclockwise from the bottom to the top
    arc1 = sketch.add_arc(pc1, pa1, pb1)  # left end
    axis = sketch.add_line(pc1, pc2, construction=True)
    for line in (top, bottom):
        for arc in (arc1, arc2):
            _try_add(sketch, "tangent", [line, arc])
    _try_add(sketch, "equal", [arc1, arc2])
    return {"arcs": [arc1, arc2], "lines": [top, bottom], "construction": axis}


def polygon_vertices(center: Vec2, radius: float, sides: int, angle: float, circumscribed: bool) -> list[Vec2]:
    """Corner points of a regular polygon; ``radius`` is the circumradius (inscribed) or the apothem."""
    if circumscribed:
        radius = radius / math.cos(math.pi / sides)
        angle = angle - math.pi / sides  # ``angle`` pointed at the middle of a side
    return [cv.point_on_circle(center, radius, angle + k * cv.TWO_PI / sides) for k in range(sides)]


def add_polygon(
    sketch: Sketch,
    center: Vec2,
    radius: float,
    sides: int,
    angle: float = 0.0,
    *,
    circumscribed: bool = False,
    center_id: str | None = None,
) -> dict:
    """Regular polygon with a construction circle (inscribed: corners on it; circumscribed: sides touch it).

    ``angle`` is in radians: the direction of the first corner (inscribed) or of the middle of a side.
    """
    if sides < 3 or sides > 64:
        raise SketchError("邊數必須在 3 到 64 之間")
    if radius <= 0.0:
        raise SketchError("多邊形的大小必須大於 0")
    pc = center_id or sketch.add_point(*center)
    corners = polygon_vertices(center, radius, sides, angle, circumscribed)
    ids = [sketch.add_point(*p) for p in corners]
    lines = [sketch.add_line(ids[k], ids[(k + 1) % sides]) for k in range(sides)]
    circle = sketch.add_circle(pc, radius, construction=True)
    if circumscribed:
        # the sides touch the construction circle; the corners lie on the circle that goes through them
        outer = sketch.add_circle(pc, radius / math.cos(math.pi / sides), construction=True)
        for pid in ids:
            _try_add(sketch, "point_on", [pid, outer])
        for line in lines:
            _try_add(sketch, "tangent", [line, circle])
    else:
        for k in range(1, sides):
            _try_add(sketch, "equal", [lines[0], lines[k]])
        for pid in ids:
            _try_add(sketch, "point_on", [pid, circle])
    return {"lines": lines, "points": ids, "circle": circle}


def add_three_point_rectangle(sketch: Sketch, p1: Vec2, p2: Vec2, p3: Vec2) -> list[str]:
    """Rectangle with one side from ``p1`` to ``p2`` and the opposite side through ``p3``; returns the 4 lines."""
    side = cv.sub(p2, p1)
    if math.hypot(*side) < LEN_TOL:
        raise SketchError("矩形的邊長為 0")
    n = cv.left_normal(side)
    height = cv.dot(cv.sub(p3, p1), n)
    if abs(height) < LEN_TOL:
        raise SketchError("矩形的高度為 0")
    shift = cv.scale(n, height)
    q1, q2 = p1, p2
    q3, q4 = cv.add(p2, shift), cv.add(p1, shift)
    ids = [sketch.add_point(*q) for q in (q1, q2, q3, q4)]
    lines = [sketch.add_line(ids[k], ids[(k + 1) % 4]) for k in range(4)]
    for k in range(3):
        _try_add(sketch, "perpendicular", [lines[k], lines[k + 1]])
    return lines


def add_parallelogram(sketch: Sketch, p1: Vec2, p2: Vec2, p3: Vec2) -> list[str]:
    """Parallelogram with corners ``p1``, ``p2``, ``p3`` and the fourth completing it; returns the 4 lines."""
    p4 = (p1[0] + p3[0] - p2[0], p1[1] + p3[1] - p2[1])
    if abs(cv.cross(cv.sub(p2, p1), cv.sub(p3, p2))) < LEN_TOL:
        raise SketchError("三個點共線，無法畫平行四邊形")
    ids = [sketch.add_point(*q) for q in (p1, p2, p3, p4)]
    lines = [sketch.add_line(ids[k], ids[(k + 1) % 4]) for k in range(4)]
    _try_add(sketch, "parallel", [lines[0], lines[2]])
    _try_add(sketch, "parallel", [lines[1], lines[3]])
    return lines


def tangent_arc_through(start: Vec2, tangent: Vec2, end: Vec2) -> tuple[Vec2, float, bool] | None:
    """Arc that leaves ``start`` along ``tangent`` and passes ``end``: (centre, radius, counterclockwise).

    None when ``end`` lies on the tangent line (a straight line, not an arc).
    """
    t = cv.unit(tangent)
    n = (-t[1], t[0])
    d = cv.sub(end, start)
    nd = cv.dot(n, d)
    if abs(nd) < 1e-9 * max(cv.dist(start, end), 1e-12):
        return None
    s = cv.dot(d, d) / (2.0 * nd)
    center = cv.add(start, cv.scale(n, s))
    return center, abs(s), s > 0.0


def end_tangent(sketch: Sketch, entity_id: str, point_id: str) -> Vec2:
    """Unit direction in which the line or arc continues beyond its end ``point_id``."""
    entity = sketch.get(entity_id)
    if isinstance(entity, Line):
        other = entity.p2 if entity.p1 == point_id else entity.p1
        return cv.unit(cv.sub(xy(sketch, point_id), xy(sketch, other)))
    assert isinstance(entity, Arc)
    radial = cv.unit(cv.sub(xy(sketch, point_id), xy(sketch, entity.center)))
    ccw = (-radial[1], radial[0])
    return ccw if point_id == entity.end else (-ccw[0], -ccw[1])


def add_tangent_arc(sketch: Sketch, from_entity: str, point_id: str, end: Vec2, *, end_id: str | None = None) -> str:
    """Arc tangent to ``from_entity`` at its end ``point_id`` and ending at ``end``; returns the arc id."""
    tangent = end_tangent(sketch, from_entity, point_id)
    start = xy(sketch, point_id)
    found = tangent_arc_through(start, tangent, end)
    if found is None:
        raise SketchError("終點在切線上，無法畫出切線弧")
    center, _radius, ccw = found
    pc = sketch.add_point(*center)
    pe = end_id or _point_at(sketch, end)
    arc_id = sketch.add_arc(pc, point_id, pe) if ccw else sketch.add_arc(pc, pe, point_id)
    _try_add(sketch, "tangent", [from_entity, arc_id])
    return arc_id


# -- converted model geometry ----------------------------------------------------------------------


def add_projected_curves(sketch: Sketch, curves: Sequence[tuple], *, fixed: bool = True) -> list[str]:
    """Add geometry projected from the model: ``("line", a, b)``, ``("circle", c, r)``, ``("arc", c, s, e)``.

    Points that coincide are shared. With ``fixed`` the points (and circle radii) are pinned,
    since the geometry stands for model edges that the sketch must not move. A curve the sketch
    already has (same end points / centre and radius) is not added a second time.
    """
    created: list[str] = []
    pinned: list[str] = []

    def pid_at(p: Vec2) -> str:
        found = point_near(sketch, p, 1e-6)
        if found is not None:
            return found
        pid = sketch.add_point(p[0], p[1])
        pinned.append(pid)
        return pid

    for item in curves:
        kind = item[0]
        if kind == "line":
            a, b = pid_at(item[1]), pid_at(item[2])
            if a != b and not any(
                isinstance(e, Line) and {e.p1, e.p2} == {a, b} for e in sketch.entities.values()
            ):
                created.append(sketch.add_line(a, b))
        elif kind == "circle":
            pc = pid_at(item[1])
            if any(
                isinstance(e, Circle) and e.center == pc and abs(e.radius - item[2]) < 1e-6
                for e in sketch.entities.values()
            ):
                continue
            circle = sketch.add_circle(pc, item[2])
            created.append(circle)
            if fixed:
                _try_add(sketch, "radius", [circle], item[2])
        elif kind == "arc":
            trio = (pid_at(item[1]), pid_at(item[2]), pid_at(item[3]))
            if not any(
                isinstance(e, Arc) and (e.center, e.start, e.end) == trio for e in sketch.entities.values()
            ):
                created.append(sketch.add_arc(*trio))
        else:
            raise SketchError(f"不支援的轉換圖元：{kind}")
    if fixed:
        pins = {pid: _try_add(sketch, "fixed", [pid]) for pid in pinned}
        arcs = [i for i in created if isinstance(sketch.get(i), Arc)]
        # an arc whose centre and both ends are pinned over-determines the solver; its centre
        # is then given by the radius instead
        for arc_id in arcs:
            arc = sketch.get(arc_id)
            assert isinstance(arc, Arc)
            if all(_is_fixed(sketch, p) for p in (arc.center, arc.start, arc.end)):
                for c in sketch.constraints:
                    if c.type == "fixed" and c.refs == (arc.center,):
                        sketch.remove_constraint(c.id)
                _try_add(sketch, "radius", [arc_id], cv.dist(xy(sketch, arc.center), xy(sketch, arc.start)))
        del pins
    return created


def add_linked_curves(sketch: Sketch, items: Sequence[tuple[tuple, dict | None]]) -> list[str]:
    """Convert model geometry as linked entities (SolidWorks 「轉換圖元」, relation 「在邊線上」).

    ``items`` are ``(curve tuple, source)`` pairs as made by ``sketch.external`` (the curve is where the source
    is now). A curve with a source becomes an ordinary entity that follows the model at every rebuild; one
    without (an approximation by line segments) is added as plain fixed geometry. Returns the new ids.
    """
    created: list[str] = []
    plain: list[tuple] = []
    for curve, source in items:
        if source is None:
            plain.append(curve)
            continue
        existing = sketch.find_external(source, convert=True)
        if existing is None:
            created.append(sketch.add_external(curve, source, convert=True))
    if plain:
        created.extend(add_projected_curves(sketch, plain))
    return created


def _is_fixed(sketch: Sketch, point_id: str) -> bool:
    return any(c.type == "fixed" and c.refs == (point_id,) for c in sketch.constraints)


def project_sketch_curves(source: Sketch, plane) -> list[tuple]:  # type: ignore[no-untyped-def]
    """The non-construction geometry of ``source`` projected onto ``plane`` (a SketchPlane), as curve tuples."""
    return [curve for _entity, curve in project_sketch_items(source, plane)]


def project_sketch_items(source: Sketch, plane) -> list[tuple[str | None, tuple]]:  # type: ignore[no-untyped-def]
    """Like :func:`project_sketch_curves` but each curve comes with the id of the source entity it is
    exactly (a line, or a circle / arc seen face-on); ``None`` for polyline approximations (those cannot be linked)."""
    normal_dot = sum(a * b for a, b in zip(source.plane.normal, plane.normal))
    parallel = abs(abs(normal_dot) - 1.0) < 1e-9
    flipped = normal_dot < 0.0

    def to2(p: Vec2) -> Vec2:
        return plane.to_2d(source.plane.to_3d(p[0], p[1]))

    def chain(points: list[Vec2]) -> list[tuple]:
        return [("line", to2(a), to2(b)) for a, b in zip(points, points[1:]) if cv.dist(a, b) > LEN_TOL]

    out: list[tuple[str | None, tuple]] = []

    def add(entity_id: str | None, curves: list[tuple]) -> None:
        out.extend((entity_id if len(curves) == 1 else None, c) for c in curves)

    for entity in source.entities.values():
        if isinstance(entity, Point) or entity.construction:
            continue
        if isinstance(entity, Spline):
            add(None, chain(spl.sample_segments(source.spline_segments(entity), 16)))
            continue
        if isinstance(entity, Ellipse):
            t0, sweep = source.ellipse_span(entity)
            add(None, chain(source.ellipse_geometry(entity).sample(t0, sweep, 96)))
            continue
        curve = curve_of(source, entity.id)
        if isinstance(curve, Seg):
            add(entity.id, chain([curve.a, curve.b]))
        elif isinstance(curve, Circ):
            if parallel:
                add(entity.id, [("circle", to2(curve.c), curve.r)])
            else:
                add(None, chain([cv.point_on_circle(curve.c, curve.r, k * cv.TWO_PI / 48) for k in range(49)]))
        elif isinstance(curve, ArcCurve):
            if parallel:
                s, e = to2(curve.start), to2(curve.end)
                add(entity.id, [("arc", to2(curve.c), e, s) if flipped else ("arc", to2(curve.c), s, e)])
            else:
                add(None, chain([cv.point_at(curve, curve.sweep * k / 24) for k in range(25)]))
    return out
