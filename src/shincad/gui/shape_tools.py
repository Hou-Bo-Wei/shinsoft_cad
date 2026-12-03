"""Commands of wave AI in the main window: 包覆, 比例縮放, 彎曲 and 分割線 (the property forms live in the panel)."""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow

from shincad.gui.actions import make_action

__all__ = ["ShapeTools"]

DEFAULT_WRAP_DEPTH = 1
DEFAULT_FLEX_ANGLE = 45


class ShapeTools(QObject):
    """Feature commands that reshape faces or the whole body; they sit in the 特徵 tab's 肋／圓頂 drop-down and the 插入 menu."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window

        def action(text: str, icon_name: str, tip: str, slot) -> QAction:  # type: ignore[no-untyped-def]
            return make_action(window, text, icon_name, tip, slot)

        self.wrap_action = action("包覆", "wrap", "把草圖浮凸、蝕雕或刻畫到圓柱面上（文字、圖案不變形）", self.insert_wrap)
        self.scale_action = action("比例縮放", "scale_body", "放大或縮小實體：均勻或三軸各自的比例", self.insert_scale)
        self.flex_action = action("彎曲", "flex", "把實體在兩個修剪平面之間彎成圓弧", self.insert_flex)
        self.split_line_action = action(
            "分割線", "split_line", "把草圖的線投影到面上，把面切成多個面（體積不變）", self.insert_split_line
        )

    def actions(self) -> tuple[QAction, ...]:
        return (self.wrap_action, self.split_line_action, self.scale_action, self.flex_action)

    def feature_items(self) -> tuple[QAction, ...]:
        """What joins the 肋／圓頂 drop-down of the 特徵 tab (no extra width on that crowded row)."""
        return self.actions()

    def add_to_menu(self, menu) -> None:  # type: ignore[no-untyped-def]
        menu.addSeparator()
        for action in self.actions():
            menu.addAction(action)

    def refresh_state(self) -> None:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        frozen = window.sketch_editor.active or controller.locked  # type: ignore[attr-defined]
        part = controller.part
        solid = part is not None and part.shape is not None and bool(part.shape.Solids())
        for action in self.actions():
            action.setEnabled(not frozen and solid)

    # -- forms ---------------------------------------------------------------------------------------------

    def _open(self, type_name: str, initial: dict) -> bool:
        return self.window.property_panel.new_feature(type_name, initial)  # type: ignore[attr-defined]

    def _selected_sketch(self) -> str | None:
        selected = self.window.feature_tree.selected_feature()  # type: ignore[attr-defined]
        return selected.id if selected is not None and selected.type == "sketch" else None

    def insert_wrap(self) -> bool:
        initial: dict = {"mode": "emboss", "depth": DEFAULT_WRAP_DEPTH}
        sketch = self._selected_sketch()
        if sketch is not None:
            initial["sketch"] = sketch
        return self._open("wrap", initial)

    def insert_scale(self) -> bool:
        return self._open("scale", {"mode": "uniform", "factor": 2, "center": "centroid"})

    def insert_flex(self) -> bool:
        return self._open("flex", {"axis": "z", "bend_axis": "x", "angle": DEFAULT_FLEX_ANGLE})

    def insert_split_line(self) -> bool:
        initial: dict = {"direction": "one"}
        sketch = self._selected_sketch()
        if sketch is not None:
            initial["sketch"] = sketch
        return self._open("split_line", initial)
