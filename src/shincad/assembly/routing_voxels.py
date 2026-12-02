"""A part's solid as a few axis-aligned world boxes (for route obstacle avoidance).

The surface of the shape is tessellated once (cached per shape, in the part's own coordinates) and sampled
densely. For a pose the samples are moved to world coordinates, nudged a hair to the material side of the
surface (using the triangle normals) and dropped into a grid: the cells they land in hold material. Every
cell that cannot be reached from the outside without crossing such a cell is material too, unless it is next
to a void-side sample (a closed hollow stays free). The grid lines are the distinct vertex coordinates when a
part has few of them (a plate, an L or U bracket then decomposes exactly) and a uniform grid otherwise
(rotated or curved parts). The material cells are merged into as few boxes as possible; when there are still
too many the grid is coarsened, ending with the plain bounding box.

Pure numpy apart from the one-time tessellation (CadQuery). No Qt / VTK.
"""

from __future__ import annotations

import math

import numpy as np

__all__ = ["BoxList", "world_boxes", "clear_caches"]

BoxList = list[tuple[np.ndarray, np.ndarray]]

#: Most boxes one part may be reduced to before the grid is made coarser.
MAX_BOXES = 24
#: Uniform grid resolutions tried (cells along the longest side) when the vertex grid is not usable.
UNIFORM_CELLS = (16, 10, 6, 4, 2)
#: Largest number of distinct vertex coordinates per axis for which the vertex grid is used.
MAX_VERTEX_LINES = 14
_MAX_SAMPLES_PER_EDGE = 64
_SHRINK = 2e-3

# id(shape) -> (shape, sample points, sample normals, bbox diagonal)   (all in the part's coordinates)
_SURFACE: dict[int, tuple[object, np.ndarray, np.ndarray, np.ndarray, float, float]] = {}
_BOXES: dict[tuple, BoxList] = {}
_CACHE_LIMIT = 256


def clear_caches() -> None:
    _SURFACE.clear()
    _BOXES.clear()


# ---------------------------------------------------------------------------
# surface samples


def _surface(shape: object) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float]:
    """(sample points, their outward normals, mesh vertices, bbox diagonal, volume) of ``shape``, in its own coordinates."""
    cached = _SURFACE.get(id(shape))
    if cached is not None and cached[0] is shape:
        return cached[1], cached[2], cached[3], cached[4], cached[5]
    box = shape.BoundingBox()  # type: ignore[attr-defined]
    diagonal = float(box.DiagonalLength)
    step = max(diagonal / 64.0, 1e-3)
    verts, tris = shape.tessellate(max(diagonal / 300.0, 1e-3), 0.4)  # type: ignore[attr-defined]
    if not tris:
        points = np.zeros((0, 3))
        normals = np.zeros((0, 3))
        mesh = np.zeros((0, 3))
    else:
        mesh = np.array([[v.x, v.y, v.z] for v in verts], dtype=float)
        tri = np.array(tris, dtype=int)
        points, normals = _sample_triangles(mesh, tri, step)
    if len(_SURFACE) > _CACHE_LIMIT:
        _SURFACE.pop(next(iter(_SURFACE)))
    try:
        volume = abs(float(shape.Volume()))  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        volume = 0.0
    _SURFACE[id(shape)] = (shape, points, normals, mesh, diagonal, volume)
    return points, normals, mesh, diagonal, volume


