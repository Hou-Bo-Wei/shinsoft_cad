"""Solve a sketch's constraints with the SolveSpace kernel.

Converts a :class:`~shincad.sketch.model.Sketch` into a SolveSpace
``SolverSystem``, solves it and reports the outcome as a
:class:`SolveResult`. Layering: this module imports no GUI libraries;
only ``python_solvespace`` and the sketch data model.

Status semantics
----------------
- ``"empty"``: the sketch has no entities; nothing was built or solved.
- ``"ok"``: the system solved. ``dof`` is the solver-reported remaining
  degrees of freedom and is only meaningful in this state; it is ``-1`` for
  every non-ok status and ``0`` for ``"empty"``.
- ``"inconsistent"``: solver reported INCONSISTENT (contradictory or
  redundant constraints; the kernel cannot separate the two, so both map
  here). The failed solver constraints are mapped back to sketch constraint
  ids through insertion order and reported in ``conflicting``.
- ``"over_constrained"``: solver reported TOO_MANY_UNKNOWNS (tentative
  mapping; the failure-id mapping is the same as for inconsistent).
- ``"did_not_converge"``: solver reported DIDNT_CONVERGE, an unknown flag,
  or the solved values were non-finite/invalid. ``dof`` is ``-1`` unless
  the kernel itself reported DIDNT_CONVERGE, in which case it reports
  the kernel's count. ``points``/``radii`` hold
  the input values in every non-ok state.
- ``"unsupported"``: at least one constraint could not be converted.
  With the conversions below this is a safety net; it is reachable, e.g.
  a ``tangent(line, circle)`` whose line has zero length is reported as
  ``unsupported``. Supporting constraints are still solved; when that
  solve succeeds the status is promoted from ``"ok"`` to
  ``"unsupported"`` and no write-back happens even with ``apply`` True.

Tangency and point-on-arc conversion
-------------------------------------
The kernel wrapper's curve-curve tangency entry point is unreliable for
circles (it raises for circle-bearing signatures), so ``tangent`` and
``point_on`` over arcs/circles are converted into a construction the
kernel handles exactly:

- ``point_on(point, arc)``: a native ``PT_ON_CIRCLE`` against the arc
  handle (arcs are circles with a cut-away span). The arc span is not
  enforced: a point outside the drawn span still solves ``ok`` as long
  as it lies on the full circle.
- ``tangent(line, circle|arc)`` (either argument order): if an endpoint
  of the line is welded to an endpoint of the arc by a user
  ``coincident``, the kernel's own ``ARC_LINE_TANGENT`` is emitted with
  endpoint hints. If one end of the line merely sits on the arc (its
  coordinates coincide but no user constraint says so), an implicit
  ``coincident`` makes the welding explicit first. Otherwise a hidden
  construction point is placed at the foot of the perpendicular from
  the curve center onto the line's support; the point is constrained
  onto the line and onto the curve, and a radial hidden line
  (center→construction point) is made ``perpendicular`` to the line.
- ``tangent(circle|arc, circle|arc)``: two arcs sharing a touch point
  (welded by a user ``coincident`` or by coordinates alone) use the
  kernel's native ``CURVE_CURVE_TANGENT`` with endpoint hints telling it
  which ends of each arc meet; distinct touch endpoints get an implicit
  ``coincident`` first. Arcs without a shared endpoint — and every
  circle-bearing pair — use a hidden line between the two centers plus
  a hidden construction point on that line which is
  ``PT_ON_CIRCLE``-constrained to both curves. The construction point
  starts at the touch point derived from the input geometry (on the
  ``center_A → center_B`` line for external tangency, flipped to the
  opposite side when the second, larger curve contains the first). Both
  argument orders are equivalent.
- Degenerate inputs no longer raise. A tangency line of zero length is
  reported as ``unsupported``. A line whose support passes through the
  curve center still solves — the hidden construction point starts
  beside the line (rotated 90 degrees from the input direction) and the
  kernel finds the tangent configuration, reporting failure, if any, via
  ``status``/``conflicting``. Concentric curves seed the touch point in
  the +x direction and let the kernel report the conflict. Data-model
  level corruption (e.g. an arc whose three points all collapse onto one
  spot) still raises :class:`SketchSolverError`.

Splines and ellipses
--------------------
A spline (``Spline``) is only a function of its through-points and tangent-handle points, which are
ordinary solver points: nothing special is emitted for it. ``tangent(spline, line|arc|spline)`` acts at
a spline end that touches an end of the other entity and is built from the end's tangent handle: a
hidden line end-point -> handle is made parallel to the line (or to the other spline's handle line) or
perpendicular to the radius to the arc end.

An ellipse (``Ellipse``) is a function of its three points (centre, major end, minor end); the solver
keeps its axes perpendicular (a hidden ``perpendicular`` unless the sketch has one). The end points of a
partial ellipse must lie on the ellipse: that is built as a trammel of Archimedes, i.e. hidden points
A', B' that slide on the major / minor axis lines with ``|A'P| = b``, ``|PB'| = a`` and P on the line
A'B'; P then has exactly one degree of freedom, along the ellipse.

Points on splines and ellipses
------------------------------
``point_on(point, ellipse)`` reuses the trammel of the partial-ellipse end points: the point gets one degree
of freedom, along the ellipse. A spline is not an algebraic curve the kernel knows, so
``point_on(point, spline)`` is linearised: the point is held on the tangent line at the spline point
nearest to it and the solve is repeated (at most ``_CURVE_ITERATIONS`` times, each restarting from the last
result) until the point lies on the curve again. The point follows the curve; it does not pull the spline's
through-points towards itself. A dragged point that must stay on a spline or ellipse is first moved to the
nearest point of the curve.

Tangent handles
---------------
Parallel / perpendicular handle lines do not know which way the tangent points, so after a solve a handle
that would make the spline fold back at a tangent joint (see ``Sketch.folded_tangent_handles``) is mirrored
through its through-point (unless it is dragged or otherwise constrained).

Point on line
-------------
The kernel's ``PT_ON_LINE`` equation is satisfied by the geometry but still makes the solver slide the
line and the point along it (a few hundredths of a millimetre per solve: the old "drift" of sketches with
point-on-line, tangent or ellipse trammels). Every "point on a line" built here therefore uses a signed
point-line distance of 0 (``PT_LINE_DISTANCE``), which leaves a satisfied sketch exactly where it is.

Curve sizes
-----------
Radii are free variables: a circle/arc whose size is not decided by user
constraints keeps its radius as a solver unknown. ``tangent`` and
``point_on`` never decide a radius on the user's behalf; they only relate
geometry, and the solver moves the radius parameter freely.

Drag and fixed
--------------
``drag`` pins the given points at the supplied coordinates via the solver's
WHERE_DRAGGED mechanism; ``fixed`` constraints pin a point at its current
coordinates the same way. Generic two-point ``horizontal``/``vertical``
constraints participate in the same 1:1 insertion-order mapping used for
``conflicting``.

Arcs
----
SolveSpace defines an arc radius as the center→start distance and requires
center→end to match. Before any solver entity is created,
:func:`_patch_arc_radii` repairs arcs whose points violate that consistency
(degenerate start → rebuild start perpendicular to center→end; deviating end
→ project it back onto the center→start radius). An arc whose three points
all collapse onto one spot is rejected with :class:`SketchSolverError`,
unless the collapse came from this call's ``drag`` itself — dragged arcs
returning to a single spot report ``"inconsistent"`` with pre-drag values.

Known limitations
-----------------
- Solving is not idempotent: for sketches containing ``point_on(point,
  line)`` or line–curve tangency, re-solving the same already-satisfied
  constraints (``apply=True``) lets undragged geometry drift slowly along
  the kernel's null space (on the order of 0.5% of a line's length per
  solve); the UI should avoid repeated no-op solves.
- A dragged point is a hard pin: when the dragged target is infeasible
  (or fully decided by other constraints), the whole result is
  ``inconsistent`` instead of a nearest-feasible position; dragging an
  arc endpoint projects the target onto the radius.
- ``did_not_converge`` and ``over_constrained`` may report an empty
  ``conflicting``; the kernel's conflict list can be unstable for
  identical inputs.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from python_solvespace import slvs

from .errors import SketchError
from . import pcurve
from . import spline as spl
from .model import (
    _RADIUS_ABS_TOL,
    _RADIUS_REL_TOL,
    Arc,
    Circle,
    Constraint,
    Ellipse,
    Line,
    Sketch,
    Spline,
)

__all__: list[str] = ["SolveResult", "SketchSolverError", "solve_sketch"]

_ZERO_RADIUS_TOL = 1e-9
_DRAGGED_ROTATION = 1e-3
_DEGENERATE_LINE_D2 = 1e-12
_THROUGH_CENTER_TOL = 1e-9
_CONNECTED_ENDS_TOL = 1e-6
_CONCENTRIC_TOL = 1e-9
_CURVE_ITERATIONS = 12
_CURVE_GAP_TOL = 1e-8

_STATUS_BY_FLAG: Mapping[int, str] = MappingProxyType({
    0: "ok",
    1: "inconsistent",
    2: "did_not_converge",
    3: "over_constrained",
})


class SketchSolverError(SketchError):
    """Solving could not start: invalid parameter or degenerate geometry."""


@dataclass(frozen=True)
class SolveResult:
    """Outcome of one solve_sketch call.

    ``points`` maps every point id to the solved ``(x, y)`` coordinates;
    ``radii`` maps circle ids to the solved radius (arc radii follow from
    their points and are not listed; the map is empty for arc-only
    sketches). On failure radii holds every circle's input radius and
    points hold the sketch's values at call time — before the drag and
    before internal repairs. ``conflicting``/``unsupported`` contain
    sketch constraint ids.
    """

    status: str
    dof: int
    points: Mapping[str, tuple[float, float]]
    radii: Mapping[str, float]
    conflicting: tuple[str, ...]
    unsupported: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "points", MappingProxyType(dict(self.points)))
        object.__setattr__(self, "radii", MappingProxyType(dict(self.radii)))
        object.__setattr__(self, "conflicting", tuple(self.conflicting))
        object.__setattr__(self, "unsupported", tuple(self.unsupported))

    @property
    def ok(self) -> bool:
        """True when the system solved without conflicts."""
        return self.status == "ok"

    @property
    def fully_defined(self) -> bool:
        """True when solved and no degree of freedom remains."""
        return self.status == "ok" and self.dof == 0


def _check_finite_number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise SketchError(f"{what} 必須是數字，收到：{value!r}")
    try:
        result = float(value)
    except (OverflowError, ValueError, TypeError) as exc:
        raise SketchError(f"{what} 必須是有限數值，收到：{value!r}") from exc
    if not math.isfinite(result):
        raise SketchError(f"{what} 必須是有限數值，收到：{value!r}")
    return result


def _check_xy(value: Any, what: str) -> tuple[float, float]:
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise SketchError(f"{what} 必須是 (x, y) 序列，收到：{value!r}")
    x = _check_finite_number(value[0], f"{what} 的 x")
    y = _check_finite_number(value[1], f"{what} 的 y")
    return (x, y)


def _validated_drag(
    sketch: Sketch,
    drag: Mapping[str, tuple[float, float]] | None,
) -> dict[str, tuple[float, float]]:
    if drag is None:
        return {}
    if not isinstance(drag, Mapping):
        raise SketchError(f"drag 必須是「點 id → (x, y)」對應表，收到：{drag!r}")
    validated: dict[str, tuple[float, float]] = {}
    for pid, xy in drag.items():
        if not isinstance(pid, str) or not pid:
            raise SketchError(f"drag 的鍵必須是非空字串，收到：{pid!r}")
        try:
            entity = sketch.get(pid)
        except SketchError as exc:
            raise SketchSolverError(f"拖曳點 id「{pid}」無效：{exc}") from exc
        if entity.kind != "point":
            raise SketchError(f"「{pid}」是 {entity.kind}，拖曳的必須是 Point")
        validated[pid] = _check_xy(xy, f"拖曳點 {pid} 的座標")
    return validated


class _ArcCollapse(SketchSolverError):
    """A dragged move collapses an arc onto one spot.

    Carries the arc identity so ``solve_sketch`` can fall back to the
    pre-drag input instead of failing the whole solve.
    """

    def __init__(self, arc_id: str, point_ids: tuple[str, str, str]) -> None:
        center, start, end = point_ids
        super().__init__(
            f"弧 {arc_id} 的半徑接近 0（點 {center}、{start}、{end}），無法求解"
        )
        self.arc_id = arc_id
        self.point_ids = point_ids


def _patch_arc_radii(sketch: Sketch, coords: dict[str, tuple[float, float]]) -> None:
    """Make every arc radius-consistent in ``coords`` before solving.

    Raise first: fully collapsed arcs (both center→start and center→end
    near zero) cannot be represented by the solver at all.
    """
    for arc in sketch.arcs:
        c = coords[arc.center]
        s = coords[arc.start]
        e = coords[arc.end]
        rs = math.hypot(s[0] - c[0], s[1] - c[1])
        re = math.hypot(e[0] - c[0], e[1] - c[1])
        if rs <= _ZERO_RADIUS_TOL and re <= _ZERO_RADIUS_TOL:
            raise _ArcCollapse(
                arc.id, (arc.center, arc.start, arc.end)
            )
        tol = max(_RADIUS_ABS_TOL, _RADIUS_REL_TOL * max(rs, re))
        if abs(re - rs) <= tol:
            continue
        if rs <= _ZERO_RADIUS_TOL:
            ux = (e[0] - c[0]) / re
            uy = (e[1] - c[1]) / re
            coords[arc.start] = (c[0] - re * uy, c[1] + re * ux)
        else:
            if re <= _ZERO_RADIUS_TOL:
                ux = (s[0] - c[0]) / rs
                uy = (s[1] - c[1]) / rs
                new_end = (c[0] - rs * uy, c[1] + rs * ux)
            else:
                ux = (e[0] - c[0]) / re
                uy = (e[1] - c[1]) / re
                new_end = (c[0] + rs * ux, c[1] + rs * uy)
            if new_end == coords[arc.start]:
                angle = math.atan2(s[1] - c[1], s[0] - c[0]) + _DRAGGED_ROTATION
                new_end = (c[0] + rs * math.cos(angle), c[1] + rs * math.sin(angle))
            coords[arc.end] = new_end


def _perturb_parallel_angle_lines(
    sketch: Sketch,
    coords: dict[str, tuple[float, float]],
    drag_map: Mapping[str, tuple[float, float]],
) -> None:
    """Nudge the second line of a near-parallel angle pair out of the singularity.

    An angle constraint between two exactly (anti-)parallel lines has a
    degenerate initial guess for the kernel; rotating the free end of the
    second line by a tiny amount lets the solver pick a branch. Skipped
    when that end is being dragged.
    """
    for constraint in sketch.constraints:
        if constraint.type != "angle":
            continue
        l1 = sketch.get(constraint.refs[0])
        l2 = sketch.get(constraint.refs[1])
        a1 = coords[l1.p1]
        b1 = coords[l1.p2]
        a2 = coords[l2.p1]
        b2 = coords[l2.p2]
        d1 = (b1[0] - a1[0], b1[1] - a1[1])
        d2 = (b2[0] - a2[0], b2[1] - a2[1])
        n = math.hypot(*d1) * math.hypot(*d2)
        if (
            n > 0
            and abs(d1[0] * d2[1] - d1[1] * d2[0]) <= 1e-6 * n
            and l2.p2 not in drag_map
        ):
            rx = b2[0] - a2[0]
            ry = b2[1] - a2[1]
            coords[l2.p2] = (
                a2[0] + rx * math.cos(_DRAGGED_ROTATION) - ry * math.sin(_DRAGGED_ROTATION),
                a2[1] + rx * math.sin(_DRAGGED_ROTATION) + ry * math.cos(_DRAGGED_ROTATION),
            )


class _Context:
    """Owns the SolveSpace system built for one solve_sketch call."""

    def __init__(self, coords: Mapping[str, tuple[float, float]], radii: Mapping[str, float] | None = None) -> None:
        self.start_radii: Mapping[str, float] = radii or {}
        self.system = slvs.SolverSystem()
        self.wp = self.system.create_2d_base()
        # create the plane normal before set_group(1) so its three scalar
        # parameters do not inflate the group's reported dof
        self._normal: slvs.Entity = self.system.add_normal_3d(1.0, 0.0, 0.0, 0.0)
        self.system.set_group(1)
        self.coords: dict[str, tuple[float, float]] = dict(coords)
        self.points: dict[str, slvs.Entity] = {}
        self.lines: dict[str, slvs.Entity] = {}
        self.circles: dict[str, tuple[slvs.Entity, slvs.Entity]] = {}
        self.arcs: dict[str, slvs.Entity] = {}
        self.emitted_diameters: set[tuple[str, float]] = set()
        #: ellipse id -> (geometry, major axis line, minor axis line) once the ellipse support was added
        self.ellipses: dict[str, tuple[spl.EllipseGeom, Any, Any]] = {}
        #: point_on(spline) constraint id -> (nearest curve point, unit tangent there)
        self.anchors: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {}
        #: points that cannot move in this solve (dragged, fixed, model geometry)
        self.pinned: set[str] = set()

    def normal(self) -> slvs.Entity:
        assert self._normal is not None
        return self._normal

    def add_entities(self, sketch: Sketch) -> None:
        system = self.system
        wp = self.wp
        for point in sketch.points:
            x, y = self.coords[point.id]
            self.points[point.id] = system.add_point_2d(x, y, wp)
        for circle in sketch.circles:
            radius_param = system.add_distance(self.start_radii.get(circle.id, circle.radius), wp)
            handle = system.add_circle(self.normal(), self.points[circle.center], radius_param, wp)
            self.circles[circle.id] = (handle, radius_param)
        for line in sketch.lines:
            self.lines[line.id] = system.add_line_2d(
                self.points[line.p1], self.points[line.p2], wp
            )
        for arc in sketch.arcs:
            self.arcs[arc.id] = system.add_arc(
                self.normal(),
                self.points[arc.center],
                self.points[arc.start],
                self.points[arc.end],
                wp,
            )

    def apply_drag(self, drag: Mapping[str, tuple[float, float]]) -> None:
        for pid in drag:
            self.system.dragged(self.points[pid], self.wp)
            self.pinned.add(pid)


def _patch_ellipse_ends(
    sketch: Sketch, coords: dict[str, tuple[float, float]], drag_map: Mapping[str, tuple[float, float]]
) -> None:
    """Put the end points of every partial ellipse on the ellipse (the trammel starts from a consistent state)."""
    for ellipse in sketch.ellipses:
        if not ellipse.partial:
            continue
        try:
            geom = spl.EllipseGeom(coords[ellipse.center], coords[ellipse.major], coords[ellipse.minor])
        except spl.SplineError:
            continue
        for pid in (ellipse.start, ellipse.end):
            if pid not in drag_map:
                coords[pid] = geom.point(geom.param(coords[pid]))
    for constraint in sketch.constraints:
        if constraint.type != "point_on" or constraint.reference or len(constraint.refs) != 2:
            continue
        target = sketch.entities.get(constraint.refs[1])
        pid = constraint.refs[0]
        if isinstance(target, Ellipse) and pid not in drag_map:
            try:
                geom = spl.EllipseGeom(coords[target.center], coords[target.major], coords[target.minor])
            except spl.SplineError:
                continue
            coords[pid] = geom.point(geom.param(coords[pid]))


def _curve_of_entity(sketch: Sketch, entity: Any, coords: Mapping[str, tuple[float, float]]) -> pcurve.PCurve | None:
    """The spline or ellipse (as a parametric curve) at the positions ``coords``; None when it cannot be built."""
    try:
        if isinstance(entity, Spline):
            return pcurve.SplinePCurve(sketch.spline_segments(entity, coords), entity.closed)
        if isinstance(entity, Ellipse):
            geom = spl.EllipseGeom(coords[entity.center], coords[entity.major], coords[entity.minor])
            if entity.partial:
                t0 = geom.param(coords[entity.start])
                return pcurve.EllipsePCurve(geom, t0, spl.arc_sweep(t0, geom.param(coords[entity.end])))
            return pcurve.EllipsePCurve(geom, 0.0, spl.TWO_PI)
    except (SketchError, spl.SplineError, KeyError):
        return None
    return None


def _on_curve_constraints(sketch: Sketch) -> list[Constraint]:
    return [
        c for c in sketch.constraints
        if c.type == "point_on" and not c.reference and len(c.refs) == 2
        and isinstance(sketch.entities.get(c.refs[1]), (Spline, Ellipse))
    ]


def _project_curve_drags(
    sketch: Sketch, drag_map: dict[str, tuple[float, float]], coords: Mapping[str, tuple[float, float]]
) -> dict[str, tuple[float, float]]:
    """A dragged point that has to stay on a spline / ellipse is dragged to the nearest point of the curve."""
    out = dict(drag_map)
    if not out:
        return out
    moved = dict(coords)
    moved.update(drag_map)
    for constraint in _on_curve_constraints(sketch):
        pid = constraint.refs[0]
        if pid not in drag_map:
            continue
        curve = _curve_of_entity(sketch, sketch.entities[constraint.refs[1]], moved)
        if curve is not None:
            out[pid] = curve.point(curve.closest(drag_map[pid]))
    return out


def _curve_gap(sketch: Sketch, coords: Mapping[str, tuple[float, float]]) -> float:
    """The largest distance of a constrained point from its spline / ellipse."""
    gap = 0.0
    for constraint in _on_curve_constraints(sketch):
        curve = _curve_of_entity(sketch, sketch.entities[constraint.refs[1]], coords)
        pos = coords.get(constraint.refs[0])
        if curve is None or pos is None:
            continue
        p = curve.point(curve.closest(pos))
        gap = max(gap, math.hypot(p[0] - pos[0], p[1] - pos[1]))
    return gap


def _collect_pinned(ctx: "_Context", sketch: Sketch) -> None:
    ctx.pinned.update(c.refs[0] for c in sketch.constraints if c.type == "fixed" and not c.reference)
    ctx.pinned.update(p for p in sketch.external_members() if p in ctx.points)


def _pinned_point_on_curve(ctx: "_Context", sketch: Sketch, constraint: Constraint) -> bool:
    """A pinned point that already lies on its spline / ellipse needs no equation (it would only be redundant)."""
    if constraint.refs[0] not in ctx.pinned:
        return False
    curve = _curve_of_entity(sketch, sketch.entities[constraint.refs[1]], ctx.coords)
    if curve is None:
        return False
    pos = ctx.coords[constraint.refs[0]]
    p = curve.point(curve.closest(pos))
    return math.hypot(p[0] - pos[0], p[1] - pos[1]) <= 1e-6


def _prepare_anchors(ctx: "_Context", sketch: Sketch) -> None:
    for constraint in _on_curve_constraints(sketch):
        target = sketch.entities[constraint.refs[1]]
        if not isinstance(target, Spline):
            continue
        curve = _curve_of_entity(sketch, target, ctx.coords)
        if curve is None:
            continue
        u = curve.closest(ctx.coords[constraint.refs[0]])
        d = curve.deriv(u)
        norm = math.hypot(*d)
        if norm > 1e-12:
            ctx.anchors[constraint.id] = (curve.point(u), (d[0] / norm, d[1] / norm))


def _fix_folded_tangents(
    sketch: Sketch, points: dict[str, tuple[float, float]], drag_map: Mapping[str, tuple[float, float]]
) -> None:
    """Mirror tangent handles that make a spline fold back at a tangent joint (see the module docstring)."""
    for constraint in sketch.constraints:
        if constraint.type != "tangent" or constraint.reference or len(constraint.refs) != 2:
            continue
        if not any(isinstance(sketch.entities.get(r), Spline) for r in constraint.refs):
            continue
        for handle, through in sketch.folded_tangent_handles(constraint.refs[0], constraint.refs[1], points):
            if handle in drag_map or handle in sketch.external_members():
                continue
            if any(handle in other.refs for other in sketch.constraints):
                continue
            px, py = points[through]
            hx, hy = points[handle]
            points[handle] = (2.0 * px - hx, 2.0 * py - hy)


def _add_trammel(ctx: "_Context", geom: spl.EllipseGeom, major_line: Any, minor_line: Any, pid: str) -> None:
    """Hidden construction that leaves point ``pid`` exactly one degree of freedom, along the ellipse."""
    system, wp = ctx.system, ctx.wp
    length = geom.a + geom.b
    normal = (-geom.uy, geom.ux)
    t = geom.param(ctx.coords[pid])
    c = (geom.cx, geom.cy)
    a_slide = system.add_point_2d(c[0] + length * math.cos(t) * geom.ux, c[1] + length * math.cos(t) * geom.uy, wp)
    b_slide = system.add_point_2d(c[0] + length * math.sin(t) * normal[0], c[1] + length * math.sin(t) * normal[1], wp)
    rod = system.add_line_2d(a_slide, b_slide, wp)
    near = system.add_line_2d(a_slide, ctx.points[pid], wp)  # |A'P| = b
    far = system.add_line_2d(ctx.points[pid], b_slide, wp)  # |PB'| = a
    for point, line in ((a_slide, major_line), (b_slide, minor_line), (ctx.points[pid], rod)):
        system.add_constraint(int(slvs.Constraint.PT_LINE_DISTANCE), wp, 0.0, point, slvs.Entity.NONE, line, slvs.Entity.NONE)
    system.equal(near, minor_line, wp)
    system.equal(far, major_line, wp)


def _add_ellipse_support(ctx: _Context, sketch: Sketch) -> None:
    """Hidden constraints that make an ellipse an ellipse (see the module docstring)."""
    system, wp = ctx.system, ctx.wp
    external = sketch.external_members()
    squared: set[tuple[str, str, str]] = set()  # ellipses sharing their three points (trimmed pieces) need one right angle
    for ellipse in sketch.ellipses:
        try:
            geom = spl.EllipseGeom(ctx.coords[ellipse.center], ctx.coords[ellipse.major], ctx.coords[ellipse.minor])
        except spl.SplineError as exc:
            raise SketchSolverError(f"橢圓 {ellipse.id} 無法求解：{exc}") from exc
        major_line = ctx.lines.get(ellipse.major_axis) or system.add_line_2d(ctx.points[ellipse.center], ctx.points[ellipse.major], wp)
        minor_line = ctx.lines.get(ellipse.minor_axis) or system.add_line_2d(ctx.points[ellipse.center], ctx.points[ellipse.minor], wp)
        ctx.ellipses[ellipse.id] = (geom, major_line, minor_line)
        if ellipse.id in external:  # model geometry: every point is pinned already
            continue
        triple = (ellipse.center, ellipse.major, ellipse.minor)
        already = triple in squared or any(
            c.type == "perpendicular" and not c.reference and set(c.refs) == {ellipse.major_axis, ellipse.minor_axis}
            for c in sketch.constraints
        )
        if not already:
            system.perpendicular(major_line, minor_line, wp)
        squared.add(triple)
        if not ellipse.partial:
            continue
        for pid in (ellipse.start, ellipse.end):
            _add_trammel(ctx, geom, major_line, minor_line, pid)


def _tangent_spline(ctx: _Context, sketch: Sketch, refs: Sequence[str]) -> int | None:
    """Tangency of a spline end with a line, an arc or another spline, built from the tangent handles."""
    system, wp = ctx.system, ctx.wp
    try:
        contacts = sketch.spline_tangent_contacts(refs[0], refs[1])
    except SketchError:
        return None
    handle_lines: dict[str, Any] = {}
    for spline_id, index, _other_point in contacts:
        spline = sketch.get(spline_id)
        handle = spline.handle_of(index)  # type: ignore[union-attr]
        if not handle:
            return None
        handle_lines[spline_id] = system.add_line_2d(
            ctx.points[spline.points[index]], ctx.points[handle], wp  # type: ignore[union-attr]
        )
    first, second = sketch.get(refs[0]), sketch.get(refs[1])
    if first.kind == "spline" and second.kind == "spline":
        system.parallel(handle_lines[refs[0]], handle_lines[refs[1]], wp)
        return 1
    spline_id, _index, other_point = contacts[0]
    other = second if refs[0] == spline_id else first
    hl = handle_lines[spline_id]
    if other.kind == "line":
        system.parallel(hl, ctx.lines[other.id], wp)
        return 1
    assert other.kind in ("arc", "circle")
    center = ctx.coords[other.center]  # type: ignore[union-attr]
    contact = ctx.coords[other_point]
    if math.hypot(contact[0] - center[0], contact[1] - center[1]) <= _ZERO_RADIUS_TOL:
        return None
    radial = system.add_line_2d(ctx.points[other.center], ctx.points[other_point], wp)  # type: ignore[union-attr]
    system.perpendicular(hl, radial, wp)
    return 1


def _pin_externals(ctx: _Context, sketch: Sketch, drag_map: Mapping[str, tuple[float, float]]) -> None:
    """External references follow the model, not the solver: their points and radii are held fixed."""
    members = sketch.external_members()
    if not members:
        return
    # An arc already ties centre->end to centre->start, so pinning all three of its points would
    # be redundant (and inconsistent): the end stays free here and is put back after the solve.
    free_ends = {arc.end for arc in sketch.arcs if arc.id in members}
    for point in sketch.points:
        if point.id in members and point.id not in drag_map and point.id not in free_ends:
            ctx.system.dragged(ctx.points[point.id], ctx.wp)
    for circle in sketch.circles:
        if circle.id in members:
            ctx.system.diameter(ctx.circles[circle.id][0], 2.0 * circle.radius)


def _curve_radius(
    entity: Circle | Arc,
    coords: Mapping[str, tuple[float, float]],
) -> float:
    """Input radius of a circle or arc, from the (patched) coordinates."""
    if entity.kind == "circle":
        return entity.radius
    cx, cy = coords[entity.center]
    sx, sy = coords[entity.start]
    return math.hypot(sx - cx, sy - cy)


def _find_connected_arc_end(
    ctx: _Context,
    sketch: Sketch,
    arc: Arc,
    line: Line,
) -> tuple[int, int, bool] | None:
    """Find which ends of ``arc`` and ``line`` should share a point.

    Checks user ``coincident`` constraints first (returns ``welded``
    True), then falls back to comparing coordinates within
    ``_CONNECTED_ENDS_TOL`` (``welded`` False). Returns
    ``(end_of_arc, end_of_line, welded)`` with 0=start/first and
    1=end/second, or None when nothing matches.
    """
    arc_ends = (arc.start, arc.end)
    line_ends = (line.p1, line.p2)
    for constraint in sketch.constraints:
        if constraint.type != "coincident" or len(constraint.refs) != 2:
            continue
        pair = set(constraint.refs)
        for a in (0, 1):
            for b in (0, 1):
                if pair == {arc_ends[a], line_ends[b]}:
                    return (a, b, True)
    for a in (0, 1):
        for b in (0, 1):
            if _point_equal(ctx, arc_ends[a], line_ends[b]):
                return (a, b, False)
    return None


def _point_equal(ctx: _Context, pid_a: str, pid_b: str) -> bool:
    ax, ay = ctx.coords[pid_a]
    bx, by = ctx.coords[pid_b]
    return abs(ax - bx) <= _CONNECTED_ENDS_TOL and abs(ay - by) <= _CONNECTED_ENDS_TOL


def _find_connected_arc_arc_ends(
    ctx: _Context,
    sketch: Sketch,
    arc_a: Arc,
    arc_b: Arc,
) -> tuple[int, int, bool] | None:
    """Find which ends of ``arc_a`` and ``arc_b`` share a touch point.

    Checks user ``coincident`` constraints between the two arcs' endpoints
    first (returns ``welded`` True), then falls back to coordinate equality
    as reported by :func:`_point_equal` — including both arcs referencing
    the same point id, which compares trivially equal — with ``welded``
    False. Returns ``(end_a, end_b, welded)`` with 0=start and 1=end, or
    None when no shared touch point is found.
    """
    ends_a = (arc_a.start, arc_a.end)
    ends_b = (arc_b.start, arc_b.end)
    for constraint in sketch.constraints:
        if constraint.type != "coincident" or len(constraint.refs) != 2:
            continue
        pair = set(constraint.refs)
        for a in (0, 1):
            for b in (0, 1):
                if pair == {ends_a[a], ends_b[b]}:
                    return (a, b, True)
    for a in (0, 1):
        for b in (0, 1):
            if _point_equal(ctx, ends_a[a], ends_b[b]):
                return (a, b, False)
    return None


def _convert_tangent(
    ctx: _Context,
    sketch: Sketch,
    refs: Sequence[str],
    signature: tuple[str, ...],
) -> int | None:
    """Dispatch a tangent constraint over its curve kinds."""
    if "point" in signature:
        return None
    if "spline" in signature:
        return _tangent_spline(ctx, sketch, refs)
    curve_idx = next(
        (i for i, kind in enumerate(signature) if kind in ("circle", "arc")), None
    )
    if curve_idx is None:
        return None
    other_idx = 1 - curve_idx
    if signature[other_idx] == "line":
        return _tangent_line_curve(ctx, sketch, refs, curve_idx)
    if signature[other_idx] in ("circle", "arc"):
        return _tangent_curve_curve(ctx, sketch, refs)
    return None


def _curve_handle(ctx: _Context, curve_id: str, kind: str) -> Any:
    if kind == "line":
        return ctx.lines[curve_id]
    if kind == "circle":
        return ctx.circles[curve_id][0]
    if kind == "arc":
        return ctx.arcs[curve_id]
    return ctx.points[curve_id]


def _tangent_line_curve(
    ctx: _Context,
    sketch: Sketch,
    refs: Sequence[str],
    curve_idx: int,
) -> int | None:
    """Convert one line ↔ curve tangency; return emitted kernel count."""
    system = ctx.system
    wp = ctx.wp
    line_id = refs[1 - curve_idx]
    curve_id = refs[curve_idx]
    curve = sketch.get(curve_id)
    line_entity = sketch.get(line_id)
    assert line_entity.kind == "line" and curve.kind in ("circle", "arc")
    p1 = ctx.coords[line_entity.p1]  # type: ignore[union-attr]
    p2 = ctx.coords[line_entity.p2]  # type: ignore[union-attr]
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    d2 = dx * dx + dy * dy
    if d2 <= _DEGENERATE_LINE_D2:
        # no tangency can be defined; the caller reports the constraint
        # as unsupported instead of aborting the solve
        return None
    center_id: str = curve.center  # type: ignore[assignment]
    cx, cy = ctx.coords[center_id]
    cross = dx * (cy - p1[1]) - dy * (cx - p1[0])
    through_center = abs(cross) <= _THROUGH_CENTER_TOL * math.sqrt(d2)
    if curve.kind == "circle":
        connected = None
    else:
        connected = _find_connected_arc_end(
            ctx, sketch, curve, line_entity  # type: ignore[arg-type]
        )
    line_handle = ctx.lines[line_id]
    curve_handle = _curve_handle(ctx, curve_id, curve.kind)
    if connected is not None:
        arc_flag, line_flag, welded = connected
        arc_end_pid = curve.start if arc_flag == 0 else curve.end
        arc_end_h = ctx.points[arc_end_pid]
        line_end_pid = line_entity.p1 if line_flag == 0 else line_entity.p2  # type: ignore[union-attr]
        emitted = 0
        if not welded:
            system.coincident(ctx.points[line_end_pid], arc_end_h, wp)
            emitted += 1
        system.add_constraint(
            int(slvs.Constraint.ARC_LINE_TANGENT),
            wp,
            0.0,
            slvs.Entity.NONE,
            slvs.Entity.NONE,
            curve_handle,
            line_handle,
            slvs.Entity.NONE,
            slvs.Entity.NONE,
            arc_flag,
            line_flag,
        )
        return emitted + 1
    if through_center:
        # the support passes through the center: no single tangent point
        # exists yet, but this is only a bad initial estimate. Put the
        # hidden construction point beside the p1 end (input line direction
        # rotated 90 degrees) and let the solver find the tangent
        # configuration; the kernel reports the real outcome via status.
        side = (-dy, dx)
        radius_now = _curve_radius(curve, ctx.coords)
        tangent_point = (p1[0] + radius_now * side[0], p1[1] + radius_now * side[1])
    else:
        t = ((cx - p1[0]) * dx + (cy - p1[1]) * dy) / d2
        tangent_point = (p1[0] + t * dx, p1[1] + t * dy)
    tangent_h = system.add_point_2d(tangent_point[0], tangent_point[1], wp)
    center_point_h = ctx.points[center_id]
    radial_h = system.add_line_2d(center_point_h, tangent_h, wp)
    system.add_constraint(
        int(slvs.Constraint.PT_LINE_DISTANCE),
        wp,
        0.0,
        tangent_h,
        slvs.Entity.NONE,
        line_handle,
        slvs.Entity.NONE,
    )
    system.add_constraint(
        int(slvs.Constraint.PT_ON_CIRCLE),
        wp,
        0.0,
        tangent_h,
        slvs.Entity.NONE,
        curve_handle,
        slvs.Entity.NONE,
    )
    system.perpendicular(radial_h, line_handle, wp)
    return 3


def _tangent_curve_curve(
    ctx: _Context,
    sketch: Sketch,
    refs: Sequence[str],
) -> int | None:
    """Convert one curve ↔ curve tangency; return emitted kernel count.

    When both curves are arcs that share a touch point (welded via a user
    ``coincident`` or merely by coincident coordinates), the native
    ``CURVE_CURVE_TANGENT`` constraint is used with endpoint hints; two
    distinct touch endpoints additionally get an implicit ``coincident``.
    Curves without a shared endpoint (and every circle-bearing pair) fall
    back to the hidden construction-point method below.
    """
    system = ctx.system
    wp = ctx.wp
    id_a, id_b = refs[0], refs[1]
    a = sketch.get(id_a)
    b = sketch.get(id_b)
    if a.kind == "arc" and b.kind == "arc":
        connected = _find_connected_arc_arc_ends(
            ctx, sketch, a, b  # type: ignore[arg-type]
        )
        if connected is not None:
            end_a, end_b, welded = connected
            end_pid_a = a.start if end_a == 0 else a.end  # type: ignore[union-attr]
            end_pid_b = b.start if end_b == 0 else b.end  # type: ignore[union-attr]
            emitted = 0
            if not welded:
                system.coincident(ctx.points[end_pid_a], ctx.points[end_pid_b], wp)
                emitted += 1
            system.add_constraint(
                int(slvs.Constraint.CURVE_CURVE_TANGENT),
                wp,
                0.0,
                slvs.Entity.NONE,
                slvs.Entity.NONE,
                ctx.arcs[id_a],
                ctx.arcs[id_b],
                slvs.Entity.NONE,
                slvs.Entity.NONE,
                end_a,
                end_b,
            )
            return emitted + 1
    r_a = _curve_radius(a, ctx.coords)
    r_b = _curve_radius(b, ctx.coords)
    center_a, center_b = a.center, b.center  # type: ignore[misc]
    ax, ay = ctx.coords[center_a]
    bx, by = ctx.coords[center_b]
    vx = bx - ax
    vy = by - ay
    d = math.hypot(vx, vy)
    if d <= _CONCENTRIC_TOL:
        # concentric curves cannot touch; this is a real conflict, but it
        # is the solver's job to report it (status/conflicting) instead of
        # us raising. Seed the touch point in the +x direction so the
        # initial guess stays finite and the kernel can fail cleanly.
        ux, uy = 1.0, 0.0
    else:
        ux = vx / d
        uy = vy / d
    touch = (ax + r_a * ux, ay + r_a * uy)
    if d > _CONCENTRIC_TOL and d < max(r_a, r_b) and r_b > r_a:
        touch = (ax - r_a * ux, ay - r_a * uy)
    centers_h = system.add_line_2d(ctx.points[center_a], ctx.points[center_b], wp)
    touch_h = system.add_point_2d(touch[0], touch[1], wp)
    system.add_constraint(
        int(slvs.Constraint.PT_LINE_DISTANCE),
        wp,
        0.0,
        touch_h,
        slvs.Entity.NONE,
        centers_h,
        slvs.Entity.NONE,
    )
    handle_a = _curve_handle(ctx, id_a, a.kind)
    handle_b = _curve_handle(ctx, id_b, b.kind)
    system.add_constraint(
        int(slvs.Constraint.PT_ON_CIRCLE),
        wp,
        0.0,
        touch_h,
        slvs.Entity.NONE,
        handle_a,
        slvs.Entity.NONE,
    )
    system.add_constraint(
        int(slvs.Constraint.PT_ON_CIRCLE),
        wp,
        0.0,
        touch_h,
        slvs.Entity.NONE,
        handle_b,
        slvs.Entity.NONE,
    )
    return 3


def _zero_edge_distance(ctx: _Context, sketch: Sketch, constraint: Constraint, entities: list) -> int | None:  # type: ignore[type-arg]
    """Distance 0 between nearest edges is a touch: tangency (curves, curve-line) or a point on the curve.

    Built as the relation itself: two nearest-point coincidences would be a singular system."""
    refs, conditions = constraint.refs, constraint.conditions or ()
    kinds = tuple(e.kind for e in entities)
    curves = [i for i, k in enumerate(kinds) if k in ("circle", "arc")]
    if any(conditions[i] == "max" for i in curves):
        return None  # the farthest points can only touch when a curve is a point
    nearest = [i for i in curves if conditions[i] == "min"]
    if len(curves) == 2 and len(nearest) == 2:
        return _convert_tangent(ctx, sketch, refs, kinds)
    if len(curves) == 1 and kinds[1 - curves[0]] == "line":
        return _convert_tangent(ctx, sketch, refs, kinds)
    # centre/point on the other curve's edge
    if len(curves) == 2:
        edge, other = (curves[0], curves[1]) if conditions[curves[0]] == "min" else (curves[1], curves[0])
        point = ctx.points[entities[other].center]
    else:
        edge = curves[0]
        point = ctx.points[refs[1 - edge]]
    ctx.system.add_constraint(
        int(slvs.Constraint.PT_ON_CIRCLE), ctx.wp, 0.0, point, slvs.Entity.NONE,
        _curve_handle(ctx, refs[edge], kinds[edge]), slvs.Entity.NONE,
    )
    return 1


def _edge_distance(ctx: _Context, sketch: Sketch, constraint: Constraint) -> int | None:
    """Distance with a circle/arc measured at its nearest or farthest point (hidden construction).

    The measured point of each curve is a hidden point that lies on the curve and on the line through the
    two centres (curve-curve), through the curve centre and the other point (curve-point), or on the radial
    line perpendicular to the other line (curve-line). Which of the two candidates on the curve is meant
    (nearest or farthest) is decided by where the hidden point starts: on the near or the far side.
    """
    system, wp = ctx.system, ctx.wp
    refs, conditions = constraint.refs, constraint.conditions
    value = constraint.value
    if conditions is None or value is None:
        return None
    entities = [sketch.get(r) for r in refs]
    emitted = 0
    if value <= 1e-9:
        return _zero_edge_distance(ctx, sketch, constraint, entities)

    def hidden_on_curve(curve, start: tuple[float, float]):  # type: ignore[no-untyped-def]
        nonlocal emitted
        point = system.add_point_2d(start[0], start[1], wp)
        system.add_constraint(
            int(slvs.Constraint.PT_ON_CIRCLE), wp, 0.0, point, slvs.Entity.NONE,
            _curve_handle(ctx, curve.id, curve.kind), slvs.Entity.NONE,
        )
        emitted += 1
        return point

    def pt_on_line(point, line) -> None:  # type: ignore[no-untyped-def]
        nonlocal emitted
        system.add_constraint(int(slvs.Constraint.PT_LINE_DISTANCE), wp, 0.0, point, slvs.Entity.NONE, line, slvs.Entity.NONE)
        emitted += 1

    curve_indices = [i for i, e in enumerate(entities) if e.kind in ("circle", "arc")]
    if len(curve_indices) == 2:
        a, b = entities
        ca, cb = ctx.coords[a.center], ctx.coords[b.center]
        dx, dy = cb[0] - ca[0], cb[1] - ca[1]
        length = math.hypot(dx, dy)
        if length < 1e-9:
            return None  # concentric curves have no line through the centres
        u = (dx / length, dy / length)
        centre_line = system.add_line_2d(ctx.points[a.center], ctx.points[b.center], wp)
        handles = []
        for index, (curve, side) in enumerate(((a, 1.0), (b, -1.0))):
            condition = conditions[index]
            if condition == "center":
                handles.append(ctx.points[curve.center])
                continue
            radius = _curve_radius(curve, ctx.coords)
            c = ctx.coords[curve.center]
            toward = side if condition == "min" else -side  # min: the side that faces the other curve
            point = hidden_on_curve(curve, (c[0] + u[0] * radius * toward, c[1] + u[1] * radius * toward))
            pt_on_line(point, centre_line)
            handles.append(point)
        system.distance(handles[0], handles[1], value, wp)
        return emitted + 1
    index = curve_indices[0]
    curve, other = entities[index], entities[1 - index]
    condition = conditions[index]
    radius = _curve_radius(curve, ctx.coords)
    c = ctx.coords[curve.center]
    if other.kind == "point":
        t = ctx.coords[other.id]
        dx, dy = t[0] - c[0], t[1] - c[1]
        length = math.hypot(dx, dy)
        if length < 1e-9:
            return None
        u = (dx / length, dy / length)
        toward = 1.0 if condition == "min" else -1.0
        point = hidden_on_curve(curve, (c[0] + u[0] * radius * toward, c[1] + u[1] * radius * toward))
        radial = system.add_line_2d(ctx.points[curve.center], ctx.points[other.id], wp)
        pt_on_line(point, radial)
        system.distance(point, ctx.points[other.id], value, wp)
        return emitted + 1
    # a line: the nearest/farthest point lies on the radius perpendicular to it
    p1, p2 = ctx.coords[other.p1], ctx.coords[other.p2]
    ldx, ldy = p2[0] - p1[0], p2[1] - p1[1]
    d2 = ldx * ldx + ldy * ldy
    if d2 <= _DEGENERATE_LINE_D2:
        return None
    t = ((c[0] - p1[0]) * ldx + (c[1] - p1[1]) * ldy) / d2
    foot = (p1[0] + t * ldx, p1[1] + t * ldy)
    fx, fy = foot[0] - c[0], foot[1] - c[1]
    flen = math.hypot(fx, fy)
    u = (fx / flen, fy / flen) if flen > 1e-9 else (-ldy / math.sqrt(d2), ldx / math.sqrt(d2))
    toward = 1.0 if condition == "min" else -1.0
    start = (c[0] + u[0] * radius * toward, c[1] + u[1] * radius * toward)
    point = hidden_on_curve(curve, start)
    radial = system.add_line_2d(ctx.points[curve.center], point, wp)
    system.perpendicular(radial, ctx.lines[other.id], wp)
    emitted += 1
    # point-to-line distance is signed in the kernel: positive on the right of p1 -> p2
    right = (ldx * (start[1] - p1[1]) - ldy * (start[0] - p1[0])) < 0.0
    system.distance(point, ctx.lines[other.id], value if right else -value, wp)
    return emitted + 1


def _convert_constraint(
    ctx: _Context,
    sketch: Sketch,
    constraint: Constraint,
) -> int | None:
    """Convert one sketch constraint.

    Returns the number of kernel constraints emitted for grouping in the
    failure ``order`` mapping (0 when the conversion emits nothing, e.g.
    a deduplicated radius), or None when unsupported.
    """
    system = ctx.system
    wp = ctx.wp
    refs = constraint.refs
    entities = sketch.entities
    kinds: list[str] = []
    for ref in refs:
        entity = entities.get(ref)
        if entity is None:
            return None
        kinds.append(entity.kind)
    signature = tuple(kinds)

    def handle(index: int) -> slvs.Entity:
        ref = refs[index]
        kind: str = signature[index]
        if kind == "line":
            return ctx.lines[ref]
        if kind == "circle":
            return ctx.circles[ref][0]
        if kind == "arc":
            return ctx.arcs[ref]
        return ctx.points[ref]

    ctype = constraint.type
    value = constraint.value
    if constraint.reference:
        return 0  # a reference (driven) dimension only measures
    if ctype in ("hdistance", "vdistance") and value is not None and signature == ("point", "point"):
        # Projected distance without a direction entity: a helper point shares one
        # coordinate with each end, so |helper - first| is the axis-aligned distance.
        # The helper has two unknowns and gets two constraints, so dof is unchanged.
        x0, y0 = ctx.coords[refs[0]]
        x1, y1 = ctx.coords[refs[1]]
        helper = system.add_point_2d(x1 if ctype == "hdistance" else x0, y0 if ctype == "hdistance" else y1, wp)
        first_axis = slvs.Constraint.HORIZONTAL if ctype == "hdistance" else slvs.Constraint.VERTICAL
        second_axis = slvs.Constraint.VERTICAL if ctype == "hdistance" else slvs.Constraint.HORIZONTAL
        system.add_constraint(int(first_axis), wp, 0.0, handle(0), helper, slvs.Entity.NONE, slvs.Entity.NONE)
        system.add_constraint(int(second_axis), wp, 0.0, helper, handle(1), slvs.Entity.NONE, slvs.Entity.NONE)
        system.distance(handle(0), helper, value, wp)
        return 3
    if ctype == "coincident" and signature == ("point", "point"):
        system.coincident(handle(0), handle(1), wp)
        return 1
    if ctype == "point_on":
        if signature == ("point", "line"):
            # not ``coincident``: the kernel's point-on-line equation lets the whole line slide along itself
            system.add_constraint(
                int(slvs.Constraint.PT_LINE_DISTANCE), wp, 0.0, handle(0), slvs.Entity.NONE, handle(1), slvs.Entity.NONE
            )
            return 1
        if signature == ("point", "circle"):
            system.coincident(handle(0), handle(1), wp)
            return 1
        if signature == ("point", "arc"):
            system.add_constraint(
                int(slvs.Constraint.PT_ON_CIRCLE),
                wp,
                0.0,
                handle(0),
                slvs.Entity.NONE,
                handle(1),
                slvs.Entity.NONE,
            )
            return 1
        if signature in (("point", "ellipse"), ("point", "spline")) and _pinned_point_on_curve(ctx, sketch, constraint):
            return 0
        if signature == ("point", "ellipse"):
            support = ctx.ellipses.get(refs[1])
            if support is None:
                return None
            _add_trammel(ctx, support[0], support[1], support[2], refs[0])
            return 5
        if signature == ("point", "spline"):
            anchor = ctx.anchors.get(constraint.id)
            if anchor is None:
                return None
            origin, tangent = anchor
            a = system.add_point_2d(origin[0], origin[1], wp)
            b = system.add_point_2d(origin[0] + tangent[0], origin[1] + tangent[1], wp)
            system.dragged(a, wp)
            system.dragged(b, wp)
            system.add_constraint(
                int(slvs.Constraint.PT_LINE_DISTANCE), wp, 0.0, handle(0), slvs.Entity.NONE, system.add_line_2d(a, b, wp), slvs.Entity.NONE
            )
            return 3
        return None
    if ctype == "midpoint" and signature == ("point", "line"):
        system.midpoint(handle(0), handle(1), wp)
        return 1
    if ctype in ("horizontal", "vertical"):
        if signature == ("line",):
            if ctype == "horizontal":
                system.horizontal(handle(0), wp)
            else:
                system.vertical(handle(0), wp)
            return 1
        if signature == ("point", "point"):
            symbol = slvs.Constraint.HORIZONTAL if ctype == "horizontal" else slvs.Constraint.VERTICAL
            system.add_constraint(
                int(symbol), wp, 0.0, handle(0), handle(1), slvs.Entity.NONE, slvs.Entity.NONE
            )
            return 1
        return None
    if ctype == "parallel" and signature == ("line", "line"):
        system.parallel(handle(0), handle(1), wp)
        return 1
    if ctype == "perpendicular" and signature == ("line", "line"):
        system.perpendicular(handle(0), handle(1), wp)
        return 1
    if ctype == "tangent":
        emitted = _convert_tangent(ctx, sketch, refs, signature)
        if emitted is None:
            return None
        return emitted
    if ctype == "equal":
        if signature in (
            ("line", "line"),
            ("circle", "circle"),
            ("circle", "arc"),
            ("arc", "circle"),
            ("arc", "arc"),
        ):
            system.equal(handle(0), handle(1), wp)
            return 1
        return None
    if ctype == "symmetric" and signature == ("point", "point", "line"):
        system.symmetric(handle(0), handle(1), handle(2), wp)
        return 1
    if ctype == "fixed" and signature == ("point",):
        system.dragged(handle(0), wp)
        return 1
    if ctype == "distance" and value is not None:
        if signature == ("point", "line"):
            # the kernel's point-line distance is signed (positive on the right of the line); keep the side
            # the point is on now, so setting a dimension never throws the point over to the other side
            line = entities[refs[1]]
            ax, ay = ctx.coords[line.p1]  # type: ignore[union-attr]
            bx, by = ctx.coords[line.p2]  # type: ignore[union-attr]
            px, py = ctx.coords[refs[0]]
            left = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
            reach = 1e-9 * max(1.0, math.hypot(bx - ax, by - ay))
            system.distance(handle(0), handle(1), -value if left > reach else value, wp)
            return 1
        if signature == ("point", "point"):
            system.distance(handle(0), handle(1), value, wp)
            return 1
        return None
    if ctype == "edge_distance":
        return _edge_distance(ctx, sketch, constraint)
    if ctype == "angle" and value is not None and signature == ("line", "line"):
        system.angle(handle(0), handle(1), value, wp, False)
        return 1
    if ctype == "radius" and value is not None:
        if signature in (("circle",), ("arc",)):
            key = (refs[0], 2.0 * value)
            if key in ctx.emitted_diameters:
                return 0
            ctx.emitted_diameters.add(key)
            system.diameter(handle(0), 2.0 * value)
            return 1
        return None
    if ctype == "diameter" and value is not None:
        if signature in (("circle",), ("arc",)):
            key = (refs[0], value)
            if key in ctx.emitted_diameters:
                return 0
            ctx.emitted_diameters.add(key)
            system.diameter(handle(0), value)
            return 1
        return None
    return None


def _map_failures(
    failures: Sequence[int],
    order: Sequence[str | None],
) -> list[str]:
    """Map 1-based solver failure indices back to sketch constraint ids."""
    seen: set[str] = set()
    mapped: list[str] = []
    limit = len(order)
    for index in failures:
        if not 1 <= index <= limit:
            continue
        cid = order[index - 1]
        if cid is None or cid in seen:
            continue
        seen.add(cid)
        mapped.append(cid)
    return mapped


def _read_solution(
    ctx: _Context,
) -> tuple[dict[str, tuple[float, float]], dict[str, float]] | None:
    points: dict[str, tuple[float, float]] = {}
    for pid, handle in ctx.points.items():
        try:
            values = ctx.system.params(handle.params)
        except Exception:
            return None
        if len(values) != 2:
            return None
        x, y = values[0], values[1]
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        points[pid] = (x, y)
    radii: dict[str, float] = {}
    for cid, (_handle, radius_param) in ctx.circles.items():
        try:
            values = ctx.system.params(radius_param.params)
        except Exception:
            return None
        if len(values) != 1:
            return None
        radius = values[0]
        if not math.isfinite(radius) or radius <= 0.0:
            return None
        radii[cid] = radius
    return points, radii


def solve_sketch(
    sketch: Sketch,
    drag: Mapping[str, tuple[float, float]] | None = None,
    *,
    apply: bool = False,
) -> SolveResult:
    """Solve a sketch's constraints with SolveSpace.

    Args:
        sketch: the sketch to solve; its data is never modified unless
            ``apply`` is True and the solve succeeds.
        drag: mapping of point ids to target ``(x, y)`` coordinates; those
            points are pinned at the given position (WHERE_DRAGGED) while
            the rest of the geometry relaxes under the constraints.
        apply: when True and ``status`` is exactly ``"ok"``, write the
            solved coordinates and radii back into the sketch atomically
            via ``Sketch.set_geometry``. Failed or ``"unsupported"``
            results never touch the sketch.

    Returns:
        A :class:`SolveResult`; see the module docstring for the meaning
        of each field in every state.

    Raises:
        SketchSolverError: ``sketch`` is not a Sketch, ``apply`` is not a
            bool, a drag id does not exist, or a non-dragged arc fully
            collapses. A dragged arc collapsing onto one spot instead
            returns an ``inconsistent`` result holding the pre-drag
            values, because the collapse was caused by this call.
        SketchError: ``drag`` is malformed (wrong container, non-point id,
            non-finite coordinates).
    """
    if not isinstance(sketch, Sketch):
        raise SketchSolverError(f"sketch 必須是 Sketch，收到：{type(sketch).__name__}")
    if not isinstance(apply, bool):
        raise SketchSolverError(f"apply 必須是 bool，收到：{apply!r}")
    drag_map = _validated_drag(sketch, drag)
    base = {point.id: (point.x, point.y) for point in sketch.points}
    drag_map = _project_curve_drags(sketch, drag_map, base)
    result = _solve_core(sketch, drag_map, None, None)
    if result.status == "ok" and _on_curve_constraints(sketch):
        # a spline is not known to the kernel: re-linearise "point on spline" until the points lie on it
        for _ in range(_CURVE_ITERATIONS):
            if _curve_gap(sketch, result.points) <= _CURVE_GAP_TOL:
                break
            result = _solve_core(sketch, drag_map, dict(result.points), dict(result.radii))
            if result.status != "ok":
                break
    if apply and result.status == "ok":
        sketch.set_geometry(result.points, result.radii)
    return result


def _solve_core(
    sketch: Sketch,
    drag_map: dict[str, tuple[float, float]],
    start_points: Mapping[str, tuple[float, float]] | None,
    start_radii: Mapping[str, float] | None,
) -> SolveResult:
    coords: dict[str, tuple[float, float]] = {}
    for point in sketch.points:
        coords[point.id] = (point.x, point.y)
    if start_points is not None:
        coords.update(start_points)
    original_points = dict(coords)
    coords.update(drag_map)
    try:
        _patch_arc_radii(sketch, coords)
    except _ArcCollapse as collapse:
        if any(pid in drag_map for pid in collapse.point_ids):
            return SolveResult(
                "inconsistent",
                -1,
                original_points,
                {c.id: c.radius for c in sketch.circles},
                (),
                (),
            )
        raise
    _perturb_parallel_angle_lines(sketch, coords, drag_map)
    _patch_ellipse_ends(sketch, coords, drag_map)
    if not sketch.entities:
        return SolveResult("empty", 0, {}, {}, (), ())

    ctx = _Context(coords, start_radii)
    ctx.add_entities(sketch)
    ctx.apply_drag(drag_map)
    _pin_externals(ctx, sketch, drag_map)
    _collect_pinned(ctx, sketch)
    _add_ellipse_support(ctx, sketch)
    _prepare_anchors(ctx, sketch)

    order: list[str | None] = [None] * ctx.system.cons_len()
    unsupported: list[str] = []
    for constraint in sketch.constraints:
        emitted = _convert_constraint(ctx, sketch, constraint)
        if emitted is None:
            unsupported.append(constraint.id)
        else:
            order.extend([constraint.id] * emitted)

    flag = int(ctx.system.solve())
    status = _STATUS_BY_FLAG.get(flag, "did_not_converge")
    solved = _read_solution(ctx) if flag == 0 else None
    conflicting: tuple[str, ...] = ()
    if solved is None:
        if flag == 0:
            status = "did_not_converge"
        points_out: Mapping[str, tuple[float, float]] = original_points
        radii_out: Mapping[str, float] = {
            circle.id: circle.radius for circle in sketch.circles
        }
        if flag == 1:
            # the kernel reports its failure list only after extra solve
            # passes (variably, up to ~3), so retry until it appears
            for _ in range(3):
                if list(ctx.system.failures()):
                    break
                flag = int(ctx.system.solve())
            conflicting = tuple(_map_failures(ctx.system.failures(), order))
    else:
        points_out, radii_out = solved
        for arc in sketch.arcs:
            if arc.id in sketch.external_members():
                points_out[arc.end] = original_points[arc.end]
        if unsupported:
            status = "unsupported"
    dof = -1
    if flag == 0:
        try:
            dof = int(ctx.system.dof())
        except Exception:
            dof = -1
        if dof > 0:  # the free end of an external arc is not a real degree of freedom
            dof = max(0, dof - sum(1 for arc in sketch.arcs if arc.id in sketch.external_members()))
    if status == "ok":
        points_out = dict(points_out)
        _fix_folded_tangents(sketch, points_out, drag_map)
    return SolveResult(status, dof, points_out, radii_out, conflicting, tuple(unsupported))
