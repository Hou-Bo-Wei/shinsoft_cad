"""頻率分析: the lowest natural frequencies and mode shapes of a part held by its fixtures.

The same voxel mesh and element stiffness as the static study, a lumped (diagonal) mass, and a block LOBPCG iteration
for ``K x = lambda M x`` preconditioned by the multigrid V-cycle. Units: mm, tonne, s (so ``lambda`` is omega squared in 1/s^2).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from shincad.core.materials import Material
from shincad.kernel.mesh import FaceMesh, tessellate_faces
from shincad.simulation import fem
from shincad.simulation.fem import Cancelled, Mesh, SolverError
from shincad.simulation.multigrid import Multigrid
from shincad.simulation.setup import StudyConfig
from shincad.simulation.study import StudyResult, _fixture_nodes
from shincad.simulation.voxel import MESH_TARGETS, build_grid, choose_cell_size

__all__ = ["MAX_MODES", "ModalResult", "lowest_modes", "run_modal"]

MAX_MODES = 10
Progress = Callable[[float, str], None]
#: kg/m^3 -> tonne/mm^3
_DENSITY_UNIT = 1e-12


def _m_orthonormal(basis: np.ndarray, products: np.ndarray, mass: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``basis`` (and ``products``, the same combinations of K x) turned into an M-orthonormal set, dropping dependent columns."""
    norms = np.sqrt(np.maximum(np.einsum("ij,ij->j", basis, mass[:, None] * basis), 0.0))
    keep = norms > 1e-14 * max(norms.max(), 1e-300)
    basis, products = basis[:, keep] / norms[keep], products[:, keep] / norms[keep]
    gram = basis.T @ (mass[:, None] * basis)
    values, vectors = np.linalg.eigh((gram + gram.T) / 2.0)
    good = values > 1e-10 * values.max()
    transform = vectors[:, good] / np.sqrt(values[good])
    return basis @ transform, products @ transform


