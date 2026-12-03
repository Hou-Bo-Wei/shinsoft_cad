"""Finding the actions of a window and giving them the user's shortcuts (工具 → 自訂 → 鍵盤).

``ActionRegistry`` walks a window's attributes: an attribute ``extrude_boss_action`` becomes the action id ``extrude_boss``;
the actions of helper objects (``view_actions.fit_action``) and of dictionaries of actions (the sketch editor's tools) get
``<owner>.<name>`` ids. The ids are what the options file, the S-key toolbar and the mouse gestures refer to.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QWidget

from shincad.core.shortcuts import ShortcutTable, canonical_sequence

__all__ = ["ActionRegistry", "action_label"]

#: How the owner attribute of helper objects is named in action ids (the sketch editor's actions read ``sketch.line``).
_OWNER_NAMES = {"sketch_editor": "sketch"}
#: Helper attributes never scanned (they hold copies of other actions or are not command sets).
_SKIP_OWNERS = {"command_manager", "quick_access", "hud", "flyout", "left_pane", "task_pane", "chat_panel", "viewport", "selection"}
#: Actions that exist only to switch something on while a mode runs; their shortcuts are managed by the mode itself.
_MODE_MANAGED = {"sketch.dimension"}


def action_label(action: QAction) -> str:
    return action.text().replace("&", "").replace("…", "").strip()


def _sequences(action: QAction) -> list[str]:
    result = []
    for sequence in action.shortcuts():
        text = sequence.toString(QKeySequence.SequenceFormat.PortableText)
        try:
            text = canonical_sequence(text)
        except ValueError:
            continue
        if text:
            result.append(text)
    return result


class ActionRegistry:
    """The actions of one window by id, with the shortcuts the program gave them."""

    def __init__(self, window: QWidget) -> None:
        self.window = window
        self.actions: dict[str, QAction] = {}
        self.categories: dict[str, str] = {}
        self.defaults: dict[str, list[str]] = {}
        self._customised: set[str] = set()
        self.rescan()

    # -- discovery ------------------------------------------------------------------------------

    def rescan(self) -> None:
        """Find the actions again (cheap; run after a window added tabs or tools)."""
        seen: dict[int, str] = {}
        found: dict[str, QAction] = {}

        def add(action_id: str, action: object) -> None:
            if not isinstance(action, QAction) or id(action) in seen or action.isSeparator() or action.menu() is not None:
                return
            if not action_label(action):
                return
            unique, counter = action_id, 2
            while unique in found:
                unique, counter = f"{action_id}_{counter}", counter + 1
            found[unique] = action
            seen[id(action)] = unique

        for name, value in list(vars(self.window).items()):
            if name.startswith("_") or name in _SKIP_OWNERS:
                continue
            if isinstance(value, QAction):
                if name.endswith("_action"):
                    add(name[:-7], value)
            elif isinstance(value, dict):
                self._scan_dict(_OWNER_NAMES.get(name, name), value, add)
            elif not isinstance(value, QWidget) and type(value).__module__.startswith("shincad.gui") and hasattr(value, "__dict__"):
                owner = _OWNER_NAMES.get(name, name)
                for key, item in list(vars(value).items()):
                    if isinstance(item, QAction) and key.endswith("_action"):
                        add(f"{owner}.{key[:-7]}", item)
                    elif isinstance(item, dict):
                        self._scan_dict(owner, item, add)
        previous = self.defaults
        self.actions = found
        self.categories = {i: self._category_of(i) for i in found}
        for action_id, action in found.items():
            if action_id in self._customised and action_id in previous:
                self.defaults[action_id] = previous[action_id]
            else:
                self.defaults[action_id] = _sequences(action)
        for action_id in [i for i in self.defaults if i not in found]:
            del self.defaults[action_id]

    @staticmethod
    def _scan_dict(owner: str, items: dict, add: Callable[[str, object], None]) -> None:
        for key, item in items.items():
            if isinstance(key, str) and isinstance(item, QAction):
                add(f"{owner}.{key}", item)

    def _category_of(self, action_id: str) -> str:
        """Where the user finds the command: the menu it is in, 草圖 for the sketch tools, else 其他."""
        if action_id.startswith("sketch."):
            return "草圖"
        action = self.actions[action_id]
        menu_bar = getattr(self.window, "menuBar", None)
        if menu_bar is not None:
            for top in menu_bar().actions():
                if self._menu_has(top.menu(), action):
                    return top.text().replace("&", "")
        return "其他"

    def _menu_has(self, menu, action: QAction) -> bool:  # type: ignore[no-untyped-def]
        if menu is None:
            return False
        for item in menu.actions():
            if item is action or self._menu_has(item.menu(), action):
                return True
        return False

    # -- queries ---------------------------------------------------------------------------------

    def ids(self) -> list[str]:
        return list(self.actions)

    def action(self, action_id: str) -> QAction | None:
        return self.actions.get(action_id)

    def label(self, action_id: str) -> str:
        action = self.actions.get(action_id)
        return action_label(action) if action is not None else action_id

    def table(self, custom: dict[str, list[str]] | None = None) -> ShortcutTable:
        return ShortcutTable(self.defaults, {k: v for k, v in (custom or {}).items() if k in self.actions})

    # -- applying ----------------------------------------------------------------------------------

    def apply(self, custom: dict[str, list[str]]) -> int:
        """Give every action its shortcut: the user's (``custom``) or, for the ones the user never touched, the program's.
        Returns how many actions changed."""
        changed = 0
        for action_id, action in self.actions.items():
            if action_id in _MODE_MANAGED:
                continue
            if action_id in custom:
                wanted = list(custom[action_id])
                self._customised.add(action_id)
            elif action_id in self._customised:
                wanted = self.defaults.get(action_id, [])
                self._customised.discard(action_id)
            else:
                continue
            if _sequences(action) != wanted:
                action.setShortcuts([QKeySequence(s) for s in wanted])
                action.setToolTip(self._tooltip(action, wanted))
                changed += 1
        return changed

    @staticmethod
    def _tooltip(action: QAction, sequences: list[str]) -> str:
        """The tooltip's 「（快速鍵）」 part follows the shortcut: name, shortcut, then the description line."""
        text = action_label(action)
        lines = action.toolTip().split("\n", 1)
        description = lines[1] if len(lines) > 1 else ""
        shown = f"（{QKeySequence(sequences[0]).toString(QKeySequence.SequenceFormat.NativeText)}）" if sequences else ""
        return f"{text}{shown}\n{description}" if description else f"{text}{shown}"
