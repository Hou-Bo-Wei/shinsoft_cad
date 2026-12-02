"""Geometry of drawing views: hidden-line removal, sections and detail views (cached per view definition)."""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

import cadquery

from shincad.drawing import geom2d
from shincad.drawing.model import item_by_id, resolve_frame, section_arrow
from shincad.drawing.source import ModelSource, exploded_source
from shincad.kernel.errors import KernelError
from shincad.kernel.hlr import Curve, Frame, hlr_project

__all__ = ["ViewGeometry", "clear_cache", "compute_view", "is_exploded", "view_extent", "view_source"]

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]


@dataclass
class ViewGeometry:
    frame: Frame
    origin3d: Vec3
    visible: list[Curve] = field(default_factory=list)
    hidden: list[Curve] = field(default_factory=list)
    tangent_visible: list[Curve] = field(default_factory=list)
    tangent_hidden: list[Curve] = field(default_factory=list)
    #: Boundary chains of the cut faces of a section view (view coordinates), for hatching.
    hatch_chains: list[list[Vec2]] = field(default_factory=list)
    #: A detail view shows only what lies inside this circle (view coordinates of the parent).
    clip: tuple[Vec2, float] | None = None
    #: Text placed in the view: (position, text, angle in degrees); used by the flattened harness.
    labels: list[tuple[Vec2, str, float]] = field(default_factory=list)
    #: View coordinates that sit at the view's reference point on the sheet (a detail view: the circle centre).
    offset: Vec2 = (0.0, 0.0)
    error: str = ""

    def curves(self, *, hidden: bool = False, tangent: bool = False) -> list[Curve]:
        out = list(self.visible)
        if tangent:
            out += self.tangent_visible
        if hidden:
            out += self.hidden
            if tangent:
                out += self.tangent_hidden
        return out

    def bbox(self, *, hidden: bool = False) -> tuple[float, float, float, float] | None:
        return geom2d.bbox_of(self.curves(hidden=hidden))


_cache: "OrderedDict[tuple, ViewGeometry]" = OrderedDict()
_CACHE_LIMIT = 48


def clear_cache() -> None:
    _cache.clear()


def _r(values) -> tuple:  # type: ignore[no-untyped-def]
    return tuple(round(float(v), 6) for v in values)


def is_exploded(drawing: dict[str, Any], view: dict[str, Any]) -> bool:
    """Whether the view shows the assembly in its exploded state (a derived view follows its parent)."""
    seen = 0
    while view is not None and seen < 20:
        if view.get("exploded"):
            return True
        parent = view.get("parent")
        view = next((v for v in drawing.get("views", []) if v["id"] == parent), None) if parent else None  # type: ignore[assignment]
        seen += 1
    return False


