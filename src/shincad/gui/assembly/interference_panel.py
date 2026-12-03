"""干涉檢查 result panel (Wave BE): the interferences are listed here and drawn in the view.

SolidWorks lists the interferences in a panel and shows them in the graphics area: the overlapping volumes in red with
the other components made transparent; choosing a row zooms to that interference.  Closing the panel removes everything
it drew.  The panel is modeless, so the view can be turned while it is open.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from shincad.assembly import nested
from shincad.core.units import format_volume
from shincad.gui.units_ui import units_of_controller
from shincad.gui.view_annotations import annotations_of, place_right
from shincad.kernel.mesh import tessellate

_logger = logging.getLogger("shincad.gui")

OWNER = "interference"
RED = (0.90, 0.12, 0.12)
FOCUS = (0.95, 0.55, 0.10)
FADE_OPACITY = 0.18

__all__ = ["InterferencePanel", "OWNER"]


class InterferencePanel(QDialog):
    """Result list of 干涉檢查; ``window`` is the :class:`AssemblyWindow`."""

    def __init__(self, window) -> None:  # type: ignore[no-untyped-def]
        super().__init__(window)
        self.window = window
        self.setObjectName("interference_panel")
        self.setWindowTitle("干涉檢查")
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setModal(False)
        self.resize(460, 330)
        column = QVBoxLayout(self)
        self.summary = QLabel("")
        self.summary.setObjectName("interference_summary")
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("font-weight: bold;")
        column.addWidget(self.summary)
        self.table = QTableWidget(0, 4)
        self.table.setObjectName("interference_table")
        self.table.setHorizontalHeaderLabels(["#", "零組件甲", "零組件乙", "干涉體積"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 36)
        column.addWidget(self.table, 1)
        self.fade_box = QCheckBox("讓沒有干涉的零組件變透明")
        self.fade_box.setObjectName("interference_fade")
        self.fade_box.setChecked(True)
        column.addWidget(self.fade_box)
        row = QHBoxLayout()
        self.again_button = QPushButton("重新檢查")
        self.again_button.setObjectName("interference_again")
        self.copy_button = QPushButton("複製")
        self.close_button = QPushButton("關閉")
        row.addWidget(self.again_button)
        row.addWidget(self.copy_button)
        row.addStretch(1)
        row.addWidget(self.close_button)
        column.addLayout(row)
        self.close_button.clicked.connect(self.close)
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText("\n".join(self.texts())))
        self.again_button.clicked.connect(lambda: self.window.check_interference())
        self.fade_box.toggled.connect(self._apply_fade)
        self.table.currentCellChanged.connect(lambda row, *_: self._choose(row))
        self.found: list = []
        self.names: dict[str, str] = {}
        self._stale = False
        window.controller.changed.connect(self._model_changed)

    # -- showing a result ------------------------------------------------------------------------------------

    def _name(self, cid: str) -> str:
        if cid in self.names:
            return self.names[cid]
        try:
            return nested.component_record(self.window.controller.assembly, cid).name
        except KeyError:
            return cid

    def show_result(self, found: list) -> None:
        """List ``found`` and draw it: red volumes with a volume tag each, the rest of the assembly faded."""
        window = self.window
        self.names = {c.id: c.name for c in window.controller.assembly.components}
        self.found = list(found)
        self._stale = False
        units = units_of_controller(window.controller)
        notes = annotations_of(window.viewport)
        notes.clear(OWNER)
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.found))
        for i, hit in enumerate(self.found):
            volume = format_volume(hit.volume, units, decimals=max(units.length_decimals, 3))
            for col, text in enumerate((str(i + 1), self._name(hit.first), self._name(hit.second), volume)):
                item = QTableWidgetItem(text)
                item.setForeground(QColor(190, 20, 20))
                self.table.setItem(i, col, item)
        self.table.blockSignals(False)
        if not self.found:
            self.summary.setText("沒有發現干涉")
            window.display.clear_fade()
        else:
            total = format_volume(sum(f.volume for f in self.found), units, decimals=max(units.length_decimals, 3))
            self.summary.setText(f"發現 {len(self.found)} 組干涉，干涉體積共 {total}")
            for i, hit in enumerate(self.found):
                self._draw(notes, i, hit, units)
            self._apply_fade()
        notes.reposition()
        self.show()
        place_right(self, window.viewport)
        self.raise_()

    def _draw(self, notes, index: int, hit, units) -> None:  # type: ignore[no-untyped-def]
        shape = hit.shape
        if shape is None:
            return
        box = shape.BoundingBox()
        size = max(box.xlen, box.ylen, box.zlen)
        tolerance = min(max(size * 0.01, 0.01), 0.5)
        try:
            vertices, triangles = tessellate(shape, tolerance, 0.3)
        except Exception:  # noqa: BLE001  (one odd overlap must not lose the others)
            _logger.exception("could not display interference %s", index + 1)
            return
        notes.add_mesh(OWNER, vertices, triangles, RED, 0.85, key=index)
        centre = shape.Center()
        volume = format_volume(hit.volume, units, decimals=max(units.length_decimals, 3))
        text = f"干涉 {index + 1}\n{self._name(hit.first)} × {self._name(hit.second)}\n體積 {volume}"
        notes.add_label(OWNER, text, (centre.x, centre.y, centre.z), RED, offset=(30, -34), key=index)

    def _apply_fade(self, *_args) -> None:
        display = self.window.display
        if self.fade_box.isChecked() and self.found and not self._stale:
            involved = {cid for hit in self.found for cid in (hit.first, hit.second)}
            display.fade_except(involved, FADE_OPACITY)
        else:
            display.clear_fade()

    # -- choosing a row ----------------------------------------------------------------------------------------

    def _choose(self, row: int) -> None:
        if not 0 <= row < len(self.found) or self._stale:
            return
        notes = annotations_of(self.window.viewport)
        hit = self.found[row]
        notes.emphasise(OWNER, row)
        notes.frame(OWNER, row)
        self.window.display.highlight([hit.first, hit.second], FOCUS)

    def choose(self, row: int) -> None:
        self.table.selectRow(row)

    # -- keeping in step ----------------------------------------------------------------------------------------

    def _model_changed(self) -> None:
        """The assembly changed after the check: the red volumes no longer match it."""
        if not self.isVisible() or self._stale or not self.found:
            return
        self._stale = True
        annotations_of(self.window.viewport).clear(OWNER)
        self.window.display.clear_fade()
        self.window.display.clear_highlight()
        self.summary.setText("組合件已變更，這份結果已過期。請按「重新檢查」。")

    def texts(self) -> list[str]:
        out = []
        for row in range(self.table.rowCount()):
            out.append("　".join(self.table.item(row, col).text() for col in range(self.table.columnCount())))
        return out

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self._clear_view()
        super().closeEvent(event)

    def hideEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self._clear_view()
        super().hideEvent(event)

    def _clear_view(self) -> None:
        window = self.window
        if annotations_of(window.viewport).has(OWNER):
            annotations_of(window.viewport).clear(OWNER)
        window.display.clear_fade()
        window.display.clear_highlight()
        self.found = []
        self._stale = False
