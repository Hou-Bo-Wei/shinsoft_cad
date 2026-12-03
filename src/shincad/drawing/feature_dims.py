"""「模型項目」 of the dress-up features: hole callouts, fillet radii, chamfers, shell thickness and draft angles.

Every item is found from what the feature did to the solid (``Part.traces``: the shape before and after it), so it also
works for holes made by a pattern and keeps working after the part is edited. An item is only offered in a view where
the geometry is seen true size and is visible.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from OCP.BRepAdaptor import BRepAdaptor_Surface

from shincad.drawing import geom2d
from shincad.kernel import patterns
from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.kernel.hlr import Frame
from shincad.kernel.topology import list_faces

__all__ = ["ViewContext", "feature_items", "fmt"]

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
_PATTERNS = ("linear_pattern", "circular_pattern", "mirror")
_TOL = 0.02  # mm in view coordinates


def fmt(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


@dataclass
class ViewContext:
    view: dict[str, Any]
    frame: Frame
    origin: Vec3
    geometry: Any  # ViewGeometry

    def to_view(self, p: Vec3) -> Vec2:
        return self.frame.to_view(p, self.origin)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _evaluate(part, value) -> float | None:  # type: ignore[no-untyped-def]
    from shincad.drawing.model_items import _evaluate as evaluate

    return evaluate(part, value)


def _visible_curves(ctx: ViewContext):  # type: ignore[no-untyped-def]
    return ctx.geometry.visible


def _round_curve_at(ctx: ViewContext, centre: Vec2, lo: float, hi: float) -> float | None:
    """Radius of the largest visible circle / arc centred at ``centre`` with a radius in [lo, hi]."""
    found: float | None = None
    for curve in _visible_curves(ctx):
        if curve[0] in ("circle", "arc") and math.dist(curve[1], centre) <= _TOL and lo - _TOL <= curve[2] <= hi + _TOL:
            found = max(found or 0.0, curve[2])
    return found


def _on_visible_line(ctx: ViewContext, point: Vec2) -> bool:
    return any(c[0] == "line" and geom2d.dist_point_curve(point, c) <= _TOL for c in _visible_curves(ctx))


# ---------------------------------------------------------------------------------------------------------------------
# holes


def _centroids(shape) -> list[Vec3]:  # type: ignore[no-untyped-def]
    if shape is None:
        return []
    out = []
    for solid in shape.Solids():
        c = solid.Center()
        out.append((c.x, c.y, c.z))
    return out


def _hole_info(source, part, feature) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    cache = source.cache.setdefault("holes", {})
    if feature.id in cache:
        return cache[feature.id]
    cache[feature.id] = info = _compute_hole(part, feature)
    return info


def _compute_hole(part, feature) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    from shincad.core.solid_features import HOLE_SIZES, hole_thread_spec
    from shincad.kernel.thread_data import ThreadError

    params = feature.params
    trace = part.traces.get(feature.id)
    face_ref = params.get("face")
    if trace is None or trace[0] is None or not isinstance(face_ref, dict):
        return None
    before, after = trace
    try:
        axis = refs.face_plane_frame(before, refs.resolve_face_reference(before, face_ref.get("selector"))).normal
        centres = _centroids(patterns.feature_delta(before, after).removed)
        for other in part.features:
            if other.type not in _PATTERNS or other.id not in part.traces or other.suppressed:
                continue
            if other.params.get("target", "features") != "features" or feature.id not in (other.params.get("features") or []):
                continue
            centres += _centroids(patterns.feature_delta(*part.traces[other.id]).removed)
    except KernelError:
        return None
    if not centres:
        return None
    size = HOLE_SIZES.get(params["size"]) if params.get("size") else None
    try:
        thread = hole_thread_spec(params)
    except ThreadError:
        thread = None
    default_diameter = thread.tap_drill if thread else (size.clearance if size else None)
    diameter = _evaluate(part, params.get("diameter")) if "diameter" in params else default_diameter
    if not diameter:
        return None
    hole_type = params.get("hole_type", "simple")
    through = params.get("end") == "through_all"
    depth = _evaluate(part, params.get("depth")) or 0.0
    if thread is not None:
        # tapped hole: the thread note first (M6x1.0 ▽12 / M6x1.0 貫穿), then the tap drill
        thread_depth = _evaluate(part, params.get("thread_depth")) if "thread_depth" in params else 0.8 * depth
        lines = [f"{thread.designation} " + ("貫穿" if through else f"▽{fmt(min(thread_depth or 0.0, depth))}")]
        if not through:
            lines.append(f"Ø{fmt(diameter)} ▽{fmt(depth)}")
    else:
        lines = [f"Ø{fmt(diameter)} " + ("通孔" if through else f"▽{fmt(depth)}")]
    outer = diameter
    if hole_type == "counterbore":
        cd = _evaluate(part, params.get("cbore_diameter")) if "cbore_diameter" in params else (size.cbore_diameter if size else None)
        ch = _evaluate(part, params.get("cbore_depth")) if "cbore_depth" in params else (size.cbore_depth if size else None)
        if cd and ch:
            lines.append(f"柱孔 Ø{fmt(cd)} ▽{fmt(ch)}")
            outer = cd
    elif hole_type == "countersink":
        cd = _evaluate(part, params.get("csk_diameter")) if "csk_diameter" in params else (size.csk_diameter if size else None)
        if cd:
            lines.append(f"錐孔 Ø{fmt(cd)} x {fmt(_evaluate(part, params.get('csk_angle')) or 90.0)}°")
            outer = cd
    return {"axis": axis, "centres": centres, "diameter": diameter, "outer": outer, "lines": lines}


def _hole_item(source, part, feature, ctx: ViewContext) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    info = _hole_info(source, part, feature)
    if info is None or abs(_dot(info["axis"], ctx.frame.eye)) < 1.0 - 1e-6:
        return None
    for c3 in info["centres"]:
        centre = ctx.to_view(c3)
        radius = _round_curve_at(ctx, centre, info["diameter"] / 2, info["outer"] / 2)
        if radius is None:
            continue
        lines = list(info["lines"])
        if len(info["centres"]) > 1:
            lines[0] = f"{len(info['centres'])}X {lines[0]}"
        return {"type": "callout", "pts": [list(centre)], "radius": radius, "lines": lines, "ref": {"feature": feature.id, "callout": "hole"}}
    return None


# ---------------------------------------------------------------------------------------------------------------------
# cosmetic threads


def _thread_item(source, part, feature, ctx: ViewContext) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    """Callout of a cosmetic thread in the view that looks along its axis: ``M6x1.0-6g ▽8``."""
    data = part.resolved.get(feature.id)
    if not isinstance(data, dict) or data.get("kind") != "thread_mark":
        return None
    if abs(_dot(tuple(data["axis"]), ctx.frame.eye)) < 1.0 - 1e-6:
        return None
    centre = ctx.to_view(tuple(data["origin"]))
    low = float(data["minor"]) / 2 - (0.6 if data["internal"] else 0.0)
    radius = _round_curve_at(ctx, centre, low, float(data["major"]) / 2)
    if radius is None:
        return None
    text = f"{data['label']} ▽{fmt(float(data['length']))}"
    return {"type": "callout", "pts": [list(centre)], "radius": radius, "lines": [text], "ref": {"feature": feature.id, "callout": "thread"}}


# ---------------------------------------------------------------------------------------------------------------------
# fillets


def _cylinders(shape) -> list[tuple[Vec3, Vec3, float]]:  # type: ignore[no-untyped-def]
    """(axis point, axis direction, radius) of every cylindrical face."""
    out = []
    for face in shape.Faces():
        if face.geomType() != "CYLINDER":
            continue
        cyl = BRepAdaptor_Surface(face.wrapped, True).Cylinder()
        loc, d = cyl.Axis().Location(), cyl.Axis().Direction()
        out.append(((loc.X(), loc.Y(), loc.Z()), (d.X(), d.Y(), d.Z()), float(cyl.Radius())))
    return out


def _same_cylinder(a: tuple[Vec3, Vec3, float], b: tuple[Vec3, Vec3, float]) -> bool:
    if abs(a[2] - b[2]) > 1e-6 or abs(abs(_dot(a[1], b[1])) - 1.0) > 1e-6:
        return False
    w = (b[0][0] - a[0][0], b[0][1] - a[0][1], b[0][2] - a[0][2])
    along = _dot(w, a[1])
    return math.sqrt(max(0.0, _dot(w, w) - along * along)) < 1e-6


def _fillet_item(source, part, feature, ctx: ViewContext) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    trace = part.traces.get(feature.id)
    radius = _evaluate(part, feature.params.get("radius"))
    if trace is None or trace[0] is None or not radius:
        return None
    cache = source.cache.setdefault("fillets", {})
    if feature.id not in cache:
        before = _cylinders(trace[0])
        cache[feature.id] = [c for c in _cylinders(trace[1]) if abs(c[2] - radius) < 1e-6 and not any(_same_cylinder(c, b) for b in before)]
    for point, axis, _r in cache[feature.id]:
        if abs(_dot(axis, ctx.frame.eye)) < 1.0 - 1e-6:
            continue
        centre = ctx.to_view(point)
        if _round_curve_at(ctx, centre, radius, radius) is not None:
            return {"type": "radius", "pts": [list(centre)], "radius": radius, "ref": {"feature": feature.id, "callout": "fillet"}}
    return None


# ---------------------------------------------------------------------------------------------------------------------
# chamfers


def _plane_key(face) -> tuple[Vec3, float]:  # type: ignore[no-untyped-def]
    n = face.normalAt()
    c = face.Center()
    return (n.x, n.y, n.z), n.x * c.x + n.y * c.y + n.z * c.z


def _new_planes(before, after) -> list:  # type: ignore[no-untyped-def]
    """Planar faces of ``after`` whose plane no face of ``before`` lies in."""
    old = [_plane_key(f) for f in before.Faces() if f.geomType() == "PLANE"]
    fresh = []
    for face in after.Faces():
        if face.geomType() != "PLANE":
            continue
        n, offset = _plane_key(face)
        if not any(abs(abs(_dot(n, m)) - 1.0) < 1e-7 and abs(offset * _dot(n, m) - o) < 1e-5 for m, o in old):
            fresh.append(face)
    return fresh


def _longest_line_direction(face) -> Vec3 | None:  # type: ignore[no-untyped-def]
    best: tuple[float, Vec3] | None = None
    for edge in face.Edges():
        if edge.geomType() != "LINE":
            continue
        a, b = edge.startPoint(), edge.endPoint()
        length = edge.Length()
        if best is None or length > best[0]:
            best = (length, ((b.x - a.x) / length, (b.y - a.y) / length, (b.z - a.z) / length))
    return best[1] if best else None


def _chamfer_text(part, feature) -> str:  # type: ignore[no-untyped-def]
    params = feature.params
    d = _evaluate(part, params.get("distance")) or 0.0
    if params.get("mode", "distance") == "angle_distance":
        angle = _evaluate(part, params.get("angle")) if "angle" in params else 45.0
        return f"C{fmt(d)}" if abs((angle or 45.0) - 45.0) < 1e-9 else f"{fmt(d)} x {fmt(angle or 45.0)}°"
    d2 = _evaluate(part, params.get("distance2")) if "distance2" in params else None
    if d2 is None or abs(d2 - d) < 1e-9:
        return f"C{fmt(d)}"
    return f"{fmt(d)} x {fmt(d2)}"


def _chamfer_item(source, part, feature, ctx: ViewContext) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    trace = part.traces.get(feature.id)
    if trace is None or trace[0] is None:
        return None
    cache = source.cache.setdefault("chamfers", {})
    if feature.id not in cache:
        found = []
        for face in _new_planes(trace[0], trace[1]):
            direction = _longest_line_direction(face)
            c = face.Center()
            if direction is not None:
                found.append((direction, (c.x, c.y, c.z)))
        cache[feature.id] = found
    for direction, centre3 in cache[feature.id]:
        if abs(_dot(direction, ctx.frame.eye)) < 1.0 - 1e-6:
            continue
        target = ctx.to_view(centre3)
        if _on_visible_line(ctx, target):
            return {"type": "callout", "pts": [list(target)], "radius": 0.0, "lines": [_chamfer_text(part, feature)], "ref": {"feature": feature.id, "callout": "chamfer"}}
    return None


# ---------------------------------------------------------------------------------------------------------------------
# shell thickness, draft angle


def _shell_item(source, part, feature, ctx: ViewContext) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    trace = part.traces.get(feature.id)
    thickness = _evaluate(part, feature.params.get("thickness"))
    faces = feature.params.get("faces") or []
    if trace is None or trace[0] is None or not thickness or not faces or not isinstance(faces[0], dict):
        return None
    before, after = trace
    try:
        frame = refs.face_plane_frame(before, refs.resolve_face_reference(before, faces[0].get("selector")))
    except KernelError:
        return None
    normal = frame.normal
    if abs(_dot(normal, ctx.frame.eye)) < 1.0 - 1e-6:
        return None
    offset = _dot(normal, frame.origin)
    best: tuple[float, Vec2] | None = None
    for face in after.Faces():
        if face.geomType() != "PLANE" or abs(abs(_dot(_plane_key(face)[0], normal)) - 1.0) > 1e-7:
            continue
        if abs(_dot(normal, (face.Center().x, face.Center().y, face.Center().z)) - offset) > 1e-5:
            continue
        for edge in face.Edges():
            if edge.geomType() != "LINE":
                continue
            a, b = ctx.to_view((edge.startPoint().x, edge.startPoint().y, edge.startPoint().z)), ctx.to_view((edge.endPoint().x, edge.endPoint().y, edge.endPoint().z))
            if abs(a[0] - b[0]) > 1e-6 or abs(a[1] - b[1]) < 1e-6:
                continue  # only edges that run vertically in the view
            if best is None or a[0] > best[0]:
                best = (a[0], ((a[0]), (a[1] + b[1]) / 2))
    if best is None:
        return None
    x, y = best[1]
    return {"type": "horizontal", "pts": [[x, y], [x - thickness, y]], "ref": {"feature": feature.id, "callout": "shell"}}


def _draft_item(source, part, feature, ctx: ViewContext) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    trace = part.traces.get(feature.id)
    angle = _evaluate(part, feature.params.get("angle"))
    faces = feature.params.get("faces") or []
    if trace is None or trace[0] is None or not angle or not faces or not isinstance(faces[0], dict):
        return None
    before, after = trace
    try:
        index = refs.resolve_face_reference(before, faces[0].get("selector"))
        old_centre = list_faces(before)[index].center
    except KernelError:
        return None
    candidates = [f for f in after.Faces() if f.geomType() == "PLANE"]
    if not candidates:
        return None
    face = min(candidates, key=lambda f: math.dist((f.Center().x, f.Center().y, f.Center().z), old_centre))
    if abs(_dot(_plane_key(face)[0], ctx.frame.eye)) > 1e-6:
        return None
    c = face.Center()
    target = ctx.to_view((c.x, c.y, c.z))
    if not _on_visible_line(ctx, target):
        return None
    return {"type": "callout", "pts": [list(target)], "radius": 0.0, "lines": [f"拔模 {fmt(angle)}°"], "ref": {"feature": feature.id, "callout": "draft"}}


# ---------------------------------------------------------------------------------------------------------------------
# revolve angle


def _revolve_geometry(part, feature) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    """Axis (point, direction), the direction of the profile away from it and its reach, for a one-way partial revolve."""
    from shincad.sketch.features import effective_sketch_data
    from shincad.sketch.model import Sketch

    params = feature.params
    angle = _evaluate(part, params.get("angle")) if "angle" in params else 360.0
    owner = next((f for f in part.features if f.id == params.get("sketch")), None)
    if owner is None or angle is None or not 0.0 < angle < 180.0 or params.get("direction", "one_way") != "one_way" or params.get("thin"):
        return None
    sketch = Sketch.from_dict(effective_sketch_data(owner.params, part.resolved.get(owner.id)))
    ref = params.get("axis")
    if isinstance(ref, dict) and ref.get("kind") == "sketch_line":
        line = sketch.entities.get(ref.get("line"))
    elif ref is None:
        candidates = [item for item in sketch.lines if item.construction and not sketch.is_external(item.id)]
        line = candidates[0] if len(candidates) == 1 else None
    else:
        return None  # an axis taken from the model: not handled
    if line is None or type(line).__name__ != "Line":
        return None
    a, b = sketch.get(line.p1), sketch.get(line.p2)
    p, q = sketch.plane.to_3d(a.x, a.y), sketch.plane.to_3d(b.x, b.y)
    d = (q[0] - p[0], q[1] - p[1], q[2] - p[2])
    n = math.sqrt(_dot(d, d))
    if n < 1e-9:
        return None
    d = (d[0] / n, d[1] / n, d[2] / n)
    if params.get("reverse"):
        d = (-d[0], -d[1], -d[2])
    box = sketch.bounding_box()
    if box is None:
        return None
    mid = sketch.plane.to_3d((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    rel = (mid[0] - p[0], mid[1] - p[1], mid[2] - p[2])
    along = _dot(rel, d)
    e = (rel[0] - along * d[0], rel[1] - along * d[1], rel[2] - along * d[2])
    reach = math.sqrt(_dot(e, e))
    if reach < 1e-9:
        return None
    e = (e[0] / reach, e[1] / reach, e[2] / reach)
    corners = [sketch.plane.to_3d(x, y) for x in (box[0], box[2]) for y in (box[1], box[3])]
    length = max(math.dist(c, tuple(p[i] + d[i] * _dot((c[0] - p[0], c[1] - p[1], c[2] - p[2]), d) for i in range(3))) for c in corners)
    return {"point": p, "axis": d, "profile": e, "length": max(length, 1.0), "angle": angle}


def _revolve_item(source, part, feature, ctx: ViewContext) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    info = _revolve_geometry(part, feature)
    if info is None or abs(_dot(info["axis"], ctx.frame.eye)) < 1.0 - 1e-6:
        return None
    d, e, p, length, angle = info["axis"], info["profile"], info["point"], info["length"], info["angle"]
    theta = math.radians(angle)
    cross = (d[1] * e[2] - d[2] * e[1], d[2] * e[0] - d[0] * e[2], d[0] * e[1] - d[1] * e[0])
    swept = tuple(e[i] * math.cos(theta) + cross[i] * math.sin(theta) for i in range(3))
    vertex = ctx.to_view(p)
    far1 = ctx.to_view(tuple(p[i] + e[i] * length for i in range(3)))  # type: ignore[arg-type]
    far2 = ctx.to_view(tuple(p[i] + swept[i] * length for i in range(3)))  # type: ignore[arg-type]
    return {"type": "angle", "pts": [list(vertex), list(far1), list(far2)], "ref": {"feature": feature.id, "callout": "revolve"}}


# ---------------------------------------------------------------------------------------------------------------------

_BUILDERS: dict[str, Callable[..., dict[str, Any] | None]] = {
    "hole": _hole_item,
    "cosmetic_thread": _thread_item,
    "fillet": _fillet_item,
    "chamfer": _chamfer_item,
    "shell": _shell_item,
    "draft": _draft_item,
    "revolve": _revolve_item,
}


def feature_items(
    drawing: dict[str, Any], view: dict[str, Any], source, contexts: Callable[[dict[str, Any]], ViewContext | None], *, once: bool  # type: ignore[no-untyped-def]
) -> list[dict[str, Any]]:
    """Items of the dress-up features for ``view``; with ``once`` only those whose first suitable view is this one."""
    part = source.part
    mine = contexts(view)
    if mine is None:
        return []
    others = []
    if once:
        for other in drawing.get("views", []):
            if other["id"] == view["id"]:
                break
            ctx = contexts(other)
            if ctx is not None:
                others.append(ctx)
    items: list[dict[str, Any]] = []
    for feature in part.features:
        build = _BUILDERS.get(feature.type)
        status = part.statuses.get(feature.id)
        if build is None or feature.suppressed or status is None or status.state != "ok":
            continue
        try:
            item = build(source, part, feature, mine)
            if item is not None and once and any(build(source, part, feature, o) is not None for o in others):
                item = None
        except (KernelError, ArithmeticError):
            item = None
        if item is not None:
            items.append(item)
    return items
