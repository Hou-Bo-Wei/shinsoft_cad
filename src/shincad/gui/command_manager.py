"""Tabbed command bar above the viewport (SolidWorks 「CommandManager」).

Each tab holds big icon buttons bound to ``QAction``s, so enabling, checking and
shortcuts stay owned by the actions. Buttons show only the icon (the tooltip
carries name, description and shortcut); the right-click option 「顯示文字」 puts
the name under each icon and is remembered in ``QSettings``.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QScrollArea, QTabWidget, QToolButton, QWidget

ICON_PX = 32
SETTINGS_KEY = "commandManager/showText"
#: Height reserved for the slim horizontal scroll bar of a page that is wider than the window.
SCROLL_PX = 10
SCROLL_STYLE = (
    "QScrollBar:horizontal { height: 8px; background: transparent; margin: 0; }"
    "QScrollBar::handle:horizontal { background: #b8b8b8; border-radius: 4px; min-width: 30px; }"
    "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }"
    "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }"
)


class CommandGroup:
    """Several related commands behind one button with a drop-down (SolidWorks 「直線 ▾」).

    The button shows the member used last (the first one at the start); clicking it runs that
    member, the arrow opens the list of all of them.
    """

    def __init__(self, *actions: QAction) -> None:
        self.actions: tuple[QAction, ...] = tuple(actions)


class _RibbonScroll(QScrollArea):
    """A page of buttons: too wide for the window it scrolls sideways, the wheel included."""

    def wheelEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        bar = self.horizontalScrollBar()
        if bar.maximum() > 0:
            delta = event.angleDelta().y() or event.angleDelta().x()
            bar.setValue(bar.value() - delta)
            event.accept()
        else:
            super().wheelEvent(event)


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
        self._groups: dict[QToolButton, CommandGroup] = {}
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

    def add_tab(self, name: str, items: list[QAction | CommandGroup | None]) -> None:
        """Add a tab; ``None`` entries are separators, a :class:`CommandGroup` is a button with a drop-down."""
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
            if isinstance(item, CommandGroup) and len(item.actions) == 1:
                item = item.actions[0]
            button = QToolButton()
            if isinstance(item, CommandGroup):
                self._make_group_button(button, item)
            else:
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
        # A page wider than the window scrolls instead of widening the window.
        scroll = _RibbonScroll()
        scroll.setWidget(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setStyleSheet(SCROLL_STYLE)
        self.tabs.addTab(scroll, name)
        self._pages[name] = scroll
        self._buttons[name] = buttons
        self._apply_text_mode()

    def _make_group_button(self, button: QToolButton, group: CommandGroup) -> None:
        menu = QMenu(button)
        for action in group.actions:
            menu.addAction(action)
        menu.triggered.connect(button.setDefaultAction)
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setDefaultAction(group.actions[0])
        self._groups[button] = group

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
        """The button that runs ``action`` (for a member of a drop-down group: the group's button)."""
        for buttons in self._buttons.values():
            for button in buttons:
                group = self._groups.get(button)
                if button.defaultAction() is action or (group is not None and action in group.actions):
                    return button
        return None

    def actions_in(self, tab: str) -> list[QAction]:
        """Every command of a tab, drop-down members included, in order."""
        out: list[QAction] = []
        for button in self._buttons.get(tab, []):
            group = self._groups.get(button)
            if group is not None:
                out.extend(group.actions)
            else:
                out.append(button.defaultAction())
        return out

    def group_of(self, action: QAction) -> CommandGroup | None:
        for group in self._groups.values():
            if action in group.actions:
                return group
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
        self.tabs.setFixedHeight(height + SCROLL_PX + self.tabs.tabBar().sizeHint().height())

    def _show_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction(self.show_text_action)
        menu.exec(self.mapToGlobal(pos))
