"""「模型項目」: the dimensions of the part's sketches and extrudes, placed in the views they lie in."""

from __future__ import annotations

import math
from typing import Any

from shincad.core.params import ParameterError
from shincad.drawing import geom2d
from shincad.drawing.model import resolve_frame, view_scale
from shincad.drawing.source import ModelSource
from shincad.drawing.feature_dims import ViewContext, feature_items
from shincad.drawing.views import compute_view, view_key, view_source
from shincad.kernel.hlr import Frame
from shincad.sketch.features import effective_sketch_data
from shincad.sketch.model import Arc, Circle, Line, Point, Sketch

__all__ = ["auto_placement", "fresh_items", "model_dimensions", "ref_key", "VALUE_TYPES"]

Vec2 = tuple[float, float]
VALUE_TYPES = ("distance", "hdistance", "vdistance", "radius", "diameter", "angle", "edge_distance")
GAP_FIRST = 10.0  # paper mm between the view and the first dimension line
GAP_STEP = 7.0


def _evaluate(part, value) -> float | None:  # type: ignore[no-untyped-def]
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(part.params.evaluate(value))
        except (ParameterError, ArithmeticError, TypeError, ValueError):
            return None
    return None


def _xy(sketch: Sketch, pid: str) -> Vec2:
    point = sketch.get(pid)
    assert isinstance(point, Point)
    return (point.x, point.y)


def _line_ends(sketch: Sketch, line: Line) -> tuple[Vec2, Vec2]:
    return _xy(sketch, line.p1), _xy(sketch, line.p2)


def _circle_of(sketch: Sketch, entity: Circle | Arc) -> tuple[Vec2, float]:
    centre = _xy(sketch, entity.center)
    if isinstance(entity, Circle):
        return centre, entity.radius
    return centre, math.dist(centre, _xy(sketch, entity.start))


def _foot(p: Vec2, a: Vec2, b: Vec2) -> Vec2:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy or 1.0
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2
    return (a[0] + t * dx, a[1] + t * dy)


def ref_key(ref: dict[str, Any]) -> tuple:
    """Identity of a model item: its feature plus the sketch dimension / parameter / callout it comes from."""
    return (ref.get("feature"), ref.get("constraint") or ref.get("param") or ref.get("callout"))


def _centre_of(entity, sketch: Sketch) -> Vec2 | None:  # type: ignore[no-untyped-def]
    if isinstance(entity, Point):
        return (entity.x, entity.y)
    if isinstance(entity, (Circle, Arc)):
        return _circle_of(sketch, entity)[0]
    return None


def _edge_point(sketch: Sketch, entity, condition: str, toward: Vec2) -> Vec2:  # type: ignore[no-untyped-def]
    """The point of ``entity`` an edge_distance is measured from (centre, nearest or farthest edge, foot on a line)."""
    if isinstance(entity, Line):
        return _foot(toward, *_line_ends(sketch, entity))
    centre = _centre_of(entity, sketch)
    assert centre is not None
    if isinstance(entity, Point) or condition == "center":
        return centre
    radius = _circle_of(sketch, entity)[1]
    d = (toward[0] - centre[0], toward[1] - centre[1])
    n = math.hypot(*d) or 1.0
    sign = 1.0 if condition == "min" else -1.0
    return (centre[0] + sign * d[0] / n * radius, centre[1] + sign * d[1] / n * radius)


def _edge_distance_points(sketch: Sketch, constraint, entities) -> tuple[Vec2, Vec2] | None:  # type: ignore[no-untyped-def]
    e1, e2 = entities[0], entities[1]
    conds = tuple(constraint.conditions or ("", ""))
    c1, c2 = _centre_of(e1, sketch), _centre_of(e2, sketch)
    if c1 is not None and c2 is not None:
        return _edge_point(sketch, e1, conds[0], c2), _edge_point(sketch, e2, conds[1], c1)
    if c1 is not None and isinstance(e2, Line):
        a = _edge_point(sketch, e1, conds[0], _foot(c1, *_line_ends(sketch, e2)))
        return a, _foot(a, *_line_ends(sketch, e2))
    if c2 is not None and isinstance(e1, Line):
        b = _edge_point(sketch, e2, conds[1], _foot(c2, *_line_ends(sketch, e1)))
        return _foot(b, *_line_ends(sketch, e1)), b
    return None


