"""Voxel (structured hexahedral) mesh of a solid, from its tessellation by ray parity.

The grid starts at the bounding box minimum with cubic cells of edge ``h``. A cell is solid when its centre is inside:
a ray along +Z through every column centre is intersected with all triangles (vectorised), and the intersections
toggle the inside state of the cells above them. The rays are jittered by a thousandth of a cell so they never run
exactly along a triangle edge.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

__all__ = [
    "MAX_CELLS",
    "MESH_TARGETS",
    "MIN_FRACTION",
    "VoxelGrid",
    "build_grid",
    "choose_cell_size",
    "thin_wall_share",
    "voxel_fractions",
    "voxelize",
]

#: Mesh density key -> (label, target number of solid elements).
MESH_TARGETS = {"coarse": ("粗", 6000), "medium": ("中", 30000), "fine": ("細", 120000)}
#: Upper bound of grid cells (solid or not) so a sparse part cannot exhaust the memory.
MAX_CELLS = 6_000_000
_JITTER = (0.000318, 0.000414, 0.00071)  # fractions of a cell (x, y of the ray; z of the hit)
_CHUNK = 1_500_000
#: A cell holding less than this share of solid is left out of the mesh; the others get a stiffness proportional to their share.
MIN_FRACTION = 0.15
#: Rays per cell edge for the cut-cell fractions (the other direction is integrated exactly); 1 when the grid is large.
_SUBSAMPLE_MAX_CELLS = 2_500_000
#: Upper bound of ray columns times cells along Z (memory of the crossing integration).
_SUBSAMPLE_BUDGET = 6_000_000


@dataclass
class VoxelGrid:
    """The grid: ``active[i, j, k]`` is True for a solid cell; node (i, j, k) sits at ``origin + h * (i, j, k)``."""

    origin: np.ndarray
    h: float
    active: np.ndarray
    #: Optional (nx, ny, nz) solid volume fraction of every cell (cut cells have 0 < fraction < 1); None = all solid cells are full.
    fraction: np.ndarray | None = None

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

    @property
    def solid_volume(self) -> float:
        """Volume of the solid cells, counting cut cells by their fraction (mm^3)."""
        count = float(self.active.sum()) if self.fraction is None else float(self.fraction[self.active].sum())
        return count * self.h**3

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


def _ray_hits(
    vertices: np.ndarray, triangles: np.ndarray, origin: np.ndarray, h: float, shape: tuple[int, int, int], sub: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Intersections of +Z rays with the triangles: (column x, column y, z) for ``sub`` x ``sub`` rays per cell column.

    Positions are in cell units; ray (ix, iy) runs through ``((ix + 0.5) / sub, (iy + 0.5) / sub)`` plus the jitter."""
    nx, ny, nz = shape
    tri = (vertices[triangles] - origin) / h  # (M, 3, 3) in cell units
    jx, jy, jz = _JITTER
    px, py, pz = tri[:, :, 0], tri[:, :, 1], tri[:, :, 2]
    d1x, d1y = px[:, 1] - px[:, 0], py[:, 1] - py[:, 0]
    d2x, d2y = px[:, 2] - px[:, 0], py[:, 2] - py[:, 0]
    det = d1x * d2y - d2x * d1y
    keep = np.abs(det) > 1e-12
    ix0 = np.clip(np.ceil((px.min(axis=1) - jx) * sub - 0.5), 0, None).astype(np.int64)
    ix1 = np.minimum(np.floor((px.max(axis=1) - jx) * sub - 0.5), nx * sub - 1).astype(np.int64)
    iy0 = np.clip(np.ceil((py.min(axis=1) - jy) * sub - 0.5), 0, None).astype(np.int64)
    iy1 = np.minimum(np.floor((py.max(axis=1) - jy) * sub - 0.5), ny * sub - 1).astype(np.int64)
    cx = ix1 - ix0 + 1
    cy = iy1 - iy0 + 1
    keep &= (cx > 0) & (cy > 0)
    ids = np.flatnonzero(keep)
    sizes = (cx[ids] * cy[ids]).astype(np.int64)
    out_x: list[np.ndarray] = []
    out_y: list[np.ndarray] = []
    out_z: list[np.ndarray] = []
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
        rx = (ix + 0.5) / sub + jx - px[tri_index, 0]
        ry = (iy + 0.5) / sub + jy - py[tri_index, 0]
        t_det = det[tri_index]
        u = (rx * d2y[tri_index] - ry * d2x[tri_index]) / t_det
        v = (d1x[tri_index] * ry - d1y[tri_index] * rx) / t_det
        inside = (u >= 0) & (v >= 0) & (u + v <= 1)
        tri_index, ix, iy, u, v = tri_index[inside], ix[inside], iy[inside], u[inside], v[inside]
        z = pz[tri_index, 0] + u * (pz[tri_index, 1] - pz[tri_index, 0]) + v * (pz[tri_index, 2] - pz[tri_index, 0]) + jz
        out_x.append(ix)
        out_y.append(iy)
        out_z.append(z)
        start = stop
    if not out_x:
        empty = np.zeros(0, dtype=np.int64)
        return empty, empty, np.zeros(0)
    return np.concatenate(out_x), np.concatenate(out_y), np.concatenate(out_z)


