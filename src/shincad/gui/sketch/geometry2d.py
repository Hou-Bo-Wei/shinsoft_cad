"""2D hit-testing, snapping and inference on sketch geometry (pure math)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from shincad.sketch import spline as spl
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Arc, Circle, Ellipse, Line, Point, Sketch, Spline, Text

Vec2 = tuple[float, float]

TWO_PI = 2.0 * math.pi
#: Segments used when a circle or arc is turned into a polyline.
CIRCLE_SEGMENTS = 96
#: A drawn line within this angle of the sketch axes gets a horizontal/vertical constraint.
AXIS_TOLERANCE_DEG = 3.0


def dist(a: Vec2, b: Vec2) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def point_segment_distance(p: Vec2, a: Vec2, b: Vec2) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 == 0.0:
        return dist(p, a)
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2
    t = max(0.0, min(1.0, t))
    return dist(p, (a[0] + t * dx, a[1] + t * dy))


def point_line_distance(p: Vec2, a: Vec2, b: Vec2) -> float:
    """Distance from ``p`` to the infinite line through ``a`` and ``b``."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length == 0.0:
        return dist(p, a)
    return abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / length


def arc_span(center: Vec2, start: Vec2, end: Vec2) -> tuple[float, float]:
    """(start angle, counterclockwise sweep in (0, 2*pi]) of an arc."""
    a0 = math.atan2(start[1] - center[1], start[0] - center[0])
    a1 = math.atan2(end[1] - center[1], end[0] - center[0])
    sweep = (a1 - a0) % TWO_PI
    if sweep < 1e-12:
        sweep = TWO_PI
    return a0, sweep


def angle_in_span(angle: float, a0: float, sweep: float) -> bool:
    return (angle - a0) % TWO_PI <= sweep + 1e-12


def point_arc_distance(p: Vec2, center: Vec2, start: Vec2, end: Vec2) -> float:
    a0, sweep = arc_span(center, start, end)
    radius = dist(center, start)
    angle = math.atan2(p[1] - center[1], p[0] - center[0])
    if angle_in_span(angle, a0, sweep):
        return abs(dist(p, center) - radius)
    return min(dist(p, start), dist(p, end))


def circle_polyline(center: Vec2, radius: float, segments: int = CIRCLE_SEGMENTS) -> list[Vec2]:
    return [
        (
            center[0] + radius * math.cos(TWO_PI * i / segments),
            center[1] + radius * math.sin(TWO_PI * i / segments),
        )
        for i in range(segments + 1)
    ]


def arc_polyline(center: Vec2, start: Vec2, end: Vec2, segments: int = CIRCLE_SEGMENTS) -> list[Vec2]:
    a0, sweep = arc_span(center, start, end)
    radius = dist(center, start)
    count = max(2, int(math.ceil(segments * sweep / TWO_PI)))
    points = [
        (
            center[0] + radius * math.cos(a0 + sweep * i / count),
            center[1] + radius * math.sin(a0 + sweep * i / count),
        )
        for i in range(count + 1)
    ]
    points[0], points[-1] = start, end
    return points


def xy(sketch: Sketch, point_id: str) -> Vec2:
    point = sketch.get(point_id)
    assert isinstance(point, Point)
    return (point.x, point.y)


def spline_polyline(sketch: Sketch, spline: Spline, per_segment: int = 16) -> list[Vec2]:
    """The curve of a spline as a polyline (the through-points when it cannot be built)."""
    try:
        return spl.sample_segments(sketch.spline_segments(spline), per_segment)
    except (SketchError, spl.SplineError):
        pts = [xy(sketch, p) for p in spline.points]
        return pts + [pts[0]] if spline.closed else pts


def ellipse_polyline(sketch: Sketch, ellipse: Ellipse, segments: int = CIRCLE_SEGMENTS) -> list[Vec2]:
    """The curve of an ellipse (or its partial span) as a polyline (the three points when it cannot be built)."""
    try:
        t0, sweep = sketch.ellipse_span(ellipse)
        return sketch.ellipse_geometry(ellipse).sample(t0, sweep, segments)
    except (SketchError, spl.SplineError):
        return [xy(sketch, ellipse.center), xy(sketch, ellipse.major), xy(sketch, ellipse.minor)]


def entity_polyline(sketch: Sketch, entity_id: str) -> list[Vec2]:
    """Polyline of a line, circle, arc, spline or ellipse (a single vertex for a point)."""
    entity = sketch.get(entity_id)
    if isinstance(entity, Point):
        return [(entity.x, entity.y)]
    if isinstance(entity, Line):
        return [xy(sketch, entity.p1), xy(sketch, entity.p2)]
    if isinstance(entity, Circle):
        return circle_polyline(xy(sketch, entity.center), entity.radius)
    if isinstance(entity, Spline):
        return spline_polyline(sketch, entity)
    if isinstance(entity, Ellipse):
        return ellipse_polyline(sketch, entity)
    if isinstance(entity, Text):
        return text_box(sketch, entity)
    assert isinstance(entity, Arc)
    return arc_polyline(xy(sketch, entity.center), xy(sketch, entity.start), xy(sketch, entity.end))


