"""Editing state of one sketch session: geometry, selection, history, solving.

Pure Python (no Qt, no VTK). Every user-level operation is a transaction: the
sketch is snapshotted, changed, re-solved, and the snapshot goes on the
editor-local undo stack. If the engine rejects the change (``SketchError``)
the snapshot is restored and the error propagates to the caller.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace

from shincad.core.units import MMGS, DocUnits
from shincad.gui.sketch import dimensioning, relations
from shincad.gui.sketch.relations import COMPOSITE_RELATIONS, constraint_display_name, relation_label  # noqa: F401  (re-exported)
from collections.abc import Callable

from shincad.gui.sketch.geometry2d import Snap, Vec2, axis_inference, dist, entity_anchor, xy
from shincad.gui.sketch.workspace_ai import AiOperations
from shincad.sketch import curves as cv
from shincad.sketch import external, ops
from shincad.sketch import spline as spl
from shincad.sketch.errors import SketchError
from shincad.sketch.model import CONSTRAINT_SPECS, Arc, Circle, Constraint, Ellipse, Line, Point, Sketch, Spline, Text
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
#: Id prefix of the glyph labels of linked converted entities (they are not constraints).
LINK_PREFIX = "link:"
#: Length of the hidden construction line along +X that line angles are measured from.
AXIS_REF_LENGTH = 10.0


@dataclass(frozen=True)
class Label:
    """A constraint or dimension label to draw at ``position`` (sketch mm)."""

    constraint_id: str
    text: str
    position: Vec2
    is_dimension: bool
    conflicting: bool
    #: Icon name of a (non-dimension) constraint's in-view glyph.
    glyph: str | None = None
    #: Drawing of a dimension (extension/dimension lines, arrowheads).
    shape: dimensioning.DimShape | None = None
    reference: bool = False


class SketchWorkspace(AiOperations):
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
        #: Grid display / snapping (view state of the session, not stored with the sketch).
        self.grid_visible = False
        self.grid_snap = False
        self.grid_spacing = 10.0
        #: The document's units for the dimension labels (set by the editor).
        self.units: DocUnits = MMGS
        #: Whether the constraint glyphs are drawn in the view.
        self.show_relations = True
        #: Model geometry that can be referenced (set by the editor; None: nothing to offer).
        self.external_items: Callable[[], list[external.ExternalItem]] | None = None
        #: The model geometry under the pointer while a tool offers it (drawn highlighted).
        self.hover_external: external.ExternalItem | None = None
        self.model_shape = None
        self.ask_image = None
        self._block_session: dict | None = None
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
        text = self._solver_status_text()
        block = self.block_editing
        if not block:
            return text
        name = self._block_session["outer"]._blocks[block]["name"]  # type: ignore[index]
        return f"編輯區塊「{name}」（完成後所有實例一起更新）｜{text}"

    def _solver_status_text(self) -> str:
        result = self.result
        if result is None:
            return self.message or "求解失敗"
        if result.status == "empty":
            return "尚無圖元"
        if result.status == "ok":
            return "完全定義" if result.dof == 0 else f"尚有 {result.dof} 個自由度"
        if result.status in ("inconsistent", "over_constrained"):
            names = "、".join(constraint_display_name(self.sketch, cid) for cid in result.conflicting) if result.conflicting else "不明"
            return f"限制條件衝突或多餘（紅色）：{names}"
        if result.status == "unsupported":
            return f"有不支援的限制條件：{'、'.join(result.unsupported)}"
        return "求解沒有收斂，請調整尺寸或限制條件"

    def definition_text(self) -> str:
        """SolidWorks' status bar word: 完全定義 / 未完全定義 / 過度定義."""
        result = self.result
        if result is None:
            return "求解失敗"
        if result.status == "ok":
            return "完全定義" if result.dof == 0 else "未完全定義"
        if result.status in ("inconsistent", "over_constrained"):
            return "過度定義"
        if result.status == "empty":
            return "未完全定義"
        return "求解失敗"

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
        """The point id for ``where``: reuses a snapped point, else creates one.

        A midpoint / on-edge snap creates a point that gets the matching constraint.
        """
        if isinstance(where, Snap):
            if where.kind == "point" and where.point_id is not None:
                return where.point_id
            if where.kind == "origin":
                return self.ensure_origin()
            point_id = self.sketch.add_point(where.xy[0], where.xy[1])
            self._bind(point_id, where)
            return point_id
        return self.sketch.add_point(where[0], where[1])

    def _bind(self, point_id: str, where: Where) -> None:
        """Tie a point that was just created at a snap position to what it snapped to."""
        if not isinstance(where, Snap):
            return
        try:
            if where.kind == "point" and where.point_id is not None and where.point_id != point_id:
                self.sketch.add_constraint("coincident", [point_id, where.point_id])
            elif where.kind == "origin":
                origin = self.ensure_origin()
                if origin != point_id:
                    self.sketch.add_constraint("coincident", [point_id, origin])
            elif where.kind == "midpoint" and where.entity_id is not None:
                self.sketch.add_constraint("midpoint", [point_id, where.entity_id])
            elif where.kind == "edge" and where.entity_id is not None:
                self.sketch.add_constraint("point_on", [point_id, where.entity_id])
        except SketchError:
            pass  # a duplicate or impossible relation is not worth failing the drawing for

    def add_line(self, start: Where, end: Where, construction: bool = False) -> str:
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
            line_id = self.sketch.add_line(p1, p2, construction)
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

    def add_spline(self, through: list[Where], closed: bool = False) -> str:
        """雲形線 through the given positions (snapped ones reuse their points); ``closed`` joins the ends."""
        if len(through) < (3 if closed else 2):
            raise SketchError("雲形線至少需要 3 個點" if closed else "雲形線至少需要 2 個點")
        with self.transaction(apply=False):
            ids: list[str] = []
            for where in through:
                point_id = self._point(where)
                if point_id in ids:
                    raise SketchError("雲形線的點不可重複使用同一個點")
                ids.append(point_id)
            return self.sketch.add_spline(ids, closed)

    @staticmethod
    def ellipse_minor_end(center: Vec2, major: Vec2, minor_toward: Vec2) -> Vec2:
        """The minor-radius end that ``minor_toward`` stands for: perpendicular to the major axis, on that side."""
        length = dist(center, major)
        if length < MIN_SIZE:
            raise SketchError("橢圓的長軸半徑必須大於 0")
        normal = (-(major[1] - center[1]) / length, (major[0] - center[0]) / length)
        side = (minor_toward[0] - center[0]) * normal[0] + (minor_toward[1] - center[1]) * normal[1]
        distance = abs(side)
        if distance < MIN_SIZE:
            raise SketchError("橢圓的短軸半徑必須大於 0")
        sign = 1.0 if side >= 0.0 else -1.0
        return (center[0] + sign * distance * normal[0], center[1] + sign * distance * normal[1])

    def add_ellipse(
        self, center: Where, major: Where, minor_toward: Vec2, start: Vec2 | None = None, end: Vec2 | None = None
    ) -> str:
        """橢圓 from the centre, the end of the major radius and a position on the minor side.

        With ``start`` and ``end`` (positions; each is moved onto the ellipse) it is a 部分橢圓, counterclockwise
        from the start to the end. The two axes are added as construction lines so the radii can be dimensioned.
        """
        c = center.xy if isinstance(center, Snap) else center
        a = major.xy if isinstance(major, Snap) else major
        b = self.ellipse_minor_end(c, a, minor_toward)
        try:
            geom = spl.EllipseGeom(c, a, b)
        except spl.SplineError as exc:
            raise SketchError(f"橢圓：{exc}") from exc
        ends: list[Vec2] = [geom.point(geom.param(pos)) for pos in (start, end) if pos is not None]
        if len(ends) == 1:
            raise SketchError("部分橢圓需要起點與終點")
        if len(ends) == 2 and dist(ends[0], ends[1]) < MIN_SIZE:
            raise SketchError("部分橢圓的起點與終點不可重合")
        with self.transaction(apply=False):
            center_id = self._point(center)
            major_id = self._point(major)
            minor_id = self.sketch.add_point(*b)
            start_id = end_id = ""
            if ends:
                start_id = self.sketch.add_point(*ends[0])
                end_id = self.sketch.add_point(*ends[1])
            return self.sketch.add_ellipse(center_id, major_id, minor_id, start=start_id, end=end_id)

    def add_tangent_handle(self, spline_id: str, index: int) -> str:
        """Give a through-point of a spline a tangent handle (切線控制點); returns the handle point."""
        with self.transaction(apply=False):
            return self.sketch.add_tangent_handle(spline_id, index)

    def remove_tangent_handle(self, spline_id: str, index: int) -> None:
        """Take the tangent handle of a through-point away (the curve goes back to its automatic tangent)."""
        spline = self.sketch.get(spline_id)
        if not isinstance(spline, Spline) or not spline.handle_of(index):
            raise SketchError("這個點沒有切線控制點")
        handle = spline.handle_of(index)
        with self.transaction(apply=False):
            self.sketch.remove_entity(handle)
        self._forget_missing()

    def break_links(self, ids: list[str] | None = None) -> list[str]:
        """Make linked converted entities ordinary ones (中斷連結); returns the ids that were freed."""
        targets = self.sketch.converted if ids is None else {i for i in ids if i in self.sketch.converted}
        if not targets:
            raise SketchError("沒有連結的轉換圖元")
        with self.transaction(apply=False):
            return self.sketch.break_links(sorted(targets))

    def converted_in(self, ids: Iterable[str]) -> list[str]:
        """The linked converted entities among ``ids`` (an entity of theirs, or one of their points)."""
        converted = self.sketch.converted
        if not converted:
            return []
        points = {pid for cid in converted for pid in self.sketch.point_ids_of(cid)}
        return [i for i in ids if i in converted or i in points]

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
                self._bind(corner, where)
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

    # -- external references (model geometry) -------------------------------------------------

    def pick_external(self, pos: Vec2, tol: float) -> external.ExternalItem | None:
        """The model geometry (edge, vertex, origin, plane, axis, other sketch) under ``pos``."""
        if self.external_items is None:
            return None
        return external.pick_item(self.external_items(), pos, tol)

    def adopt_external(self, item: external.ExternalItem) -> str:
        """Make ``item`` a linked reference of the sketch and return the id of its entity.

        Not an undo step of its own: it belongs to the dimension or constraint made with it, and a
        reference nothing uses is dropped again (``prune_externals``).
        """
        entity_id = self.sketch.add_external(item.geometry, item.source)
        self.hover_external = None
        return entity_id

    def prune_externals(self, keep: Iterable[str] = ()) -> None:
        """Drop references that no dimension or constraint uses (and are not selected or in ``keep``)."""
        if not self.sketch.externals:
            return
        removed = self.sketch.remove_unused_externals([*self.selection, *keep])
        if removed:
            alive = set(self.sketch.entities) | {c.id for c in self.sketch.constraints}
            self.selection = [i for i in self.selection if i in alive]
            if self.hover not in alive:
                self.hover = None

    def add_constraint(self, type_name: str, refs: tuple[str, ...], value: float | None = None) -> str:
        with self.transaction():
            if type_name in COMPOSITE_RELATIONS:
                added = relations.add_relation(self.sketch, type_name, tuple(refs))
                if not added:
                    raise SketchError(f"這些圖元已經{COMPOSITE_RELATIONS[type_name]}")
                return added[0]
            constraint_id = self.sketch.add_constraint(type_name, list(refs), value)
        return constraint_id

    def find_dimension(
        self, dim_type: str, refs: tuple[str, ...], reference: bool = False, conditions: tuple[str, ...] | None = None
    ) -> Constraint | None:
        """The driving (or, with ``reference``, the reference) dimension of this type on these entities."""
        for constraint in self.sketch.constraints:
            if constraint.type == dim_type and set(constraint.refs) == set(refs) and constraint.reference == reference:
                if conditions is not None and dict(zip(constraint.refs, constraint.conditions or ())) != dict(
                    zip(refs, conditions)
                ):
                    continue
                return constraint
        return None

    def set_dimension(
        self,
        dim_type: str,
        refs: tuple[str, ...],
        shown_value: float,
        placement: Vec2 | None = None,
        *,
        reference: bool = False,
        conditions: tuple[str, ...] | None = None,
    ) -> str:
        """Create the dimension, or change the existing one on the same entities.

        A degenerate value (0 for a distance, 0 or 180 degrees for an angle) becomes the relation it
        stands for instead (see :func:`relations.zero_relation`), as one undo step.
        """
        relations.check_dimension_value(dim_type, shown_value)
        if not reference:
            relation = relations.zero_relation(self.sketch, dim_type, refs, shown_value, conditions)
            if relation is not None:
                return self._dimension_to_relation(dim_type, refs, shown_value, *relation, conditions=conditions)
        with self.transaction(anchor=None if reference else self._anchor_of(refs), apply=not reference):
            return self._set_dimension_in_place(dim_type, refs, shown_value, placement, reference, conditions)

    def _dimension_to_relation(
        self, dim_type: str, refs: tuple[str, ...], shown_value: float, name: str, relation_refs: tuple[str, ...],
        *, conditions: tuple[str, ...] | None = None,
    ) -> str:
        noun = relations.RELATION_NOUNS.get(name) or relations.relation_label(name)
        centres = {e.center for e in self.sketch.entities.values() if isinstance(e, (Circle, Arc))}
        if name == "coincident" and set(relation_refs) <= centres:
            noun = "同心"
        solvable = self.solve_ok
        with self.transaction(anchor=self._anchor_of(refs)):
            existing = self.find_dimension(dim_type, refs, conditions=conditions)
            if existing is not None:
                self.sketch.remove_constraint(existing.id)
            added = relations.add_relation(self.sketch, name, relation_refs)
            if added and solvable and solve_sketch(self.sketch, apply=False).status in ("inconsistent", "over_constrained"):
                raise SketchError(f"此{noun}限制條件會與現有的限制條件衝突，未加入")
        label = dimensioning.TYPE_LABELS[dim_type]
        shown = f"{shown_value:g}°" if dim_type == "angle" else f"{shown_value:g}"
        if added:
            self.message = f"{label} {shown} 已改為{noun}限制條件"
            return added[0]
        self.message = f"{label} {shown}：已經是{noun}，不需再加入限制條件"
        return existing.id if existing is not None else ""

    def _set_dimension_in_place(
        self, dim_type: str, refs: tuple[str, ...], shown_value: float, placement: Vec2 | None, reference: bool,
        conditions: tuple[str, ...] | None = None,
    ) -> str:
        existing = self.find_dimension(dim_type, refs, reference, conditions)
        if existing is None:
            self._orient_external(self.sketch, dim_type, refs)
        effective = placement if placement is not None else (existing.placement if existing else None)
        stored = (
            dimensioning.to_stored_angle(self.sketch, refs, shown_value, effective)
            if dim_type == "angle"
            else shown_value
        )
        if existing is not None:
            self.sketch.set_constraint_value(existing.id, stored)
            if placement is not None:
                self.sketch.set_constraint_placement(existing.id, placement)
            return existing.id
        return self.sketch.add_constraint(
            dim_type, list(refs), stored, placement=placement, reference=reference, conditions=conditions
        )

    def would_overdefine(
        self, dim_type: str, refs: tuple[str, ...], shown_value: float, placement: Vec2 | None,
        conditions: tuple[str, ...] | None = None,
    ) -> bool:
        """True when adding this (new) driving dimension would conflict with what is there."""
        if not self.solve_ok or self.find_dimension(dim_type, refs, conditions=conditions) is not None:
            return False
        probe = self.sketch.copy()
        try:
            self._orient_external(probe, dim_type, refs)
            stored = (
                dimensioning.to_stored_angle(probe, refs, shown_value, placement)
                if dim_type == "angle"
                else shown_value
            )
            probe.add_constraint(dim_type, list(refs), stored, placement=placement, conditions=conditions)
            result = solve_sketch(probe, apply=False)
        except SketchError:
            return False
        return result.status in ("inconsistent", "over_constrained")

    def place_dimension(
        self,
        dim_type: str,
        refs: tuple[str, ...],
        shown_value: float,
        placement: Vec2 | None,
        ask_reference: Callable[[], bool] | None = None,
        conditions: tuple[str, ...] | None = None,
    ) -> str | None:
        """Add a dimension; when it would over-define the sketch ``ask_reference`` decides.

        ``True`` adds it as a reference (driven) dimension, ``False`` (or no
        callback) adds nothing and returns ``None``.
        """
        relations.check_dimension_value(dim_type, shown_value)
        if relations.zero_relation(self.sketch, dim_type, refs, shown_value, conditions) is not None:
            return self.set_dimension(dim_type, refs, shown_value, placement, conditions=conditions)
        if self.would_overdefine(dim_type, refs, shown_value, placement, conditions):
            if ask_reference is None or not ask_reference():
                return None
            measured = dimensioning.measure(self.sketch, dim_type, refs, placement, conditions)
            return self.set_dimension(dim_type, refs, measured, placement, reference=True, conditions=conditions)
        return self.set_dimension(dim_type, refs, shown_value, placement, conditions=conditions)

    @staticmethod
    def _orient_external(sketch: Sketch, dim_type: str, refs: tuple[str, ...]) -> None:
        """A distance from a point to a referenced line needs the point on the line's right (signed solver)."""
        if dim_type == "distance" and len(refs) == 2:
            entities = sketch.entities
            if isinstance(entities.get(refs[0]), Point) and isinstance(entities.get(refs[1]), Line):
                external.orient_line_for_point(sketch, refs[1], refs[0])

    def set_dimension_placement(self, constraint_id: str, placement: Vec2) -> None:
        """Move a dimension's text/line (one undo step; used outside a drag)."""
        with self.transaction(apply=False):
            self.sketch.set_constraint_placement(constraint_id, placement)

    def move_dimension(self, constraint_id: str, placement: Vec2) -> None:
        """Placement change during a drag (``begin_drag``/``end_drag`` own the undo step)."""
        self.sketch.set_constraint_placement(constraint_id, placement)

    # -- property-manager edits (typed values) ---------------------------------------------

    def set_line_length(self, line_id: str, length: float, ask_reference: Callable[[], bool] | None = None) -> str | None:
        line = self.sketch.get(line_id)
        assert isinstance(line, Line)
        if length <= 0.0:
            raise SketchError("線段長度必須大於 0")
        return self.place_dimension("distance", (line.p1, line.p2), length, None, ask_reference)

    def set_line_angle(self, line_id: str, degrees: float) -> str:
        """Angle of a line from +X: an angle dimension against a hidden fixed construction axis."""
        line = self.sketch.get(line_id)
        assert isinstance(line, Line)
        degrees %= 360.0
        stored = degrees if degrees <= 180.0 else 360.0 - degrees
        start, end = self._xy(line.p1), self._xy(line.p2)
        length = dist(start, end)
        if stored in (0.0, 180.0):
            return self._line_to_horizontal(line, degrees)
        with self.transaction(anchor=line.p1):
            # the angle dimension is unsigned: first swing the end to the requested side
            # (above or below the axis), then let the solver set the exact value
            radians = math.radians(degrees)
            self.sketch.set_geometry(
                points={line.p2: (start[0] + length * math.cos(radians), start[1] + length * math.sin(radians))}
            )
            axis = self._x_axis_line()
            return self._set_dimension_in_place("angle", (line_id, axis), stored, None, False)

    # -- splines and ellipses in the property manager ----------------------------------------

    def spline_rows(self, spline_id: str) -> list[dict[str, float | None]]:
        """The points of a spline for its table: x, y and (where it has a tangent handle) the weight and angle (度)."""
        sketch = self.sketch
        spline = sketch.get(spline_id)
        assert isinstance(spline, Spline)
        pts = [self._xy(p) for p in spline.points]
        rows: list[dict[str, float | None]] = []
        for index, point in enumerate(pts):
            row: dict[str, float | None] = {"x": point[0], "y": point[1], "weight": None, "angle": None}
            handle = spline.handle_of(index)
            if handle:
                h = self._xy(handle)
                vec = (h[0] - point[0], h[1] - point[1])
                try:
                    scale = spl.handle_scale(pts, spline.closed, index)
                except spl.SplineError:
                    scale = 1.0
                row["weight"] = math.hypot(*vec) / scale
                row["angle"] = math.degrees(math.atan2(vec[1], vec[0])) % 360.0
            rows.append(row)
        return rows

    def set_spline_value(self, spline_id: str, index: int, key: str, value: float) -> None:
        """Type a value into the spline table: ``x`` / ``y`` of a point, or its tangent ``weight`` / ``angle``."""
        spline = self.sketch.get(spline_id)
        if not isinstance(spline, Spline):
            raise SketchError(f"「{spline_id}」不是雲形線")
        if key in ("x", "y"):
            current = self._xy(spline.points[index])
            self._reject_external([spline.points[index]])
            self.move_point(spline.points[index], value if key == "x" else current[0], value if key == "y" else current[1])
            return
        if key not in ("weight", "angle"):
            raise SketchError(f"雲形線表格沒有「{key}」欄")
        if key == "weight" and value <= 0.0:
            raise SketchError("切線力度必須大於 0")
        self._reject_external([spline.points[index]])
        if not spline.handle_of(index):
            self.add_tangent_handle(spline_id, index)
        spline = self.sketch.get(spline_id)
        assert isinstance(spline, Spline)
        handle = spline.handle_of(index)
        pts = [self._xy(p) for p in spline.points]
        base = pts[index]
        h = self._xy(handle)
        vec = (h[0] - base[0], h[1] - base[1])
        scale = spl.handle_scale(pts, spline.closed, index)
        weight = value if key == "weight" else math.hypot(*vec) / scale
        angle = math.radians(value) if key == "angle" else math.atan2(vec[1], vec[0])
        target = (base[0] + weight * scale * math.cos(angle), base[1] + weight * scale * math.sin(angle))
        self.move_point(handle, target[0], target[1])

    def set_spline_closed(self, spline_id: str, closed: bool) -> None:
        with self.transaction(apply=False):
            self.sketch.set_spline_closed(spline_id, closed)
        self._forget_missing()

    def ellipse_values(self, ellipse_id: str) -> dict[str, float]:
        """Centre, radii and the angle of the major axis (度) of an ellipse, for its form."""
        ellipse = self.sketch.get(ellipse_id)
        assert isinstance(ellipse, Ellipse)
        geom = self.sketch.ellipse_geometry(ellipse)
        return {
            "cx": geom.cx, "cy": geom.cy, "major": geom.a, "minor": geom.b,
            "angle": math.degrees(math.atan2(geom.uy, geom.ux)) % 360.0,
        }

    def set_ellipse_value(
        self, ellipse_id: str, key: str, value: float, ask_reference: Callable[[], bool] | None = None
    ) -> None:
        """Type a value into the ellipse form: centre ``cx`` / ``cy`` (moves the whole ellipse), ``major`` / ``minor`` radius or axis ``angle``."""
        ellipse = self.sketch.get(ellipse_id)
        assert isinstance(ellipse, Ellipse)
        own = [ellipse.center, ellipse.major, ellipse.minor, *(p for p in (ellipse.start, ellipse.end) if p)]
        self._reject_external(own)
        values = self.ellipse_values(ellipse_id)
        if key in ("cx", "cy"):
            dx = value - values["cx"] if key == "cx" else 0.0
            dy = value - values["cy"] if key == "cy" else 0.0
            with self.transaction(anchor=ellipse.center):
                self.sketch.set_geometry(points={pid: (self._xy(pid)[0] + dx, self._xy(pid)[1] + dy) for pid in own})
            return
        axis = ellipse.major_axis if key in ("major", "angle") else ellipse.minor_axis
        if key in ("major", "minor"):
            if value <= 0.0:
                raise SketchError("橢圓的半徑必須大於 0")
            if axis and isinstance(self.sketch.entities.get(axis), Line):
                self.set_line_length(axis, value, ask_reference)
                return
            end = ellipse.major if key == "major" else ellipse.minor
            c = self._xy(ellipse.center)
            e = self._xy(end)
            d = dist(c, e)
            with self.transaction(anchor=ellipse.center):
                self.sketch.set_geometry(points={end: (c[0] + (e[0] - c[0]) * value / d, c[1] + (e[1] - c[1]) * value / d)})
            return
        if key != "angle":
            raise SketchError(f"橢圓表單沒有「{key}」欄")
        if axis and isinstance(self.sketch.entities.get(axis), Line):
            self.set_line_angle(axis, value)
            return
        c = self._xy(ellipse.center)
        turn = math.radians(value - values["angle"])
        ca, sa = math.cos(turn), math.sin(turn)
        rotated = {}
        for pid in own:
            x, y = self._xy(pid)
            rotated[pid] = (c[0] + (x - c[0]) * ca - (y - c[1]) * sa, c[1] + (x - c[0]) * sa + (y - c[1]) * ca)
        with self.transaction(anchor=ellipse.center):
            self.sketch.set_geometry(points=rotated)

    def _line_to_horizontal(self, line: Line, degrees: float) -> str:
        """An angle of 0 or 180 degrees from +X is not a dimension for the solver: it is 水平."""
        start = self._xy(line.p1)
        length = dist(start, self._xy(line.p2))
        with self.transaction(anchor=line.p1):
            end = (start[0] + (length if degrees < 90.0 else -length), start[1])
            self.sketch.set_geometry(points={line.p2: end})
            axis = self._find_x_axis_line()
            if axis is not None:
                for constraint in list(self.sketch.constraints):
                    if constraint.type == "angle" and set(constraint.refs) == {line.id, axis}:
                        self.sketch.remove_constraint(constraint.id)
            added = relations.add_relation(self.sketch, "horizontal", (line.id,))
        self.message = f"角度 {degrees:g}° 已改為水平限制條件"
        return added[0] if added else ""

    def _find_x_axis_line(self) -> str | None:
        sketch = self.sketch
        origins = {p.id for p in sketch.points if abs(p.x) < 1e-9 and abs(p.y) < 1e-9}
        fixed = {c.refs[0] for c in sketch.constraints if c.type == "fixed"}
        for candidate in sketch.lines:
            if candidate.construction and candidate.p1 in origins and candidate.p2 in fixed:
                end = self._xy(candidate.p2)
                if abs(end[0] - AXIS_REF_LENGTH) < 1e-9 and abs(end[1]) < 1e-9:
                    return candidate.id
        return None

    def _x_axis_line(self) -> str:
        origin = self.ensure_origin()
        sketch = self.sketch
        found = self._find_x_axis_line()
        if found is not None:
            return found
        end_id = sketch.add_point(AXIS_REF_LENGTH, 0.0)
        sketch.add_constraint("fixed", [end_id])
        return sketch.add_line(origin, end_id, construction=True)

    def move_point(self, point_id: str, x: float, y: float) -> None:
        """Put a point at (x, y); the rest of the sketch follows its constraints."""
        with self.transaction(anchor=point_id):
            self.sketch.set_geometry(points={point_id: (x, y)})

    def _anchor_of(self, refs: tuple[str, ...]) -> str | None:
        """The point that stays put when a dimension on ``refs`` changes."""
        entity = self.sketch.entities.get(refs[0])
        if isinstance(entity, Point):
            return entity.id
        if isinstance(entity, Line):
            return entity.p1
        if isinstance(entity, (Circle, Arc, Ellipse)):
            return entity.center
        if isinstance(entity, Spline):
            return entity.points[0]
        return None

    def applicable_constraints(self, ids: list[str]) -> list[tuple[str, tuple[str, ...]]]:
        """Value-less constraint types that can be added on the selected entities."""
        entities = self.sketch.entities
        if not ids or any(i not in entities for i in ids):
            return []
        kinds = {i: entities[i].kind for i in ids}
        fixed = self.sketch.external_members()
        if all(i in fixed for i in ids):
            return []  # model geometry is fixed: a relation between two of them could only conflict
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
        if len(ids) == 2:
            first, second = ids
            if kinds[first] == kinds[second] == "line":
                found.append(("collinear", (first, second)))
            elif kinds[first] in ("circle", "arc") and kinds[second] in ("circle", "arc"):
                found.append(("concentric", (first, second)))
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

    # -- more drawing helpers ---------------------------------------------------------------

    def add_point_entity(self, where: Where) -> str:
        """A lone point (a snap onto an existing point just returns it)."""
        with self.transaction(apply=False):
            return self._point(where)

    def add_text(self, where: Where, content: str = "文字", **style: object) -> str:
        """文字 anchored at ``where`` (a snap onto a point reuses it); returns the text entity id."""
        with self.transaction(apply=False):
            anchor = self._point(where)
            return self.sketch.add_text(anchor, content, **style)

    #: Keys of a text entity the property form edits.
    TEXT_KEYS = ("text", "font", "height", "angle", "bold", "italic", "width_factor", "spacing", "halign", "curve", "flip")

    def text_values(self, text_id: str) -> dict:
        """Current values of the form fields of a text entity (plus the curves it could follow)."""
        entity = self.sketch.get(text_id)
        if not isinstance(entity, Text):
            raise SketchError("選取的圖元不是文字")
        values: dict = {key: getattr(entity, key) for key in self.TEXT_KEYS}
        values["curves"] = [
            (e.id, f"{label} {e.id}")
            for e in self.sketch.entities.values()
            if e.kind in ("line", "circle", "arc", "spline", "ellipse") and not getattr(e, "construction", False)
            for label in [{"line": "直線", "circle": "圓", "arc": "圓弧", "spline": "雲形線", "ellipse": "橢圓"}[e.kind]]
        ]
        return values

    def set_text_value(self, text_id: str, key: str, value: object) -> None:
        """Change one field of a text entity (one undo step); picking a curve moves the anchor onto its start."""
        if key not in self.TEXT_KEYS:
            raise SketchError(f"文字沒有「{key}」這個欄位")
        entity = self.sketch.get(text_id)
        if not isinstance(entity, Text):
            raise SketchError("選取的圖元不是文字")
        if key == "curve" and value:
            target = self.sketch.entities.get(str(value))
            if target is None or target.kind not in ("line", "circle", "arc", "spline", "ellipse"):
                raise SketchError("文字只能沿草圖中的線、圓、弧、雲形線或橢圓排列")
        with self.transaction(apply=False):
            if key == "curve" and value and not entity.curve:
                from shincad.gui.sketch.geometry2d import entity_polyline

                start = entity_polyline(self.sketch, str(value))[0]
                self.sketch.move_point(entity.anchor, start[0], start[1])
            self.sketch.replace_entity(replace(entity, **{key: value}))

    def add_arc_three_points(self, start: Where, end: Where, through: Vec2) -> str:
        """Arc from ``start`` to ``end`` passing ``through``; the centre is a new point."""
        a = start.xy if isinstance(start, Snap) else start
        b = end.xy if isinstance(end, Snap) else end
        found = cv.circumcircle(a, through, b)
        if found is None:
            raise SketchError("三點共線，無法畫圓弧")
        center, _radius = found
        # counterclockwise from start to end must pass through ``through``
        ccw_first = cv.cross(cv.sub(a, center), cv.sub(through, center)) > 0.0
        with self.transaction(apply=False):
            pa, pb = self._point(start), self._point(end)
            pc = self.sketch.add_point(center[0], center[1])
            return self.sketch.add_arc(pc, pa, pb) if ccw_first else self.sketch.add_arc(pc, pb, pa)

    def add_circle_three_points(self, a: Where, b: Where, c: Where) -> str:
        """Circle through three positions; snapped points get a point-on-circle constraint."""
        pts = [w.xy if isinstance(w, Snap) else w for w in (a, b, c)]
        found = cv.circumcircle(*pts)
        if found is None:
            raise SketchError("三點共線，無法畫圓")
        center, radius = found
        with self.transaction(apply=False):
            pc = self.sketch.add_point(center[0], center[1])
            circle = self.sketch.add_circle(pc, radius)
            for where in (a, b, c):
                if isinstance(where, Snap) and where.kind in ("point", "origin"):
                    point_id = self._point(where)
                    ops._try_add(self.sketch, "point_on", [point_id, circle])
        return circle

    def add_tangent_arc(self, source: str, point_id: str, end: Where) -> str:
        end_xy = end.xy if isinstance(end, Snap) else end
        with self.transaction(apply=False):
            end_id = self._point(end) if isinstance(end, Snap) and end.kind == "point" else None
            return ops.add_tangent_arc(self.sketch, source, point_id, end_xy, end_id=end_id)

    def add_slot(self, c1: Where, c2: Where, width: float) -> dict:
        a = c1.xy if isinstance(c1, Snap) else c1
        b = c2.xy if isinstance(c2, Snap) else c2
        with self.transaction(apply=False):
            id1 = self._point(c1) if isinstance(c1, Snap) and c1.kind in ("point", "origin") else None
            id2 = self._point(c2) if isinstance(c2, Snap) and c2.kind in ("point", "origin") else None
            return ops.add_slot(self.sketch, a, b, width, c1_id=id1, c2_id=id2)

    def add_polygon(self, center: Where, radius: float, sides: int, angle: float, circumscribed: bool) -> dict:
        c = center.xy if isinstance(center, Snap) else center
        with self.transaction(apply=False):
            cid = self._point(center) if isinstance(center, Snap) and center.kind in ("point", "origin") else None
            return ops.add_polygon(self.sketch, c, radius, sides, angle, circumscribed=circumscribed, center_id=cid)

    def add_three_point_rectangle(self, p1: Vec2, p2: Vec2, p3: Vec2) -> list[str]:
        with self.transaction(apply=False):
            return ops.add_three_point_rectangle(self.sketch, p1, p2, p3)

    def add_parallelogram(self, p1: Vec2, p2: Vec2, p3: Vec2) -> list[str]:
        with self.transaction(apply=False):
            return ops.add_parallelogram(self.sketch, p1, p2, p3)

    # -- editing operations (each one undo step) -----------------------------------------------

    def selected_entities(self) -> list[str]:
        """Selected ids that are entities (not constraints)."""
        return [i for i in self.selection if i in self.sketch.entities]

    def trim(self, entity_id: str, pos: Vec2) -> str:
        self._reject_external([entity_id])
        with self.transaction(apply=False):
            what = ops.trim_at(self.sketch, entity_id, pos)
        self._forget_missing()
        return what

    def trim_many(self, crossings: list[tuple[str, Vec2]], tol: float) -> int:
        """Trim each ``(entity id, crossing position)`` in one undo step (power trim); returns how many worked.

        An entity that was split by an earlier trim is found again by its position.
        """
        from shincad.gui.sketch.geometry2d import entity_distance, pick

        count = 0
        with self.transaction(apply=False):
            for entity_id, pos in crossings:
                entities = self.sketch.entities
                if entity_id in entities and not isinstance(entities[entity_id], Point) and entity_distance(
                    self.sketch, entity_id, pos
                ) <= tol:
                    target: str | None = entity_id
                else:
                    target = pick(self.sketch, pos, tol, ("line", "circle", "arc", "spline", "ellipse"))
                if target is None:
                    continue
                try:
                    ops.trim_at(self.sketch, target, pos)
                except SketchError:
                    continue
                count += 1
            if count == 0:
                raise SketchError("沒有可修剪的線段")
        self._forget_missing()
        return count

    def extend(self, entity_id: str, pos: Vec2) -> str:
        self._reject_external([entity_id])
        with self.transaction(apply=False):
            what = ops.extend_at(self.sketch, entity_id, pos)
        self._forget_missing()
        return what

    def trim_corner(self, first: tuple[str, Vec2], second: tuple[str, Vec2]) -> str:
        with self.transaction(apply=False):
            what = ops.trim_corner(self.sketch, first, second)
        self._forget_missing()
        return what

    def offset(self, ids: list[str], distance: float, side: Vec2, **options) -> list[str]:  # type: ignore[no-untyped-def]
        with self.transaction(apply=False):
            created = ops.offset_entities(self.sketch, ids, distance, side, **options)
        return created

    def mirror(self, ids: list[str], axis_id: str) -> list[str]:
        with self.transaction(apply=False):
            return ops.mirror_entities(self.sketch, ids, axis_id)

    def fillet(self, point_id: str, radius: float, add_dimension: bool = True) -> str:
        with self.transaction(apply=False):
            arc = ops.fillet_corner(self.sketch, point_id, radius, add_dimension=add_dimension)
        self._forget_missing()
        return arc

    def chamfer(self, point_id: str, distance: float, distance2: float | None = None, angle: float | None = None) -> str:
        with self.transaction(apply=False):
            line = ops.chamfer_corner(self.sketch, point_id, distance, distance2, angle=angle)
        self._forget_missing()
        return line

    def pattern_linear(self, ids: list[str], **options) -> list[str]:  # type: ignore[no-untyped-def]
        with self.transaction(apply=False):
            return ops.linear_pattern(self.sketch, ids, **options)

    def pattern_circular(self, ids: list[str], center: Vec2, **options) -> list[str]:  # type: ignore[no-untyped-def]
        with self.transaction(apply=False):
            return ops.circular_pattern(self.sketch, ids, center, **options)

    def _reject_external(self, ids: list[str]) -> None:
        """References follow the model; editing their geometry would only be undone by the next rebuild."""
        members = self.sketch.external_members()
        if any(i in members for i in ids):
            if self.converted_in(ids):
                raise SketchError("轉換圖元連動於模型，不能移動、旋轉、縮放或修剪；先在右鍵選單選「中斷連結」就可以像一般圖元編輯")
            raise SketchError("連動的模型參考（紫色虛線）會隨模型改變，不能移動、旋轉、縮放或修剪；要移除請選取後刪除")

    def move(self, ids: list[str], dx: float, dy: float, copy: bool = False) -> list[str]:
        if not copy:
            self._reject_external(ids)
        with self.transaction(apply=False):
            return ops.move_entities(self.sketch, ids, dx, dy, copy=copy)

    def rotate(self, ids: list[str], center: Vec2, degrees: float, copy: bool = False) -> list[str]:
        if not copy:
            self._reject_external(ids)
        with self.transaction(apply=False):
            return ops.rotate_entities(self.sketch, ids, center, degrees, copy=copy)

    def scale(self, ids: list[str], center: Vec2, factor: float, copy: bool = False) -> list[str]:
        if not copy:
            self._reject_external(ids)
        with self.transaction(apply=False):
            return ops.scale_entities(self.sketch, ids, center, factor, copy=copy)

    def convert(self, curves: list[tuple]) -> list[str]:
        """Add projected model / sketch geometry (see ``ops.add_projected_curves``)."""
        if not curves:
            raise SketchError("沒有可轉換的圖元")
        with self.transaction(apply=False):
            return ops.add_projected_curves(self.sketch, curves)

    def convert_linked(self, items: list[tuple[tuple, dict | None]]) -> list[str]:
        """轉換圖元: model / sketch geometry as linked entities (``(curve, source)`` pairs, see ``ops.add_linked_curves``)."""
        if not items:
            raise SketchError("沒有可轉換的圖元")
        with self.transaction(apply=False):
            return ops.add_linked_curves(self.sketch, items)

    def _forget_missing(self) -> None:
        alive = set(self.sketch.entities) | {c.id for c in self.sketch.constraints}
        self.selection = [i for i in self.selection if i in alive]
        if self.hover not in alive:
            self.hover = None

    # -- display --------------------------------------------------------------------------

    def labels(self, mm_per_px: float) -> list[Label]:
        """Labels of all constraints, positioned with a pixel offset from the geometry."""
        labels: list[Label] = []
        stacked: dict[tuple[int, int], int] = {}
        conflicts = self.conflicting
        for constraint in self.sketch.constraints:
            if not self.show_relations and constraint.type not in dimensioning.VALUE_TYPES:
                continue
            try:
                label = self._label(constraint, mm_per_px, stacked, constraint.id in conflicts)
            except (SketchError, dimensioning.DimensionError, AssertionError):
                continue
            labels.append(label)
        if self.show_relations:
            labels.extend(self._link_labels(mm_per_px))
        return labels

    def _link_labels(self, mm_per_px: float) -> list[Label]:
        """The 「在邊線上」 glyph of each linked converted entity (not a constraint: ids start with ``link:``)."""
        out: list[Label] = []
        sketch = self.sketch
        for entity_id in sorted(sketch.converted):
            entity = sketch.entities.get(entity_id)
            if entity is None or isinstance(entity, Point):
                continue
            base = entity_anchor(sketch, entity_id)
            shift = 17.0 * mm_per_px * 0.7071
            out.append(Label(f"{LINK_PREFIX}{entity_id}", "", (base[0] + shift, base[1] + shift), False, False, "on_edge"))
        return out

    def _label(self, constraint: Constraint, mm_per_px: float, stacked: dict, conflicting: bool) -> Label:
        sketch = self.sketch
        px = max(mm_per_px, 1e-9)
        if constraint.type in dimensioning.VALUE_TYPES:
            text = dimensioning.dimension_text(sketch, constraint, self.units)
            placement = constraint.placement
            if placement is None:
                placement = dimensioning.default_placement(
                    sketch, constraint.type, constraint.refs, mm_per_px, constraint.conditions
                )
                # automatic positions on the same spot are fanned out
                key = (round(placement[0] / px / 6), round(placement[1] / px / 6))
                slot = stacked.get(key, 0)
                stacked[key] = slot + 1
                if slot:
                    shift = 0.7071 * 16.0 * slot * mm_per_px
                    placement = (placement[0] + shift, placement[1] + shift)
            shape = dimensioning.layout(
                sketch, constraint.type, constraint.refs, placement, text, mm_per_px, constraint.conditions
            )
            return Label(constraint.id, text, shape.text_pos, True, conflicting, None, shape, constraint.reference)
        anchors = [entity_anchor(sketch, ref) for ref in constraint.refs]
        base = (sum(a[0] for a in anchors) / len(anchors), sum(a[1] for a in anchors) / len(anchors))
        offset = self._offset_direction(constraint)
        key = (round(base[0] / px / 4), round(base[1] / px / 4))
        slot = stacked.get(key, 0)
        stacked[key] = slot + 1
        distance_px = 17.0 + 16.0 * slot
        position = (base[0] + offset[0] * distance_px * mm_per_px, base[1] + offset[1] * distance_px * mm_per_px)
        text = CONSTRAINT_GLYPHS.get(constraint.type, constraint.type)
        return Label(constraint.id, text, position, False, conflicting, constraint.type)

    def _offset_direction(self, constraint: Constraint) -> Vec2:
        """Unit direction a glyph is pushed away from its geometry (perpendicular to lines)."""
        sketch = self.sketch
        first = sketch.entities.get(constraint.refs[0])
        direction: Vec2 | None = None
        if isinstance(first, Line):
            a, b = xy(sketch, first.p1), xy(sketch, first.p2)
            direction = (b[0] - a[0], b[1] - a[1])
        if direction is None or math.hypot(*direction) < 1e-12:
            return (0.7071, 0.7071)
        length = math.hypot(*direction)
        return (-direction[1] / length, direction[0] / length)

    def label_hit(self, pos: Vec2, tol: float, mm_per_px: float) -> str | None:
        """Id of the constraint whose glyph or dimension lies within ``tol`` mm of ``pos``."""
        best: tuple[float, str] | None = None
        for label in self.labels(mm_per_px):
            if label.constraint_id.startswith(LINK_PREFIX):
                continue
            if label.shape is not None:
                distance = dimensioning.shape_hit(label.shape, pos, tol)
            else:
                distance = dist(pos, label.position)
                distance = distance if distance <= tol else None
            if distance is not None and (best is None or distance < best[0]):
                best = (distance, label.constraint_id)
        return best[1] if best else None

    def circle_or_arc_radius(self, entity_id: str) -> float | None:
        entity = self.sketch.entities.get(entity_id)
        if isinstance(entity, Circle):
            return entity.radius
        if isinstance(entity, Arc):
            return dist(xy(self.sketch, entity.center), xy(self.sketch, entity.start))
        return None
