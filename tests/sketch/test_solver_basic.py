"""Solve-space solver tests: all 15 constraint types, arcs, write-back, errors."""
import math

import pytest

from shincad.sketch import (
    Sketch,
    SketchError,
    SketchPlane,
    SketchSolverError,
    solve_sketch,
)
from shincad.sketch.solver import _patch_arc_radii

P = SketchPlane.named("top")
TOL = 1e-6


def xy(sk, pid):
    e = sk.get(pid)
    return (e.x, e.y)


def _dist_to_line(point, a, b):
    """Perpendicular distance from ``point`` to the infinite line a-b."""
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    length = math.hypot(dx, dy)
    if length == 0.0:
        return math.hypot(point[0] - a[0], point[1] - a[1])
    cross = (point[0] - a[0]) * dy - (point[1] - a[1]) * dx
    return abs(cross) / length


def residual(sk, r, pid):
    """Distance between the solved point and the sketch's stored point."""
    return math.hypot(r.points[pid][0] - sk.get(pid).x, r.points[pid][1] - sk.get(pid).y)


def residual_r(sk, r, cid):
    return abs(r.radii[cid] - sk.get(cid).radius)


def check_ok(sk, r, cons):
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    assert r.conflicting == () and r.unsupported == ()
    for kind, refs, want, tol in cons:
        if kind == "fixed":
            got = r.points[refs[0]]
            assert abs(got[0] - want[0]) <= tol and abs(got[1] - want[1]) <= tol
        elif kind == "coincident":
            a, b = r.points[refs[0]], r.points[refs[1]]
            assert math.hypot(a[0] - b[0], a[1] - b[1]) <= tol
        elif kind == "midpoint":
            m = r.points[refs[0]]
            e = sk.get(refs[1])
            a, b = r.points[e.p1], r.points[e.p2]
            assert abs(m[0] - (a[0] + b[0]) / 2) <= tol
            assert abs(m[1] - (a[1] + b[1]) / 2) <= tol
        elif kind == "hline":
            e = sk.get(refs[0])
            y1, y2 = r.points[e.p1][1], r.points[e.p2][1]
            assert abs(y1 - y2) <= tol
        elif kind == "vline":
            e = sk.get(refs[0])
            x1, x2 = r.points[e.p1][0], r.points[e.p2][0]
            assert abs(x1 - x2) <= tol
        elif kind == "hppt":
            assert abs(r.points[refs[0]][1] - r.points[refs[1]][1]) <= tol
        elif kind == "vppt":
            assert abs(r.points[refs[0]][0] - r.points[refs[1]][0]) <= tol
        elif kind == "distance_pp":
            a, b = r.points[refs[0]], r.points[refs[1]]
            assert abs(math.hypot(a[0] - b[0], a[1] - b[1]) - want) <= tol
        elif kind == "distance_pl":
            p = r.points[refs[0]]
            e = sk.get(refs[1])
            a, b = r.points[e.p1], r.points[e.p2]
            cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
            assert abs(abs(cross) / math.hypot(b[0] - a[0], b[1] - a[1]) - want) <= tol
        elif kind == "point_on_circle":
            c = r.points[sk.get(refs[1]).center]
            r2 = sk.get(refs[1])
            rad = r.radii.get(refs[1], r2.radius)
            d = math.hypot(p[0] - c[0], p[1] - c[1]) if (p := r.points[refs[0]]) else 0
            assert abs(d - rad) <= tol
        elif kind == "parallel":
            e1, e2 = sk.get(refs[0]), sk.get(refs[1])
            a1, a2 = r.points[e1.p1], r.points[e1.p2]
            b1, b2 = r.points[e2.p1], r.points[e2.p2]
            cross = (a2[0] - a1[0]) * (b2[1] - b1[1]) - (a2[1] - a1[1]) * (b2[0] - b1[0])
            assert abs(cross) <= TOL * max(1.0, math.hypot(a2[0] - a1[0], a2[1] - a1[1]) * math.hypot(b2[0] - b1[0], b2[1] - b1[1]))
        elif kind == "equal_lines":
            e1, e2 = sk.get(refs[0]), sk.get(refs[1])
            a = math.hypot(r.points[e1.p2][0] - r.points[e1.p1][0], r.points[e1.p2][1] - r.points[e1.p1][1])
            b = math.hypot(r.points[e2.p2][0] - r.points[e2.p1][0], r.points[e2.p2][1] - r.points[e2.p1][1])
            assert abs(a - b) <= tol
        elif kind == "equal_circles":
            assert abs(r.radii[refs[0]] - r.radii[refs[1]]) <= tol
        elif kind == "radius_c":
            assert abs(r.radii[refs[0]] - want) <= tol
        elif kind == "radius_a":
            e = sk.get(refs[0])
            c, s = r.points[e.center], r.points[e.start]
            assert abs(math.hypot(s[0] - c[0], s[1] - c[1]) - want) <= tol
        elif kind == "radius_e":
            e = sk.get(refs[0])
            c, e2 = r.points[e.center], r.points[e.end]
            assert abs(math.hypot(e2[0] - c[0], e2[1] - c[1]) - want) <= tol
        elif kind == "diameter":
            assert abs(2.0 * r.radii[refs[0]] - want) <= tol
        elif kind == "tangent_la":
            # refs = (line_id, arc_id): center-to-line distance == arc radius
            line = sk.get(refs[0])
            curve = sk.get(refs[1])
            c = r.points[curve.center]
            rad = math.hypot(
                r.points[curve.start][0] - c[0],
                r.points[curve.start][1] - c[1],
            )
            dist = _dist_to_line(
                c, r.points[line.p1], r.points[line.p2]
            )
            assert abs(dist - rad) <= tol
        elif kind == "tangent_aa":
            e1, e2 = sk.get(refs[0]), sk.get(refs[1])
            c1, c2 = r.points[e1.center], r.points[e2.center]
            r1 = math.hypot(r.points[e1.start][0] - c1[0], r.points[e1.start][1] - c1[1])
            r2 = math.hypot(r.points[e2.start][0] - c2[0], r.points[e2.start][1] - c2[1])
            d = math.hypot(c1[0] - c2[0], c1[1] - c2[1])
            assert abs(d - (r1 + r2)) <= tol
        else:
            pytest.fail(f"unknown residual kind {kind}")