def text_loops(sketch: Sketch, text: Text) -> list[list[Vec2]]:
    """Outline polylines of the glyphs of ``text`` ([] when the outlines cannot be computed)."""
    from shincad.sketch import text as text_engine

    try:
        return text_engine.text_loops(sketch, text)
    except SketchError:
        return []


def text_box(sketch: Sketch, text: Text) -> list[Vec2]:
    """Closed rectangle around the glyphs (a small box at the anchor when there is nothing to draw)."""
    loops = text_loops(sketch, text)
    if not loops:
        a = xy(sketch, text.anchor)
        return [(a[0] - 1, a[1] - 1), (a[0] + 1, a[1] - 1), (a[0] + 1, a[1] + 1), (a[0] - 1, a[1] + 1), (a[0] - 1, a[1] - 1)]
    xs = [p[0] for loop in loops for p in loop]
    ys = [p[1] for loop in loops for p in loop]
    return [(min(xs), min(ys)), (max(xs), min(ys)), (max(xs), max(ys)), (min(xs), max(ys)), (min(xs), min(ys))]


def entity_polylines(sketch: Sketch, entity_id: str) -> list[list[Vec2]]:
    """Every polyline an entity is drawn with (text has one per glyph contour, everything else one)."""
    entity = sketch.get(entity_id)
    if isinstance(entity, Text):
        return text_loops(sketch, entity) or [text_box(sketch, entity)]
    return [entity_polyline(sketch, entity_id)]


