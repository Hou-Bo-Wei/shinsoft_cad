"""設計表格 dialog: configurations as a table (rows = configurations, columns = what varies), SolidWorks style.

The cells show each configuration's effective values; 套用 sends the whole table to ``design_table_set`` (one undo step,
all or nothing). A cell of a non-default row that still shows the default's value and was not edited stays inherited
(it follows the default configuration later). CSV import/export uses the same layout as the commands.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.core import design_table as dt
from shincad.core.configurations import ConfigError
from shincad.gui.document_controller import DocumentController

DESCRIPTION_COLUMN = dt.DESCRIPTION_COLUMN


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.10g}"
    return str(value)


def _pick_columns(parent: QWidget, available: list[str], chosen: list[str]) -> list[str] | None:
    """The 選擇欄位 box: every available column as a check item."""
    box = QDialog(parent)
    box.setWindowTitle("選擇設計表格的欄位")
    layout = QVBoxLayout(box)
    layout.addWidget(QLabel("勾選要放進表格的欄位："))
    listing = QListWidget()
    for name in available:
        item = QListWidgetItem(name)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if name in chosen else Qt.CheckState.Unchecked)
        listing.addItem(item)
    layout.addWidget(listing)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(box.accept)
    buttons.rejected.connect(box.reject)
    layout.addWidget(buttons)
    box.resize(360, 420)
    if box.exec() != QDialog.DialogCode.Accepted:
        return None
    return [listing.item(i).text() for i in range(listing.count()) if listing.item(i).checkState() == Qt.CheckState.Checked]


def _open_csv(parent: QWidget) -> str | None:
    path, _ = QFileDialog.getOpenFileName(parent, "匯入設計表格", "", "CSV 檔 (*.csv)")
    return path or None


def _save_csv(parent: QWidget) -> str | None:
    path, _ = QFileDialog.getSaveFileName(parent, "匯出設計表格", "設計表格.csv", "CSV 檔 (*.csv)")
    return path or None


class DesignTableDialog(QDialog):
    """Edits all configurations of the open part as one table."""

    def __init__(self, controller: DocumentController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("設計表格")
        self.resize(760, 420)
        #: Replaceable for tests: ``(parent, available, chosen) -> columns or None``.
        self.pick_columns: Callable[[QWidget, list[str], list[str]], list[str] | None] = _pick_columns
        self.ask_open_csv: Callable[[QWidget], str | None] = _open_csv
        self.ask_save_csv: Callable[[QWidget], str | None] = _save_csv
        self.columns: list[str] = []
        self._originals: dict[str, list[str]] = {}
        self._base_name = ""
        self._deleted = False
        self._loading = False

        layout = QVBoxLayout(self)
        self.hint = QLabel(
            "每一列是一個組態，每一欄是會變的值：零件參數、特徵尺寸（尺寸名稱@特徵）、草圖尺寸、$壓縮@特徵、$材質、$說明。"
            "非預設組態的儲存格沒改過就會跟著預設組態。"
        )
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        row = QHBoxLayout()
        self.columns_button = QPushButton("選擇欄位…")
        self.add_row_button = QPushButton("新增列")
        self.delete_row_button = QPushButton("刪除列")
        self.import_button = QPushButton("匯入 CSV…")
        self.export_button = QPushButton("匯出 CSV…")
        for button in (self.columns_button, self.add_row_button, self.delete_row_button, self.import_button, self.export_button):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        self.table = QTableWidget(0, 0)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        layout.addWidget(self.table, 1)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #c0392b;")
        layout.addWidget(self.error_label)
        buttons = QDialogButtonBox()
        self.apply_button = buttons.addButton("套用", QDialogButtonBox.ButtonRole.ApplyRole)
        self.close_button = buttons.addButton("關閉", QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(buttons)

        self.columns_button.clicked.connect(self.choose_columns)
        self.add_row_button.clicked.connect(lambda: self.add_row())
        self.delete_row_button.clicked.connect(self.delete_selected_row)
        self.import_button.clicked.connect(self.import_csv)
        self.export_button.clicked.connect(self.export_csv)
        self.apply_button.clicked.connect(self.apply)
        self.close_button.clicked.connect(self.reject)
        self.load()

    # -- the table -------------------------------------------------------------------------------------------------

    def load(self, columns: list[str] | None = None) -> None:
        """(Re)read the table from the part; ``columns`` picks the columns (default: the ones shown before, else a sensible set)."""
        part = self.controller.part
        self._deleted = False
        if part is None:
            self.columns = []
            self._fill([], [])
            return
        chosen = columns if columns is not None else (self.columns or self.default_columns(part))
        chosen = [c for c in chosen if self._valid(part, c)]
        names, rows = dt.export_table(part, chosen)
        self.columns = names
        self._fill(names, [(r["config"], [_text(v) for v in r["values"]]) for r in rows])
        self._originals = {name: list(values) for name, values in self.table_rows()}
        self._base_name = part.configs.base.name

    @staticmethod
    def _valid(part, text: str) -> bool:  # type: ignore[no-untyped-def]
        try:
            dt.parse_column(part, text)
            return True
        except ConfigError:
            return False

    @staticmethod
    def default_columns(part) -> list[str]:  # type: ignore[no-untyped-def]
        """Parameters first; else the numeric feature values (no sketch dimensions: too many); plus 壓縮 of the suppressed ones."""
        columns = list(part.params.names())
        available = dt.available_columns(part)
        columns += [c for c in available if "@" in c and not c.startswith("$") and not c.split("@")[0].startswith("c")][:6]
        columns.append(dt.DESCRIPTION_COLUMN)
        return columns

    def _fill(self, columns: list[str], rows: list[tuple[str, list[str]]]) -> None:
        self._loading = True
        try:
            self.table.clear()
            self.table.setColumnCount(len(columns))
            self.table.setHorizontalHeaderLabels(columns)
            self.table.setRowCount(len(rows))
            self.table.setVerticalHeaderLabels([name for name, _ in rows])
            for r, (name, values) in enumerate(rows):
                for c, text in enumerate(values):
                    self.table.setItem(r, c, QTableWidgetItem(text))
            self.table.resizeColumnsToContents()
        finally:
            self._loading = False

    def table_rows(self) -> list[tuple[str, list[str]]]:
        rows = []
        for r in range(self.table.rowCount()):
            name = self.table.verticalHeaderItem(r).text()
            rows.append((name, [self._cell(r, c) for c in range(self.table.columnCount())]))
        return rows

    def _cell(self, row: int, column: int) -> str:
        item = self.table.item(row, column)
        return "" if item is None else item.text().strip()

    def set_cell(self, row: int, column: int, text: str) -> None:
        item = self.table.item(row, column)
        if item is None:
            item = QTableWidgetItem()
            self.table.setItem(row, column, item)
        item.setText(text)

    def config_names(self) -> list[str]:
        return [name for name, _ in self.table_rows()]

    def add_row(self, name: str | None = None) -> int:
        """A new configuration row that starts out like the default one (it inherits until edited)."""
        existing = self.config_names()
        if name is None:
            number = len(existing)
            while f"組態{number}" in existing:
                number += 1
            name = f"組態{number}"
        base_row = existing.index(self._base_name) if self._base_name in existing else 0
        base_values = [self._cell(base_row, c) for c in range(self.table.columnCount())] if self.table.rowCount() else []
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setVerticalHeaderItem(row, QTableWidgetItem(name))
        for c, text in enumerate(base_values):
            self.table.setItem(row, c, QTableWidgetItem(text))
        return row

    def delete_selected_row(self) -> bool:
        row = self.table.currentRow()
        if row < 0 or self.table.verticalHeaderItem(row).text() == self._base_name:  # the default configuration stays
            return False
        self.table.removeRow(row)
        self._deleted = True
        return True

    def choose_columns(self) -> bool:
        part = self.controller.part
        if part is None:
            return False
        picked = self.pick_columns(self, dt.available_columns(part), self.columns)
        if picked is None:
            return False
        self.load(picked)
        return True

    # -- applying --------------------------------------------------------------------------------------------------

    def request(self) -> tuple[list[str], list[dict]]:
        """``(columns, rows)`` for ``design_table_set``: untouched cells that mirror the default stay empty (= inherit)."""
        base_orig = self._originals.get(self._base_name, [])
        rows = []
        for name, values in self.table_rows():
            if name == self._base_name:
                rows.append({"config": name, "values": values})
                continue
            original = self._originals.get(name)
            sent = []
            for c, text in enumerate(values):
                reference = (original if original is not None else base_orig)
                was = reference[c] if c < len(reference) else None
                inherited = c < len(base_orig) and was == base_orig[c] and self.columns[c] != DESCRIPTION_COLUMN
                if text == was and inherited:
                    sent.append("")
                else:
                    sent.append(text)
            rows.append({"config": name, "values": sent})
        return list(self.columns), rows

    def apply(self) -> bool:
        part_id = self.controller.part_id
        if part_id is None or not self.columns:
            return False
        columns, rows = self.request()
        result = self.controller.execute(
            "design_table_set",
            {"part_id": part_id, "columns": columns, "rows": rows, "delete_missing": self._deleted},
            report=False,
        )
        self.error_label.setText("" if result.ok else result.message)
        if result.ok:
            self.load()
        return result.ok

    # -- CSV -------------------------------------------------------------------------------------------------------

    def export_csv(self, path: str | None = None) -> bool:
        path = path or self.ask_save_csv(self)
        if not path:
            return False
        rows = [{"config": name, "values": values} for name, values in self.table_rows()]
        Path(path).write_text(dt.table_csv(list(self.columns), rows), encoding="utf-8-sig", newline="")
        return True

    def import_csv(self, path: str | None = None) -> bool:
        """Read a CSV into the table (nothing changes in the part until 套用)."""
        path = path or self.ask_open_csv(self)
        if not path:
            return False
        part = self.controller.part
        try:
            columns, rows = dt.parse_csv(Path(path).read_text(encoding="utf-8-sig"))
            if part is not None:
                for text in columns:
                    dt.parse_column(part, text)
        except (OSError, UnicodeDecodeError, ConfigError) as exc:
            self.error_label.setText(f"匯入失敗：{exc}")
            return False
        self.error_label.setText("")
        self.columns = columns
        self._fill(columns, [(r["config"], list(r["values"])) for r in rows])
        # rows that already exist are compared with what the part has; unknown rows are new configurations
        if part is not None:
            _names, current = dt.export_table(part, columns)
            self._originals = {r["config"]: [_text(v) for v in r["values"]] for r in current}
            self._base_name = part.configs.base.name
        self._deleted = False  # a CSV never deletes configurations (use 刪除列)
        return True