# ---------------------------------------------------------------- coincident


def test_coincident_with_drag():
    sk = Sketch(P)
    o1 = sk.add_point(0.0, 0.0)
    o2 = sk.add_point(10.0, 10.0)
    sk.add_constraint("coincident", (o1, o2))
    r = solve_sketch(sk, drag={o1: (0.0, 0.0)})
    check_ok(sk, r, [("coincident", (o1, o2), None, TOL)])
    assert r.points[o2] == (0.0, 0.0)
    assert r.dof == 0


# ---------------------------------------------------------------- point_on


def test_point_on_line_and_defining_sketch_points():
    sk = Sketch(P)
    q1 = sk.add_point(0.0, 0.0)
    q2 = sk.add_point(20.0, 0.0)
    ql = sk.add_line(q1, q2)
    qp = sk.add_point(5.0, 5.0)
    sk.add_constraint("fixed", (q1,))
    sk.add_constraint("horizontal", (ql,))
    sk.add_constraint("point_on", (qp, ql))
    r = solve_sketch(sk)
    check_ok(sk, r, [("hline", (ql,), None, TOL)])
    y = r.points[qp][1]
    assert abs(y) <= TOL
    assert r.dof == 2


def test_point_on_circle():
    sk = Sketch(P)
    cc, ccen = sk.add_circle_xy(0.0, 0.0, 10.0)
    cp = sk.add_point(5.0, 5.0)
    sk.add_constraint("fixed", (ccen,))
    sk.add_constraint("radius", (cc,), 10.0)
    sk.add_constraint("point_on", (cp, cc))
    r = solve_sketch(sk)
    check_ok(sk, r, [("point_on_circle", (cp, cc), None, TOL)])
    x, y = r.points[cp]
    assert abs(math.hypot(x, y) - 10.0) <= TOL
    # circle center fixed (−2) + radius (−1) + point cp 2 dof − point_on 1 → 1
    assert r.dof == 1


