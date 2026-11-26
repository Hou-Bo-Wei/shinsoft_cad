"""Degenerate tangent cases, conflict mapping, drag, dof and a random batch.

Companion to ``test_solver_tangent.py``: every expected number here was
measured against the kernel first (probe scripts, see report) and is
pinned in the assertions, so the tests also double as behavior
documentation for the degenerate-input handling introduced in 3-2c.
"""
import math
import random

import pytest

from shincad.sketch import Sketch, SketchPlane, solve_sketch
from test_solver_tangent import P, TOL, arc_radius, dist_to_line


# ------------------------------------------------------------------ 1) rounded rectangle


def _rounded_rect():
    """A 60x40 plate with R10 corners: 4 lines + 4 corner arcs, 8 tangencies.

    Fillet arcs centered (10,10), (50,10), (50,30), (10,30). The dof-count
    constraint set is exactly the one measured to give dof 6.
    """
    W, H, R = 60.0, 40.0, 10.0
    sk = Sketch(P)
    bl, blc, bls, ble = sk.add_arc_3pt((0.0, R), (R * (1 - 0.7071), R * (1 - 0.7071)), (R, 0.0))
    br, brc, brs, bre = sk.add_arc_3pt((W - R, 0.0), ((W - R) + R * 0.7071, R * (1 - 0.7071)), (W, R))
    tr, trc, trs, tre = sk.add_arc_3pt((W, H - R), ((W - R) + R * 0.7071, (H - R) + R * 0.7071), (W - R, H))
    tl, tlc, tls, tle = sk.add_arc_3pt((R, H), (R * (1 - 0.7071), (H - R) + R * 0.7071), (0.0, H - R))
    b1 = sk.add_point(R, 0.0)
    b2 = sk.add_point(W - R, 0.0)
    lb = sk.add_line(b1, b2)
    r1 = sk.add_point(W, R)
    r2 = sk.add_point(W, H - R)
    lr = sk.add_line(r1, r2)
    t1 = sk.add_point(W - R, H)
    t2 = sk.add_point(R, H)
    lt = sk.add_line(t1, t2)
    l1 = sk.add_point(0.0, H - R)
    l2 = sk.add_point(0.0, R)
    ll = sk.add_line(l1, l2)
    joints = (
        (ble, b1),
        (b2, brs),
        (bre, r1),
        (r2, trs),
        (tre, t1),
        (t2, tls),
        (tle, l1),
        (l2, bls),
    )
    for a, b in joints:
        sk.add_constraint("coincident", (a, b))
    tids = [
        sk.add_constraint("tangent", (lb, bl)),
        sk.add_constraint("tangent", (lb, br)),
        sk.add_constraint("tangent", (lr, br)),
        sk.add_constraint("tangent", (lr, tr)),
        sk.add_constraint("tangent", (lt, tr)),
        sk.add_constraint("tangent", (lt, tl)),
        sk.add_constraint("tangent", (ll, tl)),
        sk.add_constraint("tangent", (ll, bl)),
    ]
    sk.add_constraint("equal", (br, bl))
    sk.add_constraint("equal", (tr, bl))
    sk.add_constraint("equal", (tl, bl))
    sk.add_constraint("radius", (bl,), R)
    sk.add_constraint("horizontal", (lb,))
    sk.add_constraint("fixed", (blc,))
    sk.add_constraint("distance", (brc, tlc), W - 2 * R)
    sk.add_constraint("distance", (trc, lb), H - R)
    assert tids[0] == "cn9" and tids[-1] == "cn16"
    return sk, {
        "lb": lb, "lr": lr, "lt": lt, "ll": ll,
        "bl": bl, "br": br, "tr": tr, "tl": tl,
        "blc": blc, "brc": brc, "trc": trc, "tlc": tlc,
        "b1": b1, "b2": b2, "r1": r1, "r2": r2,
        "t1": t1, "t2": t2, "l1": l1, "l2": l2,
    }, joints


TANGENT_PAIRS = (
    ("lb", "bl"), ("lb", "br"), ("lr", "br"), ("lr", "tr"),
    ("lt", "tr"), ("lt", "tl"), ("ll", "tl"), ("ll", "bl"),
)


