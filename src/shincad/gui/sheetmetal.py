"""鈑金 tab: 基材凸緣, 邊線凸緣, 繪製的彎折, 鈑金參數, 展平／摺疊 and the flat pattern DXF export.

The commands themselves (``feature_add`` of ``sheet_metal`` / ``base_flange`` / ``edge_flange`` /
``sketched_bend``, ``flat_pattern_set``, ``flat_pattern_export_dxf``) live in ``core``; this class only opens
the PropertyManager forms and keeps the buttons in step with the document.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog, QMainWindow

from shincad.core.sheetmetal_features import part_settings
from shincad.gui.actions import make_action
from shincad.gui.command_manager import CommandMenu
from shincad.gui.forming_ui import run_custom_forming
from shincad.gui.sheetmetal_ui import FORMING_ACTIONS

__all__ = ["SheetMetalTools"]

DEFAULT_FLANGE_LENGTH = 20
DEFAULT_FLANGE_ANGLE = 90
DEFAULT_HEM_LENGTH = 10
SHEET_TAB = "鈑金"


def _ask_dxf_path(window: QMainWindow, default_name: str) -> str | None:
    path, _filter = QFileDialog.getSaveFileName(window, "匯出展平圖樣", default_name, "DXF 檔 (*.dxf)")
    return path or None


class SheetMetalTools(QObject):
    """The sheet-metal commands of the command manager and the 插入 menu."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        #: Replaceable for tests: ``(default file name) -> path or None``.
        self.ask_save_path: Callable[[str], str | None] = lambda name: _ask_dxf_path(window, name)
        #: The next form to open once the 鈑金 parameter form (opened first for a part that has none) is confirmed.
        self._pending: tuple[str, dict] | None = None
        #: Summary of the last DXF export, for tests and the status bar.
        self.last_export: dict | None = None
        self.base_flange_action: QAction = make_action(
            window, "基材凸緣", "base_flange",
            "把選取的草圖做成鈑金：封閉輪廓＝平板，開放線串＝依轉角折彎", self.insert_base_flange,
        )
        self.edge_flange_action: QAction = make_action(
            window, "邊線凸緣", "edge_flange", "在選取的鈑金端面長邊加一段折起的凸緣", self.insert_edge_flange
        )
        self.miter_flange_action: QAction = make_action(
            window, "斜接凸緣", "miter_flange",
            "沿一串相連的鈑金邊加凸緣，轉角處斜接並留間隙（可選凸緣輪廓草圖）", self.insert_miter_flange,
        )
        self.hem_action: QAction = make_action(
            window, "摺邊", "hem", "把鈑金邊折回（閉合、開放、淚滴形、捲邊）", self.insert_hem
        )
        self.closed_corner_action: QAction = make_action(
            window, "閉合角落", "closed_corner", "延伸一個凸緣的端面去閉合與相鄰凸緣之間的角落", self.insert_closed_corner
        )
        self.profile_flange_action: QAction = make_action(
            window, "自訂輪廓凸緣", "flange_profile",
            "邊線凸緣，外形由選取的封閉輪廓草圖決定（梯形、缺口、凸耳…）", self.insert_profile_flange,
        )
        #: tool name -> action of the 成形工具 library (百葉窗, 凸點, 壓筋, 抽牙孔, 卡榫)
        self.forming_actions: dict[str, QAction] = {}
        for tool, text, icon_name, tip, initial in FORMING_ACTIONS:
            self.forming_actions[tool] = make_action(
                window, text, icon_name, tip, lambda _checked=False, t=tool, i=initial: self.insert_forming(t, i)
            )
        self.custom_forming_action: QAction = make_action(
            window, "自訂成形工具", "forming_custom",
            "用另一個零件當成形工具（本體＋移除面＋定位草圖）：先在 3D 點選鈑金平面再按這裡", self.insert_custom_forming,
        )
        self.convert_action: QAction = make_action(
            window, "轉換為鈑金", "convert_sheet",
            "把等厚度的薄殼零件（例如抽殼後的盒子）轉成可展平的鈑金：選固定面、彎折邊與撕裂邊", self.insert_convert,
        )
        self.unfold_action: QAction = make_action(
            window, "展開", "unfold", "把選取的彎折在 3D 中展平，方便跨過彎折切除（之後用「摺疊」摺回）", self.insert_unfold
        )
        self.fold_action: QAction = make_action(
            window, "摺疊", "fold", "把「展開」特徵展平的彎折摺回去，展開時做的切除會對應回彎折", self.insert_fold
        )
        self.sketched_bend_action: QAction = make_action(
            window, "繪製的彎折", "sketched_bend", "沿畫在鈑金平面上的一條草圖線折彎", self.insert_sketched_bend
        )
        self.sheet_metal_action: QAction = make_action(
            window, "鈑金參數", "sheet_metal", "設定板厚、彎折半徑、K 係數與釋放槽", self.edit_sheet_parameters
        )
        self.flatten_action: QAction = make_action(
            window, "展平", "flatten", "切換顯示鈑金零件的平板型式（展開圖樣）", self._flatten_triggered, checkable=True
        )
        self.export_action: QAction = make_action(
            window, "匯出展平圖樣", "flat_dxf", "把平板型式輸出成 DXF（外形、折彎線與彎折註記）", self.export_dxf
        )
        panel = window.property_panel  # type: ignore[attr-defined]
        panel.feature_created.connect(self._on_created)
        panel.mode_changed.connect(lambda: QTimer.singleShot(0, self._drop_stale_pending))
        tree = window.feature_tree  # type: ignore[attr-defined]
        tree.flat_pattern_requested.connect(self.toggle_flat)
        tree.flat_export_requested.connect(self.export_dxf)
        window.controller.view_changed.connect(self._sync_flat_action)  # type: ignore[attr-defined]

    # -- layout --------------------------------------------------------------------------------

    def command_items(self) -> list[QAction | None]:
        """Buttons of the 鈑金 tab."""
        return [
            self.base_flange_action, self.edge_flange_action, self.miter_flange_action, self.hem_action,
            self.sketched_bend_action, self.closed_corner_action, self.profile_flange_action, None,
            CommandMenu(
                "成形工具", "forming_tool", *self.forming_actions.values(), self.custom_forming_action,
                tooltip="成形工具\n在鈑金平面壓出百葉窗、凸點、壓筋、抽牙孔或卡榫",
            ),
            self.convert_action, self.unfold_action, self.fold_action, None,
            self.flatten_action, self.export_action, None, self.sheet_metal_action,
        ]

    def add_to_menu(self, menu) -> None:  # type: ignore[no-untyped-def]
        """Put the commands in a 鈑金 submenu of ``menu`` (the 插入 menu)."""
        submenu = menu.addMenu("鈑金")
        for action in (
            self.base_flange_action, self.edge_flange_action, self.miter_flange_action, self.hem_action,
            self.sketched_bend_action, self.closed_corner_action, self.profile_flange_action,
        ):
            submenu.addAction(action)
        forming = submenu.addMenu("成形工具")
        for action in self.forming_actions.values():
            forming.addAction(action)
        forming.addAction(self.custom_forming_action)
        for action in (self.convert_action, self.unfold_action, self.fold_action):
            submenu.addAction(action)
        submenu.addSeparator()
        for action in (self.flatten_action, self.export_action, self.sheet_metal_action):
            submenu.addAction(action)

    def actions(self) -> tuple[QAction, ...]:
        return (
            self.base_flange_action, self.edge_flange_action, self.miter_flange_action, self.hem_action,
            self.sketched_bend_action, self.closed_corner_action, self.profile_flange_action,
            *self.forming_actions.values(), self.custom_forming_action, self.convert_action, self.unfold_action,
            self.fold_action, self.sheet_metal_action, self.flatten_action, self.export_action,
        )

    # -- state ---------------------------------------------------------------------------------

    def refresh_state(self) -> None:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        frozen = window.sketch_editor.active or controller.locked  # type: ignore[attr-defined]
        part = controller.part
        has_sheet = part is not None and part_settings(part) is not None
        solid = has_sheet and part.shape is not None
        selected = window.feature_tree.selected_feature()  # type: ignore[attr-defined]
        sketch_selected = selected is not None and selected.type == "sketch"
        free = not frozen and part is not None
        self.sheet_metal_action.setEnabled(free)
        self.base_flange_action.setEnabled(free and sketch_selected and (part.shape is None))
        self.edge_flange_action.setEnabled(free and solid)
        self.miter_flange_action.setEnabled(free and solid)
        self.hem_action.setEnabled(free and solid)
        self.closed_corner_action.setEnabled(free and solid)
        self.sketched_bend_action.setEnabled(free and solid and sketch_selected)
        self.profile_flange_action.setEnabled(free and solid and sketch_selected)
        for action in self.forming_actions.values():
            action.setEnabled(free and solid)
        self.custom_forming_action.setEnabled(free and solid)
        has_shape = part is not None and part.shape is not None and bool(part.shape.Solids())
        self.convert_action.setEnabled(free and has_shape)
        self.unfold_action.setEnabled(free and solid)
        self.fold_action.setEnabled(free and solid and self._last_feature("unfold") is not None)
        self.flatten_action.setEnabled(free and solid)
        self.export_action.setEnabled(free and solid)
        self._sync_flat_action()

    def _sync_flat_action(self) -> None:
        flat = self.window.controller.flat_mode  # type: ignore[attr-defined]
        if self.flatten_action.isChecked() != flat:
            self.flatten_action.blockSignals(True)
            self.flatten_action.setChecked(flat)
            self.flatten_action.blockSignals(False)

    # -- forms ---------------------------------------------------------------------------------

    def _panel(self):  # type: ignore[no-untyped-def]
        return self.window.property_panel  # type: ignore[attr-defined]

    def _sheet_feature(self):  # type: ignore[no-untyped-def]
        part = self.window.controller.part  # type: ignore[attr-defined]
        if part is None:
            return None
        found = None
        for feature in part.features:
            if feature.type == "sheet_metal":
                found = feature
        return found

    def _selected_sketch(self):  # type: ignore[no-untyped-def]
        selected = self.window.feature_tree.selected_feature()  # type: ignore[attr-defined]
        return selected if selected is not None and selected.type == "sketch" else None

    def _say(self, text: str) -> None:
        self.window.statusBar().showMessage(text, 6000)  # type: ignore[attr-defined]

    def insert_base_flange(self) -> bool:
        """基材凸緣 of the selected sketch; a part without 鈑金 parameters gets that form first."""
        sketch = self._selected_sketch()
        if sketch is None:
            self._say("請先在特徵樹選取要做成鈑金的草圖")
            return False
        initial = {"sketch": sketch.id}
        if self._sheet_feature() is None:
            self._pending = ("base_flange", initial)
            return self._panel().new_feature("sheet_metal", {})
        return self._panel().new_feature("base_flange", initial)

    def insert_edge_flange(self) -> bool:
        return self._panel().new_feature(
            "edge_flange", {"angle": DEFAULT_FLANGE_ANGLE, "length": DEFAULT_FLANGE_LENGTH}
        )

    def insert_miter_flange(self) -> bool:
        """斜接凸緣; a selected sketch in the tree becomes its profile."""
        initial: dict = {"angle": DEFAULT_FLANGE_ANGLE, "length": DEFAULT_FLANGE_LENGTH}
        sketch = self._selected_sketch()
        if sketch is not None:
            initial["sketch"] = sketch.id
        return self._panel().new_feature("miter_flange", initial)

    def insert_hem(self) -> bool:
        return self._panel().new_feature("hem", {"hem_type": "closed", "length": DEFAULT_HEM_LENGTH})

    def insert_closed_corner(self) -> bool:
        return self._panel().new_feature("closed_corner", {})

    def _last_feature(self, type_name: str):  # type: ignore[no-untyped-def]
        part = self.window.controller.part  # type: ignore[attr-defined]
        found = None
        if part is not None:
            for feature in part.features:
                if feature.type == type_name and not feature.suppressed:
                    found = feature
        return found

    def insert_forming(self, tool: str, initial: dict) -> bool:
        """成形工具 of one library entry; a planar face selected in 3D is picked up by the form."""
        return self._panel().new_feature("forming_tool", {"tool": tool, **initial})

    def insert_custom_forming(self) -> bool:
        """自訂成形工具: the dialog of the tool part, its locating sketch and the removed faces."""
        return run_custom_forming(self.window)  # type: ignore[arg-type]

    def insert_convert(self) -> bool:
        """轉換為鈑金; a part without 鈑金 parameters gets that form first (板厚 must match the walls)."""
        if self._sheet_feature() is None:
            self._pending = ("convert_to_sheet_metal", {})
            return self._panel().new_feature("sheet_metal", {})
        return self._panel().new_feature("convert_to_sheet_metal", {})

    def insert_unfold(self) -> bool:
        return self._panel().new_feature("unfold", {})

    def insert_fold(self) -> bool:
        unfold = self._last_feature("unfold")
        if unfold is None:
            self._say("請先建立「展開」特徵")
            return False
        return self._panel().new_feature("fold", {"unfold": unfold.id})

    def insert_profile_flange(self) -> bool:
        """自訂輪廓凸緣; the selected sketch in the tree is the profile."""
        sketch = self._selected_sketch()
        if sketch is None:
            self._say("請先在特徵樹選取凸緣輪廓草圖（封閉輪廓，畫在凸緣所在的平面）")
            return False
        return self._panel().new_feature("edge_flange_profile", {"sketch": sketch.id, "angle": DEFAULT_FLANGE_ANGLE})

    def insert_sketched_bend(self) -> bool:
        sketch = self._selected_sketch()
        if sketch is None:
            self._say("請先在特徵樹選取折彎線草圖（畫在鈑金平面上的一條線）")
            return False
        return self._panel().new_feature("sketched_bend", {"sketch": sketch.id, "angle": DEFAULT_FLANGE_ANGLE})

    def edit_sheet_parameters(self) -> bool:
        feature = self._sheet_feature()
        if feature is None:
            return self._panel().new_feature("sheet_metal", {})
        return self._panel().edit_feature(feature.id)

    def _on_created(self, feature_id: str) -> None:
        pending = self._pending
        part = self.window.controller.part  # type: ignore[attr-defined]
        if pending is None or part is None:
            return
        try:
            created = part.find(feature_id)
        except KeyError:
            return
        if created.type == "sheet_metal":
            self._pending = None
            self._panel().new_feature(*pending)

    def _drop_stale_pending(self) -> None:
        """The 鈑金 form was closed without a new feature (cancel): forget the form that was to follow."""
        if self._pending is not None and self._panel().mode == "idle":
            self._pending = None

    # -- flat pattern -----------------------------------------------------------------------------

    def _flatten_triggered(self, checked: bool = False) -> None:
        self.toggle_flat(checked)

    def toggle_flat(self, flat: bool | None = None) -> bool:
        """展平 / 摺疊 through ``flat_pattern_set`` (no argument: switch)."""
        controller = self.window.controller  # type: ignore[attr-defined]
        want = (not controller.flat_mode) if flat is None else bool(flat)
        result = controller.execute("flat_pattern_set", {"part_id": controller.part_id, "flat": want})
        if not result.ok:
            self._say(result.message)
        self._sync_flat_action()
        return result.ok

    def export_dxf(self) -> bool:
        """Write the flat pattern to a DXF file chosen by the user."""
        controller = self.window.controller  # type: ignore[attr-defined]
        part = controller.part
        if part is None:
            return False
        path = self.ask_save_path(f"{controller.display_name}-展平.dxf")
        if not path:
            return False
        if not Path(path).suffix:
            path += ".dxf"
        result = controller.execute("flat_pattern_export_dxf", {"part_id": part.id, "path": path})
        if not result.ok:
            return False
        self.last_export = dict(result.data)
        self._say(f"已匯出展平圖樣：{path}（{result.data.get('bends', 0)} 個彎折）")
        return True
