"""Window glue of the part configurations: the 組態管理員 tab, the 設計表格 dialog and its 插入 menu entry."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialog, QMainWindow

from shincad.gui.actions import make_action
from shincad.gui.configuration_manager import ConfigurationManager
from shincad.gui.design_table_dialog import DesignTableDialog
from shincad.gui.document_controller import DocumentController

__all__ = ["ConfigurationTools"]


class ConfigurationTools(QObject):
    """Owns the ConfigurationManager widget and opens the design table."""

    def __init__(self, window: QMainWindow, controller: DocumentController) -> None:
        super().__init__(window)
        self.window = window
        self.controller = controller
        self.manager = ConfigurationManager(controller)
        self.manager.design_table_requested = self.open_design_table
        #: Replaceable for tests: ``(dialog)`` runs it instead of ``exec()``.
        self.run_dialog: Callable[[QDialog], object] = lambda dialog: dialog.exec()
        self.design_table_action: QAction = make_action(
            window, "設計表格…", "bom", "用表格一次編輯所有組態：每列一個組態，每欄是參數、尺寸、壓縮或材質", self.open_design_table
        )

    def add_to_menu(self, menu) -> None:  # type: ignore[no-untyped-def]
        menu.addSeparator()
        menu.addAction(self.design_table_action)

    def refresh_state(self) -> None:
        window = self.window
        frozen = bool(getattr(window, "sketch_editor", None) is not None and window.sketch_editor.active) or self.controller.locked
        self.manager.setEnabled(not frozen)
        self.design_table_action.setEnabled(self.controller.part is not None and not frozen)

    def open_design_table(self) -> bool:
        if self.controller.part is None:
            return False
        dialog = DesignTableDialog(self.controller, self.window)
        try:
            self.run_dialog(dialog)
        finally:
            dialog.deleteLater()
        return True
