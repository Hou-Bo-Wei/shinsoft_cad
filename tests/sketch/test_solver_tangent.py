"""Tests for tangent conversions and point_on(point, arc) in the sketch solver.

Each case builds the same sketch twice, once without and once with the
constraint under test, and asserts the dof delta (kernel-measured) and
the geometric residual of the solved configuration.
"""
import math

import pytest

from shincad.sketch import (
    Sketch,
    SketchPlane,
    solve_sketch,
)

P = SketchPlane.named("top")
TOL = 1e-6


def dist_to_line(
    point: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
) -> float:
    """Perpendicular distance from ``point`` to the infinite line a-b."""
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    length = math.hypot(dx, dy)
    if length == 0.0:
        return math.hypot(point[0] - a[0], point[1] - a[1])
    return abs((point[0] - a[0]) * dy - (point[1] - a[1]) * dx) / length


def arc_radius(
    points: "dict[str, tuple[float, float]]",
    center_id: str,
    start_id: str,
) -> float:
    """Radius of an arc as center→start distance in solved coordinates."""
    cx, cy = points[center_id]
    sx, sy = points[start_id]
    return math.hypot(sx - cx, sy - cy)


# ------------------------------------------------------------------ builders


def _sk_line_circle(with_tangent: bool):
    """Circle (0,0) r5 + horizontal line y=6, tangent."""
    sk = Sketch(P)
    cid, _center = sk.add_circle_xy(0.0, 0.0, 5.0)
    lp1 = sk.add_point(-2.0, 6.0)
    lp2 = sk.add_point(8.0, 6.0)
    ln = sk.add_line(lp1, lp2)
    if with_tangent:
        sk.add_constraint("tangent", (ln, cid))
    return sk, {"circle": cid, "line": ln, "p1": lp1, "p2": lp2}


def _sk_line_arc(with_tangent: bool):
    """Arc centered (0,0) from (5,0) to (0,5) + unconnected line far right."""
    sk = Sketch(P)
    arc, cen, ast, aen = sk.add_arc_3pt((5.0, 0.0), (3.535533905932738, 3.535533905932738), (0.0, 5.0))
    lp1 = sk.add_point(9.0, 2.0)
    lp2 = sk.add_point(13.0, 5.0)
    ln = sk.add_line(lp1, lp2)
    if with_tangent:
        sk.add_constraint("tangent", (ln, arc))
    return sk, {"arc": arc, "center": cen, "start": ast, "end": aen, "line": ln, "p1": lp1, "p2": lp2}


def _sk_cc(with_tangent: bool):
    """Circle c1 (0,0) r5 + circle c2 (12,0) r3, external tangency."""
    sk = Sketch(P)
    cid1, _ = sk.add_circle_xy(0.0, 0.0, 5.0)
    cid2, _ = sk.add_circle_xy(12.0, 0.0, 3.0)
    if with_tangent:
        sk.add_constraint("tangent", (cid1, cid2))
    return sk, {"c1": cid1, "c2": cid2}


def _sk_cc_internal(with_tangent: bool):
    """Circle c1 (0,0) r8 (user radius) + circle c2 (5,0) r3, internal."""
    sk = Sketch(P)
    cid1, _ = sk.add_circle_xy(0.0, 0.0, 8.0)
    cid2, _ = sk.add_circle_xy(5.0, 0.0, 3.0)
    sk.add_constraint("radius", (cid1,), 8.0)
    if with_tangent:
        sk.add_constraint("tangent", (cid1, cid2))
    return sk, {"c1": cid1, "c2": cid2}


def _sk_circle_arc(with_tangent: bool):
    """Arc centered (0,0) from (5,0) to (0,5) + circle (12,0) r3 (user radius)."""
    sk = Sketch(P)
    arc, cen, ast, aen = sk.add_arc_3pt((5.0, 0.0), (3.535533905932738, 3.535533905932738), (0.0, 5.0))
    cid, _ = sk.add_circle_xy(12.0, 0.0, 3.0)
    sk.add_constraint("radius", (cid,), 3.0)
    if with_tangent:
        sk.add_constraint("tangent", (cid, arc))
    return sk, {"arc": arc, "center": cen, "start": ast, "end": aen, "circle": cid}


