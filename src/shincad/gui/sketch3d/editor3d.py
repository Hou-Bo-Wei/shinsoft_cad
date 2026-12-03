"""3D sketch editing mode of the main window (SolidWorks 「3D 草圖」).

``Sketch3DEditor`` owns one session at a time. The mouse draws in the *cursor plane* (XY, YZ or ZX through the last
placed point; Tab switches), a triad at the cursor shows which plane that is. Lines snap to existing points and to
model vertices and lock onto the X, Y and Z directions (adding 沿 X／Y／Z); relations and dimensions are added from the
panel with the selection. On 確認 the sketch is stored with one ``feature_add`` / ``feature_edit`` command.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QInputDialog, QMainWindow, QMessageBox

from shincad.core.builtin_commands import default_feature_name
from shincad.gui.actions import make_action
from shincad.gui.sketch.picking import PlaneProjector, ray_plane_intersection
from shincad.gui.sketch3d.panel3d import RELATION_ORDER, TOOL_TEXT, Sketch3DPanel
from shincad.gui.sketch3d.render3d import PLANE_NAMES, PLANE_NORMALS, Sketch3DRenderer, pixel_size
from shincad.sketch3d.model import AXIS_TYPES, CONSTRAINT3_SPECS, DIMENSION_TYPES, Sketch3D, Sketch3DError
from shincad.sketch3d.solver import Solve3Result, solve_sketch3d

__all__ = ["Sketch3DEditor", "describe_constraint"]

Vec3 = tuple[float, float, float]
#: Pixels within which the pointer snaps to a point or hits a curve.
PICK_PX = 10.0
#: A line closer than this angle (degrees) to an axis locks onto it.
AXIS_LOCK_DEG = 3.0
#: Largest number of model vertices offered as snap targets.
MAX_MODEL_VERTICES = 4000
UNDO_LIMIT = 100

PROMPTS = {
    "select": "點選點或曲線（Ctrl 加選）；拖曳點可移動；選好後在下面加入限制條件。按住滑鼠中鍵旋轉視角。",
    "line": "點一下放起點，再點放終點。Tab 切換游標所在平面；貼近軸向會自動鎖定沿 X／Y／Z。",
    "arc": "依序點起點、終點，再點圓弧上的一點。",
    "spline": "依序點通過的點，雙擊或 Enter 完成。",
    "point": "點一下放一個點。",
    "dimension": "點一條直線標長度，或依序點兩個點標距離。",
}


def describe_constraint(sketch: Sketch3D, constraint_id: str) -> str:
    """Panel text of a relation: ``長度 1000（l2）``."""
    c = sketch.constraints[constraint_id]
    spec = CONSTRAINT3_SPECS[c.type]
    refs = "、".join(c.refs)
    if c.type in DIMENSION_TYPES:
        return f"{spec.label} {c.value:g}（{refs}）"
    return f"{spec.label}（{refs}）"


class _Hit:
    """What the pointer is on: a snap target, or the cursor position alone."""

    def __init__(self, position: Vec3, snap: str | None = None, entity: str | None = None) -> None:
        self.position = position
        self.snap = snap  # None | "point" (sketch point) | "model" (model vertex or origin)
        self.entity = entity


class Sketch3DEditor(QObject):
    """Controller of the interactive 3D sketch mode."""

    #: True when a session starts, False when it ends (stored or not).
    mode_changed = Signal(bool)

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.controller = window.controller  # type: ignore[attr-defined]
        self.viewport = window.viewport  # type: ignore[attr-defined]
        self.sketch: Sketch3D | None = None
        self.feature_id: str | None = None
        self.tool = "select"
        self.plane = 0
        self.selection: list[str] = []
        self.hover: str | None = None
        self.modified = False
        self.result: Solve3Result | None = None
        self.renderer: Sketch3DRenderer | None = None
        self.projector: PlaneProjector | None = None
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._original: dict | None = None
        self._chain: list[str] = []  # points placed by the tool in progress (line chain, arc, spline)
        self._cursor: Vec3 | None = None
        self._cursor_hit: _Hit | None = None
        self._infer_axis: int | None = None
        self._anchor: Vec3 = (0.0, 0.0, 0.0)
        self._model_points: list[Vec3] = []
        self._dimension_first: str | None = None
        self._drag: tuple[str, dict] | None = None
        self._left_down = False
        self._ignore_release = False
        self._refreshing = False
        self._saved_planes_visible = True
        self._saved_reference_visible = True
        self._camera_observer: int | None = None
        self._camera_key: tuple | None = None
        # Replaceable hooks (tests substitute them for the modal dialogs).
        self.ask_value = self._ask_value_dialog
        self.confirm_discard = self._confirm_discard_dialog
        self._build_ui()
        self._set_ui_active(False)

    # -- UI -------------------------------------------------------------------------------------

    def _build_ui(self) -> None:
        window = self.window
        self.insert_action: QAction = make_action(
            window, "3D 草圖", "sketch3d", "在模型空間畫點、線、圓弧與雲形線，並加沿 X／Y／Z、平行、垂直、尺寸等限制條件", self.insert_sketch
        )
        self.panel = Sketch3DPanel()
        self.panel.tool_chosen.connect(self.set_tool)
        self.panel.plane_chosen.connect(self.set_plane)
        self.panel.relation_chosen.connect(self.add_relation)
        self.panel.constraint_deleted.connect(self.delete_constraint)
        self.panel.constraint_edit.connect(self.edit_dimension)
        self.panel.point_edited.connect(self.set_selected_point)
        self.panel.confirm_requested.connect(self.confirm)
        self.panel.cancel_requested.connect(self.cancel_clicked)
        self.tab_action = make_action(window, "切換游標平面", "", "切換 3D 草圖游標所在的平面（XY → YZ → ZX）", self.cycle_plane, ["Tab"])
        self.escape_action = make_action(window, "取消工具", "", "結束目前的操作", self.on_escape, ["Esc"])
        self.delete_action = make_action(window, "刪除", "", "刪除選取的圖元", self.delete_selected, ["Delete"])
        self.undo_action = make_action(window, "復原", "", "復原 3D 草圖內的上一個動作", self.undo, ["Ctrl+Z"])
        self.redo_action = make_action(window, "重做", "", "重做 3D 草圖內被復原的動作", self.redo, ["Ctrl+Y", "Ctrl+Shift+Z"])
        self.enter_action = make_action(window, "完成", "", "完成雲形線", self.on_enter, ["Return"])
        self.confirm_action = make_action(window, "確認", "", "結束 3D 草圖並儲存", self.confirm, ["Ctrl+Return", "Ctrl+Enter"])
        self._shortcut_actions = (
            self.tab_action, self.escape_action, self.delete_action, self.undo_action, self.redo_action,
            self.enter_action, self.confirm_action,
        )
        for action in self._shortcut_actions:
            window.addAction(action)
        from PySide6.QtWidgets import QLabel

        status = window.statusBar()
        self.coord_label = QLabel("")
        status.addPermanentWidget(self.coord_label)

    def _set_ui_active(self, active: bool) -> None:
        self.panel.setVisible(active)
        self.coord_label.setVisible(active)
        for action in self._shortcut_actions:
            action.setEnabled(active)
        if not active:
            self.coord_label.setText("")

    # -- state ---------------------------------------------------------------------------------

    @property
    def active(self) -> bool:
        return self.sketch is not None

    def editing_name(self) -> str:
        part = self.controller.part
        if self.sketch is None or part is None:
            return ""
        if self.feature_id is not None:
            try:
                return part.find(self.feature_id).name
            except KeyError:
                return ""
        return default_feature_name(part, "3D 草圖")

    @property
    def plane_name(self) -> str:
        return PLANE_NAMES[self.plane]

    # -- entering and leaving ---------------------------------------------------------------------

    def insert_sketch(self) -> bool:
        """插入 → 3D 草圖: a new, empty 3D sketch."""
        if self.active or self.controller.part is None:
            if self.controller.part is None:
                self._message("文件中沒有零件，無法建立 3D 草圖")
            return False
        return self._begin(Sketch3D(), None)

    def begin_edit(self, feature_id: str) -> bool:
        part = self.controller.part
        if self.active or part is None:
            return False
        try:
            feature = part.find(feature_id)
        except KeyError:
            return False
        if feature.type != "sketch3d":
            return False
        try:
            sketch = Sketch3D.from_dict(feature.params["sketch"])
        except Exception as exc:  # noqa: BLE001  (corrupt stored data must not crash the UI)
            self._message(f"無法開啟 3D 草圖：{exc}")
            return False
        return self._begin(sketch, feature_id)

    def _begin(self, sketch: Sketch3D, feature_id: str | None) -> bool:
        scene = self.viewport.scene
        self.sketch = sketch
        self.feature_id = feature_id
        self._original = sketch.to_dict()
        self.tool = "select"
        self.plane = 0
        self.selection = []
        self.hover = None
        self.modified = False
        self._undo, self._redo = [], []
        self._chain = []
        self._dimension_first = None
        self._drag = None
        self._cursor, self._cursor_hit, self._infer_axis = None, None, None
        self._anchor = (0.0, 0.0, 0.0)
        self._model_points = self._collect_model_points()
        self.projector = PlaneProjector(scene.renderer, None)  # type: ignore[arg-type]  (only the rays are used)
        self.renderer = Sketch3DRenderer(scene.renderer)
        self.viewport.finish_view_animation()
        self._saved_planes_visible = self.viewport.is_datum_visible("planes")
        self._saved_reference_visible = self.viewport.is_datum_visible("reference")
        self.viewport.set_datum_visible("planes", False)
        self.viewport.set_datum_visible("reference", False)
        scene.set_dimmed(True)
        self.window.viewport_sync.set_hidden_sketch(feature_id)  # type: ignore[attr-defined]
        self._solve()
        self._left_down = False
        self._ignore_release = False
        self.viewport.input_widget.installEventFilter(self)
        self.viewport.input_widget.setMouseTracking(True)
        self._camera_key = None
        self._camera_observer = scene.renderer.GetActiveCamera().AddObserver("ModifiedEvent", self._camera_modified)
        self._set_ui_active(True)
        self.panel.set_tool("select")
        self.panel.set_plane(self.plane)
        self.panel.set_prompt(PROMPTS["select"])
        self.mode_changed.emit(True)
        self._message("3D 草圖：Tab 切換游標所在的平面", 5000)
        if not sketch.is_empty():
            self.fit_view()
        self.refresh()
        return True

    def _end(self) -> None:
        scene = self.viewport.scene
        self.viewport.input_widget.removeEventFilter(self)
        if self._camera_observer is not None:
            scene.renderer.GetActiveCamera().RemoveObserver(self._camera_observer)
            self._camera_observer = None
        if self.renderer is not None:
            self.renderer.remove()
        self.renderer = None
        self.projector = None
        self.sketch = None
        self.feature_id = None
        self._chain = []
        self._left_down = False
        scene.set_dimmed(False)
        self.viewport.set_datum_visible("planes", self._saved_planes_visible)
        self.viewport.set_datum_visible("reference", self._saved_reference_visible)
        self.window.viewport_sync.set_hidden_sketch(None)  # type: ignore[attr-defined]
        self._set_ui_active(False)
        self.mode_changed.emit(False)
        self.viewport.render()

    def _collect_model_points(self) -> list[Vec3]:
        shape = self.controller.display_shape
        points: list[Vec3] = [(0.0, 0.0, 0.0)]
        if shape is None:
            return points
        try:
            for vertex in shape.Vertices()[:MAX_MODEL_VERTICES]:
                c = vertex.Center()
                points.append((c.x, c.y, c.z))
        except Exception:  # noqa: BLE001
            pass
        return points

    def fit_view(self) -> None:
        """適合視窗 while sketching: frame the sketch (and the model)."""
        sketch = self.sketch
        box = sketch.bounding_box() if sketch is not None else None
        if box is None:
            self.viewport.fit_all()
            return
        (x0, y0, z0), (x1, y1, z1) = box
        pad = max(x1 - x0, y1 - y0, z1 - z0, 50.0) * 0.15
        self.viewport.frame_bounds((x0 - pad, x1 + pad, y0 - pad, y1 + pad, z0 - pad, z1 + pad))

    # -- tools -------------------------------------------------------------------------------------

    def set_tool(self, name: str) -> None:
        if self.sketch is None or name not in TOOL_TEXT:
            return
        self._finish_chain(commit=False)
        self.tool = name
        self._dimension_first = None
        self.panel.set_tool(name)
        self.panel.set_prompt(PROMPTS[name])
        self.refresh()

    def set_plane(self, index: int) -> None:
        if self.sketch is None:
            return
        self.plane = index % 3
        self.panel.set_plane(self.plane)
        self.refresh()

    def cycle_plane(self) -> None:
        self.set_plane(self.plane + 1)
        self._message(f"游標平面：{self.plane_name}", 2000)

    def on_escape(self) -> None:
        if self.sketch is None:
            return
        if self._chain:
            self._finish_chain(commit=False)
        elif self._dimension_first is not None:
            self._dimension_first = None
        elif self.tool != "select":
            self.set_tool("select")
        elif self.selection:
            self.selection = []
        else:
            self.cancel()
            return
        self.refresh()

    def on_enter(self) -> None:
        if self.sketch is not None and self.tool == "spline":
            self._finish_chain(commit=True)
            self.refresh()

    # -- undo ----------------------------------------------------------------------------------------

    def _push_undo(self) -> None:
        assert self.sketch is not None
        self._undo.append(self.sketch.to_dict())
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()
        self.modified = True

    def _restore(self, data: dict) -> None:
        self.sketch = Sketch3D.from_dict(data)
        self.selection = []
        self._chain = []
        self._solve()

    def undo(self) -> None:
        if self.sketch is None or not self._undo:
            return
        self._redo.append(self.sketch.to_dict())
        self._restore(self._undo.pop())
        self.modified = True
        self.refresh()

    def redo(self) -> None:
        if self.sketch is None or not self._redo:
            return
        self._undo.append(self.sketch.to_dict())
        self._restore(self._redo.pop())
        self.refresh()

    # -- solving ---------------------------------------------------------------------------------------

    def _solve(self, drag: dict | None = None) -> Solve3Result:
        assert self.sketch is not None
        self.result = solve_sketch3d(self.sketch, apply=True, drag=drag)
        return self.result

    # -- editing operations ---------------------------------------------------------------------------

    def _message(self, text: str, ms: int = 6000) -> None:
        self.window.statusBar().showMessage(text, ms)

    def _has_line(self, a: str, b: str) -> bool:
        assert self.sketch is not None
        return any({l.p1, l.p2} == {a, b} for l in self.sketch.lines.values())

    def add_point_at(self, hit: _Hit | Vec3) -> str:
        """The id of the sketch point at a hit (an existing one when snapped, else a new one)."""
        assert self.sketch is not None
        if isinstance(hit, _Hit) and hit.snap == "point" and hit.entity in self.sketch.points:
            return hit.entity
        position = hit.position if isinstance(hit, _Hit) else hit
        return self.sketch.add_point(*position).id

    def _finish_chain(self, commit: bool) -> None:
        """End the tool in progress; a spline with enough points is stored when ``commit``."""
        if self.sketch is not None and commit and self.tool == "spline" and len(self._chain) >= 2:
            self.sketch.add_spline(list(self._chain))
            self._solve()
        self._chain = []
        self._infer_axis = None

    def _click(self, hit: _Hit, *, ctrl: bool = False, double: bool = False) -> None:
        sketch = self.sketch
        assert sketch is not None
        tool = self.tool
        if tool == "select":
            self._select_at(hit, ctrl)
            return
        if tool == "dimension":
            self._dimension_click(hit)
            return
        if double and tool in ("line", "spline"):
            self._finish_chain(commit=tool == "spline")
            return
        self._push_undo()
        if tool == "point":
            sketch.add_point(*hit.position)
        elif tool == "line":
            point_id = self.add_point_at(hit)
            if self._chain and self._chain[-1] != point_id and not self._has_line(self._chain[-1], point_id):
                line = sketch.add_line(self._chain[-1], point_id)
                if self._infer_axis is not None:
                    sketch.add_constraint(("along_x", "along_y", "along_z")[self._infer_axis], [line.id])
            self._chain = [point_id]
        elif tool == "arc":
            point_id = self.add_point_at(hit)
            if point_id not in self._chain:
                self._chain.append(point_id)
            if len(self._chain) == 3:
                start, end, mid = self._chain
                sketch.add_arc(start, mid, end)
                self._chain = []
        elif tool == "spline":
            point_id = self.add_point_at(hit)
            if not self._chain or self._chain[-1] != point_id:
                self._chain.append(point_id)
        self._infer_axis = None
        self._solve()

    def _select_at(self, hit_or_none: _Hit, ctrl: bool) -> None:
        entity = self.pick_entity(self._last_pixel) if self._last_pixel is not None else None
        if entity is None:
            if not ctrl:
                self.selection = []
            return
        if ctrl:
            self.selection = [e for e in self.selection if e != entity] if entity in self.selection else [*self.selection, entity]
        else:
            self.selection = [entity]

    _last_pixel: tuple[float, float] | None = None

    def _dimension_click(self, hit: _Hit) -> None:
        sketch = self.sketch
        assert sketch is not None
        entity = self.pick_entity(self._last_pixel) if self._last_pixel is not None else None
        if entity is None:
            return
        if entity in sketch.lines and self._dimension_first is None:
            line = sketch.lines[entity]
            current = math.dist(sketch.points[line.p1].xyz, sketch.points[line.p2].xyz)
            self._add_dimension("length", [entity], current)
        elif entity in sketch.points:
            if self._dimension_first is None:
                self._dimension_first = entity
            elif entity != self._dimension_first:
                current = math.dist(sketch.points[self._dimension_first].xyz, sketch.points[entity].xyz)
                first, self._dimension_first = self._dimension_first, None
                self._add_dimension("distance", [first, entity], current)

    def _add_dimension(self, ctype: str, refs: list[str], current: float) -> None:
        value = self.ask_value(CONSTRAINT3_SPECS[ctype].label, current)
        if value is None:
            return
        self._add_constraint(ctype, refs, value)

    def _add_constraint(self, ctype: str, refs: list[str], value: float | None = None) -> bool:
        """Add a relation; a relation that makes the sketch unsolvable is taken back."""
        sketch = self.sketch
        assert sketch is not None
        before = sketch.to_dict()
        try:
            sketch.add_constraint(ctype, refs, value)
        except Sketch3DError as exc:
            self._message(str(exc))
            return False
        result = solve_sketch3d(sketch, apply=True)
        if result.status != "ok":
            self._restore(before)
            self._message(f"{CONSTRAINT3_SPECS[ctype].label}與現有的限制條件衝突，沒有加入")
            self.refresh()
            return False
        self._undo.append(before)
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()
        self.modified = True
        self.result = result
        return True

    # -- relations from the panel ---------------------------------------------------------------------

    def available_relations(self) -> set[str]:
        sketch = self.sketch
        if sketch is None or not self.selection:
            return set()
        kinds = [sketch.kind_of(e) for e in self.selection]
        if kinds == ["line"]:
            return {"along_x", "along_y", "along_z", "length"}
        if kinds == ["point"]:
            return {"fixed", "coord_x", "coord_y", "coord_z"}
        if kinds == ["point", "point"]:
            return {"along_x", "along_y", "along_z", "coincident", "distance"}
        if kinds == ["line", "line"]:
            return {"parallel", "perpendicular", "equal"}
        return set()

    def add_relation(self, ctype: str) -> bool:
        sketch = self.sketch
        if sketch is None or ctype not in self.available_relations():
            return False
        refs = list(self.selection)
        value: float | None = None
        if ctype == "length":
            line = sketch.lines[refs[0]]
            value = self.ask_value("長度", math.dist(sketch.points[line.p1].xyz, sketch.points[line.p2].xyz))
        elif ctype == "distance":
            value = self.ask_value("距離", math.dist(sketch.points[refs[0]].xyz, sketch.points[refs[1]].xyz))
        elif ctype.startswith("coord_"):
            value = self.ask_value(CONSTRAINT3_SPECS[ctype].label, sketch.points[refs[0]].xyz["xyz".index(ctype[-1])])
        if CONSTRAINT3_SPECS[ctype].value == "number" and value is None:
            return False
        ok = self._add_constraint(ctype, refs, value)
        self.refresh()
        return ok

    def delete_constraint(self, constraint_id: str) -> None:
        sketch = self.sketch
        if sketch is None or constraint_id not in sketch.constraints:
            return
        self._push_undo()
        sketch.remove(constraint_id)
        self._solve()
        self.refresh()

    def edit_dimension(self, constraint_id: str) -> bool:
        sketch = self.sketch
        if sketch is None or constraint_id not in sketch.constraints:
            return False
        constraint = sketch.constraints[constraint_id]
        if constraint.type not in DIMENSION_TYPES:
            return False
        value = self.ask_value(CONSTRAINT3_SPECS[constraint.type].label, float(constraint.value))
        if value is None:
            return False
        before = sketch.to_dict()
        try:
            sketch.set_constraint_value(constraint_id, value)
        except Sketch3DError as exc:
            self._message(str(exc))
            return False
        result = solve_sketch3d(sketch, apply=True)
        if result.status != "ok":
            self._restore(before)
            self._message("這個數值與其他限制條件衝突，沒有改變")
            self.refresh()
            return False
        self._undo.append(before)
        self.modified = True
        self.result = result
        self.refresh()
        return True

    def set_selected_point(self, x: float, y: float, z: float) -> None:
        sketch = self.sketch
        if sketch is None or len(self.selection) != 1 or self.selection[0] not in sketch.points:
            return
        self._push_undo()
        sketch.set_point(self.selection[0], x, y, z)
        self._solve()
        self.refresh()

    def delete_selected(self) -> None:
        sketch = self.sketch
        if sketch is None or not self.selection:
            return
        self._push_undo()
        for entity in list(self.selection):
            if sketch.kind_of(entity) is None:
                continue
            if sketch.kind_of(entity) in ("line", "arc", "spline"):
                sketch.remove_with_points(entity)
            else:
                sketch.remove(entity)
        self.selection = []
        self._solve()
        self.refresh()

    # -- picking -------------------------------------------------------------------------------------

    def _to_display(self, position: Vec3) -> tuple[float, float]:
        assert self.viewport is not None
        renderer = self.viewport.scene.renderer
        renderer.SetWorldPoint(position[0], position[1], position[2], 1.0)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        return (x, y)

    def pick_entity(self, pixel: tuple[float, float] | None) -> str | None:
        """The point or curve under the display pixel (points win), else ``None``."""
        sketch = self.sketch
        if sketch is None or pixel is None:
            return None
        ratio = self.viewport.input_widget.devicePixelRatioF()
        tolerance = PICK_PX * ratio
        best, best_distance = None, tolerance
        for point in sketch.points.values():
            x, y = self._to_display(point.xyz)
            d = math.hypot(x - pixel[0], y - pixel[1])
            if d < best_distance:
                best, best_distance = point.id, d
        if best is not None:
            return best
        try:
            curves = sketch.curves(include_construction=True)
        except Exception:  # noqa: BLE001
            return None
        for curve in curves:
            screen = [self._to_display(p) for p in curve.polyline]
            for a, b in zip(screen, screen[1:]):
                d = _segment_distance(pixel, a, b)
                if d < best_distance:
                    best, best_distance = curve.id, d
        return best

    def _hit_at(self, pixel: tuple[float, float]) -> _Hit | None:
        """Cursor position for a display pixel: a snap target when one is near, else on the cursor plane."""
        sketch = self.sketch
        assert sketch is not None and self.projector is not None
        ratio = self.viewport.input_widget.devicePixelRatioF()
        tolerance = PICK_PX * ratio
        best: tuple[float, _Hit] | None = None
        for point in sketch.points.values():
            x, y = self._to_display(point.xyz)
            d = math.hypot(x - pixel[0], y - pixel[1])
            if d <= tolerance and (best is None or d < best[0]):
                best = (d, _Hit(point.xyz, "point", point.id))
        if best is None:
            for position in self._model_points:
                x, y = self._to_display(position)
                d = math.hypot(x - pixel[0], y - pixel[1])
                if d <= tolerance and (best is None or d < best[0]):
                    best = (d, _Hit(position, "model"))
        if best is not None:
            return best[1]
        origin, direction = self.projector.ray(pixel[0], pixel[1])
        normal = [0.0, 0.0, 0.0]
        normal[PLANE_NORMALS[self.plane]] = 1.0
        hit = ray_plane_intersection(origin, direction, self._anchor, tuple(normal))  # type: ignore[arg-type]
        if hit is None:
            return None
        return _Hit(hit)

    def _apply_axis_lock(self, hit: _Hit) -> _Hit:
        """While drawing a line, lock the end to the X, Y or Z direction when it is within a few degrees."""
        self._infer_axis = None
        if self.tool != "line" or not self._chain or self.sketch is None:
            return hit
        start = self.sketch.points[self._chain[-1]].xyz
        delta = [hit.position[i] - start[i] for i in range(3)]
        length = math.sqrt(sum(c * c for c in delta))
        if length < 1e-6:
            return hit
        for axis in range(3):
            side = math.sqrt(sum(delta[i] ** 2 for i in range(3) if i != axis))
            if side / length < math.sin(math.radians(AXIS_LOCK_DEG)):
                locked = list(start)
                locked[axis] = hit.position[axis]
                if hit.snap is not None:
                    # a snapped end that is nearly aligned is not moved; the relation is added (the solver settles it)
                    self._infer_axis = axis
                    return hit
                self._infer_axis = axis
                return _Hit(tuple(locked), None)  # type: ignore[arg-type]
        return hit

    # -- mouse ---------------------------------------------------------------------------------------

    def _pixel(self, event) -> tuple[float, float]:  # type: ignore[no-untyped-def]
        widget = self.viewport.input_widget
        ratio = widget.devicePixelRatioF()
        position = event.position()
        return (position.x() * ratio, (widget.height() - position.y() - 1) * ratio)

    def eventFilter(self, obj, event):  # type: ignore[no-untyped-def]
        if self.sketch is None or obj is not self.viewport.input_widget:
            return False
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            self._on_move(self._pixel(event))
            return False
        if not hasattr(event, "button"):
            return False
        if event.button() == Qt.MouseButton.RightButton:
            if kind == QEvent.Type.MouseButtonRelease:
                self.on_right_click()
            return kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick)
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self.viewport.input_widget.setFocus()
            ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self.press(self._pixel(event), ctrl=ctrl, double=kind == QEvent.Type.MouseButtonDblClick)
            return True
        if kind == QEvent.Type.MouseButtonRelease:
            self.release(self._pixel(event))
            return True
        return False

    def _on_move(self, pixel: tuple[float, float]) -> None:
        self._last_pixel = pixel
        if self._left_down and self._drag is not None:
            self._drag_to(pixel)
            return
        hit = self._hit_at(pixel)
        if hit is not None:
            hit = self._apply_axis_lock(hit)
        self._cursor_hit = hit
        self._cursor = hit.position if hit is not None else self._cursor
        self.hover = self.pick_entity(pixel) if self.tool in ("select", "dimension") else None
        self.refresh()

    def press(self, pixel: tuple[float, float], *, ctrl: bool = False, double: bool = False) -> None:
        """Left button down at a display pixel (also what the tests call)."""
        if self.sketch is None:
            return
        self._last_pixel = pixel
        hit = self._hit_at(pixel)
        if hit is not None:
            hit = self._apply_axis_lock(hit)
        self._cursor_hit = hit
        if hit is None and self.tool not in ("select", "dimension"):
            return
        self._left_down = True
        if self.tool == "select" and not double:
            entity = self.pick_entity(pixel)
            if entity in (self.sketch.points if entity else ()) and not ctrl:
                self._drag = (entity, self.sketch.to_dict())  # type: ignore[assignment]
        if hit is not None:
            self._cursor = hit.position
        self._click(hit or _Hit((0.0, 0.0, 0.0)), ctrl=ctrl, double=double)
        if hit is not None and self.tool in ("line", "arc", "spline", "point"):
            self._anchor = self.sketch.points[self._chain[-1]].xyz if self._chain else hit.position
        if double:
            self._left_down = False
            self._drag = None
        self.refresh()

    def release(self, pixel: tuple[float, float]) -> None:
        self._left_down = False
        if self._drag is not None and self.sketch is not None:
            _, before = self._drag
            self._drag = None
            if self.sketch.to_dict() != before:
                self._undo.append(before)
                del self._undo[:-UNDO_LIMIT]
                self._redo.clear()
                self.modified = True
                self._solve()
        self.refresh()

    def _drag_to(self, pixel: tuple[float, float]) -> None:
        sketch = self.sketch
        assert sketch is not None and self._drag is not None and self.projector is not None
        point_id = self._drag[0]
        start = sketch.points[point_id].xyz
        origin, direction = self.projector.ray(pixel[0], pixel[1])
        normal = [0.0, 0.0, 0.0]
        normal[PLANE_NORMALS[self.plane]] = 1.0
        target = ray_plane_intersection(origin, direction, start, tuple(normal))  # type: ignore[arg-type]
        if target is None:
            return
        self._solve(drag={point_id: target})
        self.refresh()

    def on_right_click(self) -> None:
        if self.sketch is None:
            return
        if self._chain:
            self._finish_chain(commit=self.tool == "spline")
        elif self.tool != "select":
            self.set_tool("select")
        self.refresh()

    def display_position(self, position: Vec3) -> tuple[float, float]:
        """Widget-pixel position (top-left origin) of a model point; for synthetic input."""
        x, y = self._to_display(position)
        widget = self.viewport.input_widget
        ratio = widget.devicePixelRatioF()
        return (x / ratio, widget.height() - 1 - y / ratio)

    def _camera_modified(self, *_args) -> None:  # type: ignore[no-untyped-def]
        camera = self.viewport.scene.renderer.GetActiveCamera()
        key = (camera.GetParallelScale(), camera.GetPosition(), camera.GetFocalPoint())
        if key == self._camera_key or self._refreshing:
            return
        self._camera_key = key
        QTimer.singleShot(0, self._redraw_after_camera)

    def _redraw_after_camera(self) -> None:
        if self.sketch is not None:
            self.refresh()

    # -- display -------------------------------------------------------------------------------------

    def _preview(self) -> list[list[Vec3]]:
        sketch = self.sketch
        if sketch is None or self._cursor is None or not self._chain:
            return []
        points = [sketch.points[i].xyz for i in self._chain]
        if self.tool == "arc" and len(points) == 2:
            from shincad.sketch3d.geometry import arc_polyline

            return [arc_polyline(points[0], self._cursor, points[1])]
        if self.tool == "spline" and len(points) >= 1:
            from shincad.sketch3d.geometry import _spline_polyline

            try:
                return [_spline_polyline([*points, self._cursor], False)] if len(points) >= 1 else []
            except Exception:  # noqa: BLE001
                return [[*points, self._cursor]]
        return [[points[-1], self._cursor]]

    def refresh(self) -> None:
        """Redraw the sketch and update the panel and the status line."""
        sketch = self.sketch
        if sketch is None or self.renderer is None or self._refreshing:
            return
        self._refreshing = True
        try:
            result = self.result
            conflicts = set(result.conflicting) if result is not None and result.status != "ok" else set()
            anchor = self._cursor if self._cursor is not None else self._anchor
            unit = pixel_size(self.viewport.scene.renderer, anchor)
            snap = self._cursor_hit.position if self._cursor_hit is not None and self._cursor_hit.snap else None
            self.renderer.update(
                sketch,
                selection=set(self.selection),
                hover=self.hover,
                preview=self._preview(),
                cursor=self._cursor if self._cursor is not None else (self._anchor if not sketch.is_empty() else None),
                plane=self.plane,
                unit=unit,
                conflicts=conflicts,
                fully_defined=bool(result is not None and result.fully_defined),
                snap=snap,
            )
            self._update_panel(sketch, result)
            if self._cursor is not None:
                x, y, z = self._cursor
                self.coord_label.setText(f"X {x:.2f}  Y {y:.2f}  Z {z:.2f}  ｜ 平面 {self.plane_name}")
            self.viewport.scene.refresh_clipping_range()  # the sketch is not part of the model bounds
            self.viewport.render()
        finally:
            self._refreshing = False

    def _update_panel(self, sketch: Sketch3D, result: Solve3Result | None) -> None:
        panel = self.panel
        if sketch.is_empty():
            panel.set_status("尚無圖元", "empty")
        elif result is None:
            panel.set_status("", "empty")
        elif result.status == "inconsistent":
            panel.set_status("限制條件有衝突（衝突的項目以紅色標示）", "bad")
        elif result.fully_defined:
            panel.set_status("完全定義", "ok")
        else:
            panel.set_status(f"未完全定義（還有 {result.dof} 個自由度）", "under")
        panel.enable_relations(self.available_relations())
        rows = [(c.id, describe_constraint(sketch, c.id)) for c in sketch.constraints.values()]
        panel.set_constraints(rows, set(result.conflicting) if result is not None else set())
        point = sketch.points.get(self.selection[0]) if len(self.selection) == 1 else None
        panel.set_point_coordinates(point.xyz if point is not None else None)

    # -- dialogs ---------------------------------------------------------------------------------------

    def _ask_value_dialog(self, label: str, current: float) -> float | None:
        value, ok = QInputDialog.getDouble(self.window, label, f"{label} (mm)：", current, -1e7, 1e7, 3)
        return value if ok else None

    def _confirm_discard_dialog(self) -> bool:
        answer = QMessageBox.question(
            self.window, "取消 3D 草圖", "3D 草圖已修改，確定要放棄變更嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    # -- leaving ---------------------------------------------------------------------------------------

    def confirm(self) -> bool:
        """確認: store the sketch with one command and select it in the tree."""
        sketch = self.sketch
        part_id = self.controller.part_id
        if sketch is None or part_id is None:
            return False
        self._finish_chain(commit=self.tool == "spline")
        if self.feature_id is None:
            if sketch.is_empty():
                self._end()
                self._message("3D 草圖是空的，已取消")
                return True
            result = self.controller.execute_checked(
                "feature_add", {"part_id": part_id, "type": "sketch3d", "params": {"sketch": sketch.to_dict()}}
            )
        else:
            if sketch.to_dict() == self._original:
                self._end()
                self._message("3D 草圖沒有變更")
                return True
            result = self.controller.execute_checked(
                "feature_edit", {"part_id": part_id, "feature_id": self.feature_id, "params": {"sketch": sketch.to_dict()}}
            )
        if not result.ok:
            self._message(f"無法儲存 3D 草圖：{result.message}")
            return False
        feature_id = result.data.get("feature_id", self.feature_id)
        note = "" if self.result is None or self.result.status in ("ok", "empty") else "（注意：限制條件有衝突）"
        self._end()
        self.window.feature_tree.select_feature(feature_id)  # type: ignore[attr-defined]
        self._message(f"3D 草圖已儲存{note}")
        return True

    def cancel_clicked(self) -> None:
        self.cancel()

    def cancel(self, ask: bool = True) -> bool:
        if self.sketch is None:
            return False
        if ask and self.modified and not self.confirm_discard():
            return False
        self._end()
        self._message("已取消 3D 草圖")
        return True

    def request_close(self) -> bool:
        if self.sketch is None:
            return True
        if self.modified and not self.confirm_discard():
            return False
        self._end()
        return True

    def shutdown(self) -> None:
        if self.sketch is not None:
            self._end()


def _segment_distance(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 < 1e-12:
        return math.hypot(p[0] - ax, p[1] - ay)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / length2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


_ = (AXIS_TYPES, RELATION_ORDER)
