"""Geometry of drawing views: hidden-line removal, sections and detail views (cached per view definition)."""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

import cadquery

from shincad.drawing import geom2d
from shincad.drawing.model import item_by_id, resolve_frame, section_arrow, section_path, section_steps
from shincad.drawing.source import ModelSource, configured_source, exploded_source
from shincad.drawing.special_views import aligned_section_shape, apply_post, broken_out_shape, post_signature
from shincad.kernel.errors import KernelError
from shincad.kernel.hlr import Curve, Frame, hlr_project

__all__ = ["ViewGeometry", "clear_cache", "compute_view", "is_exploded", "view_configuration", "view_extent", "view_source"]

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
    #: Bend centre lines of a flat pattern view (view coordinates), drawn as thin centre lines.
    bend_lines: list[tuple[Vec2, Vec2]] = field(default_factory=list)
    #: A crop view with a polygon / spline profile shows only what lies inside this polygon (view coordinates).
    crop_polygon: list[Vec2] | None = None
    #: Cosmetic threads (ISO 6410): thin visible curves, and the ones hidden inside the part (dashed).
    threads: list[Curve] = field(default_factory=list)
    threads_hidden: list[Curve] = field(default_factory=list)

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


def view_configuration(drawing: dict[str, Any], view: dict[str, Any]) -> str:
    """The part configuration (組態) the view shows: its own ``configuration``, else its parent's (a derived view follows)."""
    seen = 0
    while view is not None and seen < 20:
        if view.get("configuration"):
            return str(view["configuration"])
        parent = view.get("parent")
        view = next((v for v in drawing.get("views", []) if v["id"] == parent), None) if parent else None  # type: ignore[assignment]
        seen += 1
    return ""


def view_source(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> ModelSource:
    """The model as ``view`` shows it: assembled, or exploded when the view asks for it; a part in the view's configuration."""
    if source.assembly is not None:
        return exploded_source(source) if is_exploded(drawing, view) else source
    return configured_source(source, view_configuration(drawing, view))


def view_key(drawing: dict[str, Any], view: dict[str, Any]) -> tuple:
    kind = view.get("kind", "model")
    frame = resolve_frame(drawing, view)
    base = (kind, _r(frame.eye), _r(frame.right), _r(frame.up), is_exploded(drawing, view), _broken_out_key(view))
    if view_configuration(drawing, view):
        base += (view_configuration(drawing, view),)
    if kind == "section":
        s = view["section"]
        return base + (
            tuple(_r(p) for p in section_path(s)), bool(s.get("flip")), bool(s.get("aligned")), view["parent"],
            view_key(drawing, item_by_id(drawing, "views", view["parent"])),
        )
    if kind == "detail":
        d = view["detail"]
        parent = item_by_id(drawing, "views", view["parent"])
        return base + (_r(d["center"]), round(float(d["radius"]), 6), view_key(drawing, parent), post_signature(parent))
    return base


def _broken_out_key(view: dict[str, Any]) -> tuple:
    """The 局部剖視 entries of a view as something hashable."""
    out = []
    for entry in view.get("broken_out") or []:
        profile = entry["profile"]
        out.append((
            round(float(entry["depth"]), 6), profile.get("kind"), tuple(map(float, profile.get("center", ()))), float(profile.get("radius", 0.0)),
            tuple(tuple(map(float, p)) for p in profile.get("pts", ())),
        ))
    return tuple(out)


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
) -> tuple[cadquery.Shape, list[tuple[Vec3, Vec3]], list[tuple[Vec3, Vec3]]]:
    """The model cut by the section, keeping the side the arrows point to.

    Returns the cut shape, the cutting planes ``(point, normal)`` (one for a plain section, one per cutting segment of
    an 偏移剖面) and the jog walls ``(point, direction along the wall's free edges)`` an offset section leaves.
    """
    path = section_path(section)
    arrow = section_arrow(section)
    normal = parent.direction_to_world(arrow)
    lo, hi = source.bbox
    size = math.dist(lo, hi) * 2.0 + 10.0
    if len(path) == 2:
        point = parent.to_world(path[0], origin)
        plane = cadquery.Plane(origin=cadquery.Vector(*point), xDir=cadquery.Vector(*parent.eye), normal=cadquery.Vector(*normal))
        half_space = cadquery.Workplane(plane).rect(size * 2, size * 2).extrude(size).val()
        planes = [(point, normal)]
        jogs: list[tuple[Vec3, Vec3]] = []
        region = half_space
    else:
        try:
            steps = section_steps(path, bool(section.get("flip")))
        except ValueError as exc:
            raise KernelError(str(exc)) from None
        x0, y0 = path[0]
        x1, y1 = path[1]
        length = math.hypot(x1 - x0, y1 - y0)
        d_view = ((x1 - x0) / length, (y1 - y0) / length)
        e_d = parent.direction_to_world(d_view)
        origin_w = parent.to_world(path[0], origin)
        depth = parent.eye if not section.get("flip") else (-parent.eye[0], -parent.eye[1], -parent.eye[2])
        reach = size * 4.0 + sum(math.dist(p, q) for p, q in zip(path, path[1:]))
        region = None
        planes = []
        for s0, s1, offset in steps:
            a0, a1 = max(s0, -reach), min(s1, reach)
            corner = tuple(origin_w[k] + e_d[k] * a0 + normal[k] * offset - depth[k] * size for k in range(3))
            plane = cadquery.Plane(origin=cadquery.Vector(*corner), xDir=cadquery.Vector(*e_d), normal=cadquery.Vector(*depth))
            box = cadquery.Workplane(plane).rect(a1 - a0, size, centered=False).extrude(size * 2).val()
            region = box if region is None else region.fuse(box)
            planes.append((tuple(origin_w[k] + normal[k] * offset for k in range(3)), normal))
        region = region.clean()  # type: ignore[union-attr]
        jogs = [(tuple(origin_w[k] + e_d[k] * steps[i][1] for k in range(3)), parent.eye) for i in range(len(steps) - 1)]
    cut = source.shape.intersect(region)  # type: ignore[union-attr]
    if cut is None or cut.isNull() or not cut.Solids():
        raise KernelError("剖面線沒有穿過模型，請把剖面線拉到模型上")
    return cut, planes, jogs  # type: ignore[return-value]


