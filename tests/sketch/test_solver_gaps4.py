"""Solver edge-case regression tests (task 3-2g).

Each test pins one previously undocumented behavior of ``solve_sketch`` or
``Sketch.set_geometry`` so an injected regression actually fails:

1.  radius/diameter constraint specs fully define circles and arcs, and
    equivalent specs produce identical dof via diameter deduplication.
2.  ``_convert_constraint`` emits the documented kernel constraint count
    per supported signature and returns ``None`` for unsupported ones.
3.  line-arc tangency welds the shared endpoint (same id or welded via a
    user ``coincident``) and really enforces tangency at the joint.
4.  same-id and welded joints yield equal dof for line-arc and arc-arc.
5.  Endpoint gaps above 1e-6 stay unconnected; gaps at 1e-7 connect, both
    on the converter level and in end-to-end solves.
6.  Kernel failure collection retries solve passes and maps failure
    indices back to sketch constraint ids.
7.  Non-finite kernel params degrade the solve to ``did_not_converge``.
8.  Unsupported constraints leave the kernel solution queryable and
    ``apply=True`` never touches the sketch on non-ok outcomes.
9.  Drag validation raises SketchError (not SketchSolverError) for bad
    inputs while accepting list coordinates for real drags.
10. ``SolveResult`` properties depend only on status and dof.
11. ``Sketch.set_geometry`` validates radii atomically with scale-aware
    tolerances.
12. A collapsing arc raises SketchSolverError unless the collapse was
    caused by the drag, which returns the pre-drag snapshot instead.
"""

import math

import pytest
from python_solvespace import slvs

import shincad.sketch.solver as sv
from shincad.sketch import (
    Sketch,
    SketchPlane,
    SketchSolverError,
    SolveResult,
    solve_sketch,
)
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Arc, Constraint, Line

P = SketchPlane.named("top")
TOL = 1e-6


def _add_base_arc(sk: Sketch, cx: float = 0.0, cy: float = 0.0, r: float = 5.0) -> tuple[str, str, str, str]:
    """Quarter arc from (+r, 0) CCW to (0, +r) around (cx, cy).

    Returns (arc_id, center_id, start_id, end_id).
    """
    c = sk.add_point(cx, cy)
    s = sk.add_point(cx + r, cy)
    e = sk.add_point(cx, cy + r)
    aid = sk.add_arc(c, s, e)
    return aid, c, s, e


