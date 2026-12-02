"""Exploded view (爆炸視圖): display offsets applied after the mate solve.

A step moves its components along a direction by a distance; the mates and the stored component poses
are never touched, so mating or dragging a component while exploded still works and the explosion stays
relative to wherever the parts really are. :func:`explode_offsets` turns the steps into one translation
per component and :func:`exploded_poses` applies them (``scale`` 0..1 is what the animation interpolates).
"""

from __future__ import annotations

import numpy as np

from shincad.assembly import poses as P
from shincad.assembly.entities import MateReferenceError, entity_from_ref
from shincad.assembly.library import library
from shincad.assembly.model import FEATURE_KINDS, Assembly, ExplodeStep, MateRef

__all__ = [
    "ExplodeError",
    "component_center",
    "direction_of",
    "explode_offsets",
    "exploded_poses",
    "step_offsets",
]

_AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}


class ExplodeError(Exception):
    """A step cannot be evaluated; the message is user-facing (zh-TW)."""


def _pose_of(assembly: Assembly, component_id: str, poses: dict[str, np.ndarray] | None) -> np.ndarray:
    if poses is not None and component_id in poses:
        return np.asarray(poses[component_id], dtype=float)
    return P.from_list(assembly.component(component_id).transform)


def direction_of(
    assembly: Assembly, step_direction: dict, reverse: bool = False, poses: dict[str, np.ndarray] | None = None
) -> np.ndarray:
    """Unit world direction of a step direction record (``ExplodeError`` when it cannot be resolved)."""
    if "axis" in step_direction:
        vector = np.array(_AXES[step_direction["axis"]])
    elif "vector" in step_direction:
        vector = np.array(step_direction["vector"], dtype=float)
    else:
        ref = MateRef.from_dict(step_direction["ref"])
        vector = _ref_direction(assembly, ref, poses)
    norm = float(np.linalg.norm(vector))
    if norm < 1e-12:
        raise ExplodeError("爆炸方向不可為零向量")
    vector = vector / norm
    return -vector if reverse else vector


def _ref_direction(assembly: Assembly, ref: MateRef, poses: dict[str, np.ndarray] | None) -> np.ndarray:
    shape = None
    datums = ()
    pose = np.eye(4)
    if ref.component is not None:
        try:
            component = assembly.component(ref.component)
        except KeyError as exc:
            raise ExplodeError(exc.args[0]) from None
        shape, _ = library.load(component.part_path)
        datums = library.datums(component.part_path) if ref.kind in FEATURE_KINDS else ()
        pose = _pose_of(assembly, ref.component, poses)
    try:
        entity = entity_from_ref(ref, shape, datums)
    except MateReferenceError as exc:
        raise ExplodeError(f"爆炸方向的參考無法使用：{exc}") from None
    if entity is None or entity.direction is None:
        raise ExplodeError("爆炸方向要選平面（取法線）、直線邊、圓柱面或基準軸（取軸線方向）")
    return pose[:3, :3] @ entity.direction


def component_center(assembly: Assembly, component_id: str, poses: dict[str, np.ndarray] | None = None) -> np.ndarray:
    """World position of the middle of a component's bounding box (its origin when it has no shape)."""
    component = assembly.component(component_id)
    pose = _pose_of(assembly, component_id, poses)
    shape, _ = library.load(component.part_path)
    local = np.zeros(3)
    if shape is not None:
        box = shape.BoundingBox()
        local = np.array([box.center.x, box.center.y, box.center.z])
    return pose[:3, :3] @ local + pose[:3, 3]


def step_offsets(
    assembly: Assembly, step: ExplodeStep, poses: dict[str, np.ndarray] | None = None
) -> dict[str, np.ndarray]:
    """Translation each component of ``step`` gets (components that no longer exist or are suppressed are skipped)."""
    direction = direction_of(assembly, step.direction, step.reverse, poses)
    live = []
    for cid in step.components:
        try:
            if not assembly.component(cid).suppressed:
                live.append(cid)
        except KeyError:
            continue
    if step.auto_space and len(live) > 1:
        # nearest to the start along the direction first, so the order of the parts is kept
        centers = {cid: float(component_center(assembly, cid, poses) @ direction) for cid in live}
        live = sorted(live, key=lambda cid: centers[cid])
    out: dict[str, np.ndarray] = {}
    for k, cid in enumerate(live):
        distance = step.distance + (k * step.spacing if step.auto_space else 0.0)
        out[cid] = direction * distance
    return out


def explode_offsets(
    assembly: Assembly, poses: dict[str, np.ndarray] | None = None, *, upto: int | None = None
) -> dict[str, np.ndarray]:
    """Total explosion translation per component (steps in order; a step that cannot be evaluated is skipped).

    ``poses`` are the solved poses (default: the stored ones); ``upto`` limits the steps to the first ``upto``.
    """
    total: dict[str, np.ndarray] = {}
    for step in assembly.explode.steps[:upto]:
        try:
            moves = step_offsets(assembly, step, poses)
        except ExplodeError:
            continue
        for cid, offset in moves.items():
            total[cid] = total.get(cid, np.zeros(3)) + offset
    return total


def exploded_poses(
    poses: dict[str, np.ndarray], offsets: dict[str, np.ndarray], scale: float = 1.0
) -> dict[str, np.ndarray]:
    """``poses`` with every component shifted by ``scale`` times its offset (the originals are not modified)."""
    out: dict[str, np.ndarray] = {}
    for cid, pose in poses.items():
        moved = np.array(pose, dtype=float)
        offset = offsets.get(cid)
        if offset is not None:
            moved[:3, 3] = moved[:3, 3] + scale * offset
        out[cid] = moved
    return out
