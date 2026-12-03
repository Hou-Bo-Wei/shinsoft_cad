"""零組件複製排列 and 鏡射: instances whose pose is derived from a seed component.

The instances are ordinary components (so the display, BOM, interference check, mass and drawings need no special case)
marked ``Component.derived``; the solver keeps them fixed and :func:`update_instances` sets their poses from the solved
pose of the seed after every solve, so moving the seed (or the part a 特徵驅動 排列 follows) moves them too.

* 線性 / 環狀: the instance transform is a translation / a rotation about a line, in world coordinates.
* 特徵驅動: the seed sits in one hole of a part; every other hole with the same radius and a parallel axis gets an
  instance (``follows`` the holes: the transform is the hole-to-hole move in the part's coordinates).
* 鏡射: the seed placed on the other side of a plane. A pose cannot contain a reflection, so the instance is the
  reflected pose with the part's local axis most aligned with the plane normal turned around: that is the true mirror
  image only for parts that are symmetric about that local plane (no opposite-hand part files are made).

No Qt.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from shincad.assembly import nested
from shincad.assembly import poses as P
from shincad.assembly.library import library
from shincad.assembly.model import Assembly, Component, ComponentPattern

__all__ = [
    "hole_faces",
    "hole_frames",
    "instance_poses",
    "linear_offsets",
    "mirror_pose",
    "pattern_error",
    "plane_world",
    "update_instances",
]

_EPS = 1e-9


def _unit(vector: Any) -> np.ndarray:
    v = np.array(vector, dtype=float)
    n = float(np.linalg.norm(v))
    if n < 1e-12:
        raise ValueError("方向向量不可為零")
    return v / n


# ---------------------------------------------------------------------------
# transforms


def linear_offsets(params: dict[str, Any]) -> list[np.ndarray]:
    """Translation of every instance (the seed's own (0, 0) step left out) for a linear pattern."""
    first = _unit(params["direction"]) * float(params["spacing"])
    count = int(params.get("count", 2))
    second_count = int(params.get("count2", 1))
    second = _unit(params["direction2"]) * float(params.get("spacing2", 0.0)) if params.get("direction2") else None
    out: list[np.ndarray] = []
    for j in range(second_count if second is not None else 1):
        for i in range(count):
            if i == 0 and j == 0:
                continue
            out.append(first * i + (second * j if second is not None else 0.0))
    return out


def circular_angles(params: dict[str, Any]) -> list[float]:
    """Rotation (radians) of every instance of a circular pattern, the seed's own 0 left out."""
    count = int(params.get("count", 2))
    total = float(params.get("angle", 360.0))
    equal = bool(params.get("equal", True))
    if count < 2:
        return []
    if equal and total >= 360.0 - 1e-9:
        step = total / count
    else:
        step = total / (count - 1) if equal else total
    return [math.radians(step * k) for k in range(1, count)]


def plane_world(assembly: Assembly, plane: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """(point, unit normal) of a mirror plane: ``{"name": top|front|right, "offset": mm}`` or a planar face
    ``{"component": id, "selector": ...}`` of a component."""
    from shincad.kernel import references as refs

    if plane.get("component"):
        record = nested.component_record(assembly, plane["component"])
        shape, _ = library.load(record.part_path, record.config)
        pose = nested.world_pose(assembly, plane["component"])
        if shape is None or pose is None:
            raise ValueError("鏡射面所屬的零組件沒有實體")
        frame = refs.face_plane_frame(shape, refs.resolve_face_reference(shape, plane["selector"]))
        return pose[:3, :3] @ np.array(frame.origin) + pose[:3, 3], _unit(pose[:3, :3] @ np.array(frame.normal))
    frame = refs.standard_plane_frame(plane["name"])
    normal = np.array(frame.normal, dtype=float)
    return np.array(frame.origin, dtype=float) + float(plane.get("offset", 0.0)) * normal, normal


def mirror_pose(seed: np.ndarray, point: np.ndarray, normal: np.ndarray, center: np.ndarray | None = None) -> np.ndarray:
    """The seed pose reflected in the plane (see the module docstring for what is done about the handedness).

    ``center``: the middle of the part's bounding box in its own coordinates; the local axis that is turned around
    is turned about that middle, so a part that is symmetric about its own middle plane (any plate or block, wherever
    its origin is) really lands as the mirror image."""
    reflect = np.eye(3) - 2.0 * np.outer(normal, normal)
    rot = seed[:3, :3]
    local = rot.T @ normal
    axis = int(np.argmax(np.abs(local)))
    turn = np.eye(3)
    turn[axis, axis] = -1.0
    shift = np.zeros(3)
    if center is not None:
        shift[axis] = 2.0 * float(center[axis])
    out = np.eye(4)
    out[:3, :3] = reflect @ rot @ turn
    out[:3, 3] = reflect @ (rot @ shift + seed[:3, 3] - point) + point
    return out


def hole_faces(shape, seed_index: int) -> list[tuple[int, np.ndarray, np.ndarray]]:  # type: ignore[no-untyped-def]
    """(face index, point on the axis, unit direction) -- in the part's coordinates -- of every hole like face
    ``seed_index`` (a cylinder): same radius, parallel axis. The seed's own hole comes first; a hole that is split
    into several faces counts once (the first face of it is listed)."""
    from shincad.kernel import references as refs
    from shincad.kernel.topology import list_faces

    faces = list_faces(shape)
    seed = faces[seed_index]
    if seed.surface_type != "cylinder" or not seed.radius:
        raise ValueError("需要孔（圓柱面）當驅動")
    _, d0 = (np.array(v, dtype=float) for v in refs.face_axis_line(shape, seed_index))
    found: list[tuple[int, np.ndarray, np.ndarray]] = []

    def add(index: int, face) -> None:  # type: ignore[no-untyped-def]
        point, direction = (np.array(v, dtype=float) for v in refs.face_axis_line(shape, index))
        centre = np.array(face.center, dtype=float)
        on_axis = point + direction * float((centre - point) @ direction)
        for _i, known_point, known_direction in found:
            if abs(float(known_direction @ direction)) > 0.9999 and np.linalg.norm(
                np.cross(on_axis - known_point, known_direction)
            ) < 1e-6:
                return
        found.append((index, on_axis, direction))

    add(seed_index, seed)
    for face in faces:
        if face.index == seed_index or face.surface_type != "cylinder" or not face.radius:
            continue
        if abs(face.radius - seed.radius) > 1e-6:
            continue
        _, direction = refs.face_axis_line(shape, face.index)
        if abs(float(np.dot(direction, d0))) < 0.9999:
            continue
        add(face.index, face)
    return found


def hole_frames(shape, seed_index: int) -> list[tuple[np.ndarray, np.ndarray]]:  # type: ignore[no-untyped-def]
    """(point on axis, unit direction) of every hole like face ``seed_index``, the seed's first (see ``hole_faces``)."""
    return [(point, direction) for _index, point, direction in hole_faces(shape, seed_index)]


def _min_rotation(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The smallest rotation that turns direction ``a`` into ``b``."""
    cross = np.cross(a, b)
    s = float(np.linalg.norm(cross))
    c = float(a @ b)
    if s < 1e-12:
        if c > 0:
            return np.eye(3)
        helper = np.array([1.0, 0, 0]) if abs(a[0]) < 0.9 else np.array([0.0, 1.0, 0])
        return P.rotation_exp(_unit(np.cross(a, helper)) * math.pi)
    return P.rotation_exp(cross / s * math.atan2(s, c))


def _local_centre(assembly: Assembly, component_id: str) -> np.ndarray | None:
    """Middle of the bounding box of the seed's part, in the part's own coordinates."""
    try:
        record = nested.component_record(assembly, component_id)
    except KeyError:
        return None
    shape, _ = library.load(record.part_path, record.config)
    if shape is None:
        return None
    box = shape.BoundingBox()
    return np.array([box.center.x, box.center.y, box.center.z])


def _selector_index(shape, selector: dict[str, Any]) -> int:  # type: ignore[no-untyped-def]
    from shincad.kernel import references as refs

    return refs.resolve_face_reference(shape, selector)


# ---------------------------------------------------------------------------
# instance poses


def instance_poses(assembly: Assembly, pattern: ComponentPattern, seed_pose: np.ndarray) -> list[np.ndarray | None]:
    """Pose of every instance of ``pattern`` for the seed at ``seed_pose`` (``None``: cannot be worked out)."""
    params = pattern.params
    count = len(pattern.instances)
    if pattern.kind == "linear":
        offsets = linear_offsets(params)
        out: list[np.ndarray | None] = []
        for k in range(count):
            if k >= len(offsets):
                out.append(None)
                continue
            pose = seed_pose.copy()
            pose[:3, 3] = pose[:3, 3] + offsets[k]
            out.append(pose)
        return out
    if pattern.kind == "circular":
        angles = circular_angles(params)
        axis, point = _unit(params["axis_dir"]), np.array(params["axis_point"], dtype=float)
        return [
            P.rotation_about(axis, angles[k], point) @ seed_pose if k < len(angles) else None for k in range(count)
        ]
    if pattern.kind == "mirror":
        point, normal = plane_world(assembly, params["plane"])
        centre = _local_centre(assembly, pattern.seed)
        return [mirror_pose(seed_pose, point, normal, centre) for _ in range(count)]
    if pattern.kind == "feature":
        plate_id = params["plate"]
        record = nested.component_record(assembly, plate_id)
        shape, _ = library.load(record.part_path, record.config)
        plate_pose = nested.world_pose(assembly, plate_id)
        if shape is None or plate_pose is None:
            raise ValueError("驅動零件沒有實體")
        frames = hole_frames(shape, _selector_index(shape, params["selector"]))
        seed_point, seed_dir = frames[0]
        to_plate = P.inverse(plate_pose)
        out = []
        for k in range(count):
            if k + 1 >= len(frames):
                out.append(None)
                continue
            point, direction = frames[k + 1]
            move = np.eye(4)
            rotation = _min_rotation(seed_dir, direction)
            move[:3, :3] = rotation
            move[:3, 3] = point - rotation @ seed_point
            out.append(plate_pose @ move @ to_plate @ seed_pose)
        return out
    return [None] * count


def pattern_error(assembly: Assembly, pattern: ComponentPattern) -> str | None:
    """Why the pattern's instances cannot follow the seed (zh-TW), or None."""
    try:
        seed = nested.world_pose(assembly, pattern.seed)
        if seed is None:
            return "種子零組件已不存在"
        instance_poses(assembly, pattern, seed)
    except (ValueError, KeyError, IndexError) as exc:
        return str(exc.args[0] if isinstance(exc, KeyError) and exc.args else exc)
    except Exception as exc:  # noqa: BLE001  (kernel reference errors)
        return str(exc)
    return None


def update_instances(assembly: Assembly) -> bool:
    """Set every instance's pose from its seed (the solved poses are in ``assembly``); True when something moved."""
    changed = False
    by_id = {c.id: c for c in assembly.components}
    for pattern in assembly.patterns:
        seed = by_id.get(pattern.seed)
        if seed is None or seed.suppressed:
            continue
        try:
            poses = instance_poses(assembly, pattern, P.from_list(seed.transform))
        except Exception:  # noqa: BLE001  (a reference that went stale: the instances stay where they are)
            continue
        for instance_id, pose in zip(pattern.instances, poses):
            instance: Component | None = by_id.get(instance_id)
            if instance is None or pose is None:
                continue
            if float(np.max(np.abs(P.from_list(instance.transform) - pose))) > _EPS:
                instance.transform = P.to_list(pose)
                changed = True
    return changed
