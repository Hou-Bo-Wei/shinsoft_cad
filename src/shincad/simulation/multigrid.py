"""Geometric multigrid on the voxel mesh: a symmetric V-cycle used as the preconditioner of the conjugate gradient solver.

Every level is the voxel grid coarsened by two (a coarse cell is solid when any of its eight children is; its stiffness
factor is the solid volume it holds). The coarse operators are the same hexahedral element on the bigger cubes (the
element stiffness grows linearly with the edge), applied element by element like the fine one. The smoother is damped
block-Jacobi, the transfer operators are trilinear, and the coarsest level (a few hundred nodes) is inverted densely.
"""

from __future__ import annotations

import numpy as np

from shincad.simulation import fem
from shincad.simulation.fem import Mesh
from shincad.simulation.voxel import VoxelGrid

__all__ = ["Multigrid", "coarsen_grid"]

#: Corner offsets of the eight trilinear parents of a fine node (per axis: lower / upper coarse node).
_PARENT_OFFSETS = np.array([(a, b, c) for a in (0, 1) for b in (0, 1) for c in (0, 1)], dtype=np.int64)


def coarsen_grid(grid: VoxelGrid) -> VoxelGrid:
    """The grid with cells of twice the edge: solid where any child is, with the solid share as the fraction."""
    nx, ny, nz = grid.shape
    share = np.where(grid.active, 1.0 if grid.fraction is None else grid.fraction, 0.0).astype(np.float32)
    share = np.pad(share, ((0, nx % 2), (0, ny % 2), (0, nz % 2)))
    mx, my, mz = share.shape
    coarse = share.reshape(mx // 2, 2, my // 2, 2, mz // 2, 2).mean(axis=(1, 3, 5))
    active = coarse > 0
    return VoxelGrid(grid.origin, 2.0 * grid.h, active, coarse.astype(np.float32))


def _transfer_matrices() -> np.ndarray:
    """(8, 24, 24): maps the 24 dofs of a coarse element to those of its child at position p (trilinear interpolation)."""
    corners = fem.CORNER_OFFSETS.astype(float)  # (8, 3) corner of an element in {0, 1}^3
    out = np.zeros((8, 24, 24))
    for p, (a, b, c) in enumerate(_PARENT_OFFSETS):
        child = (np.array([a, b, c]) + corners) / 2.0  # child corner positions inside the parent, {0, 1/2, 1}^3
        weights = np.prod(np.where(corners[None, :, :] == 1, child[:, None, :], 1.0 - child[:, None, :]), axis=2)  # (8 child, 8 parent)
        out[p] = np.kron(weights, np.eye(3))
    return out


_TRANSFER = _transfer_matrices()


class _Level:
    """One grid of the hierarchy: its mesh, element matrices (shared + per-element scale, or one per element), smoother."""

    def __init__(self, mesh: Mesh, fixed: np.ndarray, *, shared: np.ndarray | None = None, per_element: np.ndarray | None = None) -> None:
        self.mesh = mesh
        self.shared = shared
        self.per_element = per_element
        self.scale = mesh.scale
        self.n = mesh.n_nodes
        self.edofs = fem.element_dofs(mesh)
        self.free = np.ones(3 * self.n, dtype=bool)
        for k in range(3):
            self.free[3 * fixed + k] = False
        if per_element is None:
            blocks = fem.diagonal_blocks(mesh, shared, self.scale)  # type: ignore[arg-type]
        else:
            blocks = np.zeros((self.n, 3, 3))
            for corner in range(8):
                sub = per_element[:, 3 * corner : 3 * corner + 3, 3 * corner : 3 * corner + 3]
                for i in range(3):
                    for j in range(3):
                        blocks[:, i, j] += np.bincount(mesh.connectivity[:, corner], weights=sub[:, i, j], minlength=self.n)
        blocks[fixed] = np.eye(3)
        # a node touched only by vanishing cut cells must still have an invertible block
        blocks += 1e-12 * np.trace(blocks, axis1=1, axis2=2)[:, None, None] * np.eye(3)
        self.inverse = np.linalg.inv(blocks)
        self.parent_nodes: np.ndarray | None = None  # (n, 8) coarse node of the 8 parents
        self.parent_weights: np.ndarray | None = None  # (n, 8)
        self.dense_inverse: np.ndarray | None = None
        self.omega = 0.5

    def element_matrices(self) -> np.ndarray:
        """(n_el, 24, 24) matrices of all elements."""
        if self.per_element is not None:
            return self.per_element
        scale = np.ones(self.mesh.n_elements) if self.scale is None else self.scale
        return scale[:, None, None] * self.shared[None, :, :]  # type: ignore[index]

    def matvec(self, x: np.ndarray, chunk: int = 100000) -> np.ndarray:
        size = 3 * self.n
        if self.per_element is None:
            return fem._apply(self.shared, self.edofs, x, size, scale=self.scale) * self.free  # type: ignore[arg-type]
        out = np.zeros(size)
        for s in range(0, len(self.edofs), chunk):
            e = self.edofs[s : s + chunk]
            fe = np.matmul(self.per_element[s : s + chunk], x[e][:, :, None])[:, :, 0]
            out += np.bincount(e.ravel(), weights=fe.ravel(), minlength=size)
        return out * self.free

    def jacobi(self, r: np.ndarray) -> np.ndarray:
        return np.einsum("nij,nj->ni", self.inverse, r.reshape(self.n, 3)).reshape(-1) * self.free

    def damping(self, fraction: float, iterations: int = 12) -> float:
        """Jacobi weight ``fraction / lambda_max(D^-1 K)``, the largest eigenvalue found by power iteration."""
        v = np.random.default_rng(7).standard_normal(3 * self.n) * self.free
        value = 1.0
        for _ in range(iterations):
            w = self.jacobi(self.matvec(v))
            value = float(np.linalg.norm(w) / max(np.linalg.norm(v), 1e-300))
            v = w / max(np.linalg.norm(w), 1e-300)
        return fraction / (1.05 * value)


def _children(fine: Mesh, coarse: Mesh) -> np.ndarray:
    """(n_coarse_el, 8) compact fine element of the eight children of every coarse element (-1 where the child is empty)."""
    nx, ny, nz = fine.grid.shape
    lookup = np.full((nx + nx % 2, ny + ny % 2, nz + nz % 2), -1, dtype=np.int64)
    lookup[tuple(fine.cells.T)] = np.arange(fine.n_elements)
    out = np.empty((coarse.n_elements, 8), dtype=np.int64)
    for p, offset in enumerate(_PARENT_OFFSETS):
        cells = 2 * coarse.cells + offset
        out[:, p] = lookup[cells[:, 0], cells[:, 1], cells[:, 2]]
    return out


def _galerkin(fine: _Level, coarse_mesh: Mesh) -> np.ndarray:
    """Element matrices (n_coarse_el, 24, 24) of the coarse operator ``P^T K P`` (P = trilinear interpolation)."""
    children = _children(fine.mesh, coarse_mesh)
    out = np.zeros((coarse_mesh.n_elements, 24, 24))
    if fine.per_element is None:
        shared_parts = np.einsum("pji,jk,pkl->pil", _TRANSFER, fine.shared, _TRANSFER).reshape(8, 576)  # type: ignore[arg-type]
        scale = np.ones(fine.mesh.n_elements) if fine.scale is None else fine.scale
        share = np.where(children >= 0, scale[np.maximum(children, 0)], 0.0)  # (n, 8)
        return (share @ shared_parts).reshape(-1, 24, 24)
    for p in range(8):
        sel = np.flatnonzero(children[:, p] >= 0)
        for s in range(0, len(sel), 20000):
            part = sel[s : s + 20000]
            ke = fine.per_element[children[part, p]]
            out[part] += np.matmul(np.matmul(_TRANSFER[p].T[None], ke), _TRANSFER[p][None])
    return out


class Multigrid:
    """V-cycle preconditioner ``z = M^-1 r`` of the stiffness matrix of ``mesh`` (symmetric positive definite).

    The coarse operators are Galerkin products ``P^T K P`` of the trilinear interpolation, assembled element by element
    (every coarse cell holds eight fine cells, so its matrix is a sum of eight transformed fine matrices)."""

    def __init__(
        self,
        mesh: Mesh,
        stiffness: np.ndarray,
        fixed_nodes: np.ndarray,
        *,
        sweeps: int = 1,
        omega: float = 1.2,
        coarsest_nodes: int = 600,
        max_levels: int = 8,
    ) -> None:
        self.sweeps = sweeps
        self.omega = omega
        self.levels: list[_Level] = [_Level(mesh, np.asarray(fixed_nodes, dtype=np.int64), shared=stiffness)]
        grid = mesh.grid
        while self.levels[-1].n > coarsest_nodes and len(self.levels) < max_levels:
            fine = self.levels[-1]
            if max(grid.shape) <= 1:
                break
            grid = coarsen_grid(grid)
            coarse_mesh = fem.build_mesh(grid)
            matrices = _galerkin(fine, coarse_mesh)
            coarse = _Level(coarse_mesh, self._coarse_fixed(fine, coarse_mesh), per_element=matrices)
            self._link(fine, coarse)
            self.levels.append(coarse)
        for level in self.levels[:-1]:
            level.omega = level.damping(self.omega)
        self._invert_coarsest()

    @staticmethod
    def _coarse_fixed(fine: _Level, coarse_mesh: Mesh) -> np.ndarray:
        fixed_fine = np.flatnonzero(~fine.free.reshape(-1, 3).any(axis=1))
        index = (fine.mesh.node_index[fixed_fine] + 1) // 2  # the coarse node a fixed node is nearest to
        compact = coarse_mesh.compact(coarse_mesh.full_id(index))
        return np.unique(compact[compact >= 0])

    @staticmethod
    def _link(fine: _Level, coarse: _Level) -> None:
        """Trilinear interpolation weights of every fine node from the corners of its coarse cell."""
        index = fine.mesh.node_index  # (n, 3)
        odd = index % 2 == 1
        lower = index // 2
        parents = np.empty((len(index), 8), dtype=np.int64)
        weights = np.empty((len(index), 8))
        for n, offset in enumerate(_PARENT_OFFSETS):
            # an even node coincides with a coarse node (offset 0 only); an odd one sits half way between two
            coord = lower + offset
            axis_weight = np.where(odd, 0.5, np.where(offset == 0, 1.0, 0.0))
            weights[:, n] = np.prod(axis_weight, axis=1)
            parents[:, n] = coarse.mesh.compact(coarse.mesh.full_id(coord))
        missing = parents < 0
        weights = np.where(missing, 0.0, weights)
        parents = np.where(missing, 0, parents)
        total = weights.sum(axis=1)
        weights = weights / np.where(total > 0, total, 1.0)[:, None]
        fine.parent_nodes, fine.parent_weights = parents, weights

    def _invert_coarsest(self) -> None:
        last = self.levels[-1]
        size = 3 * last.n
        rows = last.edofs[:, :, None] * size + last.edofs[:, None, :]
        values = last.element_matrices()
        dense = np.bincount(rows.ravel(), weights=values.ravel(), minlength=size * size).reshape(size, size)
        fixed = ~last.free
        dense[fixed, :] = 0.0
        dense[:, fixed] = 0.0
        dense[fixed, fixed] = 1.0
        diag = np.diag(dense)
        dense += np.diag(1e-10 * diag.max() * np.ones(size))  # keeps pieces without any support from being singular
        last.dense_inverse = np.linalg.inv(dense)

    # -- transfer ----------------------------------------------------------------------------------------

    @staticmethod
    def _prolong(fine: _Level, coarse_values: np.ndarray) -> np.ndarray:
        assert fine.parent_nodes is not None and fine.parent_weights is not None
        values = coarse_values.reshape(-1, 3)[fine.parent_nodes]  # (n, 8, 3)
        return np.einsum("nk,nkc->nc", fine.parent_weights, values).reshape(-1)

    @staticmethod
    def _restrict(fine: _Level, coarse: _Level, residual: np.ndarray) -> np.ndarray:
        assert fine.parent_nodes is not None and fine.parent_weights is not None
        r = residual.reshape(-1, 3)
        out = np.empty((coarse.n, 3))
        nodes = fine.parent_nodes.ravel()
        for k in range(3):
            out[:, k] = np.bincount(nodes, weights=(fine.parent_weights * r[:, k : k + 1]).ravel(), minlength=coarse.n)
        return out.reshape(-1) * coarse.free

    # -- the cycle ---------------------------------------------------------------------------------------

    def apply(self, r: np.ndarray) -> np.ndarray:
        return self._cycle(0, r)

    def _cycle(self, depth: int, b: np.ndarray) -> np.ndarray:
        level = self.levels[depth]
        if depth == len(self.levels) - 1:
            assert level.dense_inverse is not None
            return (level.dense_inverse @ b) * level.free
        x = level.omega * level.jacobi(b)
        for _ in range(self.sweeps - 1):
            x += level.omega * level.jacobi(b - level.matvec(x))
        coarse = self.levels[depth + 1]
        residual = b - level.matvec(x)
        x += self._prolong(level, self._cycle(depth + 1, self._restrict(level, coarse, residual))) * level.free
        for _ in range(self.sweeps):
            x += level.omega * level.jacobi(b - level.matvec(x))
        return x
