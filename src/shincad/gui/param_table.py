"""Global parameter table: list, add/overwrite and delete part parameters."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.core.params import ParameterError
from shincad.gui.document_controller import DocumentController


class ParamTable(QWidget):
    """Edits ``part.params`` with param_set / param_delete commands."""

    def __init__(self, controller: DocumentController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["名稱", "值／運算式", "計算結果"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.itemSelectionChanged.connect(self._load_selected_row)
        layout.addWidget(self.table)

        row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("名稱")
        self.value_edit = QLineEdit()
        self.value_edit.setPlaceholderText("數值或運算式，例如 w/2")
        row.addWidget(self.name_edit)
        row.addWidget(self.value_edit)
        layout.addLayout(row)
        buttons = QHBoxLayout()
        self.set_button = QPushButton("新增／更新")
        self.delete_button = QPushButton("刪除")
        self.set_button.clicked.connect(self.set_parameter)
        self.delete_button.clicked.connect(self.delete_parameter)
        buttons.addWidget(self.set_button)
        buttons.addWidget(self.delete_button)
        layout.addLayout(buttons)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #c0392b;")
        layout.addWidget(self.error_label)

        controller.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        part = self.controller.part
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        if part is not None:
            for name in part.params.names():
                raw = part.params.raw(name)
                try:
                    computed = f"{part.params.evaluate(name):g}"
                except ParameterError as exc:
                    computed = f"錯誤：{exc}"
                row = self.table.rowCount()
                self.table.insertRow(row)
                for column, text in enumerate((name, str(raw), computed)):
                    self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.blockSignals(False)

    def names(self) -> list[str]:
        return [self.table.item(row, 0).text() for row in range(self.table.rowCount())]

    def _load_selected_row(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            row = rows[0].row()
            self.name_edit.setText(self.table.item(row, 0).text())
            self.value_edit.setText(self.table.item(row, 1).text())

    def _run(self, command: str, **params) -> bool:  # type: ignore[no-untyped-def]
        part_id = self.controller.part_id
        if part_id is None:
            self.error_label.setText("沒有零件")
            return False
        result = self.controller.execute(command, {"part_id": part_id, **params}, report=False)
        self.error_label.setText("" if result.ok else result.message)
        return result.ok

    def set_parameter(self) -> bool:
        name = self.name_edit.text().strip()
        text = self.value_edit.text().strip()
        try:
            value: float | int | str = int(text)
        except ValueError:
            try:
                value = float(text)
            except ValueError:
                value = text
        return self._run("param_set", name=name, value=value)

    def delete_parameter(self) -> bool:
        ok = self._run("param_delete", name=self.name_edit.text().strip())
        if ok:
            self.name_edit.clear()
            self.value_edit.clear()
        return ok
