"""Helpers that build icon actions with SolidWorks-style tooltips."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QWidget

from shincad.gui.icons import icon


def tooltip_text(name: str, description: str, shortcuts: list[str] | None = None) -> str:
    """Chinese name, shortcut in brackets, and a one-line description on the next line."""
    shown = ""
    if shortcuts:
        shown = f"（{QKeySequence(shortcuts[0]).toString(QKeySequence.SequenceFormat.NativeText)}）"
    return f"{name}{shown}\n{description}" if description else f"{name}{shown}"


def make_action(
    parent: QWidget | None,
    text: str,
    icon_name: str,
    description: str = "",
    slot: Callable[..., None] | None = None,
    shortcuts: list[str] | None = None,
    *,
    checkable: bool = False,
) -> QAction:
    """A ``QAction`` with its icon, tooltip (name, description, shortcut) and optional slot."""
    action = QAction(icon(icon_name), text, parent)
    action.setCheckable(checkable)
    if shortcuts:
        action.setShortcuts([QKeySequence(s) for s in shortcuts])
    action.setToolTip(tooltip_text(text, description, shortcuts))
    action.setStatusTip(description or text)
    if slot is not None:
        action.triggered.connect(slot)
    return action
