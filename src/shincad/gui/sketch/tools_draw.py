"""More sketch drawing tools: centerline, point, 3-point arc, tangent arc, perimeter circle,
slot, polygon, 3-point rectangle, parallelogram, spline, ellipse and partial ellipse
(no Qt, no VTK; state machines on 2D pointers).
"""

from __future__ import annotations

import math
from collections.abc import Callable

from shincad.gui.sketch.geometry2d import Snap, Vec2, arc_polyline, circle_polyline, dist
from shincad.gui.sketch.tools import LineTool, Option, Pointer, Tool
from shincad.gui.sketch.workspace import SketchWorkspace, Where
from shincad.sketch import curves as cv
from shincad.sketch import ops
from shincad.sketch import spline as spl
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Arc, Line


def _pos(where: Where) -> Vec2:
    return where.xy if isinstance(where, Snap) else where


def arc_through(a: Vec2, via: Vec2, b: Vec2) -> list[Vec2] | None:
    """Polyline of the arc from ``a`` to ``b`` that passes ``via`` (None when they are collinear)."""
    found = cv.circumcircle(a, via, b)
    if found is None:
        return None
    center, _radius = found
    if cv.cross(cv.sub(a, center), cv.sub(via, center)) > 0.0:
        return arc_polyline(center, a, b)
    return arc_polyline(center, b, a)


def slot_outline(c1: Vec2, c2: Vec2, radius: float) -> list[list[Vec2]]:
    """Polylines of a straight slot: two lines and two half circles."""
    n = cv.left_normal(cv.sub(c2, c1))
    off = cv.scale(n, radius)
    a1, b1 = cv.add(c1, off), cv.sub(c1, off)
    a2, b2 = cv.add(c2, off), cv.sub(c2, off)
    return [[a1, a2], [b1, b2], arc_polyline(c2, b2, a2), arc_polyline(c1, a1, b1)]


class CenterlineTool(LineTool):
    """Chain of construction lines (用來當鏡射軸、旋轉軸或定位)."""

    name = "centerline"
    label = "中心線"
    construction = True

    @property
    def prompt(self) -> str:
        return "點選中心線的起點與終點；雙擊或 Esc 結束"


class PointTool(Tool):
    name = "point"
    label = "點"
    ctrl_selects = True

    @property
    def prompt(self) -> str:
        return "在要放置點的位置點一下（可落在線上或中點）"

    def move(self, p: Pointer) -> None:
        self._snap(p)

    def click(self, p: Pointer) -> None:
        self.message = ""
        snap = self._snap(p)
        if snap is not None and snap.kind == "point":
            self.message = "該位置已經有點"
            return
        try:
            self.ws.add_point_entity(snap if snap is not None else p.pos)
        except SketchError as exc:
            self._fail(exc)


class TextTool(Tool):
    """文字: click where the text starts; the new text is selected so its content, font and size are edited in the form."""

    name = "text"
    label = "文字"
    ctrl_selects = True
    option_defs = (Option("height", "字高", "float", 10.0, "mm", minimum=0.1),)

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.finished = False

    @property
    def prompt(self) -> str:
        return "點選文字的起點（可落在點上），之後在左側的欄位輸入內容、字型與大小"

    def move(self, p: Pointer) -> None:
        self._snap(p)

    def click(self, p: Pointer) -> None:
        self.message = ""
        snap = self._snap(p)
        where: Where = snap if snap is not None else p.pos
        try:
            text_id = self.ws.add_text(where, "文字", height=float(self.options["height"]))
        except SketchError as exc:
            self._fail(exc)
            return
        self.ws.selection = [text_id]
        self.finished = True


class _MultiClickTool(Tool):
    """Drawing tool that collects a fixed number of positions, then builds something."""

    steps = 3
    ctrl_selects = True

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.points: list[Where] = []
        self.cursor: Vec2 | None = None

    @property
    def busy(self) -> bool:
        return bool(self.points)

    def cancel(self) -> bool:
        was_busy = self.busy
        self.points = []
        self.cursor = None
        self._hint = None
        return was_busy

    def move(self, p: Pointer) -> None:
        snap = self._snap(p)
        self.cursor = snap.xy if snap is not None else p.pos

    def _accept(self, p: Pointer) -> Where | None:
        """The clicked position; None when it repeats the previous one."""
        snap = self._snap(p)
        where: Where = snap if snap is not None else p.pos
        if self.points and dist(_pos(where), _pos(self.points[-1])) < p.tol / 4.0:
            return None
        return where

    def click(self, p: Pointer) -> None:
        self.message = ""
        where = self._accept(p)
        if where is None:
            return
        self.cursor = _pos(where)
        self.points.append(where)
        if len(self.points) < self.steps:
            return
        points, self.points = self.points, []
        try:
            self.build(points)
        except SketchError as exc:
            self._fail(exc)
        self.cursor = None

    def build(self, points: list[Where]) -> None:
        raise NotImplementedError


