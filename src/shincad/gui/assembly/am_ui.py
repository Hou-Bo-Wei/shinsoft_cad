"""Wave AM in the assembly window: SmartMates popup, 插入新零件, 在組合件中編輯零件, 外部參考 list, 組態 and large assemblies.

``TopDownUi`` owns the actions and the small pieces of UI; the window only wires it in (menus, tree menu, picker hook).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QPoint, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly import asm_configs, lightweight, nested
from shincad.assembly.library import ASSEMBLY_SUFFIX
from shincad.assembly.model import MATE_LABELS
from shincad.gui.actions import make_action
from shincad.gui.assembly.datums import split_key
from shincad.gui.selection import Pick

if TYPE_CHECKING:
    from shincad.gui.assembly.window import AssemblyWindow

_logger = logging.getLogger("shincad.gui")

STATE_TEXT = {"ok": "正常", "out_of_date": "待更新", "locked": "已鎖定", "broken": "已中斷（來源找不到）"}
#: Opacity of the components that are not being edited while a part is edited in the assembly.
CONTEXT_OTHERS_OPACITY = 0.3


class SmartMatePopup(QFrame):
    """The small toolbar next to the cursor after a SmartMate: pick another mate type, flip, set the value, close."""

    def __init__(self, ui: "TopDownUi", parent: QWidget) -> None:
        super().__init__(parent)
        self.ui = ui
        self.mate_id = ""
        self.current = ""
        self.aligned = True
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet("SmartMatePopup { background: #fbfcfe; border: 1px solid #8a94a6; border-radius: 4px; }")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 6)
        layout.setSpacing(3)
        self.title = QLabel("智慧結合")
        layout.addWidget(self.title)
        self.row = QHBoxLayout()
        self.row.setSpacing(2)
        layout.addLayout(self.row)
        self.type_buttons: dict[str, QToolButton] = {}
        tools = QHBoxLayout()
        self.flip_button = QPushButton("反向")
        self.flip_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.flip_button.setToolTip("切換同向／反向對齊")
        self.flip_button.clicked.connect(self.flip)
        self.value_label = QLabel("值")
        self.value_spin = QDoubleSpinBox()
        self.value_spin.setRange(-100000.0, 100000.0)
        self.value_spin.setDecimals(3)
        self.value_spin.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.value_spin.editingFinished.connect(self.apply_value)
        self.ok_button = QPushButton("✓")
        self.ok_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ok_button.setToolTip("完成")
        self.ok_button.clicked.connect(self.close_popup)
        for widget in (self.flip_button, self.value_label, self.value_spin, self.ok_button):
            tools.addWidget(widget)
        layout.addLayout(tools)
        self.hide()

    def show_for(self, mate_id: str, mate_type: str, alternatives: list[str], aligned: bool, at: QPoint | None = None) -> None:
        self.mate_id, self.current, self.aligned = mate_id, mate_type, aligned
        for button in self.type_buttons.values():
            self.row.removeWidget(button)
            button.deleteLater()
        self.type_buttons = {}
        for name in alternatives:
            button = QToolButton()
            button.setText(MATE_LABELS[name])
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setToolTip(f"改成「{MATE_LABELS[name]}」結合")
            button.clicked.connect(lambda _checked=False, n=name: self.choose(n))
            self.row.addWidget(button)
            self.type_buttons[name] = button
        self._sync()
        self.adjustSize()
        parent = self.parentWidget()
        if at is None and parent is not None:
            at = QPoint(max(8, parent.width() // 2 - self.width() // 2), 12)
        if parent is not None and at is not None:
            at = QPoint(min(max(0, at.x()), max(0, parent.width() - self.width())), min(max(0, at.y()), max(0, parent.height() - self.height())))
        if at is not None:
            self.move(at)
        self.show()
        self.raise_()

    def _sync(self) -> None:
        self.title.setText(f"智慧結合：{MATE_LABELS.get(self.current, self.current)}")
        for name, button in self.type_buttons.items():
            button.setChecked(name == self.current)
        has_value = self.current in ("distance", "angle")
        self.value_label.setVisible(has_value)
        self.value_spin.setVisible(has_value)
        self.value_label.setText("距離" if self.current == "distance" else "角度")
        self.flip_button.setText("反向" if self.aligned else "同向")

    def choose(self, mate_type: str) -> bool:
        if mate_type == self.current:
            return True
        result = self.ui.window.controller.execute(
            "mate_retype", {"mate_id": self.mate_id, "type": mate_type, "value": self.value_spin.value()}
        )
        if result.ok:
            self.current, self.aligned = mate_type, bool(result.data.get("aligned", True))
        self._sync()
        return result.ok

    def flip(self) -> bool:
        result = self.ui.window.controller.execute(
            "mate_retype", {"mate_id": self.mate_id, "type": self.current, "value": self.value_spin.value(), "alignment": "anti_aligned" if self.aligned else "aligned"}
        )
        if result.ok:
            self.aligned = bool(result.data.get("aligned", not self.aligned))
        self._sync()
        return result.ok

    def apply_value(self) -> None:
        if self.current in ("distance", "angle"):
            self.ui.window.controller.execute("mate_edit", {"mate_id": self.mate_id, "value": self.value_spin.value()})

    def close_popup(self) -> None:
        self.hide()


class ExtRefDialog(QDialog):
    """列出外部參考: every sketch reference to another component, with 更新 / 鎖定 / 中斷."""

    def __init__(self, ui: "TopDownUi") -> None:
        super().__init__(ui.window)
        self.ui = ui
        self.setWindowTitle("外部參考")
        self.setModal(False)
        self.resize(640, 320)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["零組件（擁有草圖）", "草圖", "參考的零組件", "種類", "狀態"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        buttons = QHBoxLayout()
        self.update_button = QPushButton("更新")
        self.lock_button = QPushButton("鎖定／解除鎖定")
        self.break_button = QPushButton("中斷")
        close = QPushButton("關閉")
        for button in (self.update_button, self.lock_button, self.break_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.update_button.clicked.connect(self.update_all)
        self.lock_button.clicked.connect(self.toggle_lock)
        self.break_button.clicked.connect(self.break_selected)
        close.clicked.connect(self.close)
        self.rows: list[dict] = []
        self.refresh()

    def refresh(self) -> None:
        result = self.ui.window.controller.execute("ext_ref_list", {}, report=False)
        self.rows = result.data.get("references", []) if result.ok else []
        self.table.setRowCount(len(self.rows))
        for i, row in enumerate(self.rows):
            kind = {"edge": "邊線", "vertex": "頂點", "edge_center": "圓心", "face": "面（基準面）" if row.get("feature_type") == "ref_plane" else "面（草圖平面）"}.get(row["local"], row["local"])
            for col, text in enumerate((row["owner_name"], row["sketch"], row["source_name"] or row["source_component"], kind, STATE_TEXT.get(row["state"], row["state"]))):
                self.table.setItem(i, col, QTableWidgetItem(str(text)))

    def _selected(self) -> dict | None:
        row = self.table.currentRow()
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def update_all(self) -> int:
        result = self.ui.window.controller.execute("ext_ref_update", {})
        self.refresh()
        return int(result.data.get("updated", 0)) if result.ok else 0

    def toggle_lock(self) -> bool:
        row = self._selected()
        if row is None:
            return False
        result = self.ui.window.controller.execute(
            "ext_ref_lock", {"owner": row["owner"], "feature_id": row["feature_id"], "entity_id": row["entity_id"], "locked": row["state"] != "locked"}
        )
        self.refresh()
        return result.ok

    def break_selected(self) -> bool:
        row = self._selected()
        if row is None:
            return False
        result = self.ui.window.controller.execute(
            "ext_ref_break", {"owner": row["owner"], "feature_id": row["feature_id"], "entity_id": row["entity_id"]}
        )
        self.refresh()
        return result.ok


class ConfigPanel(QWidget):
    """Task-pane tab 組態: assembly configurations, display states and the large-assembly (輕量化) switch."""

    def __init__(self, ui: "TopDownUi") -> None:
        super().__init__()
        self.ui = ui
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(QLabel("組合件組態"))
        self.config_list = QListWidget()
        self.config_list.setToolTip("雙擊切換組態；組態記錄零組件壓縮、零件組態、結合壓縮與結合數值")
        self.config_list.itemDoubleClicked.connect(lambda item: self.activate_config(item.data(Qt.ItemDataRole.UserRole)))
        layout.addWidget(self.config_list, 1)
        row = QHBoxLayout()
        for text, slot in (("新增", self.add_config_dialog), ("重新命名", self.rename_config_dialog), ("刪除", self.delete_config)):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, f=slot: f())
            row.addWidget(button)
        layout.addLayout(row)
        layout.addWidget(QLabel("顯示狀態"))
        self.state_list = QListWidget()
        self.state_list.setToolTip("雙擊切換顯示狀態；顯示狀態只管隱藏、顏色與透明度")
        self.state_list.itemDoubleClicked.connect(lambda item: self.activate_state(item.data(Qt.ItemDataRole.UserRole)))
        layout.addWidget(self.state_list, 1)
        row = QHBoxLayout()
        for text, slot in (
            ("新增", self.add_state_dialog), ("隱藏選取", lambda: self.hide_selected(True)),
            ("顯示選取", lambda: self.hide_selected(False)), ("透明", self.dim_selected), ("刪除", self.delete_state),
        ):
            button = QPushButton(text)
            button.clicked.connect(lambda _c=False, f=slot: f())
            row.addWidget(button)
        layout.addLayout(row)
        layout.addWidget(QLabel("大型組合件"))
        self.light_check = QCheckBox("輕量化（只載入結合用到的零件）")
        self.light_check.toggled.connect(self.set_lightweight)
        layout.addWidget(self.light_check)
        self.light_label = QLabel("")
        self.light_label.setWordWrap(True)
        layout.addWidget(self.light_label)
        resolve = QPushButton("還原選取的零組件")
        resolve.setToolTip("把選取的零組件完整載入（之後可選它的面與邊來結合）")
        resolve.clicked.connect(lambda: self.ui.resolve_selected())
        layout.addWidget(resolve)
        self._blocked = False
        ui.window.controller.changed.connect(self.refresh)
        self.refresh()

    # -- content -----------------------------------------------------------------------------------

    def refresh(self) -> None:
        window = self.ui.window
        assembly = window.controller.assembly
        self._blocked = True
        try:
            self.config_list.clear()
            active = asm_configs.active_name(assembly)
            for entry in asm_configs.summary(assembly):
                item = QListWidgetItem(f"{'● ' if entry['active'] else '   '}{entry['name']}" + (f"（{entry['overrides']} 項不同）" if entry["overrides"] else ""))
                item.setData(Qt.ItemDataRole.UserRole, entry["name"])
                if entry["description"]:
                    item.setToolTip(entry["description"])
                self.config_list.addItem(item)
                if entry["name"] == active:
                    self.config_list.setCurrentItem(item)
            self.state_list.clear()
            active_state = asm_configs.display_active(assembly)
            for name in asm_configs.display_names(assembly):
                item = QListWidgetItem(f"{'● ' if name == active_state else '   '}{name}")
                item.setData(Qt.ItemDataRole.UserRole, name)
                self.state_list.addItem(item)
                if name == active_state:
                    self.state_list.setCurrentItem(item)
            document = window.controller.document
            light = lightweight.is_lightweight(document)
            self.light_check.setChecked(light)
            count = len(assembly.components)
            resolved = len(lightweight.resolved_ids(document))
            self.light_label.setText(
                f"{count} 個零組件；{'輕量化' if light else '完整載入'}" + (f"，已還原 {resolved} 個" if light and resolved else "")
                + f"。大型組合件門檻：{lightweight.threshold() or '不使用'}"
            )
        finally:
            self._blocked = False

    # -- actions -----------------------------------------------------------------------------------

    def _exec(self, name: str, params: dict) -> bool:
        return self.ui.window.controller.execute(name, params).ok

    def add_config(self, name: str, activate: bool = True) -> bool:
        return self._exec("asm_config_add", {"name": name, "activate": activate})

    def add_config_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "新增組態", "組態名稱：")
        if ok and name.strip():
            self.add_config(name.strip())

    def activate_config(self, name: str) -> bool:
        return self._exec("asm_config_activate", {"name": name})

    def rename_config_dialog(self) -> None:
        item = self.config_list.currentItem()
        if item is None:
            return
        old = item.data(Qt.ItemDataRole.UserRole)
        name, ok = QInputDialog.getText(self, "重新命名組態", "新名稱：", text=old)
        if ok and name.strip():
            self._exec("asm_config_rename", {"name": old, "new_name": name.strip()})

    def delete_config(self) -> bool:
        item = self.config_list.currentItem()
        return item is not None and self._exec("asm_config_delete", {"name": item.data(Qt.ItemDataRole.UserRole)})

    def add_state(self, name: str, activate: bool = True) -> bool:
        return self._exec("display_state_add", {"name": name, "activate": activate})

    def add_state_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "新增顯示狀態", "名稱：")
        if ok and name.strip():
            self.add_state(name.strip())

    def activate_state(self, name: str) -> bool:
        return self._exec("display_state_activate", {"name": name})

    def delete_state(self) -> bool:
        item = self.state_list.currentItem()
        return item is not None and self._exec("display_state_delete", {"name": item.data(Qt.ItemDataRole.UserRole)})

    def _selected_components(self) -> list[str]:
        ids = []
        for pick in self.ui.window.selection.items():
            cid = pick.key if pick.kind in ("component", "face", "edge", "vertex") else None
            if cid and nested.top_id(cid) not in ids:
                ids.append(nested.top_id(cid))
        return ids

    def hide_selected(self, hidden: bool) -> bool:
        ids = self._selected_components()
        return bool(ids) and self._exec("display_state_set", {"component_ids": ids, "hidden": hidden})

    def dim_selected(self) -> bool:
        ids = self._selected_components()
        return bool(ids) and self._exec("display_state_set", {"component_ids": ids, "opacity": 0.3})

    def set_lightweight(self, enabled: bool) -> None:
        if self._blocked:
            return
        self._exec("assembly_lightweight", {"enabled": enabled})


class TopDownUi(QObject):
    """Actions and dialogs of Wave AM for one assembly window."""

    def __init__(self, window: "AssemblyWindow") -> None:
        super().__init__(window)
        self.window = window
        #: component id -> the part window that edits it in place
        self.contexts: dict[str, object] = {}
        self.popup: SmartMatePopup | None = None
        self._dimmed = False
        self.ext_ref_dialog: ExtRefDialog | None = None
        self.smart_action = make_action(
            window, "智慧結合", "mate", "選兩個面、邊或頂點（或按住 Alt 把一個拖到另一個零組件上），自動建立最明顯的結合並顯示小工具列",
            self.smart_mate_from_selection,
        )
        self.new_part_action = make_action(
            window, "插入新零件…", "insert_component", "在組合件裡建立新零件：先選基準面或平面，零件放在上面並可直接在組合件中畫草圖", self.insert_new_part
        )
        self.edit_part_action = make_action(
            window, "編輯零件", "part", "在組合件中編輯選取的零組件的零件：其他零組件半透明顯示，草圖可以參考它們的幾何（外部參考）", self.edit_selected_in_context
        )
        self.ext_refs_action = make_action(window, "外部參考…", "distance", "列出零件草圖對其他零組件的外部參考，可更新、鎖定或中斷", self.show_external_references)
        self.config_panel = ConfigPanel(self)

    # -- SmartMates ------------------------------------------------------------------------------------

    def spec_of(self, pick: Pick) -> dict | None:
        """The command reference of a picked face / edge / vertex / datum (None when it cannot be a mate reference)."""
        window = self.window
        if pick.kind in ("face", "edge", "vertex"):
            component, index = nested.locate(window.controller.assembly, pick.key, pick.kind, pick.index)
            return {"kind": pick.kind, "component": component, "index": index}
        if pick.kind == "datum_plane":
            component, name = split_key(pick)
            return {"kind": "plane", "name": name, **({"component": component} if component else {})}
        return None

    def smart_mate_from_selection(self) -> dict | None:
        picks = self.window.selection.items()
        if len(picks) != 2:  # click the command first, then the two entities: it waits for them
            window = self.window
            window.interaction.arm(
                "智慧結合：請依序點選兩個面、邊或頂點（屬於不同零組件，不必按 Ctrl）",
                lambda: len(window.selection.items()) == 2, self.smart_mate_from_selection,
            )
            return None
        return self.smart_mate(picks[0], picks[1])

    def smart_mate(self, a: Pick, b: Pick, at: QPoint | None = None) -> dict | None:
        """SmartMate ``a`` onto ``b``; shows the popup toolbar. Returns the command's data (None when refused)."""
        window = self.window
        specs = [self.spec_of(a), self.spec_of(b)]
        if None in specs:
            window.statusBar().showMessage("智慧結合只能用於面、邊、頂點與基準面", 6000)
            return None
        result = window.controller.execute("smart_mate", {"refs": specs})
        if not result.ok:
            return None
        window.selection.clear()
        self.show_popup(result.data["mate_id"], result.data["type"], result.data["alternatives"], bool(result.data.get("aligned", True)), at)
        window.statusBar().showMessage(f"已建立「{result.data['label']}」結合；可在小工具列改類型", 6000)
        return result.data

    def on_smart_drop(self, source: Pick, target: Pick, x: float, y_top: float) -> None:
        self.smart_mate(source, target, QPoint(int(x) + 12, int(y_top) + 12))

    def show_popup(self, mate_id: str, mate_type: str, alternatives: list[str], aligned: bool, at: QPoint | None = None) -> SmartMatePopup:
        if self.popup is None:
            self.popup = SmartMatePopup(self, self.window.viewport)
        self.popup.show_for(mate_id, mate_type, alternatives, aligned, at)
        return self.popup

    # -- 插入新零件 / 編輯零件 -------------------------------------------------------------------------------

    def _plane_from_selection(self) -> dict | None:
        for pick in self.window.selection.items():
            spec = self.spec_of(pick)
            if spec is not None and spec["kind"] in ("plane", "face"):
                return spec
        return None

    def insert_new_part(self, name: str | None = None, plane: dict | None = None, path: str | None = None) -> dict | None:
        """插入新零件: ``plane`` is a ``component_new_part`` plane spec (default: the selected datum plane or planar face)."""
        window = self.window
        plane = plane or self._plane_from_selection()
        if plane is None:  # the plane may be picked after the command
            window.interaction.arm(
                "插入新零件：請點選一個基準面或平面（零件會放在上面）", lambda: self._plane_from_selection() is not None,
                lambda: self.insert_new_part(name, None, path),
            )
            return None
        if name is None:
            name, ok = QInputDialog.getText(window, "插入新零件", "新零件名稱：", text="新零件")
            if not ok or not name.strip():
                return None
        params: dict = {"name": name.strip(), "plane": plane}
        if path is None and window.controller.document.runtime.get("asm_path") is None:
            path, _filter = QFileDialog.getSaveFileName(window, "新零件存檔位置", f"{name}.shcad", "ShinCAD 零件 (*.shcad)")
            if not path:
                return None
        if path:
            params["path"] = path
        result = window.controller.execute("component_new_part", params)
        if not result.ok:
            return None
        window.statusBar().showMessage(f"已插入新零件「{name}」，按右鍵「編輯零件」開始在組合件中畫草圖", 8000)
        return result.data

    def edit_selected_in_context(self) -> object | None:
        picks = [p for p in self.window.selection.items() if p.kind in ("component", "face", "edge", "vertex")]
        if not picks:  # the component may be picked after the command
            window = self.window
            window.interaction.arm(
                "編輯零件：請在圖形區或特徵樹點選要編輯的零組件",
                lambda: any(p.kind in ("component", "face", "edge", "vertex") for p in window.selection.items()),
                self.edit_selected_in_context,
            )
            return None
        return self.edit_in_context(nested.top_id(picks[0].key))

    def edit_in_context(self, component_id: str) -> object | None:
        """在組合件中編輯零件: open the component's part in a window that shows the other components and follows them."""
        from shincad.gui import windows
        from shincad.gui.assembly.context_window import PartContext

        window = self.window
        existing = self.contexts.get(component_id)
        if existing is not None and existing.window.isVisible():  # type: ignore[attr-defined]
            existing.window.raise_()  # type: ignore[attr-defined]
            return existing
        record = window.controller.assembly.component(component_id)
        if record.part_path.lower().endswith(ASSEMBLY_SUFFIX):
            window.statusBar().showMessage("子組合件請用「開啟子組合件」；只有零件能在組合件中編輯", 6000)
            return None
        part_window = windows.open_part_window(window._settings, record.part_path, window)
        if part_window is None:
            return None
        context = PartContext(part_window, window.controller.document, component_id, self)
        self.contexts[component_id] = context
        context.arrange_side_by_side()
        context.sync_cameras(force_from="assembly")
        self._dim_others()
        return context

    def context_closed(self, component_id: str) -> None:
        """The part window of ``component_id`` is gone: the assembly goes back to the saved part and to normal colours."""
        from shincad.assembly.library import library

        self.contexts.pop(component_id, None)
        try:
            self.window.tree.set_editing(component_id, None)
            record = self.window.controller.assembly.component(component_id)
            if library.is_live(record.part_path):
                library.invalidate(record.part_path)
                document = self.window.controller.document
                document.rebuild_all()
                document.notify()
            self._dim_others()
        except (RuntimeError, KeyError):  # the assembly window or the component is gone
            pass

    def notify_contexts(self) -> None:
        """The assembly changed (a component moved ...): the part windows follow."""
        for context in list(self.contexts.values()):
            try:
                context.assembly_changed()  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001  (a part window must not break the assembly's refresh)
                _logger.exception("could not update an in-context part window")
        self._dim_others()

    def _dim_others(self) -> None:
        """While parts are edited in place the other components are drawn translucent (the edited ones stay solid)."""
        if not self.contexts and not self._dimmed:
            return
        display = self.window.display
        looks = asm_configs.display_effective(self.window.controller.assembly)
        if self.contexts:
            looks = {cid: dict(look) for cid, look in looks.items()}
            for cid in display.drawn():
                if nested.top_id(cid) not in self.contexts:
                    look = looks.setdefault(cid, {})
                    look["opacity"] = min(float(look.get("opacity") or 1.0), CONTEXT_OTHERS_OPACITY)
        self._dimmed = bool(self.contexts)
        display.set_looks(looks)

    def show_context_feature(self, component_id: str, feature_id: str) -> bool:
        """A feature listed under the edited component was double-clicked: show it in the part window."""
        context = self.contexts.get(component_id)
        if context is None:
            return False
        part_window = context.window  # type: ignore[attr-defined]
        part_window.raise_()
        return bool(part_window.feature_tree.select_feature(feature_id))

    # -- 外部參考 ---------------------------------------------------------------------------------------------

    def show_external_references(self) -> ExtRefDialog:
        if self.ext_ref_dialog is None:
            self.ext_ref_dialog = ExtRefDialog(self)
        else:
            self.ext_ref_dialog.refresh()
        self.ext_ref_dialog.show()
        return self.ext_ref_dialog

    # -- large assemblies ----------------------------------------------------------------------------------

    def resolve_selected(self) -> bool:
        ids = self.config_panel._selected_components()
        if not ids:
            self.window.statusBar().showMessage("請先選取要還原的零組件", 5000)
            return False
        return self.resolve(ids)

    def resolve(self, ids: list[str] | None) -> bool:
        result = self.window.controller.execute("component_resolve", {"component_ids": ids or []})
        if result.ok and result.data["resolved"]:
            self.window.statusBar().showMessage(f"已還原 {len(result.data['resolved'])} 個零組件，可以選它們的面與邊了", 6000)
        return result.ok

    def resolve_for_pick(self, pick: Pick) -> bool:
        """A whole lightweight component was picked while a form needs faces and edges: load it in full."""
        if pick.kind == "component" and self.window.picker.is_coarse(pick.key):
            return self.resolve([pick.key])
        return False