def _snapshot(sk: Sketch) -> tuple:
    return (
        tuple((p.id, p.x, p.y) for p in sk.points),
        tuple((e.id, e.p1, e.p2) for e in sk.lines),
        tuple((e.id, e.center, e.radius) for e in sk.circles),
        tuple((e.id, e.center, e.start, e.end) for e in sk.arcs),
        tuple((c.id, c.type, c.refs, c.value) for c in sk.constraints),
    )


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _dist_to_line(pt: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    denom = math.hypot(dx, dy)
    assert denom > 1e-12
    return abs((pt[0] - a[0]) * dy - (pt[1] - a[1]) * dx) / denom


def _cross_frac(u: tuple[float, float], v: tuple[float, float]) -> float:
    denom = math.hypot(*u) * math.hypot(*v)
    if denom <= 1e-12:
        return float("inf")
    return abs(u[0] * v[1] - u[1] * v[0]) / denom


def _ctx_of(sk: Sketch) -> sv._Context:
    ctx = sv._Context({p.id: (p.x, p.y) for p in sk.points})
    ctx.add_entities(sk)
    return ctx


# ---------------------------------------------------------------------------
# item 1: radius / diameter specs fully define geometry
# ---------------------------------------------------------------------------


def _sized_sketch(kind: str, variant: str) -> tuple[Sketch, str, str]:
    """Sketch whose circle/arc radius is pinned to 5 through one spec.

    ``radius`` emits kernel diameter(10) directly; ``radius_diameter``
    emits the same diameter and then deduplicates the diameter 10;
    ``diameter_only`` emits diameter(10) without any radius constraint.
    Returns (sketch, target_id, center_id).
    """
    sk = Sketch(P)
    if kind == "circle":
        target, center = sk.add_circle_xy(0.0, 0.0, 5.0)
        sk.add_constraint("fixed", (center,))
    else:
        target, center, _s, _e = _add_base_arc(sk, 0.0, 0.0, 5.0)
        sk.add_constraint("fixed", (center,))
    if variant == "radius":
        sk.add_constraint("radius", (target,), 5.0)
    elif variant == "radius_diameter":
        sk.add_constraint("radius", (target,), 5.0)
        sk.add_constraint("diameter", (target,), 10.0)
    else:
        assert variant == "diameter_only"
        sk.add_constraint("diameter", (target,), 10.0)
    return sk, target, center


@pytest.mark.parametrize("variant", ["radius", "radius_diameter", "diameter_only"])
def test_radius_specs_fully_define_geometry(variant: str) -> None:
    for kind in ("circle", "arc"):
        sk, target, center = _sized_sketch(kind, variant)
        result = solve_sketch(sk)
        assert result.status == "ok", (kind, variant, result.status)
        if kind == "circle":
            assert abs(result.radii[target] - 5.0) <= 1e-9
            assert result.fully_defined
        else:
            assert dict(result.radii) == {}
            arc = sk.get(target)
            assert isinstance(arc, Arc)
            dist = _dist(result.points[arc.start], result.points[center])
            assert abs(dist - 5.0) <= TOL


@pytest.mark.parametrize("kind", ["circle", "arc"])
def test_radius_spec_variants_share_dof(kind: str) -> None:
    dofs: list[int] = []
    for variant in ("radius", "radius_diameter", "diameter_only"):
        sk, _target, _center = _sized_sketch(kind, variant)
        result = solve_sketch(sk)
        assert result.status == "ok", (kind, variant, result.status)
        dofs.append(result.dof)
    assert dofs[0] == dofs[1] == dofs[2]


# ---------------------------------------------------------------------------
# item 2: _convert_constraint emission counts
# ---------------------------------------------------------------------------


def _lookup_constraint(sk: Sketch, cid: str) -> Constraint:
    matches = [c for c in sk.constraints if c.id == cid]
    assert len(matches) == 1
    return matches[0]


_CONVERT_EXPECTED: dict[str, int | None] = {
    "coincident_pp": 1,
    "point_on_line": 1,
    "point_on_circle": 1,
    "point_on_arc": 1,
    "midpoint_pl": 1,
    "horizontal_line": 1,
    "horizontal_pp": 1,
    "vertical_line": 1,
    "vertical_pp": 1,
    "parallel_ll": 1,
    "perpendicular_ll": 1,
    "tangent_line_circle": 3,
    "tangent_line_circle_through_center": 3,
    "tangent_line_arc_welded": 1,
    "tangent_line_arc_shared_id": 2,
    "tangent_line_arc_unconnected": 3,
    "tangent_arc_arc_shared_id": 2,
    "tangent_arc_arc_welded": 1,
    "tangent_arc_arc_unconnected": 3,
    "tangent_circle_circle": 3,
    "tangent_circle_arc": 3,
    "tangent_arc_circle": 3,
    "equal_ll": 1,
    "equal_cc": 1,
    "equal_ca": 1,
    "equal_ac": 1,
    "equal_aa": 1,
    "symmetric_ppl": 1,
    "fixed_point": 1,
    "distance_pp": 1,
    "distance_pl": 1,
    "angle_ll": 1,
    "tangent_line_point_none": None,
    "fixed_line_none": None,
}


def _build_case(sk: Sketch, case: str) -> Constraint:
    if case == "coincident_pp":
        pa = sk.add_point(0.0, 0.0)
        pb = sk.add_point(3.0, 4.0)
        return _lookup_constraint(sk, sk.add_constraint("coincident", (pa, pb)))
    if case == "point_on_line":
        lid, _a, _b = sk.add_line_xy(0.0, 0.0, 6.0, 0.0)
        pt = sk.add_point(3.0, 1.0)
        return _lookup_constraint(sk, sk.add_constraint("point_on", (pt, lid)))
    if case == "point_on_circle":
        cid, _center = sk.add_circle_xy(0.0, 0.0, 5.0)
        pt = sk.add_point(5.0, 0.0)
        return _lookup_constraint(sk, sk.add_constraint("point_on", (pt, cid)))
    if case == "point_on_arc":
        aid, _c0, _s0, _e0 = _add_base_arc(sk)
        pt = sk.add_point(3.0, 4.0)
        return _lookup_constraint(sk, sk.add_constraint("point_on", (pt, aid)))
    if case == "midpoint_pl":
        lid, _a, _b = sk.add_line_xy(0.0, 0.0, 6.0, 7.0)
        pt = sk.add_point(3.0, 3.5)
        return _lookup_constraint(sk, sk.add_constraint("midpoint", (pt, lid)))
    if case == "horizontal_line":
        lid, _a, _b = sk.add_line_xy(0.0, 3.0, 8.0, 3.0)
        return _lookup_constraint(sk, sk.add_constraint("horizontal", (lid,)))
    if case == "horizontal_pp":
        pa = sk.add_point(0.0, 0.0)
        pb = sk.add_point(8.0, 3.0)
        return _lookup_constraint(sk, sk.add_constraint("horizontal", (pa, pb)))
    if case == "vertical_line":
        lid, _a, _b = sk.add_line_xy(2.0, 0.0, 2.0, 7.0)
        return _lookup_constraint(sk, sk.add_constraint("vertical", (lid,)))
    if case == "vertical_pp":
        pa = sk.add_point(0.0, 0.0)
        pb = sk.add_point(3.0, 8.0)
        return _lookup_constraint(sk, sk.add_constraint("vertical", (pa, pb)))
    if case == "parallel_ll":
        l1, _a, _b = sk.add_line_xy(0.0, 0.0, 6.0, 0.0)
        l2, _c1, _d1 = sk.add_line_xy(1.0, 2.0, 7.0, 2.0)
        return _lookup_constraint(sk, sk.add_constraint("parallel", (l1, l2)))
    if case == "perpendicular_ll":
        l1, _a, _b = sk.add_line_xy(0.0, 0.0, 6.0, 0.0)
        l2, _c1, _d1 = sk.add_line_xy(2.0, 3.0, 2.0, 9.0)
        return _lookup_constraint(sk, sk.add_constraint("perpendicular", (l1, l2)))
    if case == "tangent_line_circle":
        lid, _a, _b = sk.add_line_xy(-2.0, 6.0, 8.0, 6.0)
        cid, _center = sk.add_circle_xy(0.0, 0.0, 5.0)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (lid, cid)))
    if case == "tangent_line_circle_through_center":
        lid, _a, _b = sk.add_line_xy(-2.0, 0.0, 8.0, 0.0)
        cid, _center = sk.add_circle_xy(0.0, 0.0, 5.0)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (lid, cid)))
    if case == "tangent_line_arc_welded":
        aid, _c0, s0, _e0 = _add_base_arc(sk)
        weld = sk.add_point(5.1, 0.9)
        sk.add_constraint("coincident", (weld, s0))
        tip = sk.add_point(5.1, 3.0)
        lid = sk.add_line(weld, tip)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (lid, aid)))
    if case == "tangent_line_arc_shared_id":
        aid, _c0, s0, _e0 = _add_base_arc(sk)
        tip = sk.add_point(5.0, 2.0)
        lid = sk.add_line(s0, tip)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (lid, aid)))
    if case == "tangent_line_arc_unconnected":
        aid, _c0, _s0, _e0 = _add_base_arc(sk)
        p1 = sk.add_point(5.01, 0.0)
        p2 = sk.add_point(5.01, 2.0)
        lid = sk.add_line(p1, p2)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (lid, aid)))
    if case == "tangent_arc_arc_shared_id":
        aid_a, _c0, s0, _e0 = _add_base_arc(sk)
        cb = sk.add_point(10.0, 0.0)
        eb = sk.add_point(10.0, 5.0)
        aid_b = sk.add_arc(cb, s0, eb)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (aid_a, aid_b)))
    if case == "tangent_arc_arc_welded":
        aid_a, _c0, s0, _e0 = _add_base_arc(sk)
        cb = sk.add_point(10.3, 0.0)
        sb = sk.add_point(5.3, 0.0)
        eb = sk.add_point(10.3, 5.0)
        aid_b = sk.add_arc(cb, sb, eb)
        sk.add_constraint("coincident", (sb, s0))
        return _lookup_constraint(sk, sk.add_constraint("tangent", (aid_a, aid_b)))
    if case == "tangent_arc_arc_unconnected":
        aid_a, _c0, _s0, _e0 = _add_base_arc(sk)
        cb = sk.add_point(30.0, 0.0)
        sb = sk.add_point(35.0, 0.0)
        eb = sk.add_point(30.0, 5.0)
        aid_b = sk.add_arc(cb, sb, eb)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (aid_a, aid_b)))
    if case == "tangent_circle_circle":
        ca, _center_a = sk.add_circle_xy(0.0, 0.0, 5.0)
        cb, _center_b = sk.add_circle_xy(12.0, 0.0, 3.0)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (ca, cb)))
    if case == "tangent_circle_arc":
        cid, _center = sk.add_circle_xy(20.0, 0.0, 3.0)
        aid, _c0, _s0, _e0 = _add_base_arc(sk)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (cid, aid)))
    if case == "tangent_arc_circle":
        aid, _c0, _s0, _e0 = _add_base_arc(sk)
        cid, _center = sk.add_circle_xy(20.0, 0.0, 3.0)
        return _lookup_constraint(sk, sk.add_constraint("tangent", (aid, cid)))
    if case == "equal_ll":
        l1, _a, _b = sk.add_line_xy(0.0, 0.0, 3.0, 0.0)
        l2, _c1, _d1 = sk.add_line_xy(5.0, 5.0, 9.0, 5.0)
        return _lookup_constraint(sk, sk.add_constraint("equal", (l1, l2)))
    if case == "equal_cc":
        ca, _center_a = sk.add_circle_xy(0.0, 0.0, 5.0)
        cb, _center_b = sk.add_circle_xy(12.0, 0.0, 3.0)
        return _lookup_constraint(sk, sk.add_constraint("equal", (ca, cb)))
    if case == "equal_ca":
        ca, _center = sk.add_circle_xy(20.0, 0.0, 3.0)
        aid, _c0, _s0, _e0 = _add_base_arc(sk)
        return _lookup_constraint(sk, sk.add_constraint("equal", (ca, aid)))
    if case == "equal_ac":
        aid, _c0, _s0, _e0 = _add_base_arc(sk)
        ca, _center = sk.add_circle_xy(20.0, 0.0, 3.0)
        return _lookup_constraint(sk, sk.add_constraint("equal", (aid, ca)))
    if case == "equal_aa":
        aid_a, _c0, _s0, _e0 = _add_base_arc(sk)
        cb = sk.add_point(30.0, 0.0)
        sb = sk.add_point(35.0, 0.0)
        eb = sk.add_point(30.0, 5.0)
        aid_b = sk.add_arc(cb, sb, eb)
        return _lookup_constraint(sk, sk.add_constraint("equal", (aid_a, aid_b)))
    if case == "symmetric_ppl":
        pa = sk.add_point(1.0, 1.0)
        pb = sk.add_point(9.0, 3.0)
        ml, _a, _b = sk.add_line_xy(0.0, 10.0, 8.0, 10.0)
        return _lookup_constraint(sk, sk.add_constraint("symmetric", (pa, pb, ml)))
    if case == "fixed_point":
        pa = sk.add_point(0.0, 0.0)
        return _lookup_constraint(sk, sk.add_constraint("fixed", (pa,)))
    if case == "distance_pp":
        pa = sk.add_point(0.0, 0.0)
        pb = sk.add_point(3.0, 0.0)
        return _lookup_constraint(sk, sk.add_constraint("distance", (pa, pb), 3.0))
    if case == "distance_pl":
        pt = sk.add_point(1.0, 2.0)
        lid, _a, _b = sk.add_line_xy(0.0, 0.0, 6.0, 0.0)
        return _lookup_constraint(sk, sk.add_constraint("distance", (pt, lid), 2.0))
    if case == "angle_ll":
        l1, _a, _b = sk.add_line_xy(0.0, 0.0, 6.0, 0.0)
        l2, _c1, _d1 = sk.add_line_xy(2.0, 3.0, 2.0, 9.0)
        return _lookup_constraint(sk, sk.add_constraint("angle", (l1, l2), 60.0))
    if case == "tangent_line_point_none":
        lid, _a, _b = sk.add_line_xy(0.0, 0.0, 3.0, 0.0)
        pt = sk.add_point(9.0, 9.0)
        return Constraint(id="cn_probe_t", type="tangent", refs=(lid, pt))
    if case == "fixed_line_none":
        lid, _a, _b = sk.add_line_xy(0.0, 0.0, 3.0, 0.0)
        return Constraint(id="cn_probe_f", type="fixed", refs=(lid,))
    raise AssertionError(f"unknown case: {case}")


