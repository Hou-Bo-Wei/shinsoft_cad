"""Regression tests for the free-radius (unpinned) solver behavior.

Curves' sizes are solver variables since the hidden radius pinning was
removed (task 3-2f). These tests pin down the first-principles dof
accounting and the residual invariants that hold WITHOUT relying on
radius values staying at their input: free radii drift along the null
space (non-idempotent solves), so every geometric assertion here checks
a constraint residual from a single solve, never an absolute input
value, unless a user constraint actually pins it.

All dof expectations are first-principles derivations, each confirmed
against the kernel by probes (see task report):
- point: 2, line: 4, circle: 3, arc: 5, free point 2;
- kernel-level tangency between curves of independent sizes = hidden
  construction point (+2 unknowns) with 3 equations (pt_on_line,
  pt_on_circle, perpendicular) -> net dof delta -1;
- welded arc-line tangent = native ARC_LINE_TANGENT = 1 equation
  (+ implicit coincident 2 eqs when the joint only matches coords);
- point_on(point, arc) = 1 equation (PT_ON_CIRCLE);
- radius/diameter = 1 equation; fixed/drag = 2 per point.
"""
import math

import pytest

from shincad.sketch import Sketch, SketchPlane, solve_sketch
from test_solver_tangent import TOL, arc_radius, dist_to_line

P = SketchPlane.named("top")


def _dist(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1])


def test_fixed_center_and_line_tangent_forces_free_radius_to_distance():
    """Only the radius is free: the kernel has no wiggle room, so the
    free radius is forced exactly to the center→line distance (5.0)."""
    sk = Sketch(P)
    cid, center = sk.add_circle_xy(0.0, 0.0, 5.2)
    p1 = sk.add_point(-10.0, 5.0)
    p2 = sk.add_point(10.0, 5.0)
    ln = sk.add_line(p1, p2)
    sk.add_constraint("fixed", (center,))
    sk.add_constraint("fixed", (p1,))
    sk.add_constraint("fixed", (p2,))
    sk.add_constraint("tangent", (ln, cid))
    r = solve_sketch(sk)
    assert r.status == "ok"
    c = r.points[center]
    a = r.points[p1]
    b = r.points[p2]
    assert r.radii[cid] == pytest.approx(dist_to_line(c, a, b), abs=TOL)
    assert r.radii[cid] == pytest.approx(5.0)
    # fixed line (2x fixed) + fixed center + radius: base 3 for the
    # circle (center pinned, radius free) -> 0 after tangency (1 eq)
    assert r.dof == 0


def test_fixed_center_and_line_tangent_exactly_consistent():
    """Same as above with a radius that already matches: identical dof,
    radius unchanged."""
    sk = Sketch(P)
    cid, center = sk.add_circle_xy(0.0, 0.0, 5.0)
    p1 = sk.add_point(-10.0, 5.0)
    p2 = sk.add_point(10.0, 5.0)
    ln = sk.add_line(p1, p2)
    sk.add_constraint("fixed", (center,))
    sk.add_constraint("fixed", (p1,))
    sk.add_constraint("fixed", (p2,))
    sk.add_constraint("tangent", (ln, cid))
    r = solve_sketch(sk)
    assert r.status == "ok"
    c = r.points[center]
    a = r.points[p1]
    b = r.points[p2]
    assert r.radii[cid] == pytest.approx(5.0)
    assert r.dof == 0


def test_two_thirds_pinned_cc_external_fills_free_radius():
    """d and r1 are pinned by fixed centers + radius; the free radius of
    c2 fills the gap (10 − 4 = 6), never the input 7."""
    sk = Sketch(P)
    c1id, c1 = sk.add_circle_xy(0.0, 0.0, 4.0)
    c2id, c2 = sk.add_circle_xy(10.0, 0.0, 7.0)
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("fixed", (c2,))
    sk.add_constraint("radius", (c1id,), 4.0)
    sk.add_constraint("tangent", (c1id, c2id))
    r = solve_sketch(sk)
    assert r.status == "ok"
    d = _dist(r.points[c1], r.points[c2])
    assert d == pytest.approx(10.0, abs=TOL)
    r1 = r.radii[c1id]
    r2 = r.radii[c2id]
    assert r1 == pytest.approx(4.0)
    assert abs(d - (r1 + r2)) <= TOL
    assert r2 == pytest.approx(6.0)
    # 2 fixed centers (−2 −2) + radius (−1) + free 2-circle base 6: 1 dof
    # left, closed by the tangency construction (net −1) → 0
    assert r.dof == 0