def _constraint_dim(sketch: Sketch, constraint, to_view, axis_in_view) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    """One drawing dimension (pts in view coordinates, no placement yet) for a sketch dimension."""
    kind = constraint.type
    entities = [sketch.get(r) for r in constraint.refs]
    if kind in ("hdistance", "vdistance", "distance"):
        a = _xy(sketch, constraint.refs[0])
        second = entities[1]
        b = _xy(sketch, second.id) if isinstance(second, Point) else _foot(a, *_line_ends(sketch, second))  # type: ignore[arg-type]
        va, vb = to_view(a), to_view(b)
        dim_type = "aligned"
        if kind in ("hdistance", "vdistance"):
            ax = axis_in_view((1.0, 0.0) if kind == "hdistance" else (0.0, 1.0))
            if abs(abs(ax[0]) - 1.0) < 1e-6:
                dim_type = "horizontal"
            elif abs(abs(ax[1]) - 1.0) < 1e-6:
                dim_type = "vertical"
        return {"type": dim_type, "pts": [list(va), list(vb)]}
    if kind == "edge_distance":
        ends = _edge_distance_points(sketch, constraint, entities)
        if ends is None:
            return None
        va, vb = to_view(ends[0]), to_view(ends[1])
        dim_type = "horizontal" if abs(va[1] - vb[1]) < 1e-9 else "vertical" if abs(va[0] - vb[0]) < 1e-9 else "aligned"
        return {"type": dim_type, "pts": [list(va), list(vb)]}
    if kind in ("radius", "diameter"):
        entity = entities[0]
        if not isinstance(entity, (Circle, Arc)):
            return None
        centre, radius = _circle_of(sketch, entity)
        return {"type": kind, "pts": [list(to_view(centre))], "radius": radius}
    if kind == "angle":
        l1, l2 = entities
        if not isinstance(l1, Line) or not isinstance(l2, Line):
            return None
        (a1, a2), (b1, b2) = _line_ends(sketch, l1), _line_ends(sketch, l2)
        vertex = geom2d.line_intersection(a1, a2, b1, b2)
        if vertex is None:
            return None
        far1 = max((a1, a2), key=lambda p: math.dist(p, vertex))
        far2 = max((b1, b2), key=lambda p: math.dist(p, vertex))
        return {"type": "angle", "pts": [list(to_view(vertex)), list(to_view(far1)), list(to_view(far2))]}
    return None


def _sketch_dims(part, feature, frame: Frame, origin) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
    try:
        sketch = Sketch.from_dict(effective_sketch_data(feature.params, part.resolved.get(feature.id)))
    except Exception:  # noqa: BLE001  (a broken sketch has nothing to import)
        return []
    n = sketch.plane.normal
    if abs(abs(n[0] * frame.eye[0] + n[1] * frame.eye[1] + n[2] * frame.eye[2]) - 1.0) > 1e-6:
        return []

    def to_view(p: Vec2) -> Vec2:
        return frame.to_view(sketch.plane.to_3d(*p), origin)

    def axis_in_view(axis: Vec2) -> Vec2:
        world = (
            axis[0] * sketch.plane.x_dir[0] + axis[1] * sketch.plane.y_dir[0],
            axis[0] * sketch.plane.x_dir[1] + axis[1] * sketch.plane.y_dir[1],
            axis[0] * sketch.plane.x_dir[2] + axis[1] * sketch.plane.y_dir[2],
        )
        return frame.to_view(world, (0.0, 0.0, 0.0))

    out: list[dict[str, Any]] = []
    for constraint in sketch.constraints:
        if constraint.type not in VALUE_TYPES or constraint.reference:
            continue
        try:
            dim = _constraint_dim(sketch, constraint, to_view, axis_in_view)
        except Exception:  # noqa: BLE001
            dim = None
        if dim is not None:
            dim["ref"] = {"feature": feature.id, "constraint": constraint.id}
            out.append(dim)
    return out


