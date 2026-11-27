"""Main window: menus, status bar, dock panels, 3D viewport.

Mostly wiring: the document lives in ``DocumentController``, file dialogs in
``FileUi``, and the docks are ``FeatureTree``, ``PropertyPanel`` and ``ParamTable``.
"""

from __future__ import annotations

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDialog,
    QDockWidget,
    QMainWindow,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import shincad
from shincad.gui.actions import make_action
from shincad.core.solid_features import HOLE_SIZES
from shincad.gui.camera import VIEW_LABELS, STANDARD_VIEWS
from shincad.gui.command_manager import CommandGroup, CommandManager
from shincad.gui.confirmation_corner import ConfirmationCorner
from shincad.gui.document_controller import DocumentController
from shincad.gui.feature_tree import FeatureTree
from shincad.gui.file_ui import FileUi
from shincad.gui.model_picker import ModelPicker
from shincad.gui.param_table import ParamTable
from shincad.gui.property_panel import PropertyPanel
from shincad.gui.selection import SelectionModel
from shincad.gui.selection_sync import SelectionTreeSync
from shincad.gui.sketch.editor import SketchEditor
from shincad.gui.viewport import ViewportWidget
from shincad.gui.viewport_sync import ViewportSync

DEFAULT_EXTRUDE_DEPTH = 10
DEFAULT_FILLET_RADIUS = 2
DEFAULT_CHAMFER_DISTANCE = 2
DEFAULT_SHELL_THICKNESS = 2
DEFAULT_DRAFT_ANGLE = 3
DEFAULT_PATTERN_SPACING = 20
DEFAULT_PATTERN_COUNT = 3
DEFAULT_CIRCULAR_COUNT = 6
DEFAULT_HOLE_DEPTH = 10
DEFAULT_HOLE_SIZE = "M6"
DEFAULT_REFERENCE_OFFSET = 10
DEFAULT_REFERENCE_ANGLE = 45

#: View > 顯示/隱藏 items: (datum token of ``datum_visibility_set``, menu text).
VISIBILITY_ITEMS = (
    ("top", "上視基準面"),
    ("front", "前視基準面"),
    ("right", "右視基準面"),
    ("origin", "原點"),
    ("axes", "座標軸（模型空間）"),
    ("reference", "所有參考幾何"),
)

# Ctrl+N shortcuts for the seven standard views, in table order.
VIEW_SHORTCUTS = {
    "front": "Ctrl+1",
    "back": "Ctrl+2",
    "left": "Ctrl+3",
    "right": "Ctrl+4",
    "top": "Ctrl+5",
    "bottom": "Ctrl+6",
    "iso": "Ctrl+7",
}


#: Bumped when the docks change so an old saved layout is not restored onto new ones.
LAYOUT_VERSION = 2
#: Default / minimum widths (px) of the feature tree and the property column.
TREE_DOCK_WIDTH = 260
PROPS_DOCK_WIDTH = 340
TREE_MIN_WIDTH = 200
PROPS_MIN_WIDTH = 280