def _inside_polygon(pos: Vec2, polygon: list[Vec2]) -> bool:
    inside = False
    for a, b in zip(polygon, polygon[1:]):
        if (a[1] > pos[1]) != (b[1] > pos[1]) and pos[0] < a[0] + (pos[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
            inside = not inside
    return inside


def _text_distance(sketch: Sketch, text: Text, pos: Vec2) -> float:
    """0 on or inside a glyph (even-odd over all contours), else the distance to the nearest outline."""
    loops = text_loops(sketch, text)
    if not loops:
        return dist(pos, xy(sketch, text.anchor))
    if sum(_inside_polygon(pos, loop) for loop in loops) % 2 == 1:
        return 0.0
    return min(point_segment_distance(pos, a, b) for loop in loops for a, b in zip(loop, loop[1:]))


def entity_anchor(sketch: Sketch, entity_id: str) -> Vec2:
    """A representative position of an entity (where constraint labels attach)."""
    entity = sketch.get(entity_id)
    if isinstance(entity, Point):
        return (entity.x, entity.y)
    if isinstance(entity, Line):
        a, b = xy(sketch, entity.p1), xy(sketch, entity.p2)
        return ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
    if isinstance(entity, Circle):
        c = xy(sketch, entity.center)
        r = entity.radius * math.sqrt(0.5)
        return (c[0] + r, c[1] + r)
    if isinstance(entity, (Spline, Ellipse)):
        poly = entity_polyline(sketch, entity_id)
        return poly[len(poly) // 2]
    if isinstance(entity, Text):
        return xy(sketch, entity.anchor)
    assert isinstance(entity, Arc)
    c = xy(sketch, entity.center)
    s, e = xy(sketch, entity.start), xy(sketch, entity.end)
    a0, sweep = arc_span(c, s, e)
    radius = dist(c, s)
    return (c[0] + radius * math.cos(a0 + sweep / 2), c[1] + radius * math.sin(a0 + sweep / 2))


@dataclass(frozen=True)
class Hit:
    id: str
    kind: str
    distance: float


def entity_distance(sketch: Sketch, entity_id: str, pos: Vec2) -> float:
    entity = sketch.get(entity_id)
    if isinstance(entity, Point):
        return dist(pos, (entity.x, entity.y))
    if isinstance(entity, Line):
        return point_segment_distance(pos, xy(sketch, entity.p1), xy(sketch, entity.p2))
    if isinstance(entity, Circle):
        return abs(dist(pos, xy(sketch, entity.center)) - entity.radius)
    if isinstance(entity, (Spline, Ellipse)):
        return spl.closest_on_polyline(entity_polyline(sketch, entity_id), pos)[0]
    if isinstance(entity, Text):
        return _text_distance(sketch, entity, pos)
    assert isinstance(entity, Arc)
    return point_arc_distance(pos, xy(sketch, entity.center), xy(sketch, entity.start), xy(sketch, entity.end))


def hit_test(sketch: Sketch, pos: Vec2, tol: float, kinds: tuple[str, ...] | None = None) -> list[Hit]:
    """Entities within ``tol`` mm of ``pos``; points first, then edges by distance."""
    hits: list[Hit] = []
    for entity_id, entity in sketch.entities.items():
        if kinds is not None and entity.kind not in kinds:
            continue
        distance = entity_distance(sketch, entity_id, pos)
        if distance <= tol:
            hits.append(Hit(entity_id, entity.kind, distance))
    hits.sort(key=lambda h: (h.kind != "point", h.distance))
    return hits


def pick(sketch: Sketch, pos: Vec2, tol: float, kinds: tuple[str, ...] | None = None) -> str | None:
    hits = hit_test(sketch, pos, tol, kinds)
    return hits[0].id if hits else None


@dataclass(frozen=True)
class Snap:
    """A snap target.

    ``kind``: ``point`` (an existing point), ``origin`` (the sketch origin, not yet a point),
    ``midpoint`` / ``edge`` (the middle of / a spot on entity ``entity_id``; a new point gets a
    midpoint / point-on constraint) or ``grid`` (a grid crossing: a free position).
    """

    kind: str
    xy: Vec2
    point_id: str | None = None
    entity_id: str | None = None


def closest_point_on(sketch: Sketch, entity_id: str, pos: Vec2) -> Vec2:
    """The point of a line, circle, arc, spline or ellipse nearest to ``pos``."""
    from shincad.sketch import curves as cv
    from shincad.sketch.ops import curve_of

    if isinstance(sketch.get(entity_id), (Spline, Ellipse)):
        return spl.closest_on_polyline(entity_polyline(sketch, entity_id), pos)[1]
    curve = curve_of(sketch, entity_id)
    assert curve is not None
    return cv.point_at(curve, cv.closest_param(curve, pos))


def snap_point(
    sketch: Sketch,
    pos: Vec2,
    tol: float,
    exclude: frozenset[str] = frozenset(),
    *,
    midpoints: bool = False,
    edges: bool = False,
    skip_entities: frozenset[str] = frozenset(),
) -> Snap | None:
    """Nearest existing point (or the origin) within ``tol`` of ``pos``.

    With ``midpoints`` / ``edges`` a line's middle, then any spot on a line, circle or arc, is
    offered when no point is near enough (``skip_entities`` are left out of those two).
    """
    best: tuple[float, Snap] | None = None
    origin_present = False
    for point in sketch.points:
        if abs(point.x) < 1e-9 and abs(point.y) < 1e-9:
            origin_present = True
        if point.id in exclude:
            continue
        distance = dist(pos, (point.x, point.y))
        if distance <= tol and (best is None or distance < best[0]):
            best = (distance, Snap("point", (point.x, point.y), point.id))
    if not origin_present:
        distance = dist(pos, (0.0, 0.0))
        if distance <= tol and (best is None or distance < best[0]):
            best = (distance, Snap("origin", (0.0, 0.0), None))
    if best is not None:
        return best[1]
    if midpoints:
        for line in sketch.lines:
            if line.id in skip_entities:
                continue
            a, b = xy(sketch, line.p1), xy(sketch, line.p2)
            mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
            distance = dist(pos, mid)
            if distance <= tol and (best is None or distance < best[0]):
                best = (distance, Snap("midpoint", mid, None, line.id))
        if best is not None:
            return best[1]
    if edges:
        for entity_id, entity in sketch.entities.items():
            if isinstance(entity, (Point, Spline, Ellipse, Text)) or entity_id in skip_entities:
                continue
            distance = entity_distance(sketch, entity_id, pos)
            if distance <= tol and (best is None or distance < best[0]):
                best = (distance, Snap("edge", closest_point_on(sketch, entity_id, pos), None, entity_id))
    return best[1] if best else None


def axis_inference(start: Vec2, end: Vec2, tolerance_deg: float = AXIS_TOLERANCE_DEG) -> str | None:
    """"horizontal" / "vertical" when ``start -> end`` is within the tolerance of an axis."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    if math.hypot(dx, dy) == 0.0:
        return None
    angle = math.degrees(math.atan2(abs(dy), abs(dx)))
    if angle <= tolerance_deg:
        return "horizontal"
    if angle >= 90.0 - tolerance_deg:
        return "vertical"
    return None


def nice_grid_spacing(mm_per_px: float, min_px: float = 22.0) -> float:
    """A 1-2-5 grid step (mm) that is at least ``min_px`` pixels wide at the current zoom."""
    target = max(mm_per_px * min_px, 1e-9)
    magnitude = 10.0 ** math.floor(math.log10(target))
    for factor in (1.0, 2.0, 5.0, 10.0):
        if magnitude * factor >= target:
            return magnitude * factor
    return magnitude * 10.0
