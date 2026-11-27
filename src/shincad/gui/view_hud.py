"""SolidWorks' Heads-up View toolbar: a small button row at the top-centre of the graphics area."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QToolButton, QWidget

from shincad.gui.icons import icon

BUTTON_PX = 30
ICON_PX = 24
MARGIN_PX = 6


class ViewHud(QFrame):
    """Floating row of view buttons; drop-down buttons open a menu."""

    def __init__(self, viewport: QWidget) -> None:
        super().__init__(viewport)
        self._viewport = viewport
        # A native window so it stays above the embedded OpenGL view (and so it cannot be truly
        # transparent: it is a light bar).
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setObjectName("viewHud")
        self.setStyleSheet(
            "#viewHud { background: rgba(250,251,253,235); border: 1px solid #b5bfcc; }"
            "QToolButton { border: 1px solid transparent; border-radius: 4px; }"
            "QToolButton:hover { background: #dbe8f7; border-color: #9fb9d8; }"
            "QToolButton:checked { background: #c7dcf4; border-color: #7da3d1; }"
            "QToolButton::menu-indicator { subcontrol-position: right bottom; subcontrol-origin: padding; }"
        )
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(4, 3, 4, 3)
        self._row.setSpacing(2)
        self.buttons: list[QToolButton] = []
        viewport.installEventFilter(self)
        self.hide()

    def add_action(self, action: QAction) -> QToolButton:
        button = self._new_button()
        button.setDefaultAction(action)
        return button

    def add_menu(self, icon_name: str, tooltip: str, menu: QMenu) -> QToolButton:
        """A button that opens ``menu`` when clicked."""
        button = self._new_button()
        button.setIcon(icon(icon_name))
        button.setToolTip(tooltip)
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        return button

    def add_separator(self) -> None:
        line = QFrame(self)
        line.setFrameShape(QFrame.Shape.VLine)
        line.setFrameShadow(QFrame.Shadow.Plain)
        line.setStyleSheet("color: #c5cdd8;")
        self._row.addWidget(line)

    def _new_button(self) -> QToolButton:
        button = QToolButton(self)
        button.setAutoRaise(True)
        button.setIconSize(QSize(ICON_PX, ICON_PX))
        button.setMinimumSize(BUTTON_PX, BUTTON_PX)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._row.addWidget(button)
        self.buttons.append(button)
        return button

    def present(self) -> None:
        """Show the bar over the viewport."""
        self.adjustSize()
        self._reposition()
        self.show()
        self.raise_()

    def _reposition(self) -> None:
        self.adjustSize()
        self.move(max(0, (self._viewport.width() - self.width()) // 2), MARGIN_PX)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if obj is self._viewport and event.type() == QEvent.Type.Resize and not self.isHidden():
            self._reposition()
            self.raise_()
        return False