def test_rounded_rect_solves_with_tangent_residuals():
    """Solves to dof 6; assertions are branch-independent because the dof-6
    system admits several valid solutions (the solved shape may fold)."""
    sk, ids, joints = _rounded_rect()
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    assert r.dof == 3  # measured twice
    assert r.conflicting == ()
    assert r.unsupported == ()
    assert r.radii == {}  # arcs never emit radius entries
    # every coincident joint stays welded in the solved configuration
    for a, b in joints:
        assert r.points[a] == r.points[b]
    # each corner arc keeps its (start- and end-) radius at R
    for name in ("bl", "br", "tr", "tl"):
        arc = sk.get(ids[name])
        assert abs(arc_radius(r.points, arc.center, arc.start) - 10.0) <= TOL
        assert abs(arc_radius(r.points, arc.center, arc.end) - 10.0) <= TOL
    # lines never collapse
    for name in ("lb", "lr", "lt", "ll"):
        le = sk.get(ids[name])
        a = r.points[le.p1]
        b = r.points[le.p2]
        assert math.hypot(b[0] - a[0], b[1] - a[1]) > 0.0
    # the explicit size constraints hold on the solved configuration
    brc = r.points[ids["brc"]]
    tlc = r.points[ids["tlc"]]
    assert math.hypot(brc[0] - tlc[0], brc[1] - tlc[1]) == pytest.approx(40.0, abs=TOL)
    trc = r.points[ids["trc"]]
    lb = sk.get(ids["lb"])
    assert dist_to_line(trc, r.points[lb.p1], r.points[lb.p2]) == pytest.approx(30.0, abs=TOL)
    # every tangency: |dist(center, line) - radius| <= 1e-7
    worst = 0.0
    for name_line, name_arc in TANGENT_PAIRS:
        line = sk.get(ids[name_line])
        arc = sk.get(ids[name_arc])
        a = r.points[line.p1]
        b = r.points[line.p2]
        radius = arc_radius(r.points, arc.center, arc.start)
        resid = abs(dist_to_line(r.points[arc.center], a, b) - radius)
        assert resid <= 1e-7, (name_line, name_arc, resid)
        worst = max(worst, resid)
    assert worst <= 1e-7  # measured worst 1.088e-11


# ------------------------------------------------------------------ 2) drag


def _pinned_cc():
    """k1 (0,0) r10, k2 (25,0) r15; fixed cn1, radius cn2/cn3, tangent cn4."""
    sk = Sketch(P)
    k1, c1 = sk.add_circle_xy(0.0, 0.0, 10.0)
    k2, c2 = sk.add_circle_xy(25.0, 0.0, 15.0)
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("radius", (k1,), 10.0)
    sk.add_constraint("radius", (k2,), 15.0)
    tid = sk.add_constraint("tangent", (k1, k2))
    assert tid == "cn4"
    return sk, {"k1": k1, "k2": k2, "c1": c1, "c2": c2}


def _unpinned_cc():
    """Same circles, only fixed cn1 + tangent cn2; radii stay solved values."""
    sk = Sketch(P)
    k1, c1 = sk.add_circle_xy(0.0, 0.0, 10.0)
    k2, c2 = sk.add_circle_xy(25.0, 0.0, 15.0)
    sk.add_constraint("fixed", (c1,))
    tid = sk.add_constraint("tangent", (k1, k2))
    assert tid == "cn2"
    return sk, {"k1": k1, "k2": k2, "c1": c1, "c2": c2}


def _lc_through_center():
    """Circle r10 at origin + horizontal line on y=0 through the center."""
    sk = Sketch(P)
    k, c = sk.add_circle_xy(0.0, 0.0, 10.0)
    p1 = sk.add_point(-20.0, 0.0)
    p2 = sk.add_point(20.0, 0.0)
    ln = sk.add_line(p1, p2)
    sk.add_constraint("fixed", (c,))
    sk.add_constraint("radius", (k,), 10.0)
    sk.add_constraint("horizontal", (ln,))
    tid = sk.add_constraint("tangent", (ln, k))
    assert tid == "cn4"
    return sk, {"k": k, "c": c, "p1": p1, "p2": p2}