class ThreePointArcTool(_MultiClickTool):
    """起點 → 終點 → 圓弧上的一點."""

    name = "arc_3pt"
    label = "三點圓弧"

    @property
    def prompt(self) -> str:
        return ("點選圓弧的起點", "點選圓弧的終點", "點選圓弧經過的一點")[len(self.points)]

    def build(self, points: list[Where]) -> None:
        self.ws.add_arc_three_points(points[0], points[1], _pos(points[2]))

    def preview(self) -> list[list[Vec2]]:
        if self.cursor is None or not self.points:
            return []
        a = _pos(self.points[0])
        if len(self.points) == 1:
            return [[a, self.cursor]]
        b = _pos(self.points[1])
        arc = arc_through(a, self.cursor, b)
        return [arc] if arc else [[a, b]]


class ThreePointCircleTool(_MultiClickTool):
    """周邊圓: three points on the circle."""

    name = "circle_3pt"
    label = "周邊圓"

    @property
    def prompt(self) -> str:
        return f"點選圓周上的第 {len(self.points) + 1} 個點"

    def build(self, points: list[Where]) -> None:
        self.ws.add_circle_three_points(*points)

    def preview(self) -> list[list[Vec2]]:
        if self.cursor is None or not self.points:
            return []
        if len(self.points) == 1:
            return [[_pos(self.points[0]), self.cursor]]
        found = cv.circumcircle(_pos(self.points[0]), _pos(self.points[1]), self.cursor)
        if found is None:
            return [[_pos(self.points[0]), _pos(self.points[1])]]
        return [circle_polyline(found[0], found[1])]


class SlotTool(_MultiClickTool):
    """直槽口: the two end centres, then the width."""

    name = "slot"
    label = "直槽口"

    @property
    def prompt(self) -> str:
        return ("點選槽口一端的圓心", "點選槽口另一端的圓心", "移動滑鼠決定槽口寬度後點一下")[len(self.points)]

    def _width(self, pos: Vec2, points: list[Where] | None = None) -> float:
        pts = self.points if points is None else points
        a, b = _pos(pts[0]), _pos(pts[1])
        d = cv.sub(b, a)
        length = math.hypot(*d)
        if length < 1e-9:
            return 0.0
        return 2.0 * abs(cv.cross(d, cv.sub(pos, a))) / length

    def build(self, points: list[Where]) -> None:
        width = self._width(_pos(points[2]), points)
        self.ws.add_slot(points[0], points[1], width)

    def move(self, p: Pointer) -> None:
        if len(self.points) == 2:
            self._hint = None
            self.cursor = p.pos
            return
        super().move(p)

    def _accept(self, p: Pointer) -> Where | None:
        if len(self.points) == 2:
            return p.pos
        return super()._accept(p)

    def preview(self) -> list[list[Vec2]]:
        if self.cursor is None or not self.points:
            return []
        a = _pos(self.points[0])
        if len(self.points) == 1:
            return [[a, self.cursor]]
        width = self._width(self.cursor)
        b = _pos(self.points[1])
        if width < 1e-9:
            return [[a, b]]
        return [*slot_outline(a, b, width / 2.0), [a, b]]

    def info(self) -> tuple[str, Vec2] | None:
        if len(self.points) == 2 and self.cursor is not None:
            return f"寬 {self._width(self.cursor):.2f}", self.cursor
        return None


