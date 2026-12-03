"""量測 results like SolidWorks' Measure tool: result rows plus the graphics to draw in the view.

``measure_items`` takes one item (size of a face / edge / vertex), two items (distance between the two measured points,
its X / Y / Z legs, the normal distance of parallel planes, the angle, the projection on a plane) or more (totals).
Items are faces, edges and vertices of a ``cadquery.Shape``, plain ``(x, y, z)`` points (point-to-point) and
``PlaneItem`` datum planes. Nothing here knows about Qt or VTK: the GUI draws ``Graphic`` primitives.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import cadquery
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface

from shincad.kernel.analysis_measure import (
    CONDITIONS,
    PlaneItem,
    Point3,
    _axis_edge,
    as_shape,
    circle_center,
    direction_of,
    pair_distance,
    plane_of,
)
from shincad.kernel.errors import KernelError

#: Colours of the graphics are chosen by role (see ``gui.measure_overlay``).
ROLES = ("main", "x", "y", "z", "normal", "projected", "angle", "center", "axis", "info")
NOT_SUPPORTED = "不支援的量測對象（請選面、邊或頂點）"
_EPS = 1e-9


@dataclass(frozen=True)
class MeasureFormat:
    """How numbers are written: the document's length unit (``length_factor`` mm per unit), angle unit and decimals."""

    length_factor: float = 1.0
    length_unit: str = "mm"
    decimals: int = 3
    angle_unit: str = "deg"
    angle_decimals: int | None = None

    def number(self, value: float, decimals: int | None = None) -> str:
        text = f"{value:.{self.decimals if decimals is None else decimals}f}"
        return "0" + text[2:] if text.startswith("-0") and float(text) == 0 else text

    def length(self, mm: float, *, unit: bool = True) -> str:
        text = self.number(mm / self.length_factor)
        return f"{text} {self.length_unit}" if unit else text

    def area(self, mm2: float) -> str:
        return f"{self.number(mm2 / self.length_factor**2)} {self.length_unit}²"

    def angle(self, degrees: float) -> str:
        decimals = self.decimals if self.angle_decimals is None else self.angle_decimals
        if self.angle_unit == "rad":
            return f"{self.number(math.radians(degrees), decimals)} rad"
        return f"{self.number(degrees, decimals)}°"

    def point(self, p: Sequence[float]) -> str:
        x, y, z = (self.number(v / self.length_factor) for v in p)
        return f"X {x}  Y {y}  Z {z} {self.length_unit}"


DEFAULT_FORMAT = MeasureFormat()


