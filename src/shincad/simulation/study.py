"""Running a study: shape + set-up + material -> displacements, von Mises stress and factor of safety."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from shincad.core.materials import Material, builtin_materials
from shincad.kernel import references as refs
from shincad.kernel.analysis import FaceField
from shincad.kernel.errors import KernelError
from shincad.kernel.mesh import FaceMesh, tessellate_faces
from shincad.kernel.topology import list_faces
from shincad.simulation import fem
from shincad.simulation.fem import Cancelled, Mesh, SolveInfo, SolverError
from shincad.simulation.setup import StudyConfig, face_samples, map_fixture, map_load, resolve_faces
from shincad.simulation.voxel import MESH_TARGETS, VoxelGrid, build_grid, choose_cell_size, thin_wall_share

__all__ = [
    "FOS_CAP",
    "Cancelled",
    "GridField",
    "SolverError",
    "StudyResult",
    "effective_yield",
    "resolve_direction",
    "run_study",
]

#: Factors of safety above this are shown as this (stress near zero would give infinity).
FOS_CAP = 100.0
#: Share of the volume thinner than two cells above which the study warns.
THIN_WALL_WARN = 0.03
Progress = Callable[[float, str], None]


def effective_yield(material: Material | None, override: float | None = None) -> float:
    """Yield strength in MPa: the study's override, else the material's, else the built-in material of that name (0 = unknown)."""
    if override:
        return float(override)
    if material is None:
        return 0.0
    if material.yield_strength > 0:
        return material.yield_strength
    for builtin in builtin_materials():
        if builtin.name == material.name:
            return builtin.yield_strength
    return 0.0


def resolve_direction(shape: Any, direction: dict) -> np.ndarray | None:
    """Unit vector of a load direction (None = along the face normals)."""
    mode = direction["mode"]
    try:
        if mode == "normal":
            return None
        if mode == "vector":
            vec = np.array(direction["vector"], dtype=float)
        elif mode == "edge":
            index = refs.resolve_edge_reference(shape, direction["edge"]["selector"])
            vec = np.array(refs.edge_line(shape, index)[1], dtype=float)
        else:
            index = refs.resolve_face_reference(shape, direction["face"]["selector"])
            normal = list_faces(shape)[index].normal
            if normal is None:
                raise ValueError("方向用的面必須是平面")
            vec = np.array(normal, dtype=float)
    except KernelError as exc:
        raise ValueError(str(exc)) from None
    return vec / np.linalg.norm(vec)


class GridField:
    """A nodal field, extended a couple of cells beyond the solid so surface points between node planes get a value."""

    def __init__(self, mesh: Mesh, values: np.ndarray, rings: int = 2) -> None:
        values = np.asarray(values, dtype=float)
        self.scalar = values.ndim == 1
        values = values.reshape(len(values), -1)
        nodes = mesh.grid.node_shape
        self.grid = mesh.grid
        data = np.zeros((*nodes, values.shape[1]))
        known = np.zeros(nodes, dtype=bool)
        idx = mesh.node_index
        data[idx[:, 0], idx[:, 1], idx[:, 2]] = values
        known[idx[:, 0], idx[:, 1], idx[:, 2]] = True
        for _ in range(rings):
            data, known = _dilate(data, known)
        self.data = data

    def sample(self, points: np.ndarray) -> np.ndarray:
        g = (points - self.grid.origin) / self.grid.h
        top = np.array(self.data.shape[:3]) - 1
        base = np.clip(np.floor(g).astype(np.int64), 0, np.maximum(top - 1, 0))
        t = np.clip(g - base, 0.0, 1.0)
        out = np.zeros((len(points), self.data.shape[3]))
        for a in (0, 1):
            for b in (0, 1):
                for c in (0, 1):
                    idx = np.minimum(base + np.array((a, b, c)), top)
                    w = np.prod(np.where(np.array((a, b, c)) == 1, t, 1.0 - t), axis=1)
                    out += w[:, None] * self.data[idx[:, 0], idx[:, 1], idx[:, 2]]
        return out[:, 0] if self.scalar else out


def _dilate(data: np.ndarray, known: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Give every unknown node next to known ones the mean of them (26 neighbours)."""
    nx, ny, nz = known.shape
    padded_v = np.pad(data * known[..., None], ((1, 1), (1, 1), (1, 1), (0, 0)))
    padded_k = np.pad(known.astype(float), 1)
    total = np.zeros_like(data)
    count = np.zeros(known.shape)
    for dx in (0, 1, 2):
        for dy in (0, 1, 2):
            for dz in (0, 1, 2):
                if (dx, dy, dz) == (1, 1, 1):
                    continue
                total += padded_v[dx : dx + nx, dy : dy + ny, dz : dz + nz]
                count += padded_k[dx : dx + nx, dy : dy + ny, dz : dz + nz]
    new = (~known) & (count > 0)
    data = data.copy()
    data[new] = total[new] / count[new][:, None]
    return data, known | new


