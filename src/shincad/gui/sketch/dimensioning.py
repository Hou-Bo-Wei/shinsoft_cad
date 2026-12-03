"""Smart-dimension inference, measurement and drawing layout (pure, no Qt/VTK).

``make_spec`` decides what a pick means (and, from where the cursor is, which
variant of it), ``measure``/``shown_value`` read the current value, and
``layout`` turns a dimension into polylines, arrowheads and a text position for
the renderer. Everything is in sketch millimetres; sizes that must look constant
on screen (arrowheads, gaps) are given in pixels times ``mm_per_px``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from shincad.core.units import DocUnits, format_angle, format_length
from shincad.gui.sketch.geometry2d import (
    Vec2,
    arc_polyline,
    dist,
    point_line_distance,
    point_segment_distance,
    xy,
)
from shincad.sketch.model import Arc, Circle, Constraint, Line, Point, Sketch

VALUE_TYPES = ("distance", "hdistance", "vdistance", "angle", "radius", "diameter", "edge_distance")
#: Two lines closer than this to parallel get a distance instead of an angle.
PARALLEL_TOLERANCE_DEG = 0.1

TYPE_LABELS = {
    "distance": "距離",
    "hdistance": "水平距離",
    "vdistance": "垂直距離",
    "angle": "角度",
    "radius": "半徑",
    "diameter": "直徑",
    "edge_distance": "距離",
}
UNITS = {"edge_distance": "mm", "distance": "mm", "hdistance": "mm", "vdistance": "mm", "angle": "度", "radius": "mm", "diameter": "mm"}

ARROW_PX = 10.0
EXT_GAP_PX = 2.0
EXT_OVERSHOOT_PX = 4.0
DEFAULT_OFFSET_PX = 26.0
TEXT_LIFT_PX = 10.0
CHAR_PX = 7.0
_EPS = 1e-9


class DimensionError(ValueError):
    """The picked entities cannot be dimensioned (message is zh-TW, user facing)."""


@dataclass(frozen=True)
class DimensionSpec:
    type: str
    refs: tuple[str, ...]
    #: Current measurement in the unit shown to the user (mm or degrees).
    value: float
    #: Where the dimension is (to be) placed; ``None`` means the automatic position.
    placement: Vec2 | None = None
    #: edge_distance only: how each ref is measured ("center" / "min" / "max" for a circle or arc, "" otherwise).
    conditions: tuple[str, ...] | None = None

    @property
    def title(self) -> str:
        return TYPE_LABELS[self.type]


@dataclass(frozen=True)
class DimShape:
    """Drawing of one dimension: thin lines, arrowheads and the value text."""

    lines: tuple[tuple[Vec2, ...], ...]
    #: (tip, unit direction the arrow points to)
    arrows: tuple[tuple[Vec2, Vec2], ...]
    arrow_size: float
    text: str
    text_pos: Vec2
    #: Half the text width in mm, for hit testing.
    text_half_width: float


# -- small vector helpers -----------------------------------------------------------------


def _sub(a: Vec2, b: Vec2) -> Vec2:
    return (a[0] - b[0], a[1] - b[1])


def _add(a: Vec2, b: Vec2) -> Vec2:
    return (a[0] + b[0], a[1] + b[1])


def _mul(a: Vec2, k: float) -> Vec2:
    return (a[0] * k, a[1] * k)


def _dot(a: Vec2, b: Vec2) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _cross(a: Vec2, b: Vec2) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _unit(a: Vec2, fallback: Vec2 = (1.0, 0.0)) -> Vec2:
    length = math.hypot(*a)
    return (a[0] / length, a[1] / length) if length > _EPS else fallback


def _line_points(sketch: Sketch, line: Line) -> tuple[Vec2, Vec2]:
    return xy(sketch, line.p1), xy(sketch, line.p2)


def _foot(p: Vec2, a: Vec2, b: Vec2) -> Vec2:
    d = _sub(b, a)
    length2 = _dot(d, d)
    if length2 < _EPS:
        return a
    return _add(a, _mul(d, _dot(_sub(p, a), d) / length2))


def _intersection(a0: Vec2, d1: Vec2, b0: Vec2, d2: Vec2) -> Vec2 | None:
    denominator = _cross(d1, d2)
    if abs(denominator) < _EPS:
        return None
    t = _cross(_sub(b0, a0), d2) / denominator
    return _add(a0, _mul(d1, t))


def _sign(value: float) -> int:
    return -1 if value < 0.0 else 1


# -- angle dimensions: which of the four angles --------------------------------------------


def _direction_angle(sketch: Sketch, first: Line, second: Line) -> float:
    """Angle in degrees between the p1->p2 directions of two lines (the solver's convention)."""
    a0, a1 = _line_points(sketch, first)
    b0, b1 = _line_points(sketch, second)
    d1, d2 = _sub(a1, a0), _sub(b1, b0)
    norm = math.hypot(*d1) * math.hypot(*d2)
    if norm == 0.0:
        raise DimensionError("線段長度為 0，無法標註角度")
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(d1, d2) / norm))))


