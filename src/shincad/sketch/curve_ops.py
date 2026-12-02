"""Trim, extend and offset for splines (雲形線) and ellipses (橢圓): the parts of :mod:`shincad.sketch.ops`
that need the parametric curves of :mod:`shincad.sketch.pcurve`.

* **Trim** cuts a spline into pieces at the crossings with other geometry. A piece is an ordinary spline through
  the through-points that survive plus the crossing points; the new ends get a tangent handle pinned to the
  tangent the curve had there, so the kept part keeps its shape (the pieces are *not* mathematically identical to
  the original: the end segment is re-fitted through its new chord, the difference is far below a micrometre per
  millimetre of chord for ordinary splines). A full ellipse trimmed twice becomes a partial ellipse; a partial one
  is split into partial ellipses that share the centre and axis points of the original.
* **Extend** moves an end of a partial ellipse along the ellipse to the next crossing, and lengthens a spline
  end along the extrapolated last cubic segment (a new through-point with a pinned tangent handle).
* **Offset** makes a *fixed copy*: a spline through points sampled on the exact offset curve (refined until the
  copy is within about a micrometre). It is not kept linked to the original: moving the original later does
  not move the copy.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from shincad.sketch import curves as cv
from shincad.sketch import ops
from shincad.sketch import pcurve as pc
from shincad.sketch import spline as spl
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Ellipse, Sketch, Spline

Vec2 = tuple[float, float]
_LEN_TOL = cv.LEN_TOL
#: How far past its end a spline is extrapolated when looking for something to extend to (in segments).
EXTEND_REACH = 1.0


def is_curved(entity: object) -> bool:
    return isinstance(entity, (Spline, Ellipse))


def pcurve_of(sketch: Sketch, entity_id: str) -> pc.PCurve | None:
    """The parametric curve of a line, circle, arc, spline or ellipse (None for a point)."""
    entity = sketch.get(entity_id)
    if isinstance(entity, Spline):
        return pc.SplinePCurve(sketch.spline_segments(entity), entity.closed)
    if isinstance(entity, Ellipse):
        t0, sweep = sketch.ellipse_span(entity)
        return pc.EllipsePCurve(sketch.ellipse_geometry(entity), t0, sweep)
    curve = ops.curve_of(sketch, entity_id)
    return None if curve is None else pc.from_cv(curve)


def _param_tolerance(curve: pc.PCurve) -> float:
    poly = curve.polyline()
    length = sum(math.dist(a, b) for a, b in zip(poly, poly[1:]))
    return _LEN_TOL * curve.span / max(length, 1e-9)


def crossings(curve: cv.Curve, other: pc.PCurve, ext: bool = False) -> list[Vec2]:
    """Points where a line, circle or arc crosses a spline / ellipse; ``ext`` extends a line (a long segment) or an arc (its circle)."""
    if ext and isinstance(curve, cv.Seg):
        reach = 1e4
        curve = cv.Seg(cv.lerp(curve.a, curve.b, -reach), cv.lerp(curve.a, curve.b, 1.0 + reach))
        mine: pc.PCurve = pc.from_cv(curve)
    elif ext and isinstance(curve, cv.ArcCurve):
        mine = pc.ArcPCurve(curve.c, curve.r, 0.0, cv.TWO_PI)
    else:
        mine = pc.from_cv(curve)
    return [hit.point for hit in pc.intersections(mine, other)]


def curved_cuts(sketch: Sketch, entity_id: str, curve: pc.PCurve, construction: bool) -> list[tuple[float, Vec2, str]]:
    """Crossings of the curve with every other geometry that may cut it: ``(u, point, cutter id)`` (ends excluded)."""
    tol = _param_tolerance(curve)
    found: list[tuple[float, Vec2, str]] = []
    for cutter_id, other in ops._cutters(sketch, entity_id, construction):
        other_pc = other if isinstance(other, pc.PCurve) else pc.from_cv(other)
        for hit in pc.intersections(curve, other_pc):
            u = hit.u_a
            if curve.closed:
                u %= curve.span
            elif not (tol < u < curve.span - tol):
                continue
            if any(
                abs(u - f[0]) <= tol or (curve.closed and abs(abs(u - f[0]) - curve.span) <= tol) for f in found
            ):
                continue
            found.append((u, hit.point, cutter_id))
    found.sort(key=lambda f: f[0])
    return found


# -- trim ------------------------------------------------------------------------------------------


def _neighbours(cuts: Sequence[tuple[float, Vec2, str]], tc: float, closed: bool) -> tuple[int | None, int | None]:
    """Indices of the crossing before and after parameter ``tc`` (wrapping around on a closed curve)."""
    before = [i for i, c in enumerate(cuts) if c[0] < tc]
    after = [i for i, c in enumerate(cuts) if c[0] > tc]
    lo = before[-1] if before else (len(cuts) - 1 if closed else None)
    hi = after[0] if after else (0 if closed else None)
    return lo, hi


def trim_span_curved(sketch: Sketch, entity_id: str, pos: Vec2) -> list[Vec2] | None:
    """The polyline that ``trim_at`` would remove from a spline or ellipse (None when it cannot be trimmed)."""
    entity = sketch.get(entity_id)
    curve = pcurve_of(sketch, entity_id)
    assert curve is not None
    cuts = curved_cuts(sketch, entity_id, curve, entity.construction)  # type: ignore[union-attr]
    if not cuts:
        return curve.polyline()
    tc = curve.closest(pos)
    lo, hi = _neighbours(cuts, tc, curve.closed)
    if curve.closed:
        if len(cuts) < 2:
            return None
        return curve.polyline(cuts[lo][0], cuts[hi][0])  # type: ignore[index]
    return curve.polyline(cuts[lo][0] if lo is not None else 0.0, cuts[hi][0] if hi is not None else curve.span)


def trim_curved(sketch: Sketch, entity_id: str, pos: Vec2) -> str:
    """Trim the part of a spline or ellipse near ``pos`` away, between the neighbouring crossings."""
    entity = sketch.get(entity_id)
    curve = pcurve_of(sketch, entity_id)
    assert curve is not None
    cuts = curved_cuts(sketch, entity_id, curve, entity.construction)  # type: ignore[union-attr]
    if not cuts:
        sketch.remove_entity(entity_id)
        return "刪除"
    tc = curve.closest(pos)
    lo, hi = _neighbours(cuts, tc, curve.closed)
    if isinstance(entity, Ellipse):
        _trim_ellipse(sketch, entity, curve, cuts, lo, hi)
    else:
        assert isinstance(entity, Spline)
        _trim_spline(sketch, entity, curve, cuts, lo, hi)
    return "修剪"


def _crossing_point(sketch: Sketch, cut: tuple[float, Vec2, str], avoid: Sequence[str] = ()) -> str:
    """The point at a crossing: an existing one there, else a new one on the cutter.

    Points in ``avoid`` (the defining points of an ellipse) are not reused: a partial ellipse's end is held on
    the ellipse by the solver, and one of the ellipse's own points would be held twice.
    """
    found = ops.point_near(sketch, cut[1], exclude=avoid)
    if found is not None:
        return found
    pid = sketch.add_point(*cut[1])
    ops._try_add(sketch, "point_on", [pid, cut[2]])
    return pid


def _drop_orphans(sketch: Sketch, ids: Sequence[str]) -> None:
    for pid in ids:
        ops.drop_if_orphan(sketch, pid)


def _carry_curve_constraints(sketch: Sketch, old_id: str, curve: pc.PCurve, pieces: list[tuple[float, float, str]]) -> None:
    """Re-attach the "point on" / tangent relations of a trimmed curve to the pieces that can still carry them."""
    tol = _param_tolerance(curve) * 10.0
    for c in list(sketch.constraints):
        if old_id not in c.refs:
            continue
        sketch.remove_constraint(c.id)
        if c.type == "point_on":
            point_id = c.refs[0]
            if point_id not in sketch.entities:
                continue
            u = curve.closest(ops.xy(sketch, point_id))
            for lo, hi, target in pieces:
                if lo - tol <= u <= hi + tol or (curve.closed and lo - tol <= u + curve.span <= hi + tol):
                    ops._try_add(sketch, "point_on", [point_id, target])
                    break
        elif c.type == "tangent":
            other = c.refs[1] if c.refs[0] == old_id else c.refs[0]
            if other in sketch.entities:
                for _lo, _hi, target in pieces:
                    ops._try_add(sketch, "tangent", [target, other])


def _end_tangent(curve: pc.PCurve, u: float, du: float, chord: float) -> Vec2:
    """Derivative at ``u`` of the piece of the curve that is ``du`` long (in ``u``), measured against its new ``chord``.

    That is what a pinned tangent handle has to say for the end segment of the new spline to be the same cubic
    as the part of the original one it replaces.
    """
    d = curve.deriv(u)
    scale = du / max(chord, 1e-12)
    return (d[0] * scale, d[1] * scale)


def _handle_of_point(spline: Spline, point_id: str) -> str:
    """The tangent handle of ``point_id`` when it already is a through-point of ``spline``."""
    return spline.handle_of(spline.points.index(point_id)) if point_id in spline.points else ""


def _trim_spline(
    sketch: Sketch, spline: Spline, curve: pc.PCurve, cuts: list[tuple[float, Vec2, str]], lo: int | None, hi: int | None
) -> None:
    n = len(spline.points)
    span = curve.span
    tol = _param_tolerance(curve) * 10.0
    # each kept piece: (u start, u end, start crossing or None, end crossing or None), u unwrapped (end > start)
    pieces: list[tuple[float, float, tuple[float, Vec2, str] | None, tuple[float, Vec2, str] | None]] = []
    if spline.closed:
        if len(cuts) < 2 or lo is None or hi is None or lo == hi:
            raise SketchError("封閉的雲形線至少要有兩個交點才能修剪")
        u_hi, u_lo = cuts[hi][0], cuts[lo][0]
        if u_lo <= u_hi:
            u_lo += span
        pieces.append((u_hi, u_lo, cuts[hi], cuts[lo]))
    else:
        if lo is not None:
            pieces.append((0.0, cuts[lo][0], None, cuts[lo]))
        if hi is not None:
            pieces.append((cuts[hi][0], span, cuts[hi], None))
    made: list[tuple[float, float, str]] = []
    used: set[str] = set()
    kept = _handle_derivatives(sketch, spline)
    for index, (u0, u1, start_cut, end_cut) in enumerate(pieces):
        ids: list[str] = []
        handles: list[str] = []
        pin: dict[int, float] = {}
        if start_cut is None:
            ids.append(spline.points[0])
            handles.append(spline.handle_of(0))
        else:
            ids.append(_crossing_point(sketch, start_cut))
            handles.append(_handle_of_point(spline, ids[-1]))
            pin[0] = u0
        k = int(math.floor(u0 + tol)) + 1
        while k < u1 - tol:
            ids.append(spline.points[k % n])
            handles.append(spline.handle_of(k % n))
            k += 1
        if end_cut is None:
            ids.append(spline.points[-1])
            handles.append(spline.handle_of(n - 1))
        else:
            ids.append(_crossing_point(sketch, end_cut))
            handles.append(_handle_of_point(spline, ids[-1]))
            pin[len(ids) - 1] = u1
        if len(set(ids)) < len(ids) or len(ids) < 2:
            raise SketchError("這段雲形線太短，無法修剪")
        xy = [ops.xy(sketch, i) for i in ids]
        chords = spl._chords(xy, False)
        for slot, u in pin.items():
            if handles[slot]:
                continue  # the crossing is an existing through-point that already has a handle
            if slot == 0:  # the first segment of the piece runs on to the next knot (or to the other crossing)
                du = min(math.floor(u + tol) + 1.0, u1) - u
                d = _end_tangent(curve, (u + 1e-9) % span if spline.closed else u + 1e-9, du, chords[0])
            else:
                du = u - max(math.ceil(u - tol) - 1.0, u0)
                d = _end_tangent(curve, (u - 1e-9) % span if spline.closed else u - 1e-9, du, chords[-1])
            ref = spl._reference_length(chords, slot, False)
            handles[slot] = sketch.add_point(xy[slot][0] + d[0] * ref, xy[slot][1] + d[1] * ref)
        tangents = tuple(handles) if any(handles) else ()
        used.update(ids)
        used.update(h for h in handles if h)
        if index == 0:
            sketch.replace_entity(Spline(spline.id, tuple(ids), False, tangents, spline.construction))
            made.append((u0, u1, spline.id))
        else:
            made.append((u0, u1, sketch.add_spline(ids, False, tangents, spline.construction)))
        _keep_handle_derivatives(sketch, sketch.get(made[-1][2]), kept)  # type: ignore[arg-type]
    leftovers = [p for p in (*spline.points, *(t for t in spline.tangents if t)) if p not in used]
    _carry_curve_constraints(sketch, spline.id, curve, made)
    _drop_orphans(sketch, leftovers)


def _trim_ellipse(
    sketch: Sketch, ellipse: Ellipse, curve: pc.PCurve, cuts: list[tuple[float, Vec2, str]], lo: int | None, hi: int | None
) -> None:
    span = curve.span
    base = dict(center=ellipse.center, major=ellipse.major, minor=ellipse.minor)
    if not ellipse.partial:
        if len(cuts) < 2 or lo is None or hi is None or lo == hi:
            raise SketchError("橢圓只有一個交點，無法修剪（至少要兩個交點）")
        avoid = (ellipse.center, ellipse.major, ellipse.minor)
        x_lo, x_hi = _crossing_point(sketch, cuts[lo], avoid), _crossing_point(sketch, cuts[hi], avoid)
        sketch.replace_entity(
            Ellipse(ellipse.id, **base, major_axis=ellipse.major_axis, minor_axis=ellipse.minor_axis,
                    start=x_hi, end=x_lo, construction=ellipse.construction)
        )
        u_start, u_end = cuts[hi][0], cuts[lo][0]
        if u_end <= u_start:
            u_end += span
        pieces = [(u_start, u_end, ellipse.id)]
        _carry_curve_constraints(sketch, ellipse.id, curve, pieces)
        return
    old_ends = (ellipse.start, ellipse.end)
    avoid = (ellipse.center, ellipse.major, ellipse.minor)
    made: list[tuple[float, float, str]] = []
    if lo is not None:
        x_lo = _crossing_point(sketch, cuts[lo], avoid)
        sketch.replace_entity(
            Ellipse(ellipse.id, **base, major_axis=ellipse.major_axis, minor_axis=ellipse.minor_axis,
                    start=ellipse.start, end=x_lo, construction=ellipse.construction)
        )
        made.append((0.0, cuts[lo][0], ellipse.id))
        if hi is not None:
            x_hi = _crossing_point(sketch, cuts[hi], avoid)
            other = sketch.add_ellipse(
                ellipse.center, ellipse.major, ellipse.minor, start=x_hi, end=ellipse.end, axes=False,
                construction=ellipse.construction,
            )
            made.append((cuts[hi][0], span, other))
    else:
        assert hi is not None
        x_hi = _crossing_point(sketch, cuts[hi], avoid)
        sketch.replace_entity(
            Ellipse(ellipse.id, **base, major_axis=ellipse.major_axis, minor_axis=ellipse.minor_axis,
                    start=x_hi, end=ellipse.end, construction=ellipse.construction)
        )
        made.append((cuts[hi][0], span, ellipse.id))
    _carry_curve_constraints(sketch, ellipse.id, curve, made)
    _drop_orphans(sketch, [p for p in old_ends if p in sketch.entities])


# -- extend ----------------------------------------------------------------------------------------


class _Reach(pc.PCurve):
    """The stretch of a curve beyond one of its ends, as a curve of its own (``u`` from 0 outward)."""

    def __init__(self, curve: pc.PCurve, start: float, length: float, outward: bool) -> None:
        self.curve, self.start, self.length, self.outward = curve, start, length, outward
        self.span = length
        self.samples = 48

    def _u(self, u: float) -> float:
        return self.start + u if self.outward else self.start - u

    def point(self, u: float) -> Vec2:
        return self.curve.point(self._u(u))

    def deriv(self, u: float) -> Vec2:
        d = self.curve.deriv(self._u(u))
        return d if self.outward else (-d[0], -d[1])


def extend_curved_target(sketch: Sketch, entity_id: str, pos: Vec2) -> tuple[str, Vec2, str, bool, pc.PCurve, float]:
    """Where the end of a partial ellipse / spline nearest ``pos`` would be taken to:
    ``(end point id, new position, cutter id, at_end, stretch curve, parameter of the target on the stretch)``."""
    entity = sketch.get(entity_id)
    if isinstance(entity, Ellipse) and not entity.partial:
        raise SketchError("完整的橢圓沒有端點，不能延伸")
    if isinstance(entity, Spline) and entity.closed:
        raise SketchError("封閉的雲形線沒有端點，不能延伸")
    curve = pcurve_of(sketch, entity_id)
    assert curve is not None
    at_end = curve.closest(pos) >= curve.span / 2.0
    if isinstance(entity, Ellipse):
        pid = entity.end if at_end else entity.start
        assert isinstance(curve, pc.EllipsePCurve)
        reach: pc.PCurve = _Reach(curve, curve.span if at_end else 0.0, spl.TWO_PI - curve.span, at_end)
        reach.samples = 96
    else:
        assert isinstance(entity, Spline) and isinstance(curve, pc.SplinePCurve)
        pid = entity.points[-1] if at_end else entity.points[0]
        reach = _Reach(curve, curve.span if at_end else 0.0, EXTEND_REACH, at_end)
    if ops.entity_users(sketch, pid, exclude=[entity_id]):
        raise SketchError("這個端點與其他圖元相連，無法延伸")
    tol = _param_tolerance(reach) * 10.0
    best: tuple[float, Vec2, str] | None = None
    for cutter_id, other in ops._cutters(sketch, entity_id, entity.construction):
        other_pc = other if isinstance(other, pc.PCurve) else pc.from_cv(other)
        for hit in pc.intersections(reach, other_pc):
            if hit.u_a <= tol or hit.u_a >= reach.span - (tol if isinstance(entity, Ellipse) else 0.0):
                continue
            if best is None or hit.u_a < best[0]:
                best = (hit.u_a, hit.point, cutter_id)
    if best is None:
        raise SketchError("延伸方向上沒有可以接觸的圖元")
    return pid, best[1], best[2], at_end, reach, best[0]


def extend_span_curved(sketch: Sketch, entity_id: str, pos: Vec2) -> list[Vec2] | None:
    try:
        _pid, _target, _cutter, _at_end, reach, u = extend_curved_target(sketch, entity_id, pos)
    except SketchError:
        return None
    return reach.polyline(0.0, u)


def _explicit(sketch: Sketch, spline: Spline) -> list[Vec2 | None] | None:
    if not spline.tangents:
        return None
    out: list[Vec2 | None] = []
    for pid, handle in zip(spline.points, spline.tangents):
        if handle:
            p, h = ops.xy(sketch, pid), ops.xy(sketch, handle)
            out.append((h[0] - p[0], h[1] - p[1]))
        else:
            out.append(None)
    return out


def _handle_derivatives(sketch: Sketch, spline: Spline) -> dict[str, Vec2]:
    """handle id -> the derivative (against the chord-length parameter) that handle gives its through-point now."""
    derivs = spl.spline_tangents([ops.xy(sketch, p) for p in spline.points], spline.closed, _explicit(sketch, spline))
    return {spline.handle_of(i): derivs[i] for i in range(len(spline.points)) if spline.handle_of(i)}


def _keep_handle_derivatives(sketch: Sketch, spline: Spline, derivatives: dict[str, Vec2]) -> None:
    """After points were added or removed next to them, put tangent handles back so each keeps its derivative.

    A handle is a vector that is read against the neighbouring chord lengths; when those change, the same
    vector means another tangent, so every kept handle is recomputed from the derivative it had.
    """
    pts = [ops.xy(sketch, p) for p in spline.points]
    moves: dict[str, Vec2] = {}
    for index in range(len(spline.points)):
        handle = spline.handle_of(index)
        if handle in derivatives:
            ref = spl.handle_scale(pts, spline.closed, index)
            d = derivatives[handle]
            moves[handle] = (pts[index][0] + d[0] * ref, pts[index][1] + d[1] * ref)
    if moves:
        sketch.set_geometry(points=moves)


def extend_curved(sketch: Sketch, entity_id: str, pos: Vec2) -> str:
    entity = sketch.get(entity_id)
    pid, target, cutter_id, at_end, reach, u = extend_curved_target(sketch, entity_id, pos)
    if isinstance(entity, Ellipse):
        for c in list(sketch.constraints):
            if pid in c.refs:
                sketch.remove_constraint(c.id)
        sketch.set_geometry(points={pid: target})
        ops._try_add(sketch, "point_on", [pid, cutter_id])
        return "延伸"
    assert isinstance(entity, Spline)
    curve = pcurve_of(sketch, entity_id)
    assert isinstance(curve, pc.SplinePCurve)
    old_end = len(entity.points) - 1 if at_end else 0
    sketch.add_tangent_handle(entity.id, old_end)  # pins the tangent the old end has now, so the old curve stays as it is
    entity = sketch.get(entity_id)
    assert isinstance(entity, Spline)
    x_id = ops._point_at(sketch, target, cutter_id)
    if x_id in entity.points:
        raise SketchError("延伸的目標已經是這條雲形線的點")
    u_target = (curve.span + u) if at_end else -u
    tangents = list(entity.tangents) if entity.tangents else [""] * len(entity.points)
    old_end_xy = ops.xy(sketch, entity.points[-1] if at_end else entity.points[0])
    old_index = len(entity.points) - 1 if at_end else 0
    chord = math.dist(old_end_xy, target)
    d = _end_tangent(curve, u_target, u, chord)
    handle = sketch.add_point(target[0] + d[0] * chord, target[1] + d[1] * chord)
    if at_end:
        ids = [*entity.points, x_id]
        tangents = [*tangents, handle]
    else:
        ids = [x_id, *entity.points]
        tangents = [handle, *tangents]
    kept = _handle_derivatives(sketch, entity)
    sketch.replace_entity(Spline(entity.id, tuple(ids), False, tuple(tangents), entity.construction))
    _keep_handle_derivatives(sketch, sketch.get(entity.id), kept)  # type: ignore[arg-type]
    return "延伸"


# -- offset ----------------------------------------------------------------------------------------

#: Largest distance (mm) the offset copy may be from the exact offset curve.
OFFSET_TOLERANCE = 2e-3
_OFFSET_COUNTS = (12, 16, 24, 32, 48, 64, 96, 128)


def _offset_point(curve: pc.PCurve, u: float, signed: float) -> Vec2:
    p, d = curve.point(u), curve.deriv(u)
    n = cv.left_normal(d)
    return (p[0] + signed * n[0], p[1] + signed * n[1])


def offset_side_sign(curve: pc.PCurve, side: Vec2, reverse: bool) -> int:
    """+1 / -1: the side of the direction of travel (left / right) that ``side`` is on (flipped by ``reverse``)."""
    if curve.closed:
        poly = curve.polyline()[:-1]
        left_is_inside = ops._signed_area(poly) > 0.0
        sign = 1 if left_is_inside == ops._inside_polygon(poly, side) else -1
    else:
        u = curve.closest(side)
        p, d = curve.point(u), curve.deriv(u)
        sign = 1 if cv.cross(d, cv.sub(side, p)) >= 0.0 else -1
    return -sign if reverse else sign


def offset_curve_points(curve: pc.PCurve, signed: float) -> tuple[list[Vec2], bool]:
    """Points to run a spline through so that it follows the curve offset by ``signed`` (left positive).

    Returns ``(points, closed)``. Raises ``SketchError`` when the offset curve would fold over itself.
    """
    steps = max(8, curve.samples)
    for k in range(steps + 1):
        u = curve.span * k / steps
        if 1.0 - signed * curve.curvature(u) <= 1e-3:
            raise SketchError("偏移距離太大，曲線會翻轉或自交")
    closed = curve.closed
    last: tuple[list[Vec2], pc.PCurve] | None = None
    for count in _OFFSET_COUNTS:
        us = [curve.span * k / count for k in range(count if closed else count + 1)]
        pts = [_offset_point(curve, u, signed) for u in us]
        try:
            fit = pc.SplinePCurve(spl.bezier_segments(pts, closed), closed)
        except spl.SplineError as exc:
            raise SketchError(f"偏移的結果無法成為雲形線：{exc}") from exc
        last = (pts, fit)
        worst = 0.0
        for k in range(count):
            mid = _offset_point(curve, curve.span * (k + 0.5) / count, signed)
            worst = max(worst, math.dist(mid, fit.point(fit.closest(mid))))
        if worst <= OFFSET_TOLERANCE:
            break
    assert last is not None
    return last[0], closed


def offset_curved(
    sketch: Sketch, ids: Sequence[str], distance: float, side: Vec2, *, reverse: bool = False,
    bidirectional: bool = False, construction: bool = False,
) -> list[str]:
    """Offset splines and ellipses: each becomes a spline copy ``distance`` mm away (a fixed copy, see the module doc)."""
    created: list[str] = []
    for entity_id in ids:
        entity = sketch.get(entity_id)
        curve = pcurve_of(sketch, entity_id)
        assert curve is not None
        signs = [1, -1] if bidirectional else [offset_side_sign(curve, side, reverse)]
        for sign in signs:
            pts, closed = offset_curve_points(curve, sign * distance)
            point_ids = [sketch.add_point(*p) for p in pts]
            created.append(sketch.add_spline(point_ids, closed, None, construction or entity.construction))  # type: ignore[union-attr]
    return created
