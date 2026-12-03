"""量測 panel: SolidWorks' floating Measure window, compact and non-blocking.

Toolbar rows (arc / circle condition, units and precision, XYZ legs, point to point, projection), the list of what is
measured, the full result text (copyable) and the history of earlier measurements. The window never takes the
mouse from the graphics area: clicks there add or remove items and the graphics show the dimensions.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from shincad.gui.measure_format import DEFAULT_DECIMALS, UNIT_CHOICES
from shincad.kernel.analysis_measure import CONDITIONS

CONDITION_TIPS = {
    "min": "兩個項目最靠近的兩點（圓與圓柱依其外形）",
    "center": "圓、圓柱、球以圓心（軸）計算",
    "max": "兩個項目最遠的兩點",
}
PROJECTIONS = (("none", "無"), ("screen", "螢幕"), ("face", "選取的面…"))
HINT = "在圖形區點選面、邊、頂點或基準面（不必按 Ctrl）；再點一次已選的項目可移除，點空白處清除。"
HINT_POINTS = "點對點：在模型表面（或頂點、邊上）連續點兩下，量測任意兩點的距離。"


class MeasurePanel(QDialog):
    """Non-modal tool window of the 量測 tool; it only shows state and reports the user's choices."""

    #: The condition, units, precision, XYZ legs or projection changed (the tool measures again).
    settings_changed = Signal()
    #: 點對點 was switched.
    point_mode_changed = Signal(bool)
    #: 投影於 was changed to ``none`` / ``screen`` / ``face``.
    projection_changed = Signal(str)
    #: The list row to remove / 清除 was pressed.
    remove_requested = Signal(int)
    clear_requested = Signal()
    #: The window was closed (the tool ends).
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("measure_panel")
        self.setWindowTitle("量測")
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        layout.setSpacing(5)
        self.hint = QLabel(HINT)
        self.hint.setWordWrap(True)
        self.hint.setObjectName("measure_hint")
        layout.addWidget(self.hint)

        row = QHBoxLayout()
        row.addWidget(QLabel("圓弧／圓："))
        self.condition_box = QComboBox()
        self.condition_box.setObjectName("measure_condition")
        for key, text in CONDITIONS.items():
            self.condition_box.addItem(text, key)
            self.condition_box.setItemData(self.condition_box.count() - 1, CONDITION_TIPS[key], Qt.ItemDataRole.ToolTipRole)
        self.condition_box.setToolTip("兩個項目的距離怎麼算：最短、圓心（軸）到圓心（軸）或最長")
        row.addWidget(self.condition_box, 1)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("單位："))
        self.unit_box = QComboBox()
        self.unit_box.setObjectName("measure_units")
        self.unit_box.addItem("文件單位", None)
        for unit in UNIT_CHOICES:
            self.unit_box.addItem(unit, unit)
        row.addWidget(self.unit_box)
        row.addWidget(QLabel("小數位："))
        self.decimals_spin = QSpinBox()
        self.decimals_spin.setObjectName("measure_decimals")
        self.decimals_spin.setRange(0, 8)
        self.decimals_spin.setValue(DEFAULT_DECIMALS)
        row.addWidget(self.decimals_spin)
        row.addStretch(1)
        layout.addLayout(row)

        row = QHBoxLayout()
        self.xyz_check = QCheckBox("顯示 XYZ 量測")
        self.xyz_check.setObjectName("measure_xyz")
        self.xyz_check.setToolTip("在圖形區畫出 ΔX（紅）、ΔY（綠）、ΔZ（藍）三段並標出各自的長度")
        self.point_check = QCheckBox("點對點")
        self.point_check.setObjectName("measure_point_mode")
        self.point_check.setToolTip("量測模型上任意兩個點（頂點、邊上的點或面上的點）之間的距離")
        row.addWidget(self.xyz_check)
        row.addWidget(self.point_check)
        row.addStretch(1)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("投影於："))
        self.projection_box = QComboBox()
        self.projection_box.setObjectName("measure_projection")
        for key, text in PROJECTIONS:
            self.projection_box.addItem(text, key)
        self.projection_box.setToolTip("把兩點的距離投影到螢幕平面或所選的平面上量測")
        row.addWidget(self.projection_box, 1)
        layout.addLayout(row)

        layout.addWidget(QLabel("量測項目："))
        self.items = QListWidget()
        self.items.setObjectName("measure_list")
        self.items.setMaximumHeight(84)
        layout.addWidget(self.items)
        row = QHBoxLayout()
        self.remove_button = QPushButton("移除所選")
        self.remove_button.setObjectName("measure_remove")
        self.clear_button = QPushButton("清除")
        self.clear_button.setObjectName("measure_clear")
        row.addWidget(self.remove_button)
        row.addWidget(self.clear_button)
        row.addStretch(1)
        layout.addLayout(row)

        self.report = QPlainTextEdit()
        self.report.setObjectName("measure_text")
        self.report.setReadOnly(True)
        self.report.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.report.setMinimumHeight(150)
        layout.addWidget(self.report, 1)

        self.history_button = QPushButton("量測歷程")
        self.history_button.setObjectName("measure_history_button")
        self.history_button.setCheckable(True)
        self.history = QListWidget()
        self.history.setObjectName("measure_history")
        self.history.setMaximumHeight(110)
        self.history.hide()
        row = QHBoxLayout()
        copy = QPushButton("複製")
        copy.setObjectName("measure_copy")
        copy.clicked.connect(self.copy_text)
        close = QPushButton("關閉")
        close.setObjectName("measure_close")
        close.clicked.connect(self.close)
        row.addWidget(self.history_button)
        row.addStretch(1)
        row.addWidget(copy)
        row.addWidget(close)
        layout.addLayout(row)
        layout.addWidget(self.history)

        self.condition_box.currentIndexChanged.connect(lambda _i: self.settings_changed.emit())
        self.unit_box.currentIndexChanged.connect(lambda _i: self.settings_changed.emit())
        self.decimals_spin.valueChanged.connect(lambda _v: self.settings_changed.emit())
        self.xyz_check.toggled.connect(lambda _c: self.settings_changed.emit())
        self.point_check.toggled.connect(self._point_toggled)
        self.projection_box.activated.connect(self._projection_activated)
        self.history_button.toggled.connect(self.history.setVisible)
        self.remove_button.clicked.connect(self._remove_clicked)
        self.clear_button.clicked.connect(self.clear_requested)
        self.items.itemDoubleClicked.connect(lambda _item: self._remove_clicked())

    # -- reading the choices -------------------------------------------------------------------------------------

    def condition(self) -> str:
        return self.condition_box.currentData()

    def unit(self) -> str | None:
        return self.unit_box.currentData()

    def decimals(self) -> int:
        return self.decimals_spin.value()

    def show_xyz(self) -> bool:
        return self.xyz_check.isChecked()

    def point_mode(self) -> bool:
        return self.point_check.isChecked()

    def projection(self) -> str:
        return self.projection_box.currentData()

    # -- showing state ---------------------------------------------------------------------------------------------

    def set_items(self, names: list[str]) -> None:
        self.items.clear()
        self.items.addItems([f"{i + 1}. {name}" for i, name in enumerate(names)])

    def item_texts(self) -> list[str]:
        return [self.items.item(i).text() for i in range(self.items.count())]

    def set_text(self, text: str) -> None:
        self.report.setPlainText(text)

    def set_hint(self, text: str) -> None:
        self.hint.setText(text)

    def set_projection(self, key: str, label: str | None = None) -> None:
        """Show the projection choice without telling the tool; ``label`` names the chosen face."""
        block = self.projection_box.blockSignals(True)
        index = self.projection_box.findData(key)
        self.projection_box.setCurrentIndex(max(0, index))
        face_index = self.projection_box.findData("face")
        self.projection_box.setItemText(face_index, f"面：{label}" if key == "face" and label else "選取的面…")
        self.projection_box.blockSignals(block)

    def set_point_mode(self, on: bool) -> None:
        block = self.point_check.blockSignals(True)
        self.point_check.setChecked(on)
        self.point_check.blockSignals(block)
        self.hint.setText(HINT_POINTS if on else HINT)

    def set_history(self, entries: list[tuple[str, str]]) -> None:
        """``(one line, full text)`` of the earlier measurements, newest last."""
        self.history.clear()
        for line, full in entries:
            self.history.addItem(line)
            self.history.item(self.history.count() - 1).setToolTip(full)

    def history_texts(self) -> list[str]:
        return [self.history.item(i).text() for i in range(self.history.count())]

    def set_condition(self, key: str) -> None:
        self.condition_box.setCurrentIndex(self.condition_box.findData(key))

    # -- user actions -------------------------------------------------------------------------------------------------

    def copy_text(self) -> None:
        QGuiApplication.clipboard().setText(self.report.toPlainText())

    def _remove_clicked(self) -> None:
        row = self.items.currentRow()
        if row < 0 and self.items.count():
            row = self.items.count() - 1
        if row >= 0:
            self.remove_requested.emit(row)

    def _point_toggled(self, on: bool) -> None:
        self.hint.setText(HINT_POINTS if on else HINT)
        self.point_mode_changed.emit(on)

    def _projection_activated(self, _index: int) -> None:
        self.projection_changed.emit(self.projection())

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().closeEvent(event)
        self.closed.emit()
