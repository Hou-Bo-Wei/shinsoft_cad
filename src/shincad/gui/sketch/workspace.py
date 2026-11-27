"""Editing state of one sketch session: geometry, selection, history, solving.

Pure Python (no Qt, no VTK). Every user-level operation is a transaction: the
sketch is snapshotted, changed, re-solved, and the snapshot goes on the
editor-local undo stack. If the engine rejects the change (``SketchError``)
the snapshot is restored and the error propagates to the caller.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from shincad.gui.sketch import dimensioning
from shincad.gui.sketch.geometry2d import Snap, Vec2, axis_inference, dist, entity_anchor, xy
from shincad.sketch.errors import SketchError
from shincad.sketch.model import CONSTRAINT_SPECS, Arc, Circle, Constraint, Line, Point, Sketch
from shincad.sketch.solver import SolveResult, solve_sketch

#: Where a point goes: an existing/virtual snap target or a free position.
Where = Snap | Vec2

#: ASCII glyphs drawn next to constrained geometry (the VTK font has no CJK).
CONSTRAINT_GLYPHS = {
    "coincident": "C",
    "point_on": "On",
    "midpoint": "M",
    "horizontal": "H",
    "vertical": "V",
    "parallel": "//",
    "perpendicular": "_|_",
    "tangent": "T",
    "equal": "=",
    "symmetric": "S",
    "fixed": "F",
}

MIN_SIZE = 1e-6


@dataclass(frozen=True)
class Label:
    """A constraint or dimension label to draw at ``position`` (sketch mm)."""

    constraint_id: str
    text: str
    position: Vec2
    is_dimension: bool
    conflicting: bool


class SketchWorkspace:
    """A sketch being edited, with selection, local undo and the last solver result."""

    def __init__(self, sketch: Sketch) -> None:
        self.sketch = sketch
        #: Selected entity and/or constraint ids.
        self.selection: list[str] = []
        self.hover: str | None = None
        self.result: SolveResult | None = None
        self.message = ""
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._initial = sketch.to_dict()
        self._drag_snapshot: dict | None = None
        self.solve(apply=False)

    # -- state ----------------------------------------------------------------------------

    @property
    def modified(self) -> bool:
        return self.sketch.to_dict() != self._initial

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    @property
    def conflicting(self) -> frozenset[str]:
        return frozenset(self.result.conflicting) if self.result is not None else frozenset()

    @property
    def solve_ok(self) -> bool:
        return self.result is not None and self.result.status in ("ok", "empty")

    @property
    def fully_defined(self) -> bool:
        return self.result is not None and self.result.fully_defined

    def status_text(self) -> str:
        result = self.result
        if result is None:
            return self.message or "求解失敗"
        if result.status == "empty":
            return "尚無圖元"
        if result.status == "ok":
            return "完全定義" if result.dof == 0 else f"尚有 {result.dof} 個自由度"
        if result.status in ("inconsistent", "over_constrained"):
            ids = "、".join(result.conflicting) if result.conflicting else "不明"
            return f"限制條件衝突或多餘（紅色）：{ids}"
        if result.status == "unsupported":
            return f"有不支援的限制條件：{'、'.join(result.unsupported)}"
        return "求解沒有收斂，請調整尺寸或限制條件"

    # -- solving --------------------------------------------------------------------------

    def solve(self, drag: dict[str, Vec2] | None = None, *, apply: bool = True) -> SolveResult | None:
        """Re-solve (writing the solution back when ``apply``); failures are kept in ``result``.

        Edits that add geometry which already satisfies its own constraints solve
        with ``apply=False``: only the status/dof is refreshed. Re-applying a
        solution would let sketches with tangent or point-on constraints drift.
        """
        try:
            self.result = solve_sketch(self.sketch, drag, apply=apply)
            self.message = ""
        except SketchError as exc:
            self.result = None
            self.message = f"求解失敗：{exc}"
        return self.result

    # -- history --------------------------------------------------------------------------

    def _restore(self, data: dict) -> None:
        self.sketch = Sketch.from_dict(data)
        alive = set(self.sketch.entities) | {c.id for c in self.sketch.constraints}
        self.selection = [i for i in self.selection if i in alive]
        if self.hover not in alive:
            self.hover = None

    def solve_anchored(self, anchor: str | None) -> SolveResult | None:
        """Solve with ``anchor`` held in place so a dimension change moves the rest.

        A point held at its current position makes the solver relax the other
        geometry around it instead of spreading the change over everything.
        If that is infeasible (the anchor is itself driven elsewhere) the plain
        solve is used. The reported dof comes from an unanchored solve because
        a held point would count as a constraint.
        """
        if anchor is not None and anchor in self.sketch.entities:
            try:
                held = solve_sketch(self.sketch, {anchor: self._xy(anchor)}, apply=True)
            except SketchError:
                held = None
            if held is not None and held.status == "ok":
                try:
                    self.result = solve_sketch(self.sketch, apply=False)
                    self.message = ""
                    return self.result
                except SketchError:
                    pass
        return self.solve()

    @contextmanager
    def transaction(self, anchor: str | None = None, *, apply: bool = True) -> Iterator[None]:
        before = self.sketch.to_dict()
        try:
            yield
        except SketchError:
            self._restore(before)
            self.solve(apply=False)
            raise
        self._undo.append(before)
        self._redo.clear()
        if apply:
            self.solve_anchored(anchor)
        else:
            self.solve(apply=False)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self.sketch.to_dict())
        self._restore(self._undo.pop())
        self.solve(apply=False)
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self.sketch.to_dict())
        self._restore(self._redo.pop())
        self.solve(apply=False)
        return True

    # -- creating geometry ----------------------------------------------------------------

    def ensure_origin(self) -> str:
        """The fixed point at the sketch origin (created on first use)."""
        for point in self.sketch.points:
            if abs(point.x) < 1e-9 and abs(point.y) < 1e-9 and any(
                c.type == "fixed" and c.refs == (point.id,) for c in self.sketch.constraints
            ):
                return point.id
        point_id = self.sketch.add_point(0.0, 0.0)
        self.sketch.add_constraint("fixed", [point_id])
        return point_id

    def _point(self, where: Where) -> str:
        """The point id for ``where``: reuses a snapped point, else creates one."""
        if isinstance(where, Snap):
            if where.point_id is not None:
                return where.point_id
            return self.ensure_origin()
        return self.sketch.add_point(where[0], where[1])

    def add_line(self, start: Where, end: Where) -> str:
        """Add a line; snapped ends are shared points; near-axis lines get H/V."""
        start_xy = start.xy if isinstance(start, Snap) else start
        end_xy = end.xy if isinstance(end, Snap) else end
        if dist(start_xy, end_xy) < MIN_SIZE:
            raise SketchError("線段長度為 0")
        axis = axis_inference(start_xy, end_xy)
        if isinstance(end, Snap):
            # an existing point never moves; only an exact alignment is recorded
            if axis == "horizontal" and abs(end_xy[1] - start_xy[1]) > 1e-9:
                axis = None
            if axis == "vertical" and abs(end_xy[0] - start_xy[0]) > 1e-9:
                axis = None
        elif axis == "horizontal":
            end = (end_xy[0], start_xy[1])
        elif axis == "vertical":
            end = (start_xy[0], end_xy[1])
        with self.transaction(apply=False):
            p1 = self._point(start)
            p2 = self._point(end)
            if p1 == p2:
                raise SketchError("線段的兩端點不可相同")
            line_id = self.sketch.add_line(p1, p2)
            if axis is not None:
                self.sketch.add_constraint(axis, [line_id])
        return line_id

    def add_circle(self, center: Where, radius: float) -> str:
        if radius < MIN_SIZE:
            raise SketchError("圓的半徑必須大於 0")
        with self.transaction(apply=False):
            circle_id = self.sketch.add_circle(self._point(center), radius)
        return circle_id

    def add_arc(self, center: Where, start: Where, end_toward: Vec2) -> str:
        """Arc around ``center`` from ``start`` to the direction of ``end_toward``.

        The shorter of the two possible arcs is created (counterclockwise from
        the point that comes first when going that way).
        """
        center_xy = center.xy if isinstance(center, Snap) else center
        start_xy = start.xy if isinstance(start, Snap) else start
        radius = dist(center_xy, start_xy)
        direction = (end_toward[0] - center_xy[0], end_toward[1] - center_xy[1])
        length = math.hypot(*direction)
        if radius < MIN_SIZE or length < MIN_SIZE:
            raise SketchError("圓弧的半徑必須大於 0")
        end_xy = (center_xy[0] + radius * direction[0] / length, center_xy[1] + radius * direction[1] / length)
        if dist(end_xy, start_xy) < MIN_SIZE:
            raise SketchError("圓弧的起點與終點不可重合")
        cross = (start_xy[0] - center_xy[0]) * (end_xy[1] - center_xy[1]) - (start_xy[1] - center_xy[1]) * (
            end_xy[0] - center_xy[0]
        )
        with self.transaction(apply=False):
            center_id = self._point(center)
            start_id = self._point(start)
            end_id = self.sketch.add_point(*end_xy)
            if cross >= 0.0:
                arc_id = self.sketch.add_arc(center_id, start_id, end_id)
            else:
                arc_id = self.sketch.add_arc(center_id, end_id, start_id)
        return arc_id

    def add_rectangle(self, corner1: Where, corner2: Where) -> str:
        """Axis-aligned rectangle; corners that snapped get a coincident constraint."""
        a = corner1.xy if isinstance(corner1, Snap) else corner1
        b = corner2.xy if isinstance(corner2, Snap) else corner2
        with self.transaction(apply=False):
            ids = self.sketch.add_rectangle(a[0], a[1], b[0], b[1])
            corners = {ids.p1: self._xy(ids.p1), ids.p2: self._xy(ids.p2), ids.p3: self._xy(ids.p3), ids.p4: self._xy(ids.p4)}
            for where, xy_ in ((corner1, a), (corner2, b)):
                if not isinstance(where, Snap):
                    continue
                corner = min(corners, key=lambda pid: dist(corners[pid], xy_))
                existing = self._point(where)
                self.sketch.add_constraint("coincident", [corner, existing])
        return ids.bottom

    def add_center_rectangle(self, center: Where, corner: Vec2) -> str:
        """Rectangle centred on ``center``; a construction diagonal keeps it centred."""
        c = center.xy if isinstance(center, Snap) else center
        half_w, half_h = abs(corner[0] - c[0]), abs(corner[1] - c[1])
        with self.transaction(apply=False):
            ids = self.sketch.add_rectangle(c[0] - half_w, c[1] - half_h, c[0] + half_w, c[1] + half_h)
            diagonal = self.sketch.add_line(ids.p1, ids.p3, construction=True)
            center_id = self._point(center)
            self.sketch.add_constraint("midpoint", [center_id, diagonal])
        return ids.bottom

    def _xy(self, point_id: str) -> Vec2:
        return xy(self.sketch, point_id)

    # -- constraints and dimensions -------------------------------------------------------

    def add_constraint(self, type_name: str, refs: tuple[str, ...], value: float | None = None) -> str:
        with self.transaction():
            constraint_id = self.sketch.add_constraint(type_name, list(refs), value)
        return constraint_id

    def find_dimension(self, dim_type: str, refs: tuple[str, ...]) -> Constraint | None:
        for constraint in self.sketch.constraints:
            if constraint.type == dim_type and set(constraint.refs) == set(refs):
                return constraint
        return None

    def set_dimension(self, dim_type: str, refs: tuple[str, ...], shown_value: float) -> str:
        """Create the dimension, or change the existing one on the same entities."""
        existing = self.find_dimension(dim_type, refs)
        stored = dimensioning.to_stored_angle(self.sketch, refs, shown_value) if dim_type == "angle" else shown_value
        with self.transaction(anchor=self._anchor_of(refs)):
            if existing is not None:
                self.sketch.set_constraint_value(existing.id, stored)
                return_id = existing.id
            else:
                return_id = self.sketch.add_constraint(dim_type, list(refs), stored)
        return return_id

    def _anchor_of(self, refs: tuple[str, ...]) -> str | None:
        """The point that stays put when a dimension on ``refs`` changes."""
        entity = self.sketch.entities.get(refs[0])
        if isinstance(entity, Point):
            return entity.id
        if isinstance(entity, Line):
            return entity.p1
        if isinstance(entity, (Circle, Arc)):
            return entity.center
        return None

    def applicable_constraints(self, ids: list[str]) -> list[tuple[str, tuple[str, ...]]]:
        """Value-less constraint types that can be added on the selected entities."""
        entities = self.sketch.entities
        if not ids or any(i not in entities for i in ids):
            return []
        kinds = {i: entities[i].kind for i in ids}
        found: list[tuple[str, tuple[str, ...]]] = []
        for name, spec in CONSTRAINT_SPECS.items():
            if spec.value_required:
                continue
            match = None
            for signature in spec.signatures:
                if len(signature) != len(ids):
                    continue
                for perm in itertools.permutations(ids):
                    if all(kinds[perm[i]] in signature[i] for i in range(len(perm))):
                        match = perm
                        break
                if match is not None:
                    break
            if match is None:
                continue
            probe = self.sketch.copy()
            try:
                probe.add_constraint(name, list(match))
            except SketchError:
                continue
            found.append((name, tuple(match)))
        return found

    # -- editing --------------------------------------------------------------------------

    def delete_selected(self) -> int:
        """Delete the selected constraints and entities (dependants go too)."""
        ids = list(self.selection)
        if not ids:
            return 0
        with self.transaction(apply=False):
            for item in ids:
                if any(c.id == item for c in self.sketch.constraints):
                    self.sketch.remove_constraint(item)
            for item in ids:
                if item in self.sketch.entities:
                    self.sketch.remove_entity(item)
        self.selection = []
        return len(ids)

    def set_construction(self, flag: bool) -> int:
        targets = [
            i for i in self.selection if i in self.sketch.entities and self.sketch.entities[i].kind != "point"
        ]
        if not targets:
            return 0
        with self.transaction(apply=False):
            for target in targets:
                self.sketch.set_construction(target, flag)
        return len(targets)

    # -- dragging -------------------------------------------------------------------------

    def begin_drag(self) -> None:
        self._drag_snapshot = self.sketch.to_dict()

    def drag(self, targets: dict[str, Vec2], radii: dict[str, float] | None = None) -> bool:
        """Pin ``targets`` at the given positions and relax the rest; False if it was refused."""
        if radii:
            try:
                self.sketch.set_geometry(radii=radii)
            except SketchError:
                return False
        result = self.solve(targets)
        return result is not None and result.status == "ok"

    def end_drag(self) -> bool:
        snapshot, self._drag_snapshot = self._drag_snapshot, None
        if snapshot is None or snapshot == self.sketch.to_dict():
            return False
        self._undo.append(snapshot)
        self._redo.clear()
        self.solve(apply=False)
        return True

    # -- display --------------------------------------------------------------------------

    def labels(self, mm_per_px: float) -> list[Label]:
        """Labels of all constraints, positioned with a pixel offset from the geometry."""
        labels: list[Label] = []
        stacked: dict[tuple[int, int], int] = {}
        conflicts = self.conflicting
        for constraint in self.sketch.constraints:
            try:
                label = self._label(constraint, mm_per_px, stacked, constraint.id in conflicts)
            except (SketchError, dimensioning.DimensionError):
                continue
            labels.append(label)
        return labels

    def _label(self, constraint: Constraint, mm_per_px: float, stacked: dict, conflicting: bool) -> Label:
        sketch = self.sketch
        is_dimension = constraint.type in dimensioning.VALUE_TYPES
        if is_dimension:
            text = dimensioning.dimension_text(sketch, constraint)
            base = dimensioning.dimension_anchor(sketch, constraint)
        else:
            text = CONSTRAINT_GLYPHS.get(constraint.type, constraint.type)
            anchors = [entity_anchor(sketch, ref) for ref in constraint.refs]
            base = (sum(a[0] for a in anchors) / len(anchors), sum(a[1] for a in anchors) / len(anchors))
        offset = self._offset_direction(constraint)
        key = (round(base[0] / max(mm_per_px, 1e-9) / 4), round(base[1] / max(mm_per_px, 1e-9) / 4))
        slot = stacked.get(key, 0)
        stacked[key] = slot + 1
        distance_px = (20.0 if is_dimension else 17.0) + 16.0 * slot
        position = (base[0] + offset[0] * distance_px * mm_per_px, base[1] + offset[1] * distance_px * mm_per_px)
        return Label(constraint.id, text, position, is_dimension, conflicting)

    def _offset_direction(self, constraint: Constraint) -> Vec2:
        """Unit direction a label is pushed away from its geometry (perpendicular to lines)."""
        sketch = self.sketch
        first = sketch.entities.get(constraint.refs[0])
        direction: Vec2 | None = None
        if constraint.type == "distance" and isinstance(first, Point):
            second = sketch.entities.get(constraint.refs[1])
            if isinstance(second, Point):
                direction = (second.x - first.x, second.y - first.y)
        elif isinstance(first, Line):
            a, b = xy(sketch, first.p1), xy(sketch, first.p2)
            direction = (b[0] - a[0], b[1] - a[1])
        if direction is None or math.hypot(*direction) < 1e-12:
            return (0.7071, 0.7071)
        length = math.hypot(*direction)
        return (-direction[1] / length, direction[0] / length)

    def label_hit(self, pos: Vec2, tol: float, mm_per_px: float) -> str | None:
        """Id of the constraint whose label lies within ``tol`` mm of ``pos``."""
        best: tuple[float, str] | None = None
        for label in self.labels(mm_per_px):
            distance = dist(pos, label.position)
            if distance <= tol and (best is None or distance < best[0]):
                best = (distance, label.constraint_id)
        return best[1] if best else None

    def circle_or_arc_radius(self, entity_id: str) -> float | None:
        entity = self.sketch.entities.get(entity_id)
        if isinstance(entity, Circle):
            return entity.radius
        if isinstance(entity, Arc):
            return dist(xy(self.sketch, entity.center), xy(self.sketch, entity.start))
        return None