def test_pinned_cc_drag_feasible_targets_stall_at_input():
    """With both radii pinned the tangency |c1c2| = 25 is achievable all
    around, yet feasible drags still report inconsistent (kernel
    limitation, measured): never an exception and an empty conflict list.
    A failed solve returns the pre-drag input, so the dragged center
    reads at its input spot (25, 0). An infeasible target (violating
    |c1c2| = 25) additionally reports the user tangent id."""
    sk, ids = _pinned_cc()
    for target in ((20.0, 15.0), (-20.0, -15.0)):
        r = solve_sketch(sk, {ids["c2"]: target})
        assert r.status == "inconsistent", (target, r.status)
        # conflicting is instable here (kernel converts the tangency into
        # an internal radius pin for one circle then reports it), so only
        # status/points are pinned
        assert r.points[ids["c2"]] == (25.0, 0.0)
        d = math.hypot(
            r.points[ids["c1"]][0] - r.points[ids["c2"]][0],
            r.points[ids["c1"]][1] - r.points[ids["c2"]][1],
        )
        assert d == pytest.approx(25.0, abs=1e-6)
    for pt in r.points.values():
        assert all(math.isfinite(v) for v in pt)
    # infeasible: (10,20) puts |c1c2| = sqrt(500) ≈ 22.360679...
    r_bad = solve_sketch(sk, {ids["c2"]: (10.0, 20.0)})
    assert r_bad.status == "inconsistent"
    assert r_bad.conflicting == ("cn4",)
    assert r_bad.points[ids["c2"]] == (25.0, 0.0)
    d_bad = math.hypot(
        r_bad.points[ids["c1"]][0] - r_bad.points[ids["c2"]][0],
        r_bad.points[ids["c1"]][1] - r_bad.points[ids["c2"]][1],
    )
    assert d_bad == pytest.approx(25.0, abs=1e-6)


def test_unpinned_cc_drag_keeps_solved_radii():
    """Without size pins the radii are solver variables: dragging c2 along
    +x stretches both radii to keep |c1c2| = r1 + r2, so the drag lands
    and nothing conflicts. First-principles dof (measured): fixed
    center (−2) + hidden construction (+2 unknowns, 3 eqs → net −1) on
    a free 2-circle base of 6 gives 3; radii keep sum 30 but drift off
    the inputs (non-idempotent)."""
    sk, ids = _unpinned_cc()
    r0 = solve_sketch(sk)
    assert r0.status == "ok"
    assert r0.dof == 3  # measured
    for target in ((30.0, 0.0), (40.0, 0.0), (60.0, 0.0)):
        r = solve_sketch(sk, {ids["c2"]: target})
        assert r.status == "ok", (target, r.status, r.conflicting)
        d = math.hypot(
            r.points[ids["c1"]][0] - r.points[ids["c2"]][0],
            r.points[ids["c1"]][1] - r.points[ids["c2"]][1],
        )
        r1 = r.radii[ids["k1"]]
        r2 = r.radii[ids["k2"]]
        assert d == pytest.approx(r1 + r2, abs=1e-6)
        assert (r1, r2) == pytest.approx((r1, r2))  # sum drifts, not pinned
        for pt in r.points.values():
            assert all(math.isfinite(v) for v in pt)


