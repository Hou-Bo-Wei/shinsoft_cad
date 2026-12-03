"""模具工具 tab (wave AJ): 縮水率, 分模線, 關閉曲面, 分模面 and 模具分割, plus the PropertyManager tables of those features.

The commands themselves are ordinary ``feature_add`` calls (``shrink``, ``parting_line``, ``shut_off``,
``parting_surface``, ``tooling_split``); this class opens their forms and keeps the buttons in step with the document.
"""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow

from shincad.gui.actions import make_action
from shincad.gui.mold_display import PartingLineDisplay, parting_line_polylines

__all__ = [
    "AUTO_ACTIVATE",
    "FEATURE_ICONS",
    "KEY_LABELS",
    "LABEL_OVERRIDES",
    "MOLD_TAB",
    "MoldTools",
    "TYPE_VALUE_LABELS",
    "VALUE_LABELS",
    "VECTOR3_FIELDS",
    "reference_fields",
]

MOLD_TAB = "模具工具"
FEATURE_ICONS = {
    "shrink": "shrink",
    "parting_line": "parting_line",
    "shut_off": "shut_off",
    "parting_surface": "parting_surface",
    "tooling_split": "tooling_split",
}
AUTO_ACTIVATE = ("shut_off", "parting_surface", "tooling_split")
VECTOR3_FIELDS = {(t, "pull_direction") for t in ("parting_line", "shut_off", "parting_surface")}

KEY_LABELS = {
    "percent": "縮水率 (%)",
    "center": "縮放中心",
    "pull_direction": "拔模方向 x, y, z",
    "min_draft": "最小拔模角 (°)",
    "parting_line": "分模線特徵",
    "upper_height": "往拔模方向的高度 (mm)",
    "lower_height": "往反方向的高度 (mm)",
    "margin": "模塊四周留量 (mm)",
    "separation": "開模移開距離 (mm)",
    "keep_part": "保留原零件",
}

LABEL_OVERRIDES = {
    ("parting_line", "neutral"): "沒有拔模的面",
    ("parting_line", "edges"): "手動指定的邊（省略＝自動）",
    ("shut_off", "mode"): "關閉方式",
    ("shut_off", "edges"): "要關閉的邊線（省略＝自動找貫穿孔）",
    ("parting_surface", "edges"): "分模線的邊（沒有分模線特徵時）",
    ("parting_surface", "distance"): "往外延伸 (mm)",
    ("tooling_split", "sketch"): "模塊輪廓草圖（省略＝自動方塊）",
}

VALUE_LABELS: dict[str, dict] = {}

TYPE_VALUE_LABELS = {
    ("shrink", "center"): {"centroid": "零件質心", "origin": "座標原點"},
    ("parting_line", "neutral"): {"ignore": "不參與", "positive": "當正拔模面", "negative": "當負拔模面"},
    ("shut_off", "mode"): {"planar": "平面", "filled": "填補曲面", "auto": "自動"},
}


def reference_fields(ref_spec, plane_kinds: tuple[str, ...]) -> dict:  # type: ignore[no-untyped-def]
    """Selection boxes of the mold features, built with the panel's ``RefSpec``."""
    line = ref_spec(("feature",), id_kind="feature", hint="在特徵樹點選「分模線」特徵")
    return {
        ("parting_line", "edges"): ref_spec(("edge",), multi=True, hint="選填：點選分模線的邊（可連續點選多條）"),
        ("shut_off", "edges"): ref_spec(("edge",), multi=True, hint="選填：點選要關閉的封閉邊線（可連續點選多條）"),
        ("parting_surface", "parting_line"): line,
        ("parting_surface", "edges"): ref_spec(("edge",), multi=True, hint="選填：直接點選分模線的邊"),
        ("tooling_split", "parting_line"): line,
        ("tooling_split", "sketch"): ref_spec(("sketch",), id_kind="sketch", hint="選填：模塊輪廓草圖（封閉輪廓）；不選＝自動方塊"),
    }


