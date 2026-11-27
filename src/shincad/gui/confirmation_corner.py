"""SolidWorks-style confirmation corner: ✓ / ✗ icons at the viewport's top-right."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QToolButton, QWidget

from shincad.gui.icons import icon

BUTTON_PX = 40
MARGIN_PX = 10


class ConfirmationCorner(QFrame):
    """Two big buttons floating over the 3D view while a sketch or a feature form is open."""

    confirmed = Signal()
    cancelled = Signal()

    def __init__(self, viewport: QWidget) -> None:
        super().__init__(viewport)
        self._viewport = viewport
        # A native window so it stays above the embedded OpenGL view.
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setObjectName("confirmationCorner")
        self.setStyleSheet(
            "#confirmationCorner { background: rgba(255,255,255,235); border: 1px solid #9aa6b4; border-radius: 6px; }"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(4)
        self.confirm_button = self._button("confirm", "確認（Ctrl+Enter）", self.confirmed)
        self.cancel_button = self._button("cancel", "取消", self.cancelled)
        row.addWidget(self.confirm_button)
        row.addWidget(self.cancel_button)
        viewport.installEventFilter(self)
        self.hide()

    def _button(self, icon_name: str, tip: str, signal: Signal) -> QToolButton:
        button = QToolButton(self)
        button.setIcon(icon(icon_name))
        button.setIconSize(QSize(BUTTON_PX - 8, BUTTON_PX - 8))
        button.setFixedSize(BUTTON_PX, BUTTON_PX)
        button.setAutoRaise(True)
        button.setToolTip(tip)
        button.clicked.connect(lambda: signal.emit())
        return button

    def set_open(self, is_open: bool) -> None:
        """Show or hide the corner."""
        if is_open:
            self._reposition()
            self.show()
            self.raise_()
        else:
            self.hide()

    def _reposition(self) -> None:
        self.adjustSize()
        self.move(max(0, self._viewport.width() - self.width() - MARGIN_PX), MARGIN_PX)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if obj is self._viewport and event.type() == QEvent.Type.Resize and self.isVisible():
            self._reposition()
            self.raise_()
        return False
