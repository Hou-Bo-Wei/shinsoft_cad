"""Tabbed command bar above the viewport (SolidWorks 「CommandManager」).

Each tab holds big icon buttons bound to ``QAction``s, so enabling, checking and
shortcuts stay owned by the actions. Buttons show only the icon (the tooltip
carries name, description and shortcut); the right-click option 「顯示文字」 puts
the name under each icon and is remembered in ``QSettings``.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QTabWidget, QToolButton, QWidget

ICON_PX = 32
SETTINGS_KEY = "commandManager/showText"


class CommandManager(QWidget):
    """Tab strip of icon-button pages."""

    #: The 「顯示文字」 option changed.
    show_text_changed = Signal(bool)

    def __init__(self, settings: QSettings | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else QSettings("ShinSoft", "ShinCAD")
        self._show_text = self._read_show_text()
        self._pages: dict[str, QWidget] = {}
        self._buttons: dict[str, list[QToolButton]] = {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget(self)
        self.tabs.setDocumentMode(True)
        self.tabs.setTabPosition(QTabWidget.TabPosition.South)
        layout.addWidget(self.tabs)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.tabs.tabBar().setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabs.tabBar().customContextMenuRequested.connect(
            lambda pos: self._show_context_menu(self.tabs.tabBar().mapTo(self, pos))
        )
        self.show_text_action = QAction("顯示文字", self)
        self.show_text_action.setCheckable(True)
        self.show_text_action.setChecked(self._show_text)
        self.show_text_action.toggled.connect(self.set_show_text)

    # -- building ---------------------------------------------------------------------------

    def add_tab(self, name: str, items: list[QAction | None]) -> None:
        """Add a tab; ``None`` entries are separators."""
        page = QWidget()
        page.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        page.customContextMenuRequested.connect(lambda pos, p=page: self._show_context_menu(p.mapTo(self, pos)))
        row = QHBoxLayout(page)
        row.setContentsMargins(6, 3, 6, 3)
        row.setSpacing(3)
        buttons: list[QToolButton] = []
        for item in items:
            if item is None:
                line = QFrame()
                line.setFrameShape(QFrame.Shape.VLine)
                line.setFrameShadow(QFrame.Shadow.Sunken)
                row.addWidget(line)
                continue
            button = QToolButton()
            button.setDefaultAction(item)
            button.setIconSize(QSize(ICON_PX, ICON_PX))
            button.setAutoRaise(True)
            button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            button.customContextMenuRequested.connect(
                lambda pos, b=button: self._show_context_menu(b.mapTo(self, pos))
            )
            row.addWidget(button)
            buttons.append(button)
        row.addStretch(1)
        self.tabs.addTab(page, name)
        self._pages[name] = page
        self._buttons[name] = buttons
        self._apply_text_mode()

    # -- tabs -------------------------------------------------------------------------------------

    def tab_names(self) -> list[str]:
        return [self.tabs.tabText(i) for i in range(self.tabs.count())]

    def current_tab(self) -> str:
        return self.tabs.tabText(self.tabs.currentIndex())

    def set_current_tab(self, name: str) -> bool:
        page = self._pages.get(name)
        if page is None:
            return False
        self.tabs.setCurrentWidget(page)
        return True

    def buttons(self, tab: str) -> list[QToolButton]:
        return list(self._buttons.get(tab, []))

    def button_for(self, action: QAction) -> QToolButton | None:
        for buttons in self._buttons.values():
            for button in buttons:
                if button.defaultAction() is action:
                    return button
        return None

    # -- text under icons ----------------------------------------------------------------------------

    @property
    def show_text(self) -> bool:
        return self._show_text

    def _read_show_text(self) -> bool:
        value = self._settings.value(SETTINGS_KEY, False)
        return value in (True, "true", "True", 1, "1")

    def set_show_text(self, flag: bool) -> None:
        flag = bool(flag)
        if self.show_text_action.isChecked() != flag:
            self.show_text_action.setChecked(flag)
            return
        if flag == self._show_text and self._settings.contains(SETTINGS_KEY):
            return
        self._show_text = flag
        self._settings.setValue(SETTINGS_KEY, flag)
        self._apply_text_mode()
        self.show_text_changed.emit(flag)

    def _apply_text_mode(self) -> None:
        style = (
            Qt.ToolButtonStyle.ToolButtonTextUnderIcon if self._show_text else Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        height = ICON_PX + (34 if self._show_text else 18)
        for buttons in self._buttons.values():
            for button in buttons:
                button.setToolButtonStyle(style)
                button.setMinimumWidth(ICON_PX + 12)
        self.tabs.setFixedHeight(height + self.tabs.tabBar().sizeHint().height())

    def _show_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction(self.show_text_action)
        menu.exec(self.mapToGlobal(pos))
