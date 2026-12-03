"""S 鍵快捷列: the popup toolbar of context commands that opens at the cursor (SolidWorks' shortcut bar)."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAction, QCursor, QFontMetrics, QGuiApplication
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QToolButton, QVBoxLayout

from shincad.core.options import CONTEXTS

__all__ = ["SToolbar"]

COLUMNS = 5
BUTTON_SIZE = QSize(66, 58)
#: The buttons widen to the longest command name (never cut it); this caps the width.
MAX_BUTTON_WIDTH = 132


class SToolbar(QFrame):
    """A frameless popup with one button per command; a click runs the command and closes the bar, Esc or a click elsewhere just closes it."""

    #: A command was chosen (its action id).
    chosen = Signal(str)

    def __init__(self, parent=None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("s_toolbar")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            "#s_toolbar { background: #fbfcfe; border: 1px solid #7d8da3; }"
            "QToolButton { border: 1px solid transparent; border-radius: 3px; padding: 2px; }"
            "QToolButton:hover { background: #e3effc; border-color: #9cbbe0; }"
        )
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 4, 6, 6)
        column.setSpacing(3)
        self.title = QLabel("")
        self.title.setStyleSheet("color: #5c6b7f; font-size: 11px;")
        column.addWidget(self.title)
        self._grid = QGridLayout()
        self._grid.setSpacing(2)
        column.addLayout(self._grid)
        self.buttons: dict[str, QToolButton] = {}

    def populate(self, context: str, items: list[tuple[str, QAction]]) -> None:
        """Show the commands ``(action id, action)`` of ``context`` (a key of ``CONTEXTS``)."""
        self.title.setText(f"S 鍵快捷列 — {CONTEXTS.get(context, context)}")
        while self._grid.count():
            item = self._grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.buttons = {}
        font = self.font()
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.0))
        widest = max((QFontMetrics(font).horizontalAdvance(action.text().replace("&", "")) for _, action in items), default=0)
        width = min(max(BUTTON_SIZE.width(), widest + 14), MAX_BUTTON_WIDTH)
        for index, (action_id, action) in enumerate(items):
            button = QToolButton(self)
            button.setObjectName(f"s_{action_id}")
            button.setDefaultAction(action)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(28, 28))
            button.setFixedSize(width, BUTTON_SIZE.height())
            button.setAutoRaise(True)
            button.setFont(font)
            button.setToolTip(action.toolTip() or action.text().replace("&", ""))
            button.clicked.connect(lambda _checked=False, i=action_id: self._picked(i))
            self._grid.addWidget(button, index // COLUMNS, index % COLUMNS)
            self.buttons[action_id] = button
        if not items:
            empty = QLabel("這個情境沒有快捷指令（工具 → 自訂 → S 鍵快捷列 可以加入）")
            empty.setWordWrap(True)
            empty.setMaximumWidth(220)
            self._grid.addWidget(empty, 0, 0)
        self.adjustSize()

    def _picked(self, action_id: str) -> None:
        self.close()
        self.chosen.emit(action_id)

    def popup_at(self, global_pos: QPoint | None = None) -> None:
        """Open with the bar centred on ``global_pos`` (the cursor by default), kept inside the screen."""
        pos = QCursor.pos() if global_pos is None else global_pos
        self.adjustSize()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        x = min(max(pos.x() - self.width() // 2, area.left()), area.right() - self.width())
        y = min(max(pos.y() - self.height() // 2, area.top()), area.bottom() - self.height())
        self.move(x, y)
        self.show()
