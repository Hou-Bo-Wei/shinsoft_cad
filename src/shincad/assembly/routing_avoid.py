"""Obstacle-avoiding orthogonal path search for routes (自動佈線: 避開零組件).

Obstacles are the world-space bounding boxes of the components of the assembly (the components a route
starts, ends or passes through are left out). A leg between two waypoints is searched with A* on the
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
    "Obstacle",
    "component_obstacles",
    "find_corners",
    "polyline_hits",
]

_EPS = 1e-6
#: Search budget: more states than this means "no path" (keeps a hopeless search under a second).
MAX_POPS = 60_000
#: Largest escape grid (nodes) that is built.
MAX_GRID = 2_500_000
#: The fillet of a 90 degree corner cuts the corner by ``(sqrt(2) - 1) * R`` toward the obstacle at most.
ARC_CUT = math.sqrt(2.0) - 1.0

_DIRS = np.array(
    [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype=float
)
_OPPOSITE = (1, 0, 3, 2, 5, 4)


@dataclass(frozen=True)
class Obstacle:
    """A component as an axis-aligned world box."""

    component: str
    name: str
    lo: np.ndarray = field(compare=False)
    hi: np.ndarray = field(compare=False)


# ---------------------------------------------------------------------------
# obstacles from the assembly

_LOCAL_BOX: dict[int, tuple[object, np.ndarray, np.ndarray]] = {}


def _local_box(shape: object) -> tuple[np.ndarray, np.ndarray]:
    cached = _LOCAL_BOX.get(id(shape))
    if cached is not None and cached[0] is shape:
        return cached[1], cached[2]
    box = shape.BoundingBox()  # type: ignore[attr-defined]
    lo = np.array([box.xmin, box.ymin, box.zmin], dtype=float)
    hi = np.array([box.xmax, box.ymax, box.zmax], dtype=float)
    if len(_LOCAL_BOX) > 256:
        _LOCAL_BOX.pop(next(iter(_LOCAL_BOX)))
    _LOCAL_BOX[id(shape)] = (shape, lo, hi)
    return lo, hi


def component_obstacles(assembly: "Assembly", shape_of=None) -> list[Obstacle]:  # type: ignore[no-untyped-def]
    """World bounding boxes of every component that has a shape (suppressed ones are not obstacles)."""
    from shincad.assembly import poses as P
    from shincad.assembly.problem import library_shape

    shape_of = shape_of or library_shape
    out: list[Obstacle] = []
    for component in assembly.components:
        if component.suppressed:
            continue
        try:
            shape, _error = shape_of(component)
        except Exception:  # noqa: BLE001  (a part that cannot be read is simply not an obstacle)
            continue
        if shape is None:
            continue
        lo, hi = _local_box(shape)
        pose = P.from_list(component.transform)
        corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        world = corners @ pose[:3, :3].T + pose[:3, 3]
        out.append(Obstacle(component.id, component.name, world.min(axis=0), world.max(axis=0)))
    return out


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
) -> list[np.ndarray] | None:
    """Corner points of the cheapest axis-parallel path start -> goal that stays out of the inflated ``boxes``.

    ``pad``: how far outside the bounding box of start and goal the search may wander (``None`` = anywhere
    around every obstacle). ``turn_len``: shortest straight run between two corners. Returns ``None`` when
    there is no path.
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
    if sizes[0] * sizes[1] * sizes[2] > MAX_GRID:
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
    out_index = _axis_direction(out_dir)
    start_run = turn_len  # the straight stub leading to the start is long enough for a corner there
    goal_arr = goal

    def heuristic(i: int, j: int, k: int) -> float:
        return abs(axes[0][i] - goal_arr[0]) + abs(axes[1][j] - goal_arr[1]) + abs(axes[2][k] - goal_arr[2])

    counter = 0
    start_key = (*s_idx, out_index, True)
    heap: list[tuple[float, int, float, tuple, float]] = [(heuristic(*s_idx), 0, 0.0, start_key, start_run)]
    best: dict[tuple, float] = {start_key: 0.0}
    parent: dict[tuple, tuple | None] = {start_key: None}
    pops = 0
    while heap:
        _f, _c, g, key, run = heapq.heappop(heap)
        if key[0] == "T":
            return _corners_of(key, parent, axes, s_idx)
        if g > best.get(key, math.inf) + 1e-9:
            continue
        pops += 1
        if pops > MAX_POPS:
            return None
        i, j, k, d, _can = key
        for nd in range(6):
            bend = 0.0
            if d >= 0:
                if nd == _OPPOSITE[d]:
                    continue
                if nd != d:
                    if run < turn_len - 1e-9:
                        continue
                    bend = bend_cost
            elif out_dir is not None:
                if float(_DIRS[nd] @ out_dir) < -_EPS:
                    continue
                bend = bend_cost
            axis = nd // 2
            step = 1 if nd % 2 == 0 else -1
            idx = [i, j, k]
            edge = list(idx)
            if step == 1:
                if idx[axis] + 1 >= sizes[axis]:
                    continue
            else:
                if idx[axis] - 1 < 0:
                    continue
                edge[axis] -= 1
            if blocked[axis][tuple(edge)]:
                continue
            nxt = list(idx)
            nxt[axis] += step
            length = abs(axes[axis][nxt[axis]] - axes[axis][idx[axis]])
            new_run = run + length if nd == d else length
            ng = g + length + bend
            n_idx = (nxt[0], nxt[1], nxt[2])
            if n_idx == g_idx:
                final = 0.0
                if in_dir is not None:
                    cosine = float(_DIRS[nd] @ in_dir)
                    if cosine < -_EPS:
                        continue
                    if cosine < 0.999:
                        if new_run < turn_len - 1e-9:
                            continue
                        final = bend_cost
                tkey = ("T", nd)
                if ng + final < best.get(tkey, math.inf) - 1e-9:
                    best[tkey] = ng + final
                    parent[tkey] = key
                    counter += 1
                    heapq.heappush(heap, (ng + final, counter, ng + final, tkey, 0.0))
                continue  # the goal ends the path: it is never passed through
            nkey = (*n_idx, nd, new_run >= turn_len - 1e-9)
            if ng < best.get(nkey, math.inf) - 1e-9:
                best[nkey] = ng
                parent[nkey] = key
                counter += 1
                heapq.heappush(heap, (ng + heuristic(*n_idx), counter, ng, nkey, new_run))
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
    terminal: tuple, parent: dict[tuple, tuple | None], axes: list[np.ndarray], start_idx: tuple[int, int, int]
) -> list[np.ndarray]:
    chain: list[tuple] = []
    key: tuple | None = parent[terminal]
    while key is not None:
        chain.append(key)
        key = parent[key]
    chain.reverse()  # from the start state to the last state before the goal
    last_dir = terminal[1]
    corners: list[np.ndarray] = []
    for position, state in enumerate(chain):
        i, j, k, d, _can = state
        nxt_dir = chain[position + 1][3] if position + 1 < len(chain) else last_dir
        if d >= 0 and nxt_dir != d and (i, j, k) != start_idx:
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

    @property
    def want(self) -> float:
        return self.radius + self.margin + self.extra

    def reset(self, extra: float) -> None:
        self.extra = extra
        self.used = False
        self.warnings = []

    def leg_boxes(self, a: np.ndarray, b: np.ndarray, want: float | None = None) -> list[tuple[Obstacle, float]]:
        """Obstacles with their clearance for the leg a -> b.

        An obstacle that the leg's own end points already sit closer to than the clearance only gets as much
        clearance as the end points have (the user placed them there); one that contains an end point
        strictly is ignored for this leg."""
        want = self.want if want is None else want
        boxes: list[tuple[Obstacle, float]] = []
        for obstacle in self.obstacles:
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
        for turn_len in runs:
            for pad in (max(40.0, 0.5 * span) + self.want, None):
                found = find_corners(a, b, out_dir, in_dir, boxes, turn_len, bend_cost, pad)
                if found is not None:
                    self.used = True
                    return found
        names = "、".join(f"「{o.name}」" for o in hits)
        text = (
            f"{label}找不到避開{names}的路徑（要保持 {self.want:.1f} mm 的距離），"
            f"已改用直接的正交路徑，這段路徑會穿過或太靠近{names}"
        )
        if text not in self.warnings:
            self.warnings.append(text)
        return default

    def arcs_clear(self, points: list[np.ndarray]) -> str | None:
        """Name of an obstacle that a fillet arc point comes closer to than the bundle radius, else None."""
        for p in points:
            for obstacle in self.obstacles:
                if _distance_to_box(p, obstacle.lo, obstacle.hi) < self.radius - 1e-3:
                    return obstacle.name
        return None