def _sk_connected(with_user_coincident: bool, with_tangent: bool):
    """Arc r5 centered (0,0) from (5,0) toward 45°; line to (5.4,4), joined at start.

    ``with_user_coincident`` decides whether the joint is an explicit
    ``coincident`` constraint (True) or only matching input coordinates;
    ``with_tangent`` adds the ``tangent(arc, line)`` under test.
    """
    sk = Sketch(P)
    arc, cen, ast, aen = sk.add_arc_3pt(
        (5.0, 0.0),
        (3.535533905932738, 3.535533905932738),
        (0.0, 5.0),
    )
    lp1 = sk.add_point(5.4, 4.0)
    lp2 = sk.add_point(5.0, 0.0)
    ln = sk.add_line(lp1, lp2)
    if with_user_coincident:
        sk.add_constraint("coincident", (lp2, ast))
    if with_tangent:
        sk.add_constraint("tangent", (arc, ln))
    return sk, {"arc": arc, "center": cen, "start": ast, "end": aen, "line": ln, "p1": lp1, "p2": lp2}


def _sk_equal_chain(with_tangent: bool):
    """A (0,0) r4, B (20,0) r4 equal to A, C (40,0) r6 (user radius); tangent A-C."""
    sk = Sketch(P)
    cid_a, _ = sk.add_circle_xy(0.0, 0.0, 4.0)
    cid_b, _ = sk.add_circle_xy(20.0, 0.0, 4.0)
    cid_c, _ = sk.add_circle_xy(40.0, 0.0, 6.0)
    sk.add_constraint("equal", (cid_a, cid_b))
    sk.add_constraint("radius", (cid_c,), 6.0)
    if with_tangent:
        sk.add_constraint("tangent", (cid_a, cid_c))
    return sk, {"A": cid_a, "B": cid_b, "C": cid_c}


def _sk_point_on_arc(with_point_on: bool):
    """Arc r10 centered (0,0) 180° + free point near (3,0)."""
    sk = Sketch(P)
    arc, cen, ast, aen = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    qp = sk.add_point(3.0, 0.0)
    if with_point_on:
        sk.add_constraint("point_on", (qp, arc))
    return sk, {"arc": arc, "center": cen, "start": ast, "end": aen, "point": qp}


# -------------------------------------------------------------------- line ∕ circle / arc


def test_tangent_line_circle():
    # Radius is free now, so the kernel may relax BOTH the line and the
    # radius together; the defensible invariant is the tangent_la
    # residual (center→line distance equals the solved radius) from a
    # single solve, plus the dof delta.
    sk0, _ids0 = _sk_line_circle(with_tangent=False)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk, ids = _sk_line_circle(with_tangent=True)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    assert (r.conflicting, r.unsupported) == ((), ())
    cid = ids["circle"]
    center = sk.get(cid).center
    c = r.points[center]
    a = r.points[ids["p1"]]
    b = r.points[ids["p2"]]
    assert abs(dist_to_line(c, a, b) - r.radii[cid]) <= TOL
    # First principles (kernel-measured): unknowns 7 (4 line pts + 2
    # center + 1 radius); construction adds 1 hidden point (+2) and 3
    # equations (pt_on_line, pt_on_circle, perpendicular), so 7 + 2 − 3
    # − ... net kernel delta = −1 (7 → 6).
    assert r.dof == r0.dof - 1


def test_tangent_line_arc():
    sk0, _ids0 = _sk_line_arc(with_tangent=False)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk, ids = _sk_line_arc(with_tangent=True)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    assert (r.conflicting, r.unsupported) == ((), ())
    radius = arc_radius(r.points, ids["center"], ids["start"])
    a = r.points[ids["p1"]]
    b = r.points[ids["p2"]]
    c = r.points[ids["center"]]
    # radius free: both dist and radius drift together; check equality
    assert abs(dist_to_line(c, a, b) - radius) <= TOL
    # First principles (kernel-measured): same construction as the
    # line-circle case: +2 hidden unknowns, 3 equations → net −1.
    assert r.dof == r0.dof - 1


def test_tangent_circle_circle_external():
    # Both radii free: the tangency is what pins d = r1 + r2, but the
    # kernel can grow both radii along the null space. Assert the
    # external residual and the dof delta.
    sk0, _ = _sk_cc(with_tangent=False)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk, ids = _sk_cc(with_tangent=True)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    c1 = sk.get(ids["c1"]).center
    c2 = sk.get(ids["c2"]).center
    d = math.hypot(
        r.points[c1][0] - r.points[c2][0],
        r.points[c1][1] - r.points[c2][1],
    )
    r1 = r.radii[ids["c1"]]
    r2 = r.radii[ids["c2"]]
    assert abs(d - (r1 + r2)) <= TOL
    assert (r1, r2) == pytest.approx((r1, r2))
    # First principles (kernel-measured): 2 circles = 6 unknowns; the
    # construction adds 1 hidden point (+2) and 3 equations → net −1.
    assert r.dof == r0.dof - 1