# ---------------------------------------------------------------- midpoint


def test_midpoint():
    sk = Sketch(P)
    m1 = sk.add_point(0.0, 0.0)
    m2 = sk.add_point(20.0, 0.0)
    mp = sk.add_point(5.0, 5.0)
    ml = sk.add_line(m1, m2)
    sk.add_constraint("fixed", (m1,))
    sk.add_constraint("fixed", (m2,))
    sk.add_constraint("midpoint", (mp, ml))
    r = solve_sketch(sk)
    check_ok(sk, r, [("midpoint", (mp, ml), None, TOL)])
    assert r.points[mp] == (10.0, 0.0)
    assert r.dof == 0


# ------------------------------------------------------------ h/v on lines


def test_horizontal_vertical_lines_sketch():
    sk = Sketch(P)
    h1 = sk.add_point(0.0, 0.0)
    h2 = sk.add_point(10.0, 3.0)
    v1 = sk.add_point(30.0, 0.0)
    v2 = sk.add_point(33.0, 10.0)
    hl = sk.add_line(h1, h2)
    vl = sk.add_line(v1, v2)
    sk.add_constraint("horizontal", (hl,))
    sk.add_constraint("vertical", (vl,))
    sk.add_constraint("fixed", (h1,))
    sk.add_constraint("fixed", (v1,))
    r = solve_sketch(sk)
    check_ok(sk, r, [("hline", (hl,), None, TOL), ("vline", (vl,), None, TOL)])
    assert r.points[h2][1] == 0.0
    assert r.points[v2][0] == 30.0


def test_horizontal_vertical_point_pairs_sketch():
    sk = Sketch(P)
    a1 = sk.add_point(0.0, 0.0)
    a2 = sk.add_point(10.0, 3.0)
    b1 = sk.add_point(30.0, 0.0)
    b2 = sk.add_point(33.0, 10.0)
    sk.add_constraint("horizontal", (a1, a2))
    sk.add_constraint("vertical", (b1, b2))
    sk.add_constraint("fixed", (a1,))
    sk.add_constraint("fixed", (b1,))
    r = solve_sketch(sk)
    check_ok(
        sk,
        r,
        [("hppt", (a1, a2), None, TOL), ("vppt", (b1, b2), None, TOL)],
    )
    assert r.points[a2][1] == 0.0
    assert r.points[b2][0] == 30.0


# ------------------------------------------------------- parallel/perp


def test_parallel():
    sk = Sketch(P)
    r1a = sk.add_point(0.0, 0.0)
    r1b = sk.add_point(10.0, 0.0)
    r2a = sk.add_point(0.0, 10.0)
    r2b = sk.add_point(10.0, 15.0)
    ra = sk.add_line(r1a, r1b)
    rb = sk.add_line(r2a, r2b)
    sk.add_constraint("fixed", (r1a,))
    sk.add_constraint("fixed", (r1b,))
    sk.add_constraint("fixed", (r2a,))
    sk.add_constraint("parallel", (ra, rb))
    r = solve_sketch(sk)
    check_ok(sk, r, [("parallel", (ra, rb), None, TOL)])
    assert abs(r.points[r2b][1] - 10.0) <= TOL
    assert r.dof == 1


def test_perpendicular():
    sk = Sketch(P)
    r1a = sk.add_point(0.0, 0.0)
    r1b = sk.add_point(10.0, 0.0)
    r2a = sk.add_point(0.0, 10.0)
    ang = math.radians(100.0)
    r2b = sk.add_point(10.0 * math.cos(ang), 10.0 + 10.0 * math.sin(ang))
    ra = sk.add_line(r1a, r1b)
    rb = sk.add_line(r2a, r2b)
    sk.add_constraint("fixed", (r1a,))
    sk.add_constraint("fixed", (r1b,))
    sk.add_constraint("fixed", (r2a,))
    sk.add_constraint("perpendicular", (ra, rb))
    r = solve_sketch(sk)
    e2 = sk.get(rb)
    b1, b2 = r.points[e2.p1], r.points[e2.p2]
    e1 = sk.get(ra)
    a1, a2 = r.points[e1.p1], r.points[e1.p2]
    dot = (a2[0] - a1[0]) * (b2[0] - b1[0]) + (a2[1] - a1[1]) * (b2[1] - b1[1])
    assert abs(dot) <= 1e-4
    assert r.dof == 1