class ThreePointRectangleTool(_MultiClickTool):
    """3 點邊角矩形: one side (two corners), then the height."""

    name = "rect_3pt"
    label = "3 點矩形"

    @property
    def prompt(self) -> str:
        return ("點選矩形的第一個角", "點選同一邊的另一個角", "移動滑鼠決定高度後點一下")[len(self.points)]

    def build(self, points: list[Where]) -> None:
        self.ws.add_three_point_rectangle(*(_pos(w) for w in points))

    def _corners(self) -> list[Vec2] | None:
        if self.cursor is None or len(self.points) < 2:
            return None
        a, b = _pos(self.points[0]), _pos(self.points[1])
        side = cv.sub(b, a)
        if math.hypot(*side) < 1e-9:
            return None
        n = cv.left_normal(side)
        shift = cv.scale(n, cv.dot(cv.sub(self.cursor, a), n))
        return [a, b, cv.add(b, shift), cv.add(a, shift), a]

    def preview(self) -> list[list[Vec2]]:
        if self.cursor is None or not self.points:
            return []
        if len(self.points) == 1:
            return [[_pos(self.points[0]), self.cursor]]
        corners = self._corners()
        return [corners] if corners else []


class ParallelogramTool(_MultiClickTool):
    """平行四邊形: three corners, the fourth follows."""

    name = "parallelogram"
    label = "平行四邊形"

    @property
    def prompt(self) -> str:
        return f"點選平行四邊形的第 {len(self.points) + 1} 個角（共三個，第四個自動產生）"

    def build(self, points: list[Where]) -> None:
        self.ws.add_parallelogram(*(_pos(w) for w in points))

    def preview(self) -> list[list[Vec2]]:
        if self.cursor is None or not self.points:
            return []
        pts = [*(_pos(w) for w in self.points), self.cursor]
        if len(pts) == 2:
            return [pts]
        a, b, c = pts
        d = (a[0] + c[0] - b[0], a[1] + c[1] - b[1])
        return [[a, b, c, d, a]]


class TangentArcTool(Tool):
    """切線弧: start on the end of a line or arc, then the end point of the new arc."""

    name = "arc_tangent"
    label = "切線弧"
    ctrl_selects = True

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.source: str | None = None
        self.start_point: str | None = None
        self.cursor: Vec2 | None = None

    @property
    def prompt(self) -> str:
        if self.source is None:
            return "點選要接續的直線或圓弧的端點"
        return "點選切線弧的終點"

    @property
    def busy(self) -> bool:
        return self.source is not None

    def cancel(self) -> bool:
        was_busy = self.busy
        self.source = self.start_point = self.cursor = None
        self._hint = None
        return was_busy

    def _source_at(self, point_id: str) -> str | None:
        """The newest line or arc that ends at ``point_id``."""
        sketch = self.ws.sketch
        found = None
        for entity in sketch.entities.values():
            if isinstance(entity, Line) and point_id in (entity.p1, entity.p2):
                found = entity.id
            elif isinstance(entity, Arc) and point_id in (entity.start, entity.end):
                found = entity.id
        return found

    def move(self, p: Pointer) -> None:
        snap = self._snap(p)
        self.cursor = snap.xy if snap is not None else p.pos

    def click(self, p: Pointer) -> None:
        self.message = ""
        snap = self._snap(p)
        if self.source is None:
            if snap is None or snap.kind != "point" or snap.point_id is None:
                self.message = "請點選直線或圓弧的端點"
                return
            source = self._source_at(snap.point_id)
            if source is None:
                self.message = "這個點不是直線或圓弧的端點"
                return
            self.source, self.start_point = source, snap.point_id
            self.cursor = snap.xy
            return
        assert self.start_point is not None
        try:
            self.ws.add_tangent_arc(self.source, self.start_point, snap if snap is not None else p.pos)
        except SketchError as exc:
            self._fail(exc)
        self.cancel()

    def _arc(self) -> list[Vec2] | None:
        if self.source is None or self.cursor is None or self.start_point is None:
            return None
        sketch = self.ws.sketch
        start = ops.xy(sketch, self.start_point)
        found = ops.tangent_arc_through(start, ops.end_tangent(sketch, self.source, self.start_point), self.cursor)
        if found is None:
            return None
        center, _radius, ccw = found
        return arc_polyline(center, start, self.cursor) if ccw else arc_polyline(center, self.cursor, start)

    def preview(self) -> list[list[Vec2]]:
        arc = self._arc()
        if arc is not None:
            return [arc]
        if self.source is not None and self.cursor is not None and self.start_point is not None:
            return [[ops.xy(self.ws.sketch, self.start_point), self.cursor]]
        return []