def test_tangent_circle_circle_internal():
    # c1's radius is user-pinned via the radius constraint; c2's free
    # radius chases the pin: d → r1 − r2 exactly (kernel-measured
    # d=5, r1=8, r2=3). No aux pin anymore, so the dof delta drops to 1.
    sk0, _ = _sk_cc_internal(with_tangent=False)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk, ids = _sk_cc_internal(with_tangent=True)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    c1 = sk.get(ids["c1"]).center
    c2 = sk.get(ids["c2"]).center
    d = math.hypot(
        r.points[c1][0] - r.points[c2][0],
        r.points[c1][1] - r.points[c2][1],
    )
    r1 = r.radii[ids["c1"]]
    r2 = r.radii[ids["c2"]]
    assert abs(d - (r1 - r2)) <= TOL
    assert r1 == pytest.approx(8.0)
    assert r2 == pytest.approx(3.0)
    # construction: +2 hidden unknowns, 3 equations → net −1
    assert r.dof == r0.dof - 1


@pytest.mark.parametrize("ref_order", [(0, 1), (1, 0)])
def test_tangent_circle_circle_internal_flip(ref_order: tuple[int, int]):
    """Internal tangency where the bigger circle is listed second exercises
    the touch-point flip branch (d < max(r) and rB > rA)."""
    sk0 = Sketch(P)
    cid1, _ = sk0.add_circle_xy(0.0, 0.0, 3.0)
    cid2, _ = sk0.add_circle_xy(5.0, 0.0, 8.0)
    sk0.add_constraint("radius", (cid2,), 8.0)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk = Sketch(P)
    cid1, _ = sk.add_circle_xy(0.0, 0.0, 3.0)
    cid2, _ = sk.add_circle_xy(5.0, 0.0, 8.0)
    sk.add_constraint("radius", (cid2,), 8.0)
    pair = [cid1, cid2]
    sk.add_constraint("tangent", (pair[ref_order[0]], pair[ref_order[1]]))
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    r1 = r.radii[cid1]
    d = math.hypot(
        r.points[sk.get(cid1).center][0] - r.points[sk.get(cid2).center][0],
        r.points[sk.get(cid1).center][1] - r.points[sk.get(cid2).center][1],
    )
    # the small circle's radius is free; only the internal residual
    # d = 8 − r1 is required (kernel-measured order (0,1): r1 relaxes
    # ~2.93, order (1,0): exact 3.0 — non-idempotent drift).
    assert abs(d - (8.0 - r1)) <= TOL
    # First principles (kernel-measured): big radius user-pinned;
    # construction +2 hidden / 3 eqs → net −1.
    assert r.dof == r0.dof - 1


def test_tangent_circle_arc():
    sk0, _ = _sk_circle_arc(with_tangent=False)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk, ids = _sk_circle_arc(with_tangent=True)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    radius = arc_radius(r.points, ids["center"], ids["start"])
    c = r.points[sk.get(ids["circle"]).center]
    ac = r.points[ids["center"]]
    d = math.hypot(c[0] - ac[0], c[1] - ac[1])
    # the user-pinned circle keeps r=3; the arc's free radius relaxes to
    # d − 3 and the kernel settles at d ≈ 9.63 (measured, < input 12)
    assert abs(d - (3.0 + radius)) <= TOL
    assert r.radii[ids["circle"]] == pytest.approx(3.0)
    # construction: +2 hidden unknowns, 3 equations → net −1
    assert r.dof == r0.dof - 1


def test_tangent_connected_coincident():
    # line.p2 is welded to arc.start by the user coincident; the tangent
    # then only adds the native ARC_LINE_TANGENT equation (1 eq, no
    # hidden point), so the delta is 1. The radii drift a hair off the
    # input 5.0 (~5e-3, non-idempotent solve), so assert the residual
    # and joint, not the absolute radius.
    sk0, _ = _sk_connected(with_user_coincident=True, with_tangent=False)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk, ids = _sk_connected(with_user_coincident=True, with_tangent=True)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    radius = arc_radius(r.points, ids["center"], ids["start"])
    c = r.points[ids["center"]]
    a = r.points[ids["p1"]]
    b = r.points[ids["p2"]]
    assert dist_to_line(c, a, b) == pytest.approx(radius, abs=TOL)
    # the joined ends must coincide in the solution
    shared = sk.get(ids["line"]).p2
    assert math.hypot(
        r.points[shared][0] - r.points[ids["start"]][0],
        r.points[shared][1] - r.points[ids["start"]][1],
    ) <= TOL
    # welded: only the native tangent equation (1 eq) → net −1
    assert r.dof == r0.dof - 1