# ---------------------------------------------------------------- tangent


def test_tangent_arc_arc():
    sk = Sketch(P)
    c1 = sk.add_point(0.0, 0.0)
    s1 = sk.add_point(40.0, 0.0)
    e1 = sk.add_point(0.0, 40.0)
    aa1 = sk.add_arc(c1, s1, e1)
    c2 = sk.add_point(60.0, 0.0)
    s2 = sk.add_point(40.0, 0.0)
    e2 = sk.add_point(60.0, 20.0)
    aa2 = sk.add_arc(c2, s2, e2)
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("radius", (aa2,), 20.0)
    sk.add_constraint("tangent", (aa1, aa2))
    r = solve_sketch(sk)
    check_ok(
        sk,
        r,
        [("tangent_aa", (aa1, aa2), None, TOL), ("radius_a", (aa2,), 20.0, TOL)],
    )
    r1 = math.hypot(r.points[s1][0] - r.points[c1][0], r.points[s1][1] - r.points[c1][1])
    assert abs(r1 - 40.0) <= TOL
    # two free arcs hold 5 dof each (center 2, radius 1, two endpoint
    # angles); fixed c1 -2, diameter aa2 -1, the implicit coincident that
    # joins the coordinate-equal touch ends -2, and the native
    # CURVE_CURVE_TANGENT -3 (endpoint coincidence 2 + direction 1) -> 4
    assert r.dof == 4
    assert (r.conflicting, r.unsupported) == ((), ())


def test_tangent_arc_arc_welded_ok():
    """Welded arc-arc tangent goes through the native kernel constraint.

    A user ``coincident`` between the touch endpoints selects the native
    ``CURVE_CURVE_TANGENT`` path with endpoint hints (no auxiliary touch
    point, no hidden radius pin). The kernel false negative this pair
    used to trigger with the aux construction (INCONSISTENT on an exact
    solution; raw-kernel probes 2026-11) no longer reproduces.
    """
    sk = Sketch(P)
    c1 = sk.add_point(0.0, 0.0)
    s1 = sk.add_point(40.0, 0.0)
    e1 = sk.add_point(0.0, 40.0)
    aa1 = sk.add_arc(c1, s1, e1)
    c2 = sk.add_point(60.0, 0.0)
    s2 = sk.add_point(40.0, 0.0)
    e2 = sk.add_point(60.0, 20.0)
    aa2 = sk.add_arc(c2, s2, e2)
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("coincident", (s1, s2))
    sk.add_constraint("radius", (aa2,), 20.0)
    sk.add_constraint("tangent", (aa1, aa2))
    r = solve_sketch(sk)
    assert r.status == "ok"
    # 10 point params - (fixed c1: 2 + user coincident: 2 + diameter
    # aa2: 1 + native CURVE_CURVE_TANGENT: 3) = 4
    assert r.dof == 4
    assert (r.conflicting, r.unsupported) == ((), ())
    r1 = math.hypot(r.points[s1][0] - r.points[c1][0], r.points[s1][1] - r.points[c1][1])
    r2 = math.hypot(r.points[s2][0] - r.points[c2][0], r.points[s2][1] - r.points[c2][1])
    assert abs(r1 - 40.0) <= TOL
    assert abs(r2 - 20.0) <= TOL
    center_d = math.hypot(
        r.points[c2][0] - r.points[c1][0], r.points[c2][1] - r.points[c1][1]
    )
    assert abs(center_d - (r1 + r2)) <= TOL


