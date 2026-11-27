"""Main window: menus, status bar, dock panels, 3D viewport.

Mostly wiring: the document lives in ``DocumentController``, file dialogs in
``FileUi``, and the docks are ``FeatureTree``, ``PropertyPanel`` and ``ParamTable``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QDockWidget,
    QMainWindow,
    QTabWidget,
    QTextEdit,
    QToolBar,
    QWidget,
)

import shincad
from shincad.gui.camera import VIEW_LABELS, STANDARD_VIEWS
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


class MainWindow(QMainWindow):
    """Top-level window with menus, docks and the 3D viewport."""

    def __init__(self) -> None:
        super().__init__()
        self.resize(1280, 800)
        self.controller = DocumentController(self)
        self.file_ui = FileUi(self, self.controller)
        self.file_ui.notify = lambda text: self.statusBar().showMessage(text, 5000)
        self._rebuild_error_shown = False
        self.selection = SelectionModel(self)
        self._build_central()
        self._build_docks()
        self._build_menus()
        self._build_toolbar()
        self.viewport_sync = ViewportSync(self.controller, self.viewport)
        self.picker = ModelPicker(self.viewport, self.selection, self.viewport_sync)
        self.viewport_sync.after_update.append(self.picker.refresh)
        self.picker.refresh()
        self.selection_sync = SelectionTreeSync(self.selection, self.feature_tree, self.controller)
        self.sketch_editor = SketchEditor(self)
        self._connect_signals()
        self.statusBar().showMessage("就緒")
        self._refresh_state()

    def _build_central(self) -> None:
        self.viewport = ViewportWidget(self)
        self.setCentralWidget(self.viewport)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("檔案")
        self.new_action = self._add_enabled(file_menu, "新建", self.file_ui.new)
        self.new_action.setShortcut(QKeySequence.StandardKey.New)
        self.open_action = self._add_enabled(file_menu, "開啟…", self.file_ui.open)
        self.open_action.setShortcut(QKeySequence.StandardKey.Open)
        self.save_action = self._add_enabled(file_menu, "儲存", self.file_ui.save)
        self.save_action.setShortcut(QKeySequence.StandardKey.Save)
        self.save_as_action = self._add_enabled(file_menu, "另存新檔…", self.file_ui.save_as)
        self.save_as_action.setShortcut("Ctrl+Shift+S")
        file_menu.addSeparator()
        self.export_action = self._add_enabled(file_menu, "匯出…", self.file_ui.export)
        file_menu.addSeparator()
        self._add_enabled(file_menu, "離開", self.close)

        edit_menu = self.menuBar().addMenu("編輯")
        self.undo_action = self._add_enabled(edit_menu, "復原", self.controller.undo)
        self.undo_action.setShortcut("Ctrl+Z")
        self.redo_action = self._add_enabled(edit_menu, "重做", self.controller.redo)
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        edit_menu.addSeparator()
        self.delete_action = self._add_enabled(edit_menu, "刪除特徵", self._delete_selected)

        view_menu = self.menuBar().addMenu("檢視")
        fit_action = self._add_enabled(view_menu, "適合視窗", self._fit_all)
        fit_action.setShortcut("F")
        standard_menu = view_menu.addMenu("標準視角")
        self.standard_view_actions: dict[str, QAction] = {}
        for name in STANDARD_VIEWS:
            action = self._add_enabled(
                standard_menu, VIEW_LABELS[name], lambda checked=False, n=name: self.viewport.set_view(n)
            )
            action.setShortcut(VIEW_SHORTCUTS[name])
            self.standard_view_actions[name] = action
        self._add_enabled(view_menu, "等角視圖", self.viewport.iso_view)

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
        self.sketch_action = self._add_enabled(insert_menu, "草圖", lambda: self.sketch_editor.insert_sketch())
        self.extrude_boss_action = self._add_enabled(
            insert_menu, "伸長填料", lambda: self.insert_extrude("add")
        )
        self.extrude_cut_action = self._add_enabled(
            insert_menu, "伸長除料", lambda: self.insert_extrude("cut")
        )
        reference_menu = insert_menu.addMenu("參考幾何")
        self.ref_plane_action = self._add_enabled(reference_menu, "基準面…", self.insert_reference_plane)
        self.ref_axis_action = self._add_enabled(reference_menu, "基準軸…", self.insert_reference_axis)

        tools_menu = self.menuBar().addMenu("工具")
        self.ai_settings_action = self._add_enabled(
            tools_menu, "AI 助手設定…", self.open_ai_settings
        )

        help_menu = self.menuBar().addMenu("說明")
        self._add_enabled(help_menu, "關於", self._about)

    def _add_enabled(self, menu, text: str, slot) -> QAction:
        action = QAction(text, self)
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

    def _build_toolbar(self) -> None:
        self.insert_toolbar = QToolBar("插入", self)
        self.insert_toolbar.setObjectName("插入")
        for action in (self.sketch_action, self.extrude_boss_action, self.extrude_cut_action):
            self.insert_toolbar.addAction(action)
        self.addToolBar(self.insert_toolbar)

    def _build_docks(self) -> None:
        self.feature_tree = FeatureTree(self.controller)
        self.tree_dock = self._add_dock("特徵樹", self.feature_tree, Qt.DockWidgetArea.LeftDockWidgetArea)

        self.property_panel = PropertyPanel(self.controller)
        self.property_panel.set_selection_model(self.selection)
        self.param_table = ParamTable(self.controller)
        self.props_tabs = QTabWidget()
        self.props_tabs.addTab(self.property_panel, "屬性")
        self.props_tabs.addTab(self.param_table, "參數")
        self.props_dock = self._add_dock("屬性", self.props_tabs, Qt.DockWidgetArea.RightDockWidgetArea)

        chat = QTextEdit()
        chat.setReadOnly(True)
        chat.setPlainText("對話助手將在後續版本提供")
        self.chat_dock = self._add_dock("對話助手", chat, Qt.DockWidgetArea.RightDockWidgetArea)
        self.splitDockWidget(self.props_dock, self.chat_dock, Qt.Orientation.Vertical)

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
        self.sketch_editor.mode_changed.connect(lambda active: self.picker.set_enabled(not active))
        self.controller.view_changed.connect(self._sync_visibility_actions)
        self._sync_visibility_actions()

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
                self.ref_plane_action, self.ref_axis_action,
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
        self.delete_action.setEnabled(selected is not None)
        self.export_action.setEnabled(controller.part is not None)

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
        part = self.controller.part
        if part is None or part.shape is None:
            return False
        try:
            return part.shape.Faces()[index].geomType() in ("CYLINDER", "CONE")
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
