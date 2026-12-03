"""組態管理員 (ConfigurationManager): the configurations of the open part, SolidWorks style.

A list of the part's configurations with the active one marked; double-click switches, the buttons (and the right-click
menu) add a copy of the active configuration, rename, delete and open the 設計表格. The description column is editable
(the BOM shows it). Everything goes through commands (``config_*``), so every action is one undo step.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.gui.document_controller import DocumentController
from shincad.gui.icons import icon

NAME_COLUMN, DESCRIPTION_COLUMN, OVERRIDE_COLUMN = 0, 1, 2
ACTIVE_MARK = "（使用中）"


def _ask_name(parent: QWidget, title: str, prompt: str, current: str) -> str | None:
    text, ok = QInputDialog.getText(parent, title, prompt, text=current)
    return text.strip() if ok else None


def _confirm_delete(parent: QWidget, name: str) -> bool:
    answer = QMessageBox.question(parent, "刪除組態", f"要刪除組態「{name}」嗎？（可以用復原找回）")
    return answer == QMessageBox.StandardButton.Yes


class ConfigurationManager(QWidget):
    """The 組態管理員 tab of the left pane."""

    def __init__(self, controller: DocumentController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        #: Replaceable for tests: ``(parent, title, prompt, current) -> text or None``.
        self.ask_name: Callable[[QWidget, str, str, str], str | None] = _ask_name
        #: Replaceable for tests: ``(parent, name) -> bool``.
        self.confirm_delete: Callable[[QWidget, str], bool] = _confirm_delete
        #: Replaceable for tests: opens the design table (the main window sets the real dialog).
        self.design_table_requested: Callable[[], object] | None = None
        self._refreshing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.header = QLabel()
        self.header.setWordWrap(True)
        layout.addWidget(self.header)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["組態", "說明", "覆寫"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(NAME_COLUMN, self.tree.header().ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(DESCRIPTION_COLUMN, self.tree.header().ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(OVERRIDE_COLUMN, self.tree.header().ResizeMode.ResizeToContents)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.currentItemChanged.connect(lambda *_: self._update_buttons())
        layout.addWidget(self.tree, 1)

        row = QHBoxLayout()
        self.add_button = QPushButton("新增組態")
        self.activate_button = QPushButton("切換")
        self.rename_button = QPushButton("重新命名")
        self.delete_button = QPushButton("刪除")
        for button in (self.add_button, self.activate_button, self.rename_button, self.delete_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.table_button = QPushButton("設計表格…")
        layout.addWidget(self.table_button)
        self.add_button.clicked.connect(lambda: self.act_add())
        self.activate_button.clicked.connect(lambda: self.act_activate())
        self.rename_button.clicked.connect(lambda: self.act_rename())
        self.delete_button.clicked.connect(lambda: self.act_delete())
        self.table_button.clicked.connect(self.open_design_table)
        self.hint = QLabel("按兩下組態名稱切換；在非預設組態改尺寸會問「此組態／所有組態」，右鍵特徵可壓縮或恢復壓縮。")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #7a7a7a;")
        layout.addWidget(self.hint)

        controller.changed.connect(self.refresh)
        controller.replaced.connect(self.refresh)
        self.refresh()

    # -- content ---------------------------------------------------------------------------------------------------

    def refresh(self) -> None:
        part = self.controller.part
        selected = self.selected_name()
        self._refreshing = True
        self.tree.clear()
        try:
            if part is None:
                self.header.setText("沒有零件")
            else:
                configs = part.configs
                self.header.setText(f"{part.name}　目前組態：<b>{configs.active}</b>（共 {len(configs.items)} 個）")
                bold = QFont(self.tree.font())
                bold.setBold(True)
                for config in configs.items:
                    active = config.name == configs.active
                    overrides = "" if config is configs.base else str(configs.override_items(config.name))
                    item = QTreeWidgetItem([config.name + (ACTIVE_MARK if active else ""), config.description, overrides])
                    item.setData(0, Qt.ItemDataRole.UserRole, config.name)
                    item.setIcon(0, icon("part"))
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                    item.setTextAlignment(OVERRIDE_COLUMN, Qt.AlignmentFlag.AlignRight)
                    if active:
                        item.setFont(0, bold)
                    if config is configs.base:
                        item.setToolTip(0, "預設組態：基準值；其他組態沒有覆寫的值會跟著它")
                    else:
                        item.setToolTip(OVERRIDE_COLUMN, "這個組態改過的值（尺寸、壓縮、材質…）的數量")
                    self.tree.addTopLevelItem(item)
                    if config.name == selected:
                        self.tree.setCurrentItem(item)
        finally:
            self._refreshing = False
        if self.tree.currentItem() is None and self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._update_buttons()

    def names(self) -> list[str]:
        return [self.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole) for i in range(self.tree.topLevelItemCount())]

    def labels(self) -> list[str]:
        return [self.tree.topLevelItem(i).text(NAME_COLUMN) for i in range(self.tree.topLevelItemCount())]

    def selected_name(self) -> str | None:
        item = self.tree.currentItem()
        return None if item is None else item.data(0, Qt.ItemDataRole.UserRole)

    def select(self, name: str) -> bool:
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if item.data(0, Qt.ItemDataRole.UserRole) == name:
                self.tree.setCurrentItem(item)
                return True
        return False

    def _update_buttons(self) -> None:
        part = self.controller.part
        name = self.selected_name()
        have = part is not None and name is not None
        self.add_button.setEnabled(part is not None)
        self.table_button.setEnabled(part is not None)
        self.activate_button.setEnabled(have and name != part.configs.active)
        self.rename_button.setEnabled(have)
        self.delete_button.setEnabled(have and name != part.configs.base.name and name != part.configs.active)

    # -- actions ---------------------------------------------------------------------------------------------------

    def _run(self, command: str, **params) -> bool:  # type: ignore[no-untyped-def]
        part_id = self.controller.part_id
        if part_id is None:
            return False
        return self.controller.execute(command, {"part_id": part_id, **params}).ok

    def _next_name(self) -> str:
        part = self.controller.part
        used = set(part.configs.names()) if part is not None else set()
        number = len(used)
        while f"組態{number}" in used:
            number += 1
        return f"組態{number}"

    def act_add(self, name: str | None = None) -> bool:
        """A copy of the active configuration, then switch to it (SolidWorks does the same after 新增組態)."""
        if self.controller.part is None:
            return False
        if name is None:
            name = self.ask_name(self, "新增組態", "新組態的名稱（複製目前使用中的組態）：", self._next_name())
        if not name:
            return False
        ok = self._run("config_add", name=name, activate=True)
        if ok:
            self.select(name)
        return ok

    def act_activate(self, name: str | None = None) -> bool:
        name = name or self.selected_name()
        return bool(name) and self._run("config_activate", name=name)

    def act_rename(self, name: str | None = None, new_name: str | None = None) -> bool:
        name = name or self.selected_name()
        if not name:
            return False
        if new_name is None:
            new_name = self.ask_name(self, "重新命名組態", "組態名稱：", name)
        if not new_name or new_name == name:
            return False
        return self._run("config_rename", name=name, new_name=new_name)

    def act_delete(self, name: str | None = None) -> bool:
        name = name or self.selected_name()
        if not name or not self.confirm_delete(self, name):
            return False
        return self._run("config_delete", name=name)

    def act_set_description(self, name: str, text: str) -> bool:
        return self._run("config_set_value", config=name, kind="description", value=text)

    def open_design_table(self) -> object:
        if self.design_table_requested is not None:
            return self.design_table_requested()
        return None

    # -- interaction -----------------------------------------------------------------------------------------------

    def _double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if column == NAME_COLUMN:
            self.act_activate(item.data(0, Qt.ItemDataRole.UserRole))

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._refreshing or column != DESCRIPTION_COLUMN:
            return
        self.act_set_description(item.data(0, Qt.ItemDataRole.UserRole), item.text(DESCRIPTION_COLUMN))

    def context_menu(self, name: str | None) -> QMenu:
        menu = QMenu(self)
        part = self.controller.part
        if name is not None and part is not None:
            activate = menu.addAction("切換到此組態", lambda: self.act_activate(name))
            activate.setEnabled(name != part.configs.active)
            menu.addAction("重新命名…", lambda: self.act_rename(name))
            delete = menu.addAction("刪除", lambda: self.act_delete(name))
            delete.setEnabled(name != part.configs.base.name and name != part.configs.active)
            menu.addSeparator()
        menu.addAction("新增組態（複製目前使用中）…", lambda: self.act_add())
        menu.addAction("設計表格…", self.open_design_table)
        return menu

    def _context_menu(self, pos) -> None:  # type: ignore[no-untyped-def]
        item = self.tree.itemAt(pos)
        name = None if item is None else item.data(0, Qt.ItemDataRole.UserRole)
        self.context_menu(name).exec(self.tree.viewport().mapToGlobal(pos))