def _default_sector(first: Line, second: Line) -> tuple[int, int]:
    """Sector (signs of the two rays) at a shared end point; (+, +) when the lines do not touch."""
    if first.p1 == second.p1:
        return (1, 1)
    if first.p2 == second.p2:
        return (-1, -1)
    if first.p1 == second.p2:
        return (1, -1)
    if first.p2 == second.p1:
        return (-1, 1)
    return (1, 1)


def angle_sector(sketch: Sketch, first: Line, second: Line, placement: Vec2 | None) -> tuple[int, int]:
    """Signs ``(s1, s2)``: the dimensioned angle lies between the rays ``s1*d1`` and ``s2*d2``.

    With a placement it is the one of the four sectors (at the lines' crossing)
    that contains the placement; without, the sector at a shared end point.
    """
    default = _default_sector(first, second)
    if placement is None:
        return default
    a0, a1 = _line_points(sketch, first)
    b0, b1 = _line_points(sketch, second)
    d1, d2 = _sub(a1, a0), _sub(b1, b0)
    crossing = _intersection(a0, d1, b0, d2)
    if crossing is None:
        return default
    w = _sub(placement, crossing)
    denominator = _cross(d1, d2)
    a = _cross(w, d2) / denominator
    b = _cross(d1, w) / denominator
    return (_sign(a), _sign(b))


def angle_is_flipped(sketch: Sketch, first: Line, second: Line) -> bool:
    """True when the default sector is the supplement of the solver's angle."""
    s1, s2 = _default_sector(first, second)
    return s1 * s2 < 0


def to_stored_angle(sketch: Sketch, refs: tuple[str, ...], shown: float, placement: Vec2 | None = None) -> float:
    first, second = sketch.get(refs[0]), sketch.get(refs[1])
    assert isinstance(first, Line) and isinstance(second, Line)
    s1, s2 = angle_sector(sketch, first, second, placement)
    return shown if s1 * s2 > 0 else 180.0 - shown


def shown_value(sketch: Sketch, constraint: Constraint) -> float:
    """The value of a dimension constraint as the user sees it (live for reference dimensions)."""
    if constraint.reference:
        return measure(sketch, constraint.type, constraint.refs, constraint.placement, constraint.conditions)
    assert constraint.value is not None
    if constraint.type == "angle":
        first, second = sketch.get(constraint.refs[0]), sketch.get(constraint.refs[1])
        if isinstance(first, Line) and isinstance(second, Line):
            s1, s2 = angle_sector(sketch, first, second, constraint.placement)
            if s1 * s2 < 0:
                return 180.0 - constraint.value
    return constraint.value


ARC_CONDITIONS = ("center", "min", "max")
ARC_CONDITION_LABELS = {"center": "中心", "min": "最小", "max": "最大"}