def test_tangent_line_arc():
    # Radius is free now: fix the line so tangency has a definite answer
    # (radius must relax to the center→line distance), then check the
    # tangent_la residual from the same solution.
    sk = Sketch(P)
    c0 = sk.add_point(0.0, 0.0)
    s0 = sk.add_point(20.0, 0.0)
    e0 = sk.add_point(0.0, 20.0)
    arc = sk.add_arc(c0, s0, e0)
    t1 = sk.add_point(30.0, 0.0)
    t2 = sk.add_point(30.0, 10.0)
    tln = sk.add_line(t1, t2)
    sk.add_constraint("fixed", (t1,))
    sk.add_constraint("fixed", (t2,))
    sk.add_constraint("tangent", (tln, arc))
    r = solve_sketch(sk)
    assert r.status == "ok"
    check_ok(sk, r, [("tangent_la", (tln, arc), None, TOL)])
    # First principles: 10 point params − fixed line (2×2) − tangent
    # construction (3 eqs, +2 hidden unknowns folded in) = center (2)
    # + start (2) + end (2) span dof drift = 4? Kernel-measured: 4.
    assert r.dof == 4


# ---------------------------------------------------------------- equal


def test_equal_lines():
    sk = Sketch(P)
    e1a = sk.add_point(0.0, 0.0)
    e1b = sk.add_point(10.0, 0.0)
    e2a = sk.add_point(0.0, 20.0)
    e2b = sk.add_point(30.0, 20.0)
    ea = sk.add_line(e1a, e1b)
    eb = sk.add_line(e2a, e2b)
    sk.add_constraint("fixed", (e1a,))
    sk.add_constraint("fixed", (e1b,))
    sk.add_constraint("fixed", (e2a,))
    sk.add_constraint("horizontal", (eb,))
    sk.add_constraint("equal", (ea, eb))
    r = solve_sketch(sk)
    check_ok(sk, r, [("equal_lines", (ea, eb), None, TOL)])
    assert abs(r.points[e2b][0] - 10.0) <= TOL


def test_equal_circles():
    sk = Sketch(P)
    k1, _k1c = sk.add_circle_xy(0.0, 0.0, 10.0)
    k2, _k2c = sk.add_circle_xy(50.0, 0.0, 30.0)
    sk.add_constraint("radius", (k1,), 10.0)
    sk.add_constraint("equal", (k1, k2))
    r = solve_sketch(sk)
    check_ok(sk, r, [("equal_circles", (k1, k2), None, TOL)])
    assert r.radii[k2] == pytest.approx(10.0)


# ---------------------------------------------------------------- symmetric


def test_symmetric_points_about_line():
    sk = Sketch(P)
    s0 = sk.add_point(0.0, 0.0)
    s1 = sk.add_point(0.0, 10.0)
    sl = sk.add_line(s0, s1)
    sp1 = sk.add_point(10.0, 0.0)
    sp2 = sk.add_point(30.0, 0.0)
    sk.add_constraint("fixed", (s0,))
    sk.add_constraint("fixed", (s1,))
    sk.add_constraint("fixed", (sp1,))
    sk.add_constraint("symmetric", (sp1, sp2, sl))
    r = solve_sketch(sk)
    check_ok(sk, r, [("hppt", (s0, sp2), None, TOL)])
    assert r.points[sp2] == pytest.approx((-10.0, 0.0))
    assert r.status == "ok"


# ---------------------------------------------------------------- fixed


def test_fixed_pins_point():
    sk = Sketch(P)
    f1 = sk.add_point(3.0, 4.0)
    f2 = sk.add_point(30.0, 40.0)
    sk.add_constraint("fixed", (f1,))
    sk.add_constraint("fixed", (f2,))
    r = solve_sketch(sk)
    check_ok(sk, r, [("fixed", (f1,), (3.0, 4.0), TOL), ("fixed", (f2,), (30.0, 40.0), TOL)])
    assert r.dof == 0


# ---------------------------------------------------------------- distance


def test_distance_point_point():
    sk = Sketch(P)
    d1 = sk.add_point(0.0, 0.0)
    d2 = sk.add_point(9.0, 2.0)
    sk.add_constraint("fixed", (d1,))
    sk.add_constraint("distance", (d1, d2), 50.0)
    r = solve_sketch(sk)
    check_ok(sk, r, [("distance_pp", (d1, d2), 50.0, TOL)])
    assert r.dof == 1


