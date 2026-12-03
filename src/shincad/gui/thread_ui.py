"""PropertyManager tables and window glue of wave AE: tapped holes, cosmetic / modeled threads, replace face,
and 特徵範圍 / 合併結果 on sweep, loft and hole.

``property_panel`` merges these tables into its own at import time (``RefSpec`` is passed in because this module
must not import the panel).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow

from shincad.gui.actions import make_action

__all__ = [
    "AUTO_ACTIVATE",
    "FEATURE_ICONS",
    "KEY_LABELS",
    "LABEL_OVERRIDES",
    "ThreadTools",
    "TYPE_VALUE_LABELS",
    "VALUE_LABELS",
    "install_conditional_fields",
    "reference_fields",
    "tap_drill_for",
]

FEATURE_ICONS = {"cosmetic_thread": "cosmetic_thread", "thread": "thread", "replace_face": "face_replace"}
AUTO_ACTIVATE = ("cosmetic_thread", "thread", "replace_face")

KEY_LABELS = {
    "thread_size": "螺紋規格",
    "thread_series": "螺紋系列",
    "thread_depth": "螺紋深度 (mm)",
    "pipe_size": "錐管螺紋規格",
    "cosmetic": "顯示裝飾螺紋",
    "thread_kind": "螺紋種類",
    "thread_class": "公差等級",
    "left_hand": "左旋",
    "series": "螺紋系列",
    "pitch": "螺距 (mm)",
    "tool": "取代用的曲面",
}

LABEL_OVERRIDES = {
    ("cosmetic_thread", "target"): "螺紋所在的圓柱面或邊",
    ("thread", "target"): "螺紋所在的圓柱面或邊",
    ("cosmetic_thread", "length"): "螺紋長度 (mm)",
    ("thread", "length"): "螺紋長度 (mm)",
    ("cosmetic_thread", "size"): "螺紋規格",
    ("thread", "size"): "螺紋規格",
    ("thread", "mode"): "螺紋模式",
    ("replace_face", "faces"): "要被取代的面",
    ("delete_face", "mode"): "刪除方式",
    ("sweep", "merge"): "合併結果",
    ("loft", "merge"): "合併結果",
    ("hole", "scope"): "特徵範圍",
    ("hole", "scope_bodies"): "所選本體",
}

_SERIES = {"coarse": "粗牙", "fine": "細牙"}
VALUE_LABELS = {
    "thread_series": _SERIES,
    "series": _SERIES,
    "thread_kind": {"auto": "自動判斷", "external": "外螺紋", "internal": "內螺紋"},
}
_SCOPE = {"all": "所有本體", "selected": "所選本體"}
TYPE_VALUE_LABELS = {
    ("thread", "mode"): {"cut": "切除螺紋溝", "add": "長出螺紋牙"},
    ("delete_face", "mode"): {"patch": "刪除並修補", "fill": "刪除並填補"},
    ("sweep", "scope"): _SCOPE,
    ("loft", "scope"): _SCOPE,
    ("hole", "scope"): _SCOPE,
}

_SCOPE_RULES = [
    ("mode", {"add": {"merge"}, "cut": {"scope", "scope_bodies"}}),
    ("scope", {"all": set(), "selected": {"scope_bodies"}}),
]
_END_RULE = ("end", {"blind": {"length"}, "through_all": set()})


def reference_fields(ref_spec, plane_kinds: tuple[str, ...]) -> dict:  # type: ignore[no-untyped-def]
    """Selection boxes of the new feature types, built with the panel's ``RefSpec``."""
    body_box = lambda: ref_spec(  # noqa: E731
        ("body",), multi=True, hint="特徵範圍選「所選本體」時，在 3D 點選本體上的面或在特徵樹的「實體」資料夾點選本體"
    )
    thread_target = ref_spec(("face", "edge"), hint="點選圓柱面（凸台側面或孔壁），或圓柱面的圓形邊（螺紋從這條邊開始）")
    return {
        ("cosmetic_thread", "target"): thread_target,
        ("thread", "target"): thread_target,
        ("replace_face", "faces"): ref_spec(("face",), multi=True, hint="點選要被取代的面（同一個本體上的面，可連續點選）"),
        ("replace_face", "tool"): ref_spec(
            ("face", *plane_kinds), hint="選取取代用的面（另一個本體上的面，平面視為無限大平面）或基準面"
        ),
        ("sweep", "scope_bodies"): body_box(),
        ("loft", "scope_bodies"): body_box(),
        ("hole", "scope_bodies"): body_box(),
    }


