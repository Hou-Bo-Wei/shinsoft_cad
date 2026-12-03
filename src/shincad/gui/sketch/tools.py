"""Sketch tool state machines driven by 2D pointer events (no Qt, no VTK).

The editor converts mouse events into :class:`Pointer` values (sketch-plane
millimetres plus the pixel size at the current zoom) and feeds them to the
active tool; tests feed synthetic pointers directly.
"""

from __future__ import annotations

import math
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
    entity_polyline,
    dist,
    pick,
    snap_point,
    xy,
)
from shincad.gui.sketch.workspace import SketchWorkspace, Where
from shincad.core.units import format_length
from shincad.sketch.errors import SketchError
from shincad.sketch.model import Arc, Circle, Ellipse, Line, Point, Spline

#: Pixels of pointer travel before a press turns into a drag.
DRAG_THRESHOLD_PX = 3.0
#: A Ctrl+click that moves less than this is still a click.
CTRL_CLICK_SLOP_PX = 7.0
#: Pixel radius of a constraint label's hit area (labels sit further out than the pick tolerance).
LABEL_HIT_PX = 7.0
#: Angle step of Shift-snapping while drawing a line.
SNAP_ANGLE_DEG = 15.0
#: Ask for a dimension value: (spec, existing?) -> value in user units, ``(value, type)`` when the
#: user also switched radius/diameter, or None if cancelled.
AskValue = Callable[[dimensioning.DimensionSpec, bool], "float | tuple[float, str] | None"]
#: Ask whether an over-defining dimension should become a reference (driven) one.
AskReference = Callable[[], bool]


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
class Option:
    """One setting of a tool, shown in the sketch panel while the tool is active."""

    key: str
    label: str
    #: "float", "int", "bool", "str" or "choice".
    kind: str
    default: object
    unit: str = ""
    #: For "choice": (value, label) pairs.
    choices: tuple[tuple[str, str], ...] = ()
    minimum: float | None = None


@dataclass(frozen=True)
class Hint:
    """Snap indicator: ``kind`` is point, origin, horizontal or vertical."""

    kind: str
    xy: Vec2
    #: Inference line to draw (start, far end), e.g. the Shift-snapped angle.
    guide: tuple[Vec2, Vec2] | None = None


class Tool:
    """Base class: press/drag/release bookkeeping and the shared snap logic."""

    name = ""
    label = ""
    #: Settings shown in the panel (see :class:`Option`).
    option_defs: tuple[Option, ...] = ()
    #: A drawing tool: Ctrl+click while it is idle selects (SolidWorks multi-select) instead of drawing.
    ctrl_selects = False

    def __init__(self, ws: SketchWorkspace) -> None:
        self.ws = ws
        self.message = ""
        self._press: Pointer | None = None
        self._moved = False
        self._hint: Hint | None = None
        self.options: dict[str, object] = {o.key: o.default for o in self.option_defs}

    # -- settings, buttons and guidance -----------------------------------------------------

    def set_option(self, key: str, value: object) -> None:
        spec = next((o for o in self.option_defs if o.key == key), None)
        if spec is None:
            raise KeyError(key)
        if spec.kind == "float":
            value = float(value)  # type: ignore[arg-type]
        elif spec.kind == "int":
            value = int(value)  # type: ignore[call-overload]
        elif spec.kind == "bool":
            value = bool(value)
        elif spec.kind == "str":
            value = str(value)
        elif spec.kind == "choice" and value not in {c[0] for c in spec.choices}:
            raise ValueError(value)
        self.options[key] = value
        self.option_changed(key)

    def option_changed(self, key: str) -> None:
        """Hook: an option was set."""

    def begin(self) -> None:
        """Called once when the tool becomes the active one (pick up the current selection, ...)."""

    def actions(self) -> list[tuple[str, str]]:
        """Buttons for the panel: (key, label)."""
        return []

    def invoke(self, key: str) -> None:
        """A panel button was pressed."""

    @property
    def prompt(self) -> str:
        """One line telling the user what to do next."""
        return ""

    def highlight(self) -> list[str]:
        """Entity ids drawn as selected while the tool works on them."""
        return []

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

    def double_click(self, p: Pointer) -> bool | None:
        """React to a double click; ``False`` says it meant nothing here and counts as a plain click."""
        return None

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

    def info(self) -> tuple[str, Vec2] | None:
        """Live text (and where to draw it) shown next to the cursor, e.g. length and angle."""
        return None

    # -- helpers ----------------------------------------------------------------------

    def _snap(self, p: Pointer) -> Snap | None:
        snap = snap_point(self.ws.sketch, p.pos, p.tol, midpoints=True, edges=True)
        if snap is None and self.ws.grid_snap and self.ws.grid_spacing > 0.0:
            step = self.ws.grid_spacing
            snap = Snap("grid", (round(p.pos[0] / step) * step, round(p.pos[1] / step) * step))
        self._hint = Hint(snap.kind, snap.xy) if snap is not None else None
        return snap

    def _fail(self, exc: Exception) -> None:
        self.message = str(exc)