def _face_chains(cut: cadquery.Shape, planes: list[tuple[Vec3, Vec3]], frame: Frame, origin: Vec3) -> list[list[Vec2]]:
    chains: list[list[Vec2]] = []
    for face in cut.Faces():
        if face.geomType() != "PLANE":
            continue
        n = face.normalAt()
        c = face.Center()
        for point, normal in planes:
            if abs(n.x * normal[0] + n.y * normal[1] + n.z * normal[2]) < 0.9999:
                continue
            if abs((c.x - point[0]) * normal[0] + (c.y - point[1]) * normal[1] + (c.z - point[2]) * normal[2]) > 1e-3:
                continue
            for edge in face.Edges():
                count = 1 if edge.geomType() == "LINE" else 48
                chain = []
                for k in range(count + 1):
                    p = edge.positionAt(k / count)
                    chain.append(frame.to_view((p.x, p.y, p.z), origin))
                chains.append(chain)
            break
    return chains


def _drop_jog_lines(result, jogs: list[tuple[Vec3, Vec3]], frame: Frame, origin: Vec3, tol: float) -> None:  # type: ignore[no-untyped-def]
    """An offset section shows no line where the cutting plane jogs: drop the wall's edges seen end-on."""
    lines = []
    for point, direction in jogs:
        a = frame.to_view(point, origin)
        b = frame.to_view((point[0] + direction[0], point[1] + direction[1], point[2] + direction[2]), origin)
        if math.dist(a, b) > 1e-9:
            lines.append((a, b))
    if not lines:
        return

    def on_line(p: Vec2, a: Vec2, b: Vec2) -> bool:
        d = (b[0] - a[0], b[1] - a[1])
        n = math.hypot(*d)
        return abs(d[0] * (p[1] - a[1]) - d[1] * (p[0] - a[0])) / n <= tol

    for name in ("visible", "hidden", "tangent_visible", "tangent_hidden"):
        kept = []
        for curve in getattr(result, name):
            if curve[0] == "line" and any(on_line(curve[1], a, b) and on_line(curve[2], a, b) for a, b in lines):
                continue
            kept.append(curve)
        setattr(result, name, kept)


