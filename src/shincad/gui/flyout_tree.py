"""SolidWorks' fly-out FeatureManager: the design tree at the top-left of the graphics area.

Shown while the PropertyManager has taken over the left pane, so features and planes can still
be picked. It is the very same tree widget the left pane normally shows, moved here for as long
as the PropertyManager is open; a header button collapses it down to the part name.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QFrame, QToolButton, QTreeWidget, QVBoxLayout, QWidget

WIDTH_PX = 240
MAX_HEIGHT_PX = 260
MARGIN_PX = 8
HEADER_PX = 24


class FlyoutTree(QFrame):
    """A collapsible frame over the viewport's top-left corner that hosts the feature tree."""

    def __init__(self, viewport: QWidget) -> None:
        super().__init__(viewport)
        self._viewport = viewport
        self._tree: QTreeWidget | None = None
        self._collapsed = False
        # A native window so it stays above the embedded OpenGL view.
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
        self.setObjectName("flyoutTree")
        self.setStyleSheet(
            "#flyoutTree { background: rgba(255,255,255,240); border: 1px solid #9aa6b4; }"
        )
        column = QVBoxLayout(self)
        column.setContentsMargins(2, 2, 2, 2)
        column.setSpacing(2)
        self.header = QToolButton(self)
        self.header.setAutoRaise(True)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setArrowType(Qt.ArrowType.DownArrow)
        self.header.setFixedHeight(HEADER_PX)
        self.header.setToolTip("展開或收合特徵樹")
        self.header.clicked.connect(self.toggle_collapsed)
        column.addWidget(self.header)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        column.addLayout(self.body, 1)
        viewport.installEventFilter(self)
        self.hide()

    # -- content ---------------------------------------------------------------------------------

    @property
    def tree(self) -> QTreeWidget | None:
        return self._tree

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def set_title(self, text: str) -> None:
        self.header.setText(text)

    def attach(self, tree: QTreeWidget) -> None:
        """Host ``tree`` and show the fly-out."""
        if self._tree is not tree:
            tree.setParent(self)
            self.body.addWidget(tree)
            self._tree = tree
        tree.setVisible(not self._collapsed)
        self._reposition()
        self.show()
        self.raise_()

    def detach(self) -> QTreeWidget | None:
        """Give the tree up and hide the fly-out."""
        tree, self._tree = self._tree, None
        if tree is not None:
            self.body.removeWidget(tree)
            tree.setParent(None)
        self.hide()
        return tree

    def toggle_collapsed(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, flag: bool) -> None:
        self._collapsed = flag
        self.header.setArrowType(Qt.ArrowType.RightArrow if flag else Qt.ArrowType.DownArrow)
        if self._tree is not None:
            self._tree.setVisible(not flag)
        self._reposition()

    # -- placement -----------------------------------------------------------------------------------

    def _reposition(self) -> None:
        height = HEADER_PX + 8
        if not self._collapsed:
            height = min(MAX_HEIGHT_PX, max(HEADER_PX + 80, self._viewport.height() // 2))
        self.setGeometry(MARGIN_PX, MARGIN_PX, WIDTH_PX, height)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if obj is self._viewport and event.type() == QEvent.Type.Resize and not self.isHidden():
            self._reposition()
            self.raise_()
        return False
