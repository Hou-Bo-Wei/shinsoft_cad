"""The small 「修改」 box that opens at a dimension to type its value."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QToolButton, QVBoxLayout, QWidget

from shincad.gui.icons import icon
from shincad.gui.sketch import dimensioning

#: Turns the typed text into a number (numbers and parameter expressions); raises ``ValueError``.
Evaluate = Callable[[str], float]


def _number_text(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") if abs(value) >= 1e-9 else "0"


class InlineValueBox(QDialog):
    """Popup with the value selected, ✓ / ✗ and (for circles) a radius/diameter switch.

    Enter or ✓ applies, Esc, ✗ or a click outside cancels. Text that does not
    evaluate keeps the box open and shows why.
    """

    def __init__(self, spec: dimensioning.DimensionSpec, existing: bool, evaluate: Evaluate, parent: QWidget | None = None, unit: str | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self._evaluate = evaluate
        self.value: float | None = None
        self.dim_type = spec.type
        self._original_type = spec.type
        self._spec = spec
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(3)
        self.title = QLabel("修改" if existing else "修改尺寸")
        layout.addWidget(self.title)
        row = QHBoxLayout()
        row.setSpacing(3)
        self.edit = QLineEdit(_number_text(spec.value))
        self.edit.setMinimumWidth(110)
        self.edit.setToolTip("輸入數值，或全域參數的運算式（例如 width/2）")
        self.edit.returnPressed.connect(self.apply)
        row.addWidget(self.edit)
        self.unit_label = QLabel(dimensioning.UNITS[spec.type] if unit is None else unit)
        row.addWidget(self.unit_label)
        self.ok_button = self._button("confirm", "確認（Enter）", self.apply)
        self.cancel_button = self._button("cancel", "取消（Esc）", self.reject)
        row.addWidget(self.ok_button)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.switch_button: QToolButton | None = None
        if spec.type in ("radius", "diameter"):
            self.switch_button = QToolButton()
            self.switch_button.setAutoRaise(True)
            self.switch_button.clicked.connect(self._switch_round)
            layout.addWidget(self.switch_button)
            self._refresh_switch()
        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #c0392b;")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)
        self.edit.selectAll()

    @staticmethod
    def _button(icon_name: str, tip: str, slot) -> QToolButton:  # type: ignore[no-untyped-def]
        button = QToolButton()
        button.setIcon(icon(icon_name))
        button.setIconSize(QSize(22, 22))
        button.setAutoRaise(True)
        button.setToolTip(tip)
        button.clicked.connect(lambda: slot())
        return button

    def _refresh_switch(self) -> None:
        assert self.switch_button is not None
        other = "radius" if self.dim_type == "diameter" else "diameter"
        self.switch_button.setIcon(icon(other))
        self.switch_button.setText(f"改為{dimensioning.TYPE_LABELS[other]}")
        self.switch_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.title.setText(f"修改（{dimensioning.TYPE_LABELS[self.dim_type]}）")

    def _switch_round(self) -> None:
        """Turn the entered number into the other kind (r <-> 2r) so the geometry stays."""
        try:
            current = self._evaluate(self.edit.text())
        except ValueError:
            current = self._spec.value
        if self.dim_type == "diameter":
            self.dim_type, current = "radius", current / 2.0
        else:
            self.dim_type, current = "diameter", current * 2.0
        self.edit.setText(_number_text(current))
        self.edit.selectAll()
        self.unit_label.setText(dimensioning.UNITS[self.dim_type])
        self._refresh_switch()
        self.edit.setFocus()

    def apply(self) -> None:
        try:
            self.value = self._evaluate(self.edit.text())
        except ValueError as exc:
            self.error_label.setText(str(exc))
            self.error_label.setVisible(True)
            self.adjustSize()
            return
        self.accept()

    def answer(self) -> float | tuple[float, str] | None:
        """What the tool receives: the value, ``(value, type)`` when the type was switched, or None."""
        if self.result() != QDialog.DialogCode.Accepted or self.value is None:
            return None
        if self.dim_type != self._original_type:
            return (self.value, self.dim_type)
        return self.value

    def open_at(self, global_pos: QPoint) -> None:
        self.adjustSize()
        self.move(global_pos)
        self.show()
        self.edit.setFocus()
        self.edit.selectAll()

    def exec_at(self, global_pos: QPoint) -> float | tuple[float, str] | None:
        """Show at ``global_pos`` and wait; returns ``answer()``."""
        self.adjustSize()
        self.move(global_pos)
        self.edit.setFocus()
        self.exec()
        return self.answer()
