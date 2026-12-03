"""Commands of wave AB in the main window: bodies (組合, 分割, 移動/複製本體, 刪除/保留本體), the 直接編輯 tab
(移動面, 偏移面, 刪除面) and 輸入檔案.

The features themselves live in ``core.body_features`` / ``sketch.split_features``; this class only opens the
PropertyManager forms and keeps the buttons in step with the document.
"""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow

from shincad.gui.actions import make_action
from shincad.gui.command_manager import CommandStack

__all__ = ["DIRECT_TAB", "BodyTools"]

DIRECT_TAB = "直接編輯"
DEFAULT_MOVE_DISTANCE = 20
DEFAULT_OFFSET_DISTANCE = 5


class BodyTools(QObject):
    """The wave AB commands of the command manager and the 插入 menu."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.combine_action: QAction = make_action(
            window, "組合", "body_combine", "把多個本體加在一起、從主要本體扣掉其他本體，或只留共同的部分", self.insert_combine
        )
        self.split_action: QAction = make_action(
            window, "分割", "body_split", "用平面或草圖輪廓把本體切成多個本體（材料不會減少）", self.insert_split
        )
        self.move_body_action: QAction = make_action(
            window, "移動/複製本體", "body_move", "平移或旋轉本體，或複製出幾份副本", self.insert_move_body
        )
        self.delete_body_action: QAction = make_action(
            window, "刪除/保留本體", "body_delete", "刪除所選的本體，或只保留所選的本體", self.insert_delete_body
        )
        self.move_face_action: QAction = make_action(
            window, "移動面", "face_move", "平移或旋轉面（孔、凸台整組移動），周圍的面跟著延伸", self.insert_move_face
        )
        self.offset_face_action: QAction = make_action(
            window, "偏移面", "face_offset", "把面沿法向偏移一段距離，周圍的面跟著延伸或修剪", self.insert_offset_face
        )
        self.delete_face_action: QAction = make_action(
            window, "刪除面", "face_delete", "刪除面並修補：圓角回到尖角、孔補平、凸台削掉", self.insert_delete_face
        )
        self.import_action: QAction = make_action(
            window, "輸入檔案…", "import_body", "把 STEP 或 IGES 檔的實體加進零件，成為一個輸入本體", self._insert_file
        )

    # -- menus and command manager ---------------------------------------------------------------

    def body_actions(self) -> tuple[QAction, ...]:
        return (self.combine_action, self.split_action, self.move_body_action, self.delete_body_action)

    def face_actions(self) -> tuple[QAction, ...]:
        return (self.move_face_action, self.offset_face_action, self.delete_face_action)

    def actions(self) -> tuple[QAction, ...]:
        return (*self.body_actions(), *self.face_actions(), self.import_action)

    def add_to_menu(self, menu) -> None:  # type: ignore[no-untyped-def]
        """Put the commands in 本體 and 直接編輯 submenus of ``menu`` (the 插入 menu), plus 輸入檔案…."""
        bodies = menu.addMenu("本體")
        for action in self.body_actions():
            bodies.addAction(action)
        direct = menu.addMenu(DIRECT_TAB)
        for action in self.face_actions():
            direct.addAction(action)
        menu.addAction(self.import_action)

    def feature_items(self) -> list:
        """What the 特徵 tab shows for bodies: three small stacked buttons and the delete button."""
        return [CommandStack(self.combine_action, self.split_action, self.move_body_action), self.delete_body_action]

    def direct_items(self) -> list:
        """Buttons of the 直接編輯 tab."""
        return [*self.face_actions(), None, self.import_action]

    # -- state -------------------------------------------------------------------------------------

    def refresh_state(self) -> None:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        frozen = window.sketch_editor.active or controller.locked  # type: ignore[attr-defined]
        part = controller.part
        solid = part is not None and part.shape is not None and bool(part.shape.Solids())
        free = not frozen and part is not None
        for action in (*self.body_actions(), *self.face_actions()):
            action.setEnabled(free and solid)
        self.import_action.setEnabled(free)

    # -- forms -------------------------------------------------------------------------------------

    def _panel(self):  # type: ignore[no-untyped-def]
        return self.window.property_panel  # type: ignore[attr-defined]

    def insert_combine(self) -> bool:
        return self._panel().new_feature("combine", {"mode": "add"})

    def insert_split(self) -> bool:
        return self._panel().new_feature("split_body", {})

    def insert_move_body(self) -> bool:
        return self._panel().new_feature("move_body", {"translate": [DEFAULT_MOVE_DISTANCE, 0, 0]})

    def insert_delete_body(self) -> bool:
        return self._panel().new_feature("delete_body", {})

    def insert_move_face(self) -> bool:
        return self._panel().new_feature("move_face", {"translate": [0, 0, 0]})

    def insert_offset_face(self) -> bool:
        return self._panel().new_feature("offset_face", {"distance": DEFAULT_OFFSET_DISTANCE})

    def insert_delete_face(self) -> bool:
        return self._panel().new_feature("delete_face", {})

    def _insert_file(self) -> bool:
        return bool(self.window.file_ui.insert_file())  # type: ignore[attr-defined]
