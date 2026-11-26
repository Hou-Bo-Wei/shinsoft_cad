"""Regression review for arc-arc tangency aux construction (spec t32 B)
plus review items C (point-on-arc constraint count), D (parallel-line
angle perturbation) and E (failure-path outputs, dragged arc collapse).

40 randomized arc-arc tangency sketches: 4 endpoint pairings (start/start,
start/end, end/start, end/end) x external/internal tangency x 5 seeded
trials. The input sits off the solution by ``off``: arc 1's input radius
is ``r1 + off`` while user ``radius`` constraints pin both arcs at their
true values, so a vacuous native ``CURVE_CURVE_TANGENT`` would leave the
curves apart (``d`` stays ``r1 + r2 + off``) and the aux construction
must actually pull arc 1's radius back and close the gap.

The touching endpoints share coordinates but are distinct points; the
native ``CURVE_CURVE_TANGENT`` with endpoint hints closes the gap, so
``d`` must end at its true value.

Welded named tests below cover the remaining touch-point topologies:
shared point id, user ``coincident``, coordinate-equality-only, and the
dof accounting of two free welded arcs.
"""
import math
import random

import pytest

from shincad.sketch import (
    Sketch,
    SketchPlane,
    SketchSolverError,
    solve_sketch,
)

P = SketchPlane.named("top")
TOL = 1e-6
SEED = 20261125


def _solve_case(rand, pairing, mode, index):
    """Build one seeded offset-tangency sketch and solve it."""
    r1 = rand.uniform(40.0, 80.0)
    r2 = rand.uniform(5.0, 20.0)
    th = rand.uniform(0.0, 2.0 * math.pi)
    ux, uy = math.cos(th), math.sin(th)
    off = rand.uniform(0.03, 0.3)

    def free_dir():
        # reject directions within ~0.2 rad of the touch direction or its
        # opposite so each arc keeps a non-degenerate span
        while True:
            ang = rand.uniform(0.0, 2.0 * math.pi)
            if abs(math.sin(ang - th)) >= 0.2:
                return ang

    if mode == "external":
        gap = r1 + r2
        c2x, c2y = (r1 + r2 + off) * ux, (r1 + r2 + off) * uy
    else:
        gap = r1 - r2
        c2x, c2y = (r1 - r2 + off) * ux, (r1 - r2 + off) * uy
    touch_x, touch_y = (r1 + off) * ux, (r1 + off) * uy

    ang1 = free_dir()
    ang2 = free_dir()
    arc1_end = ((r1 + off) * math.cos(ang1), (r1 + off) * math.sin(ang1))
    arc2_end = (c2x + r2 * math.cos(ang2), c2y + r2 * math.sin(ang2))

    sk = Sketch(P)
    c1 = sk.add_point(0.0, 0.0)
    c2 = sk.add_point(c2x, c2y)
    touch_a = sk.add_point(touch_x, touch_y)
    touch_b = sk.add_point(touch_x, touch_y)
    p1a = sk.add_point(*arc1_end)
    p2a = sk.add_point(*arc2_end)
    if pairing[0] == "s":
        s1, e1 = touch_a, p1a
    else:
        s1, e1 = p1a, touch_a
    if pairing[1] == "s":
        s2, e2 = touch_b, p2a
    else:
        s2, e2 = p2a, touch_b
    aa1 = sk.add_arc(c1, s1, e1)
    aa2 = sk.add_arc(c2, s2, e2)

    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("radius", (aa1,), r1)
    sk.add_constraint("radius", (aa2,), r2)
    sk.add_constraint("tangent", (aa1, aa2))
    result = solve_sketch(sk)
    return sk, result, (c1, c2, aa1, aa2), (r1, r2, gap)


def test_arc_arc_tangent_offset_input_closes_gap():
    rand = random.Random(SEED)
    count = 0
    for pairing in ("ss", "se", "es", "ee"):
        for mode in ("external", "internal"):
            for _trial in range(5):
                label = f"case {count} pairing={pairing} mode={mode}"
                sk, r, ids, (r1, r2, gap) = _solve_case(rand, pairing, mode, count)
                assert r.status == "ok", (label, r.status, r.conflicting, r.unsupported)
                assert (r.conflicting, r.unsupported) == ((), ()), label
                c1, c2, aa1, aa2 = ids
                px1, py1 = r.points[c1]
                px2, py2 = r.points[c2]
                d = math.hypot(px2 - px1, py2 - py1)
                assert abs(d - gap) <= TOL, (label, "center distance", d, gap)
                # every endpoint of each arc sits on the arc's true radius,
                # guarding against the aux pin drifting the datum values
                for arc_id, cen, want in ((aa1, c1, r1), (aa2, c2, r2)):
                    e = sk.get(arc_id)
                    for pid in (e.start, e.end):
                        qx, qy = r.points[pid]
                        got = math.hypot(qx - r.points[cen][0], qy - r.points[cen][1])
                        assert abs(got - want) <= TOL, (label, arc_id, pid, got, want)
                count += 1
    assert count == 40