@dataclass
class StudyResult:
    config: StudyConfig
    material: Material
    yield_strength: float
    mesh: Mesh
    face_meshes: list[FaceMesh]
    displacement: np.ndarray
    #: (n_nodes, 6) stress tensor; None in a result that was read back from the file (only von Mises is saved)
    stress: np.ndarray | None
    von_mises: np.ndarray
    info: SolveInfo
    #: total reaction at the fixtures and the total applied force (N) - they must agree
    reaction: np.ndarray
    applied: np.ndarray
    volume: float
    warnings: list[str] = field(default_factory=list)
    #: the shape that was analysed (a later model change makes the result stale)
    source_shape: Any = None
    seconds: float = 0.0
    thin_wall_share: float = 0.0
    #: identifies the model + set-up + material the result belongs to (see ``persist``)
    signature: str = ""
    _fields: dict[str, GridField] = field(default_factory=dict, repr=False)

    # -- node fields -----------------------------------------------------------------------------------

    @property
    def displacement_magnitude(self) -> np.ndarray:
        return np.linalg.norm(self.displacement, axis=1)

    @property
    def factor_of_safety(self) -> np.ndarray:
        if self.yield_strength <= 0:
            return np.full(self.mesh.n_nodes, np.nan)
        return self.yield_strength / np.maximum(self.von_mises, self.yield_strength / FOS_CAP)

    def _field(self, key: str) -> GridField:
        if key not in self._fields:
            values = {"vm": self.von_mises, "disp": self.displacement_magnitude, "u": self.displacement}[key]
            self._fields[key] = GridField(self.mesh, values)
        return self._fields[key]

    def sample(self, kind: str, points: np.ndarray) -> np.ndarray:
        """Field ``kind`` ("vm", "disp", "fos") at surface points."""
        if kind == "fos":
            if self.yield_strength <= 0:
                return np.full(len(points), np.nan)
            vm = self._field("vm").sample(points)
            return self.yield_strength / np.maximum(vm, self.yield_strength / FOS_CAP)
        return self._field(kind).sample(points)

    def values_at(self, point: np.ndarray) -> dict[str, float]:
        """Von Mises (MPa), displacement magnitude (mm) and factor of safety at one point on the model (the 探測 tool)."""
        p = np.asarray(point, dtype=float).reshape(1, 3)
        vm = float(self.sample("vm", p)[0])
        disp = float(self.sample("disp", p)[0])
        fos = float(self.sample("fos", p)[0])
        return {"vm": vm, "disp": disp, "fos": fos}

    def displacement_at(self, points: np.ndarray) -> np.ndarray:
        return self._field("u").sample(points)

    # -- numbers ---------------------------------------------------------------------------------------

    def extremes(self, kind: str) -> tuple[float, np.ndarray, float, np.ndarray]:
        """(max value, its position, min value, its position) over the surface nodes of field ``kind``."""
        values = {"vm": self.von_mises, "disp": self.displacement_magnitude, "fos": self.factor_of_safety}[kind]
        surface = np.intersect1d(self.mesh.boundary_nodes(), self.mesh.solid_nodes())  # not the empty corners of cut cells
        if len(surface) == 0:
            surface = self.mesh.boundary_nodes()
        xyz = self.mesh.node_xyz[surface]
        v = values[surface]
        if not np.isfinite(v).any():
            return float("nan"), xyz[0], float("nan"), xyz[0]
        hi, lo = int(np.nanargmax(v)), int(np.nanargmin(v))
        return float(v[hi]), xyz[hi], float(v[lo]), xyz[lo]

    @property
    def stats(self) -> dict[str, Any]:
        vm_max, vm_at, vm_min, _ = self.extremes("vm")
        u_max, u_at, _, _ = self.extremes("disp")
        _, _, fos_min, fos_at = self.extremes("fos")
        voxel_volume = self.mesh.grid.solid_volume if self.mesh.scale is None else float(self.mesh.scale.sum()) * self.mesh.grid.h**3
        return {
            "max_von_mises": vm_max, "max_von_mises_at": [float(v) for v in vm_at],
            "max_displacement": u_max, "max_displacement_at": [float(v) for v in u_at],
            "min_factor_of_safety": None if np.isnan(fos_min) else fos_min,
            "min_factor_of_safety_at": [float(v) for v in fos_at],
            "yield_strength": self.yield_strength,
            "material": self.material.name,
            "elements": self.mesh.n_elements, "nodes": self.mesh.n_nodes, "cell_size": self.mesh.grid.h,
            "iterations": self.info.iterations, "residual": self.info.relative_residual, "converged": self.info.converged,
            "solve_seconds": self.info.seconds, "total_seconds": self.seconds,
            "volume_ratio": voxel_volume / self.volume if self.volume else None,
            "applied_force": [float(v) for v in self.applied], "reaction_force": [float(v) for v in self.reaction],
            "thin_wall_share": self.thin_wall_share,
            "warnings": list(self.warnings),
        }

    def verdict(self) -> str:
        fos = self.stats["min_factor_of_safety"]
        if fos is None:
            return "材質沒有降伏強度，無法判斷安全係數"
        return "安全（最小安全係數 ≥ 1）" if fos >= 1.0 else "不安全：有區域的應力超過降伏強度"

    # -- display ---------------------------------------------------------------------------------------

    def auto_deformation_scale(self) -> float:
        """Scale that shows the largest displacement as about a tenth of the model size."""
        _, high = self.mesh.grid.origin, self.mesh.grid.origin + self.mesh.grid.h * np.array(self.mesh.grid.shape)
        size = float(np.linalg.norm(high - self.mesh.grid.origin))
        peak = float(self.displacement_magnitude.max())
        return 0.1 * size / peak if peak > 1e-12 else 1.0

    def face_fields(self, kind: str, deformation_scale: float = 0.0) -> list[FaceField]:
        """The tessellation coloured by field ``kind``; vertices moved by ``deformation_scale`` times the displacement."""
        out = []
        for mesh in self.face_meshes:
            if len(mesh.triangles) == 0:
                out.append(FaceField(mesh.index, mesh.vertices, mesh.normals, mesh.triangles, np.zeros(0)))
                continue
            vertices = mesh.vertices
            if deformation_scale:
                vertices = vertices + deformation_scale * self.displacement_at(vertices)
            out.append(FaceField(mesh.index, vertices, mesh.normals, mesh.triangles, self.sample(kind, mesh.vertices)))
        return out