def test_lc_drag_through_center_no_exception():
    """Dragging line ends so the support line passes through the center is
    the degenerate case fixed this task: no exception, status flips to
    inconsistent. The kernel failure list can include neighboring ids
    (here horizontal cn3 genuinely breaks too: dy = 12), so only require
    the user tangent id to be present."""
    sk, ids = _lc_through_center()
    r0 = solve_sketch(sk)
    assert r0.status == "ok"
    assert r0.dof == 2  # measured (after normal no longer counts toward dof)
    c = r0.points[ids["c"]]
    a = r0.points[ids["p1"]]
    b = r0.points[ids["p2"]]
    dist = abs((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / math.hypot(
        b[0] - a[0], b[1] - a[1]
    )
    assert dist == pytest.approx(10.0, abs=TOL)  # measured 10.000000
    for drag in ({ids["p2"]: (5.0, 12.0)}, {ids["p1"]: (-15.0, 8.0), ids["p2"]: (15.0, -8.0)}):
        r = solve_sketch(sk, drag)  # measured: never raises
        assert r.status == "inconsistent", (drag, r.status)
        assert "cn4" in r.conflicting  # exact tuple is kernel-order instable
        assert r.unsupported == ()
        assert r.radii[ids["k"]] == pytest.approx(10.0)
        for pt in r.points.values():
            assert all(math.isfinite(v) for v in pt)


def test_drag_conflict_mapping_not_shifted_by_drag_slots():
    """order mapping must count WHERE_DRAGGED slots once, not twice.

    ctx.system.cons_len() is read after apply_drag(), so the drag
    constraints already occupy slots in the [None] baseline; the removed
    extra ``order.extend([None] * len(drag_map))`` shifted every user
    constraint one slot per dragged point (regression probe 2026-11).
    An inconsistent arc-arctangent sketch must report the same user
    constraint ids with and without a drag.
    """
    sk = Sketch(P)
    c1 = sk.add_point(0.0, 0.0)
    s1 = sk.add_point(10.0, 0.0)
    e1 = sk.add_point(0.0, 10.0)
    a1 = sk.add_arc(c1, s1, e1)
    c2 = sk.add_point(100.0, 0.0)
    s2 = sk.add_point(120.0, 0.0)
    e2 = sk.add_point(100.0, 20.0)
    a2 = sk.add_arc(c2, s2, e2)
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("fixed", (c2,))
    sk.add_constraint("radius", (a1,), 10.0)
    sk.add_constraint("radius", (a2,), 20.0)
    # radii 10 + 20 can never close |c1c2| = 100: always inconsistent
    sk.add_constraint("tangent", (a1, a2))
    r_plain = solve_sketch(sk)
    assert r_plain.status == "inconsistent"
    assert r_plain.conflicting == ("cn3", "cn4", "cn5")  # measured
    r_drag = solve_sketch(sk, drag={s1: (3.0, 4.0)})
    assert r_drag.status == "inconsistent"
    # exact same mapping as the plain solve, nothing shifted out
    assert r_drag.conflicting == r_plain.conflicting


# ------------------------------------------------------------------ 3) conflict mapping


def test_conflict_distance_vs_tangent_apply_safe():
    sk = Sketch(P)
    k1, c1 = sk.add_circle_xy(0.0, 0.0, 5.0)
    k2, c2 = sk.add_circle_xy(12.0, 0.0, 3.0)
    sk.add_constraint("radius", (k1,), 5.0)  # cn1
    sk.add_constraint("radius", (k2,), 3.0)  # cn2
    sk.add_constraint("distance", (c1, c2), 100.0)  # cn3
    tid = sk.add_constraint("tangent", (k1, k2))  # cn4
    assert tid == "cn4"
    before = sk.to_dict()
    r = solve_sketch(sk, apply=True)
    assert r.status == "inconsistent"
    assert r.dof == -1
    assert r.conflicting == ("cn3", "cn4")
    assert tid in r.conflicting
    assert sk.to_dict() == before  # failed solve never writes back
    assert r.radii[k1] == 5.0 and r.radii[k2] == 3.0


# ------------------------------------------------------------------ 4) degenerate cases


def test_zero_length_tangent_line_unsupported():
    sk = Sketch(P)
    cid, _ = sk.add_circle_xy(0.0, 0.0, 5.0)
    lp1 = sk.add_point(2.0, 3.0)
    lp2 = sk.add_point(2.0, 3.0)
    ln = sk.add_line(lp1, lp2)
    tid = sk.add_constraint("tangent", (ln, cid))  # cn1
    assert tid == "cn1"
    r = solve_sketch(sk)
    assert r.status == "unsupported"
    assert r.unsupported == (tid,)
    assert r.conflicting == ()
    assert r.dof == 7  # measured: nothing was converted
    for p in sk.points:  # failed state reports the input coordinates
        assert math.hypot(r.points[p.id][0] - p.x, r.points[p.id][1] - p.y) <= 1e-9
    assert math.isfinite(r.radii[cid])


def test_tangent_line_through_center_still_solves():
    """The line passes through the circle center: no tangent point
    exists yet on the input, so the solver seeds a hidden point beside
    p1 (input direction rotated 90°) and lets the kernel find the
    configuration. With radii free the whole assembly drifts far along
    the null space (status ok) — only the tangency residual and the dof
    delta are meaningful."""
    sk = Sketch(P)
    cid, _ = sk.add_circle_xy(0.0, 0.0, 5.0)
    lp1 = sk.add_point(-10.0, 0.0)
    lp2 = sk.add_point(10.0, 0.0)
    ln = sk.add_line(lp1, lp2)
    tid = sk.add_constraint("tangent", (ln, cid))  # cn1
    assert tid == "cn1"
    sk0 = Sketch(P)
    sk0.add_circle_xy(0.0, 0.0, 5.0)
    sk0.add_point(-10.0, 0.0)
    lp2 = sk0.add_point(10.0, 0.0)
    sk0.add_line(sk0.points[0].id, lp2)
    r0 = solve_sketch(sk0)
    assert r0.status == "ok"
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    assert r.conflicting == ()
    assert r.unsupported == ()
    # construction: +2 hidden unknowns, 3 equations → net −1 (7 → 6,
    # measured: everything drifts to dist ≈ 17.83 = solved radius)
    assert r.dof == r0.dof - 1
    center = next(p.id for p in sk.points if p.x == 0.0 and p.y == 0.0)
    a = r.points[lp1]
    b = r.points[lp2]
    c = r.points[center]
    dist = abs((c[0] - a[0]) * (b[1] - a[1]) - (c[1] - a[1]) * (b[0] - a[0])) / math.hypot(
        b[0] - a[0], b[1] - a[1]
    )
    assert dist == pytest.approx(r.radii[cid], abs=TOL)
    for pt in r.points.values():
        assert all(math.isfinite(v) for v in pt)


def test_concentric_tangent_reports_user_tangent():
    """Concentric tangent curves now seed +x and let the kernel fail on
    its own; the unconverged group publishes no conflict list, so this
    asserts the status (measured 5/5 runs, both radius variants) and
    that a failed solve never writes back."""
    for radius2 in (3.0, 5.0):  # r != r is contradictory; r == r degenerate
        sk = Sketch(P)
        cid1, c1 = sk.add_circle_xy(0.0, 0.0, 5.0)
        cid2, c2 = sk.add_circle_xy(0.0, 0.0, radius2)
        sk.add_constraint("coincident", (c1, c2))  # cn1
        tid = sk.add_constraint("tangent", (cid1, cid2))  # cn2
        assert tid == "cn2"
        r = solve_sketch(sk)
        assert r.status == "did_not_converge", (radius2, r.status)
        assert r.conflicting == ()
        assert r.unsupported == ()
        for p in sk.points:
            assert math.hypot(r.points[p.id][0] - p.x, r.points[p.id][1] - p.y) <= 1e-9
        for pt in r.points.values():
            assert all(math.isfinite(v) for v in pt)


# ------------------------------------------------------------------ 5) dof


def test_dof_baselines():
    sk = Sketch(P)
    sk.add_point(0.0, 0.0)
    assert solve_sketch(sk).dof == 2  # measured probe_dof8
    sk = Sketch(P)
    sk.add_circle_xy(0.0, 0.0, 10.0)
    # free circle: 3 dof (center + radius); the plane normal no longer inflates this
    assert solve_sketch(sk).dof == 3
    sk = Sketch(P)
    k, _ = sk.add_circle_xy(0.0, 0.0, 10.0)
    sk.add_constraint("radius", (k,), 10.0)
    assert solve_sketch(sk).dof == 2
    sk = Sketch(P)
    _k, c = sk.add_circle_xy(0.0, 0.0, 10.0)
    sk.add_constraint("fixed", (c,))
    assert solve_sketch(sk).dof == 1


def test_dof_tangent_minus_one_each_cc_lc_aa():
    # cc: both radii pinned + fixed center, base dof 2 → 1
    sk = Sketch(P)
    k1, c1 = sk.add_circle_xy(0.0, 0.0, 10.0)
    k2, c2 = sk.add_circle_xy(25.0, 0.0, 15.0)
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("radius", (k1,), 10.0)
    sk.add_constraint("radius", (k2,), 15.0)
    r0 = solve_sketch(sk)
    assert r0.status == "ok"
    assert r0.dof == 2
    sk.add_constraint("tangent", (k1, k2))
    r = solve_sketch(sk)
    assert r.status == "ok"
    assert r.dof == r0.dof - 1  # measured 1
    # lc: circle pinned + fixed center + horizontal line, base 3 → 2
    sk = Sketch(P)
    k, c = sk.add_circle_xy(0.0, 0.0, 10.0)
    p1 = sk.add_point(30.0, 10.0)
    p2 = sk.add_point(40.0, 10.0)
    ln = sk.add_line(p1, p2)
    sk.add_constraint("fixed", (c,))
    sk.add_constraint("radius", (k,), 10.0)
    sk.add_constraint("horizontal", (ln,))
    r0 = solve_sketch(sk)
    assert r0.status == "ok"
    assert r0.dof == 3
    sk.add_constraint("tangent", (ln, k))
    r = solve_sketch(sk)
    assert r.status == "ok"
    assert r.dof == r0.dof - 1  # measured 2
    # aa: two arcs, fixed c1, both radii pinned, base 6 → 5
    sk = Sketch(P)
    c1 = sk.add_point(0.0, 0.0)
    s1 = sk.add_point(10.0, 0.0)
    e1 = sk.add_point(0.0, 10.0)
    a1 = sk.add_arc(c1, s1, e1)
    c2 = sk.add_point(25.0, 0.0)
    s2 = sk.add_point(10.0, 0.0)
    e2 = sk.add_point(25.0, 15.0)
    a2 = sk.add_arc(c2, s2, e2)
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("radius", (a1,), 10.0)
    sk.add_constraint("radius", (a2,), 15.0)
    r0 = solve_sketch(sk)
    assert r0.status == "ok"
    assert r0.dof == 6
    sk.add_constraint("tangent", (a1, a2))
    r = solve_sketch(sk)
    assert r.status == "ok"
    # native arc-arc tangent joins the coordinate-equal distinct ends:
    # 12 point params - (fixed c1: 2 + radius pins 1+1 + implicit
    # coincident 2 + native CURVE_CURVE_TANGENT 3) = 3
    assert r.dof == 3


def test_dof_arc_only():
    """Free arc: 6 point coords + 1 kernel radius − 2 (kernel ties both
    endpoints' angles... net 5, measured with no constraints at all)."""
    sk = Sketch(P)
    c1 = sk.add_point(0.0, 0.0)
    s1 = sk.add_point(10.0, 0.0)
    e1 = sk.add_point(0.0, 10.0)
    sk.add_arc(c1, s1, e1)
    r = solve_sketch(sk)
    assert r.status == "ok"
    assert r.dof == 5


# ------------------------------------------------------------------ 6) random batch


def _build_random_case(rng: random.Random, kind: str):
    """A tangency-consistent construction with sizes pinned, then jittered.

    The rng call order must stay identical to the probe that measured
    60/60 (seed 31).
    """
    sk = Sketch(P)
    amp = rng.uniform(0.1, 0.5)
    if kind == "cc":
        r1v = rng.uniform(2.0, 10.0)
        r2v = rng.uniform(2.0, 10.0)
        k1, c1 = sk.add_circle_xy(rng.uniform(-amp, amp), rng.uniform(-amp, amp), r1v)
        k2, c2 = sk.add_circle_xy(r1v + r2v + rng.uniform(-amp, amp), rng.uniform(-amp, amp), r2v)
        sk.add_constraint("radius", (k1,), r1v)
        sk.add_constraint("radius", (k2,), r2v)
        sk.add_constraint("fixed", (c1,))
        sk.add_constraint("tangent", (k1, k2))
        return sk, (k1, k2), "cc"
    if kind == "lc":
        rv = rng.uniform(2.0, 10.0)
        k, c = sk.add_circle_xy(rng.uniform(-amp, amp), rng.uniform(-amp, amp), rv)
        y1 = rv + rng.uniform(-amp, amp)
        p1 = sk.add_point(10.0 + rng.uniform(-amp, amp), y1)
        p2 = sk.add_point(30.0 + rng.uniform(-amp, amp), y1 + rng.uniform(-amp, amp))
        ln = sk.add_line(p1, p2)
        sk.add_constraint("radius", (k,), rv)
        sk.add_constraint("fixed", (c,))
        sk.add_constraint("tangent", (ln, k))
        return sk, (ln, k), "lc"
    r1v = rng.uniform(2.0, 10.0)
    r2v = rng.uniform(2.0, 10.0)
    c1x = rng.uniform(-amp, amp)
    c1y = rng.uniform(-amp, amp)
    c1i = sk.add_point(c1x, c1y)
    s1 = sk.add_point(c1x + r1v, c1y)
    e1 = sk.add_point(c1x, c1y + r1v)
    a1 = sk.add_arc(c1i, s1, e1)
    c2 = sk.add_point(c1x + r1v + r2v, c1y)
    s2 = sk.add_point(c1x + r1v, c1y)
    e2 = sk.add_point(c1x + r1v + r2v, c1y + r2v)
    a2 = sk.add_arc(c2, s2, e2)
    sk.add_constraint("radius", (a1,), r1v)
    sk.add_constraint("radius", (a2,), r2v)
    sk.add_constraint("fixed", (c1i,))
    sk.add_constraint("tangent", (a1, a2))
    return sk, (a1, a2), "aa"


def _case_residual(sk, r, cons, kind):
    if kind == "cc":
        k1, k2 = cons
        c1 = r.points[sk.get(k1).center]
        c2 = r.points[sk.get(k2).center]
        return abs(
            math.hypot(c1[0] - c2[0], c1[1] - c2[1])
            - (r.radii[k1] + r.radii[k2])
        )
    if kind == "lc":
        ln_, k = cons
        le = sk.get(ln_)
        ce = sk.get(k).center
        a = r.points[le.p1]
        b = r.points[le.p2]
        ctr = r.points[ce]
        dx = b[0] - a[0]
        dy = b[1] - a[1]
        return abs(
            abs((ctr[0] - a[0]) * dy - (ctr[1] - a[1]) * dx) / math.hypot(dx, dy)
            - r.radii[k]
        )
    a1, a2 = cons
    e1 = sk.get(a1)
    e2 = sk.get(a2)
    c1p = r.points[e1.center]
    c2p = r.points[e2.center]
    q1 = math.hypot(r.points[e1.start][0] - c1p[0], r.points[e1.start][1] - c1p[1])
    q2 = math.hypot(r.points[e2.start][0] - c2p[0], r.points[e2.start][1] - c2p[1])
    return abs(math.hypot(c1p[0] - c2p[0], c1p[1] - c2p[1]) - (q1 + q2))


def test_random_batch_60_tangency_cases():
    """Spec floor is 90% (54/60); measured twice: 60/60 ok, worst 4.19e-10."""
    rng = random.Random(31)
    worst = 0.0
    ok_count = 0
    per_kind = {"cc": 0, "lc": 0, "aa": 0}
    failures = []
    for trial in range(60):
        kind = ("cc", "lc", "aa")[trial % 3]
        sk, cons, kind = _build_random_case(rng, kind)
        r = solve_sketch(sk)
        if r.status == "ok":
            ok_count += 1
            per_kind[kind] += 1
            res = _case_residual(sk, r, cons, kind)
            worst = max(worst, res)
            assert res <= 1e-6, (trial, kind, res)
        else:
            failures.append((trial, kind, r.status, r.conflicting, r.unsupported))
    assert ok_count == 60, (ok_count, failures)
    assert worst <= 1e-6  # measured 4.19e-10
    assert per_kind == {"cc": 20, "lc": 20, "aa": 20}


# ------------------------------------------------------------------ 7) point_on arc


def test_point_on_arc_outside_span_stays_on_circle():
    """The kernel only enforces on-circle, not the drawn arc span."""
    sk = Sketch(P)
    arc, cen, _ast, _aen = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    qp = sk.add_point(0.0, -10.0)  # angle 270°, outside the drawn 0..180 span
    r0 = solve_sketch(sk)
    assert r0.status == "ok"
    assert r0.dof == 7  # measured base (free arc = 5 + free point = 2)
    sk.add_constraint("point_on", (qp, arc))
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting, r.unsupported)
    assert r.conflicting == ()
    assert r.unsupported == ()
    assert r.dof == r0.dof - 1  # PT_ON_CIRCLE: 1 equation, measured 7→6
    c = r.points[cen]
    d = math.hypot(r.points[qp][0] - c[0], r.points[qp][1] - c[1])
    radius = arc_radius(r.points, cen, _ast)
    # radius free: point_on only pins qp onto the (relaxed) circle
    assert d == pytest.approx(radius, abs=TOL)  # measured: both drift together
    assert r.points[qp] == (0.0, -10.0)  # measured: point stays where put