def _extrude_dim(part, feature, frame: Frame, origin) -> dict[str, Any] | None:  # type: ignore[no-untyped-def]
    params = feature.params
    if params.get("end", "blind") != "blind" or params.get("thin") or params.get("mode", "add") != "add":
        return None  # (a pocket's depth is not imported: it usually repeats the thickness it cuts through)
    depth = _evaluate(part, params.get("depth"))
    owner = next((f for f in part.features if f.id == params.get("sketch")), None)
    if depth is None or depth <= 0 or owner is None:
        return None
    try:
        sketch = Sketch.from_dict(effective_sketch_data(owner.params, part.resolved.get(owner.id)))
    except Exception:  # noqa: BLE001
        return None
    n = sketch.plane.normal
    if abs(n[0] * frame.eye[0] + n[1] * frame.eye[1] + n[2] * frame.eye[2]) > 1e-6:
        return None  # the depth direction is not in this view's plane
    box = sketch.bounding_box()
    corner = (box[0], box[1]) if box else (0.0, 0.0)
    sign = -1.0 if params.get("reverse") else 1.0
    p0 = sketch.plane.to_3d(*corner)
    p1 = (p0[0] + n[0] * sign * depth, p0[1] + n[1] * sign * depth, p0[2] + n[2] * sign * depth)
    a, b = frame.to_view(p0, origin), frame.to_view(p1, origin)
    if math.dist(a, b) < 1e-6:
        return None
    kind = "horizontal" if abs(a[1] - b[1]) < 1e-6 else "vertical" if abs(a[0] - b[0]) < 1e-6 else "aligned"
    return {"type": kind, "pts": [list(a), list(b)], "ref": {"feature": feature.id, "param": "depth"}}


