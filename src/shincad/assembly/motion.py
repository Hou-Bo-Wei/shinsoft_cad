"""Motion study engine: a rotary motor (or an angle/distance mate) drives the mechanism.

The mates stay as they are; the driver adds one more equation, and every frame is solved from the
previous frame's poses, so the mechanism follows its own branch (a crank-slider keeps its
configuration all the way round). The GUI plays the frames with a timer.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np

from shincad.assembly.entities import MateReferenceError, entity_from_ref
from shincad.assembly.model import Assembly, Motor
from shincad.assembly.problem import Problem, ShapeOf, build_problem, library_shape
from shincad.assembly.solver import SolveResult, solve

__all__ = ["Frame", "MotionError", "MotionStudy"]

_MAX_SUBDIVISIONS = 5
#: Largest turn (degrees) of a motor in one solve when gear / rack / screw mates couple the mechanism.
COUPLED_MAX_STEP = 20.0


class MotionError(Exception):
    """The study cannot run or got stuck; the message is user-facing (zh-TW)."""


@dataclass
class Frame:
    #: Driver value of this frame (degrees for a motor / angle mate, mm for a distance mate).
    value: float
    poses: dict[str, np.ndarray]


def _perpendicular(direction: np.ndarray) -> np.ndarray:
    helper = np.array([1.0, 0.0, 0.0]) if abs(direction[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    perp = np.cross(direction, helper)
    return perp / np.linalg.norm(perp)


class MotionStudy:
    """Steps a mechanism through the values of one driver; poses are those of the document's assembly."""

    def __init__(self, assembly: Assembly, shape_of: ShapeOf = library_shape) -> None:
        self.assembly = assembly
        self.problem: Problem = build_problem(assembly, shape_of)
        if self.problem.mate_errors or self.problem.component_errors:
            reason = next(iter({**self.problem.component_errors, **self.problem.mate_errors}.values()))
            raise MotionError(f"組合件有錯誤，無法執行動作：{reason}")
        self._poses = [b.pose.copy() for b in self.problem.bodies]
        self._extras: list = []
        self._mate = None
        self._driver_value = 0.0
        self.driver: str | None = None

    # -- drivers ---------------------------------------------------------------------------------

    def drive_motor(self, motor: Motor) -> None:
        """The motor turns (rotary) or slides (linear) its component along its axis; value 0 is the current position."""
        index = self.problem.index.get(motor.component)
        if index is None:
            raise MotionError("馬達所屬的零組件已被抑制或不存在")
        try:
            entity = entity_from_ref(motor.axis, self.problem.shapes.get(motor.component))
        except MateReferenceError as exc:
            raise MotionError(str(exc)) from None
        linear = motor.kind == "linear"
        if entity is None or entity.kind != "line":
            raise MotionError("線性馬達的方向必須是圓柱面的軸線或直線邊" if linear else "馬達的旋轉軸必須是圓柱面或圓形邊的軸線")
        body = self.problem.bodies[index]
        if body.fixed:
            raise MotionError("固定的零組件不能裝馬達")
        axis_local = entity.direction
        assert axis_local is not None
        rot0 = self._poses[index][:3, :3]
        axis_world = rot0 @ axis_local
        if linear:
            point_local = np.asarray(entity.point, dtype=float)
            start_point = (self._poses[index] @ np.append(point_local, 1.0))[:3]

            def residual(poses) -> np.ndarray:  # noqa: ANN001
                point = (poses[index] @ np.append(point_local, 1.0))[:3]
                return np.array([float(axis_world @ (point - start_point)) - self._driver_value])

            self._extras = [residual]
        else:
            u_local = _perpendicular(axis_local)
            e1 = rot0 @ u_local
            e2 = np.cross(axis_world, e1)

            def residual(poses) -> np.ndarray:  # noqa: ANN001
                theta = math.radians(self._driver_value)
                target = math.cos(theta) * e1 + math.sin(theta) * e2
                return poses[index][:3, :3] @ u_local - target

            self._extras = [residual]
        self._mate = None
        self.driver = "linear" if linear else "motor"
        self._driver_value = 0.0

    def drive_mate(self, mate_id: str) -> None:
        """An angle or distance mate is the driver; its stored value is overridden while stepping."""
        constraint = self.problem.constraint_of(mate_id)
        if constraint is None or constraint.type not in ("angle", "distance"):
            raise MotionError("只有「角度」或「距離」結合可以當作動作的驅動")
        constraint.limits = None  # the driver sets the exact value; 範圍 limits only bound free movement
        self._mate = constraint
        self._extras = []
        self.driver = "mate"
        self._driver_value = constraint.value

    # -- stepping --------------------------------------------------------------------------------

    def _solve_to(self, value: float) -> SolveResult:
        self._driver_value = value
        if self._mate is not None:
            self._mate.value = value
        bodies = self.problem.bodies
        for body, pose in zip(bodies, self._poses):
            body.pose = pose
        return solve(bodies, self.problem.constraints, self._extras, max_iter=60)

    def _segments(self, start: float, value: float) -> list[tuple[float, float, int]]:
        """The steps from ``start`` to ``value`` (last first, as ``step_to`` pops them).

        A mechanism with gear / rack / screw mates knows angles only modulo a turn, so a turning driver is
        walked in steps of at most ``COUPLED_MAX_STEP`` degrees: each solve then continues the same branch."""
        coupled = any(c.coupling is not None for c in self.problem.constraints)
        if not coupled or self.driver != "motor" or abs(value - start) <= COUPLED_MAX_STEP:
            return [(start, value, 0)]
        count = math.ceil(abs(value - start) / COUPLED_MAX_STEP)
        marks = [start + (value - start) * i / count for i in range(count + 1)]
        return [(marks[i], marks[i + 1], 0) for i in range(count - 1, -1, -1)]

    def step_to(self, value: float) -> Frame:
        """Poses at driver ``value``, reached from the previous frame (halving the step when needed)."""
        if self.driver is None:
            raise MotionError("尚未指定驅動（馬達或結合）")
        start = self._driver_value
        pending = self._segments(start, value)
        result: SolveResult | None = None
        while pending:
            a, b, depth = pending.pop()
            result = self._solve_to(b)
            if result.converged:
                self._poses = result.poses
                continue
            if depth >= _MAX_SUBDIVISIONS:
                self._solve_to(a)
                raise MotionError(f"機構在 {a:.1f} 附近卡住，無法繼續轉動（可能到達極限或兩個零件相撞的位置）")
            mid = (a + b) / 2.0
            pending.append((mid, b, depth + 1))
            pending.append((a, mid, depth + 1))
        assert result is not None
        self._driver_value = value
        return Frame(value, {cid: self._poses[i].copy() for cid, i in self.problem.index.items()})

    def frames(self, values) -> Iterator[Frame]:  # noqa: ANN001
        for value in values:
            yield self.step_to(float(value))

    def current(self) -> dict[str, np.ndarray]:
        return {cid: self._poses[i].copy() for cid, i in self.problem.index.items()}
