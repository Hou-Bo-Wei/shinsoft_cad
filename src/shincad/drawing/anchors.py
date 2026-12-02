"""Persistent references from drawing dimensions (and centre marks) to the model geometry (重新吸附).

A dimension point that lies on a model vertex or circle centre is stored as an *anchor*: a persistent edge reference
(``kernel.references.edge_reference``, a selector spec that survives a rebuild) plus which part of that edge is meant
(``end``: the end of the edge lying in direction ``dir``; ``center``: the centre of a circular edge). On every render
the anchors are resolved against the current model and the dimension follows it; when one cannot be found the
dimension is 懸置 (dangling) and keeps its last known position.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

from shincad.drawing.source import ModelSource
from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.kernel.hlr import Frame
from shincad.kernel.topology import EdgeInfo, get_edge, list_edges

__all__ = ["Dangling", "attach_circle", "attach_points", "resolve_anchor", "resolve_attach"]

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
Anchor = dict[str, Any]

_RESOLVE_LIMIT = 4000


class Dangling(Exception):
    """A reference cannot be found any more; the message is user-facing (zh-TW)."""


@dataclass
class _EdgeRec:
    info: EdgeInfo
    center: Vec3 | None  # centre of a circular edge


def _table(source: ModelSource) -> list[_EdgeRec]:
    table = source.cache.get("edges")
    if table is None:
        shape = source.shape
        table = []
        for info in list_edges(shape):  # type: ignore[arg-type]
            centre: Vec3 | None = None
            if info.curve_type == "circle":
                try:
                    c = get_edge(shape, info.index).arcCenter()  # type: ignore[arg-type]
                    centre = (c.x, c.y, c.z)
                except Exception:  # noqa: BLE001
                    centre = None
            table.append(_EdgeRec(info, centre))
        source.cache["edges"] = table
    return table


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _tolerance(source: ModelSource) -> float:
    lo, hi = source.bbox
    return max(0.005, 2e-4 * math.dist(lo, hi))


def _edge_ref(source: ModelSource, index: int) -> dict | None:
    try:
        return refs.edge_reference(source.shape, index)  # type: ignore[arg-type]
    except (KernelError, AssertionError):
        return None


def find_point_anchor(source: ModelSource, frame: Frame, point: Vec2) -> Anchor | None:
    """The anchor of the model vertex (edge end) or circle centre seen at ``point`` of a view, or None."""
    if source.shape is None or source.part is None:
        return None
    origin = source.center
    tol = _tolerance(source)
    best: tuple | None = None
    for rec in _table(source):
        info = rec.info
        options: list[tuple[str, Vec3, Vec3 | None]] = []
        if info.curve_type == "line" or math.dist(info.start, info.end) > 1e-9:
            options.append(("end", info.start, info.end))
            options.append(("end", info.end, info.start))
        if rec.center is not None:
            options.append(("center", rec.center, None))
        for at, p3, other in options:
            if math.dist(frame.to_view(p3, origin), point) > tol:
                continue
            score = (len(info.face_indices) == 2, round(_dot(p3, frame.eye), 6), info.curve_type == "line")
            if best is None or score > best[0]:
                best = (score, info, at, p3, other)
    if best is None:
        return None
    _score, info, at, p3, other = best
    spec = _edge_ref(source, info.index)
    if spec is None:
        return None
    anchor: Anchor = {"edge": spec, "at": at}
    if at == "end" and other is not None:
        d = (p3[0] - other[0], p3[1] - other[1], p3[2] - other[2])
        n = math.sqrt(_dot(d, d))
        if n < 1e-9:
            return None
        anchor["dir"] = [d[0] / n, d[1] / n, d[2] / n]
    return anchor


def find_circle_anchor(source: ModelSource, frame: Frame, centre: Vec2, radius: float) -> Anchor | None:
    """The anchor of the circular edge of ``radius`` whose centre is seen at ``centre`` (face-on to the view)."""
    if source.shape is None or source.part is None:
        return None
    origin = source.center
    tol = _tolerance(source)
    best: tuple | None = None
    for rec in _table(source):
        info = rec.info
        if rec.center is None or info.radius is None or abs(info.radius - radius) > max(tol, 1e-4 * radius):
            continue
        if math.dist(frame.to_view(rec.center, origin), centre) > tol:
            continue
        score = (len(info.face_indices) == 2, round(_dot(rec.center, frame.eye), 6))
        if best is None or score > best[0]:
            best = (score, info)
    if best is None:
        return None
    spec = _edge_ref(source, best[1].index)
    return {"edge": spec, "at": "center"} if spec is not None else None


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


def _resolve_edge(source: ModelSource, spec: dict) -> int:
    cache: dict = source.cache.setdefault("resolved", {})
    key = json.dumps(spec, sort_keys=True)
    if key not in cache:
        if len(cache) > _RESOLVE_LIMIT:
            cache.clear()
        try:
            cache[key] = refs.resolve_edge_reference(source.shape, spec)
        except KernelError:
            cache[key] = None
    index = cache[key]
    if index is None:
        raise Dangling("所參照的模型邊（或頂點）已不存在，可能被上游特徵的變更移除")
    return index


def resolve_anchor(source: ModelSource, anchor: Anchor) -> tuple[Vec3, float | None]:
    """The current 3D point of ``anchor`` (and the radius for a circle centre); ``Dangling`` when it is gone."""
    index = _resolve_edge(source, anchor["edge"])
    rec = _table(source)[index]
    if anchor["at"] == "center":
        if rec.center is None or rec.info.radius is None:
            raise Dangling("所參照的圓形邊已不存在")
        return rec.center, rec.info.radius
    start, end = rec.info.start, rec.info.end
    d = anchor.get("dir") or (1.0, 0.0, 0.0)
    along = _dot((end[0] - start[0], end[1] - start[1], end[2] - start[2]), (d[0], d[1], d[2]))
    if abs(along) < 1e-9:
        raise Dangling("所參照的邊已縮成一點")
    return (end if along > 0 else start), None


def resolve_attach(source: ModelSource, frame: Frame, attach: dict[str, Any]) -> tuple[list[Vec2], float | None]:
    """View coordinates of every anchor of an ``attach`` record (and the circle radius, if any)."""
    if source.shape is None or source.part is None:
        raise Dangling("找不到模型")
    origin = source.center
    pts: list[Vec2] = []
    radius: float | None = None
    for anchor in attach.get("anchors", []):
        p3, r = resolve_anchor(source, anchor)
        pts.append(frame.to_view(p3, origin))
        if r is not None:
            radius = r
    return pts, radius
