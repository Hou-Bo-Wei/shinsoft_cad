"""質量屬性 dialog of an assembly: total mass, centre of mass and inertia from each part's material."""

from __future__ import annotations

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from shincad.assembly.massprops import AssemblyMass, assembly_mass_properties, mass_report
from shincad.assembly.model import Assembly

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
        self.text.setPlainText(mass_report(self.result, self._name))
        if self.result.parts:
            self.summary.setText(f"質量 {self.result.mass / 1000.0:.4f} kg　（{len(self.result.parts)} 個零件）")
        else:
            self.summary.setText("沒有可計算的零件")
