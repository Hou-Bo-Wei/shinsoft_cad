"""PropertyManager tables and window glue of wave AC: the 熔接件 tab (結構構件, 修剪/延伸, 頂蓋, 角板) and the 除料清單.

``property_panel`` merges these tables into its own at import time (``RefSpec`` is passed in because this module
must not import the panel).
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QMainWindow,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.core import cutlist
from shincad.gui.actions import make_action
from shincad.kernel import weld_profiles as wp

__all__ = [
    "AUTO_ACTIVATE",
    "CutListDialog",
    "FEATURE_ICONS",
    "KEY_LABELS",
    "LABEL_OVERRIDES",
    "TYPE_VALUE_LABELS",
    "WELDMENT_TAB",
    "WeldmentTools",
    "reference_fields",
]

WELDMENT_TAB = "熔接件"
FEATURE_ICONS = {
    "sketch3d": "sketch3d",
    "structural_member": "structural_member",
    "weld_trim": "weld_trim",
    "end_cap": "end_cap",
    "gusset": "gusset",
}
AUTO_ACTIVATE = ("structural_member", "weld_trim", "gusset")

KEY_LABELS = {
    "profile_type": "型材種類",
    "groups": "路徑群組（草圖）",
    "corner": "角落處理",
    "pierce": "貫穿點",
    "ends": "頂蓋位置",
    "inset": "內縮 (mm)",
    "leg1": "邊長 1 (mm)",
    "leg2": "邊長 2 (mm)",
    "clip": "削角距離 (mm)",
}

LABEL_OVERRIDES = {
    ("structural_member", "size"): "尺寸",
    ("structural_member", "rotation"): "輪廓旋轉角度 (°)",
    ("structural_member", "mirror"): "鏡射輪廓",
    ("structural_member", "gap"): "間隙 (mm)",
    ("weld_trim", "members"): "要修剪／延伸的構件",
    ("weld_trim", "faces"): "修剪到的面",
    ("weld_trim", "plane"): "修剪到的平面",
    ("weld_trim", "bodies"): "修剪到的本體",
    ("weld_trim", "end"): "構件的哪一端",
    ("end_cap", "members"): "要加頂蓋的構件（省略＝所有構件）",
    ("end_cap", "thickness"): "頂蓋厚度 (mm)",
    ("end_cap", "direction"): "頂蓋方向",
    ("gusset", "faces"): "角板貼合的兩個面",
    ("gusset", "thickness"): "角板厚度 (mm)",
    ("gusset", "position"): "沿面的位置 (0–1)",
    ("gusset", "shape"): "角板形狀",
}

TYPE_VALUE_LABELS = {
    ("structural_member", "corner"): {"miter": "斜接", "butt1": "對接 1", "butt2": "對接 2", "none": "不處理"},
    ("structural_member", "pierce"): dict(wp.ANCHOR_LABELS),
    ("weld_trim", "end"): {"auto": "自動（離邊界最近的一端）", "start": "起點端", "end": "終點端"},
    ("end_cap", "ends"): {"free": "自由端", "start": "起點端", "end": "終點端", "both": "兩端"},
    ("end_cap", "direction"): {"outward": "向外加在構件端面外", "inward": "向內做在構件端面裡"},
    ("gusset", "shape"): {"triangle": "三角形", "clipped": "削去尖角"},
}


def reference_fields(ref_spec, plane_kinds: tuple[str, ...]) -> dict:  # type: ignore[no-untyped-def]
    """Selection boxes of the weldment feature types, built with the panel's ``RefSpec``."""
    return {
        ("weld_trim", "members"): ref_spec(("body",), multi=True, hint="點選要修剪或延伸的構件本體（在特徵管理員的「實體」資料夾點選）"),
        ("weld_trim", "faces"): ref_spec(("face",), multi=True, hint="選填：修剪到這些面（可連續點選）"),
        ("weld_trim", "plane"): ref_spec(plane_kinds, hint="選填：修剪到基準面或平面"),
        ("weld_trim", "bodies"): ref_spec(("body",), multi=True, hint="選填：修剪到這些本體（構件端點被切到本體表面）"),
        ("end_cap", "members"): ref_spec(("body",), multi=True, hint="選填：只加在這些構件（省略＝所有構件）"),
        ("gusset", "faces"): ref_spec(("face",), multi=True, hint="依序點選兩個相鄰的面（角板貼在兩面的交線附近）"),
    }