class MoldTools(QObject):
    """The 模具工具 tab: opens the forms of the mold features."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.shrink_action: QAction = make_action(
            window, "縮水率", "shrink", "把整個零件依縮水率放大，補償成形後的收縮", self.insert_shrink
        )
        self.parting_line_action: QAction = make_action(
            window, "分模線", "parting_line", "依拔模方向找出正負拔模面之間的邊作為分模線", self.insert_parting_line
        )
        self.shut_off_action: QAction = make_action(
            window, "關閉曲面", "shut_off", "把貫穿孔補起來（平面或填補曲面）", self.insert_shut_off
        )
        self.parting_surface_action: QAction = make_action(
            window, "分模面", "parting_surface", "從分模線往外延伸出分模曲面", self.insert_parting_surface
        )
        self.tooling_split_action: QAction = make_action(
            window, "模具分割", "tooling_split", "在零件外圍做模塊，用分模面切成型心與母模", self.insert_tooling_split
        )
        self.draft_analysis_action: QAction = make_action(
            window, "拔模分析", "draft_analysis",
            "用顏色看拔模：正拔模、負拔模、需要拔模與跨立面；脫模方向取自分模線特徵（沒有就用上視 +Z）", self.start_draft_analysis,
        )
        self.parting_display: PartingLineDisplay | None = None
        self._line_cache: tuple | None = None

    # -- layout --------------------------------------------------------------------------------

    def actions(self) -> tuple[QAction, ...]:
        return (
            self.shrink_action, self.draft_analysis_action, self.parting_line_action, self.shut_off_action, self.parting_surface_action,
            self.tooling_split_action,
        )

    def command_items(self) -> list[QAction | None]:
        return [
            self.shrink_action, self.draft_analysis_action, None, self.parting_line_action, self.shut_off_action,
            self.parting_surface_action, None, self.tooling_split_action,
        ]

    def add_to_menu(self, menu) -> None:  # type: ignore[no-untyped-def]
        submenu = menu.addMenu("模具工具")
        for action in self.actions():
            submenu.addAction(action)

    def refresh_state(self) -> None:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        frozen = window.sketch_editor.active or controller.locked  # type: ignore[attr-defined]
        part = controller.part
        solid = part is not None and part.shape is not None and bool(part.shape.Solids())
        has_line = part is not None and any(f.type == "parting_line" and not f.suppressed for f in part.features)
        free = not frozen and solid
        self.shrink_action.setEnabled(free)
        self.draft_analysis_action.setEnabled(free)
        self.parting_line_action.setEnabled(free)
        self.shut_off_action.setEnabled(free)
        self.parting_surface_action.setEnabled(free and has_line)
        self.tooling_split_action.setEnabled(free and has_line)

    # -- parting line in 3D --------------------------------------------------------------------

    def attach(self, viewport_sync) -> None:  # type: ignore[no-untyped-def]
        """Draw the parting lines after every redraw of the model."""
        self.parting_display = PartingLineDisplay(self.window.viewport.scene.renderer)  # type: ignore[attr-defined]
        viewport_sync.after_update.append(self.refresh_parting_lines)
        self.refresh_parting_lines()

    def refresh_parting_lines(self) -> None:
        display = self.parting_display
        if display is None:
            return
        controller = self.window.controller  # type: ignore[attr-defined]
        part = controller.part
        shape = controller.display_shape
        if part is None or shape is None or controller.flat_mode:
            display.set_polylines([])
            return
        signature = tuple((f.id, f.suppressed, repr(f.params)) for f in part.features if f.type == "parting_line")
        cached = self._line_cache
        if cached is not None and cached[0] is shape and cached[1] == signature and cached[2] is part.resolved:
            return
        display.set_polylines(parting_line_polylines(part, shape) if signature else [])
        self._line_cache = (shape, signature, part.resolved)

    # -- draft analysis ------------------------------------------------------------------------

    def start_draft_analysis(self) -> bool:
        """Open the 拔模分析 colours with the pull direction of the last parting line (the panel's own options otherwise)."""
        from shincad.gui.analysis_panels import DIRECTIONS

        analysis = self.window.analysis  # type: ignore[attr-defined]
        if not analysis.start("draft"):
            return False
        panel = analysis.panel
        part = self.window.controller.part  # type: ignore[attr-defined]
        line = self._last_parting_line()
        data = part.resolved.get(line) if part is not None and line is not None else None
        if panel is not None and data and panel.direction is not None:
            pull = data["pull"]
            norm = sum(c * c for c in pull) ** 0.5 or 1.0
            wanted = tuple(c / norm for c in pull)
            for index, (_, vector) in enumerate(DIRECTIONS):
                if vector is None:
                    continue
                dot = sum(a * b for a, b in zip(vector, wanted))
                if abs(abs(dot) - 1.0) < 1e-6:
                    for widget in (panel.reverse, panel.direction):
                        widget.blockSignals(True)
                    panel.reverse.setChecked(dot < 0)
                    panel.direction.setCurrentIndex(index)
                    for widget in (panel.reverse, panel.direction):
                        widget.blockSignals(False)
                    analysis.recompute()
                    break
        return True

    # -- forms ---------------------------------------------------------------------------------

    def _panel(self):  # type: ignore[no-untyped-def]
        return self.window.property_panel  # type: ignore[attr-defined]

    def _last_parting_line(self) -> str | None:
        part = self.window.controller.part  # type: ignore[attr-defined]
        found = None
        if part is not None:
            for feature in part.features:
                if feature.type == "parting_line" and not feature.suppressed:
                    found = feature.id
        return found

    def _selected_sketch(self) -> str | None:
        selected = self.window.feature_tree.selected_feature()  # type: ignore[attr-defined]
        return selected.id if selected is not None and selected.type == "sketch" else None

    def insert_shrink(self) -> bool:
        return self._panel().new_feature("shrink", {"percent": 0.5})

    def insert_parting_line(self) -> bool:
        return self._panel().new_feature("parting_line", {})

    def insert_shut_off(self) -> bool:
        return self._panel().new_feature("shut_off", {})

    def insert_parting_surface(self) -> bool:
        initial: dict = {"distance": 25}
        line = self._last_parting_line()
        if line is not None:
            initial["parting_line"] = line
        return self._panel().new_feature("parting_surface", initial)

    def insert_tooling_split(self) -> bool:
        initial: dict = {"margin": 10}
        line = self._last_parting_line()
        if line is not None:
            initial["parting_line"] = line
        sketch = self._selected_sketch()
        if sketch is not None:
            initial["sketch"] = sketch
        return self._panel().new_feature("tooling_split", initial)
