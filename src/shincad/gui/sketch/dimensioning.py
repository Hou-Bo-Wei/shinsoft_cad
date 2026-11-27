"""Smart-dimension inference and measurement (pure, no Qt/VTK)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from shincad.gui.sketch.geometry2d import Vec2, dist, entity_anchor, point_line_distance, xy
from shincad.sketch.model import Arc, Circle, Constraint, Line, Point, Sketch

VALUE_TYPES = ("distance", "angle", "radius", "diameter")
#: Two lines closer than this to parallel get a distance instead of an angle.
PARALLEL_TOLERANCE_DEG = 0.1

TYPE_LABELS = {"distance": "距離", "angle": "角度", "radius": "半徑", "diameter": "直徑"}
UNITS = {"distance": "mm", "angle": "度", "radius": "mm", "diameter": "mm"}


class DimensionError(ValueError):
    """The picked entities cannot be dimensioned (message is zh-TW, user facing)."""


@dataclass(frozen=True)
class DimensionSpec:
    type: str
    refs: tuple[str, ...]
    #: Current measurement in the unit shown to the user (mm or degrees).
    value: float

    @property
    def title(self) -> str:
        return TYPE_LABELS[self.type]


def _line_points(sketch: Sketch, line: Line) -> tuple[Vec2, Vec2]:
    return xy(sketch, line.p1), xy(sketch, line.p2)


def _direction_angle(sketch: Sketch, first: Line, second: Line) -> float:
    a0, a1 = _line_points(sketch, first)
    b0, b1 = _line_points(sketch, second)
    d1 = (a1[0] - a0[0], a1[1] - a0[1])
    d2 = (b1[0] - b0[0], b1[1] - b0[1])
    norm = math.hypot(*d1) * math.hypot(*d2)
    if norm == 0.0:
        raise DimensionError("線段長度為 0，無法標註角度")
    cosine = max(-1.0, min(1.0, (d1[0] * d2[0] + d1[1] * d2[1]) / norm))
    return math.degrees(math.acos(cosine))


def angle_is_flipped(sketch: Sketch, first: Line, second: Line) -> bool:
    """True when the solver's angle (between the p1->p2 directions) is the supplement
    of the angle the user sees, i.e. the lines meet head-to-tail at a shared point."""
    if first.p1 == second.p1 or first.p2 == second.p2:
        return False
    return first.p1 == second.p2 or first.p2 == second.p1


def to_stored_angle(sketch: Sketch, refs: tuple[str, ...], shown: float) -> float:
    first, second = sketch.get(refs[0]), sketch.get(refs[1])
    assert isinstance(first, Line) and isinstance(second, Line)
    return 180.0 - shown if angle_is_flipped(sketch, first, second) else shown


def shown_value(sketch: Sketch, constraint: Constraint) -> float:
    """The value of a dimension constraint as the user sees it."""
    assert constraint.value is not None
    if constraint.type == "angle":
        first, second = sketch.get(constraint.refs[0]), sketch.get(constraint.refs[1])
        if isinstance(first, Line) and isinstance(second, Line) and angle_is_flipped(sketch, first, second):
            return 180.0 - constraint.value
    return constraint.value


def measure(sketch: Sketch, dim_type: str, refs: tuple[str, ...]) -> float:
    """Current value of a dimension of ``dim_type`` on ``refs`` (user-facing unit)."""
    entities = [sketch.get(ref) for ref in refs]
    if dim_type == "distance":
        first, second = entities
        assert isinstance(first, Point)
        if isinstance(second, Point):
            return dist(xy(sketch, first.id), xy(sketch, second.id))
        assert isinstance(second, Line)
        a, b = _line_points(sketch, second)
        return point_line_distance(xy(sketch, first.id), a, b)
    if dim_type == "angle":
        first, second = entities
        assert isinstance(first, Line) and isinstance(second, Line)
        stored = _direction_angle(sketch, first, second)
        return 180.0 - stored if angle_is_flipped(sketch, first, second) else stored
    (curve,) = entities
    if isinstance(curve, Circle):
        radius = curve.radius
    else:
        assert isinstance(curve, Arc)
        radius = dist(xy(sketch, curve.center), xy(sketch, curve.start))
    return radius if dim_type == "radius" else 2.0 * radius


def _is_right_of(sketch: Sketch, point_id: str, line: Line) -> bool:
    a, b = _line_points(sketch, line)
    p = xy(sketch, point_id)
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) < 0.0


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


def infer_dimension(sketch: Sketch, ids: list[str]) -> DimensionSpec:
    """Choose the dimension type for the picked entities (raises ``DimensionError``)."""
    entities = [sketch.get(i) for i in ids]
    kinds = [e.kind for e in entities]
    if len(ids) == 1:
        (entity,) = entities
        if isinstance(entity, Line):
            refs = (entity.p1, entity.p2)
            return DimensionSpec("distance", refs, measure(sketch, "distance", refs))
        if isinstance(entity, Circle):
            return DimensionSpec("diameter", (entity.id,), measure(sketch, "diameter", (entity.id,)))
        if isinstance(entity, Arc):
            return DimensionSpec("radius", (entity.id,), measure(sketch, "radius", (entity.id,)))
        raise DimensionError("請選取線、圓、圓弧，或再選另一個圖元")
    if len(ids) != 2:
        raise DimensionError("智慧尺寸一次只能標註一或兩個圖元")
    if kinds == ["point", "point"]:
        refs = (ids[0], ids[1])
        return DimensionSpec("distance", refs, measure(sketch, "distance", refs))
    if sorted(kinds) == ["line", "point"]:
        point_id, line_id = (ids[0], ids[1]) if kinds[0] == "point" else (ids[1], ids[0])
        line = sketch.get(line_id)
        assert isinstance(line, Line)
        if point_id in (line.p1, line.p2):
            raise DimensionError("點是這條線的端點，無法標註點到線的距離")
        refs = (point_id, line_id)
        return DimensionSpec("distance", refs, measure(sketch, "distance", refs))
    if kinds == ["line", "line"]:
        first, second = entities
        assert isinstance(first, Line) and isinstance(second, Line)
        stored = _direction_angle(sketch, first, second)
        if stored < PARALLEL_TOLERANCE_DEG or stored > 180.0 - PARALLEL_TOLERANCE_DEG:
            refs = _parallel_distance_refs(sketch, first, second)
            return DimensionSpec("distance", refs, measure(sketch, "distance", refs))
        refs = (first.id, second.id)
        return DimensionSpec("angle", refs, measure(sketch, "angle", refs))
    raise DimensionError("這兩個圖元無法用智慧尺寸標註")


def dimension_text(sketch: Sketch, constraint: Constraint) -> str:
    """Label drawn next to the geometry (ASCII/Latin-1 only: the VTK font has no CJK)."""
    value = shown_value(sketch, constraint)
    number = f"{value:.2f}".rstrip("0").rstrip(".") if abs(value) >= 1e-9 else "0"
    if constraint.type == "angle":
        return f"{number}°"
    if constraint.type == "radius":
        return f"R{number}"
    if constraint.type == "diameter":
        return f"Ø{number}"
    return number


def dimension_anchor(sketch: Sketch, constraint: Constraint) -> Vec2:
    """Base position of a dimension label in sketch coordinates."""
    refs = constraint.refs
    if constraint.type == "distance":
        first, second = sketch.get(refs[0]), sketch.get(refs[1])
        a = xy(sketch, first.id)  # type: ignore[arg-type]
        if isinstance(second, Point):
            b = xy(sketch, second.id)
        else:
            b = entity_anchor(sketch, second.id)
        return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    if constraint.type == "angle":
        a, b = entity_anchor(sketch, refs[0]), entity_anchor(sketch, refs[1])
        return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    return entity_anchor(sketch, refs[0])