def _welded_sketch(weld: str) -> tuple[Sketch, tuple[str, str, str, str, str, str]]:
    """Build the r1=40 / r2=20 external-tangent pair with one touch point.

    ``weld`` selects how the two arcs share the touch point: one shared
    point id, two ids with a user ``coincident``, or two ids whose input
    coordinates are equal only.
    """
    sk = Sketch(P)
    c1 = sk.add_point(0.0, 0.0)
    c2 = sk.add_point(60.0, 0.0)
    e1 = sk.add_point(0.0, 40.0)
    e2 = sk.add_point(60.0, 20.0)
    if weld == "shared":
        s1 = s2 = sk.add_point(40.0, 0.0)
    else:
        s1 = sk.add_point(40.0, 0.0)
        s2 = sk.add_point(40.0, 0.0)
        if weld == "user":
            sk.add_constraint("coincident", (s1, s2))
    aa1 = sk.add_arc(c1, s1, e1)
    aa2 = sk.add_arc(c2, s2, e2)
    return sk, (c1, c2, s1, s2, aa1, aa2)


def _assert_native_welded_solution(
    result,
    ids: tuple[str, str, str, str, str, str],
    tol: float = TOL,
) -> None:
    """Check the solved sketch stays the exact r1=40/r2=20 tangency."""
    c1, c2, s1, _s2, _aa1, _aa2 = ids
    assert result.status == "ok"
    assert (result.conflicting, result.unsupported) == ((), ())
    r1 = math.hypot(
        result.points[s1][0] - result.points[c1][0],
        result.points[s1][1] - result.points[c1][1],
    )
    r2 = math.hypot(
        result.points[_s2][0] - result.points[c2][0],
        result.points[_s2][1] - result.points[c2][1],
    )
    d = math.hypot(
        result.points[c2][0] - result.points[c1][0],
        result.points[c2][1] - result.points[c1][1],
    )
    assert abs(r1 - 40.0) <= tol, (r1,)
    assert abs(r2 - 20.0) <= tol, (r2,)
    assert abs(d - (r1 + r2)) <= tol, (d, r1 + r2)


def test_tangent_welded_shared_point_id():
    """Both arcs reference the same touch point id: native tangent path.

    dof ambiguity resolved by measurement (raw probe 2026-11): 11 point
    params minus fixed c1 (2), diameter aa2 (1) and native
    CURVE_CURVE_TANGENT (3) would give 5, but the implicit same-handle
    coincident folds into the shared entity and one of its two
    coincidence equations stays redundant, costing 1 instead of 2 ->
    measured 4. Pinned by measurement.
    """
    sk, ids = _welded_sketch("shared")
    c1, _c2, _s1, _s2, aa1, aa2 = ids
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("radius", (aa2,), 20.0)
    sk.add_constraint("tangent", (aa1, aa2))
    r = solve_sketch(sk)
    _assert_native_welded_solution(r, ids)
    assert r.dof == 4


def test_tangent_welded_user_coincident():
    """Distinct touch ids joined by a user coincident: native tangent.

    dof: 12 point params - (fixed c1: 2 + user coincident: 2 + diameter
    aa2: 1 + native CURVE_CURVE_TANGENT: 3) = 4 (measured).
    """
    sk, ids = _welded_sketch("user")
    c1, _c2, _s1, _s2, aa1, aa2 = ids
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("radius", (aa2,), 20.0)
    sk.add_constraint("tangent", (aa1, aa2))
    r = solve_sketch(sk)
    _assert_native_welded_solution(r, ids)
    assert r.dof == 4


def test_tangent_welded_coordinate_equality():
    """Distinct touch ids, equal input coordinates only: native tangent.

    No user entity joins the ends; the converter glues them with an
    implicit coincident. dof: 12 - (fixed 2 + diameter 1 + implicit
    coincident 2 + native 3) = 4 (measured); the two solved touch
    endpoints must remain glued within tolerance.
    """
    sk, ids = _welded_sketch("coords")
    c1, _c2, s1, s2, aa1, aa2 = ids
    sk.add_constraint("fixed", (c1,))
    sk.add_constraint("radius", (aa2,), 20.0)
    sk.add_constraint("tangent", (aa1, aa2))
    r = solve_sketch(sk)
    _assert_native_welded_solution(r, ids)
    assert r.dof == 4
    ex1, ey1 = r.points[s1]
    ex2, ey2 = r.points[s2]
    assert abs(ex1 - ex2) <= TOL and abs(ey1 - ey2) <= TOL


