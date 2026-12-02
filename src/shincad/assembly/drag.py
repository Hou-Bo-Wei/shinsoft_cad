"""Interactive dragging of one component within what its mates allow (SolidWorks 「移動／旋轉零組件」)."""

from __future__ import annotations

import numpy as np

from shincad.assembly import poses as P
from shincad.assembly.model import Assembly
from shincad.assembly.problem import Problem, ShapeOf, build_problem, library_shape
from shincad.assembly.solver import SolveResult, drag_point, drag_pose

__all__ = ["DragError", "DragSession"]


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
    ) -> None:
        component = assembly.component(component_id)
        if component.fixed:
            raise DragError(f"零組件「{component.name}」是固定的，請先設為浮動")
        self.problem: Problem = build_problem(assembly, shape_of)
        if component_id not in self.problem.index:
            raise DragError(f"零組件「{component.name}」已被抑制")
        self.component_id = component_id
        self.index = self.problem.index[component_id]
        self.start = [b.pose.copy() for b in self.problem.bodies]
        body_pose = self.start[self.index]
        self.local_grab = None if grab_world is None else P.inverse(body_pose) @ np.append(grab_world, 1.0)
        shape = self.problem.shapes.get(component_id)
        center = np.zeros(3)
        if shape is not None:
            box = shape.BoundingBox()
            center = np.array([box.center.x, box.center.y, box.center.z])
        self.center_world = body_pose[:3, :3] @ center + body_pose[:3, 3]
        self.last: SolveResult | None = None

    def _poses(self, result: SolveResult) -> dict[str, np.ndarray]:
        self.last = result
        for body, pose in zip(self.problem.bodies, result.poses):
            body.pose = pose
        return {cid: result.poses[i].copy() for cid, i in self.problem.index.items()}

    def drag_to(self, target_world: np.ndarray) -> dict[str, np.ndarray]:
        """Pull the grabbed point toward ``target_world``; returns the poses of all components."""
        if self.local_grab is None:
            raise DragError("沒有抓取點")
        result = drag_point(self.problem.bodies, self.problem.constraints, self.index, self.local_grab[:3], target_world)
        return self._poses(result)

    def rotate_by(self, rotation_vector: np.ndarray) -> dict[str, np.ndarray]:
        """Turn the component about its centre by ``rotation_vector`` (world axes, radians) from where it started."""
        delta = np.eye(4)
        delta[:3, :3] = P.rotation_exp(np.asarray(rotation_vector, dtype=float))
        delta[:3, 3] = self.center_world - delta[:3, :3] @ self.center_world
        target = delta @ self.start[self.index]
        result = drag_pose(self.problem.bodies, self.problem.constraints, self.index, target)
        return self._poses(result)

    @property
    def final_pose(self) -> np.ndarray:
        return self.problem.bodies[self.index].pose.copy()