@pytest.mark.parametrize("case", list(_CONVERT_EXPECTED))
def test_kernel_emission_counts(case: str) -> None:
    expected = _CONVERT_EXPECTED[case]
    sk = Sketch(P)
    constraint = _build_case(sk, case)
    ctx = _ctx_of(sk)
    before = ctx.system.cons_len()
    emitted = sv._convert_constraint(ctx, sk, constraint)
    after = ctx.system.cons_len()
    delta = after - before
    if expected is None:
        assert emitted is None
        assert delta == 0
    else:
        assert emitted == expected
        assert delta == expected


def test_radius_dedup_emission_sequence() -> None:
    sk = Sketch(P)
    cid, _center = sk.add_circle_xy(0.0, 0.0, 5.0)
    ctx = _ctx_of(sk)
    before = ctx.system.cons_len()
    specs = [
        ("radius", 5.0, 1),
        ("diameter", 10.0, 0),
        ("radius", 5.0, 0),
        ("radius", 6.0, 1),
    ]
    for index, (ctype, value, expected) in enumerate(specs):
        constraint = Constraint(id=f"cn_d{index}", type=ctype, refs=(cid,), value=value)
        emitted = sv._convert_constraint(ctx, sk, constraint)
        assert emitted == expected
    assert ctx.system.cons_len() - before == 2