def lowest_modes(
    matvec: Callable[[np.ndarray], np.ndarray],
    precondition: Callable[[np.ndarray], np.ndarray],
    mass: np.ndarray,
    free: np.ndarray,
    count: int,
    *,
    block: int | None = None,
    tolerance: float = 1e-3,
    max_iterations: int = 200,
    progress: Progress | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[np.ndarray, np.ndarray, int]:
    """(eigenvalues (count,), M-normalised vectors (size, count), iterations) of the ``count`` smallest ``K x = lambda M x``.

    ``mass`` is the diagonal of M; ``free`` marks the unconstrained entries; ``matvec`` / ``precondition`` act on one vector."""
    size = len(mass)
    mass = mass * free
    m = min(block or count + 3, int(free.sum()))
    if m < 1:
        raise SolverError("沒有可以自由振動的自由度（夾具把整個零件都固定了？）")
    count = min(count, m)
    rng = np.random.default_rng(12345)

    def columns(function: Callable[[np.ndarray], np.ndarray], values: np.ndarray) -> np.ndarray:
        return np.stack([function(values[:, j]) for j in range(values.shape[1])], axis=1)

    x = rng.standard_normal((size, m)) * free[:, None]
    kx = columns(matvec, x)
    x, kx = _m_orthonormal(x, kx, mass)
    values, vectors = np.linalg.eigh(x.T @ kx)
    x, kx = x @ vectors, kx @ vectors
    p = kp = None
    iteration = 0
    for iteration in range(1, max_iterations + 1):
        if cancelled is not None and cancelled():
            raise Cancelled()
        residual = kx - (mass[:, None] * x) * values
        error = np.linalg.norm(residual, axis=0) / np.maximum(np.linalg.norm(kx, axis=0), 1e-300)
        worst = float(error[:count].max())
        if progress is not None:
            done = min(max(math.log(max(worst, 1e-300)) / math.log(tolerance), 0.0), 0.99)
            progress(done, f"計算自然頻率… 第 {iteration} 次迭代（殘差 {worst:.1e}）")
        if worst < tolerance:
            break
        w = columns(precondition, residual) * free[:, None]
        kw = columns(matvec, w)
        parts = [x, w] + ([p] if p is not None else [])
        kparts = [kx, kw] + ([kp] if kp is not None else [])
        basis, products = _m_orthonormal(np.hstack(parts), np.hstack(kparts), mass)
        reduced = basis.T @ products
        values_all, vectors_all = np.linalg.eigh((reduced + reduced.T) / 2.0)
        take = min(m, len(values_all))
        new_x, new_kx = basis @ vectors_all[:, :take], products @ vectors_all[:, :take]
        # the direction the iterate moved in: what is new in x after removing its part in the old x
        overlap = x.T @ (mass[:, None] * new_x)
        p, kp = new_x - x @ overlap, new_kx - kx @ overlap
        x, kx, values = new_x, new_kx, values_all[:take]
        if take < m:
            m = take
    order = np.argsort(values)[:count]
    return np.maximum(values[order], 0.0), x[:, order], iteration


@dataclass
class ModalResult:
    config: StudyConfig
    material: Material
    mesh: Mesh
    face_meshes: list[FaceMesh]
    #: (n_modes,) natural frequencies in Hz
    frequencies: np.ndarray
    #: (n_modes, n_nodes, 3) mode shapes, each scaled so its largest nodal displacement is 1
    shapes: np.ndarray
    iterations: int
    seconds: float
    #: total mass of the meshed part (tonne)
    mass: float
    source_shape: Any = None
    warnings: list[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.frequencies)

    def as_result(self, mode: int, study: StudyResult | None = None) -> StudyResult:
        """The mode shape as a ``StudyResult`` (displacement = shape, 'stress' = displacement magnitude) the result plots can draw."""
        shape = self.shapes[mode]
        magnitude = np.linalg.norm(shape, axis=1)
        from shincad.simulation.fem import SolveInfo

        info = SolveInfo()
        info.converged, info.iterations = True, self.iterations
        return StudyResult(
            config=self.config, material=self.material, yield_strength=0.0, mesh=self.mesh, face_meshes=self.face_meshes,
            displacement=shape, stress=None, von_mises=magnitude, info=info, reaction=np.zeros(3), applied=np.zeros(3),
            volume=self.mass, source_shape=self.source_shape,
        )

    def summary(self) -> dict[str, Any]:
        return {
            "frequencies_hz": [float(f) for f in self.frequencies], "modes": self.count, "elements": self.mesh.n_elements,
            "cell_size": self.mesh.grid.h, "iterations": self.iterations, "seconds": self.seconds,
            "mass_kg": self.mass * 1000.0, "warnings": list(self.warnings),
        }


def run_modal(
    shape: Any,
    config: StudyConfig,
    material: Material | None,
    modes: int = 5,
    *,
    progress: Progress | None = None,
    cancelled: Callable[[], bool] | None = None,
    tolerance: float = 1e-3,
) -> ModalResult:
    """Natural frequencies of the part held by the study's fixtures (the loads are not used). ``ValueError`` / ``SolverError`` are zh-TW."""
    started = time.perf_counter()
    if not config.fixtures:
        raise ValueError("尚未設定夾具（頻率分析要有固定的面）")
    if material is None:
        raise ValueError("零件還沒有指定材質，請先指定材質")
    if material.elastic_modulus <= 0:
        raise ValueError(f"材質「{material.name}」沒有彈性係數，請在材質庫補上")
    if shape is None:
        raise ValueError("零件還沒有實體可分析")
    if not 1 <= modes <= MAX_MODES:
        raise ValueError(f"模態數必須是 1～{MAX_MODES}")

    def report(fraction: float, text: str) -> None:
        if progress is not None:
            progress(fraction, text)

    source = shape
    work = source.copy(mesh=False)
    box = work.BoundingBox()
    target = MESH_TARGETS[config.mesh][1]
    h = config.cell_size or choose_cell_size(float(work.Volume()), target, np.array([box.xlen, box.ylen, box.zlen]))
    report(0.01, "建立網格…")
    face_meshes = tessellate_faces(work, tolerance=max(0.1 * h, 0.002), angular_tolerance=0.3)
    parts = [m for m in face_meshes if len(m.triangles)]
    vertices = np.concatenate([m.vertices for m in parts])
    offset, triangles = 0, []
    for m in parts:
        triangles.append(m.triangles + offset)
        offset += len(m.vertices)
    grid = build_grid(vertices, np.concatenate(triangles), float(work.Volume()), target_elements=target, cell_size=h)
    mesh = fem.build_mesh(grid)
    warnings: list[str] = []
    fixed_full = _fixture_nodes(work, config, face_meshes, mesh, 0.5 * grid.h)
    labels = fem.components(mesh)
    supported = np.isin(labels, np.unique(labels[mesh.compact(fixed_full)]))
    if not supported.all():
        element_ok = supported[mesh.connectivity[:, 0]]
        grid.active[tuple(mesh.cells[~element_ok].T)] = False
        mesh = fem.build_mesh(grid)
        warnings.append(f"{int((~element_ok).sum())} 個單元沒有和夾具相連，已略過")
    fixed = np.unique(mesh.compact(fixed_full))
    fixed = fixed[fixed >= 0]
    if len(fixed) == 0:
        raise ValueError("夾具的面沒有對應到網格，請改用較細的網格或重新選面")

    matrices = fem.element_matrices(grid.h, material.elastic_modulus * 1000.0, material.poisson_ratio)
    solver = Multigrid(mesh, matrices.stiffness, fixed)
    level = solver.levels[0]
    scale = np.ones(mesh.n_elements) if mesh.scale is None else mesh.scale
    corner_mass = scale * material.density * _DENSITY_UNIT * grid.h**3 / 8.0
    nodal_mass = np.bincount(mesh.connectivity.ravel(), weights=np.repeat(corner_mass, 8), minlength=mesh.n_nodes)
    mass = np.repeat(nodal_mass, 3)

    def solver_progress(fraction: float, text: str) -> None:
        report(0.1 + 0.88 * fraction, text)

    report(0.1, f"計算自然頻率：{mesh.n_elements} 個單元…")
    values, vectors, iterations = lowest_modes(
        level.matvec, solver.apply, mass, level.free.astype(float), modes, tolerance=tolerance, progress=solver_progress, cancelled=cancelled
    )
    shapes = vectors.T.reshape(len(values), mesh.n_nodes, 3)
    peak = np.linalg.norm(shapes, axis=2).max(axis=1)
    shapes = shapes / np.maximum(peak, 1e-300)[:, None, None]
    frequencies = np.sqrt(values) / (2.0 * math.pi)
    report(1.0, "完成")
    return ModalResult(
        config=config, material=material, mesh=mesh, face_meshes=face_meshes, frequencies=frequencies, shapes=shapes,
        iterations=iterations, seconds=time.perf_counter() - started, mass=float(nodal_mass.sum()), source_shape=source, warnings=warnings,
    )