class PolygonTool(Tool):
    """多邊形: centre, then a point that sets the size and the turn."""

    name = "polygon"
    label = "多邊形"
    ctrl_selects = True
    option_defs = (
        Option("sides", "邊數", "int", 6, minimum=3),
        Option(
            "circle", "輔助圓", "choice", "outer",
            choices=(("outer", "外接圓（頂點在圓上）"), ("inner", "內切圓（邊與圓相切）")),
        ),
    )

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.center: Where | None = None
        self.cursor: Vec2 | None = None

    @property
    def prompt(self) -> str:
        return "點選多邊形的中心" if self.center is None else "移動滑鼠決定大小與方向後點一下"

    @property
    def busy(self) -> bool:
        return self.center is not None

    def cancel(self) -> bool:
        was_busy = self.busy
        self.center = self.cursor = None
        self._hint = None
        return was_busy

    def move(self, p: Pointer) -> None:
        if self.center is None:
            snap = self._snap(p)
            self.cursor = snap.xy if snap is not None else p.pos
        else:
            self._hint = None
            self.cursor = p.pos

    def _shape(self, pos: Vec2) -> tuple[float, float] | None:
        assert self.center is not None
        c = _pos(self.center)
        radius = dist(c, pos)
        if radius < 1e-9:
            return None
        return radius, math.atan2(pos[1] - c[1], pos[0] - c[0])

    def click(self, p: Pointer) -> None:
        self.message = ""
        if self.center is None:
            snap = self._snap(p)
            self.center = snap if snap is not None else p.pos
            self.cursor = _pos(self.center)
            return
        shape = self._shape(p.pos)
        if shape is None:
            return
        try:
            self.ws.add_polygon(
                self.center, shape[0], int(self.options["sides"]), shape[1], self.options["circle"] == "inner"
            )
        except SketchError as exc:
            self._fail(exc)
        self.cancel()

    def preview(self) -> list[list[Vec2]]:
        if self.center is None or self.cursor is None:
            return []
        c = _pos(self.center)
        shape = self._shape(self.cursor)
        if shape is None:
            return []
        radius, angle = shape
        sides = max(3, int(self.options["sides"]))
        pts = ops.polygon_vertices(c, radius, sides, angle, self.options["circle"] == "inner")
        return [[*pts, pts[0]], circle_polyline(c, radius), [c, self.cursor]]


class SplineTool(Tool):
    """雲形線: click the points the curve passes through; double-click or Esc finishes.

    Clicking the first point again (after at least three) closes the curve.
    """

    name = "spline"
    label = "雲形線"
    ctrl_selects = True

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.points: list[Where] = []
        self.cursor: Vec2 | None = None

    @property
    def busy(self) -> bool:
        return bool(self.points)

    @property
    def prompt(self) -> str:
        if not self.points:
            return "點選雲形線經過的第一個點"
        closable = "；再點第一個點可封閉" if len(self.points) >= 3 else ""
        return f"繼續點選經過的點（已有 {len(self.points)} 個），雙擊或按 Esc 完成{closable}"

    def move(self, p: Pointer) -> None:
        snap = self._snap(p)
        self.cursor = snap.xy if snap is not None else p.pos

    def _closes(self, pos: Vec2, tol: float) -> bool:
        return len(self.points) >= 3 and dist(pos, _pos(self.points[0])) <= tol

    def click(self, p: Pointer) -> None:
        self.message = ""
        snap = self._snap(p)
        where: Where = snap if snap is not None else p.pos
        pos = _pos(where)
        if self._closes(pos, p.tol):
            self._finish(closed=True)
            return
        if self.points and (dist(pos, _pos(self.points[0])) <= p.tol or dist(pos, _pos(self.points[-1])) < p.tol / 4.0):
            return  # the same spot again (a double click, or a close attempt with too few points)
        if isinstance(where, Snap) and where.kind == "point" and any(
            isinstance(w, Snap) and w.point_id == where.point_id for w in self.points
        ):
            return
        self.points.append(where)
        self.cursor = pos

    def double_click(self, p: Pointer) -> bool:
        self._finish(closed=False)
        return True

    def cancel(self) -> bool:
        was_busy = self.busy
        if len(self.points) >= 2:
            self._finish(closed=False)
        self.points = []
        self.cursor = None
        self._hint = None
        return was_busy

    def _finish(self, closed: bool) -> None:
        points, self.points = self.points, []
        self.cursor = None
        self._hint = None
        if len(points) < 2:
            return
        try:
            self.ws.add_spline(points, closed)
        except SketchError as exc:
            self._fail(exc)

    def preview(self) -> list[list[Vec2]]:
        pts = [_pos(w) for w in self.points]
        if self.cursor is not None and pts and dist(self.cursor, pts[-1]) > 1e-9:
            pts.append(self.cursor)
        if len(pts) < 2:
            return []
        closed = len(self.points) >= 3 and self.cursor is not None and dist(self.cursor, pts[0]) < 1e-9
        if closed:
            pts = pts[:-1]
        try:
            return [spl.sample_segments(spl.bezier_segments(pts, closed), 16)]
        except spl.SplineError:
            return [pts]


