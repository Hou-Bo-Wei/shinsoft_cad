"""Voxel (structured hexahedral) mesh of a solid, from its tessellation by ray parity.

The grid starts at the bounding box minimum with cubic cells of edge ``h``. A cell is solid when its centre is inside:
a ray along +Z through every column centre is intersected with all triangles (vectorised), and the intersections
toggle the inside state of the cells above them. The rays are jittered by a thousandth of a cell so they never run
exactly along a triangle edge.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

__all__ = ["MAX_CELLS", "MESH_TARGETS", "VoxelGrid", "build_grid", "choose_cell_size", "voxelize"]

#: Mesh density key -> (label, target number of solid elements).
MESH_TARGETS = {"coarse": ("粗", 6000), "medium": ("中", 30000), "fine": ("細", 120000)}
#: Upper bound of grid cells (solid or not) so a sparse part cannot exhaust the memory.
MAX_CELLS = 6_000_000
_JITTER = (0.000318, 0.000414, 0.00071)  # fractions of a cell (x, y of the ray; z of the hit)
_CHUNK = 1_500_000


@dataclass
class VoxelGrid:
    """The grid: ``active[i, j, k]`` is True for a solid cell; node (i, j, k) sits at ``origin + h * (i, j, k)``."""

    origin: np.ndarray
    h: float
    active: np.ndarray

    @property
    def shape(self) -> tuple[int, int, int]:
        return self.active.shape  # type: ignore[return-value]

    @property
    def node_shape(self) -> tuple[int, int, int]:
        nx, ny, nz = self.shape
        return nx + 1, ny + 1, nz + 1

    @property
    def element_count(self) -> int:
        return int(self.active.sum())

    def node_position(self, index: np.ndarray) -> np.ndarray:
        """Coordinates of nodes given as (..., 3) integer indices."""
        return self.origin + self.h * np.asarray(index, dtype=float)


def choose_cell_size(volume: float, target_elements: int, extent: np.ndarray) -> float:
    """Cell edge giving about ``target_elements`` solid cells, never so small that the grid exceeds ``MAX_CELLS``."""
    h = (max(volume, 1e-12) / max(target_elements, 1)) ** (1.0 / 3.0)
    box = float(np.prod(np.maximum(extent, 1e-9)))
    h_min = (box / MAX_CELLS) ** (1.0 / 3.0)
    h = max(h, h_min)
    # A bar or plate gets its thin direction right: the bending stiffness goes with the cube of the thickness, and a
    # staircase that is up to one cell too thick or thin there is the largest error a coarse mesh makes.
    thin = float(np.min(extent))
    if thin > 0:
        cells = max(round(thin / h), 1)
        snapped = thin / cells
        if cells >= 3 and abs(snapped - h) <= 0.15 * h and snapped >= h_min:
            h = snapped
    return h


def voxelize(vertices: np.ndarray, triangles: np.ndarray, origin: np.ndarray, h: float, shape: tuple[int, int, int]) -> np.ndarray:
    """Boolean (nx, ny, nz) array: cell centres inside the closed triangle surface."""
    nx, ny, nz = shape
    tri = (vertices[triangles] - origin) / h  # (M, 3, 3) in cell units
    jx, jy, jz = _JITTER
    px, py, pz = tri[:, :, 0], tri[:, :, 1], tri[:, :, 2]
    d1x, d1y = px[:, 1] - px[:, 0], py[:, 1] - py[:, 0]
    d2x, d2y = px[:, 2] - px[:, 0], py[:, 2] - py[:, 0]
    det = d1x * d2y - d2x * d1y
    keep = np.abs(det) > 1e-12
    ix0 = np.clip(np.ceil(px.min(axis=1) - 0.5 - jx), 0, None).astype(np.int64)
    ix1 = np.minimum(np.floor(px.max(axis=1) - 0.5 - jx), nx - 1).astype(np.int64)
    iy0 = np.clip(np.ceil(py.min(axis=1) - 0.5 - jy), 0, None).astype(np.int64)
    iy1 = np.minimum(np.floor(py.max(axis=1) - 0.5 - jy), ny - 1).astype(np.int64)
    cx = ix1 - ix0 + 1
    cy = iy1 - iy0 + 1
    keep &= (cx > 0) & (cy > 0)
    ids = np.flatnonzero(keep)
    hits: list[np.ndarray] = []
    sizes = (cx[ids] * cy[ids]).astype(np.int64)
    start = 0
    while start < len(ids):
        # a chunk of triangles whose columns together stay below _CHUNK
        cumulative = np.cumsum(sizes[start:])
        stop = start + max(1, int(np.searchsorted(cumulative, _CHUNK, side="right")))
        chunk = ids[start:stop]
        n = sizes[start:stop]
        tri_index = np.repeat(chunk, n)
        offset = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)
        width = cx[tri_index]
        ix = ix0[tri_index] + offset % width
        iy = iy0[tri_index] + offset // width
        rx = ix + 0.5 + jx - px[tri_index, 0]
        ry = iy + 0.5 + jy - py[tri_index, 0]
        t_det = det[tri_index]
        u = (rx * d2y[tri_index] - ry * d2x[tri_index]) / t_det
        v = (d1x[tri_index] * ry - d1y[tri_index] * rx) / t_det
        inside = (u >= 0) & (v >= 0) & (u + v <= 1)
        tri_index, ix, iy, u, v = tri_index[inside], ix[inside], iy[inside], u[inside], v[inside]
        z = pz[tri_index, 0] + u * (pz[tri_index, 1] - pz[tri_index, 0]) + v * (pz[tri_index, 2] - pz[tri_index, 0]) + jz
        layer = np.clip(np.ceil(z - 0.5), 0, None).astype(np.int64)
        valid = layer <= nz
        flat = (ix[valid] * ny + iy[valid]) * (nz + 1) + layer[valid]
        hits.append(flat)
        start = stop
    flat_all = np.concatenate(hits) if hits else np.zeros(0, dtype=np.int64)
    counts = np.bincount(flat_all, minlength=nx * ny * (nz + 1)).reshape(nx * ny, nz + 1)
    parity = np.cumsum(counts, axis=1) % 2
    return parity[:, :nz].reshape(nx, ny, nz).astype(bool)


def build_grid(vertices: np.ndarray, triangles: np.ndarray, volume: float, *, target_elements: int, cell_size: float | None = None) -> VoxelGrid:
    """The voxel grid of a closed surface (``volume`` is the solid's volume, used to size the cells)."""
    if len(triangles) == 0:
        raise ValueError("沒有可分析的網格（實體是空的）")
    low, high = vertices.min(axis=0), vertices.max(axis=0)
    extent = high - low
    h = float(cell_size) if cell_size else choose_cell_size(volume, target_elements, extent)
    shape = tuple(int(max(1, np.ceil(e / h - 1e-6))) for e in extent)
    if int(np.prod(shape)) > MAX_CELLS * 1.2:
        raise ValueError(f"網格太大（{shape[0]}×{shape[1]}×{shape[2]} 格），請用較粗的網格密度")
    active = voxelize(vertices, triangles, low, h, shape)  # type: ignore[arg-type]
    return VoxelGrid(low.astype(float), h, active)
