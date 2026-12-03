"""評估 analyses of a solid: 拔模分析, 底切分析, 曲率, 斑馬紋 and 厚度分析 (no Qt, no VTK).

Every analysis works on the per-face tessellation of the shape (``mesh.tessellate_faces``): each face
has its own vertices with outward unit normals. The results are either a class per face (draft,
undercut) or a scalar per vertex (curvature, thickness) that the GUI turns into colours.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cadquery
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location

from shincad.kernel.errors import KernelError
from shincad.kernel.mesh import FaceMesh, tessellate_faces

Vec3 = tuple[float, float, float]

#: Draft classes in display order with their zh-TW names (SolidWorks: 正拔模／負拔模／需要拔模／跨立面).
DRAFT_CLASSES: dict[str, str] = {
    "positive": "正拔模",
    "negative": "負拔模",
    "requires": "需要拔模",
    "straddle": "跨立面",
}
#: Undercut classes: faces seen from one side, from both, or from neither (an undercut).
UNDERCUT_CLASSES: dict[str, str] = {
    "direction1": "方向 1 可脫模",
    "direction2": "方向 2 可脫模",
    "parallel": "平行於脫模方向",
    "undercut": "底切",
}
CURVATURE_KINDS: dict[str, str] = {
    "mean": "平均曲率",
    "gaussian": "高斯曲率",
    "max": "最大主曲率",
    "min": "最小主曲率",
}


@dataclass(frozen=True)
class FaceField:
    """One face of the tessellation with a scalar per vertex (``values``; NaN = no value there)."""

    index: int
    vertices: np.ndarray
    normals: np.ndarray
    triangles: np.ndarray
    values: np.ndarray


# -- helpers -------------------------------------------------------------------------------------------------


def _unit(direction: Vec3 | np.ndarray) -> np.ndarray:
    vec = np.asarray(direction, dtype=float)
    length = float(np.linalg.norm(vec))
    if length < 1e-12:
        raise KernelError("方向不可為零向量")
    return vec / length


def _diagonal(shape: cadquery.Shape) -> float:
    box = shape.BoundingBox()
    return float(math.sqrt(box.xlen**2 + box.ylen**2 + box.zlen**2)) or 1.0


def analysis_meshes(shape: cadquery.Shape, tolerance: float | None = None) -> list[FaceMesh]:
    """Per-face tessellation with a deflection that follows the size of the shape."""
    if shape is None:
        raise KernelError("沒有可分析的實體")
    tol = tolerance if tolerance is not None else max(_diagonal(shape) * 1e-3, 1e-3)
    return tessellate_faces(shape, tol, 0.1)


# -- 拔模分析 ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DraftResult:
    """Class of every face of the shape (by ``shape.Faces()`` index) and the counts per class.

    ``min_draft`` / ``max_draft`` are the smallest and largest draft angle (degrees, positive = leaning
    away from the pull direction) found on each face; faces without a mesh get NaN and the class ``None``.
    """

    direction: Vec3
    angle: float
    classes: list[str | None]
    min_draft: list[float]
    max_draft: list[float]
    counts: dict[str, int] = field(default_factory=dict)

    def faces_of(self, name: str) -> list[int]:
        return [i for i, c in enumerate(self.classes) if c == name]

    def summary(self) -> str:
        return "，".join(f"{DRAFT_CLASSES[k]} {self.counts.get(k, 0)}" for k in DRAFT_CLASSES)


def draft_analysis(
    shape: cadquery.Shape, direction: Vec3, angle: float = 1.0, meshes: list[FaceMesh] | None = None
) -> DraftResult:
    """拔模分析: classify the faces by their draft angle against the pull ``direction`` (脫模方向).

    The draft angle of a face point is ``asin(n . d)`` for the outward normal ``n``: a vertical wall is 0°,
    a face looking along ``d`` is +90°. With the required ``angle`` θ a face is
    ``positive`` when its smallest draft is >= θ, ``negative`` when its largest is <= -θ, ``straddle`` when it
    holds both (>= θ and <= -θ) and ``requires`` otherwise (some part of it lies within ±θ).
    """
    if angle < 0.0 or angle >= 90.0:
        raise KernelError("拔模角度必須介於 0° 與 90° 之間")
    d = _unit(direction)
    meshes = meshes if meshes is not None else analysis_meshes(shape)
    classes: list[str | None] = []
    lows: list[float] = []
    highs: list[float] = []
    counts = {name: 0 for name in DRAFT_CLASSES}
    for mesh in meshes:
        if len(mesh.normals) == 0:
            classes.append(None)
            lows.append(math.nan)
            highs.append(math.nan)
            continue
        drafts = np.degrees(np.arcsin(np.clip(mesh.normals @ d, -1.0, 1.0)))
        low, high = float(drafts.min()), float(drafts.max())
        # a hair of tolerance so an exactly-θ face (a 5° taper against 5°) counts as drafted
        eps = 1e-6
        if low >= angle - eps:
            name = "positive"
        elif high <= -angle + eps:
            name = "negative"
        elif high >= angle - eps and low <= -angle + eps:
            name = "straddle"
        else:
            name = "requires"
        classes.append(name)
        lows.append(low)
        highs.append(high)
        counts[name] += 1
    return DraftResult(tuple(d), float(angle), classes, lows, highs, counts)  # type: ignore[arg-type]


# -- ray casting ---------------------------------------------------------------------------------------------


def _soup(meshes: list[FaceMesh]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Triangle soup of all faces: (v0, edge1, edge2) arrays."""
    v0, e1, e2 = [], [], []
    for mesh in meshes:
        if len(mesh.triangles) == 0:
            continue
        a, b, c = (mesh.vertices[mesh.triangles[:, k]] for k in range(3))
        v0.append(a)
        e1.append(b - a)
        e2.append(c - a)
    if not v0:
        return np.zeros((0, 3)), np.zeros((0, 3)), np.zeros((0, 3))
    return np.concatenate(v0), np.concatenate(e1), np.concatenate(e2)