def _ellipse_preview(center: Vec2, major: Vec2, minor_toward: Vec2) -> tuple[spl.EllipseGeom, Vec2] | None:
    try:
        minor = SketchWorkspace.ellipse_minor_end(center, major, minor_toward)
        return spl.EllipseGeom(center, major, minor), minor
    except (SketchError, spl.SplineError):
        return None


class EllipseTool(_MultiClickTool):
    """橢圓: 中心 → 長軸端點 → 短軸端點 (the two radii are perpendicular; their construction axes are kept)."""

    name = "ellipse"
    label = "橢圓"
    steps = 3

    @property
    def prompt(self) -> str:
        return ("點選橢圓的中心", "點選長軸的端點（決定長軸半徑與方向）", "點選短軸的端點（決定短軸半徑）")[len(self.points)]

    def build(self, points: list[Where]) -> None:
        self.ws.add_ellipse(points[0], points[1], _pos(points[2]))

    def preview(self) -> list[list[Vec2]]:
        if not self.points or self.cursor is None:
            return []
        c = _pos(self.points[0])
        if len(self.points) == 1:
            return [[c, self.cursor]]
        a = _pos(self.points[1])
        made = _ellipse_preview(c, a, self.cursor)
        if made is None:
            return [[c, a]]
        geom, minor = made
        return [geom.sample(0.0, spl.TWO_PI), [c, a], [c, minor]]


class PartialEllipseTool(_MultiClickTool):
    """部分橢圓: 中心 → 長軸端點 → 短軸端點 → 圓弧起點 → 圓弧終點 (逆時針)."""

    name = "ellipse_partial"
    label = "部分橢圓"
    steps = 5

    @property
    def prompt(self) -> str:
        return (
            "點選橢圓的中心",
            "點選長軸的端點（決定長軸半徑與方向）",
            "點選短軸的端點（決定短軸半徑）",
            "點選圓弧的起點（落在橢圓上）",
            "點選圓弧的終點（從起點逆時針畫到這裡）",
        )[len(self.points)]

    def build(self, points: list[Where]) -> None:
        self.ws.add_ellipse(points[0], points[1], _pos(points[2]), _pos(points[3]), _pos(points[4]))

    def preview(self) -> list[list[Vec2]]:
        if not self.points or self.cursor is None:
            return []
        c = _pos(self.points[0])
        if len(self.points) == 1:
            return [[c, self.cursor]]
        a = _pos(self.points[1])
        if len(self.points) == 2:
            made = _ellipse_preview(c, a, self.cursor)
            if made is None:
                return [[c, a]]
            geom, minor = made
            return [geom.sample(0.0, spl.TWO_PI), [c, a], [c, minor]]
        made = _ellipse_preview(c, a, _pos(self.points[2]))
        if made is None:
            return []
        geom, minor = made
        shapes = [[c, a], [c, minor]]
        if len(self.points) == 3:
            return [geom.sample(0.0, spl.TWO_PI), *shapes, [c, self.cursor]]
        t0 = geom.param(_pos(self.points[3]))
        sweep = spl.arc_sweep(t0, geom.param(self.cursor))
        return [geom.sample(t0, sweep), *shapes]


TOOLS: dict[str, Callable[[SketchWorkspace], Tool]] = {
    "text": TextTool,
    "spline": SplineTool,
    "ellipse": EllipseTool,
    "ellipse_partial": PartialEllipseTool,
    "centerline": CenterlineTool,
    "point": PointTool,
    "arc_3pt": ThreePointArcTool,
    "arc_tangent": TangentArcTool,
    "circle_3pt": ThreePointCircleTool,
    "slot": SlotTool,
    "polygon": PolygonTool,
    "rect_3pt": ThreePointRectangleTool,
    "parallelogram": ParallelogramTool,
}
