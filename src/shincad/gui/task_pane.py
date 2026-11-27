"""SolidWorks' Task Pane: a thin vertical tab strip at the right edge; its panel slides out.

Collapsed by default. Clicking a tab opens its panel next to the strip, clicking the open tab
again (or 收合) closes it. The first tab is 「AI 助手」; more can be added later with ``add_tab``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QTabBar, QWidget

PANEL_WIDTH = 320
PANEL_MIN_WIDTH = 240


class TaskPane(QWidget):
    """Vertical tab strip plus a stack of panels that is shown only while a tab is open."""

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
        self.strip = QTabBar(self)
        self.strip.setShape(QTabBar.Shape.RoundedEast)
        self.strip.setExpanding(False)
        self.strip.setDocumentMode(True)
        self.strip.setDrawBase(False)
        self.strip.tabBarClicked.connect(self._clicked)
        row.addWidget(self.strip, 0, Qt.AlignmentFlag.AlignTop)
        self._open = False
        self._apply_width()

    # -- tabs ----------------------------------------------------------------------------------------

    def add_tab(self, name: str, widget: QWidget) -> int:
        index = self.strip.addTab(name)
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
