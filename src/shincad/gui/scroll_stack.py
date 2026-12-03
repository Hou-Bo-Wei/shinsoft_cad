"""A QStackedWidget whose pages scroll instead of forcing the window to be as tall as the tallest page.

Left-pane panels (mate, explode, route, property forms) can be taller than a 1280x720 screen. A plain
QStackedWidget reports the largest page's minimum height, so the window could not shrink below it. Here each
panel sits in a QScrollArea; the stack API (``currentWidget``, ``indexOf``, ``insertWidget`` ...) still deals in
the panels themselves, so callers do not notice. Widgets that scroll by themselves (trees, lists) are not wrapped.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractScrollArea, QFrame, QScrollArea, QStackedWidget, QWidget


class _PageScroll(QScrollArea):
    def __init__(self, page: QWidget) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setWidget(page)


def scrollable(widget: QWidget) -> QScrollArea:
    """``widget`` in a frameless scroll area, so that a tall form does not raise the window's minimum height."""
    return _PageScroll(widget)


class ScrollStack(QStackedWidget):
    """Stack of pages; every page that does not scroll itself is wrapped in a scroll area."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.currentChanged.connect(lambda _index: self._sync_pages())

    def _sync_pages(self) -> None:
        """Hide the pages of the other tabs explicitly, as a plain QStackedWidget does (``page.isHidden()`` keeps its meaning)."""
        current = super().currentWidget()
        for index in range(self.count()):
            child = QStackedWidget.widget(self, index)
            if isinstance(child, _PageScroll) and child.widget() is not None:
                child.widget().setHidden(child is not current)

    @staticmethod
    def _wrap(widget: QWidget) -> QWidget:
        if isinstance(widget, (QAbstractScrollArea, _PageScroll)):
            return widget
        return _PageScroll(widget)

    @staticmethod
    def _area(widget: QWidget) -> QWidget:
        """The stack child that holds ``widget`` (the widget itself when it is not wrapped)."""
        outer = widget.parentWidget().parentWidget() if widget.parentWidget() is not None else None
        return outer if isinstance(outer, _PageScroll) and outer.widget() is widget else widget

    @staticmethod
    def _page(child: QWidget | None) -> QWidget | None:
        return child.widget() if isinstance(child, _PageScroll) else child

    def addWidget(self, widget: QWidget) -> int:  # noqa: N802  (Qt API)
        index = super().addWidget(self._wrap(widget))
        self._sync_pages()
        return index

    def insertWidget(self, index: int, widget: QWidget) -> int:  # noqa: N802
        index = super().insertWidget(index, self._wrap(widget))
        self._sync_pages()
        return index

    def removeWidget(self, widget: QWidget) -> None:  # noqa: N802
        area = self._area(widget)
        super().removeWidget(area)
        if area is not widget:
            area.takeWidget()
            area.setParent(None)
            area.deleteLater()

    def indexOf(self, widget: QWidget) -> int:  # noqa: N802
        return super().indexOf(self._area(widget))

    def setCurrentWidget(self, widget: QWidget) -> None:  # noqa: N802
        super().setCurrentWidget(self._area(widget))

    def currentWidget(self) -> QWidget | None:  # noqa: N802
        return self._page(super().currentWidget())

    def widget(self, index: int) -> QWidget | None:
        return self._page(super().widget(index))