class _TwoStepTool(Tool):
    """Shared part of the click-click drawing tools."""

    ctrl_selects = True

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
    """Chained polyline: click, click, ...; double-click or Esc ends the chain.

    While a segment is being drawn its length and angle (degrees from +X) are
    shown at the cursor; Shift snaps the angle to 15 degree steps.
    """

    name = "line"
    label = "直線"
    #: The centerline tool draws the same chain as construction lines.
    construction = False

    def __init__(self, ws: SketchWorkspace) -> None:
        super().__init__(ws)
        self._first_point: str | None = None

    def cancel(self) -> bool:
        self._first_point = None
        return super().cancel()

    @property
    def start_xy(self) -> Vec2 | None:
        if self.first is None:
            return None
        return self.first.xy if isinstance(self.first, Snap) else self.first

    def _free_end(self, p: Pointer, start: Vec2) -> tuple[Vec2, Hint | None]:
        """Where a free end lands: Shift snaps the angle, else near-axis ends are aligned."""
        if p.shift:
            dx, dy = p.pos[0] - start[0], p.pos[1] - start[1]
            length = math.hypot(dx, dy)
            if length > 0.0:
                step = math.radians(SNAP_ANGLE_DEG)
                angle = round(math.atan2(dy, dx) / step) * step
                end = (start[0] + length * math.cos(angle), start[1] + length * math.sin(angle))
                far = (start[0] + 1e6 * math.cos(angle), start[1] + 1e6 * math.sin(angle))
                return end, Hint("angle", end, (start, far))
        axis = axis_inference(start, p.pos)
        if axis == "horizontal":
            end = (p.pos[0], start[1])
            return end, Hint("horizontal", end)
        if axis == "vertical":
            end = (start[0], p.pos[1])
            return end, Hint("vertical", end)
        return p.pos, None

    def move(self, p: Pointer) -> None:
        snap = self._snap(p)
        self.cursor = snap.xy if snap is not None else p.pos
        start = self.start_xy
        if start is not None and snap is None:
            self.cursor, hint = self._free_end(p, start)
            self._hint = hint

    def live(self) -> tuple[float, float] | None:
        """(length mm, angle degrees from +X in [0, 360)) of the segment being drawn."""
        start = self.start_xy
        if start is None or self.cursor is None:
            return None
        dx, dy = self.cursor[0] - start[0], self.cursor[1] - start[1]
        return math.hypot(dx, dy), math.degrees(math.atan2(dy, dx)) % 360.0

    def info(self) -> tuple[str, Vec2] | None:
        live = self.live()
        if live is None or self.cursor is None:
            return None
        length, angle = live
        units = self.ws.units
        if units.is_default:
            return f"{length:.2f}  {angle:.1f}°", self.cursor
        return f"{format_length(length, units, trim=False)} {units.length}  {angle:.1f}°", self.cursor

    def click(self, p: Pointer) -> None:
        self.message = ""
        snap = self._snap(p)
        start = self.start_xy
        free = p.pos
        if start is not None and snap is None:
            free = self._free_end(p, start)[0]
            if p.shift:
                self._hint = None
        where: Where = snap if snap is not None else free
        if self.first is None:
            self.first = where
            self.cursor = snap.xy if snap is not None else free
            return
        end_xy = snap.xy if snap is not None else free
        if dist(start, end_xy) < p.tol / 4.0:  # type: ignore[arg-type]
            return
        try:
            line_id = self.ws.add_line(self.first, where, self.construction)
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

    def commit_polar(self, length: float, angle_deg: float) -> bool:
        """Finish the segment being drawn with a typed length and angle (False if none is open)."""
        start = self.start_xy
        if start is None or length <= 0.0:
            return False
        end = (start[0] + length * math.cos(math.radians(angle_deg)), start[1] + length * math.sin(math.radians(angle_deg)))
        before = self.first
        self.click(Pointer(end, 0.0, 1.0))
        return self.first is not before or self.first is None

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
    ctrl_selects = True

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
        self._dim_target: str | None = None
        #: Corners of the selection box being dragged (None: no box).
        self._box: tuple[Vec2, Vec2] | None = None
        self._box_origin: Vec2 | None = None

    @property
    def box(self) -> tuple[Vec2, Vec2] | None:
        return self._box

    def preview(self) -> list[list[Vec2]]:
        if self._box is None:
            return []
        (x0, y0), (x1, y1) = self._box
        return [[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]]

    def cancel(self) -> bool:
        if self._box is not None:
            self._box = self._box_origin = None
            return True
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
        self._dim_target = None
        self._target = None
        self._pending = None
        self._press = None

    # -- picking ----------------------------------------------------------------------

    def _at(self, p: Pointer) -> str | None:
        """Point, else constraint label/dimension, else entity under the pointer.

        With Ctrl (multi-select for relations) the geometry beats the small relation glyphs that
        sit on the middle of lines: a glyph is only taken when nothing else is there.
        """
        point = pick(self.ws.sketch, p.pos, p.tol, ("point",))
        if point is not None:
            return point
        if p.ctrl:
            entity = pick(self.ws.sketch, p.pos, p.tol)
            if entity is not None:
                return entity
        label = self.ws.label_hit(p.pos, LABEL_HIT_PX * p.mm_per_px, p.mm_per_px)
        if label is not None:
            return label
        return pick(self.ws.sketch, p.pos, p.tol)

    def _dimension_at(self, p: Pointer) -> str | None:
        target = self._at(p)
        if target is not None and any(
            c.id == target and c.type in dimensioning.VALUE_TYPES for c in self.ws.sketch.constraints
        ):
            return target
        return None

    def move(self, p: Pointer) -> None:
        if self._dragging or self._press is not None:
            return
        self.ws.hover = self._at(p)
        # Ctrl/Shift offer the model's geometry (edges, vertices, origin, planes, other sketches...)
        self.ws.hover_external = (
            self.ws.pick_external(p.pos, p.tol) if (p.shift or p.ctrl) and self.ws.hover is None else None
        )
        # the origin is always pickable (SolidWorks): it shows the snap glyph, a click selects it
        origin = self._origin_xy(p) if self.ws.hover is None and self.ws.hover_external is None else None
        self._hint = Hint("origin", origin) if origin is not None else None

    def _origin_xy(self, p: Pointer) -> Vec2 | None:
        """Where the model origin lies in the sketch when the pointer is on it (cheap: no model projection)."""
        xy0 = self.ws.sketch.plane.to_2d((0.0, 0.0, 0.0))
        return xy0 if dist(xy0, p.pos) <= p.tol else None

    def _origin_item(self, p: Pointer):  # type: ignore[no-untyped-def]
        """The model origin as a reference item when the pointer is on it."""
        if self._origin_xy(p) is None or self.ws.external_items is None:
            return None
        return next((item for item in self.ws.external_items() if item.key == "origin"), None)

    def click(self, p: Pointer) -> None:
        target = self._at(p)
        if target is None:
            item = self.ws.pick_external(p.pos, p.tol) if (p.shift or p.ctrl) else self._origin_item(p)
            if item is not None:
                try:
                    target = self.ws.adopt_external(item)
                except SketchError as exc:
                    self._fail(exc)
        self._hint = None
        self.ws.hover_external = None
        if target is None:
            if not p.ctrl:
                self.ws.selection = []
        elif p.ctrl or (p.shift and target in self.ws.sketch.externals):
            if target in self.ws.selection:
                self.ws.selection.remove(target)
            else:
                self.ws.selection.append(target)
        else:
            self.ws.selection = [target]
        self.ws.prune_externals()

    def double_click(self, p: Pointer) -> bool:
        """Edit the dimension under the pointer; anywhere else it is just another click.

        Two quick Ctrl+clicks on neighbouring items arrive as a click and a double click: the
        second one must still select.
        """
        target = self._at(p)
        if target is not None and self.ask_value is not None and any(
            c.id == target and c.type in dimensioning.VALUE_TYPES for c in self.ws.sketch.constraints
        ):
            edit_dimension(self.ws, target, self.ask_value)
            self.message = self.ws.message
            return True
        return False

    # -- dragging ---------------------------------------------------------------------

    def press(self, p: Pointer) -> None:
        super().press(p)
        self._dim_target = self._dimension_at(p)
        target = None if self._dim_target is not None else pick(self.ws.sketch, p.pos, p.tol)
        if target is not None and self.ws.sketch.is_external(target):
            self._target = None  # a reference follows the model: it is selected, never dragged
            self._origins = {}
            self._box_origin = None
            return
        self._target = target
        self._origins = {}
        self._grab = p.pos
        self._box = None
        self._box_origin = p.pos if target is None and self._dim_target is None else None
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
        elif isinstance(entity, Spline):
            ids = [*entity.points, *(h for h in entity.tangents if h)]
        elif isinstance(entity, Ellipse):
            ids = [entity.center, entity.major, entity.minor, *(e for e in (entity.start, entity.end) if e)]
        else:
            ids = [target]
        self._origins = {i: xy(sketch, i) for i in ids}

    def drag(self, p: Pointer) -> None:
        if self._press is not None and self._press.ctrl and not self._moved:
            # A Ctrl+click is a click even when the hand moves a little: it must not drag the
            # geometry or turn into a tiny selection box.
            if dist(p.pos, self._press.pos) <= CTRL_CLICK_SLOP_PX * p.mm_per_px:
                return
        super().drag(p)
        if self._box_origin is not None:
            if self._moved:
                self._box = (self._box_origin, p.pos)
            return
        if self._dim_target is not None:
            if not self._moved:
                return
            if not self._dragging:
                self._dragging = True
                self.ws.selection = [self._dim_target]
                self.ws.begin_drag()
            self.ws.move_dimension(self._dim_target, p.pos)
            return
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

    def _finish_box(self, p: Pointer) -> None:
        assert self._box_origin is not None
        box = (self._box_origin, p.pos)
        self._box = self._box_origin = None
        self._press = None
        self._moved = False
        hits = box_hits(self.ws.sketch, box)
        if p.ctrl:
            self.ws.selection = [*self.ws.selection, *(h for h in hits if h not in self.ws.selection)]
        else:
            self.ws.selection = hits

    def release(self, p: Pointer) -> None:
        if self._box is not None:
            self._finish_box(p)
            return
        if self._press is not None and self._press.ctrl and not self._moved and not self._dragging:
            p = self._press  # a Ctrl+click acts where the button went down
        self._box_origin = None
        if self._dragging:
            if self._dim_target is not None:
                self.ws.move_dimension(self._dim_target, p.pos)
            else:
                self._apply_drag(p)
            self.ws.end_drag()
            self._reset_drag()
            self._moved = False
            return
        self._target = None
        self._dim_target = None
        super().release(p)