def install_conditional_fields(conditional: dict[str, list]) -> None:
    """Add the conditional-field rules of wave AE to the panel's table (the hole's type rule is extended in place)."""
    for rule_key, values in conditional.get("hole", []):
        if rule_key == "hole_type":
            values["tapped"] = {"thread_size", "thread_series", "thread_depth", "cosmetic"}
            values["pipe_tapped"] = {"pipe_size", "thread_depth", "cosmetic"}
    conditional.setdefault("hole", []).append(("scope", {"all": set(), "selected": {"scope_bodies"}}))
    conditional.setdefault("sweep", []).extend(_SCOPE_RULES)
    conditional.setdefault("loft", []).extend(_SCOPE_RULES)
    conditional.setdefault("cosmetic_thread", []).append(_END_RULE)
    conditional.setdefault("thread", []).append(_END_RULE)


def tap_drill_for(values: dict[str, Any]) -> float | None:
    """Tap drill diameter of a hole form's thread choice (``None`` when the thread size is unknown)."""
    from shincad.kernel import thread_data

    try:
        if values.get("hole_type") == "pipe_tapped":
            return thread_data.pipe_spec(str(values["pipe_size"])).tap_drill
        return thread_data.metric_spec(str(values["thread_size"]), str(values.get("thread_series") or "coarse")).tap_drill
    except (KeyError, thread_data.ThreadError):
        return None


class ThreadTools(QObject):
    """Commands of wave AE for the part window: 裝飾螺紋, 螺紋 and 取代面 (forms of the PropertyManager)."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.cosmetic_action: QAction = make_action(
            window, "裝飾螺紋", "cosmetic_thread", "在圓柱面（凸台或孔壁）加螺紋註記，3D 以虛線表示、工程圖依 ISO 6410 畫", self.insert_cosmetic_thread
        )
        self.thread_action: QAction = make_action(
            window, "螺紋", "thread", "沿圓柱面做真正的螺旋螺紋（切除螺紋溝或長出螺紋牙）", self.insert_thread
        )
        self.replace_face_action: QAction = make_action(
            window, "取代面", "face_replace", "把面移到另一個面或基準面上，補上或切掉中間的材料", self.insert_replace_face
        )

    def thread_actions(self) -> tuple[QAction, ...]:
        return (self.cosmetic_action, self.thread_action)

    def actions(self) -> tuple[QAction, ...]:
        return (*self.thread_actions(), self.replace_face_action)

    def add_to_menu(self, menu) -> None:  # type: ignore[no-untyped-def]
        """The 插入 menu gets the thread commands; 取代面 goes with the direct editing commands."""
        for action in self.thread_actions():
            menu.addAction(action)

    def refresh_state(self) -> None:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        frozen = window.sketch_editor.active or controller.locked  # type: ignore[attr-defined]
        part = controller.part
        solid = part is not None and part.shape is not None and bool(part.shape.Solids())
        for action in self.actions():
            action.setEnabled(not frozen and solid)

    def _panel(self):  # type: ignore[no-untyped-def]
        return self.window.property_panel  # type: ignore[attr-defined]

    def insert_cosmetic_thread(self) -> bool:
        return self._panel().new_feature("cosmetic_thread", {"end": "blind", "length": 10})

    def insert_thread(self) -> bool:
        return self._panel().new_feature("thread", {"mode": "cut", "end": "blind", "length": 10})

    def insert_replace_face(self) -> bool:
        return self._panel().new_feature("replace_face", {})