@dataclass(frozen=True)
class Graphic:
    """One thing to draw: a ``segment`` (2 points), a ``polyline`` or a ``point`` marker, with an optional label.

    The label is drawn at ``label_at`` (default: the middle of the points) in screen-sized text; ``dashed`` lines are
    helper lines.
    """

    kind: str
    points: tuple[Point3, ...]
    label: str = ""
    role: str = "main"
    label_at: Point3 | None = None
    dashed: bool = False

    @property
    def anchor(self) -> Point3:
        if self.label_at is not None:
            return self.label_at
        pts = np.array(self.points, dtype=float)
        if self.kind == "polyline" and len(pts) > 2:
            return tuple(float(v) for v in pts[len(pts) // 2])  # type: ignore[return-value]
        return tuple(float(v) for v in pts.mean(axis=0))  # type: ignore[return-value]


@dataclass(frozen=True, eq=False)
class MeasureResult:
    """Result rows ``(label, text)`` (the first is the headline), the graphics, and the numbers behind them."""

    lines: tuple[tuple[str, str], ...]
    graphics: tuple[Graphic, ...] = ()
    values: dict = field(default_factory=dict)
    #: The two measured points of a pair (None otherwise).
    points: tuple[Point3, Point3] | None = None

    def text(self) -> str:
        return "\n".join(f"{label}：{value}" for label, value in self.lines)

    def headline(self) -> str:
        return "，".join(f"{label} {value}" for label, value in self.lines[:2])


# -- helpers --------------------------------------------------------------------------------------------------


def _tuple(v) -> Point3:  # type: ignore[no-untyped-def]
    return (float(v[0]), float(v[1]), float(v[2]))


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > _EPS else v


def _scale_of(items: Sequence[object]) -> float:
    """A length for drawing helper shapes (angle arcs): a fraction of the items' size."""
    sizes = [i.BoundingBox().DiagonalLength for i in items if isinstance(i, cadquery.Shape)]
    return max(1.0, 0.15 * max(sizes, default=10.0))


def _face_perimeter(face: cadquery.Face) -> float:
    """Length of the boundary of a face; a seam (an edge that bounds the face on both sides) is not counted."""
    total = 0.0
    for edge in face.Edges():
        if BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped):
            continue
        total += edge.Length()
    return total


def _point_on_face(face: cadquery.Face) -> Point3:
    if face.geomType() == "PLANE":
        c = face.Center()
        return (c.x, c.y, c.z)
    p = face.positionAt(0.5, 0.5)
    return (p.x, p.y, p.z)


def _legs(p1: Point3, p2: Point3, fmt: MeasureFormat) -> list[Graphic]:
    """The X / Y / Z legs from ``p1`` to ``p2`` (red, green, blue), each with its length."""
    legs: list[Graphic] = []
    here = np.array(p1, dtype=float)
    goal = np.array(p2, dtype=float)
    for axis, role in enumerate("xyz"):
        delta = float(goal[axis] - here[axis])
        if abs(delta) < 1e-7:
            continue
        nxt = here.copy()
        nxt[axis] = goal[axis]
        legs.append(Graphic("segment", (_tuple(here), _tuple(nxt)), f"Δ{role.upper()} {fmt.length(abs(delta))}", role))
        here = nxt
    return legs


def _arc_points(q: np.ndarray, d1: np.ndarray, d2: np.ndarray, radius: float, steps: int = 20) -> tuple[Point3, ...]:
    angle = math.acos(max(-1.0, min(1.0, float(d1 @ d2))))
    if angle < 1e-6:
        return ()
    out = []
    for i in range(steps + 1):
        t = i / steps
        v = (math.sin((1 - t) * angle) * d1 + math.sin(t * angle) * d2) / math.sin(angle) if angle < math.pi - 1e-6 else d1
        out.append(_tuple(q + v * radius))
    return tuple(out)


# -- one item ---------------------------------------------------------------------------------------------------


def _kind_of(item) -> str:  # type: ignore[no-untyped-def]
    if isinstance(item, PlaneItem):
        return "plane"
    if isinstance(item, cadquery.Vertex):
        return "vertex"
    if isinstance(item, cadquery.Edge):
        return "edge"
    if isinstance(item, cadquery.Face):
        return "face"
    raise KernelError(NOT_SUPPORTED)


def _surface_data(face: cadquery.Face):  # type: ignore[no-untyped-def]
    surface = BRepAdaptor_Surface(face.wrapped)
    kind = face.geomType()
    if kind == "CYLINDER":
        return kind, surface.Cylinder().Radius(), None
    if kind == "SPHERE":
        return kind, surface.Sphere().Radius(), None
    if kind == "CONE":
        return kind, None, math.degrees(surface.Cone().SemiAngle())
    if kind == "TORUS":
        return kind, (surface.Torus().MajorRadius(), surface.Torus().MinorRadius()), None
    return kind, None, None


def _single_vertex(item: cadquery.Vertex, fmt: MeasureFormat, brief: bool):  # type: ignore[no-untyped-def]
    p = (item.X, item.Y, item.Z)
    rows = [("點座標", fmt.point(p))]
    graphics = [Graphic("point", (p,), fmt.point(p).replace(f" {fmt.length_unit}", ""), "main")]
    return rows, graphics, {"point": p}


def _single_edge(item: cadquery.Edge, fmt: MeasureFormat, brief: bool):  # type: ignore[no-untyped-def]
    length = item.Length()
    rows: list[tuple[str, str]] = [("長度", fmt.length(length))]
    values: dict = {"length": length}
    kind = item.geomType()
    mid = item.positionAt(0.5)
    mid_p = (mid.x, mid.y, mid.z)
    if kind == "CIRCLE":
        radius = item.radius()
        c = item.arcCenter()
        center = (c.x, c.y, c.z)
        start, end = item.startPoint(), item.endPoint()
        closed = (start - end).Length < 1e-6
        values.update(radius=radius, diameter=2 * radius, center=center, closed=closed)
        rows += [
            ("半徑", fmt.length(radius)), ("直徑", fmt.length(2 * radius)), ("圓心", fmt.point(center)),
        ]
        if not closed:
            sweep = math.degrees(length / radius)
            rows.append(("弧角度", fmt.angle(sweep)))
            values["sweep"] = sweep
        if brief:
            return rows, [Graphic("point", (mid_p,), ("周長 " if closed else "弧長 ") + fmt.length(length), "main")], values
        cv = np.array(center)
        graphics: list[Graphic] = []
        if closed:
            s = np.array([start.x, start.y, start.z])
            far = 2 * cv - s
            graphics.append(Graphic("segment", (_tuple(s), _tuple(far)), f"Ø{fmt.length(2 * radius)}", "main"))
            quarter = item.positionAt(0.25)
            graphics.append(Graphic("point", ((quarter.x, quarter.y, quarter.z),), "周長 " + fmt.length(length), "info"))
        else:
            graphics.append(Graphic("segment", (center, mid_p), f"R{fmt.length(radius)}", "main"))
            graphics.append(Graphic("point", (mid_p,), "弧長 " + fmt.length(length), "info", label_at=mid_p))
        graphics.append(Graphic("point", (center,), "中心 " + fmt.point(center).replace(f" {fmt.length_unit}", ""), "center"))
        return rows, graphics, values
    s, e = item.startPoint(), item.endPoint()
    sp, ep = (s.x, s.y, s.z), (e.x, e.y, e.z)
    if kind == "LINE":
        for axis, name in enumerate("XYZ"):
            rows.append((f"Δ{name}", fmt.length(abs(ep[axis] - sp[axis]))))
        values["delta"] = tuple(ep[i] - sp[i] for i in range(3))
    if brief:
        return rows, [Graphic("point", (mid_p,), "長度 " + fmt.length(length), "main")], values
    graphics = [Graphic("segment", (sp, ep), "長度 " + fmt.length(length), "main")] if kind == "LINE" else [
        Graphic("point", (mid_p,), "長度 " + fmt.length(length), "main")
    ]
    if kind == "LINE":
        graphics += _legs(sp, ep, fmt)
    return rows, graphics, values


def _single_face(item: cadquery.Face, fmt: MeasureFormat, brief: bool):  # type: ignore[no-untyped-def]
    area, perimeter = item.Area(), _face_perimeter(item)
    rows: list[tuple[str, str]] = [("面積", fmt.area(area)), ("周長", fmt.length(perimeter))]
    values: dict = {"area": area, "perimeter": perimeter}
    kind, radius, extra = _surface_data(item)
    anchor = _point_on_face(item)
    text = [f"面積 {fmt.area(area)}", f"周長 {fmt.length(perimeter)}"]
    graphics: list[Graphic] = []
    if kind in ("CYLINDER", "SPHERE") and radius:
        rows += [("半徑", fmt.length(radius)), ("直徑", fmt.length(2 * radius))]
        values.update(radius=radius, diameter=2 * radius)
        text.insert(0, f"Ø{fmt.length(2 * radius)}")
    elif kind == "TORUS":
        major, minor = radius
        rows += [("主半徑", fmt.length(major)), ("副半徑", fmt.length(minor))]
        values.update(major_radius=major, minor_radius=minor)
    elif kind == "CONE":
        rows.append(("半角", fmt.angle(extra)))
        values["half_angle"] = extra
    center = circle_center(item)
    if center is not None:
        rows.append(("球心", fmt.point(center)))
        values["center"] = center
    if kind == "PLANE":
        plane = plane_of(item)
        values["normal"] = _tuple(plane[1])  # type: ignore[index]
    if brief:
        return rows, [Graphic("point", (anchor,), "面積 " + fmt.area(area), "main")], values
    axis = _axis_edge(item) if kind in ("CYLINDER", "CONE") else None
    if axis is not None:
        a0, a1 = axis.startPoint(), axis.endPoint()
        p0, p1 = np.array([a0.x, a0.y, a0.z]), np.array([a1.x, a1.y, a1.z])
        values["axis_length"] = float(np.linalg.norm(p1 - p0))
        graphics.append(Graphic("segment", (_tuple(p0), _tuple(p1)), "", "axis", dashed=True))
        if kind == "CYLINDER" and radius:
            on_surface = np.array(anchor)
            u = _unit(p1 - p0)
            foot = p0 + u * float((on_surface - p0) @ u)
            graphics.append(Graphic("segment", (anchor, _tuple(2 * foot - on_surface)), f"Ø{fmt.length(2 * radius)}", "main"))
            text = text[1:]
    elif kind == "SPHERE" and center is not None and radius:
        graphics.append(Graphic("point", (center,), "球心 " + fmt.point(center).replace(f" {fmt.length_unit}", ""), "center"))
    graphics.append(Graphic("point", (anchor,), "\n".join(text), "main", label_at=anchor))
    return rows, graphics, values


def _single_plane(item: PlaneItem, fmt: MeasureFormat, brief: bool):  # type: ignore[no-untyped-def]
    n = _unit(np.array(item.normal, dtype=float))
    rows = [("基準面", f"法向 ({n[0]:.3f}, {n[1]:.3f}, {n[2]:.3f})，通過 " + fmt.point(item.origin))]
    return rows, [], {"normal": _tuple(n), "origin": item.origin}


def single_report(item, fmt: MeasureFormat = DEFAULT_FORMAT, *, brief: bool = False):  # type: ignore[no-untyped-def]
    """``(rows, graphics, values)`` of one item."""
    item = as_shape(item)
    return {"vertex": _single_vertex, "edge": _single_edge, "face": _single_face, "plane": _single_plane}[_kind_of(item)](
        item, fmt, brief
    )


def brief_text(item, fmt: MeasureFormat = DEFAULT_FORMAT) -> str:  # type: ignore[no-untyped-def]
    """One short line for the hover label: the length of an edge, the area of a face, the position of a vertex."""
    item = as_shape(item)
    kind = _kind_of(item)
    if kind == "vertex":
        return fmt.point((item.X, item.Y, item.Z))
    if kind == "edge":
        if item.geomType() == "CIRCLE":
            return f"長度 {fmt.length(item.Length())}  Ø{fmt.length(2 * item.radius())}"
        return "長度 " + fmt.length(item.Length())
    if kind == "face":
        text = "面積 " + fmt.area(item.Area())
        kind2, radius, _ = _surface_data(item)
        if kind2 in ("CYLINDER", "SPHERE") and radius:
            text += f"  Ø{fmt.length(2 * radius)}"
        return text
    return "基準面"


# -- two items --------------------------------------------------------------------------------------------------


def angle_between(a, b) -> tuple[float, tuple[np.ndarray, np.ndarray] | None] | None:  # type: ignore[no-untyped-def]
    """``(degrees, (d1, d2))`` of two straight edges / planar faces / datum planes; ``d1``, ``d2`` span the angle.

    Line and line: between the lines; plane and plane: between the planes (the angle of their normals); line and plane:
    between the line and the plane. None when an item has no direction.
    """
    da, db = direction_of(a), direction_of(b)
    if da is None or db is None:
        return None
    (ka, va), (kb, vb) = da, db
    dot = abs(float(va @ vb))
    dot = max(0.0, min(1.0, dot))
    if ka == kb:
        degrees = math.degrees(math.acos(dot))
        d1, d2 = va, vb if float(va @ vb) >= 0 else -vb
    else:
        degrees = math.degrees(math.asin(dot))
        line, normal = (va, vb) if ka == "line" else (vb, va)
        if float(line @ normal) < 0:
            line = -line
        flat = line - normal * float(line @ normal)
        d1, d2 = line, _unit(flat) if np.linalg.norm(flat) > _EPS else line
    return degrees, (d1, d2)


def normal_distance(a, b, p1: Point3, p2: Point3) -> tuple[float, Point3, Point3] | None:  # type: ignore[no-untyped-def]
    """Distance of ``b`` to the plane of ``a`` (or of ``a`` to the plane of ``b``) along the plane normal: only for a
    point, a parallel straight edge or a parallel plane. ``(value, point on the other item, foot on the plane)``."""
    for plane_item, other, q in ((a, b, p2), (b, a, p1)):
        plane = plane_of(plane_item)
        if plane is None:
            continue
        origin, normal = plane
        kind = _kind_of(other)
        if kind == "vertex":
            pass
        elif kind in ("edge", "face", "plane"):
            direction = direction_of(other)
            if direction is None:
                continue
            tolerance = 1e-6
            dot = abs(float(direction[1] @ normal))
            if (direction[0] == "plane" and dot < 1 - tolerance) or (direction[0] == "line" and dot > tolerance):
                continue
        else:
            continue
        qv = np.array(q, dtype=float)
        signed = float((qv - origin) @ normal)
        return abs(signed), q, _tuple(qv - normal * signed)
    return None


def _projection(p1: Point3, p2: Point3, plane: tuple, fmt: MeasureFormat):  # type: ignore[no-untyped-def]
    origin = np.array(plane[0], dtype=float)
    n = _unit(np.array(plane[1], dtype=float))
    a, b = np.array(p1, dtype=float), np.array(p2, dtype=float)
    pa, pb = a - n * float((a - origin) @ n), b - n * float((b - origin) @ n)
    projected = float(np.linalg.norm(pb - pa))
    normal = abs(float((b - a) @ n))
    graphics = [
        Graphic("segment", (_tuple(pa), _tuple(pb)), "投影距離 " + fmt.length(projected), "projected"),
        Graphic("segment", (p1, _tuple(pa)), "", "projected", dashed=True),
        Graphic("segment", (p2, _tuple(pb)), "", "projected", dashed=True),
    ]
    return projected, normal, graphics


def _pair(a, b, condition: str, fmt: MeasureFormat, project):  # type: ignore[no-untyped-def]
    distance, p1, p2 = pair_distance(a, b, condition)
    p1, p2 = _tuple(p1), _tuple(p2)
    delta = tuple(p2[i] - p1[i] for i in range(3))
    points_only = isinstance(a, cadquery.Vertex) and isinstance(b, cadquery.Vertex)  # the arc condition means nothing
    rows: list[tuple[str, str]] = [("距離" if points_only else CONDITIONS[condition], fmt.length(distance))]
    values: dict = {"condition": condition, "distance": distance, "delta": delta, "p1": p1, "p2": p2}
    graphics: list[Graphic] = []
    label = "距離 " + fmt.length(distance)
    normal = normal_distance(a, b, p1, p2)
    if normal is not None:
        values["normal_distance"] = normal[0]
        rows.append(("法向距離", fmt.length(normal[0])))
        label += "\n法向距離 " + fmt.length(normal[0])
    for axis, name in enumerate("XYZ"):
        rows.append((f"Δ{name}", fmt.length(abs(delta[axis]))))
    graphics.append(Graphic("segment", (p1, p2), label, "main") if distance > 1e-9 else Graphic("point", (p1,), label, "main"))
    graphics += [Graphic("point", (p1,), "", "main"), Graphic("point", (p2,), "", "main")]
    if normal is not None and abs(normal[0] - distance) > 1e-6 * max(1.0, distance):
        graphics.append(Graphic("segment", (normal[1], normal[2]), "法向 " + fmt.length(normal[0]), "normal"))
    graphics += _legs(p1, p2, fmt)
    angle = angle_between(a, b)
    if angle is not None:
        degrees, spans = angle
        rows.append(("角度", fmt.angle(degrees)))
        values["angle"] = degrees
        if spans is not None and 1e-3 < degrees:
            q = (np.array(p1) + np.array(p2)) / 2
            d1, d2 = _unit(spans[0]), _unit(spans[1])
            radius = _scale_of([a, b])
            arc = _arc_points(q, d1, d2, radius)
            if arc:
                bisector = _unit(d1 + d2)
                graphics.append(Graphic("polyline", arc, "角度 " + fmt.angle(degrees), "angle", label_at=_tuple(q + bisector * radius * 1.35)))
    if project is not None:
        projected, to_plane_normal, extra = _projection(p1, p2, project, fmt)
        rows += [("投影距離", fmt.length(projected)), ("投影面法向距離", fmt.length(to_plane_normal))]
        values.update(projected=projected, projection_normal=to_plane_normal)
        graphics += extra
    rows += [("點 1", fmt.point(p1)), ("點 2", fmt.point(p2))]
    return rows, graphics, values, (p1, p2)


def measure_items(
    items: Sequence[object],
    condition: str = "min",
    fmt: MeasureFormat = DEFAULT_FORMAT,
    project: tuple | None = None,
) -> MeasureResult:
    """Measure ``items`` (see the module docstring).

    ``condition`` is the arc condition of a pair (``min`` / ``center`` / ``max``). ``project`` is an optional
    ``(point, normal)`` plane the pair distance is also projected on.
    """
    if condition not in CONDITIONS:
        raise KernelError(f"未知的量測條件：{condition}")
    if not items:
        raise KernelError("請先選取要量測的面、邊或頂點")
    shapes = [as_shape(i) for i in items]
    for shape in shapes:
        _kind_of(shape)
    if len(shapes) == 1:
        rows, graphics, values = single_report(shapes[0], fmt)
        return MeasureResult(tuple(rows), tuple(graphics), values)
    if len(shapes) == 2:
        rows, graphics, values, points = _pair(shapes[0], shapes[1], condition, fmt, project)
        return MeasureResult(tuple(rows), tuple(graphics), values, points)
    kinds = [_kind_of(s) for s in shapes]
    rows = [("選取項目", f"{len(shapes)} 個")]
    graphics: list[Graphic] = []
    values: dict = {"count": len(shapes)}
    area = sum(s.Area() for s, k in zip(shapes, kinds) if k == "face")
    length = sum(s.Length() for s, k in zip(shapes, kinds) if k == "edge")
    if "face" in kinds:
        rows.append(("總面積", fmt.area(area)))
        values["total_area"] = area
    if "edge" in kinds:
        rows.append(("總長度", fmt.length(length)))
        values["total_length"] = length
    for shape in shapes:
        graphics += single_report(shape, fmt, brief=True)[1]
    return MeasureResult(tuple(rows), tuple(graphics), values)
