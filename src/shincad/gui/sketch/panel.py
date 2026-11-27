"""Side panel of the sketch editor: solver status, the property fields of the
selected (or being drawn) entity, and the applicable constraints."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.gui.icons import icon
from shincad.sketch.model import CONSTRAINT_SPECS

HINT_NO_SELECTION = "選取圖元後，可在下方加入限制條件。"

#: Property fields by form mode: (key, label, unit).
FORM_FIELDS = {
    "line": (("length", "長度", "mm"), ("angle", "角度", "度")),
    "drawing_line": (("length", "長度", "mm"), ("angle", "角度", "度")),
    "circle": (("radius", "半徑", "mm"),),
    "arc": (("radius", "半徑", "mm"),),
    "point": (("x", "X", "mm"), ("y", "Y", "mm")),
}
FORM_TITLES = {
    "line": "直線",
    "drawing_line": "直線（繪製中，輸入後按 Enter 完成這一段）",
    "circle": "圓",
    "arc": "圓弧",
    "point": "點",
}


def _number_text(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") if abs(value) >= 1e-9 else "0"


class SketchPanel(QWidget):
    """Shows the solver status, a PropertyManager-like form and a list of constraints."""

    #: A constraint type was chosen: (type name, entity ids in signature order).
    constraint_chosen = Signal(str, object)
    #: Enter pressed in a property field: (form mode, {key: value}, key of the edited field).
    property_entered = Signal(str, object, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.form_box = QGroupBox("屬性")
        self.form_layout = QFormLayout(self.form_box)
        self.form_box.setVisible(False)
        layout.addWidget(self.form_box)
        self._form_mode: str | None = None
        self._form_key: object = None
        self.fields: dict[str, QLineEdit] = {}
        self._evaluate: Callable[[str], float] = float

        self.title_label = QLabel("加入限制條件")
        layout.addWidget(self.title_label)
        self.hint_label = QLabel(HINT_NO_SELECTION)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)
        self.list = QListWidget()
        self.list.setIconSize(QSize(24, 24))
        self.list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.list, 1)

    def set_status(self, text: str, *, problem: bool) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color: #c0392b;" if problem else "")

    def set_evaluator(self, evaluate: Callable[[str], float]) -> None:
        """Function turning field text (numbers or parameter expressions) into a number."""
        self._evaluate = evaluate

    # -- property form -----------------------------------------------------------------------

    @property
    def form_mode(self) -> str | None:
        return self._form_mode

    def set_properties(self, mode: str | None, key: object, values: dict[str, float]) -> None:
        """Show the fields of ``mode`` (None hides the form).

        ``key`` identifies what the form is about; the fields are rebuilt when it
        changes and otherwise refreshed without disturbing a field being typed in.
        """
        if mode is None:
            if self._form_mode is not None:
                self._clear_form()
            return
        if mode != self._form_mode or key != self._form_key:
            self._clear_form()
            self._form_mode, self._form_key = mode, key
            self.form_box.setTitle(FORM_TITLES[mode])
            for name, label, unit in FORM_FIELDS[mode]:
                edit = QLineEdit(_number_text(values.get(name, 0.0)))
                edit.setToolTip("輸入數值後按 Enter 套用（可用全域參數的運算式）")
                edit.returnPressed.connect(lambda n=name: self._on_entered(n))
                self.fields[name] = edit
                self.form_layout.addRow(f"{label}（{unit}）", edit)
            self.form_box.setVisible(True)
            return
        for name, edit in self.fields.items():
            if name in values and not edit.hasFocus():
                edit.setText(_number_text(values[name]))

    def _clear_form(self) -> None:
        while self.form_layout.rowCount():
            self.form_layout.removeRow(0)
        self.fields = {}
        self._form_mode = None
        self._form_key = None
        self.form_box.setVisible(False)

    def field_values(self) -> dict[str, float]:
        """Current numbers of the fields; raises ``ValueError`` for text that does not evaluate."""
        return {name: self._evaluate(edit.text()) for name, edit in self.fields.items()}

    def _on_entered(self, name: str) -> None:
        if self._form_mode is None:
            return
        try:
            values = self.field_values()
        except ValueError as exc:
            self.set_status(str(exc), problem=True)
            return
        self.property_entered.emit(self._form_mode, values, name)

    # -- constraint list ----------------------------------------------------------------------

    def set_constraints(self, items: list[tuple[str, tuple[str, ...]]], selected: int) -> None:
        self.list.clear()
        for name, refs in items:
            item = QListWidgetItem(icon(name), CONSTRAINT_SPECS[name].label)
            item.setData(Qt.ItemDataRole.UserRole, (name, refs))
            self.list.addItem(item)
        if items:
            self.hint_label.setText(f"已選取 {selected} 個圖元，點選要加入的限制條件：")
        elif selected:
            self.hint_label.setText(f"已選取 {selected} 個圖元，沒有可用的限制條件。")
        else:
            self.hint_label.setText(HINT_NO_SELECTION)

    def labels(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]

    def choose(self, label: str) -> bool:
        """Activate the entry with the given text (as a click would)."""
        for index in range(self.list.count()):
            if self.list.item(index).text() == label:
                self._on_item_clicked(self.list.item(index))
                return True
        return False

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        name, refs = item.data(Qt.ItemDataRole.UserRole)
        self.constraint_chosen.emit(name, refs)
