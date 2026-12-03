"""Keyboard-shortcut bookkeeping and mouse-gesture geometry (no Qt): which key belongs to which action, conflicts, directions."""

from __future__ import annotations

import math
import re

__all__ = [
    "GESTURE_DIRECTIONS_4",
    "GESTURE_DIRECTIONS_8",
    "ShortcutTable",
    "canonical_sequence",
    "gesture_direction",
    "gesture_directions",
]

_MODIFIERS = ("Ctrl", "Alt", "Shift", "Meta")
_MODIFIER_ALIASES = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "meta": "Meta", "win": "Meta", "cmd": "Meta"}
_KEY_NAMES = {
    "esc": "Esc", "escape": "Esc", "return": "Return", "enter": "Enter", "del": "Del", "delete": "Del", "space": "Space",
    "tab": "Tab", "backspace": "Backspace", "ins": "Ins", "insert": "Ins", "home": "Home", "end": "End", "pgup": "PgUp",
    "pageup": "PgUp", "pgdown": "PgDown", "pagedown": "PgDown", "up": "Up", "down": "Down", "left": "Left", "right": "Right",
}
_FUNCTION_RE = re.compile(r"^f([1-9]|1\d|2[0-4])$", re.IGNORECASE)


def canonical_sequence(text: str) -> str:
    """``"ctrl+shift+s"`` -> ``"Ctrl+Shift+S"``: modifiers in a fixed order, keys in their usual spelling; ``""`` for empty text.

    Several chords separated by commas (``"Ctrl+K, Ctrl+C"``) are normalised one by one. Raises ``ValueError`` for text that
    is not a key sequence.
    """
    text = str(text).strip()
    if not text:
        return ""
    chords = []
    for chord in text.split(","):
        parts = [p.strip() for p in chord.strip().split("+")]
        if len(parts) >= 3 and parts[-1] == "" and parts[-2] == "":  # "Ctrl++" means Ctrl and the plus key
            parts = [*parts[:-2], "+"]
        modifiers: list[str] = []
        key = ""
        for part in parts:
            lowered = part.lower()
            if lowered in _MODIFIER_ALIASES and part is not parts[-1]:
                name = _MODIFIER_ALIASES[lowered]
                if name not in modifiers:
                    modifiers.append(name)
            elif not key and part:
                key = part
            else:
                raise ValueError(f"看不懂的快速鍵：{text!r}")
        if not key:
            raise ValueError(f"快速鍵缺少按鍵：{text!r}")
        lowered = key.lower()
        if lowered in _KEY_NAMES:
            key = _KEY_NAMES[lowered]
        elif _FUNCTION_RE.match(key):
            key = key.upper()
        elif len(key) == 1:
            key = key.upper()
        else:
            raise ValueError(f"看不懂的按鍵 {key!r}（快速鍵 {text!r}）")
        chords.append("+".join([m for m in _MODIFIERS if m in modifiers] + [key]))
    return ", ".join(chords)


class ShortcutTable:
    """The shortcuts of a set of actions: ``defaults`` of the program plus the user's ``custom`` overrides.

    An action id maps to a list of key sequences; a custom entry (even an empty list: 已清除) replaces the default.
    """

    def __init__(self, defaults: dict[str, list[str]] | None = None, custom: dict[str, list[str]] | None = None) -> None:
        self.defaults: dict[str, list[str]] = {k: [canonical_sequence(s) for s in v if s] for k, v in (defaults or {}).items()}
        self.custom: dict[str, list[str]] = {}
        for action_id, sequences in (custom or {}).items():
            self.custom[action_id] = [c for c in (self._safe(s) for s in sequences) if c]

    @staticmethod
    def _safe(sequence: str) -> str:
        try:
            return canonical_sequence(sequence)
        except ValueError:
            return ""

    def sequences(self, action_id: str) -> list[str]:
        """What the action answers to now."""
        if action_id in self.custom:
            return list(self.custom[action_id])
        return list(self.defaults.get(action_id, []))

    def is_custom(self, action_id: str) -> bool:
        return action_id in self.custom and self.custom[action_id] != self.defaults.get(action_id, [])

    def owners(self, sequence: str) -> list[str]:
        """The action ids that currently use ``sequence``."""
        wanted = canonical_sequence(sequence)
        if not wanted:
            return []
        ids = set(self.defaults) | set(self.custom)
        return sorted(i for i in ids if wanted in self.sequences(i))

    def conflicts(self, action_id: str, sequence: str) -> list[str]:
        """Other actions that already use ``sequence`` (assigning it to ``action_id`` would make both fire)."""
        return [i for i in self.owners(sequence) if i != action_id]

    def assign(self, action_id: str, sequence: str, *, take_over: bool = False) -> list[str]:
        """Give ``action_id`` the single shortcut ``sequence``; returns the ids that had it.

        Without ``take_over`` a conflict raises ``ValueError`` and nothing changes; with it the other actions lose the key
        (SolidWorks asks first, then reassigns).
        """
        canon = canonical_sequence(sequence)
        clash = self.conflicts(action_id, canon) if canon else []
        if clash and not take_over:
            raise ValueError(f"{canon} 已經指定給 {'、'.join(clash)}")
        for other in clash:
            self.custom[other] = [s for s in self.sequences(other) if s != canon]
        self.custom[action_id] = [canon] if canon else []
        return clash

    def clear(self, action_id: str) -> None:
        """The action has no shortcut any more."""
        self.custom[action_id] = []

    def reset(self, action_id: str | None = None) -> None:
        """Back to the program's shortcut (of one action, or of all)."""
        if action_id is None:
            self.custom.clear()
        else:
            self.custom.pop(action_id, None)

    def custom_entries(self) -> dict[str, list[str]]:
        """What to save: only the entries that differ from the defaults."""
        return {k: list(v) for k, v in self.custom.items() if v != self.defaults.get(k, [])}


# -- gestures ---------------------------------------------------------------------------------

GESTURE_DIRECTIONS_4 = ("up", "right", "down", "left")
GESTURE_DIRECTIONS_8 = ("up", "up_right", "right", "down_right", "down", "down_left", "left", "up_left")
DIRECTION_LABELS = {
    "up": "上", "up_right": "右上", "right": "右", "down_right": "右下", "down": "下", "down_left": "左下", "left": "左", "up_left": "左上",
}


def gesture_directions(mode: int) -> tuple[str, ...]:
    if mode not in (4, 8):
        raise ValueError("滑鼠手勢的方向數必須是 4 或 8")
    return GESTURE_DIRECTIONS_8 if mode == 8 else GESTURE_DIRECTIONS_4


def gesture_direction(dx: float, dy: float, mode: int = 4, min_distance: float = 24.0) -> str | None:
    """The direction of a drag of ``(dx, dy)`` screen pixels (y grows downwards); None when it is shorter than ``min_distance``.

    Four directions split the plane into quarters centred on the axes; eight into eighths.
    """
    if math.hypot(dx, dy) < min_distance:
        return None
    directions = gesture_directions(mode)
    angle = math.degrees(math.atan2(-dy, dx))  # 0 = right, 90 = up
    # index 0 is "up" = 90 degrees, then clockwise
    clockwise_from_up = (90.0 - angle) % 360.0
    sector = 360.0 / len(directions)
    return directions[int((clockwise_from_up + sector / 2.0) // sector) % len(directions)]
