"""Linked external references of a sketch (SolidWorks 「外部參考」).

While editing sketch B the user can dimension sketch entities to model geometry:
edges, vertices, circular-edge centres, the origin, datum planes and axes, and the
entities of other sketches. Such a pick becomes a *reference*: a construction entity
inside the sketch, fixed for the solver, that remembers where it came from as a small
JSON ``source`` record. Every rebuild resolves the sources again, so the dimensions follow
when the referenced geometry moves; a source that can no longer be found makes the
rebuild fail with a message naming it (SolidWorks calls that 「懸置」).

Source records (all JSON-safe; ``type`` selects the kind):

``{"type": "origin"}``                                     the part origin
``{"type": "datum_plane", "name": "top|front|right"}``      a standard plane, seen edge-on
``{"type": "ref_plane", "feature": id}``                    a reference plane feature, edge-on
``{"type": "datum_axis", "name": "x|y|z"}``                 a standard axis
``{"type": "ref_axis", "feature": id}``                     a reference axis feature
``{"type": "edge", "ref": <edge selector spec>}``           a model edge (line, circle or arc)
``{"type": "vertex", "edge": <edge spec>, "near": [x,y,z]}``  the end of an edge nearest to ``near``
``{"type": "edge_center", "ref": <edge spec>}``             centre of a circular edge
``{"type": "sketch_entity", "feature": id, "entity": id}``  an entity of an earlier sketch

Geometry is projected onto the sketch plane. ``("point", p)``, ``("line", a, b)``,
``("circle", c, r)`` and ``("arc", c, s, e)`` (counterclockwise) are the 2D results; a converted edge may also
give ``("ellipse", centre, major end, minor end[, start, end])`` (an elliptical edge, or a circle seen at an
angle) and ``("spline", points, closed)`` (a B-spline edge sampled at ``SPLINE_SAMPLES`` points).
Planes and axes are infinite, so they become a long segment (``INFINITE_HALF_LENGTH``).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import cadquery

from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.kernel.projection import project_edge
from shincad.kernel.topology import list_edges
from shincad.sketch.errors import SketchError
from shincad.sketch import spline as spl
from shincad.sketch.model import Arc, Circle, Ellipse, Line, Point, Sketch, Spline
from shincad.sketch.plane import SketchPlane

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
Geometry = tuple

#: Planes and axes are drawn and measured as a segment this long on each side of the point nearest the origin.
INFINITE_HALF_LENGTH = 500.0
_PARALLEL_TOL = 1e-9
#: Intervals a B-spline edge is sampled in when it becomes a linked spline.
SPLINE_SAMPLES = 16
_LEN_TOL = 1e-7
_SAME_POINT_TOL = 1e-6
_AXIS_DIRS: dict[str, Vec3] = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
_PLANE_LABELS = {"top": "上視基準面", "front": "前視基準面", "right": "右視基準面"}

SOURCE_TYPES = (
    "origin", "datum_plane", "ref_plane", "datum_axis", "ref_axis", "edge", "vertex", "edge_center", "sketch_entity",
    "equation", "section", "asm_ref",
)


class ExternalReferenceError(SketchError):
    """An external reference cannot be resolved (zh-TW message naming the reference)."""


def _missing(what: str) -> Callable[[str], Any]:
    def lookup(_id: str) -> Any:
        raise ExternalReferenceError(f"找不到{what}")

    return lookup


@dataclass
class ExternalEnv:
    """What references resolve against: the solid before the sketch and the earlier features.

    ``ref_plane(id)`` returns ``(name, PlaneFrame)``, ``ref_axis(id)`` ``(name, origin, direction)``
    and ``sketch(id)`` ``(name, Sketch on its effective plane)``; each raises
    :class:`ExternalReferenceError` when the feature is missing or cannot be used.
    """

    shape: cadquery.Shape | None = None
    ref_plane: Callable[[str], tuple[str, refs.PlaneFrame]] = field(default_factory=lambda: _missing("基準面特徵"))
    ref_axis: Callable[[str], tuple[str, Vec3, Vec3]] = field(default_factory=lambda: _missing("基準軸特徵"))
    sketch: Callable[[str], tuple[str, Sketch]] = field(default_factory=lambda: _missing("草圖特徵"))
    #: In-context editing (Wave AM): an object with ``items(plane)`` listing other components' geometry as pickable items.
    context: Any = None


# -- helpers ---------------------------------------------------------------------------------------


def _unit2(v: Vec2) -> Vec2 | None:
    n = math.hypot(v[0], v[1])
    return None if n < _PARALLEL_TOL else (v[0] / n, v[1] / n)


def _segment_of_line(plane: SketchPlane, origin: Vec3, direction: Vec3) -> Geometry:
    """An infinite 3D line seen in the sketch plane: a long segment, or a point when it is end-on."""
    a = plane.to_2d(origin)
    b = plane.to_2d((origin[0] + direction[0], origin[1] + direction[1], origin[2] + direction[2]))
    d = _unit2((b[0] - a[0], b[1] - a[1]))
    if d is None:
        return ("point", a)
    t = -(a[0] * d[0] + a[1] * d[1])  # foot of the perpendicular from the sketch origin
    centre = (a[0] + d[0] * t, a[1] + d[1] * t)
    half = INFINITE_HALF_LENGTH
    return ("line", (centre[0] - d[0] * half, centre[1] - d[1] * half), (centre[0] + d[0] * half, centre[1] + d[1] * half))


def _plane_frame(plane: SketchPlane) -> refs.PlaneFrame:
    return refs.PlaneFrame(tuple(plane.origin), tuple(plane.x_dir), tuple(plane.y_dir))  # type: ignore[arg-type]


def _plane_in_sketch(plane: SketchPlane, frame: refs.PlaneFrame) -> Geometry:
    try:
        point, direction = refs.plane_intersection_line(_plane_frame(plane), frame)
    except refs.StaleReferenceError:
        raise ExternalReferenceError("基準面與草圖平面平行，看不到邊線，不能當作尺寸的參照") from None
    return _segment_of_line(plane, point, direction)


def _shape_edge(env: ExternalEnv, spec: object) -> tuple[int, cadquery.Edge]:
    try:
        index = refs.resolve_edge_reference(env.shape, spec)
    except refs.StaleReferenceError as exc:
        raise ExternalReferenceError(str(exc)) from None
    return index, env.shape.Edges()[index]  # type: ignore[union-attr]


def _curved_edge_geometry(plane: SketchPlane, edge: cadquery.Edge) -> Geometry | None:
    """An ellipse (also a tilted circle) or spline edge as ``("ellipse", ...)`` / ``("spline", ...)``; None when it is neither."""
    kind = edge.geomType()
    s3, e3 = edge.startPoint(), edge.endPoint()
    start, end = plane.to_2d((s3.x, s3.y, s3.z)), plane.to_2d((e3.x, e3.y, e3.z))
    is_full = math.dist(start, end) <= _LEN_TOL
    if kind in ("ELLIPSE", "CIRCLE"):
        adaptor = edge._geomAdaptor()
        conic = adaptor.Ellipse() if kind == "ELLIPSE" else adaptor.Circle()
        ra = float(conic.MajorRadius() if kind == "ELLIPSE" else conic.Radius())
        rb = float(conic.MinorRadius() if kind == "ELLIPSE" else conic.Radius())
        pos = conic.Position()
        loc, xd, yd = conic.Location(), pos.XDirection(), pos.YDirection()
        c3 = (loc.X(), loc.Y(), loc.Z())
        c2 = plane.to_2d(c3)
        a_vec = cv_sub(plane.to_2d((c3[0] + ra * xd.X(), c3[1] + ra * xd.Y(), c3[2] + ra * xd.Z())), c2)
        b_vec = cv_sub(plane.to_2d((c3[0] + rb * yd.X(), c3[1] + rb * yd.Y(), c3[2] + rb * yd.Z())), c2)
        t0 = 0.5 * math.atan2(2.0 * (a_vec[0] * b_vec[0] + a_vec[1] * b_vec[1]), a_vec[0] ** 2 + a_vec[1] ** 2 - b_vec[0] ** 2 - b_vec[1] ** 2)
        ct, st = math.cos(t0), math.sin(t0)
        major = (a_vec[0] * ct + b_vec[0] * st, a_vec[1] * ct + b_vec[1] * st)
        minor = (-a_vec[0] * st + b_vec[0] * ct, -a_vec[1] * st + b_vec[1] * ct)
        if math.hypot(*minor) > math.hypot(*major):
            major, minor = minor, (-major[0], -major[1])
        a, b = math.hypot(*major), math.hypot(*minor)
        if a < _LEN_TOL or b < 1e-6 * a:
            return None  # seen edge-on: it is a line
        normal = (-major[1] / a, major[0] / a)
        major_pt = (c2[0] + major[0], c2[1] + major[1])
        minor_pt = (c2[0] + normal[0] * b, c2[1] + normal[1] * b)
        if abs(a - b) <= 1e-9 * a:
            return ("circle", c2, a) if is_full else _circle_arc_geometry(plane, edge, c2, start, end)
        if is_full:
            return ("ellipse", c2, major_pt, minor_pt)
        geom = spl.EllipseGeom(c2, major_pt, minor_pt)
        m3 = edge.positionAt(0.5)
        mid = plane.to_2d((m3.x, m3.y, m3.z))
        ts, tm, te = geom.param(start), geom.param(mid), geom.param(end)
        if (tm - ts) % spl.TWO_PI > (te - ts) % spl.TWO_PI:  # runs clockwise: the partial ellipse counts counterclockwise
            start, end = end, start
        return ("ellipse", c2, major_pt, minor_pt, geom.point(geom.param(start)), geom.point(geom.param(end)))
    if kind == "LINE":
        return None
    points: list[Vec2] = []
    for k in range(SPLINE_SAMPLES + 1):
        p3 = edge.positionAt(k / SPLINE_SAMPLES)
        points.append(plane.to_2d((p3.x, p3.y, p3.z)))
    if is_full:
        points = points[:-1]
    if any(math.dist(a, b) < _LEN_TOL for a, b in zip(points, points[1:])):
        return None
    ax, ay = points[0]
    bx, by = points[-1] if not is_full else points[len(points) // 2]
    length = math.hypot(bx - ax, by - ay)
    if length > _LEN_TOL and all(abs((bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax)) / length < 1e-7 for p in points):
        return None  # projects onto a straight line
    return ("spline", tuple(points), is_full)


def _circle_arc_geometry(plane: SketchPlane, edge: cadquery.Edge, centre: Vec2, start: Vec2, end: Vec2) -> Geometry:
    m3 = edge.positionAt(0.5)
    mid = plane.to_2d((m3.x, m3.y, m3.z))
    cross = (start[0] - centre[0]) * (mid[1] - centre[1]) - (start[1] - centre[1]) * (mid[0] - centre[0])
    return ("arc", centre, start, end) if cross > 0.0 else ("arc", centre, end, start)


def cv_sub(a: Vec2, b: Vec2) -> Vec2:
    return (a[0] - b[0], a[1] - b[1])


def _edge_geometry(plane: SketchPlane, edge: cadquery.Edge, curved: bool = False) -> Geometry:
    """The projected edge; ``curved`` also allows an ellipse / spline result (only converted entities take those)."""
    try:
        curves = project_edge(edge, plane)
    except KernelError as exc:
        raise ExternalReferenceError(str(exc)) from None
    kind = edge.geomType()
    exact = len(curves) == 1 and (kind == "LINE" or (kind == "CIRCLE" and curves[0][0] in ("circle", "arc")))
    if not curves:  # a line standing on the sketch plane: it shows up as a point
        s3 = edge.startPoint()
        return ("point", plane.to_2d((s3.x, s3.y, s3.z)))
    if not exact:
        if curved:
            geometry = _curved_edge_geometry(plane, edge)
            if geometry is not None:
                return geometry
        raise ExternalReferenceError("這條邊線投影到草圖平面後不是直線、圓或圓弧，無法當作參照（可改選它的端點或圓心）")
    curve = curves[0]
    if curve[0] == "line":
        return ("line", curve[1], curve[2])
    if curve[0] == "circle":
        return ("circle", curve[1], curve[2])
    return ("arc", curve[1], curve[2], curve[3])


def _entity_geometry(plane: SketchPlane, other: Sketch, entity_id: str) -> Geometry:
    try:
        entity = other.get(entity_id)
    except SketchError:
        raise ExternalReferenceError(f"找不到圖元 {entity_id}") from None
    to2d = lambda p: plane.to_2d(other.plane.to_3d(p.x, p.y))  # noqa: E731
    if isinstance(entity, Point):
        return ("point", to2d(entity))
    if isinstance(entity, Line):
        a, b = to2d(other.get(entity.p1)), to2d(other.get(entity.p2))
        if math.dist(a, b) < _LEN_TOL:
            return ("point", a)
        return ("line", a, b)
    if not isinstance(entity, (Circle, Arc)):
        raise ExternalReferenceError("雲形線與橢圓不能當作連動參考（可改選它的點）")
    face_on = sum(u * v for u, v in zip(plane.normal, other.plane.normal))
    if abs(abs(face_on) - 1.0) > 1e-9:
        raise ExternalReferenceError("該草圖與本草圖不平行，圓與圓弧無法投影成圓，請改選圓心或端點")
    centre = to2d(other.get(entity.center))  # type: ignore[union-attr]
    if isinstance(entity, Circle):
        return ("circle", centre, entity.radius)
    start, end = to2d(other.get(entity.start)), to2d(other.get(entity.end))  # type: ignore[union-attr]
    return ("arc", centre, start, end) if face_on > 0 else ("arc", centre, end, start)


# -- resolving -------------------------------------------------------------------------------------


def describe_source(source: dict, env: ExternalEnv | None = None) -> str:
    """Short zh-TW name of the referenced thing, for messages."""
    kind = source.get("type")
    if kind == "origin":
        return "原點"
    if kind == "datum_plane":
        return _PLANE_LABELS.get(source.get("name"), "基準面")
    if kind == "datum_axis":
        return f"{str(source.get('name', '')).upper()} 軸"
    if kind in ("ref_plane", "ref_axis"):
        label = "基準面" if kind == "ref_plane" else "基準軸"
        try:
            name = (env.ref_plane if kind == "ref_plane" else env.ref_axis)(source.get("feature"))[0] if env else None
        except ExternalReferenceError:
            name = None
        return f"{label}「{name or source.get('feature')}」"
    if kind == "sketch_entity":
        try:
            name = env.sketch(source.get("feature"))[0] if env else None
        except ExternalReferenceError:
            name = None
        return f"草圖「{name or source.get('feature')}」的圖元 {source.get('entity')}"
    if kind == "asm_ref":
        from shincad.sketch.asm_ref import describe

        return describe(source)
    return {
        "edge": "模型邊線", "vertex": "模型頂點", "edge_center": "圓形邊線的圓心", "equation": "方程式曲線", "section": "交叉曲線",
    }.get(str(kind), "外部參考")


def resolve_source(source: dict, plane: SketchPlane, env: ExternalEnv) -> Geometry:
    """Current 2D geometry of ``source`` on ``plane``; ``ExternalReferenceError`` when it is gone."""
    kind = source.get("type")
    try:
        if kind == "origin":
            return ("point", plane.to_2d((0.0, 0.0, 0.0)))
        if kind == "datum_plane":
            return _plane_in_sketch(plane, refs.standard_plane_frame(source.get("name")))
        if kind == "ref_plane":
            return _plane_in_sketch(plane, env.ref_plane(source.get("feature"))[1])
        if kind == "datum_axis":
            direction = _AXIS_DIRS.get(source.get("name"))
            if direction is None:
                raise ExternalReferenceError("基準軸名稱必須是 x、y 或 z")
            return _segment_of_line(plane, (0.0, 0.0, 0.0), direction)
        if kind == "ref_axis":
            _, origin, direction = env.ref_axis(source.get("feature"))
            return _segment_of_line(plane, origin, direction)
        if kind == "edge":
            return _edge_geometry(plane, _shape_edge(env, source.get("ref"))[1], curved=True)
        if kind == "vertex":
            near = source.get("near")
            _, edge = _shape_edge(env, source.get("edge"))
            ends = [edge.startPoint(), edge.endPoint()]
            nearest = min(ends, key=lambda p: math.dist((p.x, p.y, p.z), near))
            return ("point", plane.to_2d((nearest.x, nearest.y, nearest.z)))
        if kind == "edge_center":
            _, edge = _shape_edge(env, source.get("ref"))
            if edge.geomType() != "CIRCLE":
                raise ExternalReferenceError("該邊線已不是圓形，沒有圓心")
            c = edge.arcCenter()
            return ("point", plane.to_2d((c.x, c.y, c.z)))
        if kind == "sketch_entity":
            return _entity_geometry(plane, env.sketch(source.get("feature"))[1], source.get("entity"))
        if kind == "equation":
            from shincad.sketch import equation

            points, closed = equation.curve_points(source)
            return ("spline", tuple(points), closed)
        if kind == "section":
            from shincad.sketch.intersect import resolve_section

            return resolve_section(source, plane, env)
        if kind == "asm_ref":
            from shincad.sketch.asm_ref import resolve_asm_ref

            return resolve_asm_ref(source, plane)
    except ExternalReferenceError:
        raise
    except (KernelError, SketchError, TypeError, ValueError, KeyError, IndexError) as exc:
        raise ExternalReferenceError(str(exc)) from None
    raise ExternalReferenceError(f"未知的外部參考類型 {kind!r}")


def entity_geometry(sketch: Sketch, entity_id: str) -> Geometry:
    """The geometry an external entity currently has in ``sketch``."""
    entity = sketch.get(entity_id)
    xy = lambda pid: (sketch.get(pid).x, sketch.get(pid).y)  # type: ignore[union-attr]  # noqa: E731
    if isinstance(entity, Point):
        return ("point", (entity.x, entity.y))
    if isinstance(entity, Line):
        return ("line", xy(entity.p1), xy(entity.p2))
    if isinstance(entity, Circle):
        return ("circle", xy(entity.center), entity.radius)
    if isinstance(entity, Ellipse):
        base = ("ellipse", xy(entity.center), xy(entity.major), xy(entity.minor))
        return (*base, xy(entity.start), xy(entity.end)) if entity.partial else base
    if isinstance(entity, Spline):
        return ("spline", tuple(xy(p) for p in entity.points), entity.closed)
    assert isinstance(entity, Arc)
    return ("arc", xy(entity.center), xy(entity.start), xy(entity.end))


def refresh_externals(sketch: Sketch, env: ExternalEnv) -> list[str]:
    """Resolve every external reference again and move its entity there; returns the ids that moved.

    Raises :class:`ExternalReferenceError` naming the first reference that cannot be found
    or whose kind (point, line, circle, arc) is no longer what it was.
    """
    points: dict[str, Vec2] = {}
    radii: dict[str, float] = {}
    moved: list[str] = []
    converted = sketch.converted
    for eid, source in sketch.externals.items():
        label = describe_source(source, env)
        try:
            geometry = resolve_source(source, sketch.plane, env)
        except ExternalReferenceError as exc:
            if eid in converted:
                raise ExternalReferenceError(
                    f"轉換圖元的來源「{label}」失效（懸置）：{exc}；可選取該圖元按右鍵「中斷連結」，或刪除後重新轉換"
                ) from None
            raise ExternalReferenceError(f"外部參考「{label}」失效（懸置）：{exc}") from None
        entity = sketch.get(eid)
        if geometry[0] != entity.kind:
            what = "轉換圖元的來源" if eid in converted else "外部參考"
            raise ExternalReferenceError(
                f"{what}「{label}」的形狀已改變（原本是{_KIND_LABELS[entity.kind]}，現在是{_KIND_LABELS[geometry[0]]}），"
                "請刪除後重新選取"
            )
        before = entity_geometry(sketch, eid)
        if isinstance(entity, Point):
            points[eid] = geometry[1]
        elif isinstance(entity, Line):
            a, b = geometry[1], geometry[2]
            old_a, old_b = before[1], before[2]
            # keep the direction the line had: the solver's point-to-line distance is signed
            if (b[0] - a[0]) * (old_b[0] - old_a[0]) + (b[1] - a[1]) * (old_b[1] - old_a[1]) < 0:
                a, b = b, a
            points[entity.p1], points[entity.p2] = a, b
        elif isinstance(entity, Circle):
            points[entity.center] = geometry[1]
            radii[eid] = geometry[2]
        elif isinstance(entity, Ellipse):
            if entity.partial != (len(geometry) > 4):
                raise ExternalReferenceError(
                    f"轉換圖元的來源「{label}」的形狀已改變（橢圓與部分橢圓互換），請刪除後重新轉換"
                )
            points[entity.center], points[entity.major], points[entity.minor] = geometry[1], geometry[2], geometry[3]
            if entity.partial:
                points[entity.start], points[entity.end] = geometry[4], geometry[5]
        elif isinstance(entity, Spline):
            if len(geometry[1]) != len(entity.points) or geometry[2] != entity.closed:
                raise ExternalReferenceError(f"轉換圖元的來源「{label}」的形狀已改變（雲形線的取樣點數不同），請刪除後重新轉換")
            for pid, pos in zip(entity.points, geometry[1]):
                points[pid] = pos
        else:
            assert isinstance(entity, Arc)
            points[entity.center], points[entity.start], points[entity.end] = geometry[1], geometry[2], geometry[3]
        if not _same_geometry(before, geometry):
            moved.append(eid)
    try:
        sketch.set_geometry(points, radii)
    except SketchError as exc:
        raise ExternalReferenceError(f"外部參考更新後的幾何無效：{exc}") from None
    return moved


def orient_line_for_point(sketch: Sketch, line_id: str, point_id: str) -> bool:
    """Make ``point_id`` lie on the right of external line ``line_id`` (swap its ends if needed).

    The solver measures a signed point-to-line distance and keeps it positive, so the point
    must stay on the right of the line's direction or it would flip to the other side when the
    value is set. Own lines are left alone; returns True when something was swapped.
    """
    if line_id not in sketch.externals:
        return False
    line = sketch.get(line_id)
    if not isinstance(line, Line):
        return False
    a, b, p = sketch.get(line.p1), sketch.get(line.p2), sketch.get(point_id)
    cross = (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)
    if cross < 0.0:
        return False
    sketch.set_geometry({line.p1: (b.x, b.y), line.p2: (a.x, a.y)})
    return True


_KIND_LABELS = {"point": "點", "line": "直線", "circle": "圓", "arc": "圓弧", "ellipse": "橢圓", "spline": "雲形線"}


def _flat(geometry: object) -> list[float]:
    if isinstance(geometry, (tuple, list)):
        return [c for item in geometry for c in _flat(item)]
    return [float(geometry)] if not isinstance(geometry, str) else []


def _same_geometry(a: Geometry, b: Geometry) -> bool:
    fa, fb = _flat(a[1:]), _flat(b[1:])
    return a[0] == b[0] and len(fa) == len(fb) and all(abs(x - y) < 1e-9 for x, y in zip(fa, fb))


# -- what the model offers to pick -------------------------------------------------------------------


@dataclass
class ModelListing:
    """Earlier features that can be referenced: ``(feature id, name)`` pairs."""

    ref_planes: list[tuple[str, str]] = field(default_factory=list)
    ref_axes: list[tuple[str, str]] = field(default_factory=list)
    sketches: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class ExternalItem:
    """One pickable piece of model geometry, already projected onto the sketch plane."""

    key: str
    label: str
    geometry: Geometry
    _make_source: Callable[[], dict]
    _source: dict | None = None

    @property
    def kind(self) -> str:
        return self.geometry[0]

    @property
    def source(self) -> dict:
        """The persistent reference (built on first use: edge selectors are not free to compute)."""
        if self._source is None:
            self._source = self._make_source()
        return self._source


def _edge_source(shape: cadquery.Shape, index: int) -> dict:
    return {"type": "edge", "ref": refs.edge_reference(shape, index)}


def _vertex_source(shape: cadquery.Shape, vertex: Vec3) -> dict:
    """A vertex is described as the end of one of its edges, which survives dimension changes."""
    edges = list_edges(shape)
    for info in edges:
        if math.dist(info.start, vertex) < _SAME_POINT_TOL or math.dist(info.end, vertex) < _SAME_POINT_TOL:
            return {
                "type": "vertex",
                "edge": refs.edge_reference(shape, info.index),
                "near": [float(vertex[0]), float(vertex[1]), float(vertex[2])],
            }
    raise ExternalReferenceError("這個頂點沒有相鄰的邊線，無法建立連動參考")


def collect_items(plane: SketchPlane, env: ExternalEnv, listing: ModelListing | None = None) -> list[ExternalItem]:
    """Everything an external reference can be made of, projected onto ``plane`` (points first)."""
    listing = listing or ModelListing()
    points: list[ExternalItem] = []
    curves: list[ExternalItem] = []

    def add_point(key: str, label: str, xy: Vec2, make: Callable[[], dict]) -> None:
        if any(math.dist(item.geometry[1], xy) < _SAME_POINT_TOL for item in points):
            return
        points.append(ExternalItem(key, label, ("point", xy), make))

    add_point("origin", "原點", plane.to_2d((0.0, 0.0, 0.0)), lambda: {"type": "origin"})
    shape = env.shape
    if shape is not None:
        try:
            infos = list_edges(shape)
            edges = shape.Edges()
            vertices = shape.Vertices()
        except KernelError:
            infos, edges, vertices = [], [], []
        for info, edge in zip(infos, edges):
            try:
                geometry = _edge_geometry(plane, edge)
            except ExternalReferenceError:
                geometry = None
            if geometry is not None and geometry[0] != "point":
                curves.append(
                    ExternalItem(f"edge{info.index}", "模型邊線", geometry, lambda i=info.index: _edge_source(shape, i))
                )
            if edge.geomType() == "CIRCLE":
                c = edge.arcCenter()
                add_point(
                    f"center{info.index}", "圓形邊線的圓心", plane.to_2d((c.x, c.y, c.z)),
                    lambda i=info.index: {"type": "edge_center", "ref": refs.edge_reference(shape, i)},
                )
        for vertex in vertices:
            v3 = (float(vertex.X), float(vertex.Y), float(vertex.Z))
            add_point(
                f"vertex{len(points)}", "模型頂點", plane.to_2d(v3), lambda v=v3: _vertex_source(shape, v)
            )
    for name in refs.STANDARD_PLANE_NAMES:
        try:
            geometry = _plane_in_sketch(plane, refs.standard_plane_frame(name))
        except ExternalReferenceError:
            continue
        curves.append(ExternalItem(f"plane_{name}", _PLANE_LABELS[name], geometry, lambda n=name: {"type": "datum_plane", "name": n}))
    for axis_name, direction in _AXIS_DIRS.items():
        geometry = _segment_of_line(plane, (0.0, 0.0, 0.0), direction)
        if geometry[0] == "line":
            curves.append(
                ExternalItem(f"axis_{axis_name}", f"{axis_name.upper()} 軸", geometry, lambda n=axis_name: {"type": "datum_axis", "name": n})
            )
    for feature_id, name in listing.ref_planes:
        try:
            geometry = _plane_in_sketch(plane, env.ref_plane(feature_id)[1])
        except ExternalReferenceError:
            continue
        curves.append(ExternalItem(f"refplane_{feature_id}", f"基準面「{name}」", geometry, lambda f=feature_id: {"type": "ref_plane", "feature": f}))
    for feature_id, name in listing.ref_axes:
        try:
            _, origin, direction = env.ref_axis(feature_id)
            geometry = _segment_of_line(plane, origin, direction)
        except ExternalReferenceError:
            continue
        if geometry[0] == "line":
            curves.append(ExternalItem(f"refaxis_{feature_id}", f"基準軸「{name}」", geometry, lambda f=feature_id: {"type": "ref_axis", "feature": f}))
    for feature_id, name in listing.sketches:
        try:
            _, other = env.sketch(feature_id)
        except ExternalReferenceError:
            continue
        for entity in other.entities.values():
            if other.is_external(entity.id):
                continue
            try:
                geometry = _entity_geometry(plane, other, entity.id)
            except ExternalReferenceError:
                continue
            source = {"type": "sketch_entity", "feature": feature_id, "entity": entity.id}
            label = f"草圖「{name}」的圖元"
            if geometry[0] == "point":
                add_point(f"sk_{feature_id}_{entity.id}", label, geometry[1], lambda s=source: dict(s))
            else:
                curves.append(ExternalItem(f"sk_{feature_id}_{entity.id}", label, geometry, lambda s=source: dict(s)))
            if geometry[0] in ("circle", "arc"):
                centre = other.get(entity.center)  # type: ignore[union-attr]
                centre_source = {"type": "sketch_entity", "feature": feature_id, "entity": centre.id}
                add_point(f"sk_{feature_id}_{centre.id}", label, geometry[1], lambda s=centre_source: dict(s))
    if env.context is not None:  # other components of the assembly the part is being edited in
        for item in env.context.items(plane):
            (points if item.kind == "point" else curves).append(item)
    return [*points, *curves]


def distance_to(geometry: Geometry, pos: Vec2) -> float:
    """Distance from ``pos`` to the projected geometry (a line counts as the segment drawn)."""
    kind = geometry[0]
    if kind == "point":
        return math.dist(geometry[1], pos)
    if kind == "line":
        (ax, ay), (bx, by) = geometry[1], geometry[2]
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((pos[0] - ax) * dx + (pos[1] - ay) * dy) / length2))
        return math.dist((ax + t * dx, ay + t * dy), pos)
    centre = geometry[1]
    radius = geometry[2] if kind == "circle" else math.dist(centre, geometry[2])
    ring = abs(math.dist(centre, pos) - radius)
    if kind == "circle":
        return ring
    start, end = geometry[2], geometry[3]
    a0 = math.atan2(start[1] - centre[1], start[0] - centre[0])
    sweep = (math.atan2(end[1] - centre[1], end[0] - centre[0]) - a0) % (2.0 * math.pi)
    angle = (math.atan2(pos[1] - centre[1], pos[0] - centre[0]) - a0) % (2.0 * math.pi)
    if angle <= sweep:
        return ring
    return min(math.dist(start, pos), math.dist(end, pos))


def pick_item(items: list[ExternalItem], pos: Vec2, tol: float) -> ExternalItem | None:
    """The item under ``pos``: points win over curves, then the nearest one within ``tol``."""
    best: tuple[int, float, ExternalItem] | None = None
    for item in items:
        d = distance_to(item.geometry, pos)
        if d > tol:
            continue
        rank = 0 if item.kind == "point" else 1
        if best is None or (rank, d) < (best[0], best[1]):
            best = (rank, d, item)
    return best[2] if best else None


# -- linked 轉換圖元 (convert entities) ---------------------------------------------------------------


def convert_sources_for_edge(shape: cadquery.Shape, plane: SketchPlane, index: int, curves: tuple) -> list[tuple[tuple, dict | None]]:
    """Pair the projected ``curves`` of model edge ``index`` with the persistent source that keeps them linked.

    An edge that projects to exactly one line, circle or arc gets the ``edge`` source (and the geometry the
    rebuild will find again); an elliptical edge (or a circle seen at an angle) becomes a linked ellipse, a
    B-spline edge a linked spline. Anything else stays a plain copy of line segments.
    """
    try:
        geometry = _edge_geometry(plane, shape.Edges()[index], curved=True)
    except (ExternalReferenceError, IndexError, KernelError, refs.StaleReferenceError):
        return [(curve, None) for curve in curves]
    try:
        if geometry[0] in ("ellipse", "spline") or (len(curves) == 1 and geometry[0] == curves[0][0] in ("line", "circle", "arc")):
            return [(geometry, _edge_source(shape, index))]
    except (KernelError, refs.StaleReferenceError):
        pass
    return [(curve, None) for curve in curves]