def view_source(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> ModelSource:
    """The model as ``view`` shows it: assembled, or exploded when the view asks for it."""
    return exploded_source(source) if source.assembly is not None and is_exploded(drawing, view) else source


def view_key(drawing: dict[str, Any], view: dict[str, Any]) -> tuple:
    kind = view.get("kind", "model")
    frame = resolve_frame(drawing, view)
    base = (kind, _r(frame.eye), _r(frame.right), _r(frame.up), is_exploded(drawing, view))
    if kind == "section":
        s = view["section"]
        return base + (_r(s["p1"]), _r(s["p2"]), bool(s.get("flip")), view["parent"], view_key(drawing, item_by_id(drawing, "views", view["parent"])))
    if kind == "detail":
        d = view["detail"]
        return base + (_r(d["center"]), round(float(d["radius"]), 6), view_key(drawing, item_by_id(drawing, "views", view["parent"])))
    return base


def view_extent(source: ModelSource, frame: Frame) -> tuple[float, float]:
    """Width and height of the model's bounding box seen along ``frame`` (before any hidden-line run)."""
    lo, hi = source.bbox
    origin = source.center
    xs: list[float] = []
    ys: list[float] = []
    for ix in (lo[0], hi[0]):
        for iy in (lo[1], hi[1]):
            for iz in (lo[2], hi[2]):
                x, y = frame.to_view((ix, iy, iz), origin)
                xs.append(x)
                ys.append(y)
    return (max(xs) - min(xs), max(ys) - min(ys))


def _deflection(source: ModelSource) -> float:
    lo, hi = source.bbox
    diag = math.dist(lo, hi)
    return min(0.1, max(0.005, diag * 0.0002))


def _section_shape(
    source: ModelSource, parent: Frame, section: dict[str, Any], origin: Vec3
) -> tuple[cadquery.Shape, Vec3, Vec3]:
    """The model cut by the section plane, keeping the side the arrows point to; plus plane point and normal."""
    point = parent.to_world(tuple(section["p1"]), origin)  # type: ignore[arg-type]
    normal = parent.direction_to_world(section_arrow(section))
    lo, hi = source.bbox
    size = math.dist(lo, hi) * 2.0 + 10.0
    plane = cadquery.Plane(origin=cadquery.Vector(*point), xDir=cadquery.Vector(*parent.eye), normal=cadquery.Vector(*normal))
    half_space = cadquery.Workplane(plane).rect(size * 2, size * 2).extrude(size).val()
    cut = source.shape.intersect(half_space)  # type: ignore[union-attr]
    if cut is None or cut.isNull() or not cut.Solids():
        raise KernelError("剖面線沒有穿過模型，請把剖面線拉到模型上")
    return cut, point, normal


def _face_chains(cut: cadquery.Shape, point: Vec3, normal: Vec3, frame: Frame, origin: Vec3) -> list[list[Vec2]]:
    chains: list[list[Vec2]] = []
    for face in cut.Faces():
        if face.geomType() != "PLANE":
            continue
        n = face.normalAt()
        if abs(n.x * normal[0] + n.y * normal[1] + n.z * normal[2]) < 0.9999:
            continue
        c = face.Center()
        if abs((c.x - point[0]) * normal[0] + (c.y - point[1]) * normal[1] + (c.z - point[2]) * normal[2]) > 1e-3:
            continue
        for edge in face.Edges():
            count = 1 if edge.geomType() == "LINE" else 48
            chain = []
            for k in range(count + 1):
                p = edge.positionAt(k / count)
                chain.append(frame.to_view((p.x, p.y, p.z), origin))
            chains.append(chain)
    return chains


def compute_view(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> ViewGeometry:
    """The (cached) geometry of ``view``; a failure comes back as an empty geometry with ``error`` set."""
    frame = resolve_frame(drawing, view)
    key_source = source
    source = view_source(drawing, view, source)
    origin = source.center
    if view.get("kind") == "harness":
        return _harness_geometry(source, frame, origin)
    if source.shape is None:
        return ViewGeometry(frame, origin, error=source.error or "沒有模型")
    key = (key_source.key, view_key(drawing, view))
    hit = _cache.get(key)
    if hit is not None:
        _cache.move_to_end(key)
        return hit
    kind = view.get("kind", "model")
    try:
        if kind == "detail":
            geometry = _detail_geometry(drawing, view, source, frame, origin)
        elif kind == "section":
            parent_frame = resolve_frame(drawing, item_by_id(drawing, "views", view["parent"]))
            cut, point, normal = _section_shape(source, parent_frame, view["section"], origin)
            result = hlr_project(cut, frame, origin, _deflection(source))
            geometry = ViewGeometry(frame, origin, hatch_chains=_face_chains(cut, point, normal, frame, origin))
            _fill(geometry, result)
        else:
            geometry = ViewGeometry(frame, origin)
            _fill(geometry, hlr_project(source.shape, frame, origin, _deflection(source)))
    except KernelError as exc:
        return ViewGeometry(frame, origin, error=str(exc))
    except Exception as exc:  # noqa: BLE001  (never let one view take the whole drawing down)
        return ViewGeometry(frame, origin, error=f"視圖運算失敗：{exc}")
    _cache[key] = geometry
    while len(_cache) > _CACHE_LIMIT:
        _cache.popitem(last=False)
    return geometry


def _harness_geometry(source: ModelSource, frame: Frame, origin: Vec3) -> ViewGeometry:
    key = (source.key, "harness")
    hit = _cache.get(key)
    if hit is not None:
        return hit
    from shincad.drawing.harness import flat_harness

    try:
        geometry = flat_harness(source, frame, origin)
    except KernelError as exc:
        return ViewGeometry(frame, origin, error=str(exc))
    except Exception as exc:  # noqa: BLE001
        return ViewGeometry(frame, origin, error=f"攤平佈線失敗：{exc}")
    _cache[key] = geometry
    return geometry


def _fill(geometry: ViewGeometry, result) -> None:  # type: ignore[no-untyped-def]
    visible = result.visible
    geometry.visible = visible
    geometry.hidden = geom2d.subtract_overlaps(result.hidden, visible)
    geometry.tangent_visible = result.tangent_visible
    geometry.tangent_hidden = geom2d.subtract_overlaps(result.tangent_hidden, visible)


def _detail_geometry(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource, frame: Frame, origin: Vec3) -> ViewGeometry:
    parent = compute_view(drawing, item_by_id(drawing, "views", view["parent"]), source)
    if parent.error:
        raise KernelError(parent.error)
    centre = tuple(view["detail"]["center"])
    radius = float(view["detail"]["radius"])
    clipped = geom2d.clip_curves_to_circle
    return ViewGeometry(
        frame,
        origin,
        visible=clipped(parent.visible, centre, radius),  # type: ignore[arg-type]
        hidden=clipped(parent.hidden, centre, radius),  # type: ignore[arg-type]
        tangent_visible=clipped(parent.tangent_visible, centre, radius),  # type: ignore[arg-type]
        tangent_hidden=clipped(parent.tangent_hidden, centre, radius),  # type: ignore[arg-type]
        hatch_chains=parent.hatch_chains,
        clip=(centre, radius),  # type: ignore[arg-type]
        offset=centre,  # type: ignore[arg-type]
    )