def edge_points(sketch: Sketch, refs: tuple[str, ...], conditions: tuple[str, ...]) -> tuple[Vec2, Vec2]:
    """The two points an edge distance is measured between (in the order of ``refs``).

    A circle or arc is measured at its centre, its nearest ("min") or its farthest ("max") point as seen
    from the other entity: along the line through the centres (circle-circle), through the centre and the
    point (circle-point) or along the perpendicular to the line (circle-line).
    """
    entities = [sketch.get(ref) for ref in refs]
    curves = [isinstance(e, (Circle, Arc)) for e in entities]
    geometry = [_curve_geometry(sketch, e) if is_curve else None for e, is_curve in zip(entities, curves)]

    def on_curve(index: int, toward: Vec2, side: float) -> Vec2:
        center, radius = geometry[index]  # type: ignore[misc]
        condition = conditions[index]
        if condition == "center":
            return center
        u = _unit(_sub(toward, center))
        sign = side if condition == "min" else -side
        return _add(center, _mul(u, radius * sign))

    if all(curves):
        (ca, _), (cb, _) = geometry[0], geometry[1]  # type: ignore[misc]
        return on_curve(0, cb, 1.0), on_curve(1, ca, 1.0)
    index = 0 if curves[0] else 1
    other = entities[1 - index]
    center, _radius = geometry[index]  # type: ignore[misc]
    if isinstance(other, Point):
        target = xy(sketch, other.id)
        mine = on_curve(index, target, 1.0)
        pair = (mine, target)
    else:
        assert isinstance(other, Line)
        p, q = _line_points(sketch, other)
        foot = _foot(center, p, q)
        mine = on_curve(index, foot, 1.0)
        pair = (mine, _foot(mine, p, q))
    return pair if index == 0 else (pair[1], pair[0])


def measure(
    sketch: Sketch, dim_type: str, refs: tuple[str, ...], placement: Vec2 | None = None,
    conditions: tuple[str, ...] | None = None,
) -> float:
    """Current value of a dimension of ``dim_type`` on ``refs`` (user-facing unit)."""
    if dim_type == "edge_distance":
        a, b = edge_points(sketch, refs, conditions or ("min",) * len(refs))
        return dist(a, b)
    entities = [sketch.get(ref) for ref in refs]
    if dim_type in ("distance", "hdistance", "vdistance"):
        first, second = entities
        assert isinstance(first, Point)
        a = xy(sketch, first.id)
        if isinstance(second, Point):
            b = xy(sketch, second.id)
            if dim_type == "hdistance":
                return abs(b[0] - a[0])
            if dim_type == "vdistance":
                return abs(b[1] - a[1])
            return dist(a, b)
        assert isinstance(second, Line)
        p, q = _line_points(sketch, second)
        return point_line_distance(a, p, q)
    if dim_type == "angle":
        first, second = entities
        assert isinstance(first, Line) and isinstance(second, Line)
        stored = _direction_angle(sketch, first, second)
        s1, s2 = angle_sector(sketch, first, second, placement)
        return stored if s1 * s2 > 0 else 180.0 - stored
    (curve,) = entities
    if isinstance(curve, Circle):
        radius = curve.radius
    else:
        assert isinstance(curve, Arc)
        radius = dist(xy(sketch, curve.center), xy(sketch, curve.start))
    return radius if dim_type == "radius" else 2.0 * radius


# -- choosing what a pick means ------------------------------------------------------------


def _is_right_of(sketch: Sketch, point_id: str, line: Line) -> bool:
    a, b = _line_points(sketch, line)
    p = xy(sketch, point_id)
    return _cross(_sub(b, a), _sub(p, a)) < 0.0


def _parallel_distance_refs(sketch: Sketch, first: Line, second: Line) -> tuple[str, str]:
    """(point, line) for the distance between two parallel lines.

    The solver measures a *signed* point-to-line distance and keeps it positive,
    which only holds the point on the right of the line's direction. Choosing
    that side keeps the geometry from flipping over when the value is set.
    """
    candidates = []
    for line, other in ((first, second), (second, first)):
        point = other.p1 if other.p1 not in (line.p1, line.p2) else other.p2
        candidates.append((point, line.id, _is_right_of(sketch, point, line)))
    for point, line_id, right in candidates:
        if right:
            return (point, line_id)
    return (candidates[0][0], candidates[0][1])