def test_radius_dedup_emission_mirror_order() -> None:
    sk = Sketch(P)
    cid, _center = sk.add_circle_xy(0.0, 0.0, 5.0)
    ctx = _ctx_of(sk)
    before = ctx.system.cons_len()
    diameter = Constraint(id="cn_m0", type="diameter", refs=(cid,), value=10.0)
    assert sv._convert_constraint(ctx, sk, diameter) == 1
    radius = Constraint(id="cn_m1", type="radius", refs=(cid,), value=5.0)
    assert sv._convert_constraint(ctx, sk, radius) == 0
    assert ctx.system.cons_len() - before == 1


# ---------------------------------------------------------------------------
# item 3: line-arc tangency really enforces tangency at the welded joint
# ---------------------------------------------------------------------------


def _tangent_line_arc_joint(
    same_pid: bool, arc_side: str, line_side: str
) -> tuple[Sketch, str, str, str, str]:
    """Line tangent to a quarter arc, meeting at one endpoint.

    The line starts far from tangency (mostly radial direction) so the
    kernel has to actually enforce the constraint. ``same_pid`` shares
    the arc endpoint id with the line; otherwise a separate point is
    welded to the arc endpoint via a user coincident.
    Returns (sketch, center_id, arc_joint_id, line_joint_id, far_id).
    """
    sk = Sketch(P)
    aid, center, _s, _e = _add_base_arc(sk, 0.4, 0.9, 5.0)
    sk.add_constraint("fixed", (center,))
    arc = sk.get(aid)
    assert isinstance(arc, Arc)
    joint = arc.start if arc_side == "start" else arc.end
    jxy = (5.4, 0.9) if arc_side == "start" else (0.4, 5.9)
    ux, uy = (jxy[0] - 0.4) / 5.0, (jxy[1] - 0.9) / 5.0
    nx, ny = -uy, ux
    far_xy = (jxy[0] + 9.0 * ux + 0.7 * nx, jxy[1] + 9.0 * uy + 0.7 * ny)
    if same_pid:
        line_joint = joint
    else:
        line_joint = sk.add_point(jxy[0] - 0.3 * ux, jxy[1] - 0.3 * uy)
        sk.add_constraint("coincident", (line_joint, joint))
    far = sk.add_point(*far_xy)
    if line_side == "p1":
        lid = sk.add_line(line_joint, far)
    else:
        lid = sk.add_line(far, line_joint)
    sk.add_constraint("tangent", (lid, aid))
    sk.add_constraint("radius", (aid,), 5.0)
    return sk, center, joint, line_joint, far


