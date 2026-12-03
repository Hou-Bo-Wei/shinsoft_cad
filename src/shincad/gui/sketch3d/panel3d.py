"""PropertyManager page of the 3D sketch: tools, the cursor plane, relations, solver status and a point's coordinates."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.gui.icons import icon
from shincad.gui.sketch3d.render3d import PLANE_NAMES
from shincad.sketch3d.model import CONSTRAINT3_SPECS

__all__ = ["Sketch3DPanel", "TOOL_ORDER", "TOOL_TEXT"]

#: Tools of the 3D sketch: key -> (button text, tip)
TOOL_TEXT = {
    "select": ("選取", "選取、拖曳點；Ctrl 加選；Delete 刪除"),
    "line": ("直線", "連續畫線：點一下放起點，再點放終點；游標貼近點會自動接合，貼近軸向會自動加上沿 X／Y／Z；雙擊或 Esc 結束"),
    "arc": ("三點圓弧", "依序點起點、終點與圓弧上的一點"),
    "spline": ("雲形線", "依序點選通過的點，雙擊或 Enter 完成"),
    "point": ("點", "放一個點"),
    "dimension": ("尺寸", "點一條直線標長度，或依序點兩個點標距離"),
}
TOOL_ORDER = tuple(TOOL_TEXT)
#: Relations offered for the selection (the key is the constraint type; dimensions ask for a value).
RELATION_ORDER = (
    "along_x", "along_y", "along_z", "parallel", "perpendicular", "coincident", "equal", "fixed",
    "length", "distance", "coord_x", "coord_y", "coord_z",
)


class Sketch3DPanel(QWidget):
    """Buttons and lists of the 3D sketch editor; it only emits signals, the editor does the work."""

    tool_chosen = Signal(str)
    plane_chosen = Signal(int)
    relation_chosen = Signal(str)
    constraint_deleted = Signal(str)
    constraint_edit = Signal(str)
    point_edited = Signal(float, float, float)
    confirm_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(28, 28)
        self.icon_label.setScaledContents(True)
        self.icon_label.setPixmap(icon("sketch3d").pixmap(28, 28))
        header.addWidget(self.icon_label)
        self.title_label = QLabel("3D 草圖")
        self.title_label.setStyleSheet("font-weight: bold;")
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.title_label, 1)
        self.confirm_button = self._header_button("confirm", "確認（Ctrl+Enter）", self.confirm_requested)
        self.cancel_button = self._header_button("cancel", "取消", self.cancel_requested)
        header.addWidget(self.confirm_button)
        header.addWidget(self.cancel_button)
        layout.addLayout(header)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        tools = QGroupBox("工具")
        grid = QGridLayout(tools)
        self.tool_buttons: dict[str, QToolButton] = {}
        for index, key in enumerate(TOOL_ORDER):
            text, tip = TOOL_TEXT[key]
            button = QToolButton()
            button.setText(text)
            button.setToolTip(tip)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setIconSize(QSize(18, 18))
            icon_name = {"select": "select", "line": "line", "arc": "arc_3pt", "spline": "spline", "point": "point", "dimension": "dimension"}[key]
            button.setIcon(icon(icon_name))
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _checked=False, k=key: self.tool_chosen.emit(k))
            self.tool_buttons[key] = button
            grid.addWidget(button, index // 2, index % 2)
        layout.addWidget(tools)
        self.prompt_label = QLabel("")
        self.prompt_label.setWordWrap(True)
        layout.addWidget(self.prompt_label)

        plane_box = QGroupBox("游標所在平面（Tab 切換）")
        plane_row = QHBoxLayout(plane_box)
        self.plane_buttons: list[QPushButton] = []
        for index, name in enumerate(PLANE_NAMES):
            button = QPushButton(f"{name} 平面")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.clicked.connect(lambda _checked=False, i=index: self.plane_chosen.emit(i))
            self.plane_buttons.append(button)
            plane_row.addWidget(button)
        layout.addWidget(plane_box)

        self.relations_box = QGroupBox("加入限制條件")
        relations_grid = QGridLayout(self.relations_box)
        self.relation_buttons: dict[str, QPushButton] = {}
        for index, key in enumerate(RELATION_ORDER):
            button = QPushButton(CONSTRAINT3_SPECS[key].label)
            button.setToolTip(CONSTRAINT3_SPECS[key].description)
            button.setEnabled(False)
            button.clicked.connect(lambda _checked=False, k=key: self.relation_chosen.emit(k))
            self.relation_buttons[key] = button
            relations_grid.addWidget(button, index // 3, index % 3)
        layout.addWidget(self.relations_box)

        self.coord_box = QGroupBox("選取的點")
        coord_row = QHBoxLayout(self.coord_box)
        self.coord_edits: list[QLineEdit] = []
        for axis in "XYZ":
            coord_row.addWidget(QLabel(axis))
            edit = QLineEdit()
            edit.setMinimumWidth(40)
            edit.editingFinished.connect(self._coords_entered)
            self.coord_edits.append(edit)
            coord_row.addWidget(edit)
        self.coord_box.setVisible(False)
        layout.addWidget(self.coord_box)

        list_box = QGroupBox("目前的限制條件")
        list_layout = QVBoxLayout(list_box)
        self.constraint_list = QListWidget()
        self.constraint_list.setToolTip("雙擊尺寸可修改數值；選一項後按 Delete 或下面的按鈕刪除")
        self.constraint_list.itemDoubleClicked.connect(self._double_clicked)
        list_layout.addWidget(self.constraint_list)
        self.delete_button = QPushButton("刪除所選限制條件")
        self.delete_button.clicked.connect(self._delete_clicked)
        list_layout.addWidget(self.delete_button)
        layout.addWidget(list_box)
        layout.addStretch(1)

    # -- helpers ----------------------------------------------------------------------------------

    def _header_button(self, icon_name: str, tip: str, signal: Signal) -> QToolButton:
        button = QToolButton(self)
        button.setIcon(icon(icon_name))
        button.setIconSize(QSize(24, 24))
        button.setAutoRaise(True)
        button.setToolTip(tip)
        button.clicked.connect(lambda: signal.emit())
        return button

    def _coords_entered(self) -> None:
        try:
            values = [float(edit.text()) for edit in self.coord_edits]
        except ValueError:
            return
        self.point_edited.emit(*values)

    def _double_clicked(self, item: QListWidgetItem) -> None:
        self.constraint_edit.emit(item.data(Qt.ItemDataRole.UserRole))

    def _delete_clicked(self) -> None:
        item = self.constraint_list.currentItem()
        if item is not None:
            self.constraint_deleted.emit(item.data(Qt.ItemDataRole.UserRole))

    # -- state ------------------------------------------------------------------------------------

    def set_tool(self, key: str) -> None:
        button = self.tool_buttons.get(key)
        if button is not None:
            button.setChecked(True)

    def set_plane(self, index: int) -> None:
        self.plane_buttons[index].setChecked(True)

    def set_prompt(self, text: str) -> None:
        self.prompt_label.setText(text)

    def set_status(self, text: str, state: str) -> None:
        """``state``: ok (fully defined), under (free degrees of freedom), bad (conflict), empty."""
        color = {"ok": "#1b7f3b", "under": "#1a4fa0", "bad": "#c0392b", "empty": "#777777"}.get(state, "#000000")
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color};")

    def enable_relations(self, enabled: set[str]) -> None:
        for key, button in self.relation_buttons.items():
            button.setEnabled(key in enabled)

    def set_constraints(self, rows: list[tuple[str, str]], conflicting: set[str]) -> None:
        """``rows``: (constraint id, display text)."""
        current = self.constraint_list.currentItem().data(Qt.ItemDataRole.UserRole) if self.constraint_list.currentItem() else None
        self.constraint_list.clear()
        for constraint_id, text in rows:
            item = QListWidgetItem(("⚠ " if constraint_id in conflicting else "") + text)
            item.setData(Qt.ItemDataRole.UserRole, constraint_id)
            self.constraint_list.addItem(item)
            if constraint_id == current:
                self.constraint_list.setCurrentItem(item)

    def set_point_coordinates(self, xyz: tuple[float, float, float] | None) -> None:
        self.coord_box.setVisible(xyz is not None)
        if xyz is None:
            return
        for edit, value in zip(self.coord_edits, xyz):
            if not edit.hasFocus():
                edit.setText(f"{value:.3f}".rstrip("0").rstrip("."))