def run_study(
    shape: Any,
    config: StudyConfig,
    material: Material | None,
    *,
    progress: Progress | None = None,
    cancelled: Callable[[], bool] | None = None,
    tolerance: float = 1e-6,
) -> StudyResult:
    """Mesh the solid, apply fixtures and loads, solve. ``ValueError`` / ``SolverError`` carry zh-TW messages."""
    started = time.perf_counter()

    def report(fraction: float, text: str) -> None:
        if progress is not None:
            progress(fraction, text)

    def check() -> None:
        if cancelled is not None and cancelled():
            raise Cancelled()

    problems = config.missing()
    if problems:
        raise ValueError("，".join(problems))
    if material is None:
        raise ValueError("零件還沒有指定材質，請先指定材質")
    if material.elastic_modulus <= 0:
        raise ValueError(f"材質「{material.name}」沒有彈性係數，請在材質庫補上")
    if shape is None:
        raise ValueError("零件還沒有實體可分析")
    modulus = material.elastic_modulus * 1000.0  # GPa -> MPa
    source = shape
    shape = source.copy(mesh=False)  # meshing cleans and rebuilds the triangulation: never touch the one the viewport shows
    volume = float(shape.Volume())
    box = shape.BoundingBox()
    extent = np.array([box.xlen, box.ylen, box.zlen])
    target = MESH_TARGETS[config.mesh][1]
    h = config.cell_size or choose_cell_size(volume, target, extent)
    report(0.01, "建立網格…")
    face_meshes = tessellate_faces(shape, tolerance=max(0.1 * h, 0.002), angular_tolerance=0.3)
    check()
    vertices = np.concatenate([m.vertices for m in face_meshes if len(m.triangles)])
    offset, triangles = 0, []
    for m in face_meshes:
        if len(m.triangles):
            triangles.append(m.triangles + offset)
            offset += len(m.vertices)
    grid = build_grid(vertices, np.concatenate(triangles), volume, target_elements=target, cell_size=h)
    check()
    warnings: list[str] = []
    mesh = fem.build_mesh(grid)
    thin = thin_wall_share(np.where(grid.active, 1.0 if grid.fraction is None else grid.fraction, 0.0))
    if thin > THIN_WALL_WARN:
        advice = "請縮小網格邊長（網格大小）" if config.cell_size or config.mesh == "fine" else "建議改用「細」網格"
        warnings.append(f"約 {thin * 100:.0f}% 的材料壁厚不到 2 格網格，彎曲剛性與應力可能不準；{advice}")

    # fixtures and loads on the surface of the voxel mesh
    spacing = 0.5 * grid.h
    fixed_full = _fixture_nodes(shape, config, face_meshes, mesh, spacing)
    keep_labels = np.unique(fem.components(mesh)[mesh.compact(fixed_full)])
    labels = fem.components(mesh)
    supported = np.isin(labels, keep_labels)
    dropped = 0
    if not supported.all():
        element_ok = supported[mesh.connectivity[:, 0]]
        dropped = int((~element_ok).sum())
        grid.active[tuple(mesh.cells[~element_ok].T)] = False
        mesh = fem.build_mesh(grid)
        warnings.append(f"{dropped} 個單元沒有和夾具相連（網格太粗造成的小碎塊），已略過；若零件有薄壁請用較細的網格")
    fixed = np.unique(mesh.compact(fixed_full))
    fixed = fixed[fixed >= 0]
    if len(fixed) == 0:
        raise ValueError("夾具的面沒有對應到網格，請改用較細的網格或重新選面")
    force = np.zeros((mesh.n_nodes, 3))
    for load in config.loads:
        faces = resolve_faces(shape, load.faces)
        samples = face_samples(face_meshes, faces, spacing)
        direction = resolve_direction(shape, load.direction)
        nodal, _ = map_load(mesh, samples, load, direction)
        force += nodal
    applied = force.sum(axis=0)
    if float(np.linalg.norm(force)) < 1e-12:
        raise ValueError("負載沒有產生任何作用力（方向互相抵消？）")
    check()
    report(0.08, f"求解：{mesh.n_elements} 個單元…")

    def solver_progress(fraction: float, text: str) -> None:
        report(0.08 + 0.82 * fraction, text)

    matrices = fem.element_matrices(mesh.grid.h, modulus, material.poisson_ratio)
    info = SolveInfo()
    info.dropped_elements = dropped
    displacement = fem.pcg_solve(mesh, matrices, force, fixed, tolerance=tolerance, progress=solver_progress, cancelled=cancelled, info=info)
    if not info.converged:
        warnings.append(f"求解器在 {info.iterations} 次迭代後殘差仍是 {info.relative_residual:.1e}，結果可能不準確")
    report(0.92, "計算應力…")
    stress = fem.nodal_stress(mesh, matrices, displacement)
    vm = fem.von_mises(stress)
    # reaction of the fixed nodes = -(sum of applied forces) by equilibrium; measured from K u as a check
    internal = fem._apply(
        matrices.stiffness, fem.element_dofs(mesh), displacement.reshape(-1), 3 * mesh.n_nodes, scale=mesh.scale
    ).reshape(-1, 3)
    reaction = (internal[fixed] - force[fixed]).sum(axis=0)
    report(1.0, "完成")
    return StudyResult(
        config=config, material=material, yield_strength=effective_yield(material, config.yield_strength), mesh=mesh,
        face_meshes=face_meshes, displacement=displacement, stress=stress, von_mises=vm, info=info, reaction=reaction,
        applied=applied, volume=volume, warnings=warnings, source_shape=source, seconds=time.perf_counter() - started,
        thin_wall_share=thin,
    )


def _fixture_nodes(shape: Any, config: StudyConfig, face_meshes: list[FaceMesh], mesh: Mesh, spacing: float) -> np.ndarray:
    full: list[np.ndarray] = []
    for fixture in config.fixtures:
        faces = resolve_faces(shape, fixture.faces)
        samples = face_samples(face_meshes, faces, spacing)
        full.append(mesh.node_ids[map_fixture(mesh, samples)])
    return np.unique(np.concatenate(full))
