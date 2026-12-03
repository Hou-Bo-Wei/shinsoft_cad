"""Obstacle-avoiding orthogonal path search for routes (自動佈線: 避開零組件).

Obstacles are the components of the assembly as a few world boxes each (``routing_voxels``: an L or U bracket
is two or three boxes, a hollow part keeps its inside free; the components a route starts, ends or passes
through are left out). A leg between two waypoints is searched with A* on the
*escape grid*: its coordinate planes are the endpoints and the faces of every obstacle box inflated by the
clearance (bundle radius + margin), so the optimum of a rectilinear shortest-path problem lies on it. The cost
is length plus a penalty per bend; a bend is only allowed after a straight run long enough for the corner
fillet. Pure numpy, no Qt / VTK.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from shincad.assembly.model import Assembly

__all__ = [
    "AvoidSpec",
    "GridTooLarge",
    "Obstacle",
    "component_obstacles",
    "find_corners",
    "moved_obstacle",
    "polyline_hits",
]

_EPS = 1e-6
#: Search budget: more states than this means "no path" (keeps a hopeless search under a second).
MAX_POPS = 60_000
#: Largest escape grid (nodes) that is built.
MAX_GRID = 2_500_000
#: Largest grid for the search around the detailed (multi-box) obstacles; bigger ones use whole-part boxes.
FINE_MAX_GRID = 400_000
#: Use the "bends still needed" term in the search heuristic (False = plain Manhattan distance; tests compare the two).
BEND_BOUND = True
#: The fillet of a 90 degree corner cuts the corner by ``(sqrt(2) - 1) * R`` toward the obstacle at most.
ARC_CUT = math.sqrt(2.0) - 1.0

_DIRS = np.array(
    [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype=float
)
_OPPOSITE = (1, 0, 3, 2, 5, 4)


class GridTooLarge(Exception):
    """The escape grid of a search would be too big (``find_corners(strict=True)``)."""


@dataclass(frozen=True)
class Obstacle:
    """A component as an axis-aligned world box (``lo``/``hi``) and the finer boxes that fill it (``parts``)."""

    component: str
    name: str
    lo: np.ndarray = field(compare=False)
    hi: np.ndarray = field(compare=False)
    #: (lo, hi) boxes that together cover the solid; empty = the whole box is solid
    parts: tuple = field(default=(), compare=False)

    def boxes(self) -> list["Obstacle"]:
        """The solid as obstacles of their own (same component and name)."""
        if len(self.parts) <= 1:
            return [self]
        return [Obstacle(self.component, self.name, lo, hi) for lo, hi in self.parts]


# ---------------------------------------------------------------------------
# obstacles from the assembly

def _obstacle_of(component_id: str, name: str, boxes: list[tuple[np.ndarray, np.ndarray]]) -> Obstacle:
    lo = np.min([b[0] for b in boxes], axis=0)
    hi = np.max([b[1] for b in boxes], axis=0)
    return Obstacle(component_id, name, lo, hi, tuple((b[0], b[1]) for b in boxes) if len(boxes) > 1 else ())


def component_obstacle(component, shape, pose: np.ndarray | None = None, fine: bool = True) -> Obstacle | None:  # type: ignore[no-untyped-def]
    """The obstacle of one component (``None`` when its shape has no surface); ``pose`` overrides its transform."""
    from shincad.assembly import poses as P
    from shincad.assembly.routing_voxels import world_boxes

    pose = P.from_list(component.transform) if pose is None else pose
    boxes = world_boxes(shape, pose)
    if not boxes:
        return None
    if not fine:
        boxes = [(np.min([b[0] for b in boxes], axis=0), np.max([b[1] for b in boxes], axis=0))]
    return _obstacle_of(component.id, component.name, boxes)


def component_obstacles(
    assembly: "Assembly", shape_of=None, poses: dict[str, np.ndarray] | None = None, fine: bool = True  # type: ignore[no-untyped-def]
) -> list[Obstacle]:
    """Obstacles of every component that has a shape (suppressed ones are not obstacles).

    Each is the solid as a handful of world boxes (cached per shape and pose); ``poses`` (component id -> 4x4)
    overrides the stored transforms, ``fine=False`` gives one bounding box per component."""
    from shincad.assembly.problem import library_shape

    from shincad.assembly import nested

    shape_of = shape_of or library_shape
    out: list[Obstacle] = []
    # a flexible subassembly is not one block: its frame has no geometry, each of its parts is an obstacle on its own
    flexible = {c.id for c in assembly.components if c.flexible and nested.is_subassembly(c.part_path) and not c.suppressed}
    frames = nested.flexible_ids(assembly) if flexible else set()
    for component in [*assembly.components, *(nested.virtual_components(assembly) if flexible else [])]:
        if component.suppressed or component.id in frames:
            continue
        try:
            shape, _error = shape_of(component)
        except Exception:  # noqa: BLE001  (a part that cannot be read is simply not an obstacle)
            continue
        if shape is None:
            continue
        pose = (poses or {}).get(component.id)
        try:
            obstacle = component_obstacle(component, shape, pose, fine)
        except Exception:  # noqa: BLE001  (a shape that cannot be meshed: fall back to its bounding box)
            obstacle = _bbox_obstacle(component, shape, pose)
        if obstacle is not None:
            out.append(obstacle)
    return out


def _bbox_obstacle(component, shape, pose) -> Obstacle:  # type: ignore[no-untyped-def]
    from shincad.assembly import poses as P

    box = shape.BoundingBox()
    lo = np.array([box.xmin, box.ymin, box.zmin], dtype=float)
    hi = np.array([box.xmax, box.ymax, box.zmax], dtype=float)
    pose = P.from_list(component.transform) if pose is None else pose
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    world = corners @ pose[:3, :3].T + pose[:3, 3]
    return Obstacle(component.id, component.name, world.min(axis=0), world.max(axis=0))


def moved_obstacle(
    obstacle: Obstacle, old_pose: np.ndarray, new_pose: np.ndarray, rebuild=None  # type: ignore[no-untyped-def]
) -> Obstacle:
    """``obstacle`` (solved at ``old_pose``) as it is at ``new_pose``.

    A pure translation shifts the boxes (exact). A rotation calls ``rebuild()`` (returns the exact obstacle or
    ``None``) when given, else the boxes are turned and boxed again (coarser, but cheap)."""
    if float(np.max(np.abs(new_pose[:3, :3] - old_pose[:3, :3]))) < 1e-9:
        shift = new_pose[:3, 3] - old_pose[:3, 3]
        parts = tuple((lo + shift, hi + shift) for lo, hi in obstacle.parts)
        return Obstacle(obstacle.component, obstacle.name, obstacle.lo + shift, obstacle.hi + shift, parts)
    if rebuild is not None:
        exact = rebuild()
        if exact is not None:
            return exact
    rel = new_pose @ np.linalg.inv(old_pose)
    corners = np.array(
        [[x, y, z] for lo, hi in (obstacle.parts or ((obstacle.lo, obstacle.hi),)) for x in (lo[0], hi[0])
         for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    )
    world = corners @ rel[:3, :3].T + rel[:3, 3]
    return Obstacle(obstacle.component, obstacle.name, world.min(axis=0), world.max(axis=0))


# ---------------------------------------------------------------------------
# geometry helpers


def _distance_to_box(p: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> float:
    return float(np.linalg.norm(np.maximum(np.maximum(lo - p, p - hi), 0.0)))


def _strictly_inside(p: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> bool:
    return bool(np.all(p > lo + _EPS) and np.all(p < hi - _EPS))


def _segment_hits_box(a: np.ndarray, b: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> bool:
    """The segment a-b passes through the *open* box (lo, hi) for a positive length."""
    d = b - a
    t_min, t_max = 0.0, 1.0
    for axis in range(3):
        if abs(d[axis]) < 1e-12:
            if not (lo[axis] + _EPS < a[axis] < hi[axis] - _EPS):
                return False
            continue
        t0, t1 = (lo[axis] - a[axis]) / d[axis], (hi[axis] - a[axis]) / d[axis]
        if t0 > t1:
            t0, t1 = t1, t0
        t_min, t_max = max(t_min, t0), min(t_max, t1)
        if t_max - t_min <= 1e-9:
            return False
    return t_max - t_min > 1e-9


def polyline_hits(points: list[np.ndarray], boxes: list[tuple[Obstacle, float]]) -> list[Obstacle]:
    """Obstacles (inflated by their own clearance) that the polyline goes through, in the order met."""
    hits: list[Obstacle] = []
    for a, b in zip(points, points[1:]):
        for obstacle, inflate in boxes:
            if obstacle in hits:
                continue
            if _segment_hits_box(a, b, obstacle.lo - inflate, obstacle.hi + inflate):
                hits.append(obstacle)
    return hits


# ---------------------------------------------------------------------------
# A* on the escape grid


def _axis_direction(vec: np.ndarray | None) -> int:
    """Index into ``_DIRS`` when ``vec`` points along a coordinate axis, else -1."""
    if vec is None:
        return -1
    n = float(np.linalg.norm(vec))
    if n < _EPS:
        return -1
    unit = vec / n
    best = int(np.argmax(_DIRS @ unit))
    return best if float(_DIRS[best] @ unit) > 0.999 else -1


def _coordinates(
    values: list[float], lo_bound: float, hi_bound: float
) -> np.ndarray:
    clipped = sorted({round(min(max(v, lo_bound), hi_bound), 6) for v in values})
    return np.array(clipped, dtype=float)


def find_corners(
    start: np.ndarray,
    goal: np.ndarray,
    out_dir: np.ndarray | None,
    in_dir: np.ndarray | None,
    boxes: list[tuple[Obstacle, float]],
    turn_len: float,
    bend_cost: float,
    pad: float | None,
    max_grid: int = MAX_GRID,
    strict: bool = False,
) -> list[np.ndarray] | None:
    """Corner points of the cheapest axis-parallel path start -> goal that stays out of the inflated ``boxes``.

    ``pad``: how far outside the bounding box of start and goal the search may wander (``None`` = anywhere
    around every obstacle). ``turn_len``: shortest straight run between two corners. Returns ``None`` when
    there is no path (also when the grid would exceed ``max_grid`` nodes, unless ``strict``: then it raises
    :class:`GridTooLarge`).
    """
    lo_region = np.minimum(start, goal) - (pad if pad is not None else math.inf)
    hi_region = np.maximum(start, goal) + (pad if pad is not None else math.inf)
    relevant = [
        (o, f) for o, f in boxes
        if np.all(o.hi + f > lo_region) and np.all(o.lo - f < hi_region)
    ]
    if pad is None:
        lo_region = np.minimum(start, goal)
        hi_region = np.maximum(start, goal)
        for o, f in relevant:
            lo_region = np.minimum(lo_region, o.lo - f)
            hi_region = np.maximum(hi_region, o.hi + f)
        lo_region = lo_region - (turn_len + 1.0)
        hi_region = hi_region + (turn_len + 1.0)
    axes: list[np.ndarray] = []
    for axis in range(3):
        values = [start[axis], goal[axis], lo_region[axis], hi_region[axis]]
        for point in (start, goal):
            values += [point[axis] - turn_len, point[axis] + turn_len]
        for o, f in relevant:
            values += [o.lo[axis] - f, o.hi[axis] + f]
        axes.append(_coordinates(values, lo_region[axis], hi_region[axis]))
    sizes = [len(a) for a in axes]
    if sizes[0] * sizes[1] * sizes[2] > max_grid:
        if strict:
            raise GridTooLarge
        return None
    # occupancy: node-free edges between consecutive grid coordinates that lie inside an inflated box
    blocked = [
        np.zeros((sizes[0] - 1, sizes[1], sizes[2]), dtype=bool),
        np.zeros((sizes[0], sizes[1] - 1, sizes[2]), dtype=bool),
        np.zeros((sizes[0], sizes[1], sizes[2] - 1), dtype=bool),
    ]
    for o, f in relevant:
        lo_i = [int(np.searchsorted(axes[a], o.lo[a] - f - 1e-5)) for a in range(3)]
        hi_i = [int(np.searchsorted(axes[a], o.hi[a] + f - 1e-5)) for a in range(3)]
        hi_i = [min(hi_i[a], sizes[a] - 1) for a in range(3)]
        for axis in range(3):
            others = [a for a in range(3) if a != axis]
            if any(hi_i[a] - lo_i[a] < 2 for a in others):
                continue
            index = [slice(None)] * 3
            index[axis] = slice(lo_i[axis], hi_i[axis])
            for a in others:
                index[a] = slice(lo_i[a] + 1, hi_i[a])
            blocked[axis][tuple(index)] = True

    def node(point: np.ndarray) -> tuple[int, int, int]:
        return tuple(int(np.argmin(np.abs(axes[a] - point[a]))) for a in range(3))  # type: ignore[return-value]

    s_idx, g_idx = node(start), node(goal)
    if s_idx == g_idx:
        return []
    if not _connected(blocked, sizes, s_idx, g_idx):
        return None
    return _search(axes, blocked, s_idx, g_idx, start, goal, _axis_direction(out_dir), out_dir, in_dir, turn_len, bend_cost)


def _search(
    axes: list[np.ndarray],
    blocked: list[np.ndarray],
    s_idx: tuple[int, int, int],
    g_idx: tuple[int, int, int],
    start: np.ndarray,
    goal: np.ndarray,
    out_index: int,
    out_dir: np.ndarray | None,
    in_dir: np.ndarray | None,
    turn_len: float,
    bend_cost: float,
) -> list[np.ndarray] | None:
    """A* over (node, heading, run-long-enough) states on flat integer indices.

    The heuristic is the Manhattan distance plus ``bend_cost`` for every bend any rectilinear path still needs
    (one per axis that has to be travelled, one less when the current heading is already such a direction):
    admissible, and it keeps the search near the optimum instead of fanning out over equal-length detours."""
    sx, sy, sz = (len(a) for a in axes)
    syz = sy * sz
    strides = (syz, sz, 1)
    # edge tables over the node index: blocked_ahead[axis][p] = the edge p -> p + stride is unusable (or absent)
    ahead: list[bytes] = []
    for axis in range(3):
        full = np.ones((sx, sy, sz), dtype=bool)
        index = [slice(None)] * 3
        index[axis] = slice(0, -1)
        full[tuple(index)] = blocked[axis]
        ahead.append(full.tobytes())
    coords = [a.tolist() for a in axes]
    gaps = [np.diff(a).tolist() for a in axes]
    sizes = (sx, sy, sz)
    gx, gy, gz = float(goal[0]), float(goal[1]), float(goal[2])
    gxyz = (g_idx[0] * syz + g_idx[1] * sz + g_idx[2])
    heads = [[int(v) for v in row] for row in _DIRS]
    out_vec = None if out_dir is None else [float(v) for v in out_dir]
    in_vec = None if in_dir is None else [float(v) for v in in_dir]
    dirs = [[float(v) for v in row] for row in _DIRS]
    X, Y, Z = coords

    def heuristic(i: int, j: int, k: int, d: int) -> float:
        rx, ry, rz = gx - X[i], gy - Y[j], gz - Z[k]
        h = abs(rx) + abs(ry) + abs(rz)
        # grid coordinates are rounded to 1e-6, so "no distance left on this axis" needs a tolerance above that
        bends = (abs(rx) > 1e-5) + (abs(ry) > 1e-5) + (abs(rz) > 1e-5)
        if d >= 0:
            r = (rx, ry, rz)[d >> 1]
            if (r > 1e-5 and not d & 1) or (r < -1e-5 and d & 1):
                bends -= 1
        elif out_vec is None:
            bends -= 1
        return h + (bend_cost if BEND_BOUND else 0.0) * max(bends, 0)

    def encode(p: int, d: int, can: bool) -> int:
        return ((p * 7 + d + 1) << 1) | (1 if can else 0)

    start_p = s_idx[0] * syz + s_idx[1] * sz + s_idx[2]
    start_key = encode(start_p, out_index, True)
    h0 = heuristic(*s_idx, out_index)
    counter = 0
    heap: list[tuple] = [(h0, h0, 0, 0.0, start_key, turn_len)]
    best: dict[int, float] = {start_key: 0.0}
    parent: dict[int, int | None] = {start_key: None}
    pops = 0
    eps = _EPS
    while heap:
        _f, _h, _c, g, key, run = heapq.heappop(heap)
        if key < 0:
            return _corners_of(key, parent, axes, start_p, (sx, sy, sz))
        if g > best.get(key, math.inf) + 1e-9:
            continue
        pops += 1
        if pops > MAX_POPS:
            return None
        state, _can = key >> 1, key & 1
        p, d1 = divmod(state, 7)
        d = d1 - 1
        i, rest = divmod(p, syz)
        j, k = divmod(rest, sz)
        at = (i, j, k)
        for nd in range(6):
            bend = 0.0
            if d >= 0:
                if nd == _OPPOSITE[d]:
                    continue
                if nd != d:
                    if run < turn_len - 1e-9:
                        continue
                    bend = bend_cost
            elif out_vec is not None:
                h = dirs[nd]
                if h[0] * out_vec[0] + h[1] * out_vec[1] + h[2] * out_vec[2] < -eps:
                    continue
                bend = bend_cost
            axis = nd >> 1
            c = at[axis]
            if nd & 1:
                if c == 0 or ahead[axis][p - strides[axis]]:
                    continue
                length = gaps[axis][c - 1]
                q = p - strides[axis]
                nc = c - 1
            else:
                if ahead[axis][p]:
                    continue
                length = gaps[axis][c]
                q = p + strides[axis]
                nc = c + 1
            new_run = run + length if nd == d else length
            ng = g + length + bend
            if q == gxyz:
                final = 0.0
                if in_vec is not None:
                    h = dirs[nd]
                    cosine = h[0] * in_vec[0] + h[1] * in_vec[1] + h[2] * in_vec[2]
                    if cosine < -eps:
                        continue
                    if cosine < 0.999:
                        if new_run < turn_len - 1e-9:
                            continue
                        final = bend_cost
                tkey = -(nd + 1)
                if ng + final < best.get(tkey, math.inf) - 1e-9:
                    best[tkey] = ng + final
                    parent[tkey] = key
                    counter += 1
                    heapq.heappush(heap, (ng + final, 0.0, counter, ng + final, tkey, 0.0))
                continue  # the goal ends the path: it is never passed through
            nkey = encode(q, nd, new_run >= turn_len - 1e-9)
            if ng < best.get(nkey, math.inf) - 1e-9:
                best[nkey] = ng
                parent[nkey] = key
                counter += 1
                ni, nj, nk = (nc, j, k) if axis == 0 else (i, nc, k) if axis == 1 else (i, j, nc)
                nh = heuristic(ni, nj, nk, nd)
                heapq.heappush(heap, (ng + nh, nh, counter, ng, nkey, new_run))
    return None


def _connected(blocked: list[np.ndarray], sizes: list[int], start: tuple[int, int, int], goal: tuple[int, int, int]) -> bool:
    """Flood fill on the grid ignoring bends: can the goal be reached at all? (Cheap way to prove "no path".)"""
    reach = np.zeros(sizes, dtype=bool)
    reach[start] = True
    for _ in range(4 * sum(sizes) + 8):
        grown = reach.copy()
        for axis in range(3):
            free = ~blocked[axis]
            low = [slice(None)] * 3
            high = [slice(None)] * 3
            low[axis], high[axis] = slice(0, -1), slice(1, None)
            grown[tuple(high)] |= reach[tuple(low)] & free
            grown[tuple(low)] |= reach[tuple(high)] & free
        if grown[goal]:
            return True
        if np.array_equal(grown, reach):
            return False
        reach = grown
    return True


def _corners_of(
    terminal: int, parent: dict[int, int | None], axes: list[np.ndarray], start_p: int, sizes: tuple[int, int, int]
) -> list[np.ndarray]:
    syz, sz = sizes[1] * sizes[2], sizes[2]
    chain: list[int] = []
    key: int | None = parent[terminal]
    while key is not None:
        chain.append(key)
        key = parent[key]
    chain.reverse()  # from the start state to the last state before the goal
    last_dir = -terminal - 1
    corners: list[np.ndarray] = []
    for position, state_key in enumerate(chain):
        p, d1 = divmod(state_key >> 1, 7)
        d = d1 - 1
        nxt_dir = ((chain[position + 1] >> 1) % 7) - 1 if position + 1 < len(chain) else last_dir
        if d >= 0 and nxt_dir != d and p != start_p:
            i, rest = divmod(p, syz)
            j, k = divmod(rest, sz)
            corners.append(np.array([axes[0][i], axes[1][j], axes[2][k]]))
    return corners


# ---------------------------------------------------------------------------
# the route-level object the path layout talks to


@dataclass
class AvoidSpec:
    """Obstacles and clearance of one route, and what the search did (``used``, ``warnings``)."""

    obstacles: list[Obstacle]
    #: bundle radius (mm)
    radius: float
    #: gap (mm) between the bundle surface and an obstacle
    margin: float
    used: bool = False
    warnings: list[str] = field(default_factory=list)
    #: extra inflation (mm) while corners are re-searched because a fillet came too close
    extra: float = 0.0
    #: legs run as straight lines (polyline / spline routes) instead of an orthogonal fallback
    straight: bool = False

    def __post_init__(self) -> None:
        self._parts: list[Obstacle] = [part for o in self.obstacles for part in o.boxes()]
        self._detailed = len(self._parts) > len(self.obstacles)

    @property
    def want(self) -> float:
        return self.radius + self.margin + self.extra

    def reset(self, extra: float) -> None:
        self.extra = extra
        self.used = False
        self.warnings = []

    def leg_boxes(
        self, a: np.ndarray, b: np.ndarray, want: float | None = None, fine: bool = True
    ) -> list[tuple[Obstacle, float]]:
        """Obstacle boxes with their clearance for the leg a -> b (``fine``: the parts of each component).

        A box that the leg's own end points already sit closer to than the clearance only gets as much
        clearance as the end points have (the user placed them there); one that contains an end point
        strictly is ignored for this leg."""
        want = self.want if want is None else want
        boxes: list[tuple[Obstacle, float]] = []
        for obstacle in (self._parts if fine else self.obstacles):
            if _strictly_inside(a, obstacle.lo, obstacle.hi) or _strictly_inside(b, obstacle.lo, obstacle.hi):
                continue
            nearest = min(_distance_to_box(a, obstacle.lo, obstacle.hi), _distance_to_box(b, obstacle.lo, obstacle.hi))
            boxes.append((obstacle, want if nearest >= want else max(nearest * 0.999 - 1e-4, 0.0)))
        return boxes

    def leg_corners(
        self,
        a: np.ndarray,
        b: np.ndarray,
        out_dir: np.ndarray | None,
        in_dir: np.ndarray | None,
        default: list[np.ndarray],
        radius: float,
        min_radius: float,
        label: str,
    ) -> list[np.ndarray]:
        """Corners of the leg a -> b: ``default`` when it is clear of every obstacle, else the searched path."""
        boxes = self.leg_boxes(a, b)
        if not boxes:
            return default
        hits = polyline_hits([a, *default, b], boxes)
        if not hits:
            return default
        bend_cost = 10.0 + radius
        runs = [2.0 * radius]
        if 2.0 * min_radius < runs[0] - 1e-9:
            runs.append(2.0 * min_radius)
        span = float(np.linalg.norm(b - a))
        # the detailed boxes first; a search space too big for them is retried around whole-part boxes
        pools = [(boxes, FINE_MAX_GRID if self._detailed else MAX_GRID)]
        if self._detailed:
            pools.append((self.leg_boxes(a, b, fine=False), MAX_GRID))
        for pool, max_grid in pools:
            try:
                for turn_len in runs:
                    for pad in (max(40.0, 0.5 * span) + self.want, None):
                        found = find_corners(a, b, out_dir, in_dir, pool, turn_len, bend_cost, pad, max_grid, True)
                        if found is not None:
                            self.used = True
                            return found
            except GridTooLarge:
                continue
            break
        names = "、".join(f"「{o.name}」" for o in hits)
        text = (
            f"{label}找不到避開{names}的路徑（要保持 {self.want:.1f} mm 的距離），"
            f"已改用直接的{'直線' if self.straight else '正交'}路徑，這段路徑會穿過或太靠近{names}"
        )
        if text not in self.warnings:
            self.warnings.append(text)
        return default

    def arcs_clear(self, points: list[np.ndarray]) -> str | None:
        """Name of an obstacle that a fillet arc point comes closer to than the bundle radius, else None."""
        return self.too_close(points, self.radius - 1e-3)

    def too_close(self, points: list[np.ndarray] | np.ndarray, distance: float) -> str | None:
        """Name of an obstacle that one of ``points`` is closer to than ``distance`` (to its solid), else None."""
        pts = np.atleast_2d(np.asarray(points, dtype=float))
        for obstacle in self._parts:
            gap = np.linalg.norm(np.maximum(np.maximum(obstacle.lo - pts, pts - obstacle.hi), 0.0), axis=1)
            if bool(np.any(gap < distance)):
                return obstacle.name
        return None

    def curve_clear(self, samples: np.ndarray, distance: float) -> str | None:
        """Name of an obstacle that the sampled curve comes closer to than ``distance``, else None.

        Like the leg search, an obstacle the curve's two end points already sit closer to than that is only held
        to the distance the end points have."""
        for obstacle in self._parts:
            gap = np.linalg.norm(np.maximum(np.maximum(obstacle.lo - samples, samples - obstacle.hi), 0.0), axis=1)
            allowed = distance
            ends = min(float(gap[0]), float(gap[-1]))
            if ends < distance:
                allowed = max(ends * 0.999 - 1e-4, 0.0)
            if bool(np.any(gap < allowed)):
                return obstacle.name
        return None