def test_distance_point_line():
    sk = Sketch(P)
    d1 = sk.add_point(0.0, 0.0)
    d2 = sk.add_point(20.0, 0.0)
    dp = sk.add_point(5.0, 3.0)
    dl = sk.add_line(d1, d2)
    sk.add_constraint("fixed", (d1,))
    sk.add_constraint("fixed", (d2,))
    sk.add_constraint("distance", (dp, dl), 8.0)
    r = solve_sketch(sk)
    check_ok(sk, r, [("distance_pl", (dp, dl), 8.0, TOL)])
    assert r.points[dp] == pytest.approx((5.0, 8.0))  # stays on the side it was on (above the line)
    below = sk.add_point(5.0, -3.0)
    sk.add_constraint("distance", (below, dl), 8.0)
    r = solve_sketch(sk)
    assert r.status == "ok" and r.points[below] == pytest.approx((5.0, -8.0))


# ---------------------------------------------------------------- angle


def test_angle_non_oriented():
    sk = Sketch(P)
    v = sk.add_point(0.0, 0.0)
    a1 = sk.add_point(10.0, 0.0)
    a2 = sk.add_point(10.0 * math.cos(math.radians(30.0)), 10.0 * math.sin(math.radians(30.0)))
    g1 = sk.add_line(v, a1)
    g2 = sk.add_line(v, a2)
    sk.add_constraint("fixed", (v,))
    sk.add_constraint("fixed", (a1,))
    sk.add_constraint("angle", (g1, g2), 60.0)
    r = solve_sketch(sk)
    e2 = sk.get(g2)
    assert r.status == "ok"
    ang = math.degrees(
        math.atan2(r.points[e2.p2][1] - r.points[e2.p1][1], r.points[e2.p2][0] - r.points[e2.p1][0])
    )
    assert ang % 360.0 == pytest.approx(60.0, abs=1e-4)
    assert r.dof == 1


# ------------------------------------------------------- radius/diameter


def test_radius_circle():
    sk = Sketch(P)
    rc, rcc = sk.add_circle_xy(0.0, 0.0, 10.0)
    sk.add_constraint("fixed", (rcc,))
    sk.add_constraint("radius", (rc,), 30.0)
    r = solve_sketch(sk)
    check_ok(sk, r, [("radius_c", (rc,), 30.0, TOL)])
    # circle center fixed (−2) + radius (−1) leaves 0 dof
    assert r.dof == 0


def test_diameter_circle():
    sk = Sketch(P)
    dc, dcc = sk.add_circle_xy(0.0, 0.0, 10.0)
    sk.add_constraint("fixed", (dcc,))
    sk.add_constraint("diameter", (dc,), 80.0)
    r = solve_sketch(sk)
    check_ok(sk, r, [("diameter", (dc,), 80.0, TOL)])
    assert r.radii[dc] == pytest.approx(40.0)
    # circle center fixed (−2) + diameter (−1) leaves 0 dof
    assert r.dof == 0


def test_radius_arc_endpoints_repaired():
    sk = Sketch(P)
    arc_id, cen, ast, aen = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    sk.add_constraint("fixed", (cen,))
    sk.add_constraint("radius", (arc_id,), 25.0)
    r = solve_sketch(sk)
    check_ok(sk, r, [("radius_a", (arc_id,), 25.0, TOL), ("radius_e", (arc_id,), 25.0, TOL)])
    assert r.points[cen] == (0.0, 0.0)
    assert r.points[ast] == pytest.approx((25.0, 0.0), abs=TOL)
    assert r.points[aen] == pytest.approx((-25.0, 0.0), abs=TOL)
    # arc: 3 points × 2 − center fixed (−2) − radius (−1) leaves 2 dof
    assert r.dof == 2


# ------------------------------------------------------------------ rectangle