def _axis_choice(a: Vec2, b: Vec2, cursor: Vec2 | None) -> str:
    """"distance" (aligned), "hdistance" or "vdistance" for a dimension between two positions.

    Like SolidWorks: a cursor beyond the span in Y (above/below) but inside the
    span in X gives a horizontal dimension, beside the span gives a vertical one,
    anywhere else the aligned distance.
    """
    if cursor is None or abs(a[0] - b[0]) < _EPS or abs(a[1] - b[1]) < _EPS:
        return "distance"  # already axis-aligned: the plain distance says the same
    xmin, xmax = min(a[0], b[0]), max(a[0], b[0])
    ymin, ymax = min(a[1], b[1]), max(a[1], b[1])
    in_x = xmin <= cursor[0] <= xmax
    in_y = ymin <= cursor[1] <= ymax
    if in_x and not in_y and (xmax - xmin) > _EPS:
        return "hdistance"
    if in_y and not in_x and (ymax - ymin) > _EPS:
        return "vdistance"
    return "distance"


def _point_spec(sketch: Sketch, first: str, second: str, cursor: Vec2 | None) -> DimensionSpec:
    a, b = xy(sketch, first), xy(sketch, second)
    dim_type = _axis_choice(a, b, cursor)
    refs = (first, second)
    return DimensionSpec(dim_type, refs, measure(sketch, dim_type, refs), cursor)


def _as_point(entity) -> str | None:  # type: ignore[no-untyped-def]
    """The point a dimension to this entity measures from (a curve's centre)."""
    if isinstance(entity, Point):
        return entity.id
    if isinstance(entity, (Circle, Arc)):
        return entity.center
    return None


def edge_conditions(sketch: Sketch, ids: list[str], arc_conditions: dict[str, str] | None) -> tuple[str, ...] | None:
    """Per-ref conditions of a two-entity distance when a circle/arc uses its nearest or farthest edge, else None."""
    if not arc_conditions or len(ids) != 2:
        return None
    entities = [sketch.get(i) for i in ids]
    out = tuple(
        arc_conditions.get(i, "center") if isinstance(e, (Circle, Arc)) else ""
        for i, e in zip(ids, entities)
    )
    if all(c in ("", "center") for c in out):
        return None
    return out


def make_spec(
    sketch: Sketch, ids: list[str], cursor: Vec2 | None = None, round_type: str | None = None,
    arc_conditions: dict[str, str] | None = None,
) -> DimensionSpec:
    """Choose the dimension for the picked entities (raises ``DimensionError``).

    ``cursor`` is where the dimension is being placed; it picks the variant
    (aligned/horizontal/vertical for lengths, which of the four angles).
    ``round_type`` forces "radius"/"diameter" for a single circle or arc.
    ``arc_conditions`` (circle/arc id -> "center" | "min" | "max", default center) picks which point of
    each circle or arc a distance is measured to; nearest/farthest make an ``edge_distance``.
    """
    entities = [sketch.get(i) for i in ids]
    conditions = edge_conditions(sketch, ids, arc_conditions)
    if conditions is not None:
        first, second = entities
        if isinstance(first, Line) and isinstance(second, Line):  # pragma: no cover (no curve)
            raise DimensionError("這兩個圖元無法用智慧尺寸標註")
        for entity, condition in zip(entities, conditions):
            if isinstance(entity, Point) and any(
                isinstance(o, (Circle, Arc)) and o.center == entity.id for o in entities
            ):
                raise DimensionError("點是這個圓的圓心，無法標註邊到圓心的距離")
        if all(isinstance(e, (Circle, Arc)) for e in entities) and entities[0].center == entities[1].center:  # type: ignore[union-attr]
            raise DimensionError("兩個圓同心，沒有最近／最遠的邊距離")
        value = measure(sketch, "edge_distance", tuple(ids), cursor, conditions)
        return DimensionSpec("edge_distance", tuple(ids), value, cursor, conditions)
    if len(ids) == 1:
        (entity,) = entities
        if isinstance(entity, Line):
            return _point_spec(sketch, entity.p1, entity.p2, cursor)
        if isinstance(entity, (Circle, Arc)):
            dim_type = round_type or ("diameter" if isinstance(entity, Circle) else "radius")
            return DimensionSpec(dim_type, (entity.id,), measure(sketch, dim_type, (entity.id,)), cursor)
        raise DimensionError("請選取線、圓、圓弧，或再選另一個圖元")
    if len(ids) != 2:
        raise DimensionError("智慧尺寸一次只能標註一或兩個圖元")
    first, second = entities
    if isinstance(first, Line) and isinstance(second, Line):
        stored = _direction_angle(sketch, first, second)
        if stored < PARALLEL_TOLERANCE_DEG or stored > 180.0 - PARALLEL_TOLERANCE_DEG:
            refs = _parallel_distance_refs(sketch, first, second)
            return DimensionSpec("distance", refs, measure(sketch, "distance", refs), cursor)
        refs = (first.id, second.id)
        return DimensionSpec("angle", refs, measure(sketch, "angle", refs, cursor), cursor)
    # point / curve centre / line combinations: distances
    line = next((e for e in (first, second) if isinstance(e, Line)), None)
    other = second if line is first else first
    if line is not None:
        point_id = _as_point(other)
        if point_id is None:
            raise DimensionError("這兩個圖元無法用智慧尺寸標註")
        if point_id in (line.p1, line.p2):
            raise DimensionError("點是這條線的端點，無法標註點到線的距離")
        refs = (point_id, line.id)
        return DimensionSpec("distance", refs, measure(sketch, "distance", refs), cursor)
    first_point, second_point = _as_point(first), _as_point(second)
    if first_point is None or second_point is None:
        raise DimensionError("這兩個圖元無法用智慧尺寸標註")
    if first_point == second_point:
        raise DimensionError("兩個圖元共用同一個點（同心），無法標註距離")
    return _point_spec(sketch, first_point, second_point, cursor)