def compute_view(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> ViewGeometry:
    """The (cached) geometry of ``view`` with its crop and broken strips applied; a failure comes back as an empty
    geometry with ``error`` set."""
    base = _compute_base(drawing, view, source)
    signature = post_signature(view)
    if signature is None or base.error:
        return base
    key = ("post", source.key, view_key(drawing, view), signature)
    hit = _cache.get(key)
    if hit is not None:
        _cache.move_to_end(key)
        return hit
    try:
        result = apply_post(base, view)
    except Exception as exc:  # noqa: BLE001
        return ViewGeometry(base.frame, base.origin, error=f"裁剪或斷裂運算失敗：{exc}")
    _cache[key] = result
    while len(_cache) > _CACHE_LIMIT:
        _cache.popitem(last=False)
    return result


def _compute_base(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> ViewGeometry:
    frame = resolve_frame(drawing, view)
    key_source = source
    source = view_source(drawing, view, source)
    origin = source.center
    if view.get("kind") == "harness":
        return _harness_geometry(source, frame, origin)
    if view.get("kind") == "flat":
        return _flat_geometry(source, frame, origin)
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
            if view["section"].get("aligned"):
                cut, planes, jogs = aligned_section_shape(source.shape, parent_frame, view["section"], origin, math.dist(*source.bbox) * 2.0 + 10.0)
            else:
                cut, planes, jogs = _section_shape(source, parent_frame, view["section"], origin)
            result = hlr_project(cut, frame, origin, _deflection(source))
            _drop_jog_lines(result, jogs, frame, origin, max(1e-3, _deflection(source)))
            geometry = ViewGeometry(frame, origin, hatch_chains=_face_chains(cut, planes, frame, origin))
            _fill(geometry, result)
        elif view.get("broken_out"):
            cut = source.shape
            planes = []
            for entry in view["broken_out"]:
                cut, floor = broken_out_shape(cut, frame, origin, entry, source.bbox)
                planes.extend(floor)
            geometry = ViewGeometry(frame, origin, hatch_chains=_face_chains(cut, planes, frame, origin))
            _fill(geometry, hlr_project(cut, frame, origin, _deflection(source)))
            _add_threads(geometry, source)
        else:
            geometry = ViewGeometry(frame, origin)
            _fill(geometry, hlr_project(source.shape, frame, origin, _deflection(source)))
            _add_threads(geometry, source)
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


def _flat_geometry(source: ModelSource, frame: Frame, origin: Vec3) -> ViewGeometry:
    key = (source.key, "flat")
    hit = _cache.get(key)
    if hit is not None:
        return hit
    from shincad.drawing.flat_view import flat_geometry

    try:
        geometry = flat_geometry(source, frame, origin)
    except KernelError as exc:
        return ViewGeometry(frame, origin, error=str(exc))
    except Exception as exc:  # noqa: BLE001
        return ViewGeometry(frame, origin, error=f"平板型式運算失敗：{exc}")
    _cache[key] = geometry
    return geometry


def _add_threads(geometry: ViewGeometry, source: ModelSource) -> None:
    """The cosmetic threads of a part drawing (assemblies have none)."""
    if source.part is None:
        return
    from shincad.drawing.threads import thread_curves

    try:
        geometry.threads, geometry.threads_hidden = thread_curves(source.part, geometry.frame, geometry.origin3d)
    except Exception:  # noqa: BLE001  (a thread note must never take the view down)
        geometry.threads, geometry.threads_hidden = [], []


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
        threads=clipped(parent.threads, centre, radius),  # type: ignore[arg-type]
        threads_hidden=clipped(parent.threads_hidden, centre, radius),  # type: ignore[arg-type]
        hatch_chains=parent.hatch_chains,
        clip=(centre, radius),  # type: ignore[arg-type]
        offset=centre,  # type: ignore[arg-type]
    )
