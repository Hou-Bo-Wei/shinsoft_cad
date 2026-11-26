"""Randomized solve loop: sketches built from random points/lines/circles with
consistent-by-construction constraints, then perturbed before solving.

Kernel behavior note: two "diameter" bindings on the same circle (e.g. radius
30 + diameter 60) are rejected by SolveSpace with flag=1 even when numerically
consistent, so the fuzz builder only uses one size constraint per circle.
"""

import math
import random

import pytest

from shincad.sketch import Sketch, SketchPlane, solve_sketch

P = SketchPlane.named("top")


def build_case(rng):
    sk = Sketch(P)
    n = rng.randint(3, 6)
    orig = {}
    pids = []
    for i in range(n):
        orig[f"v{i}"] = (rng.uniform(-5.0, 5.0), rng.uniform(-5.0, 5.0))
        pids.append(f"v{i}")
    parent = {p: p for p in pids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def merge(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    pairs = [(pids[i], pids[j]) for i in range(n) for j in range(i + 1, n)]
    rng.shuffle(pairs)
    n_lines = rng.randint(0, n)
    line_pairs = pairs[:n_lines]
    for a, b in line_pairs:
        merge(a, b)
    circles = []
    for _ in range(rng.randint(0, 2)):
        cpoint = rng.choice(pids)
        circles.append((cpoint, rng.uniform(0.5, 4.0)))

    constraints = []
    used = set()
    types = ["fixed", "horizontal", "vertical", "coincident", "distance"]
    target_count = rng.randint(1, n + 3)
    tries = 0
    while len(constraints) < target_count and tries < target_count + 60:
        tries += 1
        ctype = rng.choice(types)
        refs = tuple(rng.sample(pids, 1 if ctype == "fixed" else 2))
        key = (ctype, frozenset(refs))
        line_key = None
        if ctype in ("horizontal", "vertical") and len(refs) == 2:
            line_key = (ctype, frozenset(("L", refs[0], refs[1])))
        if key in used or (line_key and line_key in used):
            continue
        used.add(key)
        if line_key:
            used.add(line_key)
        constraints.append((ctype, refs))
        if ctype == "coincident":
            merge(refs[0], refs[1])
    groups = {}
    for p in pids:
        groups.setdefault(find(p), []).append(p)
    final = {}
    for members in groups.values():
        rep = min(members)
        for m in members:
            final[m] = orig[rep]
    pmap = {}
    for p in pids:
        pmap[p] = sk.add_point(*final[p])
    for a, b in line_pairs:
        sk.add_line(pmap[a], pmap[b])
    for cpoint, radius in circles:
        sk.add_circle_xy(*final[cpoint], radius)
    for ctype, refs in constraints:
        rrefs = tuple(pmap[x] for x in refs)
        if ctype == "distance":
            p_a, p_b = final[refs[0]], final[refs[1]]
            val = math.hypot(p_b[0] - p_a[0], p_b[1] - p_a[1])
            sk.add_constraint(ctype, rrefs, val)
        else:
            sk.add_constraint(ctype, rrefs)
    return sk, pmap


def test_fuzz_80_cases_random_sketches():
    rng = random.Random(7)
    ok_count = 0
    fail_statuses = []
    for i in range(80):
        sk, pmap = build_case(rng)
        cid_all = {c.id for c in sk.constraints}
        perturbed = {
            p: (
                sk.get(p).x + rng.uniform(-0.05, 0.05),
                sk.get(p).y + rng.uniform(-0.05, 0.05),
            )
            for p in pmap.values()
        }
        sketch_pids = [p.id for p in sk.points]
        sk.set_geometry(
            points={pid: perturbed[pid] for pid in sketch_pids if pid in perturbed}
        )
        input_pts = {p.id: (p.x, p.y) for p in sk.points}
        r = solve_sketch(sk, apply=False)
        assert set(r.conflicting) <= cid_all, (i, r.status, r.conflicting, cid_all)
        assert set(r.unsupported) <= cid_all, (i, r.status, r.unsupported)
        assert not (set(r.conflicting) & set(r.unsupported)), (i, r.status)
        assert r.status in (
            "ok",
            "inconsistent",
            "did_not_converge",
            "over_constrained",
        ), (i, r.status)
        if r.status == "ok":
            ok_count += 1
            pts = dict(r.points)
            for c in sk.constraints:
                if c.type == "fixed":
                    fx, fy = input_pts[c.refs[0]]
                    sx, sy = pts[c.refs[0]]
                    assert math.hypot(sx - fx, sy - fy) <= 1e-6, (i, c.id, "fixed")
                elif c.type == "coincident":
                    a = pts[c.refs[0]]
                    b = pts[c.refs[1]]
                    assert math.hypot(a[0] - b[0], a[1] - b[1]) <= 1e-6, (
                        i,
                        c.id,
                        "coincident",
                    )
                elif c.type == "horizontal" and len(c.refs) == 2:
                    y1 = pts[c.refs[0]][1]
                    y2 = pts[c.refs[1]][1]
                    assert abs(y1 - y2) <= 1e-6, (i, c.id, "horizontal")
                elif c.type == "vertical" and len(c.refs) == 2:
                    x1 = pts[c.refs[0]][0]
                    x2 = pts[c.refs[1]][0]
                    assert abs(x1 - x2) <= 1e-6, (i, c.id, "vertical")
                elif c.type == "distance":
                    a = pts[c.refs[0]]
                    b = pts[c.refs[1]]
                    if a == b:
                        continue
                    got = math.hypot(b[0] - a[0], b[1] - a[1])
                    assert abs(got - c.value) <= 1e-6, (i, c.id, "distance", got)
        else:
            fail_statuses.append(r.status)
            # non-ok results must not move geometry: points stay at input coords
            assert dict(r.points) == {
                p.id: (p.x, p.y) for p in sk.points
            }, (i, r.status, "writeback")
    rate = 1 - ok_count / 80
    assert rate <= 0.30, (rate, fail_statuses)


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
