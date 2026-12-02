"""Rigid-body pose helpers: 4x4 homogeneous matrices (numpy), mm and radians."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

__all__ = [
    "apply_to_point",
    "apply_to_vector",
    "from_list",
    "identity",
    "inverse",
    "is_rigid",
    "rotation_about",
    "rotation_exp",
    "to_list",
    "translation",
]


def identity() -> np.ndarray:
    return np.eye(4)


def translation(x: float, y: float, z: float) -> np.ndarray:
    pose = np.eye(4)
    pose[:3, 3] = (x, y, z)
    return pose


def rotation_exp(w: np.ndarray) -> np.ndarray:
    """3x3 rotation matrix of the rotation vector ``w`` (Rodrigues)."""
    angle = float(np.linalg.norm(w))
    if angle < 1e-12:
        # first-order term keeps finite-difference derivatives exact
        x, y, z = w
        return np.eye(3) + np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    x, y, z = w / angle
    k = np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    return np.eye(3) + math.sin(angle) * k + (1.0 - math.cos(angle)) * (k @ k)


def rotation_about(axis: Sequence[float], angle: float, point: Sequence[float] = (0.0, 0.0, 0.0)) -> np.ndarray:
    """Pose that rotates by ``angle`` (radians) about the line through ``point`` with direction ``axis``."""
    direction = np.asarray(axis, dtype=float)
    norm = float(np.linalg.norm(direction))
    if norm < 1e-12:
        raise ValueError("旋轉軸不可為零向量")
    rot = rotation_exp(direction / norm * angle)
    center = np.asarray(point, dtype=float)
    pose = np.eye(4)
    pose[:3, :3] = rot
    pose[:3, 3] = center - rot @ center
    return pose


def inverse(pose: np.ndarray) -> np.ndarray:
    result = np.eye(4)
    rot = pose[:3, :3]
    result[:3, :3] = rot.T
    result[:3, 3] = -rot.T @ pose[:3, 3]
    return result


def apply_to_point(pose: np.ndarray, point: np.ndarray) -> np.ndarray:
    return pose[:3, :3] @ point + pose[:3, 3]


def apply_to_vector(pose: np.ndarray, vector: np.ndarray) -> np.ndarray:
    return pose[:3, :3] @ vector


def to_list(pose: np.ndarray) -> list[list[float]]:
    """JSON-safe 4x4 nested list (the file format)."""
    return [[float(v) for v in row] for row in pose]


def from_list(data: object) -> np.ndarray:
    """Pose from a 4x4 (or 3x4) nested list; ``ValueError`` when it is not one."""
    try:
        array = np.array(data, dtype=float)
    except (TypeError, ValueError):
        raise ValueError("變換矩陣必須是 4×4 的數值陣列") from None
    if array.shape == (3, 4):
        array = np.vstack([array, [0.0, 0.0, 0.0, 1.0]])
    if array.shape != (4, 4) or not np.all(np.isfinite(array)):
        raise ValueError("變換矩陣必須是 4×4 的有限數值陣列")
    if not is_rigid(array):
        raise ValueError("變換矩陣必須是剛體變換（旋轉加平移，不可縮放或鏡射）")
    return array


def is_rigid(pose: np.ndarray, tol: float = 1e-6) -> bool:
    rot = pose[:3, :3]
    return (
        bool(np.allclose(rot @ rot.T, np.eye(3), atol=tol))
        and abs(float(np.linalg.det(rot)) - 1.0) < tol
        and bool(np.allclose(pose[3], [0.0, 0.0, 0.0, 1.0], atol=tol))
    )