def test_circle_tangent_to_fixed_line_all_free_respects_residual():
    """Fixed horizontal line y=5 and a fullt free circle below it: the
    tangency construction net −1 leaves the radius free, so it drifts,
    but the residual |d − r| must hold from one solve."""
    sk = Sketch(P)
    cid, _center = sk.add_circle_xy(0.0, 0.0, 4.0)
    p1 = sk.add_point(-10.0, 5.0)
    p2 = sk.add_point(10.0, 5.0)
    ln = sk.add_line(p1, p2)
    sk.add_constraint("fixed", (p1,))
    sk.add_constraint("fixed", (p2,))
    sk.add_constraint("tangent", (ln, cid))
    r = solve_sketch(sk)
    assert r.status == "ok"
    center = sk.get(cid).center
    c = r.points[center]
    a = r.points[p1]
    b = r.points[p2]
    assert r.radii[cid] == pytest.approx(dist_to_line(c, a, b), abs=TOL)
    # 7 unknowns; 2 fixed endpoints + hidden construction (+2u/3eq) eat 5
    # → 2 dof remain (radius + center say), measured
    assert r.dof == 2


def test_drag_of_free_radius_circle_lands_on_support():
    """Dragging the center of a radius-free circle toward a fixed line:
    the drag (2 eq) plus the tangency construction pin everything, and
    the solved radius equals the center→line distance at the dragged
    spot (measured: drag (0,-3) → r 8.0)."""
    sk = Sketch(P)
    cid, center = sk.add_circle_xy(0.0, 0.0, 4.0)
    p1 = sk.add_point(-10.0, 5.0)
    p2 = sk.add_point(10.0, 5.0)
    ln = sk.add_line(p1, p2)
    sk.add_constraint("fixed", (p1,))
    sk.add_constraint("fixed", (p2,))
    sk.add_constraint("tangent", (ln, cid))
    r = solve_sketch(sk, {center: (0.0, -3.0)})
    assert r.status == "ok"
    c = r.points[center]
    a = r.points[p1]
    b = r.points[p2]
    assert r.radii[cid] == pytest.approx(dist_to_line(c, a, b), abs=TOL)
    assert r.radii[cid] == pytest.approx(8.0)
    assert r.dof == 0


def test_drag_center_onto_the_support_diverges_cleanly():
    """Dragging the center onto the line itself (dist 0): radius 0 has
    no valid arc, so the kernel cannot converge; no exception and no
    write-back (failed solves return input)."""
    sk = Sketch(P)
    cid, center = sk.add_circle_xy(0.0, 0.0, 4.0)
    p1 = sk.add_point(-10.0, 5.0)
    p2 = sk.add_point(10.0, 5.0)
    ln = sk.add_line(p1, p2)
    sk.add_constraint("fixed", (p1,))
    sk.add_constraint("fixed", (p2,))
    sk.add_constraint("tangent", (ln, cid))
    r = solve_sketch(sk, {center: (3.0, 5.0)})
    assert r.status == "did_not_converge"
    assert r.points[center] == (0.0, 0.0)
    assert r.radii[cid] == pytest.approx(4.0)
    for pt in r.points.values():
        assert all(math.isfinite(v) for v in pt)


def test_arc_center_start_fixed_point_on_leaves_radius_free():
    """The arc's swept span is unknowable so arc = 5 unknowns; fixed
    center + start (−2 −2) + point_on (−1) leave 2 dof, and the radius
    is among them (measured: no conflict, dof 2)."""
    sk = Sketch(P)
    arc, center, start, _end = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    qp = sk.add_point(13.0, 9.0)
    sk.add_constraint("fixed", (center,))
    sk.add_constraint("fixed", (start,))
    sk.add_constraint("point_on", (qp, arc))
    r = solve_sketch(sk)
    assert r.status == "ok"
    assert r.dof == 2
    ast = sk.get(arc).start
    radius = _dist(r.points[center], r.points[ast])
    d = _dist(r.points[qp], r.points[center])
    assert abs(d - radius) <= TOL


def test_arc_radius_constraint_conflicts_when_input_radius_differs():
    """Adding a radius(arc)=5 constraint to the above becomes
    inconsistent: the arc's end deflection is already decided by the
    fixed endpoints, and 5 ≠ 10 = |start − center| input."""
    sk = Sketch(P)
    arc, center, start, _end = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    qp = sk.add_point(13.0, 9.0)
    sk.add_constraint("fixed", (center,))
    sk.add_constraint("fixed", (start,))
    sk.add_constraint("point_on", (qp, arc))
    sk.add_constraint("radius", (arc,), 5.0)
    r = solve_sketch(sk)
    assert r.status == "inconsistent"
    assert len(r.conflicting) >= 1


