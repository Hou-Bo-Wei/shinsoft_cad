"""Sketch tool state machines driven by 2D pointer events (no Qt, no VTK).

The editor converts mouse events into :class:`Pointer` values (sketch-plane
millimetres plus the pixel size at the current zoom) and feeds them to the
active tool; tests feed synthetic pointers directly.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from shincad.gui.sketch import dimensioning
from shincad.gui.sketch.geometry2d import (
    Snap,
    Vec2,
    arc_polyline,
    axis_inference,
    circle_polyline,
    dist,
    pick,
    snap_point,
    xy,
)
from shincad.gui.sketch.workspace import SketchWorkspace, Where
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Arc, Circle, Line

#: Pixels of pointer travel before a press turns into a drag.
DRAG_THRESHOLD_PX = 3.0
#: Pixel radius of a constraint label's hit area (labels sit further out than the pick tolerance).
LABEL_HIT_PX = 7.0
#: Ask for a dimension value: (spec, title) -> value in user units, or None if cancelled.
AskValue = Callable[[dimensioning.DimensionSpec, bool], float | None]


@dataclass(frozen=True)
class Pointer:
    """One pointer position on the sketch plane."""

    pos: Vec2
    #: Hit/snap tolerance in mm (about 8 px at the current zoom).
    tol: float
    mm_per_px: float
    ctrl: bool = False
    shift: bool = False


@dataclass(frozen=True)
class Hint:
    """Snap indicator: ``kind`` is point, origin, horizontal or vertical."""

    kind: str
    xy: Vec2


class Tool:
    """Base class: press/drag/release bookkeeping and the shared snap logic."""

    name = ""
    label = ""

    def __init__(self, ws: SketchWorkspace) -> None:
        self.ws = ws
        self.message = ""
        self._press: Pointer | None = None
        self._moved = False
        self._hint: Hint | None = None

    # -- events -----------------------------------------------------------------------

    def press(self, p: Pointer) -> None:
        self._press = p
        self._moved = False

    def drag(self, p: Pointer) -> None:
        if self._press is not None and not self._moved:
            if dist(p.pos, self._press.pos) > DRAG_THRESHOLD_PX * p.mm_per_px:
                self._moved = True
        self.move(p)

    def release(self, p: Pointer) -> None:
        was_click = self._press is not None and not self._moved
        self._press = None
        self._moved = False
        if was_click:
            self.click(p)

    def click(self, p: Pointer) -> None:
        pass

    def double_click(self, p: Pointer) -> None:
        pass

    def move(self, p: Pointer) -> None:
        pass

    def cancel(self) -> bool:
        """Abort the operation in progress; False when there was nothing to abort."""
        return False

    # -- display ----------------------------------------------------------------------

    def preview(self) -> list[list[Vec2]]:
        return []

    def hint(self) -> Hint | None:
        return self._hint

    # -- helpers ----------------------------------------------------------------------

    def _snap(self, p: Pointer) -> Snap | None:
        snap = snap_point(self.ws.sketch, p.pos, p.tol)
        self._hint = Hint(snap.kind, snap.xy) if snap is not None else None
        return snap

    def _fail(self, exc: Exception) -> None:
        self.message = str(exc)


class _TwoStepTool(Tool):
    """Shared part of the click-click drawing tools."""

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.first: Where | None = None
        self.cursor: Vec2 | None = None

    @property
    def busy(self) -> bool:
        return self.first is not None

    def cancel(self) -> bool:
        was_busy = self.busy
        self.first = None
        self.cursor = None
        self._hint = None
        return was_busy

    def move(self, p: Pointer) -> None:
        snap = self._snap(p)
        self.cursor = snap.xy if snap is not None else p.pos


class LineTool(_TwoStepTool):
    """Chained polyline: click, click, ...; double-click or Esc ends the chain."""

    name = "line"
    label = "直線"

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self._first_point: str | None = None

    def cancel(self) -> bool:
        self._first_point = None
        return super().cancel()

    def move(self, p: Pointer) -> None:
        snap = self._snap(p)
        self.cursor = snap.xy if snap is not None else p.pos
        if self.first is not None and snap is None:
            start = self.first.xy if isinstance(self.first, Snap) else self.first
            axis = axis_inference(start, p.pos)
            if axis == "horizontal":
                self.cursor = (p.pos[0], start[1])
                self._hint = Hint("horizontal", self.cursor)
            elif axis == "vertical":
                self.cursor = (start[0], p.pos[1])
                self._hint = Hint("vertical", self.cursor)

    def click(self, p: Pointer) -> None:
        self.message = ""
        snap = self._snap(p)
        where: Where = snap if snap is not None else p.pos
        if self.first is None:
            self.first = where
            self.cursor = snap.xy if snap is not None else p.pos
            return
        start_xy = self.first.xy if isinstance(self.first, Snap) else self.first
        end_xy = snap.xy if snap is not None else p.pos
        if dist(start_xy, end_xy) < p.tol / 4.0:
            return
        try:
            line_id = self.ws.add_line(self.first, where)
        except SketchError as exc:
            self._fail(exc)
            return
        line = self.ws.sketch.get(line_id)
        assert isinstance(line, Line)
        if self._first_point is None:
            self._first_point = line.p1
        if line.p2 == self._first_point:
            self.cancel()  # the loop is closed
            return
        self.first = Snap("point", xy(self.ws.sketch, line.p2), line.p2)
        self.cursor = self.first.xy

    def double_click(self, p: Pointer) -> None:
        self.cancel()

    def preview(self) -> list[list[Vec2]]:
        if self.first is None or self.cursor is None:
            return []
        start = self.first.xy if isinstance(self.first, Snap) else self.first
        return [[start, self.cursor]]


class RectangleTool(_TwoStepTool):
    """Corner-to-corner rectangle."""

    name = "rectangle"
    label = "矩形"

    def click(self, p: Pointer) -> None:
        self.message = ""
        snap = self._snap(p)
        where: Where = snap if snap is not None else p.pos
        if self.first is None:
            self.first = where
            self.cursor = snap.xy if snap is not None else p.pos
            return
        try:
            self.ws.add_rectangle(self.first, where)
        except SketchError as exc:
            self._fail(exc)
        self.cancel()

    def preview(self) -> list[list[Vec2]]:
        if self.first is None or self.cursor is None:
            return []
        a = self.first.xy if isinstance(self.first, Snap) else self.first
        b = self.cursor
        return [[a, (b[0], a[1]), b, (a[0], b[1]), a]]


class CenterRectangleTool(_TwoStepTool):
    """Rectangle from its centre and one corner."""

    name = "center_rectangle"
    label = "中心矩形"

    def click(self, p: Pointer) -> None:
        self.message = ""
        snap = self._snap(p)
        if self.first is None:
            self.first = snap if snap is not None else p.pos
            self.cursor = snap.xy if snap is not None else p.pos
            return
        try:
            self.ws.add_center_rectangle(self.first, snap.xy if snap is not None else p.pos)
        except SketchError as exc:
            self._fail(exc)
        self.cancel()

    def preview(self) -> list[list[Vec2]]:
        if self.first is None or self.cursor is None:
            return []
        c = self.first.xy if isinstance(self.first, Snap) else self.first
        dx, dy = abs(self.cursor[0] - c[0]), abs(self.cursor[1] - c[1])
        a, b = (c[0] - dx, c[1] - dy), (c[0] + dx, c[1] + dy)
        return [[a, (b[0], a[1]), b, (a[0], b[1]), a]]


class CircleTool(_TwoStepTool):
    """Centre, then a point on the circle."""

    name = "circle"
    label = "圓"

    def click(self, p: Pointer) -> None:
        self.message = ""
        snap = self._snap(p)
        if self.first is None:
            self.first = snap if snap is not None else p.pos
            self.cursor = snap.xy if snap is not None else p.pos
            return
        center = self.first.xy if isinstance(self.first, Snap) else self.first
        try:
            self.ws.add_circle(self.first, dist(center, p.pos))
        except SketchError as exc:
            self._fail(exc)
        self.cancel()

    def move(self, p: Pointer) -> None:
        snap = self._snap(p) if self.first is None else None
        self._hint = self._hint if self.first is None else None
        self.cursor = snap.xy if snap is not None else p.pos

    def preview(self) -> list[list[Vec2]]:
        if self.first is None or self.cursor is None:
            return []
        center = self.first.xy if isinstance(self.first, Snap) else self.first
        radius = dist(center, self.cursor)
        if radius < 1e-9:
            return []
        return [circle_polyline(center, radius), [center, self.cursor]]


class ArcTool(Tool):
    """Arc by centre, start point and end direction (shorter arc, counterclockwise)."""

    name = "arc"
    label = "圓弧"

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self.center: Where | None = None
        self.start: Where | None = None
        self.cursor: Vec2 | None = None

    @property
    def busy(self) -> bool:
        return self.center is not None

    def cancel(self) -> bool:
        was_busy = self.busy
        self.center = self.start = self.cursor = None
        self._hint = None
        return was_busy

    def move(self, p: Pointer) -> None:
        if self.start is None:
            snap = self._snap(p)
            self.cursor = snap.xy if snap is not None else p.pos
        else:
            self._hint = None
            self.cursor = p.pos

    def click(self, p: Pointer) -> None:
        self.message = ""
        if self.center is None:
            snap = self._snap(p)
            self.center = snap if snap is not None else p.pos
            return
        if self.start is None:
            snap = self._snap(p)
            self.start = snap if snap is not None else p.pos
            return
        try:
            self.ws.add_arc(self.center, self.start, p.pos)
        except SketchError as exc:
            self._fail(exc)
        self.cancel()

    def preview(self) -> list[list[Vec2]]:
        if self.center is None or self.cursor is None:
            return []
        c = self.center.xy if isinstance(self.center, Snap) else self.center
        if self.start is None:
            return [[c, self.cursor]]
        s = self.start.xy if isinstance(self.start, Snap) else self.start
        radius = dist(c, s)
        d = dist(c, self.cursor)
        if radius < 1e-9 or d < 1e-9:
            return [[c, s]]
        e = (c[0] + radius * (self.cursor[0] - c[0]) / d, c[1] + radius * (self.cursor[1] - c[1]) / d)
        cross = (s[0] - c[0]) * (e[1] - c[1]) - (s[1] - c[1]) * (e[0] - c[0])
        first, second = (s, e) if cross >= 0.0 else (e, s)
        return [arc_polyline(c, first, second), [c, s]]


class SelectTool(Tool):
    """Pick, multi-select (Ctrl), drag points, lines and circle edges."""

    name = "select"
    label = "選取"

    def __init__(
        self,
        ws: SketchWorkspace,
        ask_value: AskValue | None = None,
        *,
        min_drag_interval: float = 0.03,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(ws)
        self.ask_value = ask_value
        self.min_drag_interval = min_drag_interval
        self.clock = clock
        self._target: str | None = None
        self._origins: dict[str, Vec2] = {}
        self._grab: Vec2 = (0.0, 0.0)
        self._dragging = False
        self._last_solve = -1e9
        self._pending: Pointer | None = None

    def cancel(self) -> bool:
        if self._dragging:
            if self.ws.end_drag():
                self.ws.undo()
            self._reset_drag()
            return True
        if self.ws.selection:
            self.ws.selection = []
            return True
        return False

    def _reset_drag(self) -> None:
        self._dragging = False
        self._target = None
        self._pending = None
        self._press = None

    # -- picking ----------------------------------------------------------------------

    def _at(self, p: Pointer) -> str | None:
        """Constraint label or entity under the pointer."""
        label = self.ws.label_hit(p.pos, LABEL_HIT_PX * p.mm_per_px, p.mm_per_px)
        if label is not None:
            return label
        return pick(self.ws.sketch, p.pos, p.tol)

    def move(self, p: Pointer) -> None:
        if self._dragging or self._press is not None:
            return
        self.ws.hover = self._at(p)

    def click(self, p: Pointer) -> None:
        target = self._at(p)
        if target is None:
            if not p.ctrl:
                self.ws.selection = []
            return
        if p.ctrl:
            if target in self.ws.selection:
                self.ws.selection.remove(target)
            else:
                self.ws.selection.append(target)
        else:
            self.ws.selection = [target]

    def double_click(self, p: Pointer) -> None:
        target = self._at(p)
        if target is None or self.ask_value is None:
            return
        if any(c.id == target and c.type in dimensioning.VALUE_TYPES for c in self.ws.sketch.constraints):
            edit_dimension(self.ws, target, self.ask_value)

    # -- dragging ---------------------------------------------------------------------

    def press(self, p: Pointer) -> None:
        super().press(p)
        target = pick(self.ws.sketch, p.pos, p.tol)
        self._target = target
        self._origins = {}
        self._grab = p.pos
        if target is None:
            return
        sketch = self.ws.sketch
        entity = sketch.get(target)
        if isinstance(entity, Line):
            ids = [entity.p1, entity.p2]
        elif isinstance(entity, Arc):
            ids = [entity.center, entity.start, entity.end]
        elif isinstance(entity, Circle):
            ids = []
        else:
            ids = [target]
        self._origins = {i: xy(sketch, i) for i in ids}

    def drag(self, p: Pointer) -> None:
        super().drag(p)
        if not self._moved or self._target is None:
            return
        if not self._dragging:
            self._dragging = True
            if self._target not in self.ws.selection:
                self.ws.selection = [self._target]
            self.ws.begin_drag()
        now = self.clock()
        if now - self._last_solve < self.min_drag_interval:
            self._pending = p
            return
        self._apply_drag(p)

    def _apply_drag(self, p: Pointer) -> None:
        self._last_solve = self.clock()
        self._pending = None
        entity = self.ws.sketch.get(self._target) if self._target in self.ws.sketch.entities else None
        if entity is None:
            return
        if isinstance(entity, Circle):
            center = xy(self.ws.sketch, entity.center)
            self.ws.drag({}, {entity.id: max(dist(center, p.pos), 1e-6)})
            return
        dx, dy = p.pos[0] - self._grab[0], p.pos[1] - self._grab[1]
        targets = {pid: (origin[0] + dx, origin[1] + dy) for pid, origin in self._origins.items()}
        self.ws.drag(targets)

    def release(self, p: Pointer) -> None:
        if self._dragging:
            self._apply_drag(p)
            self.ws.end_drag()
            self._reset_drag()
            self._moved = False
            return
        self._target = None
        super().release(p)


class DimensionTool(Tool):
    """智慧尺寸: pick one or two entities, type the value."""

    name = "dimension"
    label = "智慧尺寸"

    def __init__(self, ws: SketchWorkspace, ask_value: AskValue) -> None:
        super().__init__(ws)
        self.ask_value = ask_value
        self.picked: list[str] = []

    @property
    def busy(self) -> bool:
        return bool(self.picked)

    def cancel(self) -> bool:
        was_busy = self.busy
        self.picked = []
        self.ws.selection = []
        return was_busy

    def move(self, p: Pointer) -> None:
        self.ws.hover = pick(self.ws.sketch, p.pos, p.tol)

    def click(self, p: Pointer) -> None:
        self.message = ""
        target = pick(self.ws.sketch, p.pos, p.tol)
        if target is None:
            # an empty click places the length of a single picked line
            if len(self.picked) == 1 and isinstance(self.ws.sketch.get(self.picked[0]), Line):
                self._dimension(list(self.picked))
            else:
                self.cancel()
            return
        entity = self.ws.sketch.get(target)
        if not self.picked:
            if isinstance(entity, (Circle, Arc)):
                self._dimension([target])
            else:
                self.picked = [target]
                self.ws.selection = [target]
            return
        if target == self.picked[0]:
            self._dimension([target])
            return
        self._dimension([self.picked[0], target])

    def _dimension(self, ids: list[str]) -> None:
        self.picked = []
        self.ws.selection = []
        try:
            spec = dimensioning.infer_dimension(self.ws.sketch, ids)
            existing = self.ws.find_dimension(spec.type, spec.refs)
            if existing is not None:
                spec = dimensioning.DimensionSpec(
                    spec.type, spec.refs, dimensioning.shown_value(self.ws.sketch, existing)
                )
            value = self.ask_value(spec, existing is not None)
            if value is None:
                return
            self.ws.set_dimension(spec.type, spec.refs, value)
        except (dimensioning.DimensionError, SketchError) as exc:
            self._fail(exc)


def edit_dimension(ws: SketchWorkspace, constraint_id: str, ask_value: AskValue) -> bool:
    """Ask for a new value of an existing dimension; True when it changed."""
    constraint = next((c for c in ws.sketch.constraints if c.id == constraint_id), None)
    if constraint is None or constraint.type not in dimensioning.VALUE_TYPES:
        return False
    spec = dimensioning.DimensionSpec(
        constraint.type, constraint.refs, dimensioning.shown_value(ws.sketch, constraint)
    )
    value = ask_value(spec, True)
    if value is None:
        return False
    try:
        ws.set_dimension(spec.type, spec.refs, value)
    except SketchError as exc:
        ws.message = str(exc)
        return False
    return True


TOOL_NAMES = ("select", "line", "rectangle", "center_rectangle", "circle", "arc", "dimension")


def make_tool(name: str, ws: SketchWorkspace, ask_value: AskValue) -> Tool:
    if name == "select":
        return SelectTool(ws, ask_value)
    if name == "line":
        return LineTool(ws)
    if name == "rectangle":
        return RectangleTool(ws)
    if name == "center_rectangle":
        return CenterRectangleTool(ws)
    if name == "circle":
        return CircleTool(ws)
    if name == "arc":
        return ArcTool(ws)
    if name == "dimension":
        return DimensionTool(ws, ask_value)
    raise KeyError(name)
