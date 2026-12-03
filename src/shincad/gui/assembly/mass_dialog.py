"""質量屬性 dialog of an assembly: total mass, centre of mass and inertia from each part's material."""

from __future__ import annotations

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from shincad.assembly.massprops import AssemblyMass, assembly_mass_properties, mass_report
from shincad.assembly.model import Assembly
from shincad.core.units import MMGS, DocUnits, format_mass
from shincad.gui.units_ui import mass_report_in_units

__all__ = ["MassPropertiesDialog"]


class MassPropertiesDialog(QDialog):
    """Read-only report (modeless: it can stay open while the assembly is edited, 重新計算 refreshes it)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("質量屬性")
        self.resize(560, 560)
        column = QVBoxLayout(self)
        self.summary = QLabel("")
        self.summary.setStyleSheet("font-weight: bold;")
        column.addWidget(self.summary)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        column.addWidget(self.text, 1)
        row = QHBoxLayout()
        self.recalculate_button = QPushButton("重新計算")
        self.copy_button = QPushButton("複製")
        self.close_button = QPushButton("關閉")
        row.addWidget(self.recalculate_button)
        row.addWidget(self.copy_button)
        row.addStretch(1)
        row.addWidget(self.close_button)
        column.addLayout(row)
        self.recalculate_button.clicked.connect(lambda: self.recalculate())
        self.close_button.clicked.connect(self.close)
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        self.result: AssemblyMass | None = None
        self._source = None  # type: ignore[assignment]
        #: Shown in the document's units; the window sets this before ``show_for`` (default MMGS).
        self.units: DocUnits = MMGS
        #: Wave BE: draws the centre of mass and principal axes in the assembly's view (a ``MassAnnotator``); cleared on close.
        self.annotator = None

    def show_for(self, assembly_source, name: str) -> None:  # type: ignore[no-untyped-def]
        """Compute and show; ``assembly_source()`` returns the current :class:`Assembly` (used by 重新計算)."""
        self._source = assembly_source
        self._name = name
        self.recalculate()
        self.show()
        self.raise_()

    def recalculate(self) -> None:
        assembly: Assembly = self._source()
        self.result = assembly_mass_properties(assembly)
        if self.units.is_default or not self.result.parts:
            self.text.setPlainText(mass_report(self.result, self._name))
        else:
            rows = [(p.name, p.mass, p.material or f"<未指定>（以 {p.density:g} kg/m³ 計）") for p in self.result.parts]
            self.text.setPlainText(mass_report_in_units(self.result, self.units, title=f"組合件：{self._name}" if self._name else "組合件質量屬性", parts=rows))
        if self.result.parts:
            shown = f"{self.result.mass / 1000.0:.4f} kg" if self.units.is_default else format_mass(self.result.mass, self.units, decimals=4, unit=True)
            self.summary.setText(f"質量 {shown}　（{len(self.result.parts)} 個零件）")
        else:
            self.summary.setText("沒有可計算的零件")
        self._annotate()

    def _annotate(self) -> None:
        if self.annotator is None:
            return
        result = self.result
        if result is None or not result.parts or result.mass <= 0.0:
            self.annotator.clear()
            return
        self.annotator.show(result.center, result.principal_axes, result.principal_moments, result.mass, self.units, name="組合件")

    def hideEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self.annotator is not None:
            self.annotator.clear()
        super().hideEvent(event)
