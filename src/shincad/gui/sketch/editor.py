"""Sketch editing mode of the main window.

``SketchEditor`` owns one editing session at a time: it turns the camera normal
to the sketch plane, routes mouse and keyboard input to the active tool, keeps
the display up to date and, on 確認, stores the result with one document command.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QDockWidget,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QToolBar,
)

from shincad.gui.sketch import dimensioning
from shincad.gui.sketch.picking import PlaneProjector
from shincad.gui.sketch.render import SketchRenderer
from shincad.gui.sketch.panel import SketchPanel
from shincad.gui.sketch.tools import Pointer, Tool, edit_dimension, make_tool
from shincad.gui.sketch.workspace import SketchWorkspace
from shincad.kernel import references as refs
from shincad.sketch.errors import SketchError
from shincad.sketch.features import effective_sketch_data
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

#: Pixels within which the pointer snaps to / hits an entity.
PICK_TOLERANCE_PX = 8.0
#: Visible height of the view when the sketch is empty (mm); the view is 100 mm tall.
DEFAULT_VIEW_HALF_HEIGHT = 50.0
#: Share of the view the sketch fills when it is fitted.
FIT_FILL = 0.7
CAMERA_DISTANCE = 500.0

PLANE_LABELS = {"top": "上視基準面", "front": "前視基準面", "right": "右視基準面"}
TOOL_ICON_TEXT = {
    "select": "選取",
    "line": "直線",
    "rectangle": "矩形",
    "center_rectangle": "中心矩形",
    "circle": "圓",
    "arc": "圓弧",
    "dimension": "智慧尺寸",
}


def ask_plane(parent) -> str | None:  # type: ignore[no-untyped-def]
    """Small dialog listing the three datum planes."""
    names = list(PLANE_LABELS)
    choice, ok = QInputDialog.getItem(
        parent, "選擇草圖平面", "要在哪個基準面上畫草圖？", [PLANE_LABELS[n] for n in names], 0, False
    )
    if not ok:
        return None
    for name, label in PLANE_LABELS.items():
        if label == choice:
            return name
    return None


class SketchEditor(QObject):
    """Controller of the interactive sketch mode."""

    #: True when a sketch session starts, False when it ends (accepted or not).
    mode_changed = Signal(bool)

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.controller = window.controller  # type: ignore[attr-defined]
        self.viewport = window.viewport  # type: ignore[attr-defined]
        self.ws: SketchWorkspace | None = None
        self.tool: Tool | None = None
        self.feature_id: str | None = None
        #: Reference of the face or reference plane the sketch lives on (None: a datum plane).
        self.face_ref: dict | None = None
        self.renderer: SketchRenderer | None = None
        self.projector: PlaneProjector | None = None
        self.last_pos: tuple[float, float] | None = None
        # Replaceable hooks (tests substitute them for the modal dialogs).
        self.ask_plane = lambda: ask_plane(self.window)
        self.ask_value = self._ask_value_dialog
        self.confirm_discard = self._confirm_discard_dialog
        self._saved_camera: dict | None = None
        self._saved_planes_visible = True
        self._saved_reference_visible = True
        self._left_down = False
        self._ignore_release = False
        self._camera_key: tuple | None = None
        self._camera_observer: int | None = None
        self._refreshing = False
        self._panel_key: tuple | None = None
        self._build_ui()
        self._set_ui_active(False)

    # -- UI ---------------------------------------------------------------------------------

    def _action(self, text: str, slot, shortcuts: list[str] | None = None, checkable: bool = False) -> QAction:  # type: ignore[no-untyped-def]
        action = QAction(text, self.window)
        action.setCheckable(checkable)
        if shortcuts:
            action.setShortcuts([QKeySequence(s) for s in shortcuts])
        action.triggered.connect(slot)
        return action

    def _build_ui(self) -> None:
        window = self.window
        self.toolbar = QToolBar("草圖工具", window)
        self.toolbar.setObjectName("草圖工具")
        self.tool_actions: dict[str, QAction] = {}
        group = QActionGroup(self.toolbar)
        group.setExclusive(True)
        for name, text in TOOL_ICON_TEXT.items():
            action = self._action(text, lambda checked=False, n=name: self.set_tool(n), checkable=True)
            group.addAction(action)
            self.toolbar.addAction(action)
            self.tool_actions[name] = action
            if name == "select":
                self.toolbar.addSeparator()
        self.toolbar.addSeparator()
        self.construction_action = self._action("建構線", self.toggle_construction)
        self.delete_action = self._action("刪除", self.delete_selected, ["Delete"])
        self.undo_action = self._action("復原", self.undo, ["Ctrl+Z"])
        self.redo_action = self._action("重做", self.redo, ["Ctrl+Y", "Ctrl+Shift+Z"])
        for action in (self.construction_action, self.delete_action, self.undo_action, self.redo_action):
            self.toolbar.addAction(action)
        self.toolbar.addSeparator()
        self.confirm_action = self._action("確認", self.confirm, ["Ctrl+Return", "Ctrl+Enter"])
        self.cancel_action = self._action("取消", self.cancel_clicked)
        self.escape_action = self._action("取消工具", self.on_escape, ["Esc"])
        self.toolbar.addAction(self.confirm_action)
        self.toolbar.addAction(self.cancel_action)
        window.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)
        window.addAction(self.escape_action)
        for action in (self.delete_action, self.undo_action, self.redo_action, self.confirm_action):
            window.addAction(action)

        self.panel = SketchPanel()
        self.panel.constraint_chosen.connect(self._add_constraint)
        self.dock = QDockWidget("草圖", window)
        self.dock.setObjectName("草圖")
        self.dock.setWidget(self.panel)
        window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.dock)

        status = window.statusBar()
        self.coord_label = QLabel("")
        self.dof_label = QLabel("")
        status.addPermanentWidget(self.dof_label)
        status.addPermanentWidget(self.coord_label)

    def _set_ui_active(self, active: bool) -> None:
        self.toolbar.setVisible(active)
        self.dock.setVisible(active)
        self.coord_label.setVisible(active)
        self.dof_label.setVisible(active)
        for action in (self.escape_action, self.delete_action, self.undo_action, self.redo_action, self.confirm_action):
            action.setEnabled(active)

    # -- state -------------------------------------------------------------------------------

    @property
    def active(self) -> bool:
        return self.ws is not None

    @property
    def plane_name(self) -> str | None:
        if self.ws is None:
            return None
        return self.ws.sketch.plane.to_dict().get("name")

    # -- entering and leaving ----------------------------------------------------------------

    def insert_sketch(self) -> bool:
        """插入 → 草圖: on the selected planar face, reference plane or datum plane, else ask."""
        if self.active:
            return False
        if self.controller.part is None:
            self._message("文件中沒有零件，無法建立草圖")
            return False
        selection = self.window.selection  # type: ignore[attr-defined]
        face = selection.first("face")
        if face is not None:
            return self.begin_on_face(face.index)
        ref_plane = selection.first("ref_plane")
        if ref_plane is not None:
            return self.begin_on_reference_plane(ref_plane.key)
        datum = selection.first("datum_plane")
        plane = datum.key if datum is not None else self.window.feature_tree.selected_plane()  # type: ignore[attr-defined]
        if plane is None:
            plane = self.ask_plane()
        if plane is None:
            return False
        return self.begin_new(plane)

    def begin_new(self, plane_name: str) -> bool:
        if self.active:
            return False
        if self.controller.part is None:
            self._message("文件中沒有零件，無法建立草圖")
            return False
        try:
            sketch = Sketch(SketchPlane.named(plane_name))
        except SketchError as exc:
            self._message(str(exc))
            return False
        self.face_ref = None
        return self._begin(sketch, None)

    def begin_on_face(self, face_index: int) -> bool:
        """Sketch on planar face ``face_index`` of the displayed shape (plane follows the face)."""
        part = self.controller.part
        if self.active or part is None or part.shape is None:
            return False
        try:
            frame = refs.face_plane_frame(part.shape, face_index)
            face_ref = {"kind": "face", "selector": refs.face_reference(part.shape, face_index)}
        except refs.StaleReferenceError as exc:
            self._message(f"{exc}，無法在其上建立草圖")
            return False
        return self._begin_on_frame(frame, face_ref)

    def begin_on_reference_plane(self, feature_id: str) -> bool:
        """Sketch on the reference plane feature ``feature_id``."""
        part = self.controller.part
        data = part.resolved.get(feature_id) if part is not None else None
        if self.active or data is None or data.get("kind") != "plane":
            self._message("這個基準面目前無法使用（建構失敗或已被抑制）")
            return False
        frame = refs.PlaneFrame(tuple(data["origin"]), tuple(data["x_dir"]), tuple(data["y_dir"]))  # type: ignore[arg-type]
        return self._begin_on_frame(frame, {"kind": "plane_feature", "feature": feature_id})

    def _begin_on_frame(self, frame: "refs.PlaneFrame", face_ref: dict) -> bool:
        try:
            sketch = Sketch(SketchPlane(frame.origin, frame.x_dir, frame.y_dir))
        except SketchError as exc:
            self._message(str(exc))
            return False
        self.face_ref = face_ref
        return self._begin(sketch, None)

    def begin_edit(self, feature_id: str) -> bool:
        part = self.controller.part
        if self.active or part is None:
            return False
        try:
            feature = part.find(feature_id)
        except KeyError:
            return False
        if feature.type != "sketch":
            return False
        try:
            data = effective_sketch_data(feature.params, part.resolved.get(feature_id))
            sketch = Sketch.from_dict(data)
        except Exception as exc:  # noqa: BLE001  (corrupt stored data must not crash the UI)
            self._message(f"無法開啟草圖：{exc}")
            return False
        self.face_ref = feature.params.get("face_ref")
        return self._begin(sketch, feature_id)

    def _begin(self, sketch: Sketch, feature_id: str | None) -> bool:
        scene = self.viewport.scene
        self.feature_id = feature_id
        self._panel_key = None
        self.ws = SketchWorkspace(sketch)
        plane = sketch.plane
        self.projector = PlaneProjector(scene.renderer, plane)
        self.renderer = SketchRenderer(scene.renderer, plane)
        self._saved_camera = self._read_camera()
        self._saved_planes_visible = self.viewport.is_datum_visible("planes")
        self._saved_reference_visible = self.viewport.is_datum_visible("reference")
        self.viewport.set_datum_visible("planes", False)
        self.viewport.set_datum_visible("reference", False)
        scene.set_dimmed(True)
        self.window.viewport_sync.set_hidden_sketch(feature_id)  # type: ignore[attr-defined]
        self._enter_plane_view(sketch)
        self.tool = None
        self.set_tool("select")
        self._left_down = False
        self._ignore_release = False
        self.viewport.input_widget.installEventFilter(self)
        self.viewport.input_widget.setMouseTracking(True)
        self._camera_key = None
        self._camera_observer = scene.renderer.GetActiveCamera().AddObserver("ModifiedEvent", self._camera_modified)
        self._set_ui_active(True)
        self.mode_changed.emit(True)
        self.window.statusBar().showMessage(  # type: ignore[attr-defined]
            f"草圖：{'模型面／基準面' if self.face_ref else PLANE_LABELS.get(self.plane_name or '', '自訂平面')}",
            5000,
        )
        self.refresh()
        return True

    def _end(self, frame_sketch: Sketch | None = None) -> None:
        """Leave the mode; ``frame_sketch`` is framed in 3D when there is no solid to frame."""
        scene = self.viewport.scene
        self.viewport.input_widget.removeEventFilter(self)
        if self._camera_observer is not None:
            scene.renderer.GetActiveCamera().RemoveObserver(self._camera_observer)
            self._camera_observer = None
        if self.renderer is not None:
            self.renderer.remove()
        self.renderer = None
        self.projector = None
        self.ws = None
        self.tool = None
        self.feature_id = None
        self.face_ref = None
        self._left_down = False
        scene.set_dimmed(False)
        self.viewport.set_datum_visible("planes", self._saved_planes_visible)
        self.viewport.set_datum_visible("reference", self._saved_reference_visible)
        self._restore_camera()
        if frame_sketch is not None and scene.model_bounds() is None:
            self._frame_sketch_in_3d(frame_sketch)
        self.window.viewport_sync.set_hidden_sketch(None)  # type: ignore[attr-defined]
        self._set_ui_active(False)
        self.coord_label.setText("")
        self.dof_label.setText("")
        self.mode_changed.emit(False)
        self.viewport.render()

    # -- camera --------------------------------------------------------------------------------

    def _read_camera(self) -> dict:
        camera = self.viewport.scene.renderer.GetActiveCamera()
        return {
            "position": camera.GetPosition(),
            "focal": camera.GetFocalPoint(),
            "up": camera.GetViewUp(),
            "parallel": bool(camera.GetParallelProjection()),
            "scale": camera.GetParallelScale(),
            "manipulated": self.viewport.camera_held,
        }

    def _restore_camera(self) -> None:
        saved = self._saved_camera
        if saved is None:
            return
        camera = self.viewport.scene.renderer.GetActiveCamera()
        camera.SetPosition(*saved["position"])
        camera.SetFocalPoint(*saved["focal"])
        camera.SetViewUp(*saved["up"])
        camera.SetParallelProjection(saved["parallel"])
        camera.SetParallelScale(saved["scale"])
        self.viewport.camera_held = saved["manipulated"]
        self.viewport.scene.refresh_clipping_range()
        self._saved_camera = None

    def _frame_sketch_in_3d(self, sketch: Sketch) -> None:
        box = sketch.bounding_box()
        if box is None:
            return
        xmin, ymin, xmax, ymax = box
        corners = [sketch.plane.to_3d(x, y) for x in (xmin, xmax) for y in (ymin, ymax)]
        bounds = (
            min(c[0] for c in corners), max(c[0] for c in corners),
            min(c[1] for c in corners), max(c[1] for c in corners),
            min(c[2] for c in corners), max(c[2] for c in corners),
        )
        self.viewport.frame_bounds(bounds)

    def fit_view(self) -> None:
        """適合視窗 while sketching: fit the sketch in the plane view."""
        if self.ws is not None:
            self._enter_plane_view(self.ws.sketch)
            self.refresh()

    def _enter_plane_view(self, sketch: Sketch) -> None:
        """Camera normal to the plane, parallel projection, fitted to the sketch."""
        plane = sketch.plane
        box = sketch.bounding_box()
        camera = self.viewport.scene.renderer.GetActiveCamera()
        window = self.viewport.scene.renderer.GetRenderWindow()
        width, height = window.GetSize() if window is not None else (0, 0)
        aspect = width / height if width > 0 and height > 0 else 4.0 / 3.0
        scale = DEFAULT_VIEW_HALF_HEIGHT
        center = (0.0, 0.0)
        if box is not None:
            xmin, ymin, xmax, ymax = box
            center = ((xmin + xmax) / 2.0, (ymin + ymax) / 2.0)
            needed = max((ymax - ymin) / 2.0, (xmax - xmin) / 2.0 / aspect) / FIT_FILL
            scale = max(needed, 5.0)
        focal = plane.to_3d(*center)
        normal = plane.normal
        camera.ParallelProjectionOn()
        camera.SetFocalPoint(*focal)
        camera.SetPosition(*(focal[i] + normal[i] * CAMERA_DISTANCE for i in range(3)))
        camera.SetViewUp(*plane.y_dir)
        camera.SetParallelScale(scale)
        self.viewport.camera_held = True
        self.viewport.scene.refresh_clipping_range()

    # -- tools ---------------------------------------------------------------------------------

    def set_tool(self, name: str) -> None:
        if self.ws is None:
            return
        if self.tool is not None:
            self.tool.cancel()
        self.ws.hover = None
        self.tool = make_tool(name, self.ws, lambda spec, existing: self.ask_value(spec, existing))
        if not self.tool_actions[name].isChecked():
            self.tool_actions[name].setChecked(True)
        self.refresh()

    @property
    def tool_name(self) -> str | None:
        return self.tool.name if self.tool is not None else None

    def on_escape(self) -> None:
        if self.ws is None or self.tool is None:
            return
        if self.tool.cancel():
            self.refresh()
        elif self.tool.name != "select":
            self.set_tool("select")
        else:
            self.cancel()

    # -- mouse -----------------------------------------------------------------------------------

    def eventFilter(self, obj, event):  # type: ignore[no-untyped-def]
        if self.ws is None or self.tool is None or obj is not self.viewport.input_widget:
            return False
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            pointer = self._pointer(event)
            if pointer is not None:
                self.last_pos = pointer.pos
                if self._left_down:
                    self.tool.drag(pointer)
                else:
                    self.tool.move(pointer)
                self.refresh()
            return False
        if not hasattr(event, "button") or event.button() != Qt.MouseButton.LeftButton:
            return False
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            pointer = self._pointer(event)
            if pointer is None:
                return True
            if kind == QEvent.Type.MouseButtonDblClick:
                self._ignore_release = True
                self._left_down = False
                self.tool.double_click(pointer)
            else:
                self._left_down = True
                self.tool.press(pointer)
            self._after_tool_event()
            return True
        if kind == QEvent.Type.MouseButtonRelease:
            self._left_down = False
            if self._ignore_release:
                self._ignore_release = False
                return True
            pointer = self._pointer(event)
            if pointer is not None:
                self.tool.release(pointer)
                self._after_tool_event()
            return True
        return False

    def _pointer(self, event) -> Pointer | None:  # type: ignore[no-untyped-def]
        widget = self.viewport.input_widget
        if self.projector is None:
            return None
        ratio = widget.devicePixelRatioF()
        position = event.position()
        x = position.x() * ratio
        y = (widget.height() - position.y() - 1) * ratio
        plane_pos = self.projector.to_plane(x, y)
        if plane_pos is None:
            return None
        mm = self.projector.mm_per_pixel()
        modifiers = event.modifiers()
        return Pointer(
            plane_pos,
            PICK_TOLERANCE_PX * mm,
            mm,
            ctrl=bool(modifiers & Qt.KeyboardModifier.ControlModifier),
            shift=bool(modifiers & Qt.KeyboardModifier.ShiftModifier),
        )

    def _after_tool_event(self) -> None:
        if self.tool is not None and self.tool.message:
            self._message(self.tool.message)
            self.tool.message = ""
        self.refresh()

    def display_position(self, u: float, v: float) -> tuple[float, float] | None:
        """Widget-pixel position (top-left origin) of a sketch point; for synthetic input."""
        if self.projector is None:
            return None
        x, y = self.projector.to_display(u, v)
        widget = self.viewport.input_widget
        ratio = widget.devicePixelRatioF()
        return (x / ratio, widget.height() - 1 - y / ratio)

    # -- camera changes ----------------------------------------------------------------------------

    def _camera_modified(self, *_args) -> None:  # type: ignore[no-untyped-def]
        camera = self.viewport.scene.renderer.GetActiveCamera()
        key = (camera.GetParallelScale(), camera.GetPosition(), camera.GetFocalPoint())
        if key == self._camera_key or self._refreshing:
            return
        self._camera_key = key
        # Labels are offset by a pixel distance, so zooming needs a redraw.
        QTimer.singleShot(0, self._redraw_after_camera)

    def _redraw_after_camera(self) -> None:
        if self.ws is not None:
            self.refresh()

    # -- display -----------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Redraw the sketch and update the status widgets."""
        ws = self.ws
        if ws is None or self.renderer is None or self.projector is None or self._refreshing:
            return
        self._refreshing = True
        try:
            mm = self.projector.mm_per_pixel()
            self.renderer.update(ws, self.tool, mm)
            self.dof_label.setText(ws.status_text())
            self.dof_label.setStyleSheet("" if ws.solve_ok else "color: #c0392b;")
            self.panel.set_status(ws.status_text(), problem=not ws.solve_ok)
            if self.last_pos is not None:
                self.coord_label.setText(f"X {self.last_pos[0]:.2f}  Y {self.last_pos[1]:.2f} mm")
            entities = [i for i in ws.selection if i in ws.sketch.entities]
            # Computing the applicable constraints probes the engine; redo it only when
            # the selection or the set of entities/constraints changed.
            key = (tuple(entities), tuple(ws.sketch.entities), tuple(c.id for c in ws.sketch.constraints))
            if key != self._panel_key:
                self._panel_key = key
                self.panel.set_constraints(ws.applicable_constraints(entities), len(entities))
            self.undo_action.setEnabled(ws.can_undo)
            self.redo_action.setEnabled(ws.can_redo)
            self.viewport.render()
        finally:
            self._refreshing = False

    def _message(self, text: str) -> None:
        self.window.statusBar().showMessage(text, 6000)  # type: ignore[attr-defined]

    # -- editing commands --------------------------------------------------------------------------

    def undo(self) -> None:
        if self.ws is not None and self.ws.undo():
            if self.tool is not None:
                self.tool.cancel()
            self.refresh()

    def redo(self) -> None:
        if self.ws is not None and self.ws.redo():
            if self.tool is not None:
                self.tool.cancel()
            self.refresh()

    def delete_selected(self) -> None:
        if self.ws is None:
            return
        try:
            self.ws.delete_selected()
        except SketchError as exc:
            self._message(str(exc))
        self.refresh()

    def toggle_construction(self) -> None:
        if self.ws is None:
            return
        ids = [i for i in self.ws.selection if i in self.ws.sketch.entities]
        if not ids:
            self._message("請先選取要切換建構線的圖元")
            return
        flag = not all(getattr(self.ws.sketch.get(i), "construction", False) for i in ids)
        self.ws.set_construction(flag)
        self.refresh()

    def _add_constraint(self, name: str, refs) -> None:  # type: ignore[no-untyped-def]
        if self.ws is None:
            return
        try:
            self.ws.add_constraint(name, tuple(refs))
        except SketchError as exc:
            self._message(str(exc))
        self.refresh()

    def edit_dimension(self, constraint_id: str) -> bool:
        if self.ws is None:
            return False
        changed = edit_dimension(self.ws, constraint_id, self.ask_value)
        self.refresh()
        return changed

    # -- dialogs -----------------------------------------------------------------------------------

    def _ask_value_dialog(self, spec: dimensioning.DimensionSpec, existing: bool) -> float | None:
        is_angle = spec.type == "angle"
        value, ok = QInputDialog.getDouble(
            self.window,
            "修改尺寸" if existing else "智慧尺寸",
            f"{spec.title}（{dimensioning.UNITS[spec.type]}）：",
            spec.value,
            0.001,
            179.999 if is_angle else 100000.0,
            3,
        )
        return value if ok else None

    def _confirm_discard_dialog(self) -> bool:
        answer = QMessageBox.question(
            self.window, "取消草圖", "草圖已修改，確定要放棄變更嗎？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    # -- leaving ------------------------------------------------------------------------------------

    def confirm(self) -> bool:
        """確認: store the sketch with one command and select it in the tree."""
        ws = self.ws
        part_id = self.controller.part_id
        if ws is None or part_id is None:
            return False
        data = ws.sketch.to_dict()
        if self.feature_id is None:
            if not ws.sketch.entities:
                self._end()
                self._message("草圖是空的，已取消")
                return True
            params: dict = {"sketch": data}
            if self.face_ref is not None:
                params["face_ref"] = self.face_ref
            result = self.controller.execute_checked(
                "feature_add", {"part_id": part_id, "type": "sketch", "params": params}
            )
        else:
            part = self.controller.part
            feature = part.find(self.feature_id)  # type: ignore[union-attr]
            stored = effective_sketch_data(feature.params, part.resolved.get(self.feature_id))  # type: ignore[union-attr]
            if stored == data:
                self._end()
                self._message("草圖沒有變更")
                return True
            result = self.controller.execute_checked(
                "feature_edit", {"part_id": part_id, "feature_id": self.feature_id, "params": {"sketch": data}}
            )
        if not result.ok:
            self._message(f"無法儲存草圖：{result.message}")
            return False
        feature_id = result.data.get("feature_id", self.feature_id)
        solve_note = "" if ws.solve_ok else "（注意：限制條件有衝突）"
        self._end(frame_sketch=ws.sketch)
        self.window.feature_tree.select_feature(feature_id)  # type: ignore[attr-defined]
        self._message(f"草圖已儲存{solve_note}")
        return True

    def cancel_clicked(self) -> None:
        self.cancel()

    def cancel(self, ask: bool = True) -> bool:
        """取消: discard the session (asks first when something changed)."""
        if self.ws is None:
            return False
        if ask and self.ws.modified and not self.confirm_discard():
            return False
        self._end()
        self._message("已取消草圖")
        return True

    def request_close(self) -> bool:
        """Called when the window is closing; False keeps it open."""
        if self.ws is None:
            return True
        if self.ws.modified and not self.confirm_discard():
            return False
        self._end()
        return True

    def shutdown(self) -> None:
        """Drop the session without any prompt (window teardown)."""
        if self.ws is not None:
            self._end()


__all__ = ["SketchEditor", "ask_plane", "PLANE_LABELS"]