def _sample_triangles(mesh: np.ndarray, tri: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray]:
    a, b, c = mesh[tri[:, 0]], mesh[tri[:, 1]], mesh[tri[:, 2]]
    cross = np.cross(b - a, c - a)
    area2 = np.linalg.norm(cross, axis=1)
    keep = area2 > 1e-14
    a, b, c, cross, area2 = a[keep], b[keep], c[keep], cross[keep], area2[keep]
    normals_tri = cross / area2[:, None]
    longest = np.maximum.reduce([np.linalg.norm(b - a, axis=1), np.linalg.norm(c - b, axis=1), np.linalg.norm(a - c, axis=1)])
    divisions = np.clip(np.ceil(longest / step).astype(int), 1, _MAX_SAMPLES_PER_EDGE)
    points: list[np.ndarray] = []
    normals: list[np.ndarray] = []
    for k in np.unique(divisions):
        sel = divisions == k
        lattice = np.array(
            [(i / k, j / k) for i in range(k + 1) for j in range(k + 1 - i)], dtype=float
        )
        w1, w2 = lattice[:, 0], lattice[:, 1]
        w0 = 1.0 - w1 - w2
        # a hair toward the centroid, so samples on a face boundary fall into the cell on the face's side
        # of a grid line instead of flickering across it with the float noise
        w0, w1, w2 = (1.0 - _SHRINK) * w0 + _SHRINK / 3.0, (1.0 - _SHRINK) * w1 + _SHRINK / 3.0, (1.0 - _SHRINK) * w2 + _SHRINK / 3.0
        pts = (
            a[sel][:, None, :] * w0[None, :, None]
            + b[sel][:, None, :] * w1[None, :, None]
            + c[sel][:, None, :] * w2[None, :, None]
        )
        points.append(pts.reshape(-1, 3))
        normals.append(np.repeat(normals_tri[sel][:, None, :], len(lattice), axis=1).reshape(-1, 3))
    if not points:
        return np.zeros((0, 3)), np.zeros((0, 3))
    return np.concatenate(points), np.concatenate(normals)


# ---------------------------------------------------------------------------
# grid


def _lines_from_vertices(values: np.ndarray, lo: float, hi: float, tol: float) -> np.ndarray | None:
    """Distinct vertex coordinates (merged within ``tol``) as grid lines, or ``None`` when there are too many."""
    ordered = np.sort(np.concatenate([[lo, hi], values]))
    lines = [float(ordered[0])]
    for v in ordered[1:]:
        if v - lines[-1] > tol:
            lines.append(float(v))
    if len(lines) > MAX_VERTEX_LINES + 1:
        return None
    lines[-1] = max(lines[-1], hi)
    return np.array(lines)


def _grid_boxes(
    lines: list[np.ndarray], material: np.ndarray, void: np.ndarray
) -> BoxList:
    """Boxes of the material cells (including the ones enclosed by material, unless next to a void sample)."""
    return _merge(lines, ~_outside(material, void), material.shape)


def _outside(material: np.ndarray, void: np.ndarray) -> np.ndarray:
    """Cells reachable from the outside (or from a void-side sample) without crossing material cells."""
    padded_mat = np.pad(material, 1, constant_values=False)
    seeds = np.pad(void & ~material, 1, constant_values=False)
    seeds[0, :, :] = seeds[-1, :, :] = True
    seeds[:, 0, :] = seeds[:, -1, :] = True
    seeds[:, :, 0] = seeds[:, :, -1] = True
    reach = seeds & ~padded_mat
    open_cells = ~padded_mat
    while True:
        grown = reach.copy()
        grown[1:, :, :] |= reach[:-1, :, :]
        grown[:-1, :, :] |= reach[1:, :, :]
        grown[:, 1:, :] |= reach[:, :-1, :]
        grown[:, :-1, :] |= reach[:, 1:, :]
        grown[:, :, 1:] |= reach[:, :, :-1]
        grown[:, :, :-1] |= reach[:, :, 1:]
        grown &= open_cells
        if np.array_equal(grown, reach):
            break
        reach = grown
    return reach[1:-1, 1:-1, 1:-1]


def _merge(lines: list[np.ndarray], solid: np.ndarray, shape: tuple[int, ...]) -> BoxList:
    """Greedy decomposition of the True cells into boxes (grow along x, then y, then z)."""
    done = np.zeros(shape, dtype=bool)
    boxes: BoxList = []
    nx, ny, nz = shape
    for i in range(nx):
        for j in range(ny):
            for k in range(nz):
                if not solid[i, j, k] or done[i, j, k]:
                    continue
                i2 = i + 1
                while i2 < nx and solid[i2, j, k] and not done[i2, j, k]:
                    i2 += 1
                j2 = j + 1
                while j2 < ny and solid[i:i2, j2, k].all() and not done[i:i2, j2, k].any():
                    j2 += 1
                k2 = k + 1
                while k2 < nz and solid[i:i2, j:j2, k2].all() and not done[i:i2, j:j2, k2].any():
                    k2 += 1
                done[i:i2, j:j2, k:k2] = True
                boxes.append(
                    (
                        np.array([lines[0][i], lines[1][j], lines[2][k]]),
                        np.array([lines[0][i2], lines[1][j2], lines[2][k2]]),
                    )
                )
    return boxes