def test_tangent_free_welded_arcs_dof():
    """Two free welded arcs (shared id) + tangent: dof 7.

    Both arcs keep radii and both angles free: the two arcs' 10 point
    parameters lose 2 for the duplicated shared touch entity; the
    implicit same-handle coincident folds in (costs nothing beyond the
    duplication), and the native CURVE_CURVE_TANGENT contributes one
    net equation (direction only; its endpoint coincidence is vacuous
    on the shared entity): 10 - 2 - 1 = 7 (measured; matches the
    raw-kernel probe arithmetic from 2026-11).
    """
    sk, ids = _welded_sketch("shared")
    sk.add_constraint("tangent", (ids[4], ids[5]))
    r = solve_sketch(sk)
    assert r.status == "ok"
    assert (r.conflicting, r.unsupported) == ((), ())
    assert r.dof == 7


# ------------------------------------------------- item C: point_on arc count
#
# point_on(point, arc) emits 2 kernel constraints (the PT_ON_CIRCLE plus the
# aux curve-size pin) while the old code reported only 1, shifting every
# later failure index by one.  An unrelated earlier subsystem (a fixed
# horizontal line) must then never show up in ``conflicting``.


def _c_sketch():
    """Line subsystem solved first (consistent), then a contradictory arc subsystem.

    The arc: center + start fixed, a far point also fixed, plus
    point_on(far point, arc) which cannot hold at the far position.
    A trailing contradictory distance after the point_on makes the
    count bookkeeping observable: an undercount in point_on's emission
    shifts the distance's failure index past the end of the order list,
    dropping it from ``conflicting``.
    """
    sk = Sketch(P)
    lp1 = sk.add_point(0.0, 0.0)
    lp2 = sk.add_point(30.0, 0.0)
    line = sk.add_line(lp1, lp2)
    sk.add_constraint("fixed", (lp1,))
    sk.add_constraint("fixed", (lp2,))
    hz = sk.add_constraint("horizontal", (line,))
    lng = sk.add_constraint("distance", (lp1, lp2), 30.0)
    arc, acen, ast, aen = sk.add_arc_3pt((10.0, 0.0), (0.0, 10.0), (-10.0, 0.0))
    sk.add_constraint("fixed", (acen,))
    sk.add_constraint("fixed", (ast,))
    fp = sk.add_point(200.0, 200.0)
    sk.add_constraint("fixed", (fp,))
    sk.add_constraint("point_on", (fp, arc))
    tp1 = sk.add_point(50.0, 50.0)
    tp2 = sk.add_point(60.0, 50.0)
    sk.add_constraint("fixed", (tp1,))
    sk.add_constraint("fixed", (tp2,))
    broken = sk.add_constraint("distance", (tp1, tp2), 25.0)
    return sk, (hz, lng, arc, acen, ast, fp, broken)


def test_conflicting_excludes_unrelated_on_point_on_arc():
    sk, ids = _c_sketch()
    hz, lng, arc, acen, ast, fp, broken = ids
    r = solve_sketch(sk)
    assert r.status in ("inconsistent", "over_constrained")
    assert hz not in r.conflicting, (r.status, r.conflicting)
    assert lng not in r.conflicting, (r.status, r.conflicting)
    point_on_id = next(
        c.id for c in sk.constraints if c.type == "point_on" and arc in c.refs
    )
    assert point_on_id in r.conflicting, (r.conflicting, point_on_id)
    # the trailing contradictory distance must keep its own failure slot
    assert broken in r.conflicting, (r.conflicting, broken)
    assert {acen, ast, fp}.isdisjoint(r.conflicting), (r.conflicting,)


# ---------------------------------------------------- item D: parallel angles
#
# An angle constraint between two exactly (anti-)parallel lines is a
# degenerate kernel seed; the solver must nudge the second line out of the
# singularity so the angle actually resolves instead of failing or leaving
# the geometry untouched.


def _angle_sketch(kind: str, angle: float):
    sk = Sketch(P)
    l1, pa1, pb1 = sk.add_line_xy(0.0, 0.0, 20.0, 0.0)
    if kind == "parallel":
        l2, pa2, pb2 = sk.add_line_xy(0.0, 20.0, 20.0, 20.0)
    elif kind == "anti":
        l2, pa2, pb2 = sk.add_line_xy(20.0, 20.0, 0.0, 20.0)
    elif kind == "vertical":
        l1, pa1, pb1 = sk.add_line_xy(0.0, 0.0, 0.0, 20.0)
        l2, pa2, pb2 = sk.add_line_xy(20.0, 0.0, 20.0, 20.0)
    else:
        raise ValueError(kind)
    sk.add_constraint("fixed", (pa1,))
    sk.add_constraint("fixed", (pb1,))
    sk.add_constraint("fixed", (pa2,))
    sk.add_constraint("angle", (l1, l2), value=float(angle))
    return sk, (l1, l2, pa2, pb2)


