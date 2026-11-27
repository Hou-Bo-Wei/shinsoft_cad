"""Main window: menus, status bar, dock panels, 3D viewport."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDialog,
    QDockWidget,
    QLabel,
    QMainWindow,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

import shincad
from shincad.app import show_demo_box
from shincad.gui.camera import VIEW_LABELS, STANDARD_VIEWS
from shincad.gui.viewport import ViewportWidget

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
        self.setWindowTitle("ShinCAD")
        self.resize(1280, 800)
        self._build_central()
        self._build_menus()
        self._build_docks()
        self.statusBar().showMessage("就緒")
        show_demo_box(self.viewport.scene)
        self.viewport.render()

    def _build_central(self) -> None:
        self.viewport = ViewportWidget(self)
        self.setCentralWidget(self.viewport)

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("檔案")
        self._add_disabled(file_menu, "新建")
        self._add_disabled(file_menu, "開啟…")
        self._add_disabled(file_menu, "儲存")
        self._add_enabled(file_menu, "離開", self.close)

        edit_menu = self.menuBar().addMenu("編輯")
        self._add_disabled(edit_menu, "復原")
        self._add_disabled(edit_menu, "重做")

        view_menu = self.menuBar().addMenu("檢視")
        fit_action = self._add_enabled(view_menu, "適合視窗", self.viewport.fit_all)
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

        self.datum_actions: dict[str, QAction] = {}
        datum_labels = (
            ("origin", "顯示原點"),
            ("planes", "顯示基準面"),
            ("axes", "顯示座標軸（模型空間）"),
        )
        for kind, label in datum_labels:
            action = self._add_enabled(
                view_menu,
                label,
                lambda checked=False, k=kind: self.viewport.set_datum_visible(k, checked),
            )
            action.setCheckable(True)
            action.setChecked(True)
            self.datum_actions[kind] = action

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

    def _add_disabled(self, menu, text: str) -> None:
        action = QAction(text, self)
        action.setEnabled(False)
        menu.addAction(action)

    def _build_docks(self) -> None:
        tree = QTreeWidget()
        tree.setHeaderHidden(True)
        QTreeWidgetItem(tree, ["零件1"])
        self.tree_dock = self._add_dock("特徵樹", tree, Qt.DockWidgetArea.LeftDockWidgetArea)

        props = QWidget()
        layout = QVBoxLayout(props)
        layout.addWidget(QLabel("屬性將在後續版本提供"))
        layout.addStretch(1)
        self.props_dock = self._add_dock("屬性", props, Qt.DockWidgetArea.RightDockWidgetArea)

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

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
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
