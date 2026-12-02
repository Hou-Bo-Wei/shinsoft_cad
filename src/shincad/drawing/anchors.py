"""Persistent references from drawing dimensions (and centre marks) to the model geometry (重新吸附).

A dimension point that lies on a model vertex, a circle centre or a model *edge* is stored as an *anchor*: a persistent
edge reference (``kernel.references.edge_reference``, a selector spec that survives a rebuild) plus which part of that
edge is meant:

* ``end``: the end of the edge lying in direction ``dir``;
* ``center``: the centre (and radius) of a circular edge;
* ``line``: the whole straight edge, with ``dir`` telling which end is the head.

``attach["mode"]`` says how the anchors make up the dimension points: absent = one anchor per point (the two ends of one
edge for an edge length); ``distance`` = a point (or an edge parallel to the second one) and the foot on the second edge;
``angle`` = two edges, their intersection and their far ends. On an assembly drawing an anchor also names the
``component`` (the reference is made on that part's own shape and moved by the component's current pose; ``dir`` is in
the part's coordinates). On every render the anchors are resolved against the current model and the dimension follows
it; when one cannot be found the dimension is 懸置 (dangling) and keeps its last known position.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from shincad.drawing import geom2d
from shincad.drawing.source import ModelSource
from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.kernel.hlr import Frame
from shincad.kernel.topology import EdgeInfo, get_edge, list_edges

__all__ = [
    "Dangling",
    "attach_circle",
    "attach_edges",
    "attach_length",
    "attach_points",
    "find_line_anchor",
    "resolve_anchor",
    "resolve_attach",
]

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
Anchor = dict[str, Any]

_RESOLVE_LIMIT = 4000
_PARALLEL = 1e-3  # sine of the angle under which two view lines count as parallel


class Dangling(Exception):
    """A reference cannot be found any more; the message is user-facing (zh-TW)."""


@dataclass
class _Body:
    comp: str | None  # assembly component id, None for a part drawing
    pose: Any  # 4x4 numpy array of the component, None for a part
    shape: Any  # the part's own shape (the one the references are made on)
    edges: list["_Edge"]


@dataclass
class _Edge:
    body: _Body
    info: EdgeInfo  # in the part's coordinates
    centre: Vec3 | None  # centre of a circular edge, part coordinates
    start: Vec3  # world coordinates
    end: Vec3
    mid: Vec3
    wcentre: Vec3 | None


def _xp(pose: Any, p: Vec3) -> Vec3:
    if pose is None:
        return p
    return (
        pose[0][0] * p[0] + pose[0][1] * p[1] + pose[0][2] * p[2] + pose[0][3],
        pose[1][0] * p[0] + pose[1][1] * p[1] + pose[1][2] * p[2] + pose[1][3],
        pose[2][0] * p[0] + pose[2][1] * p[1] + pose[2][2] * p[2] + pose[2][3],
    )


def _world_dir_to_local(pose: Any, d: Vec3) -> Vec3:
    if pose is None:
        return d
    return (  # R^T d
        pose[0][0] * d[0] + pose[1][0] * d[1] + pose[2][0] * d[2],
        pose[0][1] * d[0] + pose[1][1] * d[1] + pose[2][1] * d[2],
        pose[0][2] * d[0] + pose[1][2] * d[1] + pose[2][2] * d[2],
    )


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _unit3(v: Vec3) -> Vec3 | None:
    n = math.sqrt(_dot(v, v))
    return None if n < 1e-9 else (v[0] / n, v[1] / n, v[2] / n)


def _local_edges(source: ModelSource, key: str | None, shape: Any) -> list[tuple[EdgeInfo, Vec3 | None]]:
    cache: dict = source.cache.setdefault("local_edges", {})
    if key not in cache:
        table: list[tuple[EdgeInfo, Vec3 | None]] = []
        for info in list_edges(shape):
            centre: Vec3 | None = None
            if info.curve_type == "circle":
                try:
                    c = get_edge(shape, info.index).arcCenter()
                    centre = (c.x, c.y, c.z)
                except Exception:  # noqa: BLE001
                    centre = None
            table.append((info, centre))
        cache[key] = table
    return cache[key]


def _make_body(source: ModelSource, comp: str | None, shape: Any, pose: Any) -> _Body:
    body = _Body(comp, pose, shape, [])
    for info, centre in _local_edges(source, comp, shape):
        body.edges.append(
            _Edge(body, info, centre, _xp(pose, info.start), _xp(pose, info.end), _xp(pose, info.center), _xp(pose, centre) if centre else None)
        )
    return body


def _bodies(source: ModelSource) -> list[_Body]:
    bodies = source.cache.get("bodies")
    if bodies is None:
        bodies = []
        if source.assembly is not None:
            local = source.cache.get("local_shapes", {})
            for comp in source.components:
                shape = local.get(comp.id)
                if shape is not None and comp.pose is not None:
                    bodies.append(_make_body(source, comp.id, shape, comp.pose))
        elif source.shape is not None and source.part is not None:
            bodies.append(_make_body(source, None, source.shape, None))
        source.cache["bodies"] = bodies
    return bodies


def _all_edges(source: ModelSource) -> list[_Edge]:
    return [edge for body in _bodies(source) for edge in body.edges]


def _tolerance(source: ModelSource) -> float:
    lo, hi = source.bbox
    return max(0.005, 2e-4 * math.dist(lo, hi))


def _spec(edge: _Edge) -> Anchor | None:
    try:
        spec = refs.edge_reference(edge.body.shape, edge.info.index)
    except (KernelError, AssertionError):
        return None
    anchor: Anchor = {"edge": spec}
    if edge.body.comp is not None:
        anchor["component"] = edge.body.comp
    return anchor


def _usable(source: ModelSource) -> bool:
    return source.shape is not None and (source.part is not None or source.assembly is not None)


def _end_anchor(edge: _Edge, at_world: Vec3, other_world: Vec3) -> Anchor | None:
    anchor = _spec(edge)
    d = _unit3(_sub(at_world, other_world))
    if anchor is None or d is None:
        return None
    anchor.update({"at": "end", "dir": list(_world_dir_to_local(edge.body.pose, d))})
    return anchor


def find_point_anchor(source: ModelSource, frame: Frame, point: Vec2) -> Anchor | None:
    """The anchor of the model vertex (edge end) or circle centre seen at ``point`` of a view, or None."""
    if not _usable(source):
        return None
    origin = source.center
    tol = _tolerance(source)
    best: tuple | None = None
    for edge in _all_edges(source):
        info = edge.info
        options: list[tuple[str, Vec3, Vec3 | None]] = []
        if info.curve_type == "line" or math.dist(edge.start, edge.end) > 1e-9:
            options.append(("end", edge.start, edge.end))
            options.append(("end", edge.end, edge.start))
        if edge.wcentre is not None:
            options.append(("center", edge.wcentre, None))
        for at, p3, other in options:
            if math.dist(frame.to_view(p3, origin), point) > tol:
                continue
            score = (len(info.face_indices) == 2, round(_dot(p3, frame.eye), 6), info.curve_type == "line")
            if best is None or score > best[0]:
                best = (score, edge, at, p3, other)
    if best is None:
        return None
    _score, edge, at, p3, other = best
    if at == "center":
        anchor = _spec(edge)
        if anchor is not None:
            anchor["at"] = "center"
        return anchor
    return _end_anchor(edge, p3, other) if other is not None else None


def find_circle_anchor(source: ModelSource, frame: Frame, centre: Vec2, radius: float) -> Anchor | None:
    """The anchor of the circular edge of ``radius`` whose centre is seen at ``centre`` (face-on to the view)."""
    if not _usable(source):
        return None
    origin = source.center
    tol = _tolerance(source)
    best: tuple | None = None
    for edge in _all_edges(source):
        info = edge.info
        if edge.wcentre is None or info.radius is None or abs(info.radius - radius) > max(tol, 1e-4 * radius):
            continue
        if math.dist(frame.to_view(edge.wcentre, origin), centre) > tol:
            continue
        score = (len(info.face_indices) == 2, round(_dot(edge.wcentre, frame.eye), 6))
        if best is None or score > best[0]:
            best = (score, edge)
    if best is None:
        return None
    anchor = _spec(best[1])
    if anchor is not None:
        anchor["at"] = "center"
    return anchor


def _unit2(v: Vec2) -> Vec2:
    n = math.hypot(*v)
    return (v[0] / n, v[1] / n) if n > 1e-12 else (1.0, 0.0)


def _cross2(a: Vec2, b: Vec2) -> float:
    return a[0] * b[1] - a[1] * b[0]


def find_line_anchor(
    source: ModelSource,
    frame: Frame,
    pts: list[Vec2],
    *,
    direction: Vec2 | None = None,
    accept: Callable[[Vec2], bool] | None = None,
) -> tuple[Anchor, Vec2, Vec2] | None:
    """The straight model edge every point of ``pts`` lies on in the view, as ``(anchor, tail, head)`` (view coordinates).

    ``direction`` (view vector) makes the head the end the edge points to that way (the edge must be parallel to it);
    ``accept`` gets the unit view direction of a candidate edge and can veto it.
    """
    if not _usable(source):
        return None
    origin = source.center
    tol = _tolerance(source)
    best: tuple | None = None
    for edge in _all_edges(source):
        if edge.info.curve_type != "line":
            continue
        a = frame.to_view(edge.start, origin)
        b = frame.to_view(edge.end, origin)
        length = math.dist(a, b)
        if length < 2 * tol:
            continue  # seen end-on
        u = _unit2((b[0] - a[0], b[1] - a[1]))
        if direction is not None and abs(_cross2(u, _unit2(direction))) > _PARALLEL:
            continue
        if accept is not None and not accept(u):
            continue
        if any(abs(_cross2(u, (p[0] - a[0], p[1] - a[1]))) > tol or not -tol <= (p[0] - a[0]) * u[0] + (p[1] - a[1]) * u[1] <= length + tol for p in pts):
            continue
        score = (len(edge.info.face_indices) == 2, round(_dot(edge.mid, frame.eye), 6), round(length, 6))
        if best is None or score > best[0]:
            best = (score, edge, a, b, u)
    if best is None:
        return None
    _score, edge, a, b, u = best
    sign = 1.0 if direction is None or (u[0] * direction[0] + u[1] * direction[1]) >= 0 else -1.0
    d = _unit3(_sub(edge.end, edge.start))
    anchor = _spec(edge)
    if d is None or anchor is None:
        return None
    anchor.update({"at": "line", "dir": list(_world_dir_to_local(edge.body.pose, (d[0] * sign, d[1] * sign, d[2] * sign)))})
    return (anchor, a, b) if sign > 0 else (anchor, b, a)


def attach_length(source: ModelSource, frame: Frame, a: Vec2, b: Vec2) -> list[Anchor] | None:
    """Both end anchors on the one straight edge whose ends are seen at ``a`` and ``b`` (a length stays tied to its edge)."""
    origin = source.center
    tol = _tolerance(source)
    best: tuple | None = None
    for edge in _all_edges(source):
        if edge.info.curve_type != "line":
            continue
        s, e = frame.to_view(edge.start, origin), frame.to_view(edge.end, origin)
        if math.dist(s, a) <= tol and math.dist(e, b) <= tol:
            first, second = edge.start, edge.end
        elif math.dist(e, a) <= tol and math.dist(s, b) <= tol:
            first, second = edge.end, edge.start
        else:
            continue
        score = (len(edge.info.face_indices) == 2, round(_dot(edge.mid, frame.eye), 6))
        if best is None or score > best[0]:
            best = (score, edge, first, second)
    if best is None:
        return None
    _score, edge, first, second = best
    one, two = _end_anchor(edge, first, second), _end_anchor(edge, second, first)
    return [one, two] if one is not None and two is not None else None


def attach_points(source: ModelSource, frame: Frame, pts: list[Vec2]) -> list[Anchor] | None:
    """Anchors for every point, or None unless all of them lie on model vertices / circle centres."""
    anchors: list[Anchor] = []
    for p in pts:
        anchor = find_point_anchor(source, frame, (p[0], p[1]))
        if anchor is None:
            return None
        anchors.append(anchor)
    return anchors


def attach_circle(source: ModelSource, frame: Frame, centre: Vec2, radius: float) -> Anchor | None:
    return find_circle_anchor(source, frame, centre, radius)


def attach_edges(source: ModelSource, frame: Frame, kind: str, pts: list[Vec2]) -> dict[str, Any] | None:
    """An ``attach`` record tying a dimension whose points are *not* on vertices to the model edges they lie on, or None.

    Two points whose second one is the foot of the perpendicular on a straight edge: the distance between that edge and
    an edge parallel to it through the first point (or the first point itself when it is a vertex). Three points of an
    angle: the two edges through the far points (the vertex may be virtual, i.e. where the edges would meet).
    """
    if not _usable(source):
        return None
    if kind in ("horizontal", "vertical", "aligned") and len(pts) == 2:
        p0, p1 = (pts[0][0], pts[0][1]), (pts[1][0], pts[1][1])
        gap = (p1[0] - p0[0], p1[1] - p0[1])
        if math.hypot(*gap) < 1e-9:
            return None
        across = _unit2(gap)
        second = find_line_anchor(source, frame, [p1], accept=lambda u: abs(u[0] * across[0] + u[1] * across[1]) <= _PARALLEL)
        if second is None:
            return None
        _anchor_b, b0, b1 = second
        first = find_line_anchor(source, frame, [p0], accept=lambda u: abs(_cross2(u, _unit2((b1[0] - b0[0], b1[1] - b0[1])))) <= _PARALLEL)
        first_anchor = first[0] if first is not None else find_point_anchor(source, frame, p0)
        if first_anchor is None:
            return None
        return {"mode": "distance", "anchors": [first_anchor, second[0]]}
    if kind == "angle" and len(pts) == 3:
        v = (pts[0][0], pts[0][1])
        found = []
        for p in pts[1:]:
            far = (p[0], p[1])
            arm = (far[0] - v[0], far[1] - v[1])
            if math.hypot(*arm) < 1e-9:
                return None
            hit = find_line_anchor(source, frame, [far], direction=arm)
            if hit is None:
                return None
            found.append(hit)
        (_a1, a_tail, a_head), (_a2, b_tail, b_head) = found
        if geom2d.line_intersection(a_tail, a_head, b_tail, b_head) is None:
            return None
        return {"mode": "angle", "anchors": [found[0][0], found[1][0]]}
    return None


# -- resolving -------------------------------------------------------------------------------------------------------


def _resolve_edge(source: ModelSource, anchor: Anchor) -> _Edge:
    comp = anchor.get("component")
    body = next((b for b in _bodies(source) if b.comp == comp), None)
    if body is None:
        raise Dangling("所參照的零組件已不存在（被刪除、抑制或零件檔無法讀取）")
    cache: dict = source.cache.setdefault("resolved", {})
    key = json.dumps([comp, anchor["edge"]], sort_keys=True)
    if key not in cache:
        if len(cache) > _RESOLVE_LIMIT:
            cache.clear()
        try:
            cache[key] = refs.resolve_edge_reference(body.shape, anchor["edge"])
        except KernelError:
            cache[key] = None
    index = cache[key]
    if index is None or index >= len(body.edges):
        raise Dangling("所參照的模型邊（或頂點）已不存在，可能被上游特徵的變更移除")
    return body.edges[index]


def _head_tail(edge: _Edge, anchor: Anchor) -> tuple[Vec3, Vec3]:
    """``(tail, head)`` of a straight edge in world coordinates: the head is the end in direction ``dir``."""
    d = anchor.get("dir") or (1.0, 0.0, 0.0)
    ls, le = edge.info.start, edge.info.end
    along = _dot(_sub(le, ls), (d[0], d[1], d[2]))
    if abs(along) < 1e-9:
        raise Dangling("所參照的邊已縮成一點")
    return (edge.start, edge.end) if along > 0 else (edge.end, edge.start)


def resolve_anchor(source: ModelSource, anchor: Anchor) -> tuple[Vec3, float | None]:
    """The current 3D point of ``anchor`` (and the radius for a circle centre); ``Dangling`` when it is gone."""
    edge = _resolve_edge(source, anchor)
    if anchor["at"] == "center":
        if edge.wcentre is None or edge.info.radius is None:
            raise Dangling("所參照的圓形邊已不存在")
        return edge.wcentre, edge.info.radius
    tail, head = _head_tail(edge, anchor)
    return head, None


def _line_in_view(source: ModelSource, frame: Frame, anchor: Anchor) -> tuple[Vec2, Vec2]:
    tail, head = _head_tail(_resolve_edge(source, anchor), anchor)
    origin = source.center
    return frame.to_view(tail, origin), frame.to_view(head, origin)


def _point_in_view(source: ModelSource, frame: Frame, anchor: Anchor) -> Vec2:
    if anchor["at"] == "line":
        tail, head = _line_in_view(source, frame, anchor)
        return ((tail[0] + head[0]) / 2, (tail[1] + head[1]) / 2)
    p3, _r = resolve_anchor(source, anchor)
    return frame.to_view(p3, source.center)


def resolve_attach(source: ModelSource, frame: Frame, attach: dict[str, Any]) -> tuple[list[Vec2], float | None]:
    """View coordinates of every point an ``attach`` record stands for (and the circle radius, if any)."""
    if not _usable(source):
        raise Dangling("找不到模型")
    anchors = attach.get("anchors", [])
    mode = attach.get("mode")
    if mode == "distance":
        first, second = anchors
        p = _point_in_view(source, frame, first)
        a, b = _line_in_view(source, frame, second)
        u = _unit2((b[0] - a[0], b[1] - a[1]))
        if math.dist(a, b) < 1e-9:
            raise Dangling("所參照的邊已縮成一點")
        t = (p[0] - a[0]) * u[0] + (p[1] - a[1]) * u[1]
        return [p, (a[0] + t * u[0], a[1] + t * u[1])], None
    if mode == "angle":
        a_tail, a_head = _line_in_view(source, frame, anchors[0])
        b_tail, b_head = _line_in_view(source, frame, anchors[1])
        vertex = geom2d.line_intersection(a_tail, a_head, b_tail, b_head)
        if vertex is None:
            raise Dangling("兩條邊已平行，角度不存在")
        return [vertex, a_head, b_head], None
    pts: list[Vec2] = []
    radius: float | None = None
    for anchor in anchors:
        if anchor["at"] == "line":
            pts.append(_point_in_view(source, frame, anchor))
            continue
        p3, r = resolve_anchor(source, anchor)
        pts.append(frame.to_view(p3, source.center))
        if r is not None:
            radius = r
    return pts, radius