def _dir_of(points, pa, pb) -> float:
    ax, ay = points[pa]
    bx, by = points[pb]
    d = (bx - ax, by - ay)
    return math.degrees(math.atan2(d[1], d[0])) % 180.0


# Resolved l2 direction is measured mod 180 from p1 to p2. The kernel picks
# a different branch per seed orientation (probed): same-direction pair
# resolves to the constraint angle, anti-parallel seed to 180-angle,
# vertical seed to 90+angle; all are legitimate angle-constraint solutions.
@pytest.mark.parametrize(
    ("kind", "angle", "expected"),
    [
        ("parallel", 30.0, 30.0),
        ("anti", 30.0, 150.0),
        ("vertical", 30.0, 120.0),
    ],
)
def test_angle_on_parallel_lines_resolves(kind, angle, expected):
    sk, ids = _angle_sketch(kind, angle)
    _, _, pa2, pb2 = ids
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting)
    assert abs(_dir_of(r.points, pa2, pb2) - expected) < 1e-4


def test_angle_on_non_parallel_lines_unperturbed():
    sk = Sketch(P)
    l1, pa1, pb1 = sk.add_line_xy(0.0, 0.0, 20.0, 0.0)
    l2, pa2, pb2 = sk.add_line_xy(0.0, 20.0, 10.0, 20.0 + 10.0 * math.tan(math.radians(10.0)))
    sk.add_constraint("fixed", (pa1,))
    sk.add_constraint("fixed", (pb1,))
    sk.add_constraint("fixed", (pa2,))
    sk.add_constraint("angle", (l1, l2), value=30.0)
    r = solve_sketch(sk)
    assert r.status == "ok", (r.status, r.conflicting)
    assert abs(_dir_of(r.points, pa2, pb2) - 30.0) < 1e-4


# ---------------------------------------- item E.1: failure-path outputs
#
# When the solve fails the returned points/radii must equal the sketch's
# values at call time — before the drag was applied and before any internal
# repair (arc radius patch) mutated the seed.


def test_failed_solve_returns_original_points_not_drag():
    sk = Sketch(P)
    sk.add_point(0.0, 0.0)
    sk.add_point(10.0, 0.0)
    sk.add_constraint("fixed", ("pt1",))
    sk.add_constraint("distance", ("pt1", "pt2"), 10.0)
    r = solve_sketch(sk, drag={"pt2": (30.0, 40.0)})
    assert r.status != "ok", (r.status, r.conflicting)
    assert r.points["pt2"] == (10.0, 0.0)
    assert r.points["pt1"] == (0.0, 0.0)


def test_failed_solve_returns_original_radii():
    sk = Sketch(P)
    c = sk.add_point(0.0, 0.0)
    s = sk.add_point(10.0, 0.0)
    e = sk.add_point(0.0, 10.0)
    arc_id = sk.add_arc(c, s, e)
    far = sk.add_point(100.0, 0.0)
    circle_id, _circle_center = sk.add_circle_xy(0.0, 0.0, 5.0)
    sk.add_constraint("fixed", (c,))
    sk.add_constraint("fixed", (s,))
    sk.add_constraint("fixed", (e,))
    sk.add_constraint("point_on", (far, arc_id))
    sk.add_constraint("diameter", (circle_id,), 10.0)
    r = solve_sketch(sk, drag={far: (500.0, 0.0)})
    assert r.status != "ok", (r.status, r.conflicting)
    assert set(r.radii) == {circle_id}
    assert r.radii[circle_id] == 5.0
    assert r.points[far] == (100.0, 0.0)
    assert r.points[e] == (0.0, 10.0)


def test_failed_solve_apply_does_not_touch_sketch():
    sk = Sketch(P)
    sk.add_point(0.0, 0.0)
    sk.add_point(10.0, 0.0)
    sk.add_constraint("fixed", ("pt1",))
    sk.add_constraint("distance", ("pt1", "pt2"), 10.0)
    r = solve_sketch(sk, drag={"pt2": (30.0, 40.0)}, apply=True)
    assert r.status != "ok"
    assert (sk.get("pt2").x, sk.get("pt2").y) == (10.0, 0.0)
