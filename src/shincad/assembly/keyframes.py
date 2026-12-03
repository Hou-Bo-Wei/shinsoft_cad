"""Keyframe motion study: component poses at key times, interpolated in between (gravity-free).

With ``solve_mates`` the components that are keyed to move drive the assembly solver and the others follow their mates
(see ``motion_solve``); without it every pose is interpolated and no mate is looked at.

A pose is a 4x4 rigid transform. Positions are interpolated linearly, rotations by quaternion slerp; the 平順 setting
eases in and out of every segment. Data is plain JSON so it lives in ``Document.assembly_data["motion"]`` (undoable).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

__all__ = ["INTERPOLATIONS", "Keyframe", "MotionTimeline", "PROFILES", "interpolate_pose", "pose_at", "profile_fraction"]

INTERPOLATIONS = {"linear": "線性", "smooth": "平順（漸入漸出）"}
#: Motor speed / distance profiles: key -> label. ``profile_fraction`` maps time fraction to distance fraction.
PROFILES = {
    "constant": "等速",
    "ease_in": "漸快（加速起步）",
    "ease_out": "漸慢（減速停止）",
    "ease_in_out": "漸入漸出",
}


def profile_fraction(profile: str, tau: float) -> float:
    """Fraction (0..1) of the distance done at fraction ``tau`` (0..1) of the time."""
    t = min(max(tau, 0.0), 1.0)
    if profile == "ease_in":
        return t * t
    if profile == "ease_out":
        return t * (2.0 - t)
    if profile == "ease_in_out":
        return t * t * (3.0 - 2.0 * t)
    return t


def _quaternion(rotation: np.ndarray) -> np.ndarray:
    m = rotation
    trace = m[0, 0] + m[1, 1] + m[2, 2]
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2
        q = np.array([0.25 * s, (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s])
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
        q = np.array([(m[2, 1] - m[1, 2]) / s, 0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s])
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
        q = np.array([(m[0, 2] - m[2, 0]) / s, (m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s])
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
        q = np.array([(m[1, 0] - m[0, 1]) / s, (m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s])
    return q / np.linalg.norm(q)


def _rotation(q: np.ndarray) -> np.ndarray:
    w, x, y, z = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def interpolate_pose(a: np.ndarray, b: np.ndarray, f: float) -> np.ndarray:
    """Pose between ``a`` (f = 0) and ``b`` (f = 1)."""
    qa, qb = _quaternion(a[:3, :3]), _quaternion(b[:3, :3])
    dot = float(qa @ qb)
    if dot < 0:
        qb, dot = -qb, -dot
    if dot > 0.9995:
        q = qa + f * (qb - qa)
    else:
        theta = math.acos(min(dot, 1.0))
        q = (math.sin((1 - f) * theta) * qa + math.sin(f * theta) * qb) / math.sin(theta)
    out = np.eye(4)
    out[:3, :3] = _rotation(q / np.linalg.norm(q))
    out[:3, 3] = (1 - f) * a[:3, 3] + f * b[:3, 3]
    return out


@dataclass
class Keyframe:
    id: str
    time: float
    #: component id -> flat row-major 4x4 pose
    poses: dict[str, list[float]]
    name: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "time": self.time, "poses": {k: list(v) for k, v in self.poses.items()}}
        if self.name:
            data["name"] = self.name
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Keyframe":
        if not isinstance(d, dict) or not isinstance(d.get("id"), str) or not d["id"]:
            raise ValueError("關鍵影格記錄缺少有效的 id")
        time = d.get("time")
        if isinstance(time, bool) or not isinstance(time, (int, float)) or not math.isfinite(time) or time < 0:
            raise ValueError("關鍵影格的時間必須是不小於 0 的數字（秒）")
        poses = d.get("poses")
        if not isinstance(poses, dict):
            raise ValueError("關鍵影格的 poses 必須是物件")
        clean: dict[str, list[float]] = {}
        for cid, flat in poses.items():
            if not isinstance(flat, (list, tuple)) or len(flat) != 16 or not all(isinstance(v, (int, float)) for v in flat):
                raise ValueError(f"關鍵影格的姿態 {cid!r} 必須是 16 個數字")
            clean[str(cid)] = [float(v) for v in flat]
        return cls(d["id"], float(time), clean, str(d.get("name") or ""))

    def pose(self, component_id: str) -> np.ndarray | None:
        flat = self.poses.get(component_id)
        return None if flat is None else np.array(flat, dtype=float).reshape(4, 4)


@dataclass
class MotionTimeline:
    keys: list[Keyframe] = field(default_factory=list)
    interpolation: str = "linear"
    #: solve the mates at every time instead of only interpolating the poses
    solve_mates: bool = False

    def is_empty(self) -> bool:
        return not self.keys and self.interpolation == "linear" and not self.solve_mates

    @property
    def duration(self) -> float:
        return max((k.time for k in self.keys), default=0.0)

    def sorted_keys(self) -> list[Keyframe]:
        return sorted(self.keys, key=lambda k: k.time)

    def key(self, key_id: str) -> Keyframe:
        for k in self.keys:
            if k.id == key_id:
                return k
        raise KeyError(f"找不到關鍵影格 '{key_id}'")

    def next_id(self) -> str:
        used = {k.id for k in self.keys}
        n = 1
        while f"key{n}" in used:
            n += 1
        return f"key{n}"

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"keys": [k.to_dict() for k in self.sorted_keys()]}
        if self.interpolation != "linear":
            data["interpolation"] = self.interpolation
        if self.solve_mates:
            data["solve_mates"] = True
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "MotionTimeline":
        if d is None:
            return cls()
        if not isinstance(d, dict):
            raise ValueError("動作研究的時間軸記錄必須是物件")
        interpolation = d.get("interpolation", "linear")
        if interpolation not in INTERPOLATIONS:
            raise ValueError(f"插值方式必須是 {'、'.join(INTERPOLATIONS)} 之一")
        keys = [Keyframe.from_dict(k) for k in d.get("keys", [])]
        if len({k.id for k in keys}) != len(keys):
            raise ValueError("時間軸內有重複的關鍵影格 id")
        return cls(keys, interpolation, bool(d.get("solve_mates", False)))


def pose_at(timeline: MotionTimeline, t: float) -> dict[str, np.ndarray]:
    """Pose of every component named by a key, at time ``t`` (clamped to the first / last key of that component)."""
    keys = timeline.sorted_keys()
    out: dict[str, np.ndarray] = {}
    for cid in {c for k in keys for c in k.poses}:
        holders = [(k.time, k.pose(cid)) for k in keys if cid in k.poses]
        if t <= holders[0][0]:
            out[cid] = holders[0][1]
            continue
        if t >= holders[-1][0]:
            out[cid] = holders[-1][1]
            continue
        for (t0, p0), (t1, p1) in zip(holders, holders[1:]):
            if t0 <= t <= t1:
                f = 0.0 if t1 - t0 < 1e-12 else (t - t0) / (t1 - t0)
                if timeline.interpolation == "smooth":
                    f = f * f * (3.0 - 2.0 * f)
                out[cid] = interpolate_pose(p0, p1, f)
                break
    return out