def box_hits(sketch, box: tuple[Vec2, Vec2]) -> list[str]:  # type: ignore[no-untyped-def]
    """Entities selected by a box: dragging left to right takes what lies fully inside (window),
    right to left also what the box touches (crossing)."""
    (x0, y0), (x1, y1) = box
    crossing = x1 < x0
    lo = (min(x0, x1), min(y0, y1))
    hi = (max(x0, x1), max(y0, y1))

    def inside(q: Vec2) -> bool:
        return lo[0] <= q[0] <= hi[0] and lo[1] <= q[1] <= hi[1]

    edges = [((lo[0], lo[1]), (hi[0], lo[1])), ((hi[0], lo[1]), (hi[0], hi[1])),
             ((hi[0], hi[1]), (lo[0], hi[1])), ((lo[0], hi[1]), (lo[0], lo[1]))]

    def segment_touches(a: Vec2, b: Vec2) -> bool:
        if inside(a) or inside(b):
            return True
        return any(_segments_cross(a, b, c, d) for c, d in edges)

    used = {pid for entity_id, entity in sketch.entities.items() if entity.kind != "point" for pid in sketch.point_ids_of(entity_id)}
    found: list[str] = []
    for entity_id, entity in sketch.entities.items():
        poly = entity_polyline(sketch, entity_id)
        if entity.kind == "point":
            # the end points of lines come with their lines; only free points are taken on their own
            if entity_id not in used and inside(poly[0]):
                found.append(entity_id)
            continue
        if all(inside(q) for q in poly):
            found.append(entity_id)
        elif crossing and any(segment_touches(a, b) for a, b in zip(poly, poly[1:])):
            found.append(entity_id)
    return found


