"""碰撞偵測 while a component is dragged (SolidWorks 「移動零組件」 → 碰撞偵測).

Only the dragged component is tested against the others, and only until the first answer is known:

1. the world bounding boxes (the part's local box moved by the pose, 8 corners): no overlap = no collision;
2. the OCC minimum distance between the two shapes: clearly apart (the boxes overlap but the parts do not) = none;
3. the common volume: only a volume above the tolerance counts, so faces that merely touch (the usual state of a
   mated component) never block the drag.

Pairs that already overlapped when the drag began are ignored (the user is allowed to move out of an
interference), so a component that starts inside another is not frozen.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cadquery
import numpy as np

from shincad.assembly.interference import DEFAULT_TOLERANCE
from shincad.assembly.problem import world_shape

__all__ = ["CollisionChecker", "CollisionHit"]

#: Parts further apart than this (mm) cannot overlap.
_APART = 1e-6
_BOX_MARGIN = 1e-7


@dataclass
class CollisionHit:
    #: The component the dragged one runs into.
    other: str
    #: Shared volume (mm^3).
    volume: float
    #: The shared region in world coordinates (only when asked for; for the red highlight).
    shape: cadquery.Shape | None = None


@dataclass
class _Box:
    corners: np.ndarray  # (8, 3) of the local bounding box

    @classmethod
    def of(cls, shape: cadquery.Shape) -> "_Box":
        b = shape.BoundingBox()
        xs, ys, zs = (b.xmin, b.xmax), (b.ymin, b.ymax), (b.zmin, b.zmax)
        return cls(np.array([[x, y, z] for x in xs for y in ys for z in zs], dtype=float))

    def world(self, pose: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        points = self.corners @ pose[:3, :3].T + pose[:3, 3]
        return points.min(axis=0), points.max(axis=0)


def _overlap(a: tuple[np.ndarray, np.ndarray], b: tuple[np.ndarray, np.ndarray]) -> bool:
    return bool(np.all(a[0] <= b[1] + _BOX_MARGIN) and np.all(b[0] <= a[1] + _BOX_MARGIN))


def _contains(outer: tuple[np.ndarray, np.ndarray], inner: tuple[np.ndarray, np.ndarray]) -> bool:
    return bool(np.all(outer[0] <= inner[0] + _BOX_MARGIN) and np.all(inner[1] <= outer[1] + _BOX_MARGIN))


def _distance(a: cadquery.Shape, b: cadquery.Shape) -> float:
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape

    probe = BRepExtrema_DistShapeShape(a.wrapped, b.wrapped)
    probe.Perform()
    return float(probe.Value()) if probe.IsDone() else 0.0


def _lerp_pose(a: np.ndarray, b: np.ndarray, t: float) -> np.ndarray:
    """The pose a fraction ``t`` of the way from ``a`` to ``b`` (straight translation, rotation about the relative axis)."""
    from shincad.assembly import poses as P

    relative = b[:3, :3] @ a[:3, :3].T
    angle = float(np.arccos(np.clip((np.trace(relative) - 1.0) / 2.0, -1.0, 1.0)))
    pose = np.eye(4)
    if angle < 1e-9:
        pose[:3, :3] = a[:3, :3]
    else:
        axis = np.array(
            [relative[2, 1] - relative[1, 2], relative[0, 2] - relative[2, 0], relative[1, 0] - relative[0, 1]]
        )
        norm = float(np.linalg.norm(axis))
        axis = axis / norm if norm > 1e-12 else np.array([0.0, 0.0, 1.0])
        pose[:3, :3] = P.rotation_exp(axis * angle * t) @ a[:3, :3]
    pose[:3, 3] = a[:3, 3] + (b[:3, 3] - a[:3, 3]) * t
    return pose


_MAX_SWEEP = 12


@dataclass
class CollisionChecker:
    """Collision test of one moving component against all the others."""

    shapes: dict[str, cadquery.Shape | None]
    moving: str
    tolerance: float = DEFAULT_TOLERANCE
    #: The parts that move together (a whole flexible subassembly); empty = just ``moving``. They never collide with
    #: each other, each of them is tested against everything else.
    group: frozenset[str] = frozenset()
    #: Components the moving one was already interfering with when the drag began.
    ignore: set[str] = field(default_factory=set)
    _boxes: dict[str, _Box] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for cid, shape in self.shapes.items():
            if shape is not None:
                self._boxes[cid] = _Box.of(shape)

    def begin(self, poses: dict[str, np.ndarray]) -> None:
        """Remember who already overlaps the moving component at the start poses."""
        self.ignore = {hit.other for hit in self.check(poses, with_ignored=True)}

    def check(
        self, poses: dict[str, np.ndarray], *, want_shapes: bool = False, with_ignored: bool = False
    ) -> list[CollisionHit]:
        """The components the moving one overlaps at ``poses`` (cheapest tests first)."""
        members = self.group or frozenset((self.moving,))
        found: dict[str, CollisionHit] = {}
        for member in members:
            for hit in self._check_one(member, members, poses, want_shapes, with_ignored):
                if hit.other not in found or hit.volume > found[hit.other].volume:
                    found[hit.other] = hit
        return list(found.values())

    def _check_one(
        self, member: str, members: frozenset[str], poses: dict[str, np.ndarray], want_shapes: bool, with_ignored: bool
    ) -> list[CollisionHit]:
        shape = self.shapes.get(member)
        pose = poses.get(member)
        if shape is None or pose is None:
            return []
        mine = self._boxes[member].world(pose)
        moved: cadquery.Shape | None = None
        hits: list[CollisionHit] = []
        for cid, other in self.shapes.items():
            if cid in members or other is None or cid not in poses or (cid in self.ignore and not with_ignored):
                continue
            theirs = self._boxes[cid].world(poses[cid])
            if not _overlap(mine, theirs):
                continue
            if moved is None:
                moved = world_shape(shape, pose)
            placed = world_shape(other, poses[cid])
            nested = _contains(mine, theirs) or _contains(theirs, mine)
            if not nested and _distance(moved, placed) > _APART:
                continue
            from shincad.kernel import booleans

            volume = float(booleans.common_volume(moved, placed).value)
            if volume <= self.tolerance:
                continue
            overlap = None
            if want_shapes:
                try:
                    overlap = booleans.common(moved, placed)
                except Exception:  # noqa: BLE001  (the volume is the answer; the shape is only a highlight)
                    overlap = None
            hits.append(CollisionHit(cid, volume, overlap))
        return hits

    def swept(
        self, before: dict[str, np.ndarray], after: dict[str, np.ndarray], *, want_shapes: bool = False
    ) -> list[CollisionHit]:
        """Collisions on the way from ``before`` to ``after`` (a fast mouse move must not tunnel through a thin wall).

        The way is sampled in steps of about half the thinnest side of the moving component, at most a dozen.
        """
        pose_a, pose_b = before.get(self.moving), after.get(self.moving)
        box = self._boxes.get(self.moving)
        if pose_a is None or pose_b is None or box is None:
            return []
        travel = float(np.max(np.linalg.norm(box.corners @ pose_b[:3, :3].T + pose_b[:3, 3]
                                              - (box.corners @ pose_a[:3, :3].T + pose_a[:3, 3]), axis=1)))
        thin = float(np.min(np.ptp(box.corners, axis=0)))
        step = max(0.5 * thin, 1.0)
        count = min(int(travel / step), _MAX_SWEEP)
        for i in range(1, count + 1):
            t = i / (count + 1)
            sample = {cid: _lerp_pose(before[cid], after[cid], t) if cid in before else after[cid] for cid in after}
            hits = self.check(sample, want_shapes=want_shapes)
            if hits:
                return hits
        return []