@pytest.mark.parametrize("line_side", ["p1", "p2"])
@pytest.mark.parametrize("arc_side", ["start", "end"])
@pytest.mark.parametrize("same_pid", [False, True])
def test_tangent_line_arc_joints(same_pid: bool, arc_side: str, line_side: str) -> None:
    sk, center, joint, line_joint, far = _tangent_line_arc_joint(same_pid, arc_side, line_side)
    result = solve_sketch(sk)
    assert result.status == "ok", (same_pid, arc_side, line_side, result.status)
    points = result.points
    assert _dist(points[line_joint], points[joint]) <= 1e-6
    direction = (points[far][0] - points[line_joint][0], points[far][1] - points[line_joint][1])
    radius_vec = (points[joint][0] - points[center][0], points[joint][1] - points[center][1])
    assert math.hypot(*direction) > 1e-9
    dot = radius_vec[0] * direction[0] + radius_vec[1] * direction[1]
    assert abs(dot) / math.hypot(*direction) <= 1e-6
    assert abs(math.hypot(*radius_vec) - 5.0) <= 1e-6


# ---------------------------------------------------------------------------
# item 4: welded and same-id joints leave the same dof
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("arc_side", ["start", "end"])
def test_tangent_line_arc_dof_same_pid_matches_welded(arc_side: str) -> None:
    results: list[SolveResult] = []
    for same_pid in (True, False):
        sk, _center, joint, line_joint, _far = _tangent_line_arc_joint(same_pid, arc_side, "p1")
        result = solve_sketch(sk)
        assert result.status == "ok", (same_pid, arc_side, result.status)
        if not same_pid:
            assert _dist(result.points[line_joint], result.points[joint]) <= 1e-6
        results.append(result)
    assert results[0].dof == results[1].dof


def _tangent_arc_arc_joint(same_pid: bool) -> tuple[Sketch, str, str, str, str, str, str]:
    """Two tangent arcs sharing a touch point.

    Arc A (center fixed, end fixed) meets arc B at A.start; the touch
    point is a shared id or welded via a user coincident.
    Returns (sketch, arc_a, arc_b, center_a, center_b, start_a, start_b).
    """
    sk = Sketch(P)
    aid_a, center_a, start_a, end_a = _add_base_arc(sk, 0.0, 0.0, 5.0)
    sk.add_constraint("fixed", (center_a,))
    sk.add_constraint("fixed", (end_a,))
    if same_pid:
        center_b = sk.add_point(10.0, 0.0)
        end_b = sk.add_point(10.0, 5.0)
        aid_b = sk.add_arc(center_b, start_a, end_b)
        start_b = start_a
    else:
        center_b = sk.add_point(10.3, 0.0)
        start_b = sk.add_point(5.3, 0.0)
        end_b = sk.add_point(10.3, 5.0)
        aid_b = sk.add_arc(center_b, start_b, end_b)
        sk.add_constraint("coincident", (start_b, start_a))
    sk.add_constraint("tangent", (aid_a, aid_b))
    return sk, aid_a, aid_b, center_a, center_b, start_a, start_b


def test_tangent_arc_arc_dof_same_pid_matches_welded() -> None:
    results: list[SolveResult] = []
    for same_pid in (True, False):
        sk, aid_a, aid_b, center_a, center_b, start_a, start_b = _tangent_arc_arc_joint(same_pid)
        result = solve_sketch(sk)
        assert result.status == "ok", (same_pid, result.status)
        assert _dist(result.points[start_a], result.points[start_b]) <= 1e-6
        arc_a = sk.get(aid_a)
        arc_b = sk.get(aid_b)
        assert isinstance(arc_a, Arc) and isinstance(arc_b, Arc)
        ra = (
            result.points[arc_a.start][0] - result.points[center_a][0],
            result.points[arc_a.start][1] - result.points[center_a][1],
        )
        rb = (
            result.points[arc_b.start][0] - result.points[center_b][0],
            result.points[arc_b.start][1] - result.points[center_b][1],
        )
        assert _cross_frac(ra, rb) <= 1e-6
        results.append(result)
    assert results[0].dof == results[1].dof


# ---------------------------------------------------------------------------
# item 5: endpoint gap tolerance
# ---------------------------------------------------------------------------