def infer_dimension(sketch: Sketch, ids: list[str], cursor: Vec2 | None = None) -> DimensionSpec:
    """Choose the dimension type for the picked entities (``make_spec`` without a forced variant)."""
    return make_spec(sketch, ids, cursor)


# -- drawing ---------------------------------------------------------------------------------


def _format_number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".") if abs(value) >= 1e-9 else "0"


def _shown_number(value: float, dim_type: str, units: DocUnits | None) -> str:
    """The number of a dimension label in the document's unit (the default MMGS keeps the plain two-decimal text)."""
    if units is None or units.is_default:
        return _format_number(value)
    if dim_type == "angle":
        return format_angle(value, units)
    return format_length(value, units)


def dimension_text(sketch: Sketch, constraint: Constraint, units: DocUnits | None = None) -> str:
    """Label drawn next to the geometry (ASCII/Latin-1 only: the VTK font has no CJK)."""
    number = _shown_number(shown_value(sketch, constraint), constraint.type, units)
    if constraint.type == "angle":
        text = f"{number}°" if units is None or units.angle == "deg" else f"{number}rad"
    elif constraint.type == "radius":
        text = f"R{number}"
    elif constraint.type == "diameter":
        text = f"Ø{number}"
    else:
        text = number
    return f"({text})" if constraint.reference else text


def spec_text(spec: DimensionSpec, units: DocUnits | None = None) -> str:
    number = _shown_number(spec.value, spec.type, units)
    angle = f"{number}°" if units is None or units.angle == "deg" else f"{number}rad"
    return {"angle": angle, "radius": f"R{number}", "diameter": f"Ø{number}"}.get(spec.type, number)


def _linear_ends(
    sketch: Sketch, dim_type: str, refs: tuple[str, ...], conditions: tuple[str, ...] | None = None
) -> tuple[Vec2, Vec2]:
    if dim_type == "edge_distance":
        return edge_points(sketch, refs, conditions or ("min",) * len(refs))
    first, second = sketch.get(refs[0]), sketch.get(refs[1])
    a = xy(sketch, first.id)  # type: ignore[arg-type]
    if isinstance(second, Point):
        return a, xy(sketch, second.id)
    assert isinstance(second, Line)
    p, q = _line_points(sketch, second)
    return a, _foot(a, p, q)


def _linear_axis(dim_type: str, a: Vec2, b: Vec2) -> Vec2:
    if dim_type == "hdistance":
        return (1.0 if b[0] >= a[0] else -1.0, 0.0)
    if dim_type == "vdistance":
        return (0.0, 1.0 if b[1] >= a[1] else -1.0)
    return _unit(_sub(b, a))