class MainWindow(QMainWindow):
    """Top-level window with menus, docks and the 3D viewport."""

    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self.resize(1280, 800)
        self._settings = settings
        self.controller = DocumentController(self)
        self.file_ui = FileUi(self, self.controller)
        self.file_ui.notify = lambda text: self.statusBar().showMessage(text, 5000)
        self._rebuild_error_shown = False
        self.selection = SelectionModel(self)
        self._build_central()
        self._build_docks()
        self._build_menus()
        self.viewport_sync = ViewportSync(self.controller, self.viewport)
        self.picker = ModelPicker(self.viewport, self.selection, self.viewport_sync)
        self.viewport_sync.after_update.append(self.picker.refresh)
        self.picker.refresh()
        self.selection_sync = SelectionTreeSync(self.selection, self.feature_tree, self.controller)
        self.sketch_editor = SketchEditor(self)
        self._build_command_manager()
        self._connect_signals()
        self.statusBar().showMessage("就緒")
        self._refresh_state()
        self._restore_layout()

    def _build_central(self) -> None:
        self.viewport = ViewportWidget(self)
        # The command manager sits above the 3D view; the confirmation corner floats over it.
        self.command_manager = CommandManager(self._settings)
        central = QWidget()
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.command_manager)
        column.addWidget(self.viewport, 1)
        self.setCentralWidget(central)
        self.confirmation_corner = ConfirmationCorner(self.viewport)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("檔案")
        self.new_action = self._add_enabled(file_menu, "新建", self.file_ui.new, "new", "建立新文件", ["Ctrl+N"])
        self.open_action = self._add_enabled(file_menu, "開啟…", self.file_ui.open, "open", "開啟既有文件", ["Ctrl+O"])
        self.save_action = self._add_enabled(file_menu, "儲存", self.file_ui.save, "save", "儲存目前的文件", ["Ctrl+S"])
        self.save_as_action = self._add_enabled(
            file_menu, "另存新檔…", self.file_ui.save_as, "save_as", "以新的檔名儲存", ["Ctrl+Shift+S"]
        )
        file_menu.addSeparator()
        self.export_action = self._add_enabled(file_menu, "匯出…", self.file_ui.export, "export", "匯出 STL、STEP 或 OBJ")
        file_menu.addSeparator()
        self._add_enabled(file_menu, "離開", self.close, "exit", "關閉 ShinCAD")

        edit_menu = self.menuBar().addMenu("編輯")
        self.undo_action = self._add_enabled(edit_menu, "復原", self.controller.undo, "undo", "復原上一個動作", ["Ctrl+Z"])
        self.redo_action = self._add_enabled(
            edit_menu, "重做", self.controller.redo, "redo", "重做被復原的動作", ["Ctrl+Y", "Ctrl+Shift+Z"]
        )
        edit_menu.addSeparator()
        self.delete_action = self._add_enabled(edit_menu, "刪除特徵", self._delete_selected, "delete", "刪除特徵樹中選取的特徵")

        view_menu = self.menuBar().addMenu("檢視")
        self._add_enabled(view_menu, "適合視窗", self._fit_all, "fit_all", "讓模型填滿視窗", ["F"])
        standard_menu = view_menu.addMenu("標準視角")
        self.standard_view_actions: dict[str, QAction] = {}
        for name in STANDARD_VIEWS:
            action = self._add_enabled(
                standard_menu, VIEW_LABELS[name], lambda checked=False, n=name: self.viewport.set_view(n),
                "iso_view" if name == "iso" else None, f"切換到{VIEW_LABELS[name]}", [VIEW_SHORTCUTS[name]],
            )
            self.standard_view_actions[name] = action
        self._add_enabled(view_menu, "等角視圖", self.viewport.iso_view, "iso_view", "切換到等角視圖")

        # What is shown is document state (saved with the file, not undoable): the
        # actions run ``datum_visibility_set`` and follow ``controller.view_changed``.
        self.visibility_menu = view_menu.addMenu("顯示/隱藏")
        self.visibility_actions: dict[str, QAction] = {}
        for token, label in VISIBILITY_ITEMS:
            action = self._add_enabled(
                self.visibility_menu,
                label,
                lambda checked=False, t=token: self.set_item_visible(t, checked),
            )
            action.setCheckable(True)
            action.setChecked(True)
            self.visibility_actions[token] = action

        insert_menu = self.menuBar().addMenu("插入")
        self.sketch_action = self._add_enabled(
            insert_menu, "草圖", lambda: self.sketch_editor.insert_sketch(), "sketch",
            "在選取的平面或面上開始畫草圖",
        )
        self.extrude_boss_action = self._add_enabled(
            insert_menu, "伸長填料", lambda: self.insert_extrude("add"), "extrude_boss", "把選取的草圖伸長成實體"
        )
        self.extrude_cut_action = self._add_enabled(
            insert_menu, "伸長除料", lambda: self.insert_extrude("cut"), "extrude_cut", "用選取的草圖在實體上切出凹槽"
        )
        self.revolve_boss_action = self._add_enabled(
            insert_menu, "旋轉填料", lambda: self.insert_revolve("add"), "revolve_boss", "把選取的草圖繞中心線旋轉成實體"
        )
        self.revolve_cut_action = self._add_enabled(
            insert_menu, "旋轉除料", lambda: self.insert_revolve("cut"), "revolve_cut", "用選取的草圖繞中心線旋轉切除"
        )
        insert_menu.addSeparator()
        self.fillet_action = self._add_enabled(
            insert_menu, "圓角…", self.insert_fillet, "fillet", "對選取的邊或面做固定半徑圓角"
        )
        self.chamfer_action = self._add_enabled(
            insert_menu, "倒角…", self.insert_chamfer, "chamfer", "對選取的邊或面倒角"
        )
        self.hole_action = self._add_enabled(
            insert_menu, "孔…", self.insert_hole, "hole", "在平面上打直孔、柱孔或錐孔"
        )
        self.shell_action = self._add_enabled(
            insert_menu, "薄殼…", self.insert_shell, "shell", "移除選取的面並把實體挖空成薄殼"
        )
        self.draft_action = self._add_enabled(
            insert_menu, "拔模…", self.insert_draft, "draft", "把選取的面相對中立面傾斜一個角度"
        )
        self.sweep_boss_action = self._add_enabled(
            insert_menu, "掃出填料", lambda: self.insert_sweep("add"), "sweep_boss", "把輪廓草圖沿路徑草圖掃出實體"
        )
        self.sweep_cut_action = self._add_enabled(
            insert_menu, "掃出除料", lambda: self.insert_sweep("cut"), "sweep_cut", "把輪廓草圖沿路徑草圖掃出並切除"
        )
        self.loft_boss_action = self._add_enabled(
            insert_menu, "疊層拉伸填料", lambda: self.insert_loft("add"), "loft_boss", "依序通過兩個以上的輪廓草圖放樣成實體"
        )
        self.loft_cut_action = self._add_enabled(
            insert_menu, "疊層拉伸除料", lambda: self.insert_loft("cut"), "loft_cut", "依序通過兩個以上的輪廓草圖放樣並切除"
        )
        insert_menu.addSeparator()
        self.linear_pattern_action = self._add_enabled(
            insert_menu, "線性複製排列…", self.insert_linear_pattern, "pattern_linear", "沿一或兩個方向複製排列特徵或實體"
        )
        self.circular_pattern_action = self._add_enabled(
            insert_menu, "環狀複製排列…", self.insert_circular_pattern, "pattern_circular", "繞一條軸複製排列特徵或實體"
        )
        self.mirror_action = self._add_enabled(
            insert_menu, "鏡射…", self.insert_mirror, "mirror", "把特徵或實體對一個平面鏡射"
        )
        insert_menu.addSeparator()
        reference_menu = insert_menu.addMenu("參考幾何")
        self.ref_plane_action = self._add_enabled(
            reference_menu, "基準面…", self.insert_reference_plane, "ref_plane", "建立偏移或旋轉角度的基準面"
        )
        self.ref_axis_action = self._add_enabled(
            reference_menu, "基準軸…", self.insert_reference_axis, "ref_axis", "由邊、兩點、圓柱面或兩平面建立基準軸"
        )

        tools_menu = self.menuBar().addMenu("工具")
        self.ai_settings_action = self._add_enabled(
            tools_menu, "AI 助手設定…", self.open_ai_settings, "ai", "設定 Claude 金鑰與模型"
        )

        help_menu = self.menuBar().addMenu("說明")
        self._add_enabled(help_menu, "關於", self._about, "info", "顯示版本資訊")

    def _add_enabled(
        self, menu, text: str, slot, icon_name: str | None = None, description: str = "",
        shortcuts: list[str] | None = None,
    ) -> QAction:
        if icon_name:
            action = make_action(self, text, icon_name, description, slot, shortcuts)
        else:
            action = make_action(self, text, "", description, slot, shortcuts)
        menu.addAction(action)
        return action

    def _build_command_manager(self) -> None:
        """The tabbed icon bar: 特徵, 草圖 (the sketch editor's actions) and 參考幾何."""
        manager = self.command_manager
        manager.add_tab(
            "特徵",
            [
                self.sketch_action, None,
                CommandGroup(self.extrude_boss_action, self.extrude_cut_action),
                CommandGroup(self.revolve_boss_action, self.revolve_cut_action),
                CommandGroup(self.sweep_boss_action, self.sweep_cut_action),
                CommandGroup(self.loft_boss_action, self.loft_cut_action), None,
                CommandGroup(self.linear_pattern_action, self.circular_pattern_action, self.mirror_action), None,
                CommandGroup(self.fillet_action, self.chamfer_action),
                self.hole_action, self.shell_action, self.draft_action, None,
                self.undo_action, self.redo_action,
            ],
        )
        manager.add_tab("草圖", [self.sketch_action, None, *self.sketch_editor.command_items])
        manager.add_tab("參考幾何", [self.ref_plane_action, self.ref_axis_action])
        manager.set_current_tab("特徵")

    def _build_docks(self) -> None:
        self.feature_tree = FeatureTree(self.controller)
        self.feature_tree.setMinimumWidth(TREE_MIN_WIDTH)
        self.tree_dock = self._add_dock("特徵樹", self.feature_tree, Qt.DockWidgetArea.LeftDockWidgetArea)

        self.property_panel = PropertyPanel(self.controller)
        self.property_panel.set_selection_model(self.selection)
        self.param_table = ParamTable(self.controller)
        self.props_tabs = QTabWidget()
        self.props_tabs.addTab(self.property_panel, "屬性")
        self.props_tabs.addTab(self.param_table, "參數")
        self.props_tabs.setMinimumWidth(PROPS_MIN_WIDTH)
        self.props_dock = self._add_dock("屬性", self.props_tabs, Qt.DockWidgetArea.RightDockWidgetArea)

        chat = QTextEdit()
        chat.setReadOnly(True)
        chat.setPlainText("對話助手將在後續版本提供")
        self.chat_dock = self._add_dock("對話助手", chat, Qt.DockWidgetArea.RightDockWidgetArea)
        self.splitDockWidget(self.props_dock, self.chat_dock, Qt.Orientation.Vertical)

    # -- dock layout --------------------------------------------------------------------------

    def _restore_layout(self) -> None:
        """Default dock widths, then the layout the user left behind (only with explicit settings)."""
        self.resizeDocks([self.tree_dock, self.props_dock], [TREE_DOCK_WIDTH, PROPS_DOCK_WIDTH], Qt.Orientation.Horizontal)
        if self._settings is None:
            return
        try:
            state = self._settings.value("window/state")
            geometry = self._settings.value("window/geometry")
            if geometry is not None:
                self.restoreGeometry(geometry)
            if state is not None:
                self.restoreState(state, LAYOUT_VERSION)
        except Exception:  # noqa: BLE001  (a damaged setting must not stop the app from starting)
            pass

    def save_layout(self) -> None:
        """Remember window geometry and dock layout (called when the window closes)."""
        if self._settings is None:
            return
        self._settings.setValue("window/geometry", self.saveGeometry())
        self._settings.setValue("window/state", self.saveState(LAYOUT_VERSION))
        self._settings.sync()

    def _add_dock(self, title: str, widget: QWidget, area: Qt.DockWidgetArea) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(title)
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _connect_signals(self) -> None:
        self.controller.state_changed.connect(self._refresh_state)
        self.controller.changed.connect(self._show_rebuild_errors)
        self.controller.error.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.feature_tree.selection_changed.connect(self._refresh_state)
        self.feature_tree.edit_requested.connect(self.edit_feature)
        self.property_panel.feature_created.connect(self.feature_tree.select_feature)
        self.property_panel.set_sketch_editing_enabled(True)
        self.property_panel.edit_sketch_requested.connect(self.sketch_editor.begin_edit)
        self.feature_tree.edit_sketch_requested.connect(self.sketch_editor.begin_edit)
        self.feature_tree.selection_changed.connect(self._sync_selected_sketch)
        self.sketch_editor.mode_changed.connect(self._refresh_state)
        self.sketch_editor.mode_changed.connect(self._on_sketch_mode_changed)
        self.confirmation_corner.confirmed.connect(self._corner_confirmed)
        self.confirmation_corner.cancelled.connect(self._corner_cancelled)
        self.property_panel.mode_changed.connect(self._update_confirmation_corner)
        self.property_panel.placement_changed.connect(self._set_point_placement)
        self.property_panel.preview_changed.connect(self.viewport.set_preview)
        self.sketch_editor.mode_changed.connect(lambda active: self.picker.set_enabled(not active))
        self.controller.view_changed.connect(self._sync_visibility_actions)
        self._sync_visibility_actions()

    # -- command manager and confirmation corner --------------------------------------------

    def _on_sketch_mode_changed(self, active: bool) -> None:
        """Entering a sketch shows the 草圖 tab; leaving it returns to 特徵."""
        self.command_manager.set_current_tab("草圖" if active else "特徵")
        self._update_confirmation_corner()

    def _update_confirmation_corner(self) -> None:
        """✓ / ✗ at the viewport's top-right while a sketch or a feature form is open."""
        self.confirmation_corner.set_open(self.sketch_editor.active or self.property_panel.mode != "idle")

    def _corner_confirmed(self) -> None:
        if self.sketch_editor.active:
            self.sketch_editor.confirm()
        else:
            self.property_panel.apply()

    def _corner_cancelled(self) -> None:
        if self.sketch_editor.active:
            self.sketch_editor.cancel()
        else:
            self.property_panel.cancel()

    # -- document-driven UI state --------------------------------------------------------

    def _fit_all(self) -> None:
        if self.sketch_editor.active:
            self.sketch_editor.fit_view()
        else:
            self.viewport.fit_all()

    def set_item_visible(self, token: str, visible: bool) -> bool:
        """Show or hide a datum item through the ``datum_visibility_set`` command."""
        result = self.controller.execute("datum_visibility_set", {"item": token, "visible": visible})
        if not result.ok:
            self._sync_visibility_actions()
        return result.ok

    def _sync_visibility_actions(self) -> None:
        document = self.controller.document
        for token, action in self.visibility_actions.items():
            action.setChecked(not document.is_hidden(token))

    def _sync_selected_sketch(self) -> None:
        selected = self.feature_tree.selected_feature()
        sketch_id = selected.id if selected is not None and selected.type == "sketch" else None
        self.viewport_sync.set_selected_sketch(sketch_id)

    def _refresh_state(self) -> None:
        controller = self.controller
        self.setWindowTitle(controller.window_title())
        if self.sketch_editor.active:
            # The document is frozen while a sketch is open: only the sketch tools work.
            for action in (
                self.new_action, self.open_action, self.save_action, self.save_as_action,
                self.export_action, self.undo_action, self.redo_action, self.delete_action,
                self.extrude_boss_action, self.extrude_cut_action, self.sketch_action,
                self.sweep_boss_action, self.sweep_cut_action, self.loft_boss_action, self.loft_cut_action,
                self.ref_plane_action, self.ref_axis_action, *self._sketch_dependent_actions(), *self._solid_actions(),
            ):
                action.setEnabled(False)
            self.tree_dock.setEnabled(False)
            self.props_dock.setEnabled(False)
            return
        for action in (
            self.new_action, self.open_action, self.save_action, self.save_as_action,
            self.sketch_action, self.ref_plane_action, self.ref_axis_action,
        ):
            action.setEnabled(True)
        self.tree_dock.setEnabled(True)
        self.props_dock.setEnabled(True)
        self.undo_action.setText(controller.undo_text())
        self.undo_action.setEnabled(controller.session.can_undo)
        self.redo_action.setText(controller.redo_text())
        self.redo_action.setEnabled(controller.session.can_redo)
        selected = self.feature_tree.selected_feature()
        sketch_selected = selected is not None and selected.type == "sketch"
        self.extrude_boss_action.setEnabled(sketch_selected)
        self.extrude_cut_action.setEnabled(sketch_selected)
        for action in self._sketch_dependent_actions():
            action.setEnabled(sketch_selected)
        has_solid = controller.part is not None and controller.part.shape is not None
        for action in self._solid_actions():
            action.setEnabled(has_solid)
        sketches = sum(1 for f in (controller.part.features if controller.part else []) if f.type == "sketch")
        for action in (self.sweep_boss_action, self.sweep_cut_action, self.loft_boss_action, self.loft_cut_action):
            action.setEnabled(sketches >= 2)  # a sweep or loft needs at least two sketches
        self.delete_action.setEnabled(selected is not None)
        self.export_action.setEnabled(controller.part is not None)

    def _sketch_dependent_actions(self) -> tuple[QAction, ...]:
        return (self.revolve_boss_action, self.revolve_cut_action)

    def _solid_actions(self) -> tuple[QAction, ...]:
        """Features that work on the solid built so far."""
        return (
            self.fillet_action, self.chamfer_action, self.hole_action, self.shell_action, self.draft_action,
            self.linear_pattern_action, self.circular_pattern_action, self.mirror_action,
        )

    def _show_rebuild_errors(self) -> None:
        errors = self.controller.rebuild_errors()
        if errors:
            _, name, message = errors[0]
            extra = f"（另有 {len(errors) - 1} 個）" if len(errors) > 1 else ""
            self.statusBar().showMessage(f"重建錯誤：{name}：{message}{extra}")
            self._rebuild_error_shown = True
        elif self._rebuild_error_shown:
            self.statusBar().showMessage("就緒")
            self._rebuild_error_shown = False

    # -- actions ---------------------------------------------------------------------------

    def edit_feature(self, feature_id: str) -> None:
        """Show the feature in the property panel."""
        if self.property_panel.edit_feature(feature_id):
            self.props_tabs.setCurrentWidget(self.property_panel)
            self.props_dock.raise_()

    def insert_extrude(self, mode: str) -> bool:
        """Open the new-feature form for an extrude of the selected sketch."""
        selected = self.feature_tree.selected_feature()
        if selected is None or selected.type != "sketch":
            return False
        initial = {"sketch": selected.id, "mode": mode, "end": "blind", "depth": DEFAULT_EXTRUDE_DEPTH}
        if mode == "cut" and "face_ref" in selected.params:
            # a sketch on a face has its normal pointing out of the solid: cut into it
            initial["reverse"] = True
        opened = self.property_panel.new_feature("extrude", initial)
        if opened:
            self.props_tabs.setCurrentWidget(self.property_panel)
            self.props_dock.raise_()
        return opened

    def insert_revolve(self, mode: str) -> bool:
        """Open the new-feature form for a revolve of the selected sketch."""
        selected = self.feature_tree.selected_feature()
        if selected is None or selected.type != "sketch":
            return False
        return self._open_new_feature("revolve", {"sketch": selected.id, "mode": mode, "angle": 360})

    def insert_fillet(self) -> bool:
        return self._open_new_feature("fillet", {"radius": DEFAULT_FILLET_RADIUS})

    def insert_chamfer(self) -> bool:
        return self._open_new_feature("chamfer", {"distance": DEFAULT_CHAMFER_DISTANCE})

    def insert_hole(self) -> bool:
        return self._open_new_feature(
            "hole",
            {
                "hole_type": "simple",
                "size": DEFAULT_HOLE_SIZE,
                "diameter": HOLE_SIZES[DEFAULT_HOLE_SIZE].clearance,
                "end": "blind",
                "depth": DEFAULT_HOLE_DEPTH,
            },
        )

    def insert_shell(self) -> bool:
        return self._open_new_feature("shell", {"thickness": DEFAULT_SHELL_THICKNESS})

    def insert_draft(self) -> bool:
        return self._open_new_feature("draft", {"angle": DEFAULT_DRAFT_ANGLE})

    def insert_sweep(self, mode: str) -> bool:
        """掃出: the selected sketch is the profile; the path is picked next."""
        return self._open_new_feature("sweep", {"mode": mode})

    def insert_loft(self, mode: str) -> bool:
        """疊層拉伸: pick the profile sketches in order."""
        return self._open_new_feature("loft", {"mode": mode})

    def insert_linear_pattern(self) -> bool:
        return self._open_new_feature(
            "linear_pattern", {"spacing": DEFAULT_PATTERN_SPACING, "count": DEFAULT_PATTERN_COUNT}
        )

    def insert_circular_pattern(self) -> bool:
        return self._open_new_feature("circular_pattern", {"count": DEFAULT_CIRCULAR_COUNT, "angle": 360})

    def insert_mirror(self) -> bool:
        return self._open_new_feature("mirror", {})

    def _set_point_placement(self, on: bool) -> None:
        """Hole form: clicks on a face add hole positions instead of selecting."""
        self.picker.point_placer = self.property_panel.place_hole_point if on else None

    def insert_reference_plane(self) -> bool:
        """插入 → 參考幾何 → 基準面: the form takes the current selection as its base."""
        kinds = [p.kind for p in self.selection.items()]
        plane_like = any(k in ("face", "datum_plane", "ref_plane") for k in kinds)
        if plane_like and any(k in ("edge", "ref_axis") for k in kinds):
            # a plane plus a line: tilt the plane about the line
            return self._open_new_feature("ref_plane", {"mode": "angle", "angle": DEFAULT_REFERENCE_ANGLE})
        return self._open_new_feature("ref_plane", {"offset": DEFAULT_REFERENCE_OFFSET})

    def insert_reference_axis(self) -> bool:
        """插入 → 參考幾何 → 基準軸: the mode follows what is selected."""
        picks = self.selection.items()
        kinds = [p.kind for p in picks]
        mode = "edge"
        if kinds.count("vertex") >= 2:
            mode = "points"
        elif kinds and kinds[-1] == "face" and self._is_round_face(picks[-1].index):
            mode = "surface"
        elif sum(k in ("face", "datum_plane", "ref_plane") for k in kinds) >= 2:
            mode = "planes"
        return self._open_new_feature("ref_axis", {"mode": mode})

    def _is_round_face(self, index: int) -> bool:
        shape = self.controller.display_shape
        if shape is None:
            return False
        try:
            return shape.Faces()[index].geomType() in ("CYLINDER", "CONE")
        except Exception:  # noqa: BLE001
            return False

    def _open_new_feature(self, type_name: str, initial: dict) -> bool:
        opened = self.property_panel.new_feature(type_name, initial)
        if opened:
            self.props_tabs.setCurrentWidget(self.property_panel)
            self.props_dock.raise_()
        return opened

    def _delete_selected(self) -> None:
        feature_id = self.feature_tree.selected_feature_id()
        if feature_id is not None:
            self.feature_tree.act_delete(feature_id)

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if not self.sketch_editor.request_close():
            event.ignore()
            return
        if not self.file_ui.confirm_discard():
            event.ignore()
            return
        self.save_layout()
        self.viewport.finalize()
        super().closeEvent(event)

    def open_ai_settings(self) -> None:
        # Imported on first use: showing the main window does not need the LLM package.
        from shincad.gui.ai_settings_dialog import AiSettingsDialog

        dialog = AiSettingsDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.statusBar().showMessage("AI 助手設定已儲存", 5000)
        dialog.deleteLater()

    def _about(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.about(self, "關於", f"ShinCAD {shincad.__version__}")