def test_welded_arc_line_tangent_keeps_native_equation_only():
    """Arc (c, start) fixed + line welded to start via a user
    coincident + tangent: native tangency (1 eq), never a size pin, so
    the dof delta is 1 and the radius drifts off 10 while the residuals
    hold."""
    sk = Sketch(P)
    arc, center, start, _end = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    p1 = sk.add_point(-10.0, 10.0)
    p2 = sk.add_point(0.0, 10.0)  # == start coords
    ln = sk.add_line(p1, p2)
    sk.add_constraint("fixed", (center,))
    sk.add_constraint("fixed", (start,))
    sk.add_constraint("coincident", (p2, start))
    sk.add_constraint("tangent", (ln, arc))
    r = solve_sketch(sk)
    assert r.status == "ok"
    ast = sk.get(arc).start
    radius = _dist(r.points[center], r.points[ast])
    c = r.points[center]
    a = r.points[p1]
    b = r.points[p2]
    assert dist_to_line(c, a, b) == pytest.approx(radius, abs=TOL)
    sk0 = Sketch(P)
    a0, c0, s0, _e = sk0.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    q1 = sk0.add_point(-10.0, 10.0)
    q2 = sk0.add_point(0.0, 10.0)
    sk0.add_line(q1, q2)
    sk0.add_constraint("fixed", (c0,))
    sk0.add_constraint("fixed", (s0,))
    sk0.add_constraint("coincident", (q2, s0))
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    assert r.dof == r0.dof - 1


def test_two_edges_tangent_finds_incenter_corner():
    """Triangle (0,0) (12,0) (0,9): tangent to the two fixed legs pins
    the incenter corner spot (r, r) with the radius filling r (measured
    r = 2.5 when radius 2.5 is added; without it 1 dof stays)."""
    sk = Sketch(P)
    cid, _c = sk.add_circle_xy(4.0, 4.0, 2.0)
    e1p1 = sk.add_point(0.0, 0.0)
    e1p2 = sk.add_point(12.0, 0.0)
    l1 = sk.add_line(e1p1, e1p2)
    e2p1 = sk.add_point(0.0, 0.0)
    e2p2 = sk.add_point(0.0, 9.0)
    l2 = sk.add_line(e2p1, e2p2)
    sk.add_constraint("fixed", (e1p1,))
    sk.add_constraint("fixed", (e1p2,))
    sk.add_constraint("fixed", (e2p1,))
    sk.add_constraint("fixed", (e2p2,))
    sk.add_constraint("tangent", (l1, cid))
    sk.add_constraint("tangent", (l2, cid))
    sk.add_constraint("radius", (cid,), 2.5)
    r = solve_sketch(sk)
    assert r.status == "ok"
    center = sk.get(cid).center
    c = r.points[center]
    a = r.points[e1p1]
    b = r.points[e1p2]
    d1 = dist_to_line(c, a, b)
    assert d1 == pytest.approx(2.5, abs=TOL)
    assert r.points[center] == pytest.approx((2.5, 2.5), abs=1e-6)
    assert r.radii[cid] == pytest.approx(2.5)
    assert r.dof == 0


def test_three_edges_tangent_is_the_incircle():
    """All three edges fixed + 3 tangencies: the incircle is the unique
    solution (r = 3 for the 9-12-15 right triangle), dof 0."""
    sk = Sketch(P)
    cid, _c = sk.add_circle_xy(4.0, 4.0, 2.0)
    pts = [sk.add_point(0.0, 0.0), sk.add_point(12.0, 0.0), sk.add_point(0.0, 9.0)]
    l1 = sk.add_line(pts[0], pts[1])
    l2 = sk.add_line(pts[1], pts[2])
    l3 = sk.add_line(pts[2], pts[0])
    for pp in pts:
        sk.add_constraint("fixed", (pp,))
    for ln in (l1, l2, l3):
        sk.add_constraint("tangent", (ln, cid))
    r = solve_sketch(sk)
    assert r.status == "ok"
    center = sk.get(cid).center
    c = r.points[center]
    for (pa, pb) in (
        (r.points[pts[0]], r.points[pts[1]]),
        (r.points[pts[1]], r.points[pts[2]]),
        (r.points[pts[2]], r.points[pts[0]]),
    ):
        assert dist_to_line(c, pa, pb) == pytest.approx(3.0, abs=1e-6)
    assert r.radii[cid] == pytest.approx(3.0)
    assert r.points[center] == pytest.approx((3.0, 3.0), abs=1e-6)
    assert r.dof == 0
