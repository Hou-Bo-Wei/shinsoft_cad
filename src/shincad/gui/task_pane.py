"""SolidWorks' Task Pane: a thin vertical icon strip at the right edge; its panel slides out.

Collapsed by default. Clicking an icon opens its panel next to the strip, clicking the open icon
again closes it. Tabs are icon-only with a tooltip (like SolidWorks), so the strip stays one narrow
column however many tabs there are and never needs scroll arrows. The first tab is 「AI 助手」;
more are added with ``add_tab``.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QToolButton, QVBoxLayout, QWidget

from shincad.gui import icons

PANEL_WIDTH = 380
PANEL_MIN_WIDTH = 240
BUTTON_SIZE = 34
ICON_SIZE = 24

#: Tab name -> icon of the strip button; unknown names get their first character instead.
TAB_ICONS = {"AI 助手": "ai", "設計庫": "pane_library", "最近文件": "pane_recent", "文件復原": "pane_recovery"}


def _letter_icon(name: str) -> QIcon:
    pixmap = QPixmap(ICON_SIZE * 2, ICON_SIZE * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor("#2f4b73"))
    font = QFont()
    font.setBold(True)
    font.setPixelSize(ICON_SIZE + 12)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, name[:1] or "?")
    painter.end()
    return QIcon(pixmap)


class _Strip(QWidget):
    """The column of tab buttons (what used to be a QTabBar)."""

    clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(2, 2, 2, 2)
        column.setSpacing(2)
        column.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._column = column
        self.buttons: list[QToolButton] = []
        self._current = -1

    def addTab(self, name: str, icon: QIcon) -> int:  # noqa: N802  (QTabBar-like API)
        button = QToolButton(self)
        button.setObjectName(f"task_pane_tab_{len(self.buttons)}")
        button.setIcon(icon)
        button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        button.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        button.setToolTip(name)
        button.setAccessibleName(name)
        button.setCheckable(True)
        button.setAutoRaise(True)
        button.setProperty("tab_name", name)
        index = len(self.buttons)
        button.clicked.connect(lambda _=False, i=index: self.clicked.emit(i))
        self.buttons.append(button)
        self._column.addWidget(button)
        if self._current < 0:
            self._current = 0
        return index

    def count(self) -> int:
        return len(self.buttons)

    def tabText(self, index: int) -> str:  # noqa: N802
        return self.buttons[index].property("tab_name")

    def currentIndex(self) -> int:  # noqa: N802
        return self._current

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        self._current = index

    def set_checked(self, index: int | None) -> None:
        """Show which tab's panel is open (None: none)."""
        for i, button in enumerate(self.buttons):
            button.setChecked(i == index)


class TaskPane(QWidget):
    """Vertical icon strip plus a stack of panels that is shown only while a tab is open."""

    #: The panel was opened or closed.
    expanded_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.stack = QStackedWidget(self)
        self.stack.setMinimumWidth(PANEL_MIN_WIDTH)
        self.stack.hide()
        row.addWidget(self.stack, 1)
        self.strip = _Strip(self)
        self.strip.clicked.connect(self._clicked)
        row.addWidget(self.strip, 0, Qt.AlignmentFlag.AlignTop)
        self._open = False
        self._apply_width()

    # -- tabs ----------------------------------------------------------------------------------------

    def add_tab(self, name: str, widget: QWidget, icon_name: str | None = None) -> int:
        icon = icons.icon(icon_name or TAB_ICONS.get(name, ""))
        index = self.strip.addTab(name, icon if not icon.isNull() else _letter_icon(name))
        self.stack.addWidget(widget)
        self._apply_width()
        return index

    def tab_names(self) -> list[str]:
        return [self.strip.tabText(i) for i in range(self.strip.count())]

    @property
    def expanded(self) -> bool:
        return self._open

    def current_name(self) -> str:
        return self.strip.tabText(self.strip.currentIndex()) if self.strip.count() else ""

    def expand(self, name: str | None = None) -> bool:
        """Open the panel of tab ``name`` (the current one by default)."""
        if name is not None:
            index = next((i for i in range(self.strip.count()) if self.strip.tabText(i) == name), -1)
            if index < 0:
                return False
            self.strip.setCurrentIndex(index)
        if self.strip.count() == 0:
            return False
        self.stack.setCurrentIndex(self.strip.currentIndex())
        self._set_open(True)
        return True

    def collapse(self) -> None:
        self._set_open(False)

    def _clicked(self, index: int) -> None:
        if self._open and index == self.stack.currentIndex():
            self.collapse()
        else:
            self.strip.setCurrentIndex(index)
            self.expand()

    def _set_open(self, flag: bool) -> None:
        changed = flag != self._open
        self._open = flag
        self.stack.setVisible(flag)
        self.strip.set_checked(self.stack.currentIndex() if flag else None)
        self._apply_width()
        if changed:
            self.expanded_changed.emit(flag)

    def _apply_width(self) -> None:
        strip = self.strip.sizeHint().width()
        if self._open:
            self.setMinimumWidth(strip + PANEL_MIN_WIDTH)
            self.setMaximumWidth(16_777_215)
        else:
            self.setFixedWidth(strip)

    def collapsed_width(self) -> int:
        return self.strip.sizeHint().width()