def default_placement(
    sketch: Sketch, dim_type: str, refs: tuple[str, ...], mm_per_px: float, conditions: tuple[str, ...] | None = None
) -> Vec2:
    """Automatic position of a dimension that has no stored placement."""
    offset = DEFAULT_OFFSET_PX * mm_per_px
    if dim_type in ("distance", "hdistance", "vdistance", "edge_distance"):
        a, b = _linear_ends(sketch, dim_type, refs, conditions)
        axis = _linear_axis(dim_type, a, b)
        normal = (-axis[1], axis[0])
        if dim_type == "hdistance":
            normal = (0.0, 1.0)
        mid = _mul(_add(a, b), 0.5)
        return _add(mid, _mul(normal, offset))
    if dim_type == "angle":
        first, second = sketch.get(refs[0]), sketch.get(refs[1])
        assert isinstance(first, Line) and isinstance(second, Line)
        a0, a1 = _line_points(sketch, first)
        b0, b1 = _line_points(sketch, second)
        crossing = _intersection(a0, _sub(a1, a0), b0, _sub(b1, b0))
        if crossing is None:
            raise DimensionError("兩條線平行，沒有角度")
        s1, s2 = _default_sector(first, second)
        r1, r2 = _mul(_unit(_sub(a1, a0)), s1), _mul(_unit(_sub(b1, b0)), s2)
        bisector = _unit(_add(r1, r2), (0.0, 1.0))
        return _add(crossing, _mul(bisector, 1.6 * offset))
    curve = sketch.get(refs[0])
    center, radius = _curve_geometry(sketch, curve)
    return _add(center, _mul((0.7071, 0.7071), radius + 0.8 * offset))


def _curve_geometry(sketch: Sketch, curve) -> tuple[Vec2, float]:  # type: ignore[no-untyped-def]
    if isinstance(curve, Circle):
        return xy(sketch, curve.center), curve.radius
    assert isinstance(curve, Arc)
    center = xy(sketch, curve.center)
    return center, dist(center, xy(sketch, curve.start))


def layout(
    sketch: Sketch,
    dim_type: str,
    refs: tuple[str, ...],
    placement: Vec2 | None,
    text: str,
    mm_per_px: float,
    conditions: tuple[str, ...] | None = None,
) -> DimShape:
    """Lines, arrowheads and text position of a dimension (raises ``DimensionError`` if degenerate)."""
    if placement is None:
        placement = default_placement(sketch, dim_type, refs, mm_per_px, conditions)
    if dim_type in ("distance", "hdistance", "vdistance", "edge_distance"):
        return _layout_linear(sketch, dim_type, refs, placement, text, mm_per_px, conditions)
    if dim_type == "angle":
        return _layout_angle(sketch, refs, placement, text, mm_per_px)
    return _layout_round(sketch, dim_type, refs, placement, text, mm_per_px)


def _text_half_width(text: str, mm_per_px: float) -> float:
    return 0.5 * CHAR_PX * len(text) * mm_per_px


def _layout_linear(sketch, dim_type, refs, placement, text, u, conditions=None) -> DimShape:  # type: ignore[no-untyped-def]
    a, b = _linear_ends(sketch, dim_type, refs, conditions)
    axis = _linear_axis(dim_type, a, b)
    normal = (-axis[1], axis[0])
    h_a, h_b = _dot(_sub(placement, a), normal), _dot(_sub(placement, b), normal)
    a2, b2 = _add(a, _mul(normal, h_a)), _add(b, _mul(normal, h_b))
    lines: list[tuple[Vec2, ...]] = [(a2, b2)]
    gap, over = EXT_GAP_PX * u, EXT_OVERSHOOT_PX * u
    for start, end, height in ((a, a2, h_a), (b, b2, h_b)):
        if abs(height) > gap + 1e-9:
            side = _mul(normal, _sign(height))
            lines.append((_add(start, _mul(side, gap)), _add(end, _mul(side, over))))
    span = dist(a2, b2)
    size = min(ARROW_PX * u, span / 3.0) if span > _EPS else ARROW_PX * u
    arrows = ((a2, _mul(axis, -1.0)), (b2, axis))
    outward = _mul(normal, _sign(_dot(_sub(placement, _mul(_add(a, b), 0.5)), normal)))
    mid = _mul(_add(a2, b2), 0.5)
    half = _text_half_width(text, u)
    text_pos = _add(mid, _mul(outward, TEXT_LIFT_PX * u))
    if abs(outward[0]) > 0.5:
        text_pos = _add(text_pos, _mul(outward, half))
    return DimShape(tuple(lines), arrows, size, text, text_pos, half)


