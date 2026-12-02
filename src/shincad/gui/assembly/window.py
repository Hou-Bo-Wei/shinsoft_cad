"""Assembly window: FeatureManager of components and mates, graphics area, 結合 PropertyManager,
CommandManager tab 「組合件」 and the 動作研究 panel.

One document per window, as in the part window; 開啟零件 opens the part's own window.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QFileDialog,
    QLabel,
    QMainWindow,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly import poses as P
from shincad.assembly.fileio import FILE_EXTENSION, FileFormatError
from shincad.assembly.interference import check_interference
from shincad.assembly.library import library
from shincad.assembly.problem import component_shapes
from shincad.assembly.routing_parts import BUILTIN_PARTS, ensure_builtin_parts
from shincad.assembly.routing_solve import get_routing_result
from shincad.gui import file_ui
from shincad.gui.actions import make_action
from shincad.gui.assembly import ai_context
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.assembly.display import AssemblyDisplay
from shincad.gui.assembly.mate_panel import MatePanel
from shincad.gui.assembly.motion_panel import MotionPanel
from shincad.gui.assembly.picker import AssemblyPicker
from shincad.gui.assembly.route_panel import RoutePanel
from shincad.gui.assembly.routing_display import RoutingDisplay
from shincad.gui.assembly.tree import KIND_COMPONENT, KIND_MATE, KIND_ROUTE, KIND_WIRE, AssemblyTree
from shincad.gui.assembly.wire_dialogs import WireDialog, WireLibraryDialog
from shincad.gui.chat_panel import ChatPanel
from shincad.gui.command_manager import CommandManager
from shincad.gui.confirmation_corner import ConfirmationCorner
from shincad.gui.pick_scene import View
from shincad.gui.selection import Pick, SelectionModel
from shincad.gui.task_pane import PANEL_WIDTH as TASK_PANE_WIDTH, TaskPane
from shincad.gui.viewport import ViewportWidget

_logger = logging.getLogger("shincad.gui")

LEFT_WIDTH = 320
PART_FILTER = "ShinCAD 零件 (*.shcad)"
ASSEMBLY_FILTER = f"ShinCAD 組合件 (*{FILE_EXTENSION})"


def _pick_part_path(parent: QWidget) -> str:
    """The 插入零組件 file dialog (module level so tests can replace it)."""
    path, _ = QFileDialog.getOpenFileName(parent, "插入零組件", "", PART_FILTER)
    return path


def _pick_assembly_open(parent: QWidget) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "開啟組合件", "", file_ui.OPEN_FILTER)
    return path


def _pick_assembly_save(parent: QWidget, suggested: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, "另存組合件", suggested, ASSEMBLY_FILTER)
    return path


class AssemblyWindow(QMainWindow):
    """Top-level window of one assembly document."""

    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self._settings = settings
        self.resize(1280, 800)
        self.controller = AssemblyController(self)
        self.selection = SelectionModel(self)
        self.last_interferences: list = []
        self._placing: str | None = None
        self._fit_next = True
        self._stale_check_enabled = True

        self.viewport = ViewportWidget(self)
        self.display = AssemblyDisplay(self.viewport)
        self.routing_display = RoutingDisplay(self.viewport)
        self._via_drag: dict | None = None
        self.picker = AssemblyPicker(self.viewport, self.selection)
        self.picker.assembly_source = lambda: self.controller.assembly
        self.picker.on_drag_poses = self.display.set_poses
        self.picker.on_drag_finished = self._drag_finished
        self.picker.on_drag_error = lambda text: self.statusBar().showMessage(text, 6000)
        self.tree = AssemblyTree(self.controller)
        self.mate_panel = MatePanel(self.controller, self.selection)
        self.route_panel = RoutePanel(self.controller)
        self.wire_dialog: WireDialog | None = None
        self.motion_panel = MotionPanel(self.controller, self.display)
        self.motion_panel.hide()
        self.command_manager = CommandManager(settings)
        self.confirmation_corner = ConfirmationCorner(self.viewport)
        self.chat_panel = ChatPanel(
            self.controller, self.selection, assembly=True,
            context_provider=lambda: ai_context.selection_text(self.controller, self.selection),
        )
        self.chat_panel.can_start = self._ai_blocker
        self.task_pane = TaskPane()
        self.task_pane.add_tab("AI 助手", self.chat_panel)

        self._build_layout()
        self._build_actions()
        self._build_menus()
        self._build_command_manager()
        self._connect()
        self.refresh()

    # -- layout --------------------------------------------------------------------------------

    def _build_layout(self) -> None:
        self.left_stack = QStackedWidget()
        self.left_stack.addWidget(self.tree)
        self.left_stack.addWidget(self.mate_panel)
        self.left_stack.addWidget(self.route_panel)
        self.left_stack.setMinimumWidth(280)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.left_stack)
        self.splitter.addWidget(self.viewport)
        self.splitter.addWidget(self.task_pane)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([LEFT_WIDTH, 1280 - LEFT_WIDTH - self.task_pane.collapsed_width(), self.task_pane.collapsed_width()])
        central = QWidget()
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.command_manager)
        column.addWidget(self.splitter, 1)
        column.addWidget(self.motion_panel)
        self.setCentralWidget(central)
        self.editing_label = QLabel("")
        self.dof_label = QLabel("")
        self.statusBar().addPermanentWidget(self.dof_label)
        self.statusBar().addPermanentWidget(self.editing_label)
        self.statusBar().addPermanentWidget(QLabel("MMGS"))

    def _build_actions(self) -> None:
        def action(text: str, icon_name: str, tip: str, slot, shortcuts=None, checkable=False) -> QAction:  # type: ignore[no-untyped-def]
            return make_action(self, text, icon_name, tip, slot, shortcuts, checkable=checkable)

        self.new_action = action("新建", "new", "建立新的零件或組合件", self.new_document, ["Ctrl+N"])
        self.open_action = action("開啟…", "open", "開啟零件或組合件", self.open_any, ["Ctrl+O"])
        self.save_action = action("儲存", "save", "儲存組合件", self.save, ["Ctrl+S"])
        self.save_as_action = action("另存新檔…", "save_as", "以新的檔名儲存組合件", self.save_as, ["Ctrl+Shift+S"])
        self.undo_action = action("復原", "undo", "復原上一個動作", self.controller.undo, ["Ctrl+Z"])
        self.redo_action = action("重做", "redo", "重做被復原的動作", self.controller.redo, ["Ctrl+Y", "Ctrl+Shift+Z"])
        self.rebuild_action = action("重新計算", "rebuild", "重新讀取零件檔並重新求解所有結合", self.rebuild, ["Ctrl+B"])
        self.delete_action = action("刪除", "delete", "刪除選取的零組件或結合", self.delete_selected, ["Delete"])
        self.insert_action = action("插入零組件", "insert_component", "從檔案插入零件；第一個零組件固定在原點", self.insert_component)
        self.mate_action = action("結合", "mate", "在選取的兩個實體之間加入結合", self.begin_mate)
        self.move_action = action("移動零組件", "move_component", "在圖形區拖曳浮動的零組件；結合允許的自由度內才會動", self.use_move_tool, checkable=True)
        self.rotate_action = action("旋轉零組件", "rotate_component", "在圖形區拖曳以旋轉浮動的零組件", self.use_rotate_tool, checkable=True)
        self.move_action.setChecked(True)
        self.interference_action = action("干涉檢查", "interference", "找出體積互相重疊的零組件", self.check_interference)
        self.motor_action = action("旋轉馬達", "motor", "為選取的圓柱面或圓形邊所屬的零組件加旋轉馬達", self.add_motor)
        self.motion_action = action("動作研究", "motion", "顯示或隱藏動作研究面板（播放馬達或結合的動畫）", self.toggle_motion, checkable=True)
        self.fit_action = action("縮放至適當大小", "fit_all", "把整個組合件放進視窗", self.viewport.fit_all, ["F"])
        self.exit_action = action("離開", "exit", "關閉這個組合件視窗", self.close)
        self.route_action = action("開始佈線", "sweep_boss", "依序點選連接點與線夾的佈線點，建立 3D 佈線路徑", self.begin_route)
        self.auto_route_action = action(
            "自動佈線", "sweep_boss", "點選兩個連接點，自動以水平／垂直線段連接並圓角（可經過線夾）", self.begin_auto_route
        )
        self.wires_action = action("電線指派", "distance", "指派電線（從腳位到腳位）、匯入／匯出從／至清單與電線清單", self.edit_wires)
        self.wire_library_action = action("電線庫", "point", "編輯電線與電纜的規格（外徑、顏色、最小彎折半徑）", self.edit_wire_library)
        self.wire_list_action = action("匯出電線清單", "save_as", "把電線（含 3D 長度）匯出成 CSV", lambda: self.wire_dialog_for().export_wire_list())
        self.flatten_action = action("匯出攤平佈線", "save_as", "把線束攤平成 2D 並匯出 DXF", lambda: self.wire_dialog_for().export_flatten())
        self.drawing_action = action("從組合件建立工程圖…", "drawing", "以這個組合件建立工程圖（標準三視圖、材料明細表、零件號球）", self.make_drawing)
        self.task_pane_action = action("任務窗格", "task_pane", "顯示或收合右側的任務窗格（AI 助手）", self.toggle_task_pane)

    def _build_menus(self) -> None:
        menus = self.menuBar()
        file_menu = menus.addMenu("檔案")
        for item in (self.new_action, self.open_action, self.save_action, self.save_as_action):
            file_menu.addAction(item)
        file_menu.addSeparator()
        file_menu.addAction(self.drawing_action)
        file_menu.addSeparator()
        file_menu.addAction(self.exit_action)
        edit_menu = menus.addMenu("編輯")
        for item in (self.undo_action, self.redo_action, self.rebuild_action, self.delete_action):
            edit_menu.addAction(item)
        view_menu = menus.addMenu("檢視")
        view_menu.addAction(self.fit_action)
        view_menu.addAction(self.task_pane_action)
        insert_menu = menus.addMenu("插入")
        for item in (self.insert_action, self.mate_action, self.motor_action):
            insert_menu.addAction(item)
        insert_menu.addSeparator()
        self.electrical_menu = insert_menu.addMenu("電氣零件")
        self.electrical_actions: dict[str, QAction] = {}
        for item in BUILTIN_PARTS:
            electrical = make_action(
                self, item.label, "part", f"插入內建的電氣零件「{item.label}」",
                lambda _checked=False, key=item.key: self.insert_electrical_part(key),
            )
            self.electrical_menu.addAction(electrical)
            self.electrical_actions[item.key] = electrical
        routing_menu = menus.addMenu("佈線")
        for item in (
            self.route_action, self.auto_route_action, self.wires_action, self.wire_library_action,
            self.wire_list_action, self.flatten_action,
        ):
            routing_menu.addAction(item)
        tools_menu = menus.addMenu("工具")
        evaluate_menu = tools_menu.addMenu("評估")
        evaluate_menu.addAction(self.interference_action)
        tools_menu.addAction(self.motion_action)

    def _build_command_manager(self) -> None:
        manager = self.command_manager
        manager.add_tab(
            "組合件",
            [
                self.insert_action,
                self.mate_action,
                None,
                self.move_action,
                self.rotate_action,
                None,
                self.motor_action,
                self.motion_action,
                None,
                self.interference_action,
            ],
        )
        manager.add_tab(
            "佈線",
            [
                self.route_action,
                self.auto_route_action,
                None,
                self.wires_action,
                self.wire_library_action,
                None,
                self.wire_list_action,
                self.flatten_action,
            ],
        )
        manager.add_tab("評估", [self.interference_action])
        manager.set_current_tab("組合件")

    def _connect(self) -> None:
        controller = self.controller
        controller.changed.connect(self.refresh)
        controller.state_changed.connect(self._refresh_state)
        controller.error.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.tree.item_chosen.connect(self._tree_chosen)
        self.tree.open_part_requested.connect(self.open_part)
        self.tree.edit_mate_requested.connect(self.edit_mate)
        self.selection.changed.connect(self._selection_changed)
        self.mate_panel.finished.connect(self._mate_finished)
        self.mate_panel.preview_changed.connect(self._preview)
        self.confirmation_corner.confirmed.connect(self._corner_confirm)
        self.confirmation_corner.cancelled.connect(self._corner_cancel)
        self.tree.edit_route_requested.connect(self.edit_route)
        self.tree.edit_wires_requested.connect(self.edit_wires)
        self.route_panel.finished.connect(self._route_finished)
        self.picker.handle_begin = self._via_drag_begin
        self.picker.handle_move = self._via_drag_move
        self.picker.handle_end = self._via_drag_end
        self.motion_panel.message.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.motion_panel.running_changed.connect(self._motion_running)
        self.picker.click_override = self._click_override
        self.picker.on_clear.append(self.cancel_placement)
        self.task_pane.expanded_changed.connect(self._on_task_pane_toggled)
        self.chat_panel.settings_requested.connect(self.open_ai_settings)

    # -- AI assistant ---------------------------------------------------------------------------------

    def _ai_blocker(self) -> str | None:
        """Why the assistant cannot start now: it edits the assembly, so no mate form or motion may be open."""
        if self.mate_panel.mode != "idle":
            return "請先完成或取消目前的結合，再請 AI 助手操作。"
        if self.route_panel.mode != "idle":
            return "請先完成或取消目前的佈線，再請 AI 助手操作。"
        if self.motion_panel.playing:
            return "請先停止動作研究，再請 AI 助手操作。"
        return None

    def _on_task_pane_toggled(self, expanded: bool) -> None:
        sizes = self.splitter.sizes()
        collapsed = self.task_pane.collapsed_width()
        target = TASK_PANE_WIDTH + collapsed if expanded else collapsed
        sizes[1] = max(200, sizes[1] + sizes[2] - target)
        sizes[2] = target
        self.splitter.setSizes(sizes)

    def toggle_task_pane(self) -> None:
        if self.task_pane.expanded:
            self.task_pane.collapse()
        else:
            self.task_pane.expand()

    def open_ai_settings(self) -> None:
        from shincad.gui.ai_settings_dialog import AiSettingsDialog

        dialog = AiSettingsDialog(self)
        if dialog.exec() == dialog.DialogCode.Accepted:
            self.statusBar().showMessage("AI 助手設定已儲存", 5000)
            self.chat_panel.settings_changed()
        else:
            self.chat_panel.refresh_state()
        dialog.deleteLater()

    # -- display -----------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Redraw after a document change: components, picking, titles and the enabled commands."""
        assembly = self.controller.assembly
        shapes, _errors = component_shapes(assembly)
        poses = {c.id: P.from_list(c.transform) for c in assembly.components}
        had = bool(self.display.drawn())
        self.display.clear_overlaps()
        self.display.sync(shapes, poses)
        self.picker.refresh(shapes, poses)
        self.routing_display.sync(assembly, get_routing_result(self.controller.document))
        if self._fit_next and self.display.drawn():
            self.viewport.scene.reset_camera_iso()
            self._fit_next = False
        elif not had and self.display.drawn():
            self.viewport.scene.reset_camera_iso()
        self.viewport.render()
        self._refresh_state()

    def _refresh_state(self) -> None:
        controller = self.controller
        self.setWindowTitle(controller.window_title())
        self.undo_action.setText(controller.undo_text())
        self.redo_action.setText(controller.redo_text())
        locked = controller.locked
        self.undo_action.setEnabled(controller.session.can_undo and not locked)
        self.redo_action.setEnabled(controller.session.can_redo and not locked)
        status = controller.status
        count = len(controller.assembly.components)
        busy = self.mate_panel.mode != "idle" or self.route_panel.mode != "idle" or locked
        self.mate_action.setEnabled(count >= 2 and not busy)
        self.insert_action.setEnabled(not busy)
        self.electrical_menu.setEnabled(not busy)
        for action in (self.route_action, self.auto_route_action):
            action.setEnabled(count >= 1 and not busy)
        self.wires_action.setEnabled(count >= 1 and not locked)
        self.wire_list_action.setEnabled(not locked and bool(self.controller.assembly.routing.wires))
        self.flatten_action.setEnabled(not locked and bool(self.controller.assembly.routing.routes))
        self.interference_action.setEnabled(count >= 2)
        self.editing_label.setText(f"正在編輯：{controller.display_name}")
        if status.solved:
            self.dof_label.setText(f"自由度：{status.total_dof}" if count else "")
        else:
            self.dof_label.setText("結合有衝突")
        if status.messages:
            self.statusBar().showMessage(status.messages[-1])

    def _drag_finished(self, component_id: str, pose: np.ndarray) -> None:
        """A mouse drag ended: store the result as one undoable ``component_move``."""
        result = self.controller.execute(
            "component_move", {"component_id": component_id, "transform": P.to_list(pose)}, report=True
        )
        if not result.ok:
            self.refresh()

    # -- selection ------------------------------------------------------------------------------------

    def _tree_chosen(self, kind: str, value: str) -> None:
        if kind == KIND_COMPONENT:
            self.selection.set([Pick("component", key=value)])
        highlight = value if kind == KIND_ROUTE else None
        if highlight != self.routing_display.highlight and self.route_panel.mode == "idle":
            self.routing_display.set_highlight(highlight)
            self.refresh()

    def _selection_changed(self) -> None:
        picks = self.selection.items()
        topology = [p for p in picks if p.kind in ("face", "edge", "vertex")]
        if topology:
            self.tree.select_component(topology[-1].key)
        elif not any(p.kind == "component" for p in picks):
            self.tree.select_component(None)

    # -- file commands -----------------------------------------------------------------------------------

    def open_path(self, path: str | Path) -> None:
        self.controller.open(path)
        self._fit_next = True
        self.refresh()

    def new_document(self) -> None:
        from shincad.gui import windows

        windows.new_document_flow(self._settings, self)

    def make_drawing(self) -> None:
        """檔案 → 從組合件建立工程圖 (an unsaved assembly is saved first: the drawing refers to the file)."""
        from shincad.gui import windows

        if self.controller.path is None or self.controller.is_dirty:
            if not self.save():
                return
        if self.controller.path is not None:
            windows.new_drawing_from_model(self._settings, str(self.controller.path), self)

    def open_any(self) -> bool:
        from shincad.gui import windows

        path = _pick_assembly_open(self)
        return bool(path) and windows.open_any_path(self._settings, path, self) is not None

    def confirm_discard(self) -> bool:
        if not self.controller.is_dirty:
            return True
        answer = file_ui._ask_save(self, self.controller.display_name)
        if answer == file_ui.SAVE:
            return self.save()
        return answer == file_ui.DISCARD

    def save(self) -> bool:
        if self.controller.path is None:
            return self.save_as()
        return self._write(None)

    def save_as(self) -> bool:
        current = self.controller.path
        suggested = str(current) if current else f"{self.controller.display_name}{FILE_EXTENSION}"
        path = _pick_assembly_save(self, suggested)
        return bool(path) and self._write(path)

    def _write(self, path: str | None) -> bool:
        try:
            saved = self.controller.save(path)
        except (FileFormatError, ValueError) as exc:
            file_ui._show_error(self, "儲存失敗", str(exc))
            return False
        self.statusBar().showMessage(f"已儲存 {saved}", 5000)
        return True

    # -- assembly commands --------------------------------------------------------------------------------

    def insert_component(self) -> bool:
        """插入零組件: pick a part file; then click in the view to drop it (the first one is fixed at the origin)."""
        path = _pick_part_path(self)
        if not path:
            return False
        return self._begin_insert(path)

    def insert_electrical_part(self, key: str) -> bool:
        """插入 → 電氣零件: one of the built-in connectors / clips / terminal blocks."""
        try:
            path = str(ensure_builtin_parts()[key])
        except Exception as exc:  # noqa: BLE001  (a read-only profile folder must not crash the window)
            self.statusBar().showMessage(f"無法建立內建電氣零件：{exc}", 8000)
            return False
        return self._begin_insert(path)

    def _begin_insert(self, path: str) -> bool:
        if not self.controller.assembly.components:
            return self.controller.execute("component_insert", {"path": path}).ok
        self._placing = path
        self.picker.set_hover(None)
        self.statusBar().showMessage("按一下圖形區放置零組件（Esc 取消；Enter 放在預設位置）")
        return True

    def _click_override(self, x: float, y_top: float) -> bool:
        return self._placing_click(x, y_top) or self._routing_click(x, y_top)

    def _placing_click(self, x: float, y_top: float) -> bool:
        if self._placing is None:
            return False
        view = View(self.viewport.scene.renderer)
        origin, direction = view.ray(x, view.height - 1 - y_top)
        point = None
        if abs(direction[2]) > 1e-6:
            t = -origin[2] / direction[2]
            if t > 0:
                point = origin + direction * t
        self.finish_placement(None if point is None else [float(point[0]), float(point[1]), 0.0])
        return True

    def finish_placement(self, position: list[float] | None) -> bool:
        """Drop the pending part at ``position`` (None: the default spot beside the others)."""
        path, self._placing = self._placing, None
        if path is None:
            return False
        params: dict = {"path": path}
        if position is not None:
            params["position"] = position
        ok = self.controller.execute("component_insert", params).ok
        self.statusBar().showMessage("已插入零組件" if ok else "插入失敗", 4000)
        return ok

    def cancel_placement(self) -> None:
        if self._placing is not None:
            self._placing = None
            self.statusBar().showMessage("已取消插入", 3000)

    def keyPressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self._placing is not None:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.finish_placement(None)
                return
            if event.key() == Qt.Key.Key_Escape:
                self.cancel_placement()
                return
        super().keyPressEvent(event)

    def begin_mate(self) -> None:
        """結合: open the PropertyManager on the current selection."""
        if self.mate_panel.mode != "idle":
            return
        self.left_stack.setCurrentWidget(self.mate_panel)
        self.picker.drag_enabled = False
        self.confirmation_corner.set_open(True)
        self.mate_panel.open_new()
        self._refresh_state()

    def edit_mate(self, mate_id: str) -> None:
        if self.mate_panel.mode != "idle":
            return
        self.left_stack.setCurrentWidget(self.mate_panel)
        self.picker.drag_enabled = False
        self.confirmation_corner.set_open(True)
        self.mate_panel.open_edit(mate_id)
        self._refresh_state()

    def _mate_finished(self, accepted: bool) -> None:
        self.left_stack.setCurrentWidget(self.tree)
        self.picker.drag_enabled = True
        self.confirmation_corner.set_open(False)
        if accepted:
            self.selection.clear()
        self.refresh()

    # -- electrical routing -------------------------------------------------------------------------------

    def begin_route(self, mode: str = "orthogonal") -> None:
        """開始佈線: pick the connection / routing points in order, then the confirmation corner."""
        if self.route_panel.mode != "idle" or self.mate_panel.mode != "idle" or self.controller.locked:
            return
        self._open_route_panel()
        self.route_panel.begin_new(mode if isinstance(mode, str) else "orthogonal")
        self.statusBar().showMessage("依序點選連接點（藍）與佈線點（綠），在路徑旁點一下可加入經過點", 8000)
        self._refresh_state()

    def begin_auto_route(self) -> None:
        """自動佈線: the same form, always orthogonal with filleted corners."""
        self.begin_route("orthogonal")

    def edit_route(self, route_id: str) -> None:
        if self.route_panel.mode != "idle" or self.mate_panel.mode != "idle" or self.controller.locked:
            return
        self._open_route_panel()
        if not self.route_panel.begin_edit(route_id):
            self._route_finished(False)
            return
        self.routing_display.set_highlight(route_id)
        self._refresh_state()
        self.refresh()

    def _open_route_panel(self) -> None:
        self.left_stack.setCurrentWidget(self.route_panel)
        self.picker.drag_enabled = False
        self.confirmation_corner.set_open(True)

    def _route_finished(self, accepted: bool) -> None:
        self.left_stack.setCurrentWidget(self.tree)
        self.picker.drag_enabled = True
        self.confirmation_corner.set_open(False)
        self.routing_display.set_highlight(None)
        self.refresh()

    def _corner_confirm(self) -> None:
        if self.route_panel.mode != "idle":
            self.route_panel.accept()
        else:
            self.mate_panel.accept()

    def _corner_cancel(self) -> None:
        if self.route_panel.mode != "idle":
            self.route_panel.cancel()
        else:
            self.mate_panel.cancel()

    def _routing_click(self, x: float, y_top: float) -> bool:
        """A click while a route is being made picks its points; otherwise it selects the route under the cursor."""
        display = self.routing_display
        if self.route_panel.mode != "idle":
            marker = display.pick_marker(x, y_top)
            if marker is not None:
                self.route_panel.add_marker(marker)
                return True
            hit = display.pick_route(x, y_top)
            if hit is not None:
                self.route_panel.add_via([float(c) for c in hit[1]])
            return True  # no component picking while the form is open
        marker = display.pick_marker(x, y_top, kinds=("via",))
        route_id = marker.route if marker is not None else None
        if route_id is None:
            hit = display.pick_route(x, y_top)
            route_id = hit[0] if hit is not None else None
        if route_id is not None:
            self.tree.select_route(route_id)
            display.set_highlight(route_id)
            self.refresh()
            return True
        if display.highlight is not None:
            display.set_highlight(None)
            self.refresh()
        return False

    def _via_drag_begin(self, x: float, y_top: float) -> bool:
        marker = self.routing_display.pick_marker(x, y_top, kinds=("via",))
        if marker is None or marker.route is None or self.controller.locked:
            return False
        view = View(self.viewport.scene.renderer)
        self._via_drag = {
            "marker": marker, "origin": np.array(marker.position), "normal": view.direction.copy(), "target": None,
        }
        return True

    def _via_drag_move(self, x: float, y_top: float) -> None:
        drag = self._via_drag
        if drag is None:
            return
        view = View(self.viewport.scene.renderer)
        ray_origin, ray_dir = view.ray(x, view.height - 1 - y_top)
        denominator = float(ray_dir @ drag["normal"])
        if abs(denominator) < 1e-9:
            return
        # the via stays in the plane through it that faces the camera, so a drag never changes its depth
        target = ray_origin + ray_dir * float((drag["origin"] - ray_origin) @ drag["normal"] / denominator)
        drag["target"] = target
        self.routing_display.set_via_position(drag["marker"], target)

    def _via_drag_end(self) -> None:
        drag, self._via_drag = self._via_drag, None
        if drag is None or drag["target"] is None:
            return
        marker = drag["marker"]
        result = self.controller.execute(
            "route_move_via",
            {"route_id": marker.route, "index": marker.index, "position": [round(float(c), 3) for c in drag["target"]]},
            report=True,
        )
        if self.route_panel.mode == "edit":
            self.route_panel.reload()
        if not result.ok:
            self.refresh()

    def wire_dialog_for(self) -> WireDialog:
        if self.wire_dialog is None:
            self.wire_dialog = WireDialog(self.controller, self)
        self.wire_dialog.refresh()
        return self.wire_dialog

    def edit_wires(self) -> None:
        """電線指派: the wire list dialog (non-modal, so the view can still be turned)."""
        dialog = self.wire_dialog_for()
        dialog.show()
        dialog.raise_()

    def edit_wire_library(self) -> None:
        dialog = WireLibraryDialog(self)
        dialog.exec()
        dialog.deleteLater()
        if self.wire_dialog is not None:
            self.wire_dialog.refresh()

    def _preview(self, poses: object) -> None:
        """Show the solved result of the mate being made (None: back to the real positions)."""
        if poses is None:
            assembly = self.controller.assembly
            poses = {c.id: P.from_list(c.transform) for c in assembly.components}
        self.display.set_poses(poses)  # type: ignore[arg-type]

    def use_move_tool(self) -> None:
        self.picker.drag_tool = "move"
        self.move_action.setChecked(True)
        self.rotate_action.setChecked(False)

    def use_rotate_tool(self) -> None:
        self.picker.drag_tool = "rotate"
        self.rotate_action.setChecked(True)
        self.move_action.setChecked(False)

    def delete_selected(self) -> None:
        key = self.tree.chosen()
        if key is None:
            return
        kind, value = key
        if kind == KIND_COMPONENT:
            self.tree.act_delete_component(value)
        elif kind == KIND_MATE:
            self.tree.act_delete_mate(value)
        elif kind == KIND_ROUTE:
            self.controller.execute("route_delete", {"route_id": value})
        elif kind == KIND_WIRE:
            self.controller.execute("wire_delete", {"wire_id": value})

    def rebuild(self) -> None:
        """重新計算: reload part files and solve again."""
        result = self.controller.execute("assembly_rebuild", {})
        if result.ok:
            self.statusBar().showMessage("已重新計算", 3000)

    def open_part(self, component_id: str) -> None:
        """開啟零件: the component's part in its own window."""
        from shincad.gui import windows

        component = self.controller.assembly.component(component_id)
        windows.open_part_window(self._settings, component.part_path, self)

    # -- evaluation and motion ------------------------------------------------------------------------------

    def check_interference(self) -> list:
        """干涉檢查: list the overlapping pairs and mark the shared regions in red."""
        assembly = self.controller.assembly
        found = check_interference(assembly)
        self.last_interferences = found
        self.display.show_overlaps([f.shape for f in found if f.shape is not None])
        names = {c.id: c.name for c in assembly.components}
        if found:
            lines = [f"「{names[f.first]}」與「{names[f.second]}」：干涉體積 {f.volume:.3f} mm³" for f in found]
            self.statusBar().showMessage(f"發現 {len(found)} 組干涉", 8000)
            file_ui._show_info(self, "干涉檢查", f"發現 {len(found)} 組干涉：\n" + "\n".join(lines))
        else:
            self.statusBar().showMessage("沒有發現干涉", 5000)
            file_ui._show_info(self, "干涉檢查", "沒有發現干涉。")
        return found

    def add_motor(self) -> bool:
        """旋轉馬達: the selected cylindrical face or circular edge becomes the axis of a motor."""
        for pick in self.selection.items():
            if pick.kind in ("face", "edge"):
                result = self.controller.execute(
                    "motor_add", {"component_id": pick.key, "axis": {"kind": pick.kind, "index": pick.index}}
                )
                if result.ok:
                    self.motion_action.setChecked(True)
                    self.toggle_motion()
                    self.motion_panel.select_driver("motor", result.data["motor_id"])
                return result.ok
        self.statusBar().showMessage("請先在圖形區選取馬達要繞的圓柱面或圓形邊", 6000)
        return False

    def toggle_motion(self) -> None:
        visible = self.motion_action.isChecked()
        self.motion_panel.setVisible(visible)
        if not visible:
            self.motion_panel.stop()

    def _motion_running(self, running: bool) -> None:
        for widget in (self.insert_action, self.mate_action):
            widget.setEnabled(not running)
        self.picker.drag_enabled = not running

    # -- window events ------------------------------------------------------------------------------------

    def event(self, event) -> bool:  # type: ignore[no-untyped-def]
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Type.WindowActivate and self._stale_check_enabled:
            self.reload_changed_parts()
        return super().event(event)

    def reload_changed_parts(self) -> bool:
        """When a part file changed on disk since it was loaded, reload it and solve again."""
        if self.mate_panel.mode != "idle" or self.route_panel.mode != "idle" or self.motion_panel.playing:
            return False
        if not any(library.is_stale(c.part_path) for c in self.controller.assembly.components):
            return False
        self.rebuild()
        self.statusBar().showMessage("零件檔已變更，組合件已更新", 6000)
        return True

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.chat_panel.shutdown()  # an AI request must end before the document is closed or saved
        self.motion_panel.stop()
        if self.wire_dialog is not None:
            self.wire_dialog.close()
        if not self.confirm_discard():
            event.ignore()
            return
        self.viewport.finalize()
        super().closeEvent(event)