def test_connected_end_gap_thresholds() -> None:
    sk_gap = Sketch(P)
    aid_a, _c0, _s0, _e0 = _add_base_arc(sk_gap)
    arc_a = sk_gap.get(aid_a)
    assert isinstance(arc_a, Arc)
    p1 = sk_gap.add_point(5.01, 0.0)
    p2 = sk_gap.add_point(5.01, 2.0)
    lid = sk_gap.add_line(p1, p2)
    ctx_gap = _ctx_of(sk_gap)
    line_a = sk_gap.get(lid)
    assert isinstance(line_a, Line)
    assert sv._find_connected_arc_end(ctx_gap, sk_gap, arc_a, line_a) is None

    sk_near = Sketch(P)
    aid_n, _cn, _sn, _en = _add_base_arc(sk_near)
    arc_n = sk_near.get(aid_n)
    assert isinstance(arc_n, Arc)
    q1 = sk_near.add_point(5.0 + 1e-7, 0.0)
    q2 = sk_near.add_point(5.0 + 1e-7, 2.0)
    lid_n = sk_near.add_line(q1, q2)
    ctx_near = _ctx_of(sk_near)
    line_n = sk_near.get(lid_n)
    assert isinstance(line_n, Line)
    assert sv._find_connected_arc_end(ctx_near, sk_near, arc_n, line_n) == (0, 0, False)

    aa_gap = Sketch(P)
    aid_g, _cg, _sg, _eg = _add_base_arc(aa_gap)
    arc_g = aa_gap.get(aid_g)
    assert isinstance(arc_g, Arc)
    gb = aa_gap.add_point(10.01, 0.0)
    gs = aa_gap.add_point(5.01, 0.0)
    ge = aa_gap.add_point(10.01, 5.0)
    aid_g_b = aa_gap.add_arc(gb, gs, ge)
    arc_g_b = aa_gap.get(aid_g_b)
    assert isinstance(arc_g_b, Arc)
    ctx_aa_gap = _ctx_of(aa_gap)
    assert sv._find_connected_arc_arc_ends(ctx_aa_gap, aa_gap, arc_g, arc_g_b) is None

    aa_near = Sketch(P)
    aid_t, _ct, _st, _et = _add_base_arc(aa_near)
    arc_t = aa_near.get(aid_t)
    assert isinstance(arc_t, Arc)
    tb = aa_near.add_point(10.0000001, 0.0)
    ts = aa_near.add_point(5.0000001, 0.0)
    te = aa_near.add_point(10.0000001, 5.0)
    aid_t_b = aa_near.add_arc(tb, ts, te)
    arc_t_b = aa_near.get(aid_t_b)
    assert isinstance(arc_t_b, Arc)
    ctx_aa_near = _ctx_of(aa_near)
    assert sv._find_connected_arc_arc_ends(ctx_aa_near, aa_near, arc_t, arc_t_b) == (0, 0, False)


def test_e2e_line_gap_kept_apart() -> None:
    """A 0.01 endpoint gap stays: the line already sits tangent and the
    solver must not weld arc start to the line (a loose tolerance would
    emit an implicit coincident and pull the gap to zero)."""
    sk = Sketch(P)
    aid, center, s, _e = _add_base_arc(sk)
    sk.add_constraint("fixed", (center,))
    p1 = sk.add_point(5.0, 0.01)
    p2 = sk.add_point(5.0, 2.01)
    lid = sk.add_line(p1, p2)
    sk.add_constraint("tangent", (lid, aid))
    result = solve_sketch(sk)
    assert result.status == "ok", result.status
    assert _dist(result.points[s], result.points[p1]) > 1e-4


def test_e2e_line_touch_welds_and_tangents() -> None:
    """A 1e-7 endpoint gap connects: weld, tangency, and the solved line
    stays at distance 5 from the arc center."""
    sk = Sketch(P)
    aid, center, s, _e = _add_base_arc(sk)
    sk.add_constraint("fixed", (center,))
    p1 = sk.add_point(5.0 + 1e-7, 0.0)
    p2 = sk.add_point(5.0 + 1e-7, 2.0)
    lid = sk.add_line(p1, p2)
    sk.add_constraint("tangent", (lid, aid))
    result = solve_sketch(sk)
    assert result.status == "ok", result.status
    assert _dist(result.points[s], result.points[p1]) <= 1e-6
    direction = (result.points[p2][0] - result.points[p1][0], result.points[p2][1] - result.points[p1][1])
    radius_vec = (result.points[s][0] - result.points[center][0], result.points[s][1] - result.points[center][1])
    dot = radius_vec[0] * direction[0] + radius_vec[1] * direction[1]
    assert abs(dot) / math.hypot(*direction) <= 1e-6
    assert abs(_dist_to_line(result.points[center], result.points[p1], result.points[p2]) - 5.0) <= TOL


def test_e2e_arc_arc_gap_kept_apart() -> None:
    """An internally tangent arc pair whose endpoints sit 0.01 apart must
    stay unconnected while the curves remain tangent."""
    sk = Sketch(P)
    aid_a, center_a, s_a, _e = _add_base_arc(sk)
    sk.add_constraint("fixed", (center_a,))
    delta = 0.005
    center_b = sk.add_point(3.0, 0.0)
    start_b = sk.add_point(3.0 + 2.0 * math.cos(delta), 2.0 * math.sin(delta))
    end_b = sk.add_point(3.0, 2.0)
    aid_b = sk.add_arc(center_b, start_b, end_b)
    sk.add_constraint("tangent", (aid_a, aid_b))
    result = solve_sketch(sk)
    assert result.status == "ok", result.status
    assert _dist(result.points[s_a], result.points[start_b]) > 1e-4