def test_rectangle_fully_defined():
    sk = Sketch(P)
    ids = sk.add_rectangle(0.0, 0.0, 20.0, 4.0)
    sk.add_constraint("fixed", (ids.p1,))
    sk.add_constraint("distance", (ids.p1, ids.p2), 20.0)
    sk.add_constraint("distance", (ids.p1, ids.p4), 4.0)
    r = solve_sketch(sk)
    assert r.status == "ok"
    assert r.dof == 0 and r.fully_defined
    assert r.points[ids.p1] == pytest.approx((0.0, 0.0), abs=TOL)
    assert r.points[ids.p2] == pytest.approx((20.0, 0.0), abs=TOL)
    assert r.points[ids.p3] == pytest.approx((20.0, 4.0), abs=TOL)
    assert r.points[ids.p4] == pytest.approx((0.0, 4.0), abs=TOL)


def test_rectangle_under_constrained_dof_two():
    sk = Sketch(P)
    ids = sk.add_rectangle(0.0, 0.0, 20.0, 4.0)
    sk.add_constraint("distance", (ids.p1, ids.p2), 20.0)
    sk.add_constraint("distance", (ids.p1, ids.p4), 4.0)
    r = solve_sketch(sk)
    assert r.status == "ok"
    assert r.dof == 2
    assert not r.fully_defined


def test_drag_rectangle_moves_free_geometry():
    sk = Sketch(P)
    ids = sk.add_rectangle(0.0, 0.0, 20.0, 4.0)
    # add_rectangle auto-adds the 4 h/v edge constraints, so the rect is rigid
    r = solve_sketch(sk, drag={ids.p1: (30.0, 12.0)})
    assert r.status == "ok"
    assert r.points[ids.p1] == pytest.approx((30.0, 12.0), abs=TOL)
    assert r.points[ids.p2] == pytest.approx((20.0, 12.0), abs=TOL)
    assert r.points[ids.p3] == pytest.approx((20.0, 4.0), abs=TOL)
    assert r.points[ids.p4] == pytest.approx((30.0, 4.0), abs=TOL)


def test_apply_writeback_and_roundtrip():
    sk = Sketch(P)
    w1 = sk.add_point(0.0, 0.0)
    w2 = sk.add_point(100.0, 10.0)
    wl = sk.add_line(w1, w2)
    sk.add_constraint("fixed", (w1,))
    sk.add_constraint("horizontal", (wl,))
    before = xy(sk, w2)
    r = solve_sketch(sk, apply=True)
    assert r.status == "ok"
    assert xy(sk, w2) == pytest.approx((100.0, 0.0), abs=1e-9)
    assert xy(sk, w2) != before
    sk2 = Sketch.from_dict(sk.to_dict())
    assert xy(sk2, w2) == pytest.approx((100.0, 0.0), abs=1e-9)
    assert len(sk2.constraints) == 2


def test_apply_false_does_not_write_back():
    sk = Sketch(P)
    w1 = sk.add_point(0.0, 0.0)
    w2 = sk.add_point(100.0, 10.0)
    wl = sk.add_line(w1, w2)
    sk.add_constraint("fixed", (w1,))
    sk.add_constraint("horizontal", (wl,))
    before = (xy(sk, w1), xy(sk, w2))
    r = solve_sketch(sk, apply=False)
    assert r.status == "ok"
    assert (xy(sk, w1), xy(sk, w2)) == before
    assert r.points[w2] == pytest.approx((100.0, 0.0))


# --------------------------------------------------------------------- arcs


def test_arc_patch_start_collapsed_toward_center():
    sk = Sketch(P)
    arc, acen, ast, aen = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    cen = xy(sk, acen)
    r = solve_sketch(sk, drag={ast: cen})
    assert r.status == "ok"
    c, s, e = r.points[acen], r.points[ast], r.points[aen]
    rs = math.hypot(s[0] - c[0], s[1] - c[1])
    re_ = math.hypot(e[0] - c[0], e[1] - c[1])
    assert abs(rs - re_) <= 1e-6
    assert rs == pytest.approx(10.0, abs=1e-6)
    assert r.points[acen] == (0.0, 0.0)