def _segments_cross(a: Vec2, b: Vec2, c: Vec2, d: Vec2) -> bool:
    def orient(p: Vec2, q: Vec2, r: Vec2) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return orient(a, b, c) * orient(a, b, d) < 0.0 and orient(c, d, a) * orient(c, d, b) < 0.0


class DimensionTool(Tool):
    """智慧尺寸: click an entity, a live preview follows the cursor, click to place, type the value.

    A second entity can be clicked before placing (distance between two entities,
    angle between two lines); clicking empty space (or the same entity) places it.
    """

    name = "dimension"
    label = "智慧尺寸"

    @property
    def prompt(self) -> str:
        if self.picked:
            hint = "；圓／圓弧可在下方選「圓弧條件」（中心、最小、最大），或按住 Shift 點圓的邊線" if self._has_curve() else ""
            return f"再選另一個圖元（草圖或模型的邊線、頂點、原點、基準面…），或在空白處按一下放置尺寸{hint}"
        return "選取要標註的圖元：草圖圖元，或模型的邊線、頂點、圓心、原點、基準面、基準軸、其他草圖（紫色虛線＝連動的模型參考）"

    def __init__(self, ws: SketchWorkspace, ask_value: AskValue, ask_reference: AskReference | None = None) -> None:
        super().__init__(ws)
        self.ask_value = ask_value
        self.ask_reference = ask_reference
        self.picked: list[str] = []
        self.cursor: Vec2 | None = None
        #: "radius"/"diameter" override for a single circle or arc (None: the default).
        self.round_type: str | None = None
        #: The dimension that would be created at the cursor (drawn as the live preview).
        self.spec: dimensioning.DimensionSpec | None = None
        #: 圓弧條件 chosen in the panel: circle/arc id -> "center" | "min" | "max".
        self.arc_choice: dict[str, str] = {}
        #: Where a circle/arc edge was Shift+clicked: the side that was hit decides nearest or farthest.
        self.edge_clicks: dict[str, Vec2] = {}

    @property
    def busy(self) -> bool:
        return bool(self.picked)

    def _has_curve(self) -> bool:
        return any(isinstance(self.ws.sketch.entities.get(i), (Circle, Arc)) for i in self.picked)

    def _reset_conditions(self) -> None:
        self.arc_choice = {}
        self.edge_clicks = {}

    def arc_conditions(self, ids: list[str] | None = None) -> dict[str, str]:
        """The 圓弧條件 of each picked circle/arc: the panel's choice, else the Shift+click side, else the centre."""
        ids = self.picked if ids is None else ids
        sketch = self.ws.sketch
        out: dict[str, str] = {}
        for i in ids:
            entity = sketch.entities.get(i)
            if not isinstance(entity, (Circle, Arc)):
                continue
            if i in self.arc_choice:
                out[i] = self.arc_choice[i]
            elif i in self.edge_clicks and len(ids) == 2:
                other = sketch.entities.get(ids[1] if ids[0] == i else ids[0])
                out[i] = self._side_condition(entity, self.edge_clicks[i], other)
            else:
                out[i] = "center"
        return out

    def _side_condition(self, curve, click: Vec2, other) -> str:  # type: ignore[no-untyped-def]
        """"min" when the click is on the side of the circle that faces ``other``, else "max"."""
        sketch = self.ws.sketch
        centre = (sketch.get(curve.center).x, sketch.get(curve.center).y)
        if isinstance(other, (Circle, Arc)):
            target = (sketch.get(other.center).x, sketch.get(other.center).y)
        elif isinstance(other, Point):
            target = (other.x, other.y)
        elif isinstance(other, Line):
            p, q = sketch.get(other.p1), sketch.get(other.p2)
            target = dimensioning._foot(centre, (p.x, p.y), (q.x, q.y))
        else:
            return "min"
        toward = (target[0] - centre[0], target[1] - centre[1])
        side = (click[0] - centre[0], click[1] - centre[1])
        return "min" if side[0] * toward[0] + side[1] * toward[1] >= 0.0 else "max"

    def actions(self) -> list[tuple[str, str]]:
        """圓弧條件 buttons: for every picked circle/arc, 中心 / 最小 / 最大 (the active one is marked)."""
        if len(self.picked) != 2 or not self._has_curve():
            return []
        chosen = self.arc_conditions()
        out: list[tuple[str, str]] = []
        for number, i in enumerate(self.picked, start=1):
            if i not in chosen:
                continue
            for condition, label in dimensioning.ARC_CONDITION_LABELS.items():
                mark = "● " if chosen[i] == condition else "○ "
                out.append((f"arc:{i}:{condition}", f"圓弧條件（第 {number} 個圖元）：{mark}{label}"))
        return out

    def invoke(self, key: str) -> None:
        kind, _, rest = key.partition(":")
        if kind != "arc":
            return
        entity_id, _, condition = rest.rpartition(":")
        if entity_id in self.picked and condition in dimensioning.ARC_CONDITIONS:
            self.arc_choice[entity_id] = condition
            self._refresh_spec()

    def cancel(self) -> bool:
        was_busy = self.busy
        self.picked = []
        self._reset_conditions()
        self.spec = None
        self.round_type = None
        self.ws.selection = []
        self.ws.hover_external = None
        self.ws.prune_externals()
        return was_busy

    def _refresh_spec(self) -> None:
        self.spec = None
        if not self.picked or self.cursor is None:
            return
        try:
            self.spec = dimensioning.make_spec(
                self.ws.sketch, self.picked, self.cursor, self.round_type, self.arc_conditions()
            )
        except dimensioning.DimensionError:
            self.spec = None

    def _target_at(self, p: Pointer, adopt: bool) -> str | None:
        """The sketch entity under the pointer; else, model geometry (made a reference when ``adopt``)."""
        target = pick(self.ws.sketch, p.pos, p.tol)
        if target is not None:
            return self._dimensionable(target, p, adopt)
        item = self.ws.pick_external(p.pos, p.tol)
        if item is None:
            return None
        if not adopt:
            self.ws.hover_external = item
            return None
        try:
            return self.ws.adopt_external(item)
        except SketchError as exc:
            self._fail(exc)
            return None

    def _dimensionable(self, target: str, p: Pointer, adopt: bool) -> str | None:
        """What a click on ``target`` dimensions: an ellipse stands for its nearer axis line (the radius),
        a spline for nothing (its through-points are dimensioned instead)."""
        sketch = self.ws.sketch
        entity = sketch.entities.get(target)
        if isinstance(entity, Ellipse):
            if not entity.major_axis:
                if adopt:
                    self.message = "這個橢圓沒有長短軸建構線，無法標註半徑"
                return None
            major, minor = xy(sketch, entity.major), xy(sketch, entity.minor)
            axis = entity.major_axis if dist(p.pos, major) <= dist(p.pos, minor) else entity.minor_axis
            if adopt:
                self.message = "橢圓的尺寸標在長軸／短軸線上（半徑），已選取最近的軸線"
            return axis
        if isinstance(entity, Spline):
            if adopt:
                self.message = "雲形線請標註它經過的點（點與點、點與原點的距離），或選取點加入限制條件"
            return None
        return target

    def move(self, p: Pointer) -> None:
        self.cursor = p.pos
        self.ws.hover_external = None
        self.ws.hover = self._target_at(p, adopt=False)
        self._refresh_spec()

    def _is_own_endpoint(self, target: str) -> bool:
        first = self.ws.sketch.get(self.picked[0])
        return isinstance(first, Line) and target in (first.p1, first.p2)

    def click(self, p: Pointer) -> None:
        self.message = ""
        self.cursor = p.pos
        target = self._target_at(p, adopt=True)
        self.ws.hover_external = None
        if target is not None and p.shift and isinstance(self.ws.sketch.entities.get(target), (Circle, Arc)):
            self.edge_clicks[target] = p.pos  # Shift+click on the edge: nearest or farthest point, by side
        if not self.picked:
            if target is None:
                return
            self.picked = [target]
            self.ws.selection = [target]
            self._refresh_spec()
            return
        if target is not None and len(self.picked) == 1 and target != self.picked[0] and not self._is_own_endpoint(target):
            candidate = [self.picked[0], target]
            try:
                dimensioning.make_spec(self.ws.sketch, candidate, p.pos, self.round_type, self.arc_conditions(candidate))
            except dimensioning.DimensionError as exc:
                self._fail(exc)  # keep the first pick; the user can click something else
                return
            self.picked = candidate
            self.ws.selection = list(candidate)
            self._refresh_spec()
            return
        self._place(p.pos)

    def _place(self, pos: Vec2) -> None:
        picked, round_type = list(self.picked), self.round_type
        conditions = self.arc_conditions(picked)
        self.picked = []
        self.spec = None
        self.round_type = None
        self._reset_conditions()
        self.ws.selection = []
        try:
            spec = dimensioning.make_spec(self.ws.sketch, picked, pos, round_type, conditions)
            existing = self.ws.find_dimension(spec.type, spec.refs, conditions=spec.conditions)
            if existing is not None:
                spec = dimensioning.DimensionSpec(
                    spec.type, spec.refs, dimensioning.shown_value(self.ws.sketch, existing), pos, spec.conditions
                )
            answer = self.ask_value(spec, existing is not None)
            if answer is None:
                return
            value, chosen = answer if isinstance(answer, tuple) else (answer, None)
            if chosen is not None and chosen != spec.type and len(picked) == 1:
                spec = dimensioning.make_spec(self.ws.sketch, picked, pos, chosen)
            created = self.ws.place_dimension(
                spec.type, spec.refs, value, pos, self.ask_reference, conditions=spec.conditions
            )
            if created is None:
                self.message = "已取消：此尺寸會使草圖過度定義"
            elif self.ws.message:
                self.message = self.ws.message  # e.g. 「角度 0° 已改為平行限制條件」
        except (dimensioning.DimensionError, SketchError) as exc:
            self._fail(exc)
        finally:
            self.ws.prune_externals()


