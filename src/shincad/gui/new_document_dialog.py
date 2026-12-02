"""檔案 → 新建: choose between a part, an assembly and a drawing (SolidWorks' 「新建 SOLIDWORKS 文件」)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from shincad.gui.icons import icon

PART = "part"
ASSEMBLY = "assembly"
DRAWING = "drawing"


class NewDocumentDialog(QDialog):
    """Three big icon buttons, 零件, 組合件 and 工程圖; ``choice`` holds the pick after ``accept``."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("新建文件")
        self.choice = PART
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("選擇要建立的文件類型："))
        row = QHBoxLayout()
        self.buttons: dict[str, QToolButton] = {}
        for kind, text, icon_name, tip in (
            (PART, "零件", "part", "單一零件：由草圖與特徵建立 3D 實體"),
            (ASSEMBLY, "組合件", "assembly", "把多個零件組在一起，加入結合與動作"),
            (DRAWING, "工程圖", "drawing", "由零件或組合件產生視圖、尺寸與圖框，輸出 PDF／DXF"),
        ):
            button = QToolButton()
            button.setText(text)
            button.setIcon(icon(icon_name))
            button.setIconSize(QSize(64, 64))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setMinimumSize(120, 110)
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, k=kind: self._choose(k))
            row.addWidget(button)
            self.buttons[kind] = button
        layout.addLayout(row)
        self.hint = QLabel(self.buttons[PART].toolTip())
        self.hint.setStyleSheet("color: #55606e;")
        layout.addWidget(self.hint)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("確定")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)
        self._choose(PART)

    def _choose(self, kind: str) -> None:
        self.choice = kind
        for k, button in self.buttons.items():
            button.setChecked(k == kind)
        self.hint.setText(self.buttons[kind].toolTip())


def ask_new_kind(parent: QWidget | None) -> str | None:
    """Show the dialog; ``"part"``, ``"assembly"`` or ``None`` when cancelled."""
    dialog = NewDocumentDialog(parent)
    try:
        return dialog.choice if dialog.exec() == QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()
