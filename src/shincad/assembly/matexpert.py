"""結合診斷 (MateXpert): which mates fight each other, which are redundant, and which one to suppress.

Two situations, as in SolidWorks:

* the mates cannot all hold (**conflict**): the smallest set of mates that cannot hold together is found by
  deleting mates one at a time while the rest stays unsatisfiable (the same "delete a mate and look" the MateXpert
  does), and every mate of that set is checked on its own: suppressing it alone must make the assembly solvable
  before it is offered as a way out;
* the mates hold but some say what others already say (**redundant**, 過度定義): found from the rank of the mates'
  Jacobian -- a mate is redundant when the others alone already give the same rank.

No Qt. ``inspect`` works on a built :class:`~shincad.assembly.problem.Problem`; ``diagnose_assembly`` builds one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from shincad.assembly import nested
from shincad.assembly.entities import describe_ref
from shincad.assembly.model import MATE_LABELS, Assembly
from shincad.assembly.problem import Problem, build_problem, library_shape
from shincad.assembly.solver import Body, Constraint, _jacobian, _rank, _stack, residual, solve

__all__ = [
    "MateIssue", "MateReport", "Suggestion", "conflict_core", "diagnose_assembly", "inspect", "mate_text",
    "redundant_constraints",
]

#: Beyond these sizes the redundancy test / the conflict search is skipped (they are for the tree and a dialog, not
#: for huge assemblies; a conflict is still reported, just not narrowed down).
MAX_REDUNDANCY_CONSTRAINTS = 40
MAX_REDUNDANCY_BODIES = 16
MAX_CORE_SOLVES = 60


@dataclass
class Suggestion:
    mate_id: str
    text: str


@dataclass
class MateIssue:
    #: "conflict" (the mates cannot all hold) | "redundant" (they hold, some repeat others)
    kind: str
    #: Ids of the mates of the set, in the order they were made.
    mates: list[str]
    #: Ids of the components the set ties together.
    components: list[str]
    explanation: str
    #: Mates whose suppression alone resolves the issue, the best one first.
    suggestions: list[Suggestion] = field(default_factory=list)


@dataclass
class MateReport:
    solved: bool
    issues: list[MateIssue] = field(default_factory=list)

    @property
    def conflict_mates(self) -> list[str]:
        return [m for issue in self.issues if issue.kind == "conflict" for m in issue.mates]

    @property
    def redundant_mates(self) -> list[str]:
        return [m for issue in self.issues if issue.kind == "redundant" for m in issue.mates]

    @property
    def components(self) -> list[str]:
        out: list[str] = []
        for issue in self.issues:
            for cid in issue.components:
                if cid not in out:
                    out.append(cid)
        return out


# -- the numbers ---------------------------------------------------------------------------------------


def _clusters(bodies: list[Body], constraints: list[Constraint]) -> list[tuple[list[int], list[Constraint]]]:
    """Groups of (free body indices, mates) that are tied together; the Jacobian of the whole is block diagonal."""
    parent = {i: i for i, b in enumerate(bodies) if not b.fixed}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for c in constraints:
        members = [i for i in c.bodies() if i in parent]
        for other in members[1:]:
            parent[find(other)] = find(members[0])
    free_of: dict[int, list[int]] = {}
    for i in parent:
        free_of.setdefault(find(i), []).append(i)
    cons_of: dict[int, list[Constraint]] = {}
    for c in constraints:
        members = [i for i in c.bodies() if i in parent]
        if members:
            cons_of.setdefault(find(members[0]), []).append(c)
    return [(free_of[root], cons) for root, cons in cons_of.items()]


def redundant_constraints(bodies: list[Body], constraints: list[Constraint]) -> list[str]:
    """Ids of the (consistent) mates that the other mates already imply (cluster by cluster; a cluster that is
    too big is skipped)."""
    poses = [b.pose for b in bodies]
    found: list[str] = []
    for free, cons in _clusters(bodies, constraints):
        if len(free) > MAX_REDUNDANCY_BODIES or len(cons) > MAX_REDUNDANCY_CONSTRAINTS:
            continue

        def fun(p: Any, cons: list[Constraint] = cons) -> np.ndarray:
            return _stack(cons, (), p)

        base = fun(poses)
        jac = _jacobian(fun, poses, free, base, central=True, eps=1e-5)
        rank = _rank(jac)[0]
        sizes = [len(residual(c, poses)) for c in cons]
        ends = np.cumsum(sizes)
        for k, c in enumerate(cons):
            if c.limits is not None:
                continue  # a 範圍 mate is an inequality: its rows are zero while inside the range, which is not redundancy
            keep = np.ones(jac.shape[0], dtype=bool)
            keep[ends[k] - sizes[k] : ends[k]] = False
            if _rank(jac[keep])[0] == rank:
                found.append(c.id)
    return found


def _cluster(constraints: list[Constraint], seed: Constraint) -> list[Constraint]:
    """The mates connected to ``seed`` through bodies (the world, ``-1``, does not connect anything)."""
    members = set(seed.bodies())
    chosen = {seed.id}
    grew = True
    while grew:
        grew = False
        for c in constraints:
            if c.id not in chosen and c.bodies() & members:
                chosen.add(c.id)
                members |= c.bodies()
                grew = True
    return [c for c in constraints if c.id in chosen]


def conflict_core(bodies: list[Body], constraints: list[Constraint], blamed: str) -> list[str]:
    """A smallest set of mates (ids) that cannot hold together; ``blamed`` is the first mate that fails when the
    mates are added in order. Falls back to the mates sharing a body with it when the search budget runs out."""
    by_id = {c.id: c for c in constraints}
    if blamed not in by_id:
        return [blamed]
    order = {c.id: i for i, c in enumerate(constraints)}
    pool = [c for c in _cluster(constraints, by_id[blamed]) if order[c.id] <= order[blamed]]
    core = list(pool)
    solves = 0
    for c in list(pool):
        if c.id == blamed or solves >= MAX_CORE_SOLVES:
            continue
        trial = [k for k in core if k.id != c.id]
        solves += 1
        if not solve(bodies, trial).converged:
            core = trial
    return [c.id for c in core]


# -- the words ----------------------------------------------------------------------------------------


def _component_name(assembly: Assembly, component_id: str | None) -> str | None:
    if not component_id:
        return None
    try:
        return nested.component_record(assembly, component_id).name
    except KeyError:
        return component_id


def mate_text(assembly: Assembly, mate_id: str) -> str:
    """「距離1（距離）：plate-1 的面 ↔ plate-2 的面，25 mm」 -- one line that says what the mate asks for."""
    try:
        mate = assembly.mate(mate_id)
    except KeyError:
        from shincad.assembly.problem import _mate_label

        return _mate_label(assembly, mate_id)
    parts = [describe_ref(ref, _component_name(assembly, ref.component)) for ref in mate.refs]
    text = f"{mate.name}（{MATE_LABELS.get(mate.type, mate.type)}）：{' ↔ '.join(parts)}"
    if mate.type == "distance":
        text += f"，{mate.value:g} mm"
    elif mate.type == "angle":
        text += f"，{mate.value:g}°"
    return text


def _same_geometry(assembly: Assembly, a: str, b: str) -> bool:
    try:
        ma, mb = assembly.mate(a), assembly.mate(b)
    except KeyError:
        return False

    def key(mate: Any) -> frozenset:
        return frozenset((r.component, r.kind, str(r.selector), r.name) for r in mate.refs)

    return key(ma) == key(mb)


def _explain_conflict(assembly: Assembly, ids: list[str], component_names: list[str]) -> str:
    names = "、".join(f"「{n}」" for n in component_names)
    if len(ids) == 2 and _same_geometry(assembly, ids[0], ids[1]):
        first, second = assembly.mate(ids[0]), assembly.mate(ids[1])
        if first.type == second.type == "distance" and abs(first.value - second.value) > 1e-9:
            return (
                f"「{first.name}」與「{second.name}」限制同一對幾何的距離，但數值不同"
                f"（{first.value:g} mm 與 {second.value:g} mm），無法同時成立。"
            )
        return f"「{first.name}」與「{second.name}」限制同一對幾何，但要求的關係互相矛盾。"
    where = f"（涉及 {names}）" if names else ""
    return f"這 {len(ids)} 個結合彼此矛盾，無法同時滿足{where}：它們對零組件相對位置的要求湊不在一起。"


def _explain_redundant(assembly: Assembly, ids: list[str], component_names: list[str]) -> str:
    names = "、".join(f"「{n}」" for n in component_names)
    return (
        f"這 {len(ids)} 個結合可以同時成立，但其中有重複：去掉任何一個，零組件（{names}）的位置都不會改變，"
        "屬於過度定義。重新編輯尺寸或更改零件時，重複的結合容易變成衝突。"
    )


def _components_of(problem: Problem, constraints: list[Constraint], ids: list[str]) -> list[str]:
    by_id = {c.id: c for c in constraints}
    names = {i: b.id for i, b in enumerate(problem.bodies)}
    out: list[str] = []
    for mate_id in ids:
        c = by_id.get(mate_id)
        if c is None:
            continue
        for i in sorted(c.bodies()):
            cid = names[i]
            if cid not in out:
                out.append(cid)
    return out


# -- the report -------------------------------------------------------------------------------------------


def inspect(assembly: Assembly, problem: Problem, *, solved: bool, blamed: str | None = None) -> MateReport:
    """Narrow down the trouble of a built ``problem``: ``solved`` says whether the mates hold (then only the
    redundant ones are looked for), ``blamed`` is the first mate that failed to be added when they do not."""
    report = MateReport(solved)
    constraints = problem.constraints
    bodies = problem.bodies
    order = {m.id: i for i, m in enumerate(assembly.mates)}

    def sort_key(mate_id: str) -> tuple[int, str]:
        return (order.get(mate_id, len(order)), mate_id)

    if not solved:
        if blamed is None:
            return report
        ids = sorted(conflict_core(bodies, constraints, blamed), key=sort_key)
        comps = _components_of(problem, constraints, ids)
        report.issues.append(
            MateIssue(
                "conflict", ids, comps,
                _explain_conflict(assembly, ids, [_component_name(assembly, c) or c for c in comps]),
                _suggest(assembly, bodies, constraints, ids),
            )
        )
        return report
    redundant = sorted(redundant_constraints(bodies, constraints), key=sort_key)
    if redundant:
        comps = _components_of(problem, constraints, redundant)
        report.issues.append(
            MateIssue(
                "redundant", redundant, comps,
                _explain_redundant(assembly, redundant, [_component_name(assembly, c) or c for c in comps]),
                _suggest_redundant(assembly, redundant),
            )
        )
    return report


def _suggest(assembly: Assembly, bodies: list[Body], constraints: list[Constraint], ids: list[str]) -> list[Suggestion]:
    """The mates of the conflict whose suppression alone makes everything hold, the latest-made first (the one
    that was added when it started to fail is the likeliest culprit)."""
    out: list[Suggestion] = []
    for mate_id in reversed(ids):
        if mate_id not in {m.id for m in assembly.mates}:
            continue
        rest = [c for c in constraints if c.id != mate_id]
        if solve(bodies, rest).converged:
            out.append(Suggestion(mate_id, f"抑制「{assembly.mate(mate_id).name}」後其餘結合就能全部成立"))
    return out


def _suggest_redundant(assembly: Assembly, ids: list[str]) -> list[Suggestion]:
    known = {m.id for m in assembly.mates}
    return [
        Suggestion(mate_id, f"抑制「{assembly.mate(mate_id).name}」不會改變零組件位置，只是去掉重複的限制")
        for mate_id in reversed(ids)
        if mate_id in known
    ][:1]


def diagnose_assembly(assembly: Assembly, shape_of=library_shape) -> MateReport:  # type: ignore[no-untyped-def]
    """Solve ``assembly``'s mates and explain the trouble in them (conflicts, or redundancy when they hold)."""
    from shincad.assembly.solver import diagnose

    problem = build_problem(assembly, shape_of)
    result = solve(problem.bodies, problem.constraints)
    if result.converged:
        for body, pose in zip(problem.bodies, result.poses):
            body.pose = pose
        return inspect(assembly, problem, solved=True)
    diagnosis = diagnose(problem.bodies, problem.constraints)
    return inspect(assembly, problem, solved=False, blamed=diagnosis.conflict)
