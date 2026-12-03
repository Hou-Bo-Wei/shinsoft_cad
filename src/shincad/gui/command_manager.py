"""Tabbed command bar above the viewport (SolidWorks 「CommandManager」).

Each tab is a row of big icon buttons with the name under the icon (SolidWorks'
「使用大型按鈕並顯示文字」), bound to ``QAction``s so enabling, checking and shortcuts stay
owned by the actions. The tabs sit below the button row. When the window is too
narrow for a row, the bar falls back like SolidWorks does: first the text goes, then
the icons get smaller; it never scrolls sideways. The right-click option 「顯示文字」
turns the text off for good (remembered in ``QSettings``).
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QAction
from shincad.gui.icons import icon, icon_path
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QMenu,
    QSizePolicy,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

ICON_PX = 32
SETTINGS_KEY = "commandManager/showText"
#: Fallback ladder, widest first: (text under the icons, icon size in px).
LAYOUT_MODES = ((True, 32), (False, 32), (False, 26), (False, 20))
#: Icon size of the small stacked buttons (text beside the icon in the first mode).
STACK_ICON_PX = 16
#: Height of the button row.
ROW_HEIGHT = 66
STACK_BUTTON_HEIGHT = 21
PAGE_MARGIN = 6
PAGE_SPACING = 3
MIN_WIDTH = 320


def _split_button_style() -> str:
    """Style sheet that draws the drop-down half of a split button as a clear 「▾」 (the native arrow is a faint chevron)."""
    on, off = icon_path("menu_arrow"), icon_path("menu_arrow_off")
    if on is None or off is None:
        return ""
    return (
        "QToolButton:hover { background: #e8f1fc; }"
        "QToolButton::menu-button { border-left: 1px solid #c4c4c4; width: 14px; }"
        f"QToolButton::menu-button:hover {{ background: #dbe9fa; }}"
        f"QToolButton::menu-arrow {{ image: url({on.as_posix()}); width: 10px; height: 10px; }}"
        f"QToolButton::menu-arrow:disabled {{ image: url({off.as_posix()}); }}"
    )


class CommandGroup:
    """Several related commands behind one button with a drop-down (SolidWorks 「直線 ▾」).

    The button shows the member used last (the first one at the start); clicking it runs that
    member, the arrow opens the list of all of them.
    """

    def __init__(self, *actions: QAction) -> None:
        self.actions: tuple[QAction, ...] = tuple(actions)


class CommandMenu:
    """A button with its own name and icon whose click opens a list (SolidWorks 「參考幾何 ▾」)."""

    def __init__(self, text: str, icon_name: str, *actions: QAction, tooltip: str = "") -> None:
        self.text = text
        self.icon_name = icon_name
        self.tooltip = tooltip or text
        self.actions: tuple[QAction, ...] = tuple(actions)


class CommandStack:
    """Two or three small buttons stacked in one column (SolidWorks groups related commands so)."""

    def __init__(self, *actions: QAction) -> None:
        self.actions: tuple[QAction, ...] = tuple(actions)


class CommandManager(QWidget):
    """Tab strip of icon-button rows."""

    #: The 「顯示文字」 option changed.
    show_text_changed = Signal(bool)
    #: The automatic layout (text under icons / icon size) of some tab changed.
    layout_changed = Signal()

    def __init__(self, settings: QSettings | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else QSettings("ShinSoft", "ShinCAD")
        self._show_text = self._read_show_text()
        self._pages: dict[str, QWidget] = {}
        self._buttons: dict[str, list[QToolButton]] = {}
        self._big: dict[str, list[QToolButton]] = {}
        self._small: dict[str, list[QToolButton]] = {}
        self._widgets: dict[str, list[QWidget]] = {}
        self._groups: dict[QToolButton, CommandGroup] = {}
        self._modes: dict[str, tuple[bool, int]] = {}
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

    def add_tab(self, name: str, items: list[QAction | CommandGroup | CommandMenu | CommandStack | None]) -> None:
        """Add a tab; ``None`` entries are separators, a :class:`CommandGroup` is a button with a
        drop-down and a :class:`CommandStack` a column of small buttons."""
        page = QWidget()
        page.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        page.customContextMenuRequested.connect(lambda pos, p=page: self._show_context_menu(p.mapTo(self, pos)))
        row = QHBoxLayout(page)
        row.setContentsMargins(PAGE_MARGIN, 3, PAGE_MARGIN, 3)
        row.setSpacing(PAGE_SPACING)
        buttons: list[QToolButton] = []
        big: list[QToolButton] = []
        small: list[QToolButton] = []
        widgets: list[QWidget] = []
        for item in items:
            if item is None:
                line = QFrame()
                line.setFrameShape(QFrame.Shape.VLine)
                line.setFrameShadow(QFrame.Shadow.Sunken)
                row.addWidget(line)
                widgets.append(line)
                continue
            if isinstance(item, (CommandGroup, CommandStack)) and len(item.actions) == 1:
                item = item.actions[0]
            if isinstance(item, CommandStack):
                column = QWidget()
                column_layout = QVBoxLayout(column)
                column_layout.setContentsMargins(0, 0, 0, 0)
                column_layout.setSpacing(0)
                for action in item.actions:
                    button = self._make_button(small_button=True)
                    button.setDefaultAction(action)
                    column_layout.addWidget(button)
                    buttons.append(button)
                    small.append(button)
                row.addWidget(column, 0, Qt.AlignmentFlag.AlignVCenter)
                widgets.append(column)
                continue
            button = self._make_button()
            if isinstance(item, CommandMenu):
                self._make_menu_button(button, item)
            elif isinstance(item, CommandGroup):
                self._make_group_button(button, item)
            else:
                button.setDefaultAction(item)
            row.addWidget(button)
            buttons.append(button)
            big.append(button)
            widgets.append(button)
        row.addStretch(1)
        self.tabs.addTab(page, name)
        self._pages[name] = page
        self._buttons[name] = buttons
        self._big[name] = big
        self._small[name] = small
        self._widgets[name] = widgets
        self.tabs.setFixedHeight(ROW_HEIGHT + 2 * 3 + max(24, self.tabs.tabBar().sizeHint().height()) + 4)
        self._fit()

    def _make_button(self, small_button: bool = False) -> QToolButton:
        button = QToolButton()
        button.setAutoRaise(True)
        if small_button:
            button.setFixedHeight(STACK_BUTTON_HEIGHT)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            button.setFixedHeight(ROW_HEIGHT)
        button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        button.customContextMenuRequested.connect(lambda pos, b=button: self._show_context_menu(b.mapTo(self, pos)))
        return button

    def _make_menu_button(self, button: QToolButton, entry: CommandMenu) -> None:
        menu = QMenu(button)
        for action in entry.actions:
            menu.addAction(action)
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setIcon(icon(entry.icon_name))
        button.setText(entry.text)
        button.setToolTip(entry.tooltip)
        self._groups[button] = CommandGroup(*entry.actions)

    def _make_group_button(self, button: QToolButton, group: CommandGroup) -> None:
        menu = QMenu(button)
        for action in group.actions:
            menu.addAction(action)
        menu.triggered.connect(button.setDefaultAction)
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setDefaultAction(group.actions[0])
        button.setStyleSheet(_split_button_style())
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

    # -- text under icons, fallback ------------------------------------------------------------------

    @property
    def show_text(self) -> bool:
        """The user's option (the text may still be hidden when the window is too narrow)."""
        return self._show_text

    def mode_of(self, tab: str) -> tuple[bool, int]:
        """(text shown under the icons, icon size in px) of a tab at the moment."""
        return self._modes.get(tab, LAYOUT_MODES[0])

    @property
    def text_visible(self) -> bool:
        """True while the names are actually shown under the icons of the current tab."""
        return self.mode_of(self.current_tab())[0]

    @property
    def icon_px(self) -> int:
        return self.mode_of(self.current_tab())[1]

    def _read_show_text(self) -> bool:
        value = self._settings.value(SETTINGS_KEY, True)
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
        self._fit()
        self.show_text_changed.emit(flag)

    def _apply_mode(self, name: str, mode: tuple[bool, int]) -> None:
        with_text, size = mode
        big_style = Qt.ToolButtonStyle.ToolButtonTextUnderIcon if with_text else Qt.ToolButtonStyle.ToolButtonIconOnly
        small_style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon if with_text else Qt.ToolButtonStyle.ToolButtonIconOnly
        for button in self._big[name]:
            button.setToolButtonStyle(big_style)
            button.setIconSize(QSize(size, size))
        for button in self._small[name]:
            button.setToolButtonStyle(small_style)
            button.setIconSize(QSize(STACK_ICON_PX, STACK_ICON_PX))
        self._modes[name] = mode

    def _needed_width(self, name: str) -> int:
        """Width a tab's row takes in the mode applied now (sums the buttons' own size hints)."""
        total = 2 * PAGE_MARGIN
        widgets = self._widgets[name]
        for widget in widgets:
            if isinstance(widget, QToolButton):
                total += widget.sizeHint().width()
            elif isinstance(widget, QFrame):
                total += widget.frameWidth() * 2 + 2
            else:
                total += max((b.sizeHint().width() for b in widget.findChildren(QToolButton)), default=0)
        return total + PAGE_SPACING * max(0, len(widgets) - 1)

    def _fit(self) -> None:
        """Per tab: the richest layout mode in which the whole row fits the current width."""
        modes = [m for m in LAYOUT_MODES if self._show_text or not m[0]]
        available = self.width() if self.isVisible() or self.width() > 100 else 10_000
        changed = False
        for name in self._pages:
            before = self._modes.get(name)
            chosen = modes[-1]
            for mode in modes:
                self._apply_mode(name, mode)
                if self._needed_width(name) <= available:
                    chosen = mode
                    break
            if chosen != self._modes[name]:
                self._apply_mode(name, chosen)
            changed = changed or chosen != before
        if changed:
            self.layout_changed.emit()

    def minimumSizeHint(self) -> QSize:
        """Narrow windows are fine: the rows fall back to smaller buttons (never widen the window)."""
        return QSize(MIN_WIDTH, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
        self._fit()

    def _show_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction(self.show_text_action)
        menu.exec(self.mapToGlobal(pos))