def first_hits(
    origins: np.ndarray,
    directions: np.ndarray,
    soup: tuple[np.ndarray, np.ndarray, np.ndarray],
    budget: int = 1_500_000,
) -> np.ndarray:
    """Distance along each ray (unit ``directions``) to the nearest triangle of ``soup`` ahead of the
    origin (Möller–Trumbore); ``inf`` where nothing is hit."""
    v0, e1, e2 = soup
    count = len(origins)
    result = np.full(count, np.inf)
    triangles = len(v0)
    if count == 0 or triangles == 0:
        return result
    chunk = max(1, budget // triangles)
    for start in range(0, count, chunk):
        o = origins[start : start + chunk][:, None, :]
        d = directions[start : start + chunk][:, None, :]
        h = np.cross(d, e2[None, :, :])
        a = np.einsum("ptk,ptk->pt", np.broadcast_to(e1[None], h.shape), h)
        ok = np.abs(a) > 1e-12
        inv = np.where(ok, 1.0 / np.where(ok, a, 1.0), 0.0)
        s = o - v0[None, :, :]
        u = inv * np.einsum("ptk,ptk->pt", s, h)
        q = np.cross(s, e1[None, :, :])
        v = inv * np.einsum("ptk,ptk->pt", np.broadcast_to(d, q.shape), q)
        t = inv * np.einsum("ptk,ptk->pt", np.broadcast_to(e2[None], q.shape), q)
        hit = ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1.0 + 1e-9) & (t > 0.0)
        result[start : start + chunk] = np.where(hit, t, np.inf).min(axis=1)
    return result


# -- 底切分析 ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class UndercutResult:
    direction: Vec3
    classes: list[str | None]
    counts: dict[str, int]

    def faces_of(self, name: str) -> list[int]:
        return [i for i, c in enumerate(self.classes) if c == name]

    def summary(self) -> str:
        return "，".join(f"{UNDERCUT_CLASSES[k]} {self.counts.get(k, 0)}" for k in UNDERCUT_CLASSES)


