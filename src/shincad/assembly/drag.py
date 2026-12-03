"""Interactive dragging of one component within what its mates allow (SolidWorks 「移動／旋轉零組件」).

With 碰撞偵測 on (``collision`` = "stop" or "highlight") every step is also tested for collisions of the dragged
component (see ``assembly.collision``): "stop" keeps the component at the last collision-free place (a short
bisection first finds the place where it touches), "highlight" lets it through and reports where it overlaps.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from shincad.assembly import nested
from shincad.assembly import poses as P
from shincad.assembly.collision import CollisionChecker, CollisionHit
from shincad.assembly.model import Assembly
from shincad.assembly.problem import Problem, ShapeOf, build_problem, library_shape
from shincad.assembly.solver import SolveResult, drag_point, drag_pose

__all__ = ["COLLISION_MODES", "DragError", "DragSession"]

COLLISION_MODES = ("off", "stop", "highlight")
_BISECT_STEPS = 4


class DragError(Exception):
    """The component cannot be dragged; the message is user-facing (zh-TW)."""


class DragSession:
    """One mouse drag: every step solves from the previous step, so the motion stays continuous."""

    def __init__(
        self,
        assembly: Assembly,
        component_id: str,
        grab_world: np.ndarray | None = None,
        shape_of: ShapeOf = library_shape,
        collision: str = "off",
    ) -> None:
        if collision not in COLLISION_MODES:
            raise ValueError(f"未知的碰撞偵測方式 {collision!r}")
        self.problem: Problem = build_problem(assembly, shape_of)
        if nested.is_nested(component_id):  # a part of a flexible subassembly (a rigid one moves as a whole)
            if component_id not in self.problem.index:
                raise DragError("只有彈性子組合件裡的零組件可以個別拖曳（右鍵子組合件可設為彈性）")
        else:
            component = assembly.component(component_id)
            if component.fixed:
                raise DragError(f"零組件「{component.name}」是固定的，請先設為浮動")
            if component_id not in self.problem.index:
                raise DragError(f"零組件「{component.name}」已被抑制")
        self.component_id = component_id
        self.index = self.problem.index[component_id]
        self.start = [b.pose.copy() for b in self.problem.bodies]
        body_pose = self.start[self.index]
        self.local_grab = None if grab_world is None else P.inverse(body_pose) @ np.append(grab_world, 1.0)
        shape = self.problem.shapes.get(component_id)
        #: A flexible subassembly dragged as a whole moves all its parts; they are tested for collisions one by one.
        self.members = self._members_of(assembly, component_id)
        center = np.zeros(3)
        if shape is not None:
            box = shape.BoundingBox()
            center = np.array([box.center.x, box.center.y, box.center.z])
            self.center_world = body_pose[:3, :3] @ center + body_pose[:3, 3]
        elif self.members:
            centres = []
            for member in self.members:
                box = self.problem.shapes[member].BoundingBox()  # type: ignore[union-attr]
                pose = self.start[self.problem.index[member]]
                centres.append(pose[:3, :3] @ np.array([box.center.x, box.center.y, box.center.z]) + pose[:3, 3])
            self.center_world = np.mean(centres, axis=0)
        else:
            self.center_world = body_pose[:3, :3] @ center + body_pose[:3, 3]
        self.last: SolveResult | None = None
        self.collision = collision
        #: Components the dragged one overlaps right now (the attempted pose when it was stopped).
        self.hits: list[CollisionHit] = []
        #: True while "stop" keeps the component back from the pose the mouse asks for.
        self.blocked = False
        self._checker: CollisionChecker | None = None
        self._initial = {cid: self.start[i].copy() for cid, i in self.problem.index.items()}
        self._good = {cid: p.copy() for cid, p in self._initial.items()}
        self._last_param: np.ndarray | None = None
        if collision != "off" and (shape is not None or self.members):
            from shincad.assembly import asm_features

            shapes = asm_features.effective_shapes(assembly, self.problem.shapes, self._initial)
            moving = component_id if shape is not None else self.members[0]
            self._checker = CollisionChecker(shapes, moving, group=frozenset(self.members))
            self._checker.begin(self._good)

    def _members_of(self, assembly: Assembly, component_id: str) -> list[str]:
        """The parts (with a shape) that move when the frame of a flexible subassembly is dragged."""
        if component_id not in self.problem.frames:
            return []
        return [
            cid for cid in self.problem.index
            if cid not in self.problem.frames and nested.top_id(cid) == nested.top_id(component_id)
            and self.problem.shapes.get(cid) is not None
        ]

    def _poses(self, result: SolveResult) -> dict[str, np.ndarray]:
        self.last = result
        for body, pose in zip(self.problem.bodies, result.poses):
            body.pose = pose
        return {cid: result.poses[i].copy() for cid, i in self.problem.index.items()}

    def _restore(self, poses: dict[str, np.ndarray]) -> None:
        for cid, i in self.problem.index.items():
            self.problem.bodies[i].pose = poses[cid].copy()

    def _guarded(
        self, attempt: Callable[[float], SolveResult], low_poses: dict[str, np.ndarray]
    ) -> dict[str, np.ndarray]:
        """Run ``attempt(1.0)``; with collision detection on, stop short of a collision (see the module docstring).

        ``attempt(t)`` solves with the mouse target moved the fraction ``t`` of the way from where ``low_poses``
        (the poses at ``t = 0``) are.
        """
        poses = self._poses(attempt(1.0))
        checker = self._checker
        if checker is None:
            return poses
        hits = checker.check(poses, want_shapes=True)
        if not hits and self.collision == "stop":
            hits = checker.swept(self._good, poses, want_shapes=True)
        if self.collision == "highlight":
            self.hits = hits
            self._good = poses
            return poses
        if not hits:
            self.hits, self.blocked, self._good = [], False, poses
            return poses
        self.hits = hits
        if not self.blocked:  # the moment it touches: find the place just before it
            good = low_poses
            low, high = 0.0, 1.0
            for _ in range(_BISECT_STEPS):
                mid = 0.5 * (low + high)
                self._restore(good)
                trial = self._poses(attempt(mid))
                if checker.check(trial) or checker.swept(good, trial):
                    high = mid
                else:
                    low, good = mid, trial
            self._good = good
        self.blocked = True
        self._restore(self._good)
        return {cid: p.copy() for cid, p in self._good.items()}

    def drag_to(self, target_world: np.ndarray) -> dict[str, np.ndarray]:
        """Pull the grabbed point toward ``target_world``; returns the poses of all components."""
        if self.local_grab is None:
            raise DragError("沒有抓取點")
        goal = np.asarray(target_world, dtype=float)
        origin = self._last_param if self._last_param is not None else self.start[self.index][:3, :3] @ self.local_grab[:3] + self.start[self.index][:3, 3]

        def attempt(t: float) -> SolveResult:
            assert self.local_grab is not None
            return drag_point(
                self.problem.bodies, self.problem.constraints, self.index, self.local_grab[:3], origin + (goal - origin) * t
            )

        poses = self._guarded(attempt, self._good)
        if not self.blocked:
            self._last_param = goal
        return poses

    def rotate_by(self, rotation_vector: np.ndarray) -> dict[str, np.ndarray]:
        """Turn the component about its centre by ``rotation_vector`` (world axes, radians) from where it started."""
        vector = np.asarray(rotation_vector, dtype=float)

        def attempt(t: float) -> SolveResult:
            delta = np.eye(4)
            delta[:3, :3] = P.rotation_exp(vector * t)
            delta[:3, 3] = self.center_world - delta[:3, :3] @ self.center_world
            return drag_pose(self.problem.bodies, self.problem.constraints, self.index, delta @ self.start[self.index])

        return self._guarded(attempt, self._initial)

    @property
    def final_pose(self) -> np.ndarray:
        return self.problem.bodies[self.index].pose.copy()