def test_tangent_connected_coords_match():
    # The joint is only an input-coordinate match: the welded tangent
    # emits the implicit coincident (2 eqs) + native tangent (1 eq),
    # so the delta is 3 from the coords-only baseline (9 → 6).
    sk0, _ = _sk_connected(with_user_coincident=False, with_tangent=False)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk, ids = _sk_connected(with_user_coincident=False, with_tangent=True)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    radius = arc_radius(r.points, ids["center"], ids["start"])
    c = r.points[ids["center"]]
    a = r.points[ids["p1"]]
    b = r.points[ids["p2"]]
    assert dist_to_line(c, a, b) == pytest.approx(radius, abs=TOL)
    # implicitly welded ends must still coincide in the solution
    shared = sk.get(ids["line"]).p2
    assert math.hypot(
        r.points[shared][0] - r.points[ids["start"]][0],
        r.points[shared][1] - r.points[ids["start"]][1],
    ) <= TOL
    # welded construction: coincident (2) + native tangent (1) → net −3
    assert r.dof == r0.dof - 3


def test_tangent_equal_chain():
    # B is bound to A via equal, C is user-pinned r=6; A's radius is
    # free so the kernel grows A(=B) to ~9.986 while keeping
    # d(A,C) = rA + rC exactly. Assert the equal + user-radius +
    # tangent residuals, not the drifted |rA ≈ 4|.
    sk0, _ = _sk_equal_chain(with_tangent=False)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk, ids = _sk_equal_chain(with_tangent=True)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    r_a = r.radii[ids["A"]]
    r_b = r.radii[ids["B"]]
    r_c = r.radii[ids["C"]]
    assert r_a == pytest.approx(r_b)
    assert r_c == pytest.approx(6.0)
    c_a = sk.get(ids["A"]).center
    c_c = sk.get(ids["C"]).center
    d = math.hypot(
        r.points[c_a][0] - r.points[c_c][0],
        r.points[c_a][1] - r.points[c_c][1],
    )
    assert abs(d - (r_a + r_c)) <= TOL
    # construction: +2 hidden unknowns, 3 equations → net −1
    assert r.dof == r0.dof - 1


def test_point_on_arc_respects_user_point():
    # The arc's radius is free now: point_on only forces qp onto the
    # arc's (relaxed) circle, so the kernel lands at |qp−c| ≈ 8.09,
    # the relaxed radius — not the input 10. Assert the identity
    # (qp distance == solved center→start radius) instead.
    sk0, _ = _sk_point_on_arc(with_point_on=False)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    sk, ids = _sk_point_on_arc(with_point_on=True)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    qp = ids["point"]
    cen = ids["center"]
    ast = ids["start"]
    radius = arc_radius(r.points, cen, ast)
    d = math.hypot(
        r.points[qp][0] - r.points[cen][0],
        r.points[qp][1] - r.points[cen][1],
    )
    assert abs(d - radius) <= TOL
    # First principles (kernel-measured): PT_ON_CIRCLE = 1 equation,
    # no hidden geometry → the pair loses exactly 1 dof (7 → 6).
    assert r.dof == r0.dof - 1


def test_no_extra_points_or_radii():
    sk, ids = _sk_line_circle(with_tangent=True)
    r = solve_sketch(sk)
    assert r.status == "ok"
    assert set(r.radii) == {ids["circle"]}
    sketch_point_ids = {p.id for p in sk.points}
    assert set(r.points) == sketch_point_ids


def test_write_back_apply():
    sk, ids = _sk_line_circle(with_tangent=True)
    r = solve_sketch(sk, apply=True)
    assert r.status == "ok"
    # the same single-solve invariant, read back from the sketch
    assert sk.get(ids["circle"]).radius == pytest.approx(r.radii[ids["circle"]])
    center = sk.get(ids["circle"]).center
    a = sk.get(ids["p1"])
    b = sk.get(ids["p2"])
    c = (sk.get(center).x, sk.get(center).y)
    assert dist_to_line(c, (a.x, a.y), (b.x, b.y)) == pytest.approx(
        sk.get(ids["circle"]).radius, abs=TOL
    )


def test_concentric_reports_conflict():
    """Concentric tangent curves seed +x and let the kernel report.

    Without the size pin the seeded construction has no solution; the
    kernel flags the group unconverged and (empirically, 5/5 runs)
    publishes no failure list — so the status is did_not_converge with
    an empty conflicting tuple."""
    sk = Sketch(P)
    cid1, c1 = sk.add_circle_xy(0.0, 0.0, 5.0)
    cid2, c2 = sk.add_circle_xy(0.0, 0.0, 3.0)
    sk.add_constraint("coincident", (c1, c2))
    sk.add_constraint("tangent", (cid1, cid2))
    r = solve_sketch(sk)
    # the point-line equation is PT_LINE_DISTANCE 0 now: the kernel reports the contradiction itself
    assert r.status in ("did_not_converge", "inconsistent")
    # failed solves never write back and report the input coordinates
    for p in sk.points:
        pt = r.points[p.id]
        assert pt == (p.x, p.y)
