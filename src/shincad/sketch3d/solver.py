"""Constraint solver of the 3D sketch.

python-solvespace is used for the 2D sketch, but its 3D ``PARALLEL`` constraint aborts the whole process with a
native assertion, so the 3D sketch has its own small damped Gauss-Newton (Levenberg-Marquardt) solver. Every
relation is a smooth residual on the coordinates of a few points; the Jacobian is taken numerically per relation,
and the degrees of freedom are the number of coordinates minus the rank of the Jacobian at the solution.

Status values: ``empty``, ``ok``, ``inconsistent`` (relations contradict each other; ``conflicting`` names the
relations whose removal makes the rest solvable) and ``unsupported`` (a relation refers to something that is gone).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from shincad.sketch3d.model import AXIS_TYPES, Sketch3D

__all__ = ["Solve3Result", "solve_sketch3d"]

Vec3 = tuple[float, float, float]
TOLERANCE = 1e-7
_EPS = 1e-12
_MAX_ITERATIONS = 80


@dataclass(frozen=True)
class Solve3Result:
    status: str
    dof: int
    points: dict[str, Vec3]
    conflicting: tuple[str, ...] = ()

    @property
    def fully_defined(self) -> bool:
        return self.status == "ok" and self.dof == 0


@dataclass
class _Term:
    owner: str  # constraint id ("" for drag terms)
    point_ids: list[str]
    fn: Callable[[list[np.ndarray]], np.ndarray]
    weight: float = 1.0


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > _EPS else v


def _line_points(sketch: Sketch3D, ref: str) -> tuple[str, str] | None:
    line = sketch.lines.get(ref)
    return (line.p1, line.p2) if line is not None else None


def _terms_of(sketch: Sketch3D) -> tuple[list[_Term], list[str]]:
    terms: list[_Term] = []
    unsupported: list[str] = []
    for c in sketch.constraints.values():
        try:
            term = _term_of(sketch, c)
        except KeyError:
            term = None
        if term is None:
            unsupported.append(c.id)
        else:
            terms.append(term)
    return terms, unsupported


def _term_of(sketch: Sketch3D, c) -> _Term | None:  # type: ignore[no-untyped-def]
    t = c.type
    refs = c.refs
    if any(r not in sketch.points and r not in sketch.lines for r in refs):
        return None
    if t in AXIS_TYPES:
        a, b = _line_points(sketch, refs[0]) or (refs[0], refs[1])
        axis = AXIS_TYPES[t]
        others = [i for i in range(3) if i != axis]
        return _Term(c.id, [a, b], lambda P, o=others: np.array([P[1][o[0]] - P[0][o[0]], P[1][o[1]] - P[0][o[1]]]))
    if t == "coincident":
        return _Term(c.id, [refs[0], refs[1]], lambda P: P[0] - P[1])
    if t == "fixed":
        target = np.array(c.value, dtype=float)
        return _Term(c.id, [refs[0]], lambda P, v=target: P[0] - v)
    if t in ("parallel", "perpendicular", "equal"):
        a, b = _line_points(sketch, refs[0]), _line_points(sketch, refs[1])
        if a is None or b is None:
            return None
        ids = [a[0], a[1], b[0], b[1]]
        if t == "parallel":
            return _Term(c.id, ids, lambda P: np.cross(_unit(P[1] - P[0]), _unit(P[3] - P[2])))
        if t == "perpendicular":
            return _Term(c.id, ids, lambda P: np.array([float(np.dot(_unit(P[1] - P[0]), _unit(P[3] - P[2])))]))
        return _Term(c.id, ids, lambda P: np.array([float(np.linalg.norm(P[1] - P[0]) - np.linalg.norm(P[3] - P[2]))]))
    if t in ("distance", "length"):
        a, b = _line_points(sketch, refs[0]) or (refs[0], refs[1])
        value = float(c.value)
        return _Term(c.id, [a, b], lambda P, v=value: np.array([float(np.linalg.norm(P[1] - P[0])) - v]))
    if t in ("coord_x", "coord_y", "coord_z"):
        axis = "xyz".index(t[-1])
        value = float(c.value)
        return _Term(c.id, [refs[0]], lambda P, i=axis, v=value: np.array([P[0][i] - v]))
    return None


class _System:
    def __init__(self, sketch: Sketch3D, terms: list[_Term]) -> None:
        self.ids = list(sketch.points)
        self.index = {pid: i for i, pid in enumerate(self.ids)}
        self.terms = terms
        self.x0 = np.array([sketch.points[i].xyz for i in self.ids], dtype=float).reshape(-1)

    def _points(self, x: np.ndarray, ids: list[str]) -> list[np.ndarray]:
        return [x[3 * self.index[i]: 3 * self.index[i] + 3].copy() for i in ids]

    def residual(self, x: np.ndarray, terms: list[_Term] | None = None) -> np.ndarray:
        parts = [t.weight * np.atleast_1d(t.fn(self._points(x, t.point_ids))) for t in (terms or self.terms)]
        return np.concatenate(parts) if parts else np.zeros(0)

    def linearize(self, x: np.ndarray, terms: list[_Term]) -> tuple[np.ndarray, np.ndarray]:
        rows: list[np.ndarray] = []
        values: list[np.ndarray] = []
        n = len(x)
        for t in terms:
            pts = self._points(x, t.point_ids)
            base = t.weight * np.atleast_1d(t.fn(pts))
            m = len(base)
            block = np.zeros((m, n))
            for k, pid in enumerate(t.point_ids):
                col = 3 * self.index[pid]
                for axis in range(3):
                    h = 1e-6 * max(1.0, abs(pts[k][axis]))
                    plus = [p.copy() for p in pts]
                    minus = [p.copy() for p in pts]
                    plus[k][axis] += h
                    minus[k][axis] -= h
                    d = (t.weight * np.atleast_1d(t.fn(plus)) - t.weight * np.atleast_1d(t.fn(minus))) / (2 * h)
                    block[:, col + axis] += d
            rows.append(block)
            values.append(base)
        if not rows:
            return np.zeros((0, n)), np.zeros(0)
        return np.vstack(rows), np.concatenate(values)

    def solve(self, x: np.ndarray, terms: list[_Term]) -> tuple[np.ndarray, float]:
        """Levenberg-Marquardt from ``x``; returns the solution and the largest residual."""
        lam = 1e-3
        r = self.residual(x, terms)
        cost = float(r @ r)
        for _ in range(_MAX_ITERATIONS):
            if r.size == 0 or float(np.max(np.abs(r))) < TOLERANCE * 0.1:
                break
            J, r = self.linearize(x, terms)
            g = J.T @ r
            A = J.T @ J
            improved = False
            for _ in range(12):
                try:
                    dx = -np.linalg.solve(A + lam * np.eye(len(x)), g)
                except np.linalg.LinAlgError:
                    lam *= 10.0
                    continue
                trial = x + dx
                r_trial = self.residual(trial, terms)
                cost_trial = float(r_trial @ r_trial)
                if cost_trial < cost:
                    x, r, cost = trial, r_trial, cost_trial
                    lam = max(lam / 5.0, 1e-12)
                    improved = True
                    break
                lam *= 8.0
            if not improved:
                break
        peak = float(np.max(np.abs(r))) if r.size else 0.0
        return x, peak

    def dof(self, x: np.ndarray) -> int:
        J, _ = self.linearize(x, self.terms)
        if J.shape[0] == 0:
            return len(x)
        s = np.linalg.svd(J, compute_uv=False)
        if s.size == 0 or float(s[0]) < _EPS:
            return len(x)
        rank = int(np.sum(s > float(s[0]) * 1e-7))
        return len(x) - rank


def solve_sketch3d(
    sketch: Sketch3D, *, apply: bool = True, drag: dict[str, Vec3] | None = None
) -> Solve3Result:
    """Solve the relations; with ``apply`` the solved coordinates are written back into ``sketch``.

    ``drag`` maps point ids to the places the pointer wants them: they act as soft targets (the relations win),
    which is how dragging a point in the editor works.
    """
    if not sketch.points:
        return Solve3Result("empty", 0, {})
    terms, unsupported = _terms_of(sketch)
    system = _System(sketch, terms)
    x = system.x0.copy()
    if drag:
        soft = [
            _Term("", [pid], lambda P, v=np.array(target, dtype=float): P[0] - v, weight=0.05)
            for pid, target in drag.items() if pid in system.index
        ]
        x, _ = system.solve(x, terms + soft)
    x, peak = system.solve(x, terms)
    if peak > TOLERANCE:
        conflicting = _find_conflicts(system, terms)
        stored = {i: sketch.points[i].xyz for i in system.ids}
        return Solve3Result("inconsistent", -1, stored, conflicting)
    out = {pid: (float(x[3 * i]), float(x[3 * i + 1]), float(x[3 * i + 2])) for pid, i in system.index.items()}
    dof = system.dof(x)
    if apply:
        for pid, (px, py, pz) in out.items():
            point = sketch.points[pid]
            point.x, point.y, point.z = px, py, pz
    status = "unsupported" if unsupported else "ok"
    return Solve3Result(status, dof, out, tuple(unsupported))


def _find_conflicts(system: _System, terms: list[_Term]) -> tuple[str, ...]:
    """Relations whose removal lets the rest solve (all failing ones when no single removal does)."""
    culprits: list[str] = []
    for skip in terms:
        rest = [t for t in terms if t is not skip]
        _, peak = system.solve(system.x0.copy(), rest)
        if peak <= TOLERANCE:
            culprits.append(skip.owner)
    if culprits:
        return tuple(culprits)
    x, _ = system.solve(system.x0.copy(), terms)
    failing = []
    for t in terms:
        if float(np.max(np.abs(system.residual(x, [t])))) > TOLERANCE:
            failing.append(t.owner)
    return tuple(failing)


def is_fully_defined(sketch: Sketch3D) -> bool:
    """True when the sketch solves and nothing can move any more."""
    return solve_sketch3d(sketch, apply=False).fully_defined