def edit_dimension(ws: SketchWorkspace, constraint_id: str, ask_value: AskValue) -> bool:
    """Ask for a new value of an existing dimension; True when it changed."""
    constraint = next((c for c in ws.sketch.constraints if c.id == constraint_id), None)
    if constraint is None or constraint.type not in dimensioning.VALUE_TYPES:
        return False
    if constraint.reference:
        ws.message = "從動尺寸只顯示量測值，不能修改"
        return False
    spec = dimensioning.DimensionSpec(
        constraint.type, constraint.refs, dimensioning.shown_value(ws.sketch, constraint), constraint.placement,
        constraint.conditions,
    )
    answer = ask_value(spec, True)
    if answer is None:
        return False
    value, chosen = answer if isinstance(answer, tuple) else (answer, None)
    dim_type = constraint.type
    refs = constraint.refs
    try:
        if chosen is not None and chosen != dim_type and dim_type in ("radius", "diameter"):
            # switching radius <-> diameter: replace the dimension, keeping its position
            with ws.transaction():
                ws.sketch.remove_constraint(constraint.id)
                ws.sketch.add_constraint(chosen, list(refs), value, placement=constraint.placement)
            return True
        ws.set_dimension(dim_type, refs, value, conditions=constraint.conditions)
    except SketchError as exc:
        ws.message = str(exc)
        return False
    return True


TOOL_NAMES = ("select", "line", "rectangle", "center_rectangle", "circle", "arc", "dimension")


def make_tool(
    name: str,
    ws: SketchWorkspace,
    ask_value: AskValue,
    ask_reference: AskReference | None = None,
    context: object = None,
) -> Tool:
    if name in TOOL_NAMES:
        return _make_basic_tool(name, ws, ask_value, ask_reference)
    from shincad.gui.sketch import tools_ai, tools_draw, tools_edit

    for module in (tools_draw, tools_edit, tools_ai):
        factory = module.TOOLS.get(name)
        if factory is not None:
            return factory(ws, context) if module is tools_edit else factory(ws)
    raise KeyError(name)


def _make_basic_tool(name: str, ws: SketchWorkspace, ask_value: AskValue, ask_reference: AskReference | None) -> Tool:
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
        return DimensionTool(ws, ask_value, ask_reference)
    raise KeyError(name)