def profile_choices() -> list[tuple[str, str]]:
    """``(id, label)`` of the profile types of the library."""
    return list(wp.profile_types())


def size_choices(type_id: str) -> list[str]:
    try:
        return list(wp.sizes_of(type_id))
    except Exception:  # noqa: BLE001  (an unknown type has no sizes to offer)
        return []


class CutListDialog(QDialog):
    """The 除料清單 as a table (項次, 數量, 說明, 長度, 角度1, 角度2) with a CSV export."""

    def __init__(self, window: QMainWindow, rows: list[cutlist.CutListRow], export: Callable[[], bool]) -> None:
        super().__init__(window)
        self.setWindowTitle("除料清單")
        self.resize(720, 360)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(len(rows), len(cutlist.COLUMNS))
        self.table.setHorizontalHeaderLabels(list(cutlist.COLUMNS))
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        for r, row in enumerate(rows):
            for c, text in enumerate(row.as_cells()):
                item = QTableWidgetItem(text)
                if c != 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, item)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        total = sum(r.quantity for r in rows)
        buttons = QHBoxLayout()
        self.summary = QPushButton(f"共 {len(rows)} 項、{total} 件")
        self.summary.setFlat(True)
        self.summary.setEnabled(False)
        export_button = QPushButton("匯出 CSV…")
        export_button.clicked.connect(lambda: export())
        close_button = QPushButton("關閉")
        close_button.clicked.connect(self.accept)
        buttons.addWidget(self.summary)
        buttons.addStretch(1)
        buttons.addWidget(export_button)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

    def cells(self) -> list[list[str]]:
        return [
            [self.table.item(r, c).text() for c in range(self.table.columnCount())]  # type: ignore[union-attr]
            for r in range(self.table.rowCount())
        ]