def test_e2e_arc_arc_touch_welds_and_tangents() -> None:
    """A 1e-7 endpoint gap on tangent arcs connects: endpoints weld and
    both radius vectors become collinear at the touch point."""
    sk = Sketch(P)
    aid_a, center_a, s_a, _e = _add_base_arc(sk)
    sk.add_constraint("fixed", (center_a,))
    center_b = sk.add_point(10.0, 0.0)
    start_b = sk.add_point(5.0 + 1e-7, 0.0)
    end_b = sk.add_point(10.0, 5.0)
    aid_b = sk.add_arc(center_b, start_b, end_b)
    sk.add_constraint("tangent", (aid_a, aid_b))
    result = solve_sketch(sk)
    assert result.status == "ok", result.status
    assert _dist(result.points[s_a], result.points[start_b]) <= 1e-6
    ra = (result.points[s_a][0] - result.points[center_a][0], result.points[s_a][1] - result.points[center_a][1])
    rb = (
        result.points[start_b][0] - result.points[center_b][0],
        result.points[start_b][1] - result.points[center_b][1],
    )
    assert _cross_frac(ra, rb) <= 1e-6


# ---------------------------------------------------------------------------
# item 6: kernel failure index mapping after retry passes
# ---------------------------------------------------------------------------


class _FakeFailSystem(slvs.SolverSystem):
    """Reports flag 1 forever; failures() appears only from the 2nd call."""

    solve_calls = 0
    fail_calls = 0

    def __init__(self) -> None:
        super().__init__()
        _FakeFailSystem.solve_calls = 0
        _FakeFailSystem.fail_calls = 0

    def solve(self) -> int:
        _FakeFailSystem.solve_calls += 1
        return 1

    def failures(self) -> list[int]:
        _FakeFailSystem.fail_calls += 1
        return [] if _FakeFailSystem.fail_calls == 1 else [1]


def test_kernel_failure_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slvs, "SolverSystem", _FakeFailSystem)
    sk = Sketch(P)
    cid, center = sk.add_circle_xy(0.0, 0.0, 5.0)
    rid = sk.add_constraint("radius", (cid,), 5.0)
    snap = _snapshot(sk)
    result = solve_sketch(sk, apply=True)
    assert result.status == "inconsistent"
    assert result.dof == -1
    assert result.conflicting == (rid,)
    assert result.unsupported == ()
    assert dict(result.points) == {center: (0.0, 0.0)}
    assert dict(result.radii) == {cid: 5.0}
    assert _FakeFailSystem.solve_calls == 2
    assert _FakeFailSystem.fail_calls == 3
    assert _snapshot(sk) == snap


# ---------------------------------------------------------------------------
# item 7: non-finite kernel params degrade to did_not_converge
# ---------------------------------------------------------------------------


class _NanParamsSystem(slvs.SolverSystem):
    def params(self, params_handle: object) -> list[float]:
        return [float("nan")] * len(params_handle)  # type: ignore[arg-type]


def test_non_finite_params_fail_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slvs, "SolverSystem", _NanParamsSystem)
    sk = Sketch(P)
    cid, center = sk.add_circle_xy(0.0, 0.0, 5.0)
    sk.add_constraint("fixed", (center,))
    sk.add_constraint("radius", (cid,), 5.0)
    snap = _snapshot(sk)
    result = solve_sketch(sk, apply=True)
    assert result.status == "did_not_converge"
    assert dict(result.points) == {center: (0.0, 0.0)}
    assert dict(result.radii) == {cid: 5.0}
    assert result.conflicting == ()
    assert _snapshot(sk) == snap


# ---------------------------------------------------------------------------
# item 8: unsupported constraints keep the kernel solution queryable
# ---------------------------------------------------------------------------


def test_unsupported_leaves_kernel_solution() -> None:
    sk = Sketch(P)
    pa = sk.add_point(0.0, 0.0)
    sk.add_constraint("fixed", (pa,))
    pb = sk.add_point(3.0, 0.0)
    sk.add_constraint("distance", (pa, pb), 7.0)
    q1 = sk.add_point(9.0, 9.0)
    q2 = sk.add_point(9.0, 9.0)
    degenerate = sk.add_line(q1, q2)
    cid, _center = sk.add_circle_xy(5.0, 5.0, 2.0)
    tid = sk.add_constraint("tangent", (degenerate, cid))
    snap = _snapshot(sk)
    result = solve_sketch(sk, apply=True)
    assert result.status == "unsupported"
    assert result.unsupported == (tid,)
    assert not result.ok
    assert result.points[pa] == (0.0, 0.0)
    assert result.points[pb] != (3.0, 0.0)
    assert abs(math.hypot(*result.points[pb]) - 7.0) <= 1e-6
    assert _snapshot(sk) == snap