def _layout_round(sketch, dim_type, refs, placement, text, u) -> DimShape:  # type: ignore[no-untyped-def]
    center, radius = _curve_geometry(sketch, sketch.get(refs[0]))
    direction = _unit(_sub(placement, center), (0.7071, 0.7071))
    near = _add(center, _mul(direction, radius))
    lines: list[tuple[Vec2, ...]] = []
    arrows: list[tuple[Vec2, Vec2]] = []
    if dim_type == "diameter":
        far = _add(center, _mul(direction, -radius))
        lines.append((far, near))
        arrows.append((far, _mul(direction, -1.0)))
    else:
        lines.append((center, near))
    arrows.append((near, direction))
    if dist(placement, center) > radius + 3.0 * u:
        lines.append((near, placement))
    half = _text_half_width(text, u)
    text_pos = _add(placement, (0.0, TEXT_LIFT_PX * u))
    size = min(ARROW_PX * u, max(radius, 1e-6) / 2.0 if dim_type == "radius" else radius)
    return DimShape(tuple(lines), tuple(arrows), size, text, text_pos, half)


def _layout_angle(sketch, refs, placement, text, u) -> DimShape:  # type: ignore[no-untyped-def]
    first, second = sketch.get(refs[0]), sketch.get(refs[1])
    assert isinstance(first, Line) and isinstance(second, Line)
    a0, a1 = _line_points(sketch, first)
    b0, b1 = _line_points(sketch, second)
    d1, d2 = _unit(_sub(a1, a0)), _unit(_sub(b1, b0))
    crossing = _intersection(a0, d1, b0, d2)
    if crossing is None:
        raise DimensionError("兩條線平行，沒有角度")
    s1, s2 = angle_sector(sketch, first, second, placement)
    r1, r2 = _mul(d1, s1), _mul(d2, s2)
    radius = max(dist(placement, crossing), 12.0 * u)
    p1, p2 = _add(crossing, _mul(r1, radius)), _add(crossing, _mul(r2, radius))
    ccw = _cross(r1, r2) > 0.0
    start, end = (p1, p2) if ccw else (p2, p1)
    arc = tuple(arc_polyline(crossing, start, end, 48))
    lines: list[tuple[Vec2, ...]] = [arc]
    # thin extension of each line out to the arc when the drawn segment stops short of it
    for ray, (q0, q1) in ((r1, (a0, a1)), (r2, (b0, b1))):
        reach = max(_dot(_sub(q0, crossing), ray), _dot(_sub(q1, crossing), ray))
        if reach < radius:
            lines.append((_add(crossing, _mul(ray, max(reach, 0.0))), _add(crossing, _mul(ray, radius))))
    tangent_start = _unit((-(start[1] - crossing[1]), start[0] - crossing[0]))
    tangent_end = _unit((-(end[1] - crossing[1]), end[0] - crossing[0]))
    arrows = ((start, _mul(tangent_start, -1.0)), (end, tangent_end))
    bisector = _unit(_add(r1, r2), (0.0, 1.0))
    half = _text_half_width(text, u)
    text_pos = _add(crossing, _mul(bisector, radius + TEXT_LIFT_PX * u + half * 0.6))
    return DimShape(tuple(lines), arrows, min(ARROW_PX * u, radius / 2.0), text, text_pos, half)


def shape_hit(shape: DimShape, pos: Vec2, tol: float) -> float | None:
    """Distance from ``pos`` to the dimension when it lies within ``tol`` of its text or lines."""
    best: float | None = None
    text_distance = dist(pos, shape.text_pos)
    if text_distance <= tol + shape.text_half_width:
        best = text_distance
    # only the dimension line itself: extension lines end at the geometry and would
    # otherwise steal clicks meant for it
    for a, b in zip(shape.lines[0], shape.lines[0][1:]):
        d = point_segment_distance(pos, a, b)
        if d <= tol and (best is None or d < best):
            best = d
    return best
