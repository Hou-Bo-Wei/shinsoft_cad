"""Turn the target strings of a tutorial step (``tutorials.targets``) into widgets of a window: where to draw the highlight.

``resolve(window, target)`` gives a ``Resolved`` (the rectangle in the window's coordinates, computed fresh every time it
is asked, and a ``reveal`` that scrolls the widget into view) or None when the thing is not on screen right now (the form is
not open, the tab is hidden and has no tab strip...). A command button on a hidden CommandManager tab resolves to that tab.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow, QScrollArea, QToolButton, QTreeWidget, QWidget

from shincad.gui.shortcuts import ActionRegistry
from shincad.tutorials.targets import Target

__all__ = ["Resolved", "resolve", "resolve_all", "widget_rect"]


@dataclass
class Resolved:
    target: Target
    #: The rectangle to outline in the window's coordinates; None when it is not visible right now.
    rect: Callable[[], QRect | None]
    #: Scroll the widget into view (may do nothing).
    reveal: Callable[[], None]
    #: What it is, for tests and tooltips (e.g. the widget's class name).
    what: str = ""


def widget_rect(window: QWidget, widget: QWidget | None) -> QRect | None:
    """``widget``'s rectangle in ``window``'s coordinates when it is really visible there, else None."""
    if widget is None:
        return None
    try:
        if not widget.isVisible() or widget.width() <= 0 or widget.height() <= 0:
            return None
        rect = QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())
    except RuntimeError:  # the widget was deleted
        return None
    return rect.intersected(window.rect()) if rect.intersects(window.rect()) else None


def _reveal_widget(widget: QWidget | None) -> None:
    """Scroll every scroll area around ``widget`` so that it shows."""
    if widget is None:
        return
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea) and parent.widget() is not None:
            parent.ensureWidgetVisible(widget, 16, 16)
        parent = parent.parentWidget()


def _of_widget(window: QWidget, target: Target, widget: QWidget | None, what: str = "") -> Resolved | None:
    if widget is None:
        return None
    return Resolved(
        target, lambda w=widget: widget_rect(window, w), lambda w=widget: _reveal_widget(w), what or type(widget).__name__
    )


# -- actions ---------------------------------------------------------------------------------------------------------


def _registry(window: QWidget) -> ActionRegistry:
    registry = getattr(window, "_tutorial_registry", None)
    if registry is None:
        registry = ActionRegistry(window)
        window._tutorial_registry = registry  # type: ignore[attr-defined]
    else:
        registry.rescan()
    return registry


def _tab_of(window: QWidget, button: QToolButton) -> str | None:
    manager = getattr(window, "command_manager", None)
    if manager is None:
        return None
    for name in manager.tab_names():
        if button in manager.buttons(name):
            return name
    return None


def _tab_resolved(window: QWidget, target: Target, name: str) -> Resolved | None:
    manager = getattr(window, "command_manager", None)
    if manager is None or name not in manager.tab_names():
        return None
    bar = manager.tabs.tabBar()
    index = manager.tab_names().index(name)

    def rect() -> QRect | None:
        if not bar.isVisible():
            return None
        local = bar.tabRect(index)
        return QRect(bar.mapTo(window, local.topLeft()), local.size()).intersected(window.rect())

    return Resolved(target, rect, lambda: None, f"tab {name}")


def _action_button(window: QWidget, action: QAction) -> tuple[QWidget | None, str | None]:
    """The widget that shows ``action`` (and the CommandManager tab it is on, if any)."""
    manager = getattr(window, "command_manager", None)
    if manager is not None:
        button = manager.button_for(action)
        if button is not None:
            return button, _tab_of(window, button)
    for name in ("quick_access", "hud"):
        bar = getattr(window, name, None)
        if bar is None:
            continue
        if hasattr(bar, "widgetForAction"):
            widget = bar.widgetForAction(action)
            if widget is not None:
                return widget, None
        for button in bar.findChildren(QToolButton):
            if button.defaultAction() is action:
                return button, None
    return None, None


def _menu_title_rect(window: QMainWindow, wanted: QAction) -> Callable[[], QRect | None] | None:
    """The rectangle of the menu bar entry whose menu contains ``wanted`` (looked into every level)."""

    def has(menu, depth: int = 0) -> bool:  # type: ignore[no-untyped-def]
        if menu is None or depth > 4:
            return False
        return any(item is wanted or has(item.menu(), depth + 1) for item in menu.actions())

    bar = window.menuBar()
    for top in bar.actions():
        if has(top.menu()):
            def rect(top=top) -> QRect | None:  # type: ignore[no-untyped-def]
                if not bar.isVisible():
                    return None
                local = bar.actionGeometry(top)
                return QRect(bar.mapTo(window, local.topLeft()), local.size()).intersected(window.rect())

            return rect
    return None


def _resolve_action(window: QWidget, target: Target) -> Resolved | None:
    action = _registry(window).action(target.value)
    if action is None:
        return None
    button, tab = _action_button(window, action)
    manager = getattr(window, "command_manager", None)
    if button is not None and tab is not None and manager is not None and manager.current_tab() != tab:
        return _tab_resolved(window, target, tab)
    if button is not None:
        return _of_widget(window, target, button, "command button")
    if isinstance(window, QMainWindow):
        rect = _menu_title_rect(window, action)
        if rect is not None:
            return Resolved(target, rect, lambda: None, "menu title")
    return None


# -- the other kinds -------------------------------------------------------------------------------------------------


def _ui_widget(window: QWidget, name: str) -> QWidget | None:
    panel = getattr(window, "property_panel", None)
    left = getattr(window, "left_pane", None)
    if name == "viewport":
        return getattr(window, "viewport", None) or getattr(window, "view", None)  # the drawing window calls it view
    if name == "feature_tree":
        tree = getattr(window, "feature_tree", None) or getattr(window, "tree", None)
        return tree if tree is not None and tree.isVisible() else getattr(left, "tabs", None)
    if name == "property_manager":
        return getattr(left, "property_stack", None) or getattr(window, "left_stack", None)  # drawing window: tree + forms
    if name == "form_ok":
        return getattr(panel, "apply_button", None)
    if name == "form_cancel":
        return getattr(panel, "cancel_button", None)
    if name == "confirmation_corner":
        return getattr(window, "confirmation_corner", None)
    if name == "command_manager":
        return getattr(window, "command_manager", None)
    if name == "status_bar" and isinstance(window, QMainWindow):
        return window.statusBar()
    if name == "menu_bar" and isinstance(window, QMainWindow):
        return window.menuBar()
    if name == "task_pane":
        return getattr(window, "task_pane", None)
    if name in ("hud", "quick_access"):
        return getattr(window, name, None)
    return None


def _resolve_tree(window: QWidget, target: Target) -> Resolved | None:
    kind, argument = target.tree_parts()
    tree: QTreeWidget | None = getattr(window, "feature_tree", None) or getattr(window, "tree", None)
    if not isinstance(tree, QTreeWidget):
        return None
    item = _tree_item(window, tree, kind, argument)
    if item is None:
        return None

    def rect() -> QRect | None:
        if not tree.isVisible():
            return None
        local = tree.visualItemRect(item)
        if local.isEmpty() or not tree.viewport().rect().intersects(local):
            return None
        return QRect(tree.viewport().mapTo(window, local.topLeft()), local.size()).intersected(window.rect())

    return Resolved(target, rect, lambda: tree.scrollToItem(item), f"tree row {item.text(0)}")


def _tree_item(window, tree: QTreeWidget, kind: str, argument: str):  # type: ignore[no-untyped-def]
    from shincad.gui import feature_tree as ft

    if kind == "plane":
        return tree.item_for_key((ft.KIND_PLANE, argument)) if hasattr(tree, "item_for_key") else None
    if kind == "origin":
        return tree.item_for_key((ft.KIND_ORIGIN, "")) if hasattr(tree, "item_for_key") else None
    if kind == "material":
        for item in tree.findItems("材質", Qt.MatchFlag.MatchStartsWith | Qt.MatchFlag.MatchRecursive):
            if item.data(0, ft.KIND_ROLE) == ft.KIND_MATERIAL:
                return item
        return None
    if kind == "feature":
        part = window.controller.part if hasattr(window, "controller") else None
        ids = [f.id for f in part.features if f.type == argument] if part is not None else []
        return tree.item_for_feature(ids[-1]) if ids and hasattr(tree, "item_for_feature") else None
    if kind == "text":
        stack = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
        while stack:
            item = stack.pop(0)
            if argument in item.text(0):
                return item
            stack += [item.child(i) for i in range(item.childCount())]
    return None


def _resolve_field(window: QWidget, target: Target) -> Resolved | None:
    panel = getattr(window, "property_panel", None)
    feature_type, key = target.field_parts()
    if panel is None or panel.mode == "idle" or panel.feature_type_name != feature_type or key not in panel.field_keys():
        return None
    return _of_widget(window, target, panel.field_widget(key), f"field {key}")


def _resolve_menu(window: QWidget, target: Target) -> Resolved | None:
    if not isinstance(window, QMainWindow):
        return None
    top = target.value.split("/")[0]
    bar = window.menuBar()
    for action in bar.actions():
        if action.text().replace("&", "") == top:
            def rect(action=action) -> QRect | None:  # type: ignore[no-untyped-def]
                local = bar.actionGeometry(action)
                return QRect(bar.mapTo(window, local.topLeft()), local.size()).intersected(window.rect())

            return Resolved(target, rect, lambda: None, "menu title")
    return None


def resolve(window: QWidget, target: Target) -> Resolved | None:
    """Where ``target`` is on screen in ``window`` right now, or None."""
    if target.kind == "action":
        return _resolve_action(window, target)
    if target.kind == "tab":
        return _tab_resolved(window, target, target.value)
    if target.kind == "field":
        return _resolve_field(window, target)
    if target.kind == "ui":
        return _of_widget(window, target, _ui_widget(window, target.value), target.value)
    if target.kind == "tree":
        return _resolve_tree(window, target)
    if target.kind == "menu":
        return _resolve_menu(window, target)
    return None


def resolve_all(window: QWidget, targets: list[Target]) -> list[Resolved]:
    """Every target that is on screen, without two outlines on the same rectangle."""
    found: list[Resolved] = []
    seen: list[QRect] = []
    for target in targets:
        resolved = resolve(window, target)
        if resolved is None:
            continue
        rect = resolved.rect()
        if rect is None or any(rect == other for other in seen):
            continue
        seen.append(rect)
        found.append(resolved)
    return found