def undercut_analysis(
    shape: cadquery.Shape, direction: Vec3, meshes: list[FaceMesh] | None = None, samples_per_face: int = 6
) -> UndercutResult:
    """底切分析: which faces a two-part mould opening along ``direction`` can reach.

    A face is ``direction1`` when it looks towards +d and nothing blocks it along +d, ``direction2`` the
    same towards -d, ``parallel`` when it stands along d (it neither looks up nor down) and is free on one
    side, and ``undercut`` when something blocks it (it can be reached from neither half of the mould).
    """
    d = _unit(direction)
    meshes = meshes if meshes is not None else analysis_meshes(shape)
    soup = _soup(meshes)
    diag = _diagonal(shape)
    eps = diag * 1e-5
    classes: list[str | None] = []
    counts = {name: 0 for name in UNDERCUT_CLASSES}
    for mesh in meshes:
        if len(mesh.triangles) == 0:
            classes.append(None)
            continue
        centers = mesh.vertices[mesh.triangles].mean(axis=1)
        normals = mesh.normals[mesh.triangles].mean(axis=1)
        step = max(1, len(centers) // samples_per_face)
        centers, normals = centers[::step], normals[::step]
        facing = normals @ d
        up = facing > 1e-3
        down = facing < -1e-3
        # each sample is judged along the direction its normal faces (vertical walls: either way is free)
        free_up = np.isinf(first_hits(centers + normals * eps + d * eps, np.broadcast_to(d, centers.shape), soup))
        free_down = np.isinf(first_hits(centers + normals * eps - d * eps, np.broadcast_to(-d, centers.shape), soup))
        reached_up = up & free_up
        reached_down = down & free_down
        reached_side = ~up & ~down & (free_up | free_down)
        total = len(centers)
        if reached_up.sum() + reached_down.sum() + reached_side.sum() < total * 0.5:
            name = "undercut"
        elif reached_up.sum() >= max(reached_down.sum(), reached_side.sum()):
            name = "direction1"
        elif reached_down.sum() >= reached_side.sum():
            name = "direction2"
        else:
            name = "parallel"
        classes.append(name)
        counts[name] += 1
    return UndercutResult(tuple(d), classes, counts)  # type: ignore[arg-type]


# -- 曲率 ---------------------------------------------------------------------------------------------------


def _face_uv(face: cadquery.Face, count: int) -> np.ndarray | None:
    """(u, v) of the nodes of the face's existing triangulation (None when it has none or the count differs)."""
    triangulation = BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location())
    if triangulation is None or triangulation.NbNodes() != count:
        return None
    return np.array([(triangulation.UVNode(i).X(), triangulation.UVNode(i).Y()) for i in range(1, count + 1)])


def curvature_fields(shape: cadquery.Shape, kind: str = "mean", tolerance: float | None = None) -> list[FaceField]:
    """曲率: the curvature at every vertex of the tessellation (OCC ``BRepLProp_SLProps`` on the face).

    ``kind`` is one of ``CURVATURE_KINDS``. The sign is positive where the surface is convex seen from outside
    the material (a sphere is +1/R, the wall of a hole -1/R) and the unit is 1/mm. Planes are 0.
    """
    if kind not in CURVATURE_KINDS:
        raise KernelError(f"未知的曲率種類：{kind}")
    meshes = analysis_meshes(shape, tolerance)
    fields: list[FaceField] = []
    for face, mesh in zip(shape.Faces(), meshes):
        count = len(mesh.vertices)
        values = np.full(count, math.nan)
        uv = _face_uv(face, count) if count else None
        if uv is not None:
            adaptor = BRepAdaptor_Surface(face.wrapped, True)
            reverse = face.wrapped.Orientation() == TopAbs_REVERSED
            props = BRepLProp_SLProps(adaptor, 2, 1e-9)
            for i, (u, v) in enumerate(uv):
                props.SetParameters(float(u), float(v))
                if not props.IsCurvatureDefined():
                    continue
                # SLProps counts a surface curving away from its own normal as negative; the face may be reversed
                # against the surface, so convex-from-outside = positive needs the flip below
                if kind == "gaussian":
                    values[i] = props.GaussianCurvature()
                elif kind == "mean":
                    values[i] = (1.0 if reverse else -1.0) * props.MeanCurvature()
                elif kind == "max":
                    values[i] = props.MaxCurvature() if reverse else -props.MinCurvature()
                else:
                    values[i] = props.MinCurvature() if reverse else -props.MaxCurvature()
        fields.append(FaceField(mesh.index, mesh.vertices, mesh.normals, mesh.triangles, values))
    return fields


# -- 斑馬紋 -------------------------------------------------------------------------------------------------


def zebra_coordinates(
    normals: np.ndarray, view_direction: Vec3, axis: Vec3, stripes: float = 12.0
) -> np.ndarray:
    """Texture coordinate of 斑馬紋 per vertex: the reflection of the view ray in the surface, projected on ``axis``.

    ``view_direction`` points from the camera into the scene. A plane facing the camera gets one constant value
    (a flat face shows one band); curved faces show the stripes bending with the curvature; the coordinate moves
    when the view turns, as the reflection of a striped dome does.
    """
    v = _unit(view_direction)
    a = _unit(axis)
    reflected = v[None, :] - 2.0 * (normals @ v)[:, None] * normals
    return (reflected @ a) * stripes / 2.0 + 0.5


