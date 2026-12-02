"""「模型項目」: the dimensions of the part's sketches and extrudes, placed in the views they lie in."""

from __future__ import annotations

import math
from typing import Any

from shincad.core.params import ParameterError
from shincad.drawing import geom2d
from shincad.drawing.model import resolve_frame, view_scale
from shincad.drawing.source import ModelSource
from shincad.drawing.views import compute_view
from shincad.kernel.hlr import Frame
from shincad.sketch.features import effective_sketch_data
from shincad.sketch.model import Arc, Circle, Line, Point, Sketch

__all__ = ["auto_placement", "model_dimensions", "VALUE_TYPES"]

Vec2 = tuple[float, float]
VALUE_TYPES = ("distance", "hdistance", "vdistance", "radius", "diameter", "angle")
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
    if kind in ("diameter", "radius"):
        c = pts[0]
        k = stacks.get("circ", 0)
        stacks["circ"] = k + 1
        ang = math.radians(45.0 + 40.0 * k)
        reach = dim["radius"] + 10.0 / scale
        return [c[0] + reach * math.cos(ang), c[1] + reach * math.sin(ang)]
    v = pts[0]
    far = max(math.dist(v, pts[1]), math.dist(v, pts[2]))
    mid_dir = ((pts[1][0] - v[0]) / (math.dist(v, pts[1]) or 1) + (pts[2][0] - v[0]) / (math.dist(v, pts[2]) or 1),
               (pts[1][1] - v[1]) / (math.dist(v, pts[1]) or 1) + (pts[2][1] - v[1]) / (math.dist(v, pts[2]) or 1))
    n = math.hypot(*mid_dir) or 1.0
    reach = far * 0.7 + 4.0 / scale
    return [v[0] + mid_dir[0] / n * reach, v[1] + mid_dir[1] / n * reach]


def model_dimensions(drawing: dict[str, Any], view: dict[str, Any], source: ModelSource) -> list[dict[str, Any]]:
    """Dimension dicts (type, pts, radius, ref, placement; no id) for ``view``; empty without a part."""
    part = source.part
    if part is None or view.get("kind") not in ("model", "projected"):
        return []
    frame = resolve_frame(drawing, view)
    origin = source.center
    geometry = compute_view(drawing, view, source)
    box = geometry.bbox() if not geometry.error else None
    if box is None:
        return []
    scale = view_scale(drawing, view)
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
    stacks: dict[str, int] = {}
    for dim in dims:
        dim["placement"] = auto_placement(dim, box, scale, stacks)
    return dims
