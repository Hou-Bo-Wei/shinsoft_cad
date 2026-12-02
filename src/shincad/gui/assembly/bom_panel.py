"""材料明細表 panel of the assembly window: the BOM table (頂層 / 縮排 / 僅零件) with 匯出 CSV."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly.bom import BOM_HEADERS, BOM_MODES, build_bom, write_bom_csv
from shincad.gui.assembly.controller import AssemblyController

MODE_LABELS = {"top": "頂層", "indented": "縮排", "parts": "僅零件"}
PANEL_HEIGHT = 190


def _pick_csv_path(parent: QWidget, suggested: str) -> str:
    """The 匯出 CSV file dialog (module level so tests can replace it)."""
    path, _ = QFileDialog.getSaveFileName(parent, "匯出材料明細表", suggested, "CSV 檔 (*.csv)")
    return path


class BomPanel(QWidget):
    """Table of the assembly's bill of materials; it follows the document while it is visible."""

    #: A short status text (shown in the status bar).
    message = Signal(str)

    def __init__(self, controller: AssemblyController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setFixedHeight(PANEL_HEIGHT)
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 4, 8, 4)
        header = QHBoxLayout()
        header.addWidget(QLabel("<b>材料明細表</b>"))
        self.mode_combo = QComboBox()
        for mode in BOM_MODES:
            self.mode_combo.addItem(MODE_LABELS[mode], mode)
        self.mode_combo.setToolTip("頂層：子組合件算一列；縮排：子組合件底下接它的零組件；僅零件：子組合件展開、數量相乘")
        header.addWidget(self.mode_combo)
        self.summary = QLabel("")
        header.addWidget(self.summary, 1)
        self.export_button = QPushButton("匯出 CSV…")
        header.addWidget(self.export_button)
        column.addLayout(header)
        self.table = QTableWidget(0, len(BOM_HEADERS))
        self.table.setHorizontalHeaderLabels(list(BOM_HEADERS))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column_index, width in enumerate((70, 220, 60, 200, 120)):
            self.table.setColumnWidth(column_index, width)
        column.addWidget(self.table, 1)
        self.mode_combo.currentIndexChanged.connect(self.refresh)
        self.export_button.clicked.connect(self.export)
        controller.changed.connect(self._document_changed)

    @property
    def mode(self) -> str:
        return str(self.mode_combo.currentData())

    def set_mode(self, mode: str) -> None:
        index = self.mode_combo.findData(mode)
        if index >= 0:
            self.mode_combo.setCurrentIndex(index)

    def _document_changed(self) -> None:
        if self.isVisible():
            self.refresh()

    def refresh(self) -> None:
        rows = build_bom(self.controller.assembly, self.mode)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, text in enumerate(row.cells()):
                item = QTableWidgetItem(text)
                if c == 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if row.is_assembly:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                self.table.setItem(r, c, item)
        total = sum(row.qty for row in rows if not row.is_assembly or self.mode == "top")
        self.summary.setText(f"{len(rows)} 列，共 {total} 件")

    def cell(self, row: int, column: int) -> str:
        item = self.table.item(row, column)
        return item.text() if item is not None else ""

    def export(self, _checked: bool = False, path: str | None = None) -> Path | None:
        """匯出 CSV (``path`` skips the dialog)."""
        if path is None:
            controller_path = self.controller.path
            stem = controller_path.stem if controller_path else self.controller.display_name
            path = _pick_csv_path(self, f"{stem}-明細表.csv")
        if not path:
            return None
        try:
            written = write_bom_csv(build_bom(self.controller.assembly, self.mode), path)
        except OSError as exc:
            self.message.emit(f"無法匯出材料明細表：{exc}")
            return None
        self.message.emit(f"已匯出材料明細表 {written}")
        return written
