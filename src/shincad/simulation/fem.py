"""Hexahedral finite elements on the voxel grid and a matrix-free preconditioned conjugate gradient solver.

All elements are the same cube, so one 24x24 stiffness matrix serves every element. The element is the 8-node
hexahedron with incompatible (bubble) modes, condensed out: it does not lock in bending, which a plain linear hex does
when only a few elements span a beam's depth. Stresses are evaluated at the 2x2x2 Gauss points, extrapolated to the
element nodes and averaged where elements meet.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from shincad.simulation.voxel import VoxelGrid

__all__ = [
    "Cancelled",
    "ElementMatrices",
    "Mesh",
    "SolveInfo",
    "SolverError",
    "build_mesh",
    "components",
    "element_matrices",
    "nodal_stress",
    "pcg_solve",
    "solve_static",
    "von_mises",
]

#: Corner signs of the 8 element nodes in natural coordinates (the usual hexahedron order).
HEX_SIGNS = np.array(
    [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)], dtype=float
)
CORNER_OFFSETS = ((HEX_SIGNS + 1) / 2).astype(np.int64)

Progress = Callable[[float, str], None]


class SolverError(Exception):
    """The analysis cannot run; the message is user-facing (zh-TW)."""


class Cancelled(Exception):
    """The user cancelled the run."""


def elasticity_matrix(modulus: float, poisson: float) -> np.ndarray:
    """6x6 matrix of an isotropic material (strain order xx, yy, zz, xy, yz, zx; engineering shear strains)."""
    lam = modulus * poisson / ((1 + poisson) * (1 - 2 * poisson))
    mu = modulus / (2 * (1 + poisson))
    d = np.zeros((6, 6))
    d[:3, :3] = lam
    d[0, 0] = d[1, 1] = d[2, 2] = lam + 2 * mu
    d[3, 3] = d[4, 4] = d[5, 5] = mu
    return d


@dataclass(frozen=True)
class ElementMatrices:
    #: Condensed stiffness (24 x 24), N/mm.
    stiffness: np.ndarray
    #: Stress at each Gauss point from the 24 nodal displacements: (8, 6, 24).
    recovery: np.ndarray
    #: Gauss-point values -> node values (8 nodes x 8 Gauss points).
    extrapolation: np.ndarray
    modulus: float
    poisson: float


def _shape_gradients(natural: np.ndarray) -> np.ndarray:
    """d N_a / d (xi, eta, zeta) at ``natural`` (3,): (8, 3)."""
    s = HEX_SIGNS
    f = 1.0 + s * natural  # (8, 3)
    grads = np.empty((8, 3))
    grads[:, 0] = s[:, 0] * f[:, 1] * f[:, 2]
    grads[:, 1] = s[:, 1] * f[:, 0] * f[:, 2]
    grads[:, 2] = s[:, 2] * f[:, 0] * f[:, 1]
    return grads / 8.0


def element_matrices(h: float, modulus: float, poisson: float) -> ElementMatrices:
    """Stiffness and stress recovery of a cube of edge ``h`` (E in MPa, lengths in mm)."""
    d = elasticity_matrix(modulus, poisson)
    gauss = HEX_SIGNS / math.sqrt(3.0)
    weight = (h / 2.0) ** 3
    kuu = np.zeros((24, 24))
    kua = np.zeros((24, 9))
    kaa = np.zeros((9, 9))
    b_all, g_all = [], []
    for point in gauss:
        grads = _shape_gradients(point) * (2.0 / h)
        b = np.zeros((6, 24))
        for a in range(8):
            gx, gy, gz = grads[a]
            c = 3 * a
            b[0, c] = gx
            b[1, c + 1] = gy
            b[2, c + 2] = gz
            b[3, c], b[3, c + 1] = gy, gx
            b[4, c + 1], b[4, c + 2] = gz, gy
            b[5, c], b[5, c + 2] = gz, gx
        g = np.zeros((6, 9))
        for m in range(3):
            grad = np.zeros(3)
            grad[m] = -4.0 * point[m] / h  # d(1 - xi_m^2)/dx_m
            for comp in range(3):
                col = 3 * m + comp
                g[comp, col] = grad[comp]
                if comp == 0:
                    g[3, col], g[5, col] = grad[1], grad[2]
                elif comp == 1:
                    g[3, col], g[4, col] = grad[0], grad[2]
                else:
                    g[4, col], g[5, col] = grad[1], grad[0]
        kuu += b.T @ d @ b * weight
        kua += b.T @ d @ g * weight
        kaa += g.T @ d @ g * weight
        b_all.append(b)
        g_all.append(g)
    q = -np.linalg.solve(kaa, kua.T)  # bubble amplitudes from the nodal displacements (9 x 24)
    stiffness = kuu + kua @ q
    stiffness = (stiffness + stiffness.T) / 2.0
    recovery = np.stack([d @ (b + g @ q) for b, g in zip(b_all, g_all)])
    scaled = HEX_SIGNS * math.sqrt(3.0)
    extrapolation = np.empty((8, 8))
    for a in range(8):
        extrapolation[a] = np.prod(1.0 + HEX_SIGNS * scaled[a], axis=1) / 8.0
    return ElementMatrices(stiffness, recovery, extrapolation, modulus, poisson)


@dataclass
class Mesh:
    """The solid cells of a grid, numbered compactly."""

    grid: VoxelGrid
    #: (n_el, 3) integer cell indices
    cells: np.ndarray
    #: (n_el, 8) compact node numbers
    connectivity: np.ndarray
    #: (n_nodes,) full-grid node ids, ascending
    node_ids: np.ndarray
    #: (n_nodes, 3) integer node indices
    node_index: np.ndarray
    #: (n_el,) stiffness factor of every element (the solid share of a cut cell); None = all elements are full cubes
    scale: np.ndarray | None = None

    @property
    def n_elements(self) -> int:
        return len(self.cells)

    @property
    def n_nodes(self) -> int:
        return len(self.node_ids)

    @property
    def node_xyz(self) -> np.ndarray:
        return self.grid.node_position(self.node_index)

    def full_id(self, index: np.ndarray) -> np.ndarray:
        _, ny1, nz1 = self.grid.node_shape
        index = np.asarray(index)
        return (index[..., 0] * ny1 + index[..., 1]) * nz1 + index[..., 2]

    def compact(self, full_ids: np.ndarray) -> np.ndarray:
        """Compact numbers of full-grid node ids; -1 for ids that are not part of the mesh."""
        full_ids = np.asarray(full_ids, dtype=np.int64)
        if self.n_nodes == 0 or full_ids.size == 0:
            return np.full(full_ids.shape, -1, dtype=np.int64)
        pos = np.clip(np.searchsorted(self.node_ids, full_ids), 0, self.n_nodes - 1)
        return np.where(self.node_ids[pos] == full_ids, pos, -1)

    def solid_nodes(self) -> np.ndarray:
        """Compact numbers of the nodes of the cells that are at least half solid (all nodes without cut cells)."""
        if self.scale is None:
            return np.arange(self.n_nodes)
        return np.flatnonzero(np.bincount(self.connectivity[self.scale >= 0.5].ravel(), minlength=self.n_nodes) > 0)

    def boundary_nodes(self) -> np.ndarray:
        """Compact numbers of the nodes with fewer than 8 solid cells around them."""
        count = np.bincount(self.connectivity.ravel(), minlength=self.n_nodes)
        return np.flatnonzero(count < 8)


def build_mesh(grid: VoxelGrid) -> Mesh:
    cells = np.argwhere(grid.active).astype(np.int64)
    if len(cells) == 0:
        raise SolverError("網格裡沒有實體單元（零件可能太薄或網格太粗），請改用較細的網格密度")
    _, ny1, nz1 = grid.node_shape
    corners = cells[:, None, :] + CORNER_OFFSETS[None, :, :]  # (n_el, 8, 3)
    full = (corners[..., 0] * ny1 + corners[..., 1]) * nz1 + corners[..., 2]
    node_ids, inverse = np.unique(full.ravel(), return_inverse=True)
    connectivity = inverse.reshape(-1, 8).astype(np.int64)
    index = np.empty((len(node_ids), 3), dtype=np.int64)
    index[:, 2] = node_ids % nz1
    index[:, 1] = (node_ids // nz1) % ny1
    index[:, 0] = node_ids // (nz1 * ny1)
    scale = None
    if grid.fraction is not None:
        scale = grid.fraction[tuple(cells.T)].astype(float)
        if scale.min() > 1.0 - 1e-6:
            scale = None
    return Mesh(grid, cells, connectivity, node_ids, index, scale)


def components(mesh: Mesh) -> np.ndarray:
    """Label of the connected piece (elements sharing nodes) of every node, by min-label hooking."""
    n = mesh.n_nodes
    a = np.repeat(mesh.connectivity[:, :1], 7, axis=1).ravel()
    b = mesh.connectivity[:, 1:].ravel()
    parent = np.arange(n)
    for _ in range(200):
        pa, pb = parent[a], parent[b]
        low = np.minimum(pa, pb)
        np.minimum.at(parent, pa, low)
        np.minimum.at(parent, pb, low)
        while True:
            jumped = parent[parent]
            if np.array_equal(jumped, parent):
                break
            parent = jumped
        if np.array_equal(parent[a], parent[b]):
            break
    return parent


class SolveInfo:
    """What the solver did."""

    def __init__(self) -> None:
        self.iterations = 0
        self.relative_residual = 1.0
        self.converged = False
        self.seconds = 0.0
        self.dropped_elements = 0


def element_dofs(mesh: Mesh) -> np.ndarray:
    """(n_el, 24) global dof numbers of every element."""
    return (3 * mesh.connectivity[:, :, None] + np.arange(3)[None, None, :]).reshape(-1, 24)


def _apply(
    stiffness: np.ndarray, edofs: np.ndarray, x: np.ndarray, size: int, chunk: int = 200000, scale: np.ndarray | None = None
) -> np.ndarray:
    """``K x`` element by element; ``scale`` is the optional per-element stiffness factor."""
    out = np.zeros(size)
    for s in range(0, len(edofs), chunk):
        e = edofs[s : s + chunk]
        fe = x[e] @ stiffness
        if scale is not None:
            fe *= scale[s : s + chunk, None]
        out += np.bincount(e.ravel(), weights=fe.ravel(), minlength=size)
    return out


def diagonal_blocks(mesh: Mesh, stiffness: np.ndarray, scale: np.ndarray | None = None) -> np.ndarray:
    """(n_nodes, 3, 3) diagonal blocks of the global stiffness matrix."""
    blocks = np.zeros((mesh.n_nodes, 3, 3))
    for corner in range(8):
        block = stiffness[3 * corner : 3 * corner + 3, 3 * corner : 3 * corner + 3]
        count = np.bincount(mesh.connectivity[:, corner], weights=scale, minlength=mesh.n_nodes)
        blocks += count[:, None, None] * block[None, :, :]
    return blocks


def pcg_solve(
    mesh: Mesh,
    matrices: ElementMatrices,
    force: np.ndarray,
    fixed_nodes: np.ndarray,
    *,
    tolerance: float = 1e-6,
    max_iterations: int = 8000,
    progress: Progress | None = None,
    cancelled: Callable[[], bool] | None = None,
    info: SolveInfo | None = None,
    preconditioner: str = "multigrid",
) -> np.ndarray:
    """Displacements (n_nodes, 3) of ``K u = force`` with the ``fixed_nodes`` held at zero.

    ``preconditioner`` is "multigrid" (a V-cycle on the coarsened voxel grids) or "jacobi" (3x3 node blocks)."""
    info = info or SolveInfo()
    n = mesh.n_nodes
    size = 3 * n
    edofs = element_dofs(mesh)
    free = np.ones(size, dtype=bool)
    for k in range(3):
        free[3 * fixed_nodes + k] = False
    b = force.reshape(-1) * free
    b_norm = float(np.linalg.norm(b))
    if b_norm < 1e-300:
        info.converged, info.relative_residual = True, 0.0
        return np.zeros((n, 3))
    start = time.perf_counter()
    if preconditioner == "multigrid":
        from shincad.simulation.multigrid import Multigrid

        precondition = Multigrid(mesh, matrices.stiffness, fixed_nodes).apply
    else:
        blocks = diagonal_blocks(mesh, matrices.stiffness, mesh.scale)
        blocks[fixed_nodes] = np.eye(3)
        inverse = np.linalg.inv(blocks)

        def precondition(r: np.ndarray) -> np.ndarray:
            return np.einsum("nij,nj->ni", inverse, r.reshape(n, 3)).reshape(-1) * free

    x = np.zeros(size)
    r = b.copy()
    z = precondition(r)
    p = z.copy()
    rz = float(r @ z)
    shown, last_report = 0.0, 0.0
    log_tolerance = math.log(tolerance)
    for iteration in range(1, max_iterations + 1):
        if cancelled is not None and cancelled():
            raise Cancelled()
        ap = _apply(matrices.stiffness, edofs, p, size, scale=mesh.scale) * free
        denominator = float(p @ ap)
        if denominator <= 0.0:
            raise SolverError("剛性矩陣不是正定（零件可能有未被夾具固定的剛體運動）")
        alpha = rz / denominator
        x += alpha * p
        r -= alpha * ap
        residual = float(np.linalg.norm(r)) / b_norm
        info.iterations, info.relative_residual = iteration, residual
        now = time.perf_counter()
        if progress is not None and (iteration == 1 or now - last_report >= 0.2):
            last_report = now
            done = math.log(max(residual, 1e-300)) / log_tolerance
            shown = max(shown, min(max(done, 0.0), 0.99))
            progress(shown, f"求解中… 第 {iteration} 次迭代（殘差 {residual:.1e}）")
        if residual < tolerance:
            info.converged = True
            break
        if cancelled is not None and cancelled():
            raise Cancelled()
        z = precondition(r)
        rz_new = float(r @ z)
        p = z + (rz_new / rz) * p
        rz = rz_new
    info.seconds = time.perf_counter() - start
    return x.reshape(n, 3)


def nodal_stress(mesh: Mesh, matrices: ElementMatrices, displacement: np.ndarray, chunk: int = 50000) -> np.ndarray:
    """Stress (n_nodes, 6) averaged over the elements around each node (extrapolated from the Gauss points)."""
    n = mesh.n_nodes
    total = np.zeros((n, 6))
    for s in range(0, mesh.n_elements, chunk):
        conn = mesh.connectivity[s : s + chunk]
        u_e = displacement[conn].reshape(len(conn), 24)
        gauss = np.einsum("gsj,ej->egs", matrices.recovery, u_e)  # (e, 8 gauss, 6)
        nodes = np.einsum("ag,egs->eas", matrices.extrapolation, gauss)  # (e, 8 nodes, 6)
        weight = None if mesh.scale is None else np.repeat(mesh.scale[s : s + chunk], 8)
        for k in range(6):
            values = nodes[:, :, k].ravel()
            total[:, k] += np.bincount(conn.ravel(), weights=values if weight is None else values * weight, minlength=n)
    # a cut cell counts in proportion to its solid share, so a sliver does not dominate the average at its nodes
    count = np.bincount(mesh.connectivity.ravel(), weights=None if mesh.scale is None else np.repeat(mesh.scale, 8), minlength=n)[:, None]
    return total / np.maximum(count, 1e-12)


def von_mises(stress: np.ndarray) -> np.ndarray:
    sx, sy, sz, txy, tyz, tzx = (stress[..., i] for i in range(6))
    return np.sqrt(np.maximum(0.5 * ((sx - sy) ** 2 + (sy - sz) ** 2 + (sz - sx) ** 2) + 3.0 * (txy**2 + tyz**2 + tzx**2), 0.0))


def solve_static(
    mesh: Mesh,
    modulus: float,
    poisson: float,
    force: np.ndarray,
    fixed_nodes: np.ndarray,
    **options,  # noqa: ANN003
) -> tuple[np.ndarray, ElementMatrices, SolveInfo]:
    matrices = element_matrices(mesh.grid.h, modulus, poisson)
    info = SolveInfo()
    displacement = pcg_solve(mesh, matrices, force, fixed_nodes, info=info, **options)
    return displacement, matrices, info
