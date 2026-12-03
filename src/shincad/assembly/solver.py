"""Mate solver for rigid bodies (6 DOF each), pure numpy.

Every body has a 4x4 pose (body-local to world). A :class:`Constraint` ties a geometric
:class:`Entity` of one body (``-1`` = the world) to an entity of another one and contributes
residuals that are zero when the mate is satisfied. :func:`solve` runs Levenberg-Marquardt on
the poses of the non-fixed bodies (translation plus a rotation vector applied from the left each
step, so there is no rotation-vector singularity). :func:`analyze` counts the remaining degrees
of freedom from the rank of the Jacobian, and :func:`diagnose` names the mate that cannot be
satisfied together with the ones before it.

Conventions: plane normals point out of the material; ``aligned`` means "same direction".
Distances are mm, angles degrees (in the constraint ``value``), radians internally.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np

from shincad.assembly.poses import rotation_exp

__all__ = [
    "Body",
    "BodyDof",
    "Constraint",
    "Diagnosis",
    "DofReport",
    "Entity",
    "MATE_KINDS",
    "SolveResult",
    "TANGENT_HELP",
    "EXTENDED_TYPES",
    "analyze",
    "commit_couplings",
    "diagnose",
    "drag_pose",
    "drag_point",
    "mate_is_valid",
    "measure_angle",
    "solve",
    "tangent_error",
]

#: Residual tolerance (mm / unitless) under which a mate counts as satisfied.
SATISFIED_TOL = 1e-6
_SOLVE_TOL = 1e-9
_FD_EPS = 1e-6
_RANK_TOL = 1e-6
_HOLD_TURN = 1.0
_HOLD_SLIDE = 1e-3
_RANK_ORDER = {"plane": 0, "line": 1, "point": 2, "curve": 3}


@dataclass
class Entity:
    """Geometry a mate refers to, in the coordinates of its body.

    ``plane``: ``point`` on the plane, ``direction`` = outward normal. ``line``: ``point`` and
    ``direction`` (an axis, optionally of a cylinder/circle with ``radius``). ``point``.
    """

    kind: str
    point: np.ndarray
    direction: np.ndarray | None = None
    radius: float | None = None
    #: ``curve`` only (an edge chain, for the 路徑 mate): the polyline in body coordinates, shape (N, 3).
    path: np.ndarray | None = None
    #: ``line`` only: the line is the axis of a circular *edge* (its direction is the circle's normal), not of a
    #: cylinder face -- a coincident mate with a plane then puts the whole circle into the plane.
    circle: bool = False

    def __post_init__(self) -> None:
        if self.path is not None:
            self.path = np.asarray(self.path, dtype=float)
        self.point = np.asarray(self.point, dtype=float)
        if self.direction is not None:
            d = np.asarray(self.direction, dtype=float)
            norm = float(np.linalg.norm(d))
            self.direction = d / norm if norm > 1e-15 else d
        if self.kind not in _RANK_ORDER:
            raise ValueError(f"未知的幾何類型 {self.kind!r}")
        if self.kind in ("plane", "line") and self.direction is None:
            raise ValueError(f"{self.kind} 需要方向")
        if self.kind == "curve" and (self.path is None or len(self.path) < 2):
            raise ValueError("curve 需要至少兩個取樣點")


@dataclass
class Body:
    id: str
    pose: np.ndarray
    fixed: bool = False


@dataclass
class Constraint:
    """One mate. ``a``/``b`` are body indices (``-1`` = world, entity then in world coordinates)."""

    id: str
    type: str
    a: int
    b: int
    ea: Entity | None = None
    eb: Entity | None = None
    value: float = 0.0
    flip: bool = False
    aligned: bool = True
    relative: np.ndarray | None = None  # lock: pose of b in the frame of a
    #: angle only: the axis the angle is signed about, in the frame of body ``a`` (world when ``a`` is -1).
    #: ``None`` keeps the old unsigned behaviour (the nearest of the mirrored solutions).
    ref_dir: np.ndarray | None = None
    #: Entities beyond the first two: 寬度 (the two tab faces) and 對稱 (the plane), as (body index, entity).
    others: list[tuple[int, "Entity"]] = field(default_factory=list)
    #: distance / angle only: (min, max) limits in the same units as ``value`` (``None`` = unlimited side).
    limits: tuple[float | None, float | None] | None = None
    #: gear / rack_pinion / screw only: the coupling state (see ``assembly.couplings``).
    coupling: object | None = None

    def bodies(self) -> set[int]:
        """Indices of every body the mate touches (the world, ``-1``, excluded)."""
        found = {self.a, self.b, *(body for body, _ in self.others)}
        found.discard(-1)
        return found


#: type -> allowed (kind, kind) pairs (unordered).
MATE_KINDS: dict[str, set[frozenset[str]]] = {
    "coincident": {
        frozenset(p)
        for p in (("plane",), ("plane", "line"), ("plane", "point"), ("line",), ("line", "point"), ("point",))
    },
    "parallel": {frozenset(p) for p in (("plane",), ("plane", "line"), ("line",))},
    "perpendicular": {frozenset(p) for p in (("plane",), ("plane", "line"), ("line",))},
    "tangent": {
        frozenset(p) for p in (("plane", "line"), ("plane", "point"), ("line",), ("line", "point"), ("point",))
    },
    "concentric": {frozenset(("line",))},
    "distance": {
        frozenset(p)
        for p in (("plane",), ("plane", "line"), ("plane", "point"), ("line",), ("line", "point"), ("point",))
    },
    "angle": {frozenset(p) for p in (("plane",), ("plane", "line"), ("line",))},
    "lock": set(),
    # advanced / mechanical mates (see ``assembly.couplings``); width and symmetric check their own entity kinds
    "width": set(),
    "symmetric": set(),
    "gear": {frozenset(("line",))},
    "rack_pinion": {frozenset(("line",))},
    "screw": {frozenset(("line",))},
    "path": {frozenset(("point", "curve"))},
}

#: Mates that take more or fewer than two references / are solved by ``assembly.couplings``.
EXTENDED_TYPES = ("width", "symmetric", "gear", "rack_pinion", "screw", "path")


#: Tangent pairs that need a radius on the curved side(s): plane-point, line-line, line-point, point-point.
TANGENT_HELP = "相切可用的組合：平面–圓柱面、平面–球面、圓柱面–圓柱面（平行軸，外切；勾選反向為內切）、圓柱面–球面、球面–球面"


def tangent_error(ea: Entity, eb: Entity) -> str | None:
    """zh-TW reason why a tangent mate cannot join ``ea`` and ``eb`` (``None`` when it can)."""
    pair = tuple(sorted((ea.kind, eb.kind), key=_RANK_ORDER.__getitem__))
    if pair == ("plane", "line"):
        return None
    if pair == ("plane", "plane"):
        return f"平面與平面不能相切（請改用重合或距離）。{TANGENT_HELP}"
    if pair == ("plane", "point"):
        sphere = ea if ea.kind == "point" else eb
        return None if sphere.radius is not None else f"相切的點必須是球面（頂點沒有半徑）。{TANGENT_HELP}"
    curved = [e for e in (ea, eb) if e.kind != "plane"]
    if any(e.radius is None for e in curved):
        return f"相切需要圓柱面或球面（直線邊、頂點沒有半徑）。{TANGENT_HELP}"
    return None


def mate_is_valid(mate_type: str, kind_a: str | None, kind_b: str | None) -> bool:
    """True when ``mate_type`` can join entities of these kinds (lock needs none)."""
    if mate_type in ("lock", "width", "symmetric"):
        return True
    pairs = MATE_KINDS.get(mate_type)
    if not pairs or kind_a is None or kind_b is None:
        return False
    return frozenset((kind_a, kind_b)) in pairs


# ---------------------------------------------------------------------------
# residuals


def _world(entity: Entity, pose: np.ndarray | None) -> tuple[np.ndarray, np.ndarray | None]:
    if pose is None:
        return entity.point, entity.direction
    rot = pose[:3, :3]
    direction = None if entity.direction is None else rot @ entity.direction
    return rot @ entity.point + pose[:3, 3], direction


def _soft_norm(vector: np.ndarray) -> float:
    return math.sqrt(float(vector @ vector) + 1e-18)


def _pose_of(poses: Sequence[np.ndarray], index: int) -> np.ndarray | None:
    return None if index < 0 else poses[index]


def residual(c: Constraint, poses: Sequence[np.ndarray]) -> np.ndarray:
    """Residual vector of ``c`` (zero when satisfied); its length depends only on the mate."""
    pose_a, pose_b = _pose_of(poses, c.a), _pose_of(poses, c.b)
    if c.type in EXTENDED_TYPES:
        from shincad.assembly import couplings

        return couplings.residual(c, poses)
    if c.type == "lock":
        base_a = np.eye(4) if pose_a is None else pose_a
        base_b = np.eye(4) if pose_b is None else pose_b
        assert c.relative is not None
        return (base_b[:3] - (base_a @ c.relative)[:3]).ravel()
    assert c.ea is not None and c.eb is not None
    ea, eb, pa, pb = c.ea, c.eb, pose_a, pose_b
    if _RANK_ORDER[ea.kind] > _RANK_ORDER[eb.kind]:
        ea, eb, pa, pb = eb, ea, pb, pa
    p1, d1 = _world(ea, pa)
    p2, d2 = _world(eb, pb)
    sign = 1.0 if c.aligned else -1.0
    kinds = (ea.kind, eb.kind)
    delta = p2 - p1
    gap = -c.value if c.flip else c.value
    t = c.type
    if t in ("coincident", "concentric"):
        if kinds == ("plane", "plane"):
            return np.concatenate([d1 - sign * d2, [d1 @ delta]])
        if kinds == ("plane", "line"):
            if t == "coincident" and eb.circle:  # a circular edge lies in the plane: its normal is the plane's, centre on it
                return np.concatenate([np.cross(d1, d2), [d1 @ delta]])
            return np.array([d1 @ d2, d1 @ delta])
        if kinds == ("plane", "point"):
            return np.array([d1 @ delta])
        if kinds == ("line", "line"):
            return np.concatenate([d1 - sign * d2, np.cross(d1, delta)])
        if kinds == ("line", "point"):
            return np.cross(d1, delta)
        return delta
    if t == "parallel":
        if kinds == ("plane", "line"):
            return np.array([d1 @ d2])
        return d1 - sign * d2
    if t == "perpendicular":
        if kinds == ("plane", "line"):
            return np.cross(d1, d2)
        return np.array([d1 @ d2])
    if t == "tangent":
        return _tangent_residual(c, ea, eb, d1, d2, delta, sign, kinds)
    if t == "distance":
        if kinds == ("plane", "plane"):
            return np.concatenate([d1 - sign * d2, [_distance_gap(c, d1 @ delta, True)]])
        if kinds == ("plane", "line"):
            return np.array([d1 @ d2, _distance_gap(c, d1 @ delta, True)])
        if kinds == ("plane", "point"):
            return np.array([_distance_gap(c, d1 @ delta, True)])
        if kinds == ("line", "line"):
            return np.concatenate([d1 - sign * d2, [_distance_gap(c, _soft_norm(np.cross(d1, delta)), False)]])
        if kinds == ("line", "point"):
            return np.array([_distance_gap(c, _soft_norm(np.cross(d1, delta)), False)])
        return np.array([_distance_gap(c, _soft_norm(delta), False)])
    if t == "angle":
        axis = None
        if c.ref_dir is not None:
            axis = c.ref_dir if pose_a is None else pose_a[:3, :3] @ c.ref_dir
        if c.limits is not None:
            return _angle_limit_residual(d1, d2, sign, kinds, c.limits, axis, c.flip)
        return _angle_residual(d1, d2, sign, kinds, c.value, axis, c.flip)
    raise ValueError(f"未知的結合類型 {c.type!r}")


def _distance_gap(c: Constraint, x: float, signed: bool) -> float:
    """Residual of the measured distance ``x``: ``x - value`` or, with 距離範圍 limits, how far ``x`` is outside them.

    ``signed`` distances (to a plane) follow ``flip`` (the limits swap sides); the unsigned ones are lengths.
    """
    if c.limits is None:
        return x - (-c.value if c.flip and signed else c.value if signed else abs(c.value))
    low, high = c.limits
    if signed and c.flip:
        low, high = (None if high is None else -high), (None if low is None else -low)
    elif not signed and low is not None:
        low = max(low, 0.0)
    if low is not None and x < low:
        return x - low
    if high is not None and x > high:
        return x - high
    return 0.0


def _tangent_residual(
    c: Constraint, ea: Entity, eb: Entity, d1: np.ndarray, d2: np.ndarray, delta: np.ndarray, sign: float,
    kinds: tuple[str, str],
) -> np.ndarray:
    """Tangent mate: plane-cylinder, plane-sphere, cylinder-cylinder, cylinder-sphere, sphere-sphere.

    Between two curved bodies ``flip`` selects internal tangency (one inside the other) instead of external.
    """
    if kinds == ("plane", "line"):
        radius = eb.radius if eb.radius is not None else 0.0
        return np.array([d1 @ d2, d1 @ delta - sign * radius])
    if kinds == ("plane", "point"):
        return np.array([d1 @ delta - sign * float(eb.radius or 0.0)])
    r1, r2 = float(ea.radius or 0.0), float(eb.radius or 0.0)
    gap = abs(r1 - r2) if c.flip else r1 + r2
    if kinds == ("line", "line"):
        return np.concatenate([np.cross(d1, d2), [_soft_norm(np.cross(d1, delta)) - gap]])
    if kinds == ("line", "point"):
        return np.array([_soft_norm(np.cross(d1, delta)) - gap])
    return np.array([_soft_norm(delta) - gap])


def measure_angle(c: Constraint, poses: Sequence[np.ndarray]) -> float:
    """Angle (degrees) the two entities of ``c`` have now: 0..180 between directions, -90..90 for line-to-plane.

    A signed mate (``ref_dir`` set) reports -180..180 about its reference axis, and the negated value when flipped.
    """
    assert c.ea is not None and c.eb is not None
    ea, eb, pa, pb = c.ea, c.eb, _pose_of(poses, c.a), _pose_of(poses, c.b)
    if _RANK_ORDER[ea.kind] > _RANK_ORDER[eb.kind]:
        ea, eb, pa, pb = eb, ea, pb, pa
    _, d1 = _world(ea, pa)
    _, d2 = _world(eb, pb)
    assert d1 is not None and d2 is not None
    if (ea.kind, eb.kind) == ("plane", "line"):
        return math.degrees(math.atan2(float(d1 @ d2), float(np.linalg.norm(np.cross(d1, d2)))))
    u = d2 if c.aligned else -d2
    if c.ref_dir is not None:
        pose_a = _pose_of(poses, c.a)
        axis = c.ref_dir if pose_a is None else pose_a[:3, :3] @ c.ref_dir
        value = math.degrees(math.atan2(float(axis @ np.cross(d1, u)), float(d1 @ u)))
        return -value if c.flip else value
    return math.degrees(math.atan2(float(np.linalg.norm(np.cross(d1, u))), float(d1 @ u)))


#: Target angles closer than this (rad) to the degenerate directions are solved as parallel/perpendicular.
_APEX_TOL = 1e-12


def _angle_residual(
    d1: np.ndarray, d2: np.ndarray, sign: float, kinds: tuple[str, str], value_deg: float,
    axis: np.ndarray | None = None, flip: bool = False,
) -> np.ndarray:
    """Angle mate residual that stays well conditioned at 0, 90 and 180 degrees.

    The old ``cos`` residual has a zero gradient where the angle is 0 or 180 (and the ``sin`` one at 90
    for plane-line), so the solver crawled there and could not leave such a pose. Here the residual is
    the geodesic angle itself (``atan2(|d1 x d2|, d1 . d2)``), whose gradient has unit length everywhere
    except at the apex of the cone; a target exactly at the apex is solved as the plain parallel
    (or antiparallel) vector equation, which also reports the right degrees of freedom.

    With a reference ``axis`` the angle is signed (``atan2(axis . (d1 x u), d1 . u)``, the difference wrapped
    to +-180) so +30 and -30 are different poses and a sweep through 0 is smooth; ``flip`` negates the target
    (SolidWorks' reverse dimension).
    """
    if axis is not None and flip:
        value_deg = -value_deg
    theta = math.radians(value_deg)
    s, co = math.sin(theta), math.cos(theta)
    if kinds == ("plane", "line"):
        target = math.atan2(s, abs(co))  # line-to-plane angle, [-90, 90] degrees (same set as sin)
        if abs(target) > math.pi / 2 - _APEX_TOL:
            return d1 - math.copysign(1.0, target) * d2
        current = math.atan2(float(d1 @ d2), _soft_norm(np.cross(d1, d2)))
        return np.array([current - target])
    u = sign * d2
    if axis is not None:
        signed_target = math.atan2(s, co)  # (-180, 180] degrees
        if abs(signed_target) < _APEX_TOL:
            return d1 - u
        if abs(signed_target) > math.pi - _APEX_TOL:
            return d1 + u
        current = math.atan2(float(axis @ np.cross(d1, u)), float(d1 @ u))
        diff = current - signed_target
        return np.array([math.atan2(math.sin(diff), math.cos(diff))])
    target = math.atan2(abs(s), co)  # between the two directions, [0, 180] degrees (same set as cos)
    if target < _APEX_TOL:
        return d1 - u
    if target > math.pi - _APEX_TOL:
        return d1 + u
    return np.array([math.atan2(_soft_norm(np.cross(d1, u)), float(d1 @ u)) - target])


def _angle_limit_residual(
    d1: np.ndarray, d2: np.ndarray, sign: float, kinds: tuple[str, str],
    limits: tuple[float | None, float | None], axis: np.ndarray | None, flip: bool,
) -> np.ndarray:
    """角度範圍: zero while the angle (degrees) is inside ``limits``, otherwise the overshoot in radians."""
    if kinds == ("plane", "line"):
        current = math.degrees(math.atan2(float(d1 @ d2), _soft_norm(np.cross(d1, d2))))
    else:
        u = sign * d2
        if axis is not None:
            current = math.degrees(math.atan2(float(axis @ np.cross(d1, u)), float(d1 @ u)))
            current = -current if flip else current
        else:
            current = math.degrees(math.atan2(_soft_norm(np.cross(d1, u)), float(d1 @ u)))
    low, high = limits
    if low is not None and current < low:
        return np.array([math.radians(current - low)])
    if high is not None and current > high:
        return np.array([math.radians(current - high)])
    return np.zeros(1)


# ---------------------------------------------------------------------------
# core Levenberg-Marquardt


@dataclass
class SolveResult:
    poses: list[np.ndarray]
    converged: bool
    max_residual: float
    iterations: int
    #: constraint id -> largest absolute residual
    residuals: dict[str, float] = field(default_factory=dict)


Extra = Callable[[Sequence[np.ndarray]], np.ndarray]


def commit_couplings(constraints: Sequence[Constraint], poses: Sequence[np.ndarray]) -> None:
    """Remember the unwrapped rotation of every coupled body (gear / rack / screw) for the next solve."""
    for c in constraints:
        if c.coupling is not None:
            c.coupling.commit(c, poses)  # type: ignore[attr-defined]


def _stack(constraints: Sequence[Constraint], extras: Sequence[Extra], poses: Sequence[np.ndarray]) -> np.ndarray:
    parts = [residual(c, poses) for c in constraints]
    parts.extend(extra(poses) for extra in extras)
    return np.concatenate(parts) if parts else np.zeros(0)


def _moved(poses: Sequence[np.ndarray], free: Sequence[int], step: np.ndarray) -> list[np.ndarray]:
    out = list(poses)
    for slot, index in enumerate(free):
        delta = step[6 * slot : 6 * slot + 6]
        pose = out[index].copy()
        pose[:3, :3] = rotation_exp(delta[3:]) @ pose[:3, :3]
        pose[:3, 3] = pose[:3, 3] + delta[:3]
        out[index] = pose
    return out


def _jacobian(
    fun: Callable[[Sequence[np.ndarray]], np.ndarray],
    poses: Sequence[np.ndarray],
    free: Sequence[int],
    base: np.ndarray,
    *,
    central: bool = False,
    eps: float = _FD_EPS,
) -> np.ndarray:
    n = 6 * len(free)
    jac = np.zeros((base.size, n))
    for k in range(n):
        step = np.zeros(n)
        step[k] = eps
        plus = fun(_moved(poses, free, step))
        if central:
            minus = fun(_moved(poses, free, -step))
            jac[:, k] = (plus - minus) / (2.0 * eps)
        else:
            jac[:, k] = (plus - base) / eps
    return jac


def _levenberg_marquardt(
    fun: Callable[[Sequence[np.ndarray]], np.ndarray],
    poses: list[np.ndarray],
    free: list[int],
    *,
    max_iter: int,
    tol: float,
) -> tuple[list[np.ndarray], np.ndarray, int]:
    r = fun(poses)
    n = 6 * len(free)
    if n == 0 or r.size == 0:
        return poses, r, 0
    lam = 1e-3
    iterations = 0
    for iterations in range(1, max_iter + 1):
        if float(np.max(np.abs(r))) < tol:
            iterations -= 1
            break
        jac = _jacobian(fun, poses, free, r)
        grad = jac.T @ r
        hess = jac.T @ jac
        cost = 0.5 * float(r @ r)
        accepted = False
        for _ in range(14):
            try:
                step = np.linalg.solve(hess + lam * np.eye(n), -grad)
            except np.linalg.LinAlgError:
                lam *= 10.0
                continue
            trial = _moved(poses, free, step)
            trial_r = fun(trial)
            if 0.5 * float(trial_r @ trial_r) < cost:
                poses, r = trial, trial_r
                lam = max(lam * 0.3, 1e-12)
                accepted = True
                break
            lam *= 10.0
        if not accepted:
            break
    return poses, r, iterations


def _result(
    poses: list[np.ndarray], constraints: Sequence[Constraint], extras: Sequence[Extra], iterations: int
) -> SolveResult:
    residuals = {c.id: float(np.max(np.abs(residual(c, poses)), initial=0.0)) for c in constraints}
    worst = max(residuals.values(), default=0.0)
    for extra in extras:
        worst = max(worst, float(np.max(np.abs(extra(poses)), initial=0.0)))
    return SolveResult(poses, worst < SATISFIED_TOL, worst, iterations, residuals)


def _limit_value(c: Constraint, poses: Sequence[np.ndarray]) -> float:
    """Current distance (mm) or angle (degrees) of a limited mate, in the units of its limits."""
    if c.type == "angle":
        return measure_angle(c, poses)
    assert c.ea is not None and c.eb is not None
    probe = dataclasses.replace(c, limits=None, value=0.0, flip=False)
    x = float(residual(probe, poses)[-1])
    return -x if c.flip and "plane" in (c.ea.kind, c.eb.kind) else x


def _violated_bound(c: Constraint, poses: Sequence[np.ndarray]) -> float | None:
    """The limit a 範圍 mate is outside of at ``poses`` (``None`` when it is inside)."""
    assert c.limits is not None and c.ea is not None and c.eb is not None
    low, high = c.limits
    if c.type == "distance" and "plane" not in (c.ea.kind, c.eb.kind) and low is not None:
        low = max(low, 0.0)
    value = _limit_value(c, poses)
    if low is not None and value < low - 1e-12:
        return low
    if high is not None and value > high + 1e-12:
        return high
    return None


def _solve_core(
    poses: list[np.ndarray], free: list[int], constraints: Sequence[Constraint], extras: Sequence[Extra],
    max_iter: int, tol: float,
) -> tuple[list[np.ndarray], int]:
    def fun(p: Sequence[np.ndarray]) -> np.ndarray:
        return _stack(constraints, extras, p)

    poses, _, iterations = _levenberg_marquardt(fun, poses, free, max_iter=max_iter, tol=tol)
    return poses, iterations


def solve(
    bodies: Sequence[Body],
    constraints: Sequence[Constraint],
    extras: Sequence[Extra] = (),
    *,
    max_iter: int = 100,
    tol: float = _SOLVE_TOL,
) -> SolveResult:
    """Move the non-fixed bodies so every constraint holds; the input poses are not modified.

    A distance / angle mate with 範圍 limits is an inequality. The least-squares solver is happiest with smooth
    equations, so a limit the poses violate is pinned (solved as an equality at that limit) for this call, and
    a limit that only becomes violated while solving is pinned in the next round.
    """
    poses = [b.pose.copy() for b in bodies]
    free = [i for i, b in enumerate(bodies) if not b.fixed]
    limited = [c for c in constraints if c.limits is not None]
    iterations = 0
    if not limited:
        poses, iterations = _solve_core(poses, free, constraints, extras, max_iter, tol)
    else:
        pins: dict[str, float] = {}
        for _ in range(4):
            for c in limited:
                bound = _violated_bound(c, poses)
                if bound is not None:
                    pins[c.id] = bound
            active = [
                dataclasses.replace(c, limits=(pins[c.id], pins[c.id])) if c.id in pins else c for c in constraints
            ]
            poses, used = _solve_core(poses, free, active, extras, max_iter, tol)
            iterations += used
            if all(c.id in pins or _violated_bound(c, poses) is None for c in limited):
                break
    result = _result(poses, constraints, extras, iterations)
    if result.converged:
        commit_couplings(constraints, result.poses)
    return result


# ---------------------------------------------------------------------------
# dragging


def _drag(
    bodies: Sequence[Body],
    constraints: Sequence[Constraint],
    soft: Extra,
    extras: Sequence[Extra],
    mate_weight: float,
    exempt: int | None = None,
    refine: bool = False,
) -> SolveResult:
    start = [b.pose.copy() for b in bodies]
    free = [i for i, b in enumerate(bodies) if not b.fixed]

    def fun(p: Sequence[np.ndarray]) -> np.ndarray:
        hard = _stack(constraints, extras, p) * mate_weight
        # A pull back to where everything was keeps the bodies that are not dragged still. Turning is
        # priced much higher than sliding, so a free component follows the mouse by translating
        # instead of tilting about a far-away point.
        hold = (
            np.concatenate(
                [
                    np.concatenate([_HOLD_TURN * (p[i][:3, :3] - start[i][:3, :3]).ravel(),
                                    _HOLD_SLIDE * (p[i][:3, 3] - start[i][:3, 3])])
                    for i in free
                    if i != exempt
                ]
            )
            if any(i != exempt for i in free)
            else np.zeros(0)
        )
        return np.concatenate([hard, soft(p), hold])

    poses, _, _ = _levenberg_marquardt(fun, start, free, max_iter=25, tol=1e-7)
    if refine:
        # the pull toward "everything stays" also resists bodies the mates have to move along (a gear turned by
        # its partner, a rack rolled by its pinion): finish again with the pull toward the target alone
        def aimed(p: Sequence[np.ndarray]) -> np.ndarray:
            return np.concatenate([_stack(constraints, extras, p) * mate_weight, soft(p)])

        poses, _, _ = _levenberg_marquardt(aimed, poses, free, max_iter=20, tol=1e-9)
    # project back onto the mates exactly; the drag residual no longer takes part
    polished = [Body(b.id, poses[i], b.fixed) for i, b in enumerate(bodies)]
    return solve(polished, constraints, extras, max_iter=40)


def drag_point(
    bodies: Sequence[Body],
    constraints: Sequence[Constraint],
    index: int,
    local_point: Sequence[float],
    target: Sequence[float],
    extras: Sequence[Extra] = (),
    *,
    mate_weight: float = 30.0,
) -> SolveResult:
    """Pull ``local_point`` of body ``index`` toward the world point ``target`` within the mates."""
    local = np.asarray(local_point, dtype=float)
    goal = np.asarray(target, dtype=float)

    def soft(p: Sequence[np.ndarray]) -> np.ndarray:
        return p[index][:3, :3] @ local + p[index][:3, 3] - goal

    return _drag(bodies, constraints, soft, extras, mate_weight)


def drag_pose(
    bodies: Sequence[Body],
    constraints: Sequence[Constraint],
    index: int,
    target: np.ndarray,
    extras: Sequence[Extra] = (),
    *,
    mate_weight: float = 30.0,
) -> SolveResult:
    """Pull body ``index`` toward the pose ``target`` (rotation and position) within the mates."""
    goal = np.asarray(target, dtype=float)[:3]

    def soft(p: Sequence[np.ndarray]) -> np.ndarray:
        return (p[index][:3] - goal).ravel()

    return _drag(bodies, constraints, soft, extras, mate_weight, exempt=index, refine=True)


# ---------------------------------------------------------------------------
# degrees of freedom and conflicts


@dataclass
class BodyDof:
    id: str
    dof: int
    rotational: int
    translational: int
    #: "fixed" | "fully_defined" | "under_defined"
    status: str


@dataclass
class DofReport:
    total: int
    rank: int
    bodies: dict[str, BodyDof]
    #: motion basis of the free bodies: columns are unit (dx, dy, dz, wx, wy, wz) per body slot
    null_space: np.ndarray
    free: list[int]
    redundant: list[str] = field(default_factory=list)


def _rank(jac: np.ndarray) -> tuple[int, np.ndarray, np.ndarray]:
    if jac.size == 0:
        return 0, np.zeros(0), np.eye(jac.shape[1])
    _, sv, vt = np.linalg.svd(jac, full_matrices=True)
    rank = int(np.sum(sv > _RANK_TOL * max(1.0, float(sv[0]))))
    return rank, sv, vt


#: Assemblies with more free bodies than this are analysed cluster by cluster (the dense Jacobian grows with n squared).
_CLUSTER_MIN = 12


def _dof_of(
    bodies: Sequence[Body], constraints: Sequence[Constraint], extras: Sequence[Extra], poses: list[np.ndarray], free: list[int]
) -> tuple[int, np.ndarray, dict[str, BodyDof], np.ndarray]:
    """(rank, null-space basis, per-body DOF, base residual) of the mates over the bodies ``free``."""

    def fun(p: Sequence[np.ndarray]) -> np.ndarray:
        return _stack(constraints, extras, p)

    base = fun(poses)
    n = 6 * len(free)
    jac = _jacobian(fun, poses, free, base, central=True, eps=1e-5) if n else np.zeros((base.size, 0))
    rank, _, vt = _rank(jac) if n else (0, np.zeros(0), np.zeros((0, 0)))
    null = vt[rank:].T if n else np.zeros((0, 0))
    report: dict[str, BodyDof] = {}
    for slot, index in enumerate(free):
        rows = null[6 * slot : 6 * slot + 6, :]
        dof = _matrix_rank(rows)
        rotational = _matrix_rank(rows[3:6, :])
        status = "fully_defined" if dof == 0 else "under_defined"
        report[bodies[index].id] = BodyDof(bodies[index].id, dof, rotational, dof - rotational, status)
    return rank, null, report, base


def _analyze_clustered(
    bodies: Sequence[Body], constraints: Sequence[Constraint], poses: list[np.ndarray], free: list[int]
) -> DofReport:
    """Same result as the dense analysis, computed per group of bodies that are tied together by mates.

    Bodies that no mate connects to another free body are independent of each other, so the Jacobian is block
    diagonal; a 200-component assembly goes from seconds to a fraction of a second.
    """
    parent = {i: i for i in free}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for c in constraints:
        members = [i for i in c.bodies() if i in parent]
        for other in members[1:]:
            parent[find(other)] = find(members[0])
    groups: dict[int, list[int]] = {}
    for i in free:
        groups.setdefault(find(i), []).append(i)
    by_group: dict[int, list[Constraint]] = {}
    for c in constraints:
        members = [i for i in c.bodies() if i in parent]
        if members:
            by_group.setdefault(find(members[0]), []).append(c)
    slot_of = {index: slot for slot, index in enumerate(free)}
    report: dict[str, BodyDof] = {}
    blocks: list[tuple[list[int], np.ndarray]] = []
    rank = 0
    for root, members in groups.items():
        cons = by_group.get(root, [])
        if not cons:
            for i in members:
                report[bodies[i].id] = BodyDof(bodies[i].id, 6, 3, 3, "under_defined")
            blocks.append((members, np.eye(6 * len(members))))
            continue
        sub_rank, null, sub_report, _ = _dof_of(bodies, cons, (), poses, members)
        rank += sub_rank
        report.update(sub_report)
        blocks.append((members, null))
    width = sum(block.shape[1] for _, block in blocks)
    null_all = np.zeros((6 * len(free), width))
    col = 0
    for members, block in blocks:
        rows = np.concatenate([np.arange(6 * slot_of[i], 6 * slot_of[i] + 6) for i in members])
        null_all[rows, col : col + block.shape[1]] = block
        col += block.shape[1]
    for b in bodies:
        if b.fixed:
            report[b.id] = BodyDof(b.id, 0, 0, 0, "fixed")
    return DofReport(6 * len(free) - rank, rank, report, null_all, free, [])


def analyze(
    bodies: Sequence[Body],
    constraints: Sequence[Constraint],
    extras: Sequence[Extra] = (),
    *,
    find_redundant: bool = False,
) -> DofReport:
    """Degrees of freedom of every body at the current poses (call after :func:`solve`)."""
    poses = [b.pose for b in bodies]
    free = [i for i, b in enumerate(bodies) if not b.fixed]
    if not extras and not find_redundant and len(free) > _CLUSTER_MIN:
        return _analyze_clustered(bodies, constraints, poses, free)
    rank, null, report, _ = _dof_of(bodies, constraints, extras, poses, free)
    n = 6 * len(free)
    for b in bodies:
        if b.fixed:
            report[b.id] = BodyDof(b.id, 0, 0, 0, "fixed")
    redundant: list[str] = []
    if find_redundant and constraints and n:
        for skip, c in enumerate(constraints):
            rest = [k for k in constraints if k is not c]
            sub = _jacobian(lambda p, rest=rest: _stack(rest, extras, p), poses, free, _stack(rest, extras, poses), central=True, eps=1e-5)
            if _rank(sub)[0] == rank:
                redundant.append(c.id)
    return DofReport(n - rank, rank, report, null, free, redundant)


def _matrix_rank(matrix: np.ndarray) -> int:
    if matrix.size == 0:
        return 0
    sv = np.linalg.svd(matrix, compute_uv=False)
    return int(np.sum(sv > 1e-6))


@dataclass
class Diagnosis:
    ok: bool
    #: id of the first mate that cannot hold together with the ones before it
    conflict: str | None = None
    #: ids of the earlier mates that touch the same bodies as the conflicting one
    related: list[str] = field(default_factory=list)


def diagnose(bodies: Sequence[Body], constraints: Sequence[Constraint]) -> Diagnosis:
    """Add the mates one by one (in order) and report the first one that cannot be satisfied."""
    full = solve(bodies, constraints)
    if full.converged:
        return Diagnosis(True)
    accepted: list[Constraint] = []
    for c in constraints:
        trial = [*accepted, c]
        if not solve(bodies, trial).converged:
            touched = c.bodies()
            related = [k.id for k in accepted if touched & k.bodies()]
            return Diagnosis(False, c.id, related)
        accepted.append(c)
    # each prefix solved but the whole did not (local minimum): blame the last mate
    last = constraints[-1]
    return Diagnosis(False, last.id, [k.id for k in constraints[:-1] if last.bodies() & k.bodies()])
