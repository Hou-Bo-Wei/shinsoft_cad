"""自訂 dialog (工具 → 自訂): keyboard shortcuts, the S-key toolbar and the mouse gestures.

Works on copies; ``shortcut_entries()``, ``s_toolbar_entries()`` and ``gesture_entries()`` give what to save when it is accepted.
"""

from __future__ import annotations

import copy
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.core.options import CONTEXTS, DEFAULT_GESTURES, DEFAULT_S_TOOLBAR, SystemOptions
from shincad.core.shortcuts import DIRECTION_LABELS, GESTURE_DIRECTIONS_8, canonical_sequence
from shincad.gui.shortcuts import ActionRegistry

__all__ = ["CustomizeDialog", "ask_take_over"]


def ask_take_over(parent: QWidget | None, sequence: str, owners: list[str]) -> bool:
    """「這個快速鍵已經指定給 …，要改指定嗎？」 (module level so tests can replace it)."""
    answer = QMessageBox.question(
        parent, "快速鍵重複", f"{sequence} 已經指定給「{'」、「'.join(owners)}」。\n要把它改指定給目前的指令嗎？（原本的指令會失去這個快速鍵）",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


class CustomizeDialog(QDialog):
    def __init__(self, registry: ActionRegistry, options: SystemOptions, contexts: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("customize_dialog")
        self.setWindowTitle("自訂")
        self.resize(760, 560)
        self.registry = registry
        self.contexts = [c for c in contexts if c in CONTEXTS]
        self.table = registry.table(options.shortcuts)
        self.toolbars = {c: options.s_toolbar_for(c) for c in self.contexts}
        self.gestures = {c: copy.deepcopy(options.gestures_for(c)) for c in self.contexts}
        self.confirm_take_over = lambda sequence, owners: ask_take_over(self, sequence, [registry.label(o) for o in owners])

        column = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_keyboard(), "鍵盤")
        self.tabs.addTab(self._build_s_toolbar(), "S 鍵快捷列")
        self.tabs.addTab(self._build_gestures(), "滑鼠手勢")
        column.addWidget(self.tabs)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("確定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)

    # -- 鍵盤 -------------------------------------------------------------------------------------

    def _build_keyboard(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜尋指令或快速鍵…")
        self.search.textChanged.connect(self._filter_commands)
        column.addWidget(self.search)
        self.command_tree = QTreeWidget()
        self.command_tree.setObjectName("command_tree")
        self.command_tree.setColumnCount(3)
        self.command_tree.setHeaderLabels(["指令", "類別", "快速鍵"])
        self.command_tree.setRootIsDecorated(False)
        self.command_tree.setSortingEnabled(True)
        self.command_tree.setColumnWidth(0, 260)
        self.command_tree.currentItemChanged.connect(self._command_selected)
        column.addWidget(self.command_tree, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("新快速鍵"))
        self.key_edit = QKeySequenceEdit()
        row.addWidget(self.key_edit, 1)
        self.assign_button = QPushButton("指定")
        self.clear_button = QPushButton("清除")
        self.reset_button = QPushButton("還原預設")
        self.reset_all_button = QPushButton("全部還原")
        for button in (self.assign_button, self.clear_button, self.reset_button, self.reset_all_button):
            row.addWidget(button)
        column.addLayout(row)
        self.key_message = QLabel("")
        self.key_message.setStyleSheet("color: #b3261e;")
        column.addWidget(self.key_message)
        self.assign_button.clicked.connect(lambda: self.assign_current())
        self.clear_button.clicked.connect(lambda: self.clear_current())
        self.reset_button.clicked.connect(lambda: self.reset_current())
        self.reset_all_button.clicked.connect(lambda: self.reset_all())
        self._fill_commands()
        return page

    def _fill_commands(self) -> None:
        current = self.current_command()
        self.command_tree.setSortingEnabled(False)
        self.command_tree.clear()
        for action_id in self.registry.ids():
            item = QTreeWidgetItem([self.registry.label(action_id), self.registry.categories.get(action_id, ""), ", ".join(self.table.sequences(action_id))])
            item.setData(0, Qt.ItemDataRole.UserRole, action_id)
            if self.table.is_custom(action_id):
                font = item.font(2)
                font.setBold(True)
                item.setFont(2, font)
            self.command_tree.addTopLevelItem(item)
        self.command_tree.setSortingEnabled(True)
        self.command_tree.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        self._filter_commands(self.search.text())
        if current:
            self.select_command(current)

    def _filter_commands(self, text: str) -> None:
        needle = text.strip().lower()
        for index in range(self.command_tree.topLevelItemCount()):
            item = self.command_tree.topLevelItem(index)
            item.setHidden(bool(needle) and not any(needle in item.text(c).lower() for c in range(3)))

    def current_command(self) -> str:
        item = self.command_tree.currentItem()
        return str(item.data(0, Qt.ItemDataRole.UserRole)) if item is not None else ""

    def select_command(self, action_id: str) -> bool:
        for index in range(self.command_tree.topLevelItemCount()):
            item = self.command_tree.topLevelItem(index)
            if item.data(0, Qt.ItemDataRole.UserRole) == action_id:
                self.command_tree.setCurrentItem(item)
                return True
        return False

    def _command_selected(self, *_args: Any) -> None:
        self.key_message.setText("")
        self.key_edit.clear()

    def assign_current(self, sequence: str | None = None) -> bool:
        """Give the selected command ``sequence`` (the key box's content by default); asks before taking a key from another command."""
        action_id = self.current_command()
        if not action_id:
            self.key_message.setText("請先在清單中選一個指令")
            return False
        text = sequence if sequence is not None else self.key_edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        try:
            canonical = canonical_sequence(text)
        except ValueError as exc:
            self.key_message.setText(str(exc))
            return False
        if not canonical:
            self.key_message.setText("請先按下新的快速鍵")
            return False
        owners = self.table.conflicts(action_id, canonical)
        if owners and not self.confirm_take_over(canonical, owners):
            self.key_message.setText(f"{canonical} 已指定給「{'」、「'.join(self.registry.label(o) for o in owners)}」，沒有變更")
            return False
        self.table.assign(action_id, canonical, take_over=True)
        self.key_message.setText("")
        self._fill_commands()
        return True

    def clear_current(self) -> None:
        action_id = self.current_command()
        if action_id:
            self.table.clear(action_id)
            self._fill_commands()

    def reset_current(self) -> None:
        action_id = self.current_command()
        if action_id:
            self.table.reset(action_id)
            self._fill_commands()

    def reset_all(self) -> None:
        self.table.reset()
        self._fill_commands()

    def shortcut_entries(self) -> dict[str, list[str]]:
        return self.table.custom_entries()

    # -- S 鍵快捷列 ------------------------------------------------------------------------------------

    def _build_s_toolbar(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        form = QFormLayout()
        self.s_context = QComboBox()
        for context in self.contexts:
            self.s_context.addItem(CONTEXTS[context], context)
        form.addRow("情境", self.s_context)
        column.addLayout(form)
        lists = QHBoxLayout()
        left, right = QVBoxLayout(), QVBoxLayout()
        left.addWidget(QLabel("快捷列上的指令（依序）"))
        self.s_list = QListWidget()
        self.s_list.setObjectName("s_list")
        left.addWidget(self.s_list, 1)
        right.addWidget(QLabel("可加入的指令"))
        self.s_search = QLineEdit()
        self.s_search.setPlaceholderText("搜尋…")
        self.s_available = QListWidget()
        self.s_available.setObjectName("s_available")
        right.addWidget(self.s_search)
        right.addWidget(self.s_available, 1)
        lists.addLayout(left, 1)
        lists.addLayout(right, 1)
        column.addLayout(lists, 1)
        row = QHBoxLayout()
        self.s_add = QPushButton("加入 →")
        self.s_remove = QPushButton("移除")
        self.s_up = QPushButton("上移")
        self.s_down = QPushButton("下移")
        self.s_reset = QPushButton("還原預設")
        for button in (self.s_add, self.s_remove, self.s_up, self.s_down, self.s_reset):
            row.addWidget(button)
        column.addLayout(row)
        self.s_context.currentIndexChanged.connect(lambda _i: self._fill_s_lists())
        self.s_search.textChanged.connect(lambda _t: self._fill_s_available())
        self.s_add.clicked.connect(lambda: self.s_add_selected())
        self.s_remove.clicked.connect(lambda: self.s_remove_selected())
        self.s_up.clicked.connect(lambda: self.s_move(-1))
        self.s_down.clicked.connect(lambda: self.s_move(1))
        self.s_reset.clicked.connect(lambda: self.s_reset_context())
        self._fill_s_lists()
        return page

    def s_current_context(self) -> str:
        return str(self.s_context.currentData() or "")

    def _fill_s_lists(self) -> None:
        context = self.s_current_context()
        self.s_list.clear()
        for action_id in self.toolbars.get(context, []):
            item = QListWidgetItem(self.registry.label(action_id) if action_id in self.registry.actions else f"{action_id}（此視窗沒有）")
            item.setData(Qt.ItemDataRole.UserRole, action_id)
            self.s_list.addItem(item)
        self._fill_s_available()

    def _fill_s_available(self) -> None:
        self.s_available.clear()
        needle = self.s_search.text().strip().lower()
        used = set(self.toolbars.get(self.s_current_context(), []))
        for action_id in self.registry.ids():
            label = self.registry.label(action_id)
            if action_id in used or (needle and needle not in label.lower() and needle not in action_id.lower()):
                continue
            item = QListWidgetItem(f"{label}　〔{self.registry.categories.get(action_id, '')}〕")
            item.setData(Qt.ItemDataRole.UserRole, action_id)
            self.s_available.addItem(item)

    def s_add_selected(self, action_id: str | None = None) -> None:
        context = self.s_current_context()
        if action_id is None:
            item = self.s_available.currentItem()
            action_id = str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else ""
        if action_id and action_id not in self.toolbars[context]:
            self.toolbars[context].append(action_id)
            self._fill_s_lists()

    def s_remove_selected(self) -> None:
        item = self.s_list.currentItem()
        if item is not None:
            self.toolbars[self.s_current_context()].remove(str(item.data(Qt.ItemDataRole.UserRole)))
            self._fill_s_lists()

    def s_move(self, step: int) -> None:
        context = self.s_current_context()
        row = self.s_list.currentRow()
        items = self.toolbars[context]
        target = row + step
        if 0 <= row < len(items) and 0 <= target < len(items):
            items[row], items[target] = items[target], items[row]
            self._fill_s_lists()
            self.s_list.setCurrentRow(target)

    def s_reset_context(self) -> None:
        context = self.s_current_context()
        self.toolbars[context] = list(DEFAULT_S_TOOLBAR.get(context, []))
        self._fill_s_lists()

    def s_toolbar_entries(self) -> dict[str, list[str]]:
        return {c: list(ids) for c, ids in self.toolbars.items() if ids != DEFAULT_S_TOOLBAR.get(c, [])}

    # -- 滑鼠手勢 --------------------------------------------------------------------------------------

    def _build_gestures(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        form = QFormLayout()
        self.g_context = QComboBox()
        for context in self.contexts:
            self.g_context.addItem(CONTEXTS[context], context)
        form.addRow("情境", self.g_context)
        mode_row = QHBoxLayout()
        self.g_mode4 = QRadioButton("4 個方向")
        self.g_mode8 = QRadioButton("8 個方向")
        mode_row.addWidget(self.g_mode4)
        mode_row.addWidget(self.g_mode8)
        mode_row.addStretch(1)
        holder = QWidget()
        holder.setLayout(mode_row)
        form.addRow("手勢數量", holder)
        column.addLayout(form)
        hint = QLabel("在圖形區按住滑鼠右鍵拖曳，放開時執行該方向的指令（短按右鍵仍是快顯功能表）。")
        hint.setWordWrap(True)
        column.addWidget(hint)
        self.g_combos: dict[str, QComboBox] = {}
        grid = QFormLayout()
        for direction in GESTURE_DIRECTIONS_8:
            combo = QComboBox()
            combo.setObjectName(f"gesture_{direction}")
            self.g_combos[direction] = combo
            grid.addRow(f"往{DIRECTION_LABELS[direction]}", combo)
            combo.activated.connect(lambda _i, d=direction: self._gesture_chosen(d))
        column.addLayout(grid)
        column.addStretch(1)
        self.g_reset = QPushButton("還原預設")
        column.addWidget(self.g_reset)
        self.g_context.currentIndexChanged.connect(lambda _i: self._fill_gestures())
        self.g_mode4.toggled.connect(lambda _on: self._mode_changed())
        self.g_reset.clicked.connect(lambda: self.g_reset_context())
        self._fill_gestures()
        return page

    def g_current_context(self) -> str:
        return str(self.g_context.currentData() or "")

    def _fill_gestures(self) -> None:
        context = self.g_current_context()
        entry = self.gestures.get(context, {"mode": 4, "bindings": {}})
        self.g_mode4.blockSignals(True)
        self.g_mode4.setChecked(entry["mode"] == 4)
        self.g_mode8.setChecked(entry["mode"] == 8)
        self.g_mode4.blockSignals(False)
        for direction, combo in self.g_combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("（無）", "")
            for action_id in self.registry.ids():
                combo.addItem(self.registry.label(action_id), action_id)
            wanted = entry["bindings"].get(direction, "")
            index = combo.findData(wanted)
            combo.setCurrentIndex(index if index >= 0 else 0)
            combo.blockSignals(False)
        self._refresh_gesture_rows()

    def _refresh_gesture_rows(self) -> None:
        eight = self.g_mode8.isChecked()
        for direction, combo in self.g_combos.items():
            combo.setEnabled(eight or direction in ("up", "right", "down", "left"))

    def _mode_changed(self) -> None:
        context = self.g_current_context()
        if context:
            self.gestures[context]["mode"] = 8 if self.g_mode8.isChecked() else 4
        self._refresh_gesture_rows()

    def _gesture_chosen(self, direction: str) -> None:
        context = self.g_current_context()
        self.gestures[context]["bindings"][direction] = self.g_combos[direction].currentData() or ""

    def g_reset_context(self) -> None:
        context = self.g_current_context()
        self.gestures[context] = copy.deepcopy(DEFAULT_GESTURES.get(context, {"mode": 4, "bindings": {}}))
        self._fill_gestures()

    def gesture_entries(self) -> dict[str, dict[str, Any]]:
        return {c: copy.deepcopy(e) for c, e in self.gestures.items() if e != DEFAULT_GESTURES.get(c, {"mode": 4, "bindings": {}})}
