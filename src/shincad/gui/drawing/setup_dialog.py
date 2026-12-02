"""The small dialog shown when a drawing is created: paper size, orientation, projection angle, standard views."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QVBoxLayout, QWidget

from shincad.drawing.model import PROJECTIONS, SHEET_SIZES

__all__ = ["DrawingSetupDialog", "ask_setup"]


class DrawingSetupDialog(QDialog):
    def __init__(self, model_path: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("建立工程圖")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"模型：{Path(model_path).name}" if model_path else "（沒有模型的空白工程圖）"))
        form = QFormLayout()
        self.size = QComboBox()
        self.size.addItems(list(SHEET_SIZES))
        self.size.setCurrentText("A3")
        self.orientation = QComboBox()
        self.orientation.addItem("橫式", "landscape")
        self.orientation.addItem("直式", "portrait")
        self.projection = QComboBox()
        for key, label in PROJECTIONS.items():
            self.projection.addItem(label, key)
        self.standard = QCheckBox("自動加入標準三視圖與等角視")
        self.standard.setChecked(bool(model_path))
        self.standard.setEnabled(bool(model_path))
        form.addRow("紙張大小", self.size)
        form.addRow("方向", self.orientation)
        form.addRow("投影法", self.projection)
        layout.addLayout(form)
        layout.addWidget(self.standard)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("確定")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def values(self) -> dict:
        return {
            "sheet_size": self.size.currentText(),
            "orientation": self.orientation.currentData(),
            "projection": self.projection.currentData(),
            "standard_views": self.standard.isChecked(),
        }


def ask_setup(parent: QWidget | None, model_path: str) -> dict | None:
    dialog = DrawingSetupDialog(model_path, parent)
    try:
        return dialog.values() if dialog.exec() == QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()