def test_arc_patch_end_drifts_off_radius():
    sk = Sketch(P)
    arc, acen, ast, aen = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    r = solve_sketch(sk, drag={aen: (25.0, 2.0)})
    assert r.status == "ok"
    c, s, e = r.points[acen], r.points[ast], r.points[aen]
    assert abs(math.hypot(s[0] - c[0], s[1] - c[1]) - 10.0) <= 1e-6
    assert abs(math.hypot(e[0] - c[0], e[1] - c[1]) - 10.0) <= 1e-6
    assert e != (25.0, 2.0)


def test_arc_radius_constraint_with_dragged_center():
    sk = Sketch(P)
    arc, acen, ast, aen = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    sk.add_constraint("radius", (arc,), 12.0)
    r = solve_sketch(sk, drag={acen: (5.0, 0.0)}, apply=True)
    assert r.status == "ok"
    assert xy(sk, acen) == pytest.approx((5.0, 0.0), abs=1e-9)
    c, s, e = xy(sk, acen), xy(sk, ast), xy(sk, aen)
    rs = math.hypot(s[0] - c[0], s[1] - c[1])
    re_ = math.hypot(e[0] - c[0], e[1] - c[1])
    assert abs(rs - 12.0) <= 1e-6
    assert abs(re_ - 12.0) <= 1e-6


def test_dragged_arc_collapse_reports_inconsistent():
    """Dragging all three arc points onto one spot cannot describe an arc;
    the solve reports inconsistent with the pre-drag input, not an error."""
    sk = Sketch(P)
    arc, acen, ast, aen = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    del arc
    target = (5.0, 5.0)
    r = solve_sketch(sk, drag={acen: target, ast: target, aen: target})
    assert r.status == "inconsistent"
    assert r.dof == -1
    assert (r.points[acen], r.points[ast], r.points[aen]) == (
        (0.0, 0.0),
        (10.0, 0.0),
        (-10.0, 0.0),
    )
    assert (sk.get(acen).x, sk.get(acen).y) == (0.0, 0.0)


def test_nondragged_arc_collapse_still_raises():
    """A pre-collapsed arc in the sketch data itself is a caller bug. The
    model API cannot produce one, so _patch_arc_radii is driven directly
    on a consistent arc whose points are then collapsed in coords."""
    sk = Sketch(P)
    arc_id, cen, st, en = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    coords = {p.id: (p.x, p.y) for p in sk.points}
    coords.update({cen: (5.0, 5.0), st: (5.0, 5.0), en: (5.0, 5.0)})
    with pytest.raises(SketchSolverError) as excinfo:
        _patch_arc_radii(sk, coords)
    assert arc_id in str(excinfo.value)


# ------------------------------------------------------------- validation


def test_bad_arguments_raise():
    sk = Sketch(P)
    p = sk.add_point(0.0, 0.0)
    with pytest.raises(SketchSolverError):
        solve_sketch("not a sketch")
    with pytest.raises(SketchSolverError):
        solve_sketch(sk, apply=1)
    with pytest.raises(SketchSolverError):
        solve_sketch(sk, drag={"missing": (0.0, 0.0)})
    with pytest.raises(SketchError):
        solve_sketch(sk, drag={p: (0.0, float("nan"))})
    with pytest.raises(SketchError):
        solve_sketch(sk, drag={(0.0, 0.0): (1.0, 1.0)})
    with pytest.raises(SketchError):
        solve_sketch(sk, drag=[(p, (1.0, 1.0))])


def test_sketch_is_reusable_after_failed_validation():
    sk = Sketch(P)
    p = sk.add_point(0.0, 0.0)
    with pytest.raises(SketchError):
        solve_sketch(sk, drag={p: (0.0, float("nan"))})
    r = solve_sketch(sk)
    assert r.status == "ok"


def test_solve_result_immutability():
    sk = Sketch(P)
    a = sk.add_point(0.0, 0.0)
    r = solve_sketch(sk)
    with pytest.raises(Exception):
        r.status = "x"
    with pytest.raises(Exception):
        r.points[a] = (1.0, 1.0)
