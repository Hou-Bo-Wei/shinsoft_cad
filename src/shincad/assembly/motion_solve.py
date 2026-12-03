"""Keyframe motion with the mates solved: the keyed components follow their keys, the others follow the assembly's mates.

``pose_at`` only interpolates poses. Here the components whose pose changes between the keys are *driven*: at every time
their interpolated pose is an equation of the assembly solver, and everything else (links, sliders, followers) is solved
from the mates, starting from the previous frame so a mechanism keeps its branch. When the keys and the mates cannot
all hold, the compromise of the least-squares solve is used and the time is listed in ``MotionSolver.unsatisfied``.
"""

from __future__ import annotations

import numpy as np

from shincad.assembly.keyframes import MotionTimeline, interpolate_pose, pose_at
from shincad.assembly.model import Assembly
from shincad.assembly.motion import MotionError
from shincad.assembly.problem import Problem, ShapeOf, build_problem, library_shape
from shincad.assembly.solver import commit_couplings, solve

__all__ = ["MotionSolver", "driven_components"]

_MAX_SUBDIVISIONS = 6
#: A pose that moves less than this (mm / unitless) between two keys is not driven.
_MOVE_TOL = 1e-6
#: Rotation entries count this much more than millimetres in the key equations (0.01 rad ~ 1 mm).
_ROTATION_WEIGHT = 100.0


def driven_components(timeline: MotionTimeline) -> set[str]:
    """Components whose pose differs between the keys that name them (the ones the user animates)."""
    keys = timeline.sorted_keys()
    driven: set[str] = set()
    for cid in {c for k in keys for c in k.poses}:
        poses = [k.pose(cid) for k in keys if cid in k.poses]
        if any(float(np.abs(p - poses[0]).max()) > _MOVE_TOL for p in poses[1:]):
            driven.add(cid)
    return driven


class MotionSolver:
    """Frames of a keyframe timeline whose non-driven components follow the mates."""

    def __init__(self, assembly: Assembly, shape_of: ShapeOf = library_shape) -> None:
        self.timeline = assembly.timeline
        self.problem: Problem = build_problem(assembly, shape_of)
        if self.problem.mate_errors or self.problem.component_errors:
            reason = next(iter({**self.problem.component_errors, **self.problem.mate_errors}.values()))
            raise MotionError(f"組合件有錯誤，無法執行動作：{reason}")
        index = self.problem.index
        self.driven = sorted(c for c in driven_components(self.timeline) if c in index and not self.problem.bodies[index[c]].fixed)
        self._poses = [b.pose.copy() for b in self.problem.bodies]
        self._targets: dict[str, np.ndarray] = {cid: self._poses[index[cid]].copy() for cid in self.driven}
        #: times at which the keys and the mates could not all be satisfied
        self.unsatisfied: list[float] = []

    # -- solving -------------------------------------------------------------------------------------------

    def _equations(self, targets: dict[str, np.ndarray]):  # noqa: ANN202
        index = self.problem.index
        items = [(index[cid], pose) for cid, pose in targets.items()]

        def residual(poses) -> np.ndarray:  # noqa: ANN001
            parts = []
            for i, target in items:
                parts.append(_ROTATION_WEIGHT * (poses[i][:3, :3] - target[:3, :3]).ravel())
                parts.append(poses[i][:3, 3] - target[:3, 3])
            return np.concatenate(parts) if parts else np.zeros(0)

        return [residual]

    def _solve(self, targets: dict[str, np.ndarray]):  # noqa: ANN202
        for body, pose in zip(self.problem.bodies, self._poses):
            body.pose = pose
        return solve(self.problem.bodies, self.problem.constraints, self._equations(targets), max_iter=60, tol=1e-7)

    def _blend(self, a: dict[str, np.ndarray], b: dict[str, np.ndarray], f: float) -> dict[str, np.ndarray]:
        return {cid: interpolate_pose(a[cid], b[cid], f) for cid in b}

    def _advance(self, goal: dict[str, np.ndarray]) -> bool:
        """Move from the current targets to ``goal`` in as many solves as the mechanism needs; False when it got stuck."""
        start = self._targets
        pending = [(0.0, 1.0, 0)]
        ok = True
        while pending:
            f0, f1, depth = pending.pop()
            result = self._solve(self._blend(start, goal, f1))
            if result.converged:
                self._poses = result.poses
                commit_couplings(self.problem.constraints, self._poses)
                continue
            if depth < _MAX_SUBDIVISIONS:
                mid = (f0 + f1) / 2.0
                pending.append((mid, f1, depth + 1))
                pending.append((f0, mid, depth + 1))
                continue
            self._poses = result.poses  # the least-squares compromise
            ok = False
        self._targets = goal
        return ok

    def solve_at(self, seconds: float) -> dict[str, np.ndarray]:
        """Poses of every component at ``seconds``, continuing from the previously solved time."""
        keyed = pose_at(self.timeline, seconds)
        goal = {cid: keyed[cid] for cid in self.driven if cid in keyed}
        for cid in self.driven:
            goal.setdefault(cid, self._targets[cid])
        if not self._advance(goal):
            self.unsatisfied.append(seconds)
        return {cid: self._poses[i].copy() for cid, i in self.problem.index.items()}

    def frames(self, count: int) -> list[tuple[float, dict[str, np.ndarray]]]:
        """``count`` frames evenly spaced over the timeline (first at 0, last at its duration)."""
        duration = self.timeline.duration
        times = [duration * i / max(count - 1, 1) for i in range(count)]
        return [(t, self.solve_at(t)) for t in times]
