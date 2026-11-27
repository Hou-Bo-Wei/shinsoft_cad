"""Side panel of the sketch editor: solver status and the applicable constraints."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from shincad.sketch.model import CONSTRAINT_SPECS

HINT_NO_SELECTION = "選取圖元後，可在下方加入限制條件。"


class SketchPanel(QWidget):
    """Shows the solver status and a clickable list of constraints for the selection."""

    #: A constraint type was chosen: (type name, entity ids in signature order).
    constraint_chosen = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.title_label = QLabel("加入限制條件")
        layout.addWidget(self.title_label)
        self.hint_label = QLabel(HINT_NO_SELECTION)
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)
        self.list = QListWidget()
        self.list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.list, 1)

    def set_status(self, text: str, *, problem: bool) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet("color: #c0392b;" if problem else "")

    def set_constraints(self, items: list[tuple[str, tuple[str, ...]]], selected: int) -> None:
        self.list.clear()
        for name, refs in items:
            item = QListWidgetItem(CONSTRAINT_SPECS[name].label)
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
