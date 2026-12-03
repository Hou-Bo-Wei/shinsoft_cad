"""The study set-up: fixtures and loads on faces, stored with the document, and their mapping onto the voxel nodes.

Everything the user picks is a persistent reference (``{"kind": "face", "selector": ...}`` like the features use), so the
set-up survives a rebuild. Units: mm, N, MPa.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.kernel.mesh import FaceMesh
from shincad.kernel.selectors import select_faces
from shincad.simulation.fem import Mesh
from shincad.simulation.voxel import MESH_TARGETS

__all__ = [
    "DIRECTION_MODES",
    "FaceSamples",
    "Fixture",
    "Load",
    "StudyConfig",
    "face_samples",
    "get_study",
    "map_fixture",
    "map_load",
    "resolve_faces",
    "save_study",
    "studies",
]

LOAD_TYPES = {"force": "力", "pressure": "壓力"}
DIRECTION_MODES = {"normal": "垂直於面", "vector": "指定向量", "edge": "沿直線邊", "face": "垂直於另一個平面"}
_PROP_KEY = "simulation"


def _face_list(value: Any, what: str) -> list[dict]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{what}至少要選一個面")
    out = []
    for item in value:
        if not isinstance(item, dict) or item.get("kind") != "face" or not isinstance(item.get("selector"), dict):
            raise ValueError(f"{what}的面參照必須是 {{\"kind\": \"face\", \"selector\": ...}}")
        out.append({"kind": "face", "selector": copy.deepcopy(item["selector"])})
    return out


def _number(value: Any, what: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{what}必須是有限的數字，收到 {value!r}")
    if positive and value <= 0:
        raise ValueError(f"{what}必須大於 0，收到 {value!r}")
    return float(value)


@dataclass
class Fixture:
    """夾具: the nodes on these faces cannot move."""

    id: str
    name: str
    faces: list[dict]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "faces": copy.deepcopy(self.faces)}

    @classmethod
    def from_dict(cls, data: Any) -> "Fixture":
        if not isinstance(data, dict) or not isinstance(data.get("id"), str):
            raise ValueError("夾具記錄不正確")
        return cls(data["id"], str(data.get("name") or data["id"]), _face_list(data.get("faces"), "夾具"))


@dataclass
class Load:
    """負載: a force (N, total over the faces) or a pressure (MPa) on faces.

    A force or pressure pushes into the part along the face normal by default (``reverse`` pulls it out); a force
    given as a vector, along a straight edge or along another planar face's normal acts exactly in that direction
    (``reverse`` flips it).
    """

    id: str
    name: str
    type: str
    faces: list[dict]
    magnitude: float
    direction: dict = field(default_factory=lambda: {"mode": "normal"})
    reverse: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "type": self.type, "faces": copy.deepcopy(self.faces),
            "magnitude": self.magnitude, "direction": copy.deepcopy(self.direction), "reverse": self.reverse,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Load":
        if not isinstance(data, dict) or not isinstance(data.get("id"), str):
            raise ValueError("負載記錄不正確")
        kind = data.get("type")
        if kind not in LOAD_TYPES:
            raise ValueError(f"負載類型必須是 {'、'.join(LOAD_TYPES)} 之一，收到 {kind!r}")
        direction = check_direction(data.get("direction") or {"mode": "normal"})
        if kind == "pressure" and direction["mode"] != "normal":
            raise ValueError("壓力一律垂直於面，不能指定方向")
        magnitude = _number(data.get("magnitude"), "負載大小", positive=True)
        return cls(
            data["id"], str(data.get("name") or data["id"]), kind, _face_list(data.get("faces"), "負載"), magnitude,
            direction, bool(data.get("reverse", False)),
        )


def check_direction(value: Any) -> dict:
    if not isinstance(value, dict) or value.get("mode") not in DIRECTION_MODES:
        raise ValueError(f"方向的 mode 必須是 {'、'.join(DIRECTION_MODES)} 之一")
    mode = value["mode"]
    if mode == "normal":
        return {"mode": "normal"}
    if mode == "vector":
        vec = value.get("vector")
        if not isinstance(vec, (list, tuple)) or len(vec) != 3:
            raise ValueError("方向 vector 必須是 3 個數字 [x, y, z]")
        numbers = [_number(v, "方向分量") for v in vec]
        if math.sqrt(sum(v * v for v in numbers)) < 1e-12:
            raise ValueError("方向 vector 不可為零向量")
        return {"mode": "vector", "vector": numbers}
    key = "edge" if mode == "edge" else "face"
    ref = value.get(key)
    if not isinstance(ref, dict) or ref.get("kind") != key or not isinstance(ref.get("selector"), dict):
        raise ValueError(f"方向 mode={mode} 需要 {key} 參照 {{\"kind\": \"{key}\", \"selector\": ...}}")
    return {"mode": mode, key: {"kind": key, "selector": copy.deepcopy(ref["selector"])}}


@dataclass
class StudyConfig:
    part_id: str
    mesh: str = "medium"
    #: Optional cell edge in mm (overrides the density; for exact comparisons).
    cell_size: float | None = None
    #: Overrides the material's yield strength (MPa).
    yield_strength: float | None = None
    fixtures: list[Fixture] = field(default_factory=list)
    loads: list[Load] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "mesh": self.mesh,
            "fixtures": [f.to_dict() for f in self.fixtures],
            "loads": [load.to_dict() for load in self.loads],
        }
        if self.cell_size is not None:
            data["cell_size"] = self.cell_size
        if self.yield_strength is not None:
            data["yield_strength"] = self.yield_strength
        return data

    @classmethod
    def from_dict(cls, part_id: str, data: Any) -> "StudyConfig":
        if not isinstance(data, dict):
            raise ValueError("分析設定必須是物件")
        mesh = data.get("mesh", "medium")
        if mesh not in MESH_TARGETS:
            raise ValueError(f"網格密度必須是 {'、'.join(MESH_TARGETS)} 之一，收到 {mesh!r}")
        cell = data.get("cell_size")
        yield_value = data.get("yield_strength")
        return cls(
            part_id, mesh,
            None if cell is None else _number(cell, "網格大小", positive=True),
            None if yield_value is None else _number(yield_value, "降伏強度", positive=True),
            [Fixture.from_dict(f) for f in data.get("fixtures", [])],
            [Load.from_dict(item) for item in data.get("loads", [])],
        )

    def next_id(self, prefix: str) -> str:
        used = {f.id for f in self.fixtures} | {load.id for load in self.loads}
        n = 1
        while f"{prefix}{n}" in used:
            n += 1
        return f"{prefix}{n}"

    def missing(self) -> list[str]:
        """What the study still lacks before it can run (zh-TW)."""
        problems = []
        if not self.fixtures:
            problems.append("尚未設定夾具")
        if not self.loads:
            problems.append("尚未設定負載")
        return problems


# -- storage in the document properties (saved with the file, outside the undo history) ---------------------------


def studies(document: Any) -> dict[str, Any]:
    raw = getattr(document, "props", {}).get(_PROP_KEY)
    return raw if isinstance(raw, dict) else {}


def get_study(document: Any, part_id: str) -> StudyConfig:
    """The stored study of the part (an empty one when there is none yet)."""
    raw = studies(document).get(part_id)
    if raw is None:
        return StudyConfig(part_id)
    return StudyConfig.from_dict(part_id, raw)


def save_study(document: Any, config: StudyConfig) -> None:
    current = dict(studies(document))
    current[config.part_id] = config.to_dict()
    document.props[_PROP_KEY] = current


# -- faces → sample points ---------------------------------------------------------------------------------------


def resolve_faces(shape: Any, refs_list: list[dict]) -> list[int]:
    """Face indices of the references on ``shape`` (a selector may match several faces)."""
    found: list[int] = []
    for ref in refs_list:
        try:
            found.extend(i for i in select_faces(shape, ref["selector"]) if i not in found)
        except KernelError as exc:
            raise ValueError(f"找不到先前選取的面（模型可能已改變，請重新選取）：{exc}") from None
    if not found:
        raise ValueError("選取的面在目前的模型上已不存在，請重新選取")
    return found


@dataclass
class FaceSamples:
    """Points on faces, each standing for a patch of area ``area`` (mm²) with the outward ``normal``."""

    points: np.ndarray
    areas: np.ndarray
    normals: np.ndarray
    #: face index of every sample
    face: np.ndarray

    @property
    def total_area(self) -> float:
        return float(self.areas.sum())


def face_samples(meshes: list[FaceMesh], faces: list[int], spacing: float) -> FaceSamples:
    """Triangle centroids of the faces, the triangles subdivided until they are about ``spacing`` across."""
    points, areas, normals, owner = [], [], [], []
    for index in faces:
        mesh = meshes[index]
        if len(mesh.triangles) == 0:
            continue
        tri = mesh.vertices[mesh.triangles]  # (T, 3, 3)
        cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        double_area = np.linalg.norm(cross, axis=1)
        valid = double_area > 1e-12
        tri, cross, double_area = tri[valid], cross[valid], double_area[valid]
        unit = cross / double_area[:, None]
        longest = np.maximum.reduce([np.linalg.norm(tri[:, i] - tri[:, (i + 1) % 3], axis=1) for i in range(3)])
        split = np.clip(np.ceil(longest / max(spacing, 1e-9)), 1, 60).astype(int)
        for k in np.unique(split):
            sel = split == k
            a, b, c = tri[sel, 0], tri[sel, 1], tri[sel, 2]
            weights = _centroid_weights(int(k))  # (S, 3)
            pts = (
                weights[None, :, 0:1] * a[:, None, :] + weights[None, :, 1:2] * b[:, None, :] + weights[None, :, 2:3] * c[:, None, :]
            )  # (T, S, 3)
            count = weights.shape[0]
            area = double_area[sel] / 2.0 / (k * k)
            points.append(pts.reshape(-1, 3))
            areas.append(np.repeat(area, count))
            normals.append(np.repeat(unit[sel], count, axis=0))
            owner.append(np.full(len(sel.nonzero()[0]) * count, index))
    if not points:
        raise ValueError("選取的面沒有網格，無法取樣")
    return FaceSamples(np.concatenate(points), np.concatenate(areas), np.concatenate(normals), np.concatenate(owner))


def _centroid_weights(k: int) -> np.ndarray:
    """Barycentric weights (S, 3) of the centroids of the k*k equal sub-triangles of a triangle."""
    rows = []
    for i in range(k):
        for j in range(k - i):
            rows.append(((i + 1 / 3) / k, (j + 1 / 3) / k))  # upward triangle
            if i + j <= k - 2:
                rows.append(((i + 2 / 3) / k, (j + 2 / 3) / k))  # downward triangle
    uv = np.array(rows)
    return np.column_stack([1.0 - uv.sum(axis=1), uv[:, 0], uv[:, 1]])


# -- samples → nodes ---------------------------------------------------------------------------------------------


class _Snapper:
    """Maps surface points onto the boundary nodes of a mesh."""

    def __init__(self, mesh: Mesh) -> None:
        self.mesh = mesh
        boundary = mesh.boundary_nodes()
        self.is_boundary = np.zeros(mesh.n_nodes, dtype=bool)
        self.is_boundary[boundary] = True
        self.boundary_xyz = mesh.node_xyz[boundary]
        self.boundary_ids = boundary

    def _member(self, full_ids: np.ndarray) -> np.ndarray:
        compact = self.mesh.compact(full_ids)
        ok = compact >= 0
        ok[ok] = self.is_boundary[compact[ok]]
        return np.where(ok, compact, -1)

    def _nearest_boundary(self, points: np.ndarray) -> np.ndarray:
        out = np.empty(len(points), dtype=np.int64)
        for s in range(0, len(points), 512):
            chunk = points[s : s + 512]
            d = ((chunk[:, None, :] - self.boundary_xyz[None, :, :]) ** 2).sum(axis=2)
            out[s : s + 512] = self.boundary_ids[d.argmin(axis=1)]
        return out

    def nearest(self, points: np.ndarray) -> np.ndarray:
        """Compact boundary node nearest to each point."""
        grid = self.mesh.grid
        g = (points - grid.origin) / grid.h
        top = np.array(grid.node_shape) - 1
        base = np.clip(np.floor(g).astype(np.int64), 0, np.maximum(top - 1, 0))
        best = np.full(len(points), -1, dtype=np.int64)
        best_d = np.full(len(points), np.inf)
        for offset in np.array([(a, b, c) for a in (0, 1) for b in (0, 1) for c in (0, 1)]):
            idx = np.minimum(base + offset, top)
            node = self._member(self.mesh.full_id(idx))
            d = np.linalg.norm(grid.node_position(idx) - points, axis=1)
            better = (node >= 0) & (d < best_d)
            best[better], best_d[better] = node[better], d[better]
        missing = best < 0
        if missing.any():
            best[missing] = self._nearest_boundary(points[missing])
        return best

    def weights(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Compact nodes (P, 8) and normalised trilinear weights (P, 8) over the boundary nodes of the cell around a point."""
        grid = self.mesh.grid
        g = (points - grid.origin) / grid.h
        top = np.array(grid.node_shape) - 1
        base = np.clip(np.floor(g).astype(np.int64), 0, np.maximum(top - 1, 0))
        t = np.clip(g - base, 0.0, 1.0)
        nodes = np.empty((len(points), 8), dtype=np.int64)
        weight = np.empty((len(points), 8))
        for n, offset in enumerate(np.array([(a, b, c) for a in (0, 1) for b in (0, 1) for c in (0, 1)])):
            idx = np.minimum(base + offset, top)
            nodes[:, n] = self._member(self.mesh.full_id(idx))
            w = np.prod(np.where(offset == 1, t, 1.0 - t), axis=1)
            weight[:, n] = np.where(nodes[:, n] >= 0, w, 0.0)
        total = weight.sum(axis=1)
        lost = total < 1e-6
        if lost.any():
            nodes[lost, 0] = self._nearest_boundary(points[lost])
            weight[lost] = 0.0
            weight[lost, 0] = 1.0
            nodes[lost, 1:] = 0
            total = weight.sum(axis=1)
        return np.where(weight > 0, nodes, 0), weight / total[:, None]


