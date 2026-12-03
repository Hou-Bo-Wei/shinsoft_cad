"""量測 result window with SolidWorks' arc condition (最短／中心／最長距離) for pairs of items."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from shincad.kernel.analysis_measure import CONDITIONS


class MeasureDialog(QDialog):
    """Non-modal result of 量測. For two items the distance can be taken as shortest, centre or longest;
    ``recompute(condition)`` returns the new text."""

    def __init__(
        self, parent: QWidget | None, text: str, condition: str, recompute: Callable[[str], str | None], pair: bool
    ) -> None:
        super().__init__(parent)
        self.setObjectName("measure_dialog")
        self.setWindowTitle("量測")
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self._recompute = recompute
        layout = QVBoxLayout(self)
        self.condition_row = QHBoxLayout()
        self.condition_label = QLabel("距離條件：")
        self.condition_row.addWidget(self.condition_label)
        self.group = QButtonGroup(self)
        self.radios: dict[str, QRadioButton] = {}
        for key, label in CONDITIONS.items():
            radio = QRadioButton(label)
            radio.setObjectName(f"measure_condition_{key}")
            radio.setToolTip(
                {"min": "兩個項目最靠近的兩點", "center": "圓、圓柱、球以圓心（軸）計算", "max": "兩個項目最遠的兩點"}[key]
            )
            self.group.addButton(radio)
            self.radios[key] = radio
            self.condition_row.addWidget(radio)
        self.condition_row.addStretch(1)
        layout.addLayout(self.condition_row)
        self.radios[condition].setChecked(True)
        self.set_pair(pair)
        self.report = QPlainTextEdit(text)
        self.report.setReadOnly(True)
        self.report.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.report.setMinimumSize(420, 200)
        layout.addWidget(self.report)
        row = QHBoxLayout()
        copy = QPushButton("複製")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.report.toPlainText()))
        close = QPushButton("關閉")
        close.clicked.connect(self.close)
        row.addWidget(copy)
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)
        self.group.buttonToggled.connect(self._toggled)

    def set_pair(self, pair: bool) -> None:
        """The conditions only mean something for two items."""
        self.condition_label.setVisible(pair)
        for radio in self.radios.values():
            radio.setVisible(pair)

    def condition(self) -> str:
        return next(key for key, radio in self.radios.items() if radio.isChecked())

    def _toggled(self, _button, checked: bool) -> None:  # type: ignore[no-untyped-def]
        if not checked:
            return
        text = self._recompute(self.condition())
        if text is not None:
            self.report.setPlainText(text)

    def show_text(self, text: str, condition: str, pair: bool) -> None:
        self.group.blockSignals(True)
        self.radios[condition].setChecked(True)
        self.group.blockSignals(False)
        self.set_pair(pair)
        self.report.setPlainText(text)