class WeldmentTools(QObject):
    """Commands of wave AC for the part window: the 熔接件 tab and the cut list."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.dialog: CutListDialog | None = None
        #: Replaceable for tests: ``(parent) -> path or ""``.
        self.ask_csv_path: Callable[[QWidget], str] = self._ask_csv_path_dialog
        #: Replaceable for tests: shows (or just records) the cut list dialog.
        self.show_dialog: Callable[[CutListDialog], None] = lambda dialog: dialog.exec()
        self.member_action: QAction = make_action(
            window, "結構構件", "structural_member", "沿草圖或 3D 草圖的線段放型材（方管、圓管、角鋼、H 型鋼…），相接處自動斜接或對接", self.insert_member
        )
        self.trim_action: QAction = make_action(
            window, "修剪/延伸", "weld_trim", "把構件的端點修剪或延伸到面、基準面或另一個本體", self.insert_trim
        )
        self.cap_action: QAction = make_action(
            window, "頂蓋", "end_cap", "在構件沒有接到其他構件的自由端加封口板", self.insert_cap
        )
        self.gusset_action: QAction = make_action(
            window, "角板", "gusset", "在兩個相鄰的面之間加三角形或削角的加強板", self.insert_gusset
        )
        self.cutlist_action: QAction = make_action(
            window, "除料清單", "cutlist", "列出熔接件的構件（相同的合併成一列），可匯出 CSV", self.show_cut_list
        )

    # -- UI -----------------------------------------------------------------------------------------

    def actions(self) -> tuple[QAction, ...]:
        return (self.member_action, self.trim_action, self.cap_action, self.gusset_action, self.cutlist_action)

    def command_items(self) -> list[QAction | None]:
        window = self.window
        sketch3d = getattr(window, "sketch3d_editor", None)
        items: list[QAction | None] = []
        if sketch3d is not None:
            items += [sketch3d.insert_action, None]
        items += [self.member_action, self.trim_action, self.cap_action, self.gusset_action, None, self.cutlist_action]
        return items

    def add_to_menu(self, menu) -> None:  # type: ignore[no-untyped-def]
        menu.addSeparator()
        for action in self.actions():
            menu.addAction(action)

    def refresh_state(self) -> None:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        sketch3d = getattr(window, "sketch3d_editor", None)
        frozen = window.sketch_editor.active or controller.locked or (sketch3d is not None and sketch3d.active)  # type: ignore[attr-defined]
        part = controller.part
        has_member = part is not None and any(f.type == "structural_member" and not f.suppressed for f in part.features)
        solid = part is not None and part.shape is not None and bool(part.shape.Solids())
        self.member_action.setEnabled(not frozen and part is not None)
        for action in (self.trim_action, self.cap_action):
            action.setEnabled(not frozen and has_member)
        self.gusset_action.setEnabled(not frozen and solid)
        self.cutlist_action.setEnabled(not frozen and has_member)

    # -- forms ----------------------------------------------------------------------------------------

    def _panel(self):  # type: ignore[no-untyped-def]
        return self.window.property_panel  # type: ignore[attr-defined]

    def _selected_sketch_ids(self) -> list[str]:
        """The sketches (2D or 3D) selected in the tree or the viewport, in selection order."""
        window = self.window
        ids: list[str] = []
        part = window.controller.part  # type: ignore[attr-defined]
        if part is None:
            return ids
        for pick in window.selection.items():  # type: ignore[attr-defined]
            if pick.kind == "sketch" and pick.key not in ids:
                ids.append(pick.key)
        if not ids:
            selected = window.feature_tree.selected_feature()  # type: ignore[attr-defined]
            if selected is not None and selected.type in ("sketch", "sketch3d"):
                ids.append(selected.id)
        return ids

    def insert_member(self) -> bool:
        initial: dict = {"profile_type": "square_tube", "size": "40x40x3", "corner": "miter"}
        ids = self._selected_sketch_ids()
        if ids:
            initial["groups"] = [{"sketch": i} for i in ids]
        return self._panel().new_feature("structural_member", initial)

    def insert_trim(self) -> bool:
        return self._panel().new_feature("weld_trim", {})

    def insert_cap(self) -> bool:
        return self._panel().new_feature("end_cap", {"ends": "free", "thickness": 3})

    def insert_gusset(self) -> bool:
        return self._panel().new_feature("gusset", {})

    # -- cut list ---------------------------------------------------------------------------------------

    def rows(self) -> list[cutlist.CutListRow]:
        part = self.window.controller.part  # type: ignore[attr-defined]
        return cutlist.cut_list(part) if part is not None else []

    def show_cut_list(self) -> bool:
        rows = self.rows()
        if not rows:
            self.window.statusBar().showMessage("這個零件沒有熔接件構件，沒有除料清單", 5000)
            return False
        self.dialog = CutListDialog(self.window, rows, self.export_csv)
        self.show_dialog(self.dialog)
        return True

    @staticmethod
    def _ask_csv_path_dialog(parent: QWidget) -> str:
        path, _ = QFileDialog.getSaveFileName(parent, "匯出除料清單", "除料清單.csv", "CSV 檔 (*.csv)")
        return path

    def export_csv(self) -> bool:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        if controller.part is None or not self.rows():
            return False
        path = self.ask_csv_path(self.dialog or window)
        if not path:
            return False
        result = controller.execute("cutlist_export_csv", {"part_id": controller.part_id, "path": path})
        if result.ok:
            window.statusBar().showMessage(f"除料清單已匯出：{path}", 6000)
        else:
            window.statusBar().showMessage(f"匯出失敗：{result.message}", 8000)
        return bool(result.ok)


_ = QApplication