def map_fixture(mesh: Mesh, samples: FaceSamples) -> np.ndarray:
    """Compact numbers of the nodes held by a fixture on the sampled faces."""
    return np.unique(_Snapper(mesh).nearest(samples.points))


def map_load(
    mesh: Mesh, samples: FaceSamples, load: Load, direction: np.ndarray | None
) -> tuple[np.ndarray, float]:
    """Nodal forces (n_nodes, 3) of a load and its total magnitude in N.

    ``direction`` is the fixed unit direction of a vector / edge / face load (None = along the face normals).
    A pressure acts on every patch as P * area; a force is shared by the patches in proportion to their areas."""
    if load.type == "pressure":
        scale = load.magnitude * samples.areas
    else:
        scale = load.magnitude * samples.areas / samples.total_area
    if direction is None:  # along the face normals: into the part unless reversed
        vectors = samples.normals * (scale * (1.0 if load.reverse else -1.0))[:, None]
    else:
        vectors = np.tile(direction * (-1.0 if load.reverse else 1.0), (len(scale), 1)) * scale[:, None]
    nodes, weights = _Snapper(mesh).weights(samples.points)
    force = np.zeros((mesh.n_nodes, 3))
    for k in range(3):
        contribution = (weights * vectors[:, k : k + 1]).ravel()
        force[:, k] += np.bincount(nodes.ravel(), weights=contribution, minlength=mesh.n_nodes)
    return force, float(np.linalg.norm(vectors.sum(axis=0)))