def voxelize(vertices: np.ndarray, triangles: np.ndarray, origin: np.ndarray, h: float, shape: tuple[int, int, int]) -> np.ndarray:
    """Boolean (nx, ny, nz) array: cell centres inside the closed triangle surface."""
    nx, ny, nz = shape
    ix, iy, z = _ray_hits(vertices, triangles, origin, h, shape, 1)
    layer = np.clip(np.ceil(z - 0.5), 0, None).astype(np.int64)
    valid = layer <= nz
    flat = (ix[valid] * ny + iy[valid]) * (nz + 1) + layer[valid]
    counts = np.bincount(flat, minlength=nx * ny * (nz + 1)).reshape(nx * ny, nz + 1)
    parity = np.cumsum(counts, axis=1) % 2
    return parity[:, :nz].reshape(nx, ny, nz).astype(bool)


def voxel_fractions(
    vertices: np.ndarray, triangles: np.ndarray, origin: np.ndarray, h: float, shape: tuple[int, int, int], subsample: int | None = None
) -> np.ndarray:
    """Float (nx, ny, nz) array: the share of every cell that lies inside the closed triangle surface.

    A ray per sub-column gives its in/out crossings along Z, which are integrated exactly over each cell; the sub-columns
    of a cell (``subsample`` x ``subsample``) are averaged."""
    nx, ny, nz = shape
    cells = int(np.prod(shape))
    s = int(subsample) if subsample else next((k for k in (4, 3, 2) if cells * k * k <= _SUBSAMPLE_BUDGET), 1)
    ix, iy, z = _ray_hits(vertices, triangles, origin, h, shape, s)
    z = z - _JITTER[2]  # exact crossings: the jitter only matters for the parity test
    columns = nx * s * (ny * s)
    if len(z) == 0:
        return np.zeros(shape, dtype=np.float32)
    col = ix * (ny * s) + iy
    order = np.lexsort((z, col))
    col, z = col[order], z[order]
    first = np.r_[True, col[1:] != col[:-1]]
    group_start = np.maximum.accumulate(np.where(first, np.arange(len(col)), 0))
    sign = np.where((np.arange(len(col)) - group_start) % 2 == 0, 1.0, -1.0)
    k0 = np.floor(z).astype(np.int64)
    # a crossing at z adds `sign` to every cell above it and sign * (k0 + 1 - z) to the cell it lies in
    below = np.clip(k0 + 1, 0, nz)
    step = np.bincount(col * (nz + 1) + below, weights=sign, minlength=columns * (nz + 1)).reshape(columns, nz + 1)
    inside = (k0 >= 0) & (k0 < nz)
    part = np.bincount(col[inside] * nz + k0[inside], weights=(sign * (k0 + 1 - z))[inside], minlength=columns * nz).reshape(columns, nz)
    cover = np.cumsum(step, axis=1)[:, :nz] + part
    cover = cover.reshape(nx, s, ny, s, nz).mean(axis=(1, 3))
    cover = np.clip(cover, 0.0, 1.0)
    cover[cover > 1.0 - 1e-4] = 1.0
    return cover.astype(np.float32)


def thin_wall_share(fraction: np.ndarray) -> float:
    """Share (0..1) of the solid volume whose local thickness is below two cells.

    The thickness of a cell is the shortest, over the three axes, of the solid run through it (the sum of the fractions of
    the consecutive non-empty cells along that axis)."""
    total = float(fraction.sum())
    if total <= 0.0:
        return 0.0
    thickness = np.full(fraction.shape, np.inf, dtype=np.float32)
    for axis in range(3):
        moved = np.moveaxis(fraction, axis, -1)
        flat = moved.reshape(-1, moved.shape[-1])
        solid = flat > 0
        starts = solid & ~np.pad(solid[:, :-1], ((0, 0), (1, 0)))
        run = np.cumsum(starts.reshape(-1))
        run_id = np.where(solid.reshape(-1), run, 0)
        sums = np.bincount(run_id, weights=flat.reshape(-1))
        length = sums[run_id].reshape(flat.shape).astype(np.float32)
        thickness = np.minimum(thickness, np.moveaxis(length.reshape(moved.shape), -1, axis))
    thin = (fraction > 0) & (thickness < 2.0 - 1e-4)
    return float(fraction[thin].sum()) / total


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
    if int(np.prod(shape)) <= _SUBSAMPLE_MAX_CELLS:
        fraction = voxel_fractions(vertices, triangles, low, h, shape)  # type: ignore[arg-type]
        active = fraction >= MIN_FRACTION
        fraction = np.where(active, fraction, 0.0).astype(np.float32)
        if active.any() and float(fraction[active].min()) > 1.0 - 1e-3:
            fraction = None  # every cell is full: nothing to weight
        return VoxelGrid(low.astype(float), h, active, fraction)
    active = voxelize(vertices, triangles, low, h, shape)  # type: ignore[arg-type]
    return VoxelGrid(low.astype(float), h, active)