def auto_placement(
    dim: dict[str, Any], box: tuple[float, float, float, float], scale: float, stacks: dict[str, int]
) -> list[float]:
    """Where the dimension line / text goes: outside the view, stacked so that dimensions do not overlap."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    kind = dim["type"]
    pts = dim["pts"]

    def gap(side: str) -> float:
        k = stacks.get(side, 0)
        stacks[side] = k + 1
        return (GAP_FIRST + GAP_STEP * k) / scale

    if kind == "horizontal":
        mid_y = (pts[0][1] + pts[1][1]) / 2
        up = mid_y >= cy
        return [(pts[0][0] + pts[1][0]) / 2, box[3] + gap("top") if up else box[1] - gap("bottom")]
    if kind == "vertical":
        mid_x = (pts[0][0] + pts[1][0]) / 2
        right = mid_x >= cx
        return [box[2] + gap("right") if right else box[0] - gap("left"), (pts[0][1] + pts[1][1]) / 2]
    if kind == "aligned":
        a, b = pts
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        d = (b[0] - a[0], b[1] - a[1])
        length = math.hypot(*d) or 1.0
        n = (-d[1] / length, d[0] / length)
        if (mid[0] - cx) * n[0] + (mid[1] - cy) * n[1] < 0:
            n = (-n[0], -n[1])
        off = gap("aligned")
        return [mid[0] + n[0] * off, mid[1] + n[1] * off]
    if kind in ("diameter", "radius", "callout"):
        c = pts[0]
        r = float(dim.get("radius") or 0.0)
        away = (dim.get("ref") or {}).get("callout") in ("fillet", "chamfer", "draft")
        ux, uy = c[0] - cx, c[1] - cy
        if away and math.hypot(ux, uy) > 1e-9:  # a corner feature: the text goes out of the part, away from its middle
            n = math.hypot(ux, uy)
            reach = r + 10.0 / scale
            return [c[0] + ux / n * reach, c[1] + uy / n * reach]
        k = stacks.get("circ", 0)
        stacks["circ"] = k + 1
        ang = math.radians(45.0 + 40.0 * k)
        reach = r + 10.0 / scale
        return [c[0] + reach * math.cos(ang), c[1] + reach * math.sin(ang)]
    v = pts[0]
    far = max(math.dist(v, pts[1]), math.dist(v, pts[2]))
    mid_dir = ((pts[1][0] - v[0]) / (math.dist(v, pts[1]) or 1) + (pts[2][0] - v[0]) / (math.dist(v, pts[2]) or 1),
               (pts[1][1] - v[1]) / (math.dist(v, pts[1]) or 1) + (pts[2][1] - v[1]) / (math.dist(v, pts[2]) or 1))
    n = math.hypot(*mid_dir) or 1.0
    reach = far * 0.7 + 4.0 / scale
    return [v[0] + mid_dir[0] / n * reach, v[1] + mid_dir[1] / n * reach]


def _contexts(drawing: dict[str, Any], source: ModelSource):  # type: ignore[no-untyped-def]
    def contexts(view: dict[str, Any]) -> ViewContext | None:
        if view.get("kind") not in ("model", "projected"):
            return None
        geometry = compute_view(drawing, view, source)
        if geometry.error:
            return None
        return ViewContext(view, resolve_frame(drawing, view), source.center, geometry)

    return contexts


def _view_dimensions(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource, *, once: bool) -> list[dict[str, Any]]:
    source = view_source(drawing, view, source)  # the part in the view's configuration
    part = source.part
    frame = resolve_frame(drawing, view)
    origin = source.center
    dims: list[dict[str, Any]] = []
    for feature in part.features:
        if feature.suppressed or part.statuses.get(feature.id) is None or part.statuses[feature.id].state != "ok":
            continue
        if feature.type == "sketch":
            dims.extend(_sketch_dims(part, feature, frame, origin))
        elif feature.type == "extrude":
            dim = _extrude_dim(part, feature, frame, origin)
            if dim is not None:
                dims.append(dim)
    dims.extend(feature_items(drawing, view, source, _contexts(drawing, source), once=once))
    return dims


def model_dimensions(
    drawing: dict[str, Any], view: dict[str, Any], source: ModelSource, *, once: bool = True
) -> list[dict[str, Any]]:
    """Dimension dicts (type, pts, radius, ref, placement; no id) for ``view``; empty without a part.

    Sketch dimensions and extrude depths go in every view whose plane they lie in; hole, fillet, chamfer, shell and
    draft items (``feature_dims``) only in the first view that shows them true size (unless ``once`` is False).
    """
    source = view_source(drawing, view, source)
    part = source.part
    if part is None or view.get("kind") not in ("model", "projected"):
        return []
    geometry = compute_view(drawing, view, source)
    box = geometry.bbox() if not geometry.error else None
    if box is None:
        return []
    scale = view_scale(drawing, view)
    dims = _view_dimensions(drawing, view, source, once=once)
    stacks: dict[str, int] = {}
    for dim in dims:
        dim["placement"] = auto_placement(dim, box, scale, stacks)
    return dims


def fresh_items(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> dict[tuple, dict[str, Any]]:
    """The model items of ``view`` as the current model gives them, by ``ref_key`` (cached per loaded model)."""
    if source.part is None:
        return {}
    signature = tuple(
        (v["id"], view_key(drawing, v)) for v in drawing.get("views", []) if v.get("kind") in ("model", "projected", "section", "detail")
    )
    cache = source.cache.setdefault("fresh", {})
    key = (signature, view["id"])
    if key not in cache:
        if len(cache) > 64:
            cache.clear()
        cache[key] = {ref_key(d["ref"]): d for d in _view_dimensions(drawing, view, source, once=False)}
    return cache[key]