def _classify(
    lines: list[np.ndarray], world: np.ndarray, normals: np.ndarray, nudge: float
) -> tuple[np.ndarray, np.ndarray]:
    """Cells holding a surface sample nudged into the material / out of it."""
    shape = tuple(len(l) - 1 for l in lines)
    out = []
    for sign in (-1.0, 1.0):
        pts = world + sign * nudge * normals
        idx = [np.clip(np.searchsorted(lines[a], pts[:, a], side="right") - 1, 0, shape[a] - 1) for a in range(3)]
        grid = np.zeros(shape, dtype=bool)
        grid[idx[0], idx[1], idx[2]] = True
        out.append(grid)
    return out[0], out[1]


def _boxes_for(
    world: np.ndarray, normals: np.ndarray, mesh_world: np.ndarray, lo: np.ndarray, hi: np.ndarray,
    diagonal: float, max_boxes: int, solid_volume: float,
) -> BoxList:
    nudge = max(1e-5 * diagonal, 1e-7)
    tol = 4.0 * nudge
    extent = hi - lo
    candidates: list[list[np.ndarray]] = []
    vertex_lines = [_lines_from_vertices(mesh_world[:, a], float(lo[a]), float(hi[a]), tol) for a in range(3)]
    if all(v is not None for v in vertex_lines):
        candidates.append([v for v in vertex_lines if v is not None])
    longest = float(extent.max())
    for cells in UNIFORM_CELLS:
        cell = longest / cells
        lines = []
        for a in range(3):
            n = max(1, int(math.ceil(extent[a] / cell - 1e-9))) if extent[a] > 4 * tol else 1
            lines.append(np.minimum(lo[a] + cell * np.arange(n + 1), hi[a]))
            lines[-1][-1] = hi[a]
        candidates.append(lines)
    best: BoxList = [(lo.copy(), hi.copy())]
    best_volume = float(np.prod(extent))
    for lines in candidates:
        material, void = _classify(lines, world, normals, nudge)
        boxes = _grid_boxes(lines, material, void)
        if not boxes or len(boxes) > max_boxes:
            continue
        total = sum(float(np.prod(h - l)) for l, h in boxes)
        if total < best_volume - 1e-9:
            best, best_volume = boxes, total
        if solid_volume > 0 and best_volume <= 1.03 * solid_volume:
            break  # as tight as boxes can be (prismatic parts)
    return best


# ---------------------------------------------------------------------------
# entry point


def world_boxes(shape: object, pose: np.ndarray, max_boxes: int = MAX_BOXES) -> BoxList:
    """Axis-aligned boxes (lo, hi) in world coordinates that together cover the solid of ``shape`` placed at ``pose``.

    Cached per (shape, pose). A shape without a surface gives an empty list."""
    key = (id(shape), pose[:3].round(7).tobytes(), max_boxes)
    cached = _BOXES.get(key)
    if cached is not None and _SURFACE.get(id(shape), (None,))[0] is shape:
        return cached
    points, normals, mesh, diagonal, solid_volume = _surface(shape)
    if len(points) == 0:
        return []
    rot, shift = pose[:3, :3], pose[:3, 3]
    world = points @ rot.T + shift
    mesh_world = mesh @ rot.T + shift
    lo, hi = mesh_world.min(axis=0), mesh_world.max(axis=0)  # the exact outline (the samples sit a hair inside)
    boxes = _boxes_for(world, normals @ rot.T, mesh_world, lo, hi, diagonal, max_boxes, solid_volume)
    if len(_BOXES) > _CACHE_LIMIT:
        _BOXES.pop(next(iter(_BOXES)))
    _BOXES[key] = boxes
    return boxes
