"""Commands of wave AD in the main window: the 曲面 tab and the 插入 → 曲面 menu.

The features themselves live in ``core.surface_features`` / ``sketch.surface_features``; this class only opens the
PropertyManager forms and keeps the buttons in step with the document.
"""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow

from shincad.gui.actions import make_action
from shincad.gui.command_manager import CommandStack
from shincad.kernel.surfaces import has_surface_bodies

__all__ = ["SURFACE_TAB", "SurfaceTools"]

SURFACE_TAB = "曲面"
DEFAULT_SURFACE_DEPTH = 20
DEFAULT_OFFSET_DISTANCE = 5
DEFAULT_EXTEND_DISTANCE = 5
DEFAULT_THICKNESS = 2


class SurfaceTools(QObject):
    """The wave AD commands of the command manager and the 插入 menu."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window

        def action(text: str, icon_name: str, tip: str, slot) -> QAction:  # type: ignore[no-untyped-def]
            return make_action(window, text, icon_name, tip, slot)

        self.extrude_action = action(
            "伸長曲面", "surface_extrude", "把所選草圖的曲線（開放或封閉）拉伸成曲面", self.insert_extrude
        )
        self.revolve_action = action(
            "旋轉曲面", "surface_revolve", "把所選草圖的曲線繞中心線旋轉成曲面", self.insert_revolve
        )
        self.sweep_action = action("掃出曲面", "surface_sweep", "把輪廓曲線沿路徑掃出成曲面", self.insert_sweep)
        self.loft_action = action("疊層拉伸曲面", "surface_loft", "通過多條輪廓曲線產生曲面", self.insert_loft)
        self.planar_action = action("平坦曲面", "surface_planar", "從封閉輪廓或一圈共平面的邊產生平面的曲面", self.insert_planar)
        self.offset_action = action("偏移曲面", "surface_offset", "把面或曲面沿法向偏移出新的曲面", self.insert_offset)
        self.fill_action = action("填補曲面", "surface_fill", "補起封閉邊界圍成的洞", self.insert_fill)
        self.extend_action = action("延伸曲面", "surface_extend", "把曲面的自由邊往外延伸", self.insert_extend)
        self.trim_action = action("修剪曲面", "surface_trim", "用草圖、平面或曲面切掉曲面不要的部分", self.insert_trim)
        self.knit_action = action("縫織曲面", "surface_knit", "把曲面縫成一個；封閉時可變成實體", self.insert_knit)
        self.thicken_action = action("加厚", "surface_thicken", "把曲面加厚成實體", self.insert_thicken)
        self.cut_action = action("以曲面除料", "surface_cut", "用曲面把實體切開並移除一側", self.insert_cut)
        self.delete_faces_action = action(
            "刪除面成曲面", "face_delete", "刪除面但不修補：實體少了面就變成曲面", self.insert_delete_faces
        )
        self.delete_action = action("刪除曲面實體", "surface_delete", "刪除所選的曲面實體", self.insert_delete)

    # -- menus and command manager ---------------------------------------------------------------

    def create_actions(self) -> tuple[QAction, ...]:
        return (self.extrude_action, self.revolve_action, self.sweep_action, self.loft_action, self.planar_action)

    def edit_actions(self) -> tuple[QAction, ...]:
        return (self.offset_action, self.fill_action, self.extend_action, self.trim_action, self.knit_action)

    def solid_actions(self) -> tuple[QAction, ...]:
        return (self.thicken_action, self.cut_action, self.delete_faces_action, self.delete_action)

    def actions(self) -> tuple[QAction, ...]:
        return (*self.create_actions(), *self.edit_actions(), *self.solid_actions())

    def add_to_menu(self, menu) -> None:  # type: ignore[no-untyped-def]
        """Put the commands in a 曲面 submenu of ``menu`` (the 插入 menu)."""
        sub = menu.addMenu(SURFACE_TAB)
        for group in (self.create_actions(), self.edit_actions(), self.solid_actions()):
            for action in group:
                sub.addAction(action)
            sub.addSeparator()

    def command_items(self) -> list:
        """Buttons of the 曲面 tab."""
        return [
            self.extrude_action,
            self.revolve_action,
            CommandStack(self.sweep_action, self.loft_action, self.planar_action),
            None,
            self.offset_action,
            self.fill_action,
            self.extend_action,
            None,
            self.trim_action,
            self.knit_action,
            self.thicken_action,
            self.cut_action,
            None,
            self.delete_faces_action,
            self.delete_action,
        ]

    # -- state -------------------------------------------------------------------------------------

    def refresh_state(self) -> None:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        frozen = window.sketch_editor.active or controller.locked  # type: ignore[attr-defined]
        part = controller.part
        free = not frozen and part is not None
        shape = part.shape if part is not None else None
        selected = window.feature_tree.selected_feature()  # type: ignore[attr-defined]
        sketch_selected = selected is not None and selected.type == "sketch"
        sketches = sum(1 for f in (part.features if part else []) if f.type == "sketch")
        has_surface = shape is not None and has_surface_bodies(shape)
        has_solid = shape is not None and bool(shape.Solids())
        for action in (self.extrude_action, self.revolve_action):
            action.setEnabled(free and sketch_selected)
        self.sweep_action.setEnabled(free and sketches >= 2)
        self.loft_action.setEnabled(free and sketches >= 2)
        self.planar_action.setEnabled(free)
        for action in (self.offset_action, self.fill_action, self.delete_faces_action):
            action.setEnabled(free and shape is not None)
        for action in (self.extend_action, self.trim_action, self.knit_action, self.thicken_action, self.delete_action):
            action.setEnabled(free and has_surface)
        self.cut_action.setEnabled(free and has_surface and has_solid)

    # -- forms -------------------------------------------------------------------------------------

    def _panel(self):  # type: ignore[no-untyped-def]
        return self.window.property_panel  # type: ignore[attr-defined]

    def _selected_sketch(self) -> str | None:
        selected = self.window.feature_tree.selected_feature()  # type: ignore[attr-defined]
        return selected.id if selected is not None and selected.type == "sketch" else None

    def insert_extrude(self) -> bool:
        sketch = self._selected_sketch()
        if sketch is None:
            return False
        return self._panel().new_feature(
            "extruded_surface", {"sketch": sketch, "end": "blind", "depth": DEFAULT_SURFACE_DEPTH}
        )

    def insert_revolve(self) -> bool:
        sketch = self._selected_sketch()
        if sketch is None:
            return False
        return self._panel().new_feature("revolved_surface", {"sketch": sketch, "angle": 360})

    def insert_sweep(self) -> bool:
        return self._panel().new_feature("swept_surface", {})

    def insert_loft(self) -> bool:
        return self._panel().new_feature("lofted_surface", {})

    def insert_planar(self) -> bool:
        sketch = self._selected_sketch()
        return self._panel().new_feature("planar_surface", {"sketch": sketch} if sketch else {})

    def insert_offset(self) -> bool:
        return self._panel().new_feature("offset_surface", {"distance": DEFAULT_OFFSET_DISTANCE})

    def insert_fill(self) -> bool:
        return self._panel().new_feature("fill_surface", {})

    def insert_extend(self) -> bool:
        return self._panel().new_feature("extend_surface", {"distance": DEFAULT_EXTEND_DISTANCE})

    def insert_trim(self) -> bool:
        return self._panel().new_feature("trim_surface", {"mode": "standard", "keep": "positive"})

    def insert_knit(self) -> bool:
        return self._panel().new_feature("knit_surface", {"try_solid": True})

    def insert_thicken(self) -> bool:
        return self._panel().new_feature("thicken", {"thickness": DEFAULT_THICKNESS, "side": "side1"})

    def insert_cut(self) -> bool:
        return self._panel().new_feature("surface_cut", {})

    def insert_delete_faces(self) -> bool:
        return self._panel().new_feature("delete_surface_faces", {})

    def insert_delete(self) -> bool:
        return self._panel().new_feature("delete_surface", {})