# ---------------------------------------------------------------------------
# item 9: drag validation and list coordinates
# ---------------------------------------------------------------------------


def test_drag_validation_rejects_bad_inputs() -> None:
    sk = Sketch(P)
    lid, _p1, _p2 = sk.add_line_xy(0.0, 0.0, 4.0, 0.0)
    pt = sk.add_point(1.0, 3.0)
    with pytest.raises(SketchError):
        solve_sketch(sk, drag={lid: (1.0, 2.0)})
    with pytest.raises(SketchError):
        solve_sketch(sk, drag={pt: (True, 0.0)})
    with pytest.raises(SketchError):
        solve_sketch(sk, drag={pt: (0.0, 1.0, 2.0)})


def test_drag_accepts_list_target() -> None:
    sk = Sketch(P)
    cid, center = sk.add_circle_xy(0.0, 0.0, 5.0)
    sk.add_constraint("radius", (cid,), 5.0)
    result = solve_sketch(sk, drag={center: [1.0, 2.0]})
    assert result.status == "ok", result.status
    assert abs(result.points[center][0] - 1.0) <= 1e-6
    assert abs(result.points[center][1] - 2.0) <= 1e-6
    assert abs(result.radii[cid] - 5.0) <= 1e-6


# ---------------------------------------------------------------------------
# item 10: SolveResult properties
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status",
    ["ok", "inconsistent", "did_not_converge", "over_constrained", "unsupported", "empty"],
)
def test_solve_result_ok_flag(status: str) -> None:
    result = SolveResult(status, 0, {}, {}, (), ())
    assert result.ok == (status == "ok")


@pytest.mark.parametrize("dof", [0, 1, -1])
@pytest.mark.parametrize("status", ["ok", "unsupported", "inconsistent"])
def test_solve_result_fully_defined(status: str, dof: int) -> None:
    result = SolveResult(status, dof, {}, {}, (), ())
    assert result.fully_defined == (status == "ok" and dof == 0)


# ---------------------------------------------------------------------------
# item 11: set_geometry atomic radius validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 0.0, -1.0])
def test_set_geometry_rejects_bad_radius(bad: float) -> None:
    sk = Sketch(P)
    cid, _center = sk.add_circle_xy(0.0, 0.0, 5.0)
    snap = _snapshot(sk)
    with pytest.raises(SketchError):
        sk.set_geometry(radii={cid: bad})
    assert _snapshot(sk) == snap


def test_set_geometry_rejects_shape_and_unknown() -> None:
    sk = Sketch(P)
    cid, _center = sk.add_circle_xy(0.0, 0.0, 5.0)
    snap = _snapshot(sk)
    with pytest.raises(SketchError):
        sk.set_geometry(radii={"zz": 1.0})
    with pytest.raises(SketchError):
        sk.set_geometry(radii=[(cid, 1.0)])
    assert _snapshot(sk) == snap


def test_set_geometry_rejects_collapsed_arc() -> None:
    sk = Sketch(P)
    aid, c, s, e = _add_base_arc(sk)
    snap = _snapshot(sk)
    with pytest.raises(SketchError):
        sk.set_geometry(points={c: (2.0, 2.0), s: (2.0, 2.0), e: (2.0, 2.0)})
    assert _snapshot(sk) == snap


@pytest.mark.parametrize(
    ("radius", "bad_offset", "good_offset"),
    [(100.0, 2e-6, 5e-7), (1e6, 2e-3, 5e-4)],
)
def test_set_geometry_radius_tolerance_scales(
    radius: float, bad_offset: float, good_offset: float
) -> None:
    sk = Sketch(P)
    aid, _c, s, _e = _add_base_arc(sk, 0.0, 0.0, radius)
    snap = _snapshot(sk)
    with pytest.raises(SketchError):
        sk.set_geometry(points={s: (radius + bad_offset, 0.0)})
    assert _snapshot(sk) == snap
    sk.set_geometry(points={s: (radius + good_offset, 0.0)})
    assert sk.get(s).x == radius + good_offset


# ---------------------------------------------------------------------------
# item 12: arc collapse handling
# ---------------------------------------------------------------------------


def test_collapsed_arc_without_drag_raises() -> None:
    sk = Sketch(P)
    c = sk.add_point(0.0, 0.0)
    s = sk.add_point(1e-10, 0.0)
    e = sk.add_point(5e-11, 0.0)
    sk.add_arc(c, s, e)
    with pytest.raises(SketchSolverError) as excinfo:
        solve_sketch(sk)
    assert "ar1" in str(excinfo.value)


def test_dragged_arc_collapse_returns_inconsistent() -> None:
    sk = Sketch(P)
    aid, c, s, e = _add_base_arc(sk)
    result = solve_sketch(sk, drag={s: (0.0, 0.0), e: (0.0, 0.0)})
    assert result.status == "inconsistent"
    assert result.dof == -1
    assert result.points[c] == (0.0, 0.0)
    assert result.points[s] == (5.0, 0.0)
    assert result.points[e] == (0.0, 5.0)
    assert dict(result.radii) == {}
    assert result.conflicting == ()
    assert result.unsupported == ()
