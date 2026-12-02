"""Sketch editing tools: trim, extend, fillet, chamfer, offset, mirror, patterns, move / copy /
rotate / scale and convert entities (no Qt, no VTK; state machines on 2D pointers)."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from shincad.gui.sketch.geometry2d import (
    Vec2,
    dist,
    entity_polyline,
    pick,
    point_segment_distance,
    xy,
)
from shincad.gui.sketch.tools import Option, Pointer, Tool
from shincad.gui.sketch.workspace import SketchWorkspace
from shincad.sketch import curves as cv
from shincad.sketch import ops
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Arc, Circle, Ellipse, Line, Point, Sketch, Spline

CURVE_KINDS = ("line", "circle", "arc", "spline", "ellipse")


def trial_polylines(ws: SketchWorkspace, fn: Callable[[Sketch], list[str] | None]) -> list[list[Vec2]]:
    """Run ``fn`` on a copy of the sketch and return the polylines of the entities it reports."""
    probe = ws.sketch.copy()
    try:
        ids = fn(probe)
    except (SketchError, ValueError, ZeroDivisionError):
        return []
    out: list[list[Vec2]] = []
    for entity_id in ids or []:
        entity = probe.entities.get(entity_id)
        if entity is not None and not isinstance(entity, Point):
            out.append(entity_polyline(probe, entity_id))
    return out


def segment_intersection(a: Vec2, b: Vec2, c: Vec2, d: Vec2) -> tuple[float, Vec2] | None:
    """(parameter along a-b, point) where the two segments cross, or None."""
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    denom = r[0] * s[1] - r[1] * s[0]
    if abs(denom) < 1e-12:
        return None
    qp = (c[0] - a[0], c[1] - a[1])
    t = (qp[0] * s[1] - qp[1] * s[0]) / denom
    u = (qp[0] * r[1] - qp[1] * r[0]) / denom
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return t, (a[0] + r[0] * t, a[1] + r[1] * t)
    return None


def polyline_distance(poly: tuple[Vec2, ...] | list[Vec2], pos: Vec2) -> float:
    if len(poly) == 1:
        return dist(poly[0], pos)
    return min(point_segment_distance(pos, a, b) for a, b in zip(poly, poly[1:]))


# -- trim and extend -----------------------------------------------------------------------------


class TrimTool(Tool):
    """剪力修剪 (drag across segments, or click one) and 邊角 (two lines to their crossing)."""

    name = "trim"
    label = "剪力修剪"
    option_defs = (
        Option(
            "mode", "方式", "choice", "power",
            choices=(("power", "剪力修剪（拖曳劃過或點選要刪除的線段）"), ("corner", "邊角（兩條線修剪或延伸到交點）")),
        ),
    )

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.path: list[Vec2] = []
        self.corner_first: tuple[str, Vec2] | None = None
        self._span: list[Vec2] | None = None

    @property
    def prompt(self) -> str:
        if self.options["mode"] == "corner":
            return "點選要保留的第一條線" if self.corner_first is None else "點選要保留的第二條線"
        return "點一下要刪除的線段，或按住滑鼠拖曳劃過多條線段"

    def option_changed(self, key: str) -> None:
        self.corner_first = None
        self._span = None

    def cancel(self) -> bool:
        busy = bool(self.path) or self.corner_first is not None
        self.path = []
        self.corner_first = None
        self._span = None
        self.ws.hover = None
        return busy

    def highlight(self) -> list[str]:
        return [self.corner_first[0]] if self.corner_first else []

    def _target(self, p: Pointer, kinds: tuple[str, ...] = CURVE_KINDS) -> str | None:
        return pick(self.ws.sketch, p.pos, p.tol, kinds)

    def move(self, p: Pointer) -> None:
        if self._press is not None:
            self._span = None
            return
        target = self._target(p, ("line",) if self.options["mode"] == "corner" else CURVE_KINDS)
        self.ws.hover = target
        self._span = ops.trim_span(self.ws.sketch, target, p.pos) if target and self.options["mode"] == "power" else None

    def preview(self) -> list[list[Vec2]]:
        if len(self.path) > 1:
            return [list(self.path)]
        return [self._span] if self._span else []

    def press(self, p: Pointer) -> None:
        super().press(p)
        self.path = [p.pos]

    def drag(self, p: Pointer) -> None:
        super().drag(p)
        if self._moved and self.options["mode"] == "power":
            self.path.append(p.pos)

    def release(self, p: Pointer) -> None:
        if self._moved and self._press is not None and self.options["mode"] == "power":
            self.path.append(p.pos)
            path, self.path = self.path, []
            self._press = None
            self._moved = False
            self._power_trim(path, p.tol)
            return
        self.path = []
        super().release(p)

    def _crossings(self, path: list[Vec2]) -> list[tuple[str, Vec2]]:
        polys = {
            i: entity_polyline(self.ws.sketch, i)
            for i, e in self.ws.sketch.entities.items()
            if not isinstance(e, Point)
        }
        found: list[tuple[str, Vec2]] = []
        for a, b in zip(path, path[1:]):
            here: list[tuple[float, str, Vec2]] = []
            for entity_id, poly in polys.items():
                for c, d in zip(poly, poly[1:]):
                    hit = segment_intersection(a, b, c, d)
                    if hit is not None:
                        here.append((hit[0], entity_id, hit[1]))
            here.sort(key=lambda item: item[0])
            found.extend((entity_id, pt) for _t, entity_id, pt in here)
        return found

    def _power_trim(self, path: list[Vec2], tol: float) -> None:
        self.message = ""
        crossings = self._crossings(path)
        if not crossings:
            self.message = "劃過的路徑沒有碰到任何線段"
            return
        try:
            self.ws.trim_many(crossings, tol)
        except SketchError as exc:
            self._fail(exc)

    def click(self, p: Pointer) -> None:
        self.message = ""
        if self.options["mode"] == "corner":
            self._click_corner(p)
            return
        target = self._target(p)
        if target is None:
            return
        try:
            self.ws.trim(target, p.pos)
        except SketchError as exc:
            self._fail(exc)
        self._span = None

    def _click_corner(self, p: Pointer) -> None:
        target = self._target(p, ("line",))
        if target is None:
            return
        if self.corner_first is None:
            self.corner_first = (target, p.pos)
            self.ws.selection = [target]
            return
        first = self.corner_first
        self.corner_first = None
        self.ws.selection = []
        try:
            self.ws.trim_corner(first, (target, p.pos))
        except SketchError as exc:
            self._fail(exc)


class ExtendTool(Tool):
    """延伸: lengthen the end nearest to the click until it meets other geometry."""

    name = "extend"
    label = "延伸"

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self._span: list[Vec2] | None = None

    @property
    def prompt(self) -> str:
        return "點選要延伸的直線、圓弧、雲形線或部分橢圓（靠近要延伸的那一端）"

    def move(self, p: Pointer) -> None:
        target = pick(self.ws.sketch, p.pos, p.tol, ("line", "arc", "spline", "ellipse"))
        self.ws.hover = target
        self._span = ops.extend_span(self.ws.sketch, target, p.pos) if target else None

    def preview(self) -> list[list[Vec2]]:
        return [self._span] if self._span else []

    def cancel(self) -> bool:
        self.ws.hover = None
        self._span = None
        return False

    def click(self, p: Pointer) -> None:
        self.message = ""
        target = pick(self.ws.sketch, p.pos, p.tol, ("line", "arc", "spline", "ellipse"))
        if target is None:
            return
        try:
            self.ws.extend(target, p.pos)
        except SketchError as exc:
            self._fail(exc)
        self._span = None


# -- fillet and chamfer ----------------------------------------------------------------------------


class _CornerTool(Tool):
    """Common part of 圓角 and 倒角: pick the corner of two lines (its point, or the two lines)."""

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.first_line: str | None = None
        self.corner: str | None = None

    def cancel(self) -> bool:
        busy = self.first_line is not None
        self.first_line = self.corner = None
        self.ws.hover = None
        return busy

    def highlight(self) -> list[str]:
        return [self.first_line] if self.first_line else []

    def _corner_at(self, p: Pointer) -> str | None:
        sketch = self.ws.sketch
        best: tuple[float, str] | None = None
        for pid in ops.corner_points(sketch):
            d = dist(xy(sketch, pid), p.pos)
            if d <= p.tol * 1.5 and (best is None or d < best[0]):
                best = (d, pid)
        return best[1] if best else None

    def _corner_of_lines(self, a: str, b: str) -> str | None:
        sketch = self.ws.sketch
        la, lb = sketch.get(a), sketch.get(b)
        if not isinstance(la, Line) or not isinstance(lb, Line):
            return None
        shared = {la.p1, la.p2} & {lb.p1, lb.p2}
        return next(iter(shared)) if len(shared) == 1 else None

    def move(self, p: Pointer) -> None:
        self.corner = self._corner_at(p)
        self.ws.hover = self.corner

    def click(self, p: Pointer) -> None:
        self.message = ""
        corner = self._corner_at(p)
        if corner is None:
            line = pick(self.ws.sketch, p.pos, p.tol, ("line",))
            if line is None:
                return
            if self.first_line is None or self.first_line == line:
                self.first_line = line
                return
            corner = self._corner_of_lines(self.first_line, line)
            if corner is None:
                self.message = "這兩條線沒有共用的角點"
                self.first_line = None
                return
        self.first_line = None
        try:
            self.apply_at(corner)
        except SketchError as exc:
            self._fail(exc)
        self.ws.hover = None

    def apply_at(self, corner: str) -> None:
        raise NotImplementedError

    def trial(self, sketch: Sketch, corner: str) -> list[str] | None:
        raise NotImplementedError

    def preview(self) -> list[list[Vec2]]:
        if self.corner is None:
            return []
        corner = self.corner
        return trial_polylines(self.ws, lambda sk: self.trial(sk, corner))


class FilletTool(_CornerTool):
    name = "fillet_sketch"
    label = "草圖圓角"
    option_defs = (
        Option("radius", "半徑", "float", 5.0, unit="mm", minimum=0.001),
        Option("dimension", "加入半徑尺寸", "bool", True),
    )

    @property
    def prompt(self) -> str:
        return "點選要倒圓角的角（或依序點選相交的兩條線）"

    def apply_at(self, corner: str) -> None:
        self.ws.fillet(corner, float(self.options["radius"]), bool(self.options["dimension"]))

    def trial(self, sketch: Sketch, corner: str) -> list[str] | None:
        return [ops.fillet_corner(sketch, corner, float(self.options["radius"]), add_dimension=False)]


class ChamferTool(_CornerTool):
    name = "chamfer_sketch"
    label = "草圖倒角"
    option_defs = (
        Option(
            "mode", "方式", "choice", "distance",
            choices=(("distance", "距離－距離"), ("angle", "角度－距離")),
        ),
        Option("distance", "距離 1", "float", 5.0, unit="mm", minimum=0.001),
        Option("equal", "距離 2 與距離 1 相等", "bool", True),
        Option("distance2", "距離 2", "float", 5.0, unit="mm", minimum=0.001),
        Option("angle", "角度", "float", 45.0, unit="度", minimum=0.1),
    )

    @property
    def prompt(self) -> str:
        return "點選要倒角的角（或依序點選相交的兩條線）"

    def _args(self) -> tuple[float, float | None, float | None]:
        distance = float(self.options["distance"])
        if self.options["mode"] == "angle":
            return distance, None, float(self.options["angle"])
        second = None if self.options["equal"] else float(self.options["distance2"])
        return distance, second, None

    def apply_at(self, corner: str) -> None:
        distance, second, angle = self._args()
        self.ws.chamfer(corner, distance, second, angle)

    def trial(self, sketch: Sketch, corner: str) -> list[str] | None:
        distance, second, angle = self._args()
        return [ops.chamfer_corner(sketch, corner, distance, second, angle=angle)]


# -- offset ----------------------------------------------------------------------------------------


class OffsetTool(Tool):
    """偏移圖元: pick the geometry (its whole chain when 「選擇鏈」 is on), then click on the side to offset to."""

    name = "offset"
    label = "偏移圖元"
    option_defs = (
        Option("distance", "偏移距離", "float", 3.0, unit="mm", minimum=0.001),
        Option("chain", "選擇鏈（連在一起的線與弧）", "bool", True),
        Option("reverse", "反向", "bool", False),
        Option("bidirectional", "雙向", "bool", False),
        Option("construction", "做成建構線", "bool", False),
        Option("dimension", "加入偏移尺寸與平行限制", "bool", True),
    )

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.source: list[str] = []
        self.cursor: Vec2 | None = None

    @property
    def prompt(self) -> str:
        return "點選要偏移的圖元" if not self.source else "移動滑鼠決定偏移的方向，再點一下完成"

    def begin(self) -> None:
        chosen = [i for i in self.ws.selection if isinstance(self.ws.sketch.entities.get(i), (Line, Arc, Circle, Spline, Ellipse))]
        if chosen:
            self.ws.selection = []
            self._set_source(chosen)

    def _set_source(self, ids: list[str]) -> None:
        if self.options["chain"]:
            expanded: list[str] = []
            for entity_id in ids:
                for member in ops.expand_chain(self.ws.sketch, entity_id):
                    if member not in expanded:
                        expanded.append(member)
            ids = expanded
        self.source = ids

    def option_changed(self, key: str) -> None:
        if key == "chain" and self.source:
            self._set_source(list(self.source))

    def highlight(self) -> list[str]:
        return list(self.source)

    def cancel(self) -> bool:
        busy = bool(self.source)
        self.source = []
        self.cursor = None
        self.ws.hover = None
        return busy

    def _args(self) -> dict:
        return {
            "reverse": bool(self.options["reverse"]),
            "bidirectional": bool(self.options["bidirectional"]),
            "construction": bool(self.options["construction"]),
            "add_dimension": bool(self.options["dimension"]),
        }

    def move(self, p: Pointer) -> None:
        self.cursor = p.pos
        if not self.source:
            self.ws.hover = pick(self.ws.sketch, p.pos, p.tol, CURVE_KINDS)

    def preview(self) -> list[list[Vec2]]:
        if not self.source or self.cursor is None:
            return []
        side, distance, args = self.cursor, float(self.options["distance"]), self._args()
        return trial_polylines(self.ws, lambda sk: ops.offset_entities(sk, self.source, distance, side, **args))

    def click(self, p: Pointer) -> None:
        self.message = ""
        if not self.source:
            target = pick(self.ws.sketch, p.pos, p.tol, CURVE_KINDS)
            if target is not None:
                self._set_source([target])
            return
        try:
            self.ws.offset(self.source, float(self.options["distance"]), p.pos, **self._args())
        except SketchError as exc:
            self._fail(exc)
            return
        self.source = []
        self.ws.hover = None


# -- tools that act on a chosen set of entities -------------------------------------------------------


class _PickSetTool(Tool):
    """Collects entities by clicking (or takes the current selection), then acts on them."""

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.working: list[str] = []
        self.phase = "pick"
        self.cursor: Vec2 | None = None
        #: Set when ``begin`` already did the job; the editor then returns to the select tool.
        self.finished = False

    def begin(self) -> None:
        chosen = self.ws.selected_entities()
        if chosen:
            self.working = chosen
            self.ws.selection = []
            self.after_pick()

    def after_pick(self) -> None:
        """Called when entities are chosen by the selection or by the 「下一步」 button."""

    def highlight(self) -> list[str]:
        return list(self.working)

    def cancel(self) -> bool:
        busy = bool(self.working) or self.phase != "pick"
        self.working = []
        self.phase = "pick"
        self.cursor = None
        self.ws.hover = None
        return busy

    def move(self, p: Pointer) -> None:
        self.cursor = p.pos
        self.ws.hover = pick(self.ws.sketch, p.pos, p.tol)

    def _toggle(self, p: Pointer) -> bool:
        target = pick(self.ws.sketch, p.pos, p.tol)
        if target is None:
            return False
        if target in self.working:
            self.working.remove(target)
        else:
            self.working.append(target)
        return True

    def click(self, p: Pointer) -> None:
        self.message = ""
        if self.phase == "pick":
            self._toggle(p)
            return
        self.click_phase(p)

    def click_phase(self, p: Pointer) -> None:
        """A click in a phase after the picking one."""

    def _run(self, fn: Callable[[], object]) -> bool:
        try:
            fn()
        except SketchError as exc:
            self._fail(exc)
            return False
        self.working = []
        self.phase = "pick"
        self.cursor = None
        return True


class MirrorTool(_PickSetTool):
    name = "mirror_sketch"
    label = "鏡射圖元"

    @property
    def prompt(self) -> str:
        if self.phase == "pick":
            return "點選要鏡射的圖元（可多個），再按「下一步」；或先選好圖元與一條中心線"
        return "點選鏡射軸（一條直線或中心線）"

    def begin(self) -> None:
        super().begin()
        axes = [i for i in self.working if isinstance(self.ws.sketch.entities.get(i), Line) and self.ws.sketch.get(i).construction]  # type: ignore[union-attr]
        if len(axes) == 1 and len(self.working) > 1:
            rest = [i for i in self.working if i != axes[0]]
            self.finished = self._run(lambda: self.ws.mirror(rest, axes[0]))

    def after_pick(self) -> None:
        self.phase = "axis"

    def actions(self) -> list[tuple[str, str]]:
        if self.phase == "pick":
            return [("next", "下一步：選擇鏡射軸")] if self.working else []
        return [("back", "重新選擇圖元")]

    def invoke(self, key: str) -> None:
        if key == "next" and self.working:
            self.phase = "axis"
        elif key == "back":
            self.phase = "pick"

    def click_phase(self, p: Pointer) -> None:
        axis = pick(self.ws.sketch, p.pos, p.tol, ("line",))
        if axis is None or axis in self.working:
            self.message = "請點選一條不在鏡射對象內的直線作為鏡射軸"
            return
        self._run(lambda: self.ws.mirror(list(self.working), axis))

    def move(self, p: Pointer) -> None:
        self.cursor = p.pos
        self.ws.hover = pick(self.ws.sketch, p.pos, p.tol, ("line",) if self.phase == "axis" else None)

    def preview(self) -> list[list[Vec2]]:
        axis = self.ws.hover
        if self.phase != "axis" or axis is None or axis in self.working:
            return []
        if not isinstance(self.ws.sketch.entities.get(axis), Line):
            return []
        working = list(self.working)
        return trial_polylines(self.ws, lambda sk: ops.mirror_entities(sk, working, axis))


class _PatternTool(_PickSetTool):
    def actions(self) -> list[tuple[str, str]]:
        return [("apply", "套用")] if self.working else []

    def invoke(self, key: str) -> None:
        if key == "apply":
            self.apply()

    def apply(self) -> bool:
        if not self.working:
            self.message = "請先選取要複製排列的圖元"
            return False
        return self._run(self.build)

    def build(self) -> None:
        raise NotImplementedError

    def trial(self, sketch: Sketch) -> list[str] | None:
        raise NotImplementedError

    def preview(self) -> list[list[Vec2]]:
        if not self.working:
            return []
        return trial_polylines(self.ws, self.trial)


class LinearPatternTool(_PatternTool):
    name = "pattern_linear_sketch"
    label = "直線草圖複製排列"
    option_defs = (
        Option("spacing", "間距", "float", 10.0, unit="mm"),
        Option("count", "實例數（含原件）", "int", 3, minimum=1),
        Option("angle", "方向（從 +X 起算）", "float", 0.0, unit="度"),
        Option("spacing2", "方向 2 間距", "float", 10.0, unit="mm"),
        Option("count2", "方向 2 實例數", "int", 1, minimum=1),
    )

    @property
    def prompt(self) -> str:
        return "點選要複製排列的圖元，填好間距與數量後按「套用」"

    def _kwargs(self) -> dict:
        o = self.options
        return {
            "spacing": float(o["spacing"]), "count": int(o["count"]), "angle": float(o["angle"]),
            "spacing2": float(o["spacing2"]), "count2": int(o["count2"]),
        }

    def build(self) -> None:
        self.ws.pattern_linear(list(self.working), **self._kwargs())

    def trial(self, sketch: Sketch) -> list[str] | None:
        return ops.linear_pattern(sketch, list(self.working), **self._kwargs())


class CircularPatternTool(_PatternTool):
    name = "pattern_circular_sketch"
    label = "環狀草圖複製排列"
    option_defs = (
        Option("count", "實例數（含原件）", "int", 5, minimum=2),
        Option("angle", "總角度", "float", 360.0, unit="度"),
        Option("equal", "等距", "bool", True),
    )

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        #: Centre of the pattern (origin until a point is clicked).
        self.center: Vec2 = (0.0, 0.0)

    @property
    def prompt(self) -> str:
        return "點選要複製排列的圖元；點一個點可改變旋轉中心（預設為原點），再按「套用」"

    def cancel(self) -> bool:
        self.center = (0.0, 0.0)
        return super().cancel()

    def click(self, p: Pointer) -> None:
        self.message = ""
        point = pick(self.ws.sketch, p.pos, p.tol, ("point",))
        if point is not None:
            self.center = xy(self.ws.sketch, point)
            self.message = f"旋轉中心：({self.center[0]:.2f}, {self.center[1]:.2f})"
            return
        self._toggle(p)

    def _kwargs(self) -> dict:
        o = self.options
        return {"count": int(o["count"]), "angle": float(o["angle"]), "equal_spacing": bool(o["equal"])}

    def build(self) -> None:
        self.ws.pattern_circular(list(self.working), self.center, **self._kwargs())

    def trial(self, sketch: Sketch) -> list[str] | None:
        return ops.circular_pattern(sketch, list(self.working), self.center, **self._kwargs())


class _TransformTool(_PickSetTool):
    """Move / copy / rotate / scale: pick entities, a base point, then the amount."""

    copy_mode = False

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.base: Vec2 | None = None

    def after_pick(self) -> None:
        self.phase = "base"

    def cancel(self) -> bool:
        self.base = None
        return super().cancel()

    def actions(self) -> list[tuple[str, str]]:
        if self.phase == "pick":
            return [("next", "下一步：指定基準點")] if self.working else []
        return [("apply", "套用"), ("back", "重新選擇圖元")]

    def invoke(self, key: str) -> None:
        if key == "next" and self.working:
            self.phase = "base"
        elif key == "back":
            self.phase = "pick"
            self.base = None
        elif key == "apply" and self.working:
            self._run(self.build)

    def click_phase(self, p: Pointer) -> None:
        snap = self._snap(p)
        pos = snap.xy if snap is not None else p.pos
        if self.phase == "base":
            self.base = pos
            self.phase = "amount"
            self.after_base()
            return
        self.click_amount(pos)

    def after_base(self) -> None:
        """The base point was chosen."""

    def click_amount(self, pos: Vec2) -> None:
        """A click once the base point is known (move: the target)."""

    def move(self, p: Pointer) -> None:
        if self.phase == "pick":
            self.cursor = p.pos
            self.ws.hover = pick(self.ws.sketch, p.pos, p.tol)
            return
        snap = self._snap(p)
        self.cursor = snap.xy if snap is not None else p.pos
        self.ws.hover = None

    def build(self) -> None:
        raise NotImplementedError

    def trial(self, sketch: Sketch) -> list[str] | None:
        raise NotImplementedError

    def preview(self) -> list[list[Vec2]]:
        if not self.working or self.phase == "pick":
            return []
        return trial_polylines(self.ws, self.trial)


class MoveTool(_TransformTool):
    name = "move_entities"
    label = "移動圖元"
    option_defs = (
        Option("dx", "X 位移", "float", 0.0, unit="mm"),
        Option("dy", "Y 位移", "float", 0.0, unit="mm"),
    )

    @property
    def prompt(self) -> str:
        if self.phase == "pick":
            return "點選要移動的圖元，再按「下一步」"
        if self.phase == "base":
            return "點選基準點，或直接輸入位移後按「套用」"
        return "點選目標位置（或輸入位移後按「套用」）"

    def _delta(self) -> tuple[float, float]:
        if self.phase == "amount" and self.base is not None and self.cursor is not None:
            return self.cursor[0] - self.base[0], self.cursor[1] - self.base[1]
        return float(self.options["dx"]), float(self.options["dy"])

    def click_amount(self, pos: Vec2) -> None:
        assert self.base is not None
        dx, dy = pos[0] - self.base[0], pos[1] - self.base[1]
        self._run(lambda: self.ws.move(list(self.working), dx, dy, copy=self.copy_mode))

    def build(self) -> None:
        self.ws.move(list(self.working), float(self.options["dx"]), float(self.options["dy"]), copy=self.copy_mode)

    def trial(self, sketch: Sketch) -> list[str] | None:
        dx, dy = self._delta()
        return ops.move_entities(sketch, list(self.working), dx, dy, copy=True)


class CopyTool(MoveTool):
    name = "copy_entities"
    label = "複製圖元"
    copy_mode = True

    @property
    def prompt(self) -> str:
        return super().prompt.replace("移動", "複製")


class RotateTool(_TransformTool):
    name = "rotate_entities"
    label = "旋轉圖元"
    option_defs = (
        Option("angle", "角度（逆時針為正）", "float", 90.0, unit="度"),
        Option("copy", "複製（保留原圖元）", "bool", False),
    )

    @property
    def prompt(self) -> str:
        if self.phase == "pick":
            return "點選要旋轉的圖元，再按「下一步」"
        if self.phase == "base":
            return "點選旋轉中心"
        return "輸入角度後按「套用」"

    def build(self) -> None:
        center = self.base or (0.0, 0.0)
        self.ws.rotate(list(self.working), center, float(self.options["angle"]), bool(self.options["copy"]))

    def trial(self, sketch: Sketch) -> list[str] | None:
        center = self.base or (0.0, 0.0)
        return ops.rotate_entities(sketch, list(self.working), center, float(self.options["angle"]), copy=True)


class ScaleTool(_TransformTool):
    name = "scale_entities"
    label = "縮放圖元"
    option_defs = (
        Option("factor", "比例", "float", 2.0, minimum=0.001),
        Option("copy", "複製（保留原圖元）", "bool", False),
    )

    @property
    def prompt(self) -> str:
        if self.phase == "pick":
            return "點選要縮放的圖元，再按「下一步」"
        if self.phase == "base":
            return "點選縮放的基準點"
        return "輸入比例後按「套用」"

    def build(self) -> None:
        center = self.base or (0.0, 0.0)
        self.ws.scale(list(self.working), center, float(self.options["factor"]), bool(self.options["copy"]))

    def trial(self, sketch: Sketch) -> list[str] | None:
        center = self.base or (0.0, 0.0)
        return ops.scale_entities(sketch, list(self.working), center, float(self.options["factor"]), copy=True)


# -- convert entities --------------------------------------------------------------------------------


@dataclass(frozen=True)
class ConvertItem:
    """Something that can be converted: a model edge or an entity of another sketch, already projected."""

    key: str
    label: str
    curves: tuple
    polyline: tuple[Vec2, ...]
    #: Per curve the persistent source that keeps its converted copy linked to the model (None: a plain copy).
    #: Empty: nothing is linked (no model behind it).
    sources: tuple = ()


@dataclass
class ConvertContext:
    """What the editor tells the convert tool about the model."""

    items: Callable[[], list[ConvertItem]]
    #: Keys of what is selected in the 3D view / feature tree (faces give all their edges).
    selected_keys: Callable[[], list[str]] = field(default=lambda: [])
    #: Keys of the edges of the face the sketch lies on.
    face_keys: Callable[[], list[str]] = field(default=lambda: [])


class ConvertTool(Tool):
    name = "convert_entities"
    label = "轉換圖元"

    def __init__(self, ws: SketchWorkspace, context: ConvertContext | None = None) -> None:
        super().__init__(ws)
        self.context = context
        self.items: dict[str, ConvertItem] = {}
        self.chosen: list[str] = []
        self.hover_key: str | None = None
        self._loaded = False

    def begin(self) -> None:
        self._load()
        if not self.chosen and self.context is not None:
            # a model selection made before the tool was picked is taken right away
            self.chosen = [k for k in self.context.selected_keys() if k in self.items]

    def _load(self) -> None:
        if self._loaded or self.context is None:
            return
        self._loaded = True
        self.items = {item.key: item for item in self.context.items()}

    @property
    def prompt(self) -> str:
        return "點選要轉換的模型邊線（可多個），再按「轉換」；轉換出的直線／圓／圓弧／橢圓／雲形線會連動模型（在邊線上），可在右鍵選單「中斷連結」"

    def actions(self) -> list[tuple[str, str]]:
        buttons: list[tuple[str, str]] = []
        if self.chosen:
            buttons.append(("apply", f"轉換（{len(self.chosen)} 條）"))
            buttons.append(("clear", "清除選取"))
        if self.context is not None:
            buttons.append(("selected", "加入 3D 選取的面／邊"))
            buttons.append(("face", "加入草圖所在面的邊線"))
        return buttons

    def invoke(self, key: str) -> None:
        self._load()
        if key in ("selected", "face") and self.context is None:
            return
        if key == "apply":
            self.apply()
        elif key == "clear":
            self.chosen = []
        elif key == "selected":
            self._add([k for k in self.context.selected_keys() if k in self.items])  # type: ignore[union-attr]
            if not self.chosen:
                self.message = "3D 視窗沒有選取面或邊"
        elif key == "face":
            self._add([k for k in self.context.face_keys() if k in self.items])  # type: ignore[union-attr]
            if not self.chosen:
                self.message = "這張草圖不是畫在模型的面上"

    def _add(self, keys: list[str]) -> None:
        for key in keys:
            if key not in self.chosen:
                self.chosen.append(key)

    def cancel(self) -> bool:
        busy = bool(self.chosen)
        self.chosen = []
        self.hover_key = None
        return busy

    def _item_at(self, p: Pointer) -> str | None:
        best: tuple[float, str] | None = None
        for key, item in self.items.items():
            d = polyline_distance(item.polyline, p.pos)
            if d <= p.tol and (best is None or d < best[0]):
                best = (d, key)
        return best[1] if best else None

    def move(self, p: Pointer) -> None:
        self._load()
        self.hover_key = self._item_at(p)

    def click(self, p: Pointer) -> None:
        self.message = ""
        self._load()
        key = self._item_at(p)
        if key is None:
            return
        if key in self.chosen:
            self.chosen.remove(key)
        else:
            self.chosen.append(key)

    def preview(self) -> list[list[Vec2]]:
        keys = [*self.chosen, *([self.hover_key] if self.hover_key and self.hover_key not in self.chosen else [])]
        return [list(self.items[k].polyline) for k in keys if k in self.items]

    def apply(self) -> bool:
        if not self.chosen:
            self.message = "請先點選要轉換的邊線"
            return False
        pairs: list[tuple[tuple, dict | None]] = []
        for key in self.chosen:
            item = self.items.get(key)
            if item is None:
                continue
            for index, curve in enumerate(item.curves):
                source = item.sources[index] if index < len(item.sources) else None
                pairs.append((curve, source))
        try:
            self.ws.convert_linked(pairs)
        except SketchError as exc:
            self._fail(exc)
            return False
        self.chosen = []
        return True


TOOLS: dict[str, Callable[[SketchWorkspace, object], Tool]] = {
    "trim": lambda ws, ctx: TrimTool(ws),
    "extend": lambda ws, ctx: ExtendTool(ws),
    "fillet_sketch": lambda ws, ctx: FilletTool(ws),
    "chamfer_sketch": lambda ws, ctx: ChamferTool(ws),
    "offset": lambda ws, ctx: OffsetTool(ws),
    "mirror_sketch": lambda ws, ctx: MirrorTool(ws),
    "pattern_linear_sketch": lambda ws, ctx: LinearPatternTool(ws),
    "pattern_circular_sketch": lambda ws, ctx: CircularPatternTool(ws),
    "move_entities": lambda ws, ctx: MoveTool(ws),
    "copy_entities": lambda ws, ctx: CopyTool(ws),
    "rotate_entities": lambda ws, ctx: RotateTool(ws),
    "scale_entities": lambda ws, ctx: ScaleTool(ws),
    "convert_entities": lambda ws, ctx: ConvertTool(ws, ctx if isinstance(ctx, ConvertContext) else None),
}