# -- 厚度分析 -----------------------------------------------------------------------------------------------


def _subdivide(vertices: np.ndarray, normals: np.ndarray, triangles: np.ndarray):
    """One midpoint subdivision step (shared edges give one shared new vertex)."""
    count = len(vertices)
    edges = np.vstack([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
    edges.sort(axis=1)
    keys = edges[:, 0].astype(np.int64) * count + edges[:, 1]
    unique, inverse = np.unique(keys, return_inverse=True)
    a, b = unique // count, unique % count
    mid_v = (vertices[a] + vertices[b]) / 2.0
    mid_n = normals[a] + normals[b]
    length = np.linalg.norm(mid_n, axis=1)
    mid_n = np.where(length[:, None] > 1e-12, mid_n / np.maximum(length, 1e-12)[:, None], normals[a])
    m = len(triangles)
    m01, m12, m20 = (inverse[k * m : (k + 1) * m] + count for k in range(3))
    t0, t1, t2 = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    new = np.vstack(
        [
            np.stack([t0, m01, m20], axis=1),
            np.stack([t1, m12, m01], axis=1),
            np.stack([t2, m20, m12], axis=1),
            np.stack([m01, m12, m20], axis=1),
        ]
    )
    return np.vstack([vertices, mid_v]), np.vstack([normals, mid_n]), new


def _refine(mesh: FaceMesh, target_edge: float, limit: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    vertices, normals, triangles = mesh.vertices, mesh.normals, mesh.triangles
    for _ in range(6):
        if len(triangles) == 0 or len(triangles) * 4 > limit:
            break
        edge = np.linalg.norm(vertices[triangles[:, 1]] - vertices[triangles[:, 0]], axis=1)
        edge = np.maximum(edge, np.linalg.norm(vertices[triangles[:, 2]] - vertices[triangles[:, 0]], axis=1))
        if float(edge.max()) <= target_edge:
            break
        vertices, normals, triangles = _subdivide(vertices, normals, triangles)
    return vertices, normals, triangles


def thickness_fields(shape: cadquery.Shape, max_samples: int = 4000) -> list[FaceField]:
    """厚度分析: the wall thickness at the vertices of a refined tessellation.

    From every vertex a ray goes inward (against the outward normal) and the distance to the first surface it
    meets is the thickness there (NaN when nothing is met, e.g. an open surface). About ``max_samples``
    vertices are shot in all, so the cost stays bounded for big models.
    """
    meshes = analysis_meshes(shape)
    soup = _soup(meshes)
    diag = _diagonal(shape)
    total_triangles = sum(len(m.triangles) for m in meshes) or 1
    # triangle budget per face: the refinement gets the share of the sample budget its face has in triangles
    target = diag / 30.0
    fields: list[FaceField] = []
    origins_all: list[np.ndarray] = []
    dirs_all: list[np.ndarray] = []
    pieces: list[tuple[FaceMesh, np.ndarray, np.ndarray, np.ndarray]] = []
    for mesh in meshes:
        if len(mesh.triangles) == 0:
            continue
        limit = max(64, int(max_samples * 2 * len(mesh.triangles) / total_triangles))
        vertices, normals, triangles = _refine(mesh, target, limit)
        pieces.append((mesh, vertices, normals, triangles))
    eps = diag * 1e-6
    for _, vertices, normals, _ in pieces:
        origins_all.append(vertices - normals * eps)
        dirs_all.append(-normals)
    hits = first_hits(np.concatenate(origins_all), np.concatenate(dirs_all), soup)
    offset = 0
    for mesh, vertices, normals, triangles in pieces:
        values = hits[offset : offset + len(vertices)] + eps
        offset += len(vertices)
        values = np.where(np.isfinite(values), values, math.nan)
        fields.append(FaceField(mesh.index, vertices, normals, triangles, values))
    return fields


def thin_area_fraction(fields: list[FaceField], target: float) -> float:
    """Share (0..1) of the vertices that are thinner than ``target``."""
    values = np.concatenate([f.values for f in fields]) if fields else np.zeros(0)
    values = values[np.isfinite(values)]
    return float((values < target).mean()) if len(values) else 0.0
