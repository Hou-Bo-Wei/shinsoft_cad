"""Path geometry of a route: anchors -> orthogonal / polyline / spline path with filleted corners.

Pure numpy (plus cadquery for the spline and the wire/solid builders). A route is laid out from
*anchors*: connector ends (position, outward direction, stub), clip points (position, axis direction)
and free via points. ``layout_route`` returns a :class:`PathResult` whose pieces are straight lines and
circular arcs (or one spline), with the distance along the path of every anchor node, so lengths between
nodes can be read off. Failures raise :class:`PathError` with a zh-TW message.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

import cadquery
import numpy as np

from shincad.assembly.routing_avoid import ARC_CUT, AvoidSpec
from shincad.kernel.errors import KernelError

__all__ = [
    "Anchor",
    "PathError",
    "PathPiece",
    "PathResult",
    "PreviewPath",
    "layout_route",
    "orthogonal_corners",
    "path_samples",
    "path_to_wire",
    "preview_path",
    "preview_polyline",
    "route_solid",
]

_EPS = 1e-6
#: Straight run kept on each side of a clip point (mm), on top of what the corner fillets need.
CLIP_RUN = 4.0
_SPLINE_SAMPLES = 160


class PathError(Exception):
    """The route cannot be laid out; the message is user-facing (zh-TW)."""


@dataclass
class Anchor:
    """A node of a route resolved to world coordinates."""

    kind: str  # "cpoint" | "rpoint" | "via"
    pos: np.ndarray
    #: cpoint: direction pointing away from the connector; rpoint: axis of the clip; via: None
    direction: np.ndarray | None = None
    #: cpoint: stub length (mm)
    stub: float = 0.0
    label: str = ""


@dataclass
class PathPiece:
    kind: str  # "line" | "arc" | "spline"
    start: np.ndarray
    end: np.ndarray
    length: float
    #: arc: a point halfway along it (for building the arc) and its radius
    mid: np.ndarray | None = None
    radius: float = 0.0
    #: spline: the sampled curve
    samples: np.ndarray | None = None


@dataclass
class PathResult:
    pieces: list[PathPiece]
    length: float
    #: node index (position in the route's node list) -> distance along the path (mm)
    node_s: dict[int, float]
    #: smallest bend radius actually in the path (inf when there is none)
    min_radius: float
    #: polyline vertices before filleting, with the node index (None for generated corners)
    vertices: list[tuple[np.ndarray, int | None]] = field(default_factory=list)
    #: spline only: the points it interpolates and end tangents
    spline_points: list[np.ndarray] = field(default_factory=list)
    spline_tangents: tuple[np.ndarray, np.ndarray] | None = None
    #: zh-TW notes about the layout that are not errors (e.g. no way around a component was found)
    warnings: list[str] = field(default_factory=list)


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if n < _EPS:
        raise PathError("方向向量為零")
    return v / n


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    return math.acos(max(-1.0, min(1.0, float(a @ b))))


# ---------------------------------------------------------------------------
# orthogonal routing between two points


def orthogonal_corners(
    a: np.ndarray, b: np.ndarray, out_dir: np.ndarray | None = None, in_dir: np.ndarray | None = None
) -> list[np.ndarray]:
    """Corner points of the axis-parallel path from ``a`` to ``b`` that bends the least.

    ``out_dir``: the direction the path must leave ``a`` in; ``in_dir``: the direction it arrives at
    ``b`` in (both optional). Each of the six axis orders is tried; the cost is the total turning angle
    including the turns to ``out_dir``/``in_dir``, with a heavy penalty for reversing.
    """
    delta = b - a
    best: tuple[float, int, list[np.ndarray]] | None = None
    for order in itertools.permutations(range(3)):
        points: list[np.ndarray] = []
        dirs: list[np.ndarray] = []
        current = a.copy()
        for axis in order:
            if abs(delta[axis]) < _EPS:
                continue
            step = np.zeros(3)
            step[axis] = math.copysign(1.0, delta[axis])
            current = current.copy()
            current[axis] += delta[axis]
            points.append(current)
            dirs.append(step)
        if not dirs:
            return []
        sequence = ([out_dir] if out_dir is not None else []) + dirs + ([in_dir] if in_dir is not None else [])
        cost = 0.0
        for first, second in zip(sequence, sequence[1:]):
            turn = _angle(first, second)
            cost += turn + (100.0 if turn > 2.5 else 0.0)
        candidate = (cost, len(points), points[:-1])  # the last point is b itself
        if best is None or candidate[:2] < best[:2]:
            best = candidate
    assert best is not None
    return best[2]


# ---------------------------------------------------------------------------
# anchors -> waypoints


@dataclass
class _Way:
    pos: np.ndarray
    node: int | None = None
    #: direction of travel leaving this point when it is fixed (stub end, clip exit)
    out_dir: np.ndarray | None = None
    #: direction of travel arriving at this point when it is fixed
    in_dir: np.ndarray | None = None
    #: the straight link to the next waypoint is fixed (stub, clip run): no corners are inserted
    rigid_next: bool = False
    label: str = ""


def _waypoints(anchors: list[Anchor], radius: float, spline: bool = False) -> list[_Way]:
    ways: list[_Way] = []
    last = len(anchors) - 1
    for k, anchor in enumerate(anchors):
        if anchor.kind == "cpoint":
            if 0 < k < last:
                raise PathError(f"連接點「{anchor.label}」在佈線中間：連接點只能是佈線的起點或終點")
            d = _unit(anchor.direction if anchor.direction is not None else np.array([0.0, 0.0, 1.0]))
            stub = max(anchor.stub, radius + 2.0)
            tip = anchor.pos + d * stub
            if spline:  # the curve leaves along the CPoint direction; no stub tip point to hit
                ways.append(_Way(anchor.pos, k, out_dir=d if k == 0 else None, in_dir=-d if k else None, label=anchor.label))
            elif k == 0:
                ways.append(_Way(anchor.pos, k, out_dir=d, rigid_next=True, label=anchor.label))
                ways.append(_Way(tip, None, in_dir=d, out_dir=d, label=anchor.label + " 引出端"))
            else:
                ways.append(_Way(tip, None, in_dir=-d, out_dir=-d, rigid_next=True, label=anchor.label + " 引出端"))
                ways.append(_Way(anchor.pos, k, in_dir=-d, label=anchor.label))
        elif anchor.kind == "rpoint":
            axis = _unit(anchor.direction if anchor.direction is not None else np.array([0.0, 0.0, 1.0]))
            ref = anchors[k - 1].pos if k > 0 else anchors[k + 1].pos if k < last else anchor.pos - axis
            toward = anchor.pos - ref if k > 0 else ref - anchor.pos
            sd = -1.0 if float(toward @ axis) < 0 else 1.0
            travel = axis * sd
            lead = radius + CLIP_RUN
            ways.append(_Way(anchor.pos - travel * lead, None, in_dir=travel, out_dir=travel, rigid_next=True, label=anchor.label))
            ways.append(_Way(anchor.pos, k, in_dir=travel, out_dir=travel, rigid_next=True, label=anchor.label))
            ways.append(_Way(anchor.pos + travel * lead, None, in_dir=travel, out_dir=travel, label=anchor.label))
        else:
            ways.append(_Way(anchor.pos.copy(), k, label=anchor.label or f"經過點 {k + 1}"))
    return ways


def _with_corners(
    ways: list[_Way], mode: str, avoid: AvoidSpec | None = None, radius: float = 0.0, min_radius: float = 0.0
) -> list[_Way]:
    """Insert the corners between waypoints: orthogonal corners, or (polyline / spline with ``avoid``) the
    detour corners of the legs whose straight line runs into a component."""
    if mode != "orthogonal" and avoid is None:
        return ways
    out: list[_Way] = []
    for i, way in enumerate(ways):
        out.append(way)
        if i + 1 >= len(ways) or way.rigid_next:
            continue
        nxt = ways[i + 1]
        corners = orthogonal_corners(way.pos, nxt.pos, way.out_dir, nxt.in_dir) if mode == "orthogonal" else []
        if avoid is not None:
            label = f"「{way.label}」到「{nxt.label}」之間" if way.label and nxt.label else ""
            corners = avoid.leg_corners(
                way.pos, nxt.pos, way.out_dir, nxt.in_dir, corners, radius, min_radius, label or "這段路徑"
            )
        for corner in corners:
            out.append(_Way(corner, None))
    return out


@dataclass
class PreviewPath:
    """Live-preview centre line of a route: the points and the runs (vertex index ranges) too tight to bend."""

    points: np.ndarray
    #: (first, last) vertex indices of the stretches whose bend is tighter than the wires allow
    bad: list[tuple[int, int]] = field(default_factory=list)


def preview_path(
    anchors: list[Anchor], mode: str, radius: float, avoid: AvoidSpec | None = None, min_radius: float = 0.0
) -> PreviewPath:
    """The centre line of a route as a cheap polyline (sharp corners, a smooth sample for a spline), with the
    stretches that violate the minimum bend radius ``min_radius`` marked (the full solve would reject them).

    With ``avoid`` the legs that hit an obstacle are searched around it (no retry, no warnings)."""
    if avoid is not None:
        avoid.straight = mode != "orthogonal"
    ways, _ = _dedupe(_with_corners(_waypoints(anchors, radius, mode == "spline"), mode, avoid, radius, 0.0))
    if len(ways) < 2:
        return PreviewPath(np.array([w.pos for w in ways]))
    if mode == "spline":
        try:
            return _spline_preview(ways, min_radius)
        except PathError:
            pass
    return PreviewPath(np.array([w.pos for w in ways]), _tight_corners(ways, radius, min_radius))


def preview_polyline(
    anchors: list[Anchor], mode: str, radius: float, avoid: AvoidSpec | None = None
) -> np.ndarray:
    """The centre line of a route as a plain polyline (see :func:`preview_path`)."""
    return preview_path(anchors, mode, radius, avoid).points


def _tight_corners(ways: list[_Way], radius: float, min_radius: float) -> list[tuple[int, int]]:
    """Vertex runs around the corners that cannot get a fillet of ``min_radius`` (same rule as the full layout)."""
    n = len(ways)
    pos = [w.pos for w in ways]
    seg_len = [float(np.linalg.norm(pos[i + 1] - pos[i])) for i in range(n - 1)]
    dirs = [(pos[i + 1] - pos[i]) / seg_len[i] for i in range(n - 1)]
    turn = [0.0] * n
    for i in range(1, n - 1):
        turn[i] = math.acos(max(-1.0, min(1.0, float(dirs[i - 1] @ dirs[i]))))
    filleted = [1e-4 < t for t in turn]
    bad: list[tuple[int, int]] = []
    for i in range(1, n - 1):
        if not filleted[i]:
            continue
        if turn[i] > math.pi - 1e-3:
            bad.append((i - 1, i + 1))
            continue
        half = math.tan(turn[i] / 2)
        before = seg_len[i - 1] * (0.5 if i - 1 >= 1 and filleted[i - 1] else 1.0)
        after = seg_len[i] * (0.5 if i + 1 <= n - 2 and filleted[i + 1] else 1.0)
        used = min(radius * half, before, after) / half
        if used < min_radius - 1e-6:
            bad.append((i - 1, i + 1))
    return bad


def _spline_preview(ways: list[_Way], min_radius: float) -> PreviewPath:
    points = [w.pos for w in ways]
    t0 = ways[0].out_dir if ways[0].out_dir is not None else _unit(points[1] - points[0])
    t1 = ways[-1].in_dir if ways[-1].in_dir is not None else _unit(points[-1] - points[-2])
    edge = _spline_edge(points, t0, t1)
    samples = np.array([_vec(edge.positionAt(t)) for t in np.linspace(0.0, 1.0, 60)])
    bad: list[tuple[int, int]] = []
    if min_radius > 0:
        run: list[int] = []
        for i in range(1, len(samples) - 1):
            a, b, c = samples[i - 1], samples[i], samples[i + 1]
            area2 = float(np.linalg.norm(np.cross(b - a, c - a)))
            r = math.inf if area2 < 1e-9 else float(
                np.linalg.norm(b - a) * np.linalg.norm(c - b) * np.linalg.norm(a - c) / (2.0 * area2)
            )
            if r < min_radius - 1e-6:
                run.append(i)
            elif run:
                bad.append((run[0] - 1, run[-1] + 1))
                run = []
        if run:
            bad.append((run[0] - 1, run[-1] + 1))
    return PreviewPath(samples, bad)


# ---------------------------------------------------------------------------
# filleted polyline


def _dedupe(ways: list[_Way]) -> tuple[list[_Way], dict[int, int]]:
    """Drop repeated positions; ``aliases`` maps the node of a dropped point to the node that stays."""
    out: list[_Way] = []
    aliases: dict[int, int] = {}
    for way in ways:
        if out and float(np.linalg.norm(way.pos - out[-1].pos)) < _EPS:
            if way.node is not None:
                if out[-1].node is None:
                    out[-1].node = way.node
                else:
                    aliases[way.node] = out[-1].node
            continue
        out.append(way)
    return out, aliases


def _fillet(ways: list[_Way], radius: float, min_radius: float) -> PathResult:
    n = len(ways)
    if n < 2:
        raise PathError("佈線至少需要兩個不同位置的點")
    pos = [w.pos for w in ways]
    seg_len = [float(np.linalg.norm(pos[i + 1] - pos[i])) for i in range(n - 1)]
    seg_dir = [(pos[i + 1] - pos[i]) / seg_len[i] for i in range(n - 1)]
    turn = [0.0] * n  # turn angle at vertex i (interior only)
    for i in range(1, n - 1):
        cosine = float(seg_dir[i - 1] @ seg_dir[i])
        turn[i] = math.acos(max(-1.0, min(1.0, cosine)))
        if turn[i] > math.pi - 1e-3:
            raise PathError(
                f"佈線在「{ways[i].label or f'第 {i + 1} 點'}」折返 180°，無法彎折"
                "（常見原因：彎折半徑太大，線夾前後的直線段超過了與下一個節點的距離；或經過點排在路徑的反方向）"
            )
    filleted = [1e-4 < turn[i] for i in range(n)]
    tangent = [0.0] * n
    used = [0.0] * n
    for i in range(1, n - 1):
        if not filleted[i]:
            continue
        half = math.tan(turn[i] / 2)
        want = radius * half
        before = seg_len[i - 1] * (0.5 if i - 1 >= 1 and filleted[i - 1] else 1.0)
        after = seg_len[i] * (0.5 if i + 1 <= n - 2 and filleted[i + 1] else 1.0)
        room = min(before, after)
        tangent[i] = min(want, room)
        used[i] = tangent[i] / half
        if used[i] < min_radius - 1e-6:
            where = ways[i].label or f"第 {i + 1} 個轉角"
            raise PathError(
                f"彎折半徑不足：「{where}」附近的轉角只有約 {used[i]:.1f} mm 的空間可做圓角，"
                f"小於電線的最小彎折半徑 {min_radius:.1f} mm（請拉開經過點的距離或改用較小彎折半徑的電線）"
            )
    pieces: list[PathPiece] = []
    node_s: dict[int, float] = {}
    s = 0.0
    cursor = pos[0]
    min_used = math.inf
    if ways[0].node is not None:
        node_s[ways[0].node] = 0.0
    for i in range(1, n):
        if i < n - 1 and filleted[i]:
            a = pos[i] - seg_dir[i - 1] * tangent[i]
            b = pos[i] + seg_dir[i] * tangent[i]
            if float(np.linalg.norm(a - cursor)) > _EPS:
                length = float(np.linalg.norm(a - cursor))
                pieces.append(PathPiece("line", cursor, a, length))
                s += length
            normal = seg_dir[i] - (seg_dir[i] @ seg_dir[i - 1]) * seg_dir[i - 1]
            center = a + _unit(normal) * used[i]
            mid = center + _unit(pos[i] - center) * used[i]
            arc = used[i] * turn[i]
            pieces.append(PathPiece("arc", a, b, arc, mid=mid, radius=used[i]))
            if ways[i].node is not None:
                node_s[ways[i].node] = s + arc / 2  # type: ignore[index]
            s += arc
            cursor = b
            min_used = min(min_used, used[i])
        else:
            length = float(np.linalg.norm(pos[i] - cursor))
            if length > _EPS:
                pieces.append(PathPiece("line", cursor, pos[i], length))
                s += length
            cursor = pos[i]
            if ways[i].node is not None:
                node_s[ways[i].node] = s  # type: ignore[index]
    vertices = [(w.pos.copy(), w.node) for w in ways]
    return PathResult(pieces, s, node_s, min_used, vertices)


# ---------------------------------------------------------------------------
# spline


def _spline(ways: list[_Way], min_radius: float) -> PathResult:
    if len(ways) < 2:
        raise PathError("佈線至少需要兩個不同位置的點")
    points = [w.pos for w in ways]
    t0 = ways[0].out_dir if ways[0].out_dir is not None else _unit(points[1] - points[0])
    t1 = ways[-1].in_dir if ways[-1].in_dir is not None else _unit(points[-1] - points[-2])
    edge = _spline_edge(points, t0, t1)
    total = float(edge.Length())
    samples = np.array([_vec(edge.positionAt(t)) for t in np.linspace(0.0, 1.0, _SPLINE_SAMPLES)])
    steps = np.linalg.norm(np.diff(samples, axis=0), axis=1)
    cumulative = np.concatenate([[0.0], np.cumsum(steps)])
    scale = total / cumulative[-1] if cumulative[-1] > 0 else 1.0
    node_s: dict[int, float] = {}
    for way in ways:
        if way.node is None:
            continue
        nearest = int(np.argmin(np.linalg.norm(samples - way.pos, axis=1)))
        node_s[way.node] = float(cumulative[nearest] * scale)
    radius = _min_curvature_radius(samples)
    if radius < min_radius - 1e-6:
        raise PathError(
            f"彎折半徑不足：曲線最緊的地方半徑約 {radius:.1f} mm，小於電線的最小彎折半徑 {min_radius:.1f} mm（請拉開經過點的距離）"
        )
    piece = PathPiece("spline", points[0], points[-1], total, samples=samples)
    return PathResult(
        [piece], total, node_s, radius, [(w.pos.copy(), w.node) for w in ways],
        spline_points=[p.copy() for p in points], spline_tangents=(t0, t1),
    )


def _vec(v: cadquery.Vector) -> list[float]:
    return [v.x, v.y, v.z]


def _spline_edge(points: list[np.ndarray], t0: np.ndarray, t1: np.ndarray) -> cadquery.Edge:
    vectors = [cadquery.Vector(*map(float, p)) for p in points]
    try:
        return cadquery.Edge.makeSpline(vectors, tangents=[cadquery.Vector(*map(float, t0)), cadquery.Vector(*map(float, t1))])
    except Exception as exc:  # noqa: BLE001
        raise PathError(f"無法建立曲線路徑：{exc}") from None


def _min_curvature_radius(samples: np.ndarray) -> float:
    """Smallest circumscribed-circle radius over consecutive sample triples."""
    best = math.inf
    for i in range(1, len(samples) - 1):
        a, b, c = samples[i - 1], samples[i], samples[i + 1]
        ab, bc, ca = np.linalg.norm(b - a), np.linalg.norm(c - b), np.linalg.norm(a - c)
        area2 = float(np.linalg.norm(np.cross(b - a, c - a)))
        if area2 < 1e-9:
            continue
        best = min(best, float(ab * bc * ca / (2.0 * area2)))
    return best


# ---------------------------------------------------------------------------
# entry point


def _lay(
    anchors: list[Anchor], mode: str, radius: float, min_radius: float, avoid: AvoidSpec | None
) -> PathResult:
    ways, aliases = _dedupe(_with_corners(_waypoints(anchors, radius, mode == "spline"), mode, avoid, radius, min_radius))
    result = _spline(ways, min_radius) if mode == "spline" else _fillet(ways, radius, min_radius)
    for dropped, kept in aliases.items():
        result.node_s[dropped] = result.node_s[kept]
    return result


def _arc_points(path: PathResult) -> list[np.ndarray]:
    points: list[np.ndarray] = []
    for piece in path.pieces:
        if piece.kind == "arc" and piece.mid is not None:
            points += [piece.start, piece.mid, piece.end]
    return points


def layout_route(
    anchors: list[Anchor], mode: str, radius: float, min_radius: float = 0.0, avoid: AvoidSpec | None = None
) -> PathResult:
    """Lay out the route through ``anchors``.

    ``radius``: the fillet radius wanted at corners (at least ``min_radius``, the tightest bend the wires
    inside tolerate). A corner with less room gets a smaller fillet, but never below ``min_radius``.
    ``avoid`` (orthogonal mode): legs that would run into a component are searched a way around it; when
    there is none the straight orthogonal leg is kept and a warning is added to ``PathResult.warnings``.
    """
    if len(anchors) < 2:
        raise PathError("佈線至少需要兩個節點")
    radius = max(radius, min_radius, 0.0)
    if avoid is None or not avoid.obstacles:
        return _lay(anchors, mode, radius, min_radius, None)
    avoid.straight = mode != "orthogonal"
    if mode == "spline":
        return _layout_spline_avoiding(anchors, radius, min_radius, avoid)
    result: PathResult | None = None
    # a fillet cuts the corner toward the inside: if it then comes too close, search again with more room
    for extra in (0.0, ARC_CUT * radius):
        avoid.reset(extra)
        try:
            result = _lay(anchors, mode, radius, min_radius, avoid)
        except PathError as exc:
            if not avoid.used:
                raise
            plain = _lay(anchors, mode, radius, min_radius, None)
            plain.warnings.append(f"避開零組件後的路徑放不下圓角（{exc}），已改用直接的正交路徑")
            return plain
        if not avoid.used or avoid.arcs_clear(_arc_points(result)) is None:
            break
    assert result is not None
    result.warnings.extend(avoid.warnings)
    if avoid.used:
        close = avoid.arcs_clear(_arc_points(result))
        if close is not None:
            result.warnings.append(f"圓角處離「{close}」很近（小於線束半徑），請拉開距離或調小彎折半徑")
    return result


def _is_detour_corner(way: _Way) -> bool:
    return way.node is None and way.in_dir is None and way.out_dir is None and not way.rigid_next


def _layout_spline_avoiding(anchors: list[Anchor], radius: float, min_radius: float, avoid: AvoidSpec) -> PathResult:
    """Spline through the waypoints; the legs that run into a component are detoured around it first.

    The curve is sampled and checked against the obstacles (a spline swings wide of its waypoints, so it can
    still touch one). The plain curve is tried first and kept when it already clears everything; else the
    detour corners of the search are used (then the ones the curve does not need are dropped again), with more
    clearance when the curve still touches something; failing that the plain curve is kept with a warning."""
    ok_distance = avoid.radius + 0.5 * avoid.margin
    waypoints = _waypoints(anchors, radius, True)

    def build(ways: list[_Way], aliases: dict[int, int]) -> tuple[PathResult | None, str | None]:
        try:
            result = _spline(ways, min_radius)
        except PathError:
            return None, None
        for dropped, kept in aliases.items():
            result.node_s[dropped] = result.node_s[kept]
        samples = result.pieces[0].samples
        assert samples is not None
        return result, avoid.curve_clear(samples, ok_distance)

    plain_ways, plain_aliases = _dedupe([_copy_way(w) for w in waypoints])
    plain, near = build(plain_ways, plain_aliases)
    if plain is not None and near is None:
        return plain
    base = max(avoid.want, 3.0)
    best_near = near
    last_error: PathError | None = None
    for extra in (0.0, base, 2.5 * base):
        avoid.reset(extra)
        try:
            ways, aliases = _dedupe(_with_corners([_copy_way(w) for w in waypoints], "spline", avoid, radius, min_radius))
        except PathError as exc:
            last_error = exc
            continue
        if not avoid.used:
            break  # no leg needed a detour: more clearance cannot help
        result, near = build(ways, aliases)
        if result is None or near is not None:
            best_near = near or best_near
            continue
        for k in range(len(ways) - 2, 0, -1):  # drop the detour corners this curve does not need
            if not _is_detour_corner(ways[k]):
                continue
            trial = ways[:k] + ways[k + 1 :]
            shorter, still = build(trial, aliases)
            if shorter is not None and still is None:
                ways, result = trial, shorter
        result.warnings.extend(avoid.warnings)
        return result
    if plain is None:
        plain = _lay(anchors, "spline", radius, min_radius, None)
    if best_near:
        plain.warnings.append(
            f"曲線找不到不碰到「{best_near}」的平滑路徑（要保持線束半徑以上的距離），已改用不避障的曲線；請移動經過點或改用正交佈線"
        )
    elif last_error is not None:
        plain.warnings.append(f"避開零組件後的曲線無法成立（{last_error}），已改用不避障的曲線")
    return plain


def _copy_way(way: _Way) -> _Way:
    return _Way(way.pos.copy(), way.node, way.out_dir, way.in_dir, way.rigid_next, way.label)


# ---------------------------------------------------------------------------
# geometry builders


def path_samples(path: PathResult, max_step: float = 2.0) -> np.ndarray:
    """Points along the path, at most ``max_step`` mm apart on straight parts (for display and checks)."""
    out: list[np.ndarray] = [path.pieces[0].start]
    for piece in path.pieces:
        if piece.kind == "line":
            count = max(1, int(math.ceil(piece.length / max_step)))
            for k in range(1, count + 1):
                out.append(piece.start + (piece.end - piece.start) * (k / count))
        elif piece.kind == "arc":
            assert piece.mid is not None
            count = max(4, int(math.ceil(piece.length / max_step)))
            edge = cadquery.Edge.makeThreePointArc(
                cadquery.Vector(*map(float, piece.start)), cadquery.Vector(*map(float, piece.mid)),
                cadquery.Vector(*map(float, piece.end)),
            )
            for k in range(1, count + 1):
                out.append(np.array(_vec(edge.positionAt(k / count))))
        else:
            assert piece.samples is not None
            out.extend(piece.samples[1:])
    return np.array(out)


def path_to_wire(path: PathResult) -> cadquery.Wire:
    edges: list[cadquery.Edge] = []
    for piece in path.pieces:
        a = cadquery.Vector(*map(float, piece.start))
        b = cadquery.Vector(*map(float, piece.end))
        if piece.kind == "line":
            edges.append(cadquery.Edge.makeLine(a, b))
        elif piece.kind == "arc":
            assert piece.mid is not None
            edges.append(cadquery.Edge.makeThreePointArc(a, cadquery.Vector(*map(float, piece.mid)), b))
        else:
            assert path.spline_tangents is not None
            edges.append(_spline_edge(path.spline_points, *path.spline_tangents))
    return cadquery.Wire.assembleEdges(edges)


def route_solid(path: PathResult, diameter: float) -> cadquery.Shape:
    """The swept-circle body of a route: a circle of ``diameter`` swept along the path (kernel sweep)."""
    from shincad.kernel.sweep import sweep_faces

    if diameter <= 0:
        raise PathError("佈線的直徑必須大於 0")
    wire = path_to_wire(path)
    start = wire.startPoint()
    tangent = wire.tangentAt(0.0)
    circle = cadquery.Wire.makeCircle(diameter / 2.0, start, tangent)
    face = cadquery.Face.makeFromWires(circle)
    last: KernelError | None = None
    for orientation in ("follow_path", "frenet"):
        try:
            return sweep_faces([face], wire, transition="right", orientation=orientation)
        except KernelError as exc:
            last = exc
    raise PathError(f"無法掃出佈線實體：{last}")
