"""Wave AQ in the assembly window: 結合診斷 (MateXpert), 間隙驗證, 孔對正, SpeedPak and 面的外部參考.

``AqUi`` owns the actions and the dialogs; the window wires the actions into its menus and tool tabs. Everything
goes through commands (``mate_diagnose``, ``clearance_check``, ``hole_alignment_check``, ``speedpak_*``,
``ext_ref_add_face``), the dialogs only show their results and point them out in the 3D view.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly import nested
from shincad.gui.actions import make_action
from shincad.gui.assembly.tree import KIND_MATE
from shincad.gui.view_annotations import annotations_of

if TYPE_CHECKING:
    from shincad.gui.assembly.window import AssemblyWindow

_logger = logging.getLogger("shincad.gui")

ORANGE = (0.95, 0.55, 0.10)
RED = (0.90, 0.15, 0.15)
GREEN = (0.10, 0.60, 0.20)
CLEARANCE_OWNER = "clearance"
HOLES_OWNER = "holes"


def _name(window: "AssemblyWindow", component_id: str) -> str:
    try:
        return nested.component_record(window.controller.assembly, component_id).name
    except KeyError:
        return component_id


def _item(text: str, data: object = None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if data is not None:
        item.setData(Qt.ItemDataRole.UserRole, data)
    return item


# -- 結合診斷 -------------------------------------------------------------------------------------------------


class MateXpertDialog(QDialog):
    """結合診斷: the conflicting / repeated mates, why, and which one to suppress."""

    def __init__(self, ui: "AqUi") -> None:
        super().__init__(ui.window)
        self.ui = ui
        self.setWindowTitle("結合診斷")
        self.setModal(False)
        self.resize(520, 420)
        layout = QVBoxLayout(self)
        self.summary = QLabel("")
        layout.addWidget(self.summary)
        self.issue_list = QListWidget()
        self.issue_list.setMaximumHeight(110)
        layout.addWidget(self.issue_list)
        self.detail = QTextBrowser()
        layout.addWidget(self.detail, 1)
        buttons = QHBoxLayout()
        self.suppress_button = QPushButton("抑制建議的結合")
        self.suppress_button.setToolTip("抑制建議清單裡的第一個結合，讓其餘結合恢復成立")
        self.refresh_button = QPushButton("重新診斷")
        close = QPushButton("關閉")
        buttons.addWidget(self.suppress_button)
        buttons.addWidget(self.refresh_button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.issues: list[dict] = []
        self.issue_list.currentRowChanged.connect(self._show_issue)
        self.suppress_button.clicked.connect(self.suppress_suggested)
        self.refresh_button.clicked.connect(self.refresh)
        close.clicked.connect(self.close)
        self.refresh()

    def refresh(self) -> None:
        window = self.ui.window
        result = window.controller.execute("mate_diagnose", {}, report=False)
        self.issues = result.data.get("issues", []) if result.ok else []
        self.issue_list.blockSignals(True)
        self.issue_list.clear()
        for issue in self.issues:
            kind = "衝突" if issue["kind"] == "conflict" else "重複（過度定義）"
            names = "、".join(m["text"].split("（", 1)[0] for m in issue["mates"])
            QListWidgetItem(f"{kind}：{names}", self.issue_list)
        self.issue_list.blockSignals(False)
        if not self.issues:
            self.summary.setText("所有結合都成立，沒有衝突，也沒有重複的結合。")
            self.detail.setPlainText("")
            window.display.clear_highlight()
        else:
            conflicts = sum(1 for i in self.issues if i["kind"] == "conflict")
            self.summary.setText(f"發現 {len(self.issues)} 個問題" + (f"（{conflicts} 組衝突）" if conflicts else "（結合都成立，但有重複）"))
            self.issue_list.setCurrentRow(0)
        self.suppress_button.setEnabled(bool(self.issues) and bool(self.issues[0]["suggestions"]))

    def _show_issue(self, row: int) -> None:
        window = self.ui.window
        if not 0 <= row < len(self.issues):
            return
        issue = self.issues[row]
        lines = [issue["explanation"], "", "相關的結合："]
        lines += [f"  • {m['text']}" for m in issue["mates"]]
        if issue["suggestions"]:
            lines += ["", "建議："]
            lines += [f"  • {s['text']}" for s in issue["suggestions"]]
        self.detail.setPlainText("\n".join(lines))
        window.display.highlight([c["id"] for c in issue["components"]], RED)
        if issue["mates"]:
            window.tree.select_item(KIND_MATE, issue["mates"][0]["id"])
        window.statusBar().showMessage("有問題的零組件以紅色標示", 6000)

    def suppress_suggested(self) -> bool:
        row = self.issue_list.currentRow()
        if not 0 <= row < len(self.issues) or not self.issues[row]["suggestions"]:
            return False
        mate_id = self.issues[row]["suggestions"][0]["mate_id"]
        result = self.ui.window.controller.execute("mate_suppress", {"mate_id": mate_id, "suppressed": True})
        self.refresh()
        return result.ok

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.ui.window.display.clear_highlight()
        super().closeEvent(event)


# -- 間隙驗證 / 孔對正 -------------------------------------------------------------------------------------------


class ClearanceDialog(QDialog):
    """間隙驗證 and 孔對正 in one non-modal dialog."""

    def __init__(self, ui: "AqUi") -> None:
        super().__init__(ui.window)
        self.ui = ui
        self.setWindowTitle("間隙驗證與孔對正")
        self.setModal(False)
        self.resize(640, 480)
        layout = QVBoxLayout(self)
        self.components = QListWidget()
        self.components.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.components.setMaximumHeight(96)
        layout.addWidget(QLabel("選取要檢查的零組件（不選＝全部）"))
        layout.addWidget(self.components)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        # 間隙驗證
        clearance = QWidget()
        cl = QVBoxLayout(clearance)
        row = QHBoxLayout()
        row.addWidget(QLabel("最小間隙 (mm)"))
        self.minimum = QDoubleSpinBox()
        self.minimum.setRange(0.0, 1000.0)
        self.minimum.setDecimals(3)
        self.minimum.setValue(1.0)
        row.addWidget(self.minimum)
        self.versus_rest = QCheckBox("與其餘零組件比對")
        self.versus_rest.setToolTip("勾選：選取的零組件只和沒選的零組件比對；不勾：選取的零組件彼此比對")
        row.addWidget(self.versus_rest)
        row.addStretch(1)
        self.run_clearance_button = QPushButton("驗證間隙")
        row.addWidget(self.run_clearance_button)
        cl.addLayout(row)
        self.clearance_table = QTableWidget(0, 4)
        self.clearance_table.setHorizontalHeaderLabels(["零組件甲", "零組件乙", "最小距離 (mm)", "結果"])
        self.clearance_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.clearance_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.clearance_table.horizontalHeader().setStretchLastSection(True)
        cl.addWidget(self.clearance_table)
        self.clearance_label = QLabel("")
        cl.addWidget(self.clearance_label)
        self.tabs.addTab(clearance, "間隙驗證")
        # 孔對正
        holes = QWidget()
        hl = QVBoxLayout(holes)
        row = QHBoxLayout()
        row.addWidget(QLabel("軸線偏移上限 (mm)"))
        self.hole_tolerance = QDoubleSpinBox()
        self.hole_tolerance.setRange(0.001, 100.0)
        self.hole_tolerance.setDecimals(3)
        self.hole_tolerance.setValue(1.0)
        row.addWidget(self.hole_tolerance)
        self.include_aligned = QCheckBox("也列出已對正的孔")
        row.addWidget(self.include_aligned)
        row.addStretch(1)
        self.run_holes_button = QPushButton("檢查孔對正")
        row.addWidget(self.run_holes_button)
        hl.addLayout(row)
        self.hole_table = QTableWidget(0, 6)
        self.hole_table.setHorizontalHeaderLabels(["零組件甲", "孔徑甲 (mm)", "零組件乙", "孔徑乙 (mm)", "偏移 (mm)", "結果"])
        self.hole_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.hole_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.hole_table.horizontalHeader().setStretchLastSection(True)
        hl.addWidget(self.hole_table)
        self.hole_label = QLabel("")
        hl.addWidget(self.hole_label)
        self.tabs.addTab(holes, "孔對正")
        close = QPushButton("關閉")
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        close.clicked.connect(self.close)
        self.run_clearance_button.clicked.connect(self.run_clearance)
        self.run_holes_button.clicked.connect(self.run_holes)
        self.clearance_table.currentCellChanged.connect(lambda row, *_: self._mark_clearance(row))
        self.hole_table.currentCellChanged.connect(lambda row, *_: self._mark_hole(row))
        self.clearance_rows: list[dict] = []
        self.hole_rows: list[dict] = []
        self.reload_components()

    def reload_components(self, preselect: list[str] | None = None) -> None:
        window = self.ui.window
        self.components.clear()
        picked = set(preselect or self.ui.selected_components())
        for component in window.controller.assembly.components:
            if component.suppressed:
                continue
            item = QListWidgetItem(component.name, self.components)
            item.setData(Qt.ItemDataRole.UserRole, component.id)
            item.setSelected(component.id in picked)

    def chosen(self) -> list[str]:
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.components.selectedItems()]

    # -- 間隙驗證
    def run_clearance(self) -> dict | None:
        window = self.ui.window
        chosen = self.chosen()
        params: dict = {"minimum": self.minimum.value()}
        if chosen:
            params["components"] = chosen
            if self.versus_rest.isChecked():
                params["against"] = [c.id for c in window.controller.assembly.components if c.id not in chosen and not c.suppressed]
        result = window.controller.execute("clearance_check", params)
        window.display.clear_marks()
        if not result.ok:
            return None
        self.clearance_rows = result.data["pairs"]
        self.clearance_table.setRowCount(len(self.clearance_rows))
        for i, row in enumerate(self.clearance_rows):
            for col, text in enumerate((row["names"][0], row["names"][1], f"{row['distance']:.3f}", row["state_text"])):
                item = _item(text)
                if row["state"] in ("interference", "too_close"):
                    item.setForeground(Qt.GlobalColor.red)
                self.clearance_table.setItem(i, col, item)
        self.clearance_label.setText(
            ("全部通過" if result.data["passed"] else f"有 {result.data['violations']} 組不合格")
            + (f"；最小間隙 {result.data['smallest']:.3f} mm" if result.data["smallest"] is not None else "")
        )
        self._annotate_clearance()
        if self.clearance_rows:
            self.clearance_table.selectRow(0)
        return result.data

    def _annotate_clearance(self) -> None:
        """Wave BE: every pair's shortest line with its distance as a tag (red when it breaks the minimum, green otherwise)."""
        from shincad.core.units import format_length
        from shincad.gui.units_ui import units_of_controller

        window = self.ui.window
        notes = annotations_of(window.viewport)
        notes.clear(CLEARANCE_OWNER)
        units = units_of_controller(window.controller)
        for i, row in enumerate(self.clearance_rows):
            bad = row["state"] in ("interference", "too_close")
            color = RED if bad else GREEN
            a, b = tuple(row["point_first"]), tuple(row["point_second"])
            notes.add_segments(CLEARANCE_OWNER, [a, b], color, 3.0, dots=True, key=i)
            middle = tuple((a[k] + b[k]) / 2.0 for k in range(3))
            distance = format_length(row["distance"], units, decimals=max(units.length_decimals, 3), unit=True)
            notes.add_label(
                CLEARANCE_OWNER, f"{row['names'][0]} ↔ {row['names'][1]}\n間隙 {distance}　{row['state_text']}", middle, color,
                offset=(28, -30 - 4 * (i % 4)), key=i,
            )
        notes.reposition()

    def _mark_clearance(self, row: int) -> None:
        window = self.ui.window
        if not 0 <= row < len(self.clearance_rows):
            return
        data = self.clearance_rows[row]
        window.display.highlight([data["first"], data["second"]], ORANGE)
        window.display.show_marks([(tuple(data["point_first"]), tuple(data["point_second"]))], RED)
        notes = annotations_of(window.viewport)
        notes.emphasise(CLEARANCE_OWNER, row)
        notes.frame(CLEARANCE_OWNER, row, margin=2.0)

    # -- 孔對正
    def run_holes(self) -> dict | None:
        window = self.ui.window
        chosen = self.chosen()
        params: dict = {"tolerance": self.hole_tolerance.value(), "include_aligned": self.include_aligned.isChecked()}
        if chosen:
            params["components"] = chosen
        result = window.controller.execute("hole_alignment_check", params)
        window.display.clear_marks()
        if not result.ok:
            return None
        self.hole_rows = result.data["pairs"]
        self.hole_table.setRowCount(len(self.hole_rows))
        for i, row in enumerate(self.hole_rows):
            for col, text in enumerate((
                row["first"]["name"], f"{2 * row['first']['radius']:.2f}", row["second"]["name"], f"{2 * row['second']['radius']:.2f}",
                f"{row['offset']:.3f}", row["state_text"],
            )):
                item = _item(text)
                if row["state"] != "aligned":
                    item.setForeground(Qt.GlobalColor.red)
                self.hole_table.setItem(i, col, item)
        bad = result.data["misaligned"]
        self.hole_label.setText("沒有發現未對正的孔" if not bad else f"有 {bad} 組孔沒有對正")
        self._annotate_holes()
        if self.hole_rows:
            self.hole_table.selectRow(0)
        return result.data

    def _annotate_holes(self) -> None:
        """Wave BE: the offset line between each pair of hole axes with its value as a tag."""
        from shincad.core.units import format_length
        from shincad.gui.units_ui import units_of_controller

        window = self.ui.window
        notes = annotations_of(window.viewport)
        notes.clear(HOLES_OWNER)
        units = units_of_controller(window.controller)
        for i, row in enumerate(self.hole_rows):
            bad = row["state"] != "aligned"
            color = RED if bad else GREEN
            a, b = tuple(row["point_first"]), tuple(row["point_second"])
            notes.add_segments(HOLES_OWNER, [a, b], color, 3.0, dots=True, key=i)
            middle = tuple((a[k] + b[k]) / 2.0 for k in range(3))
            offset = format_length(row["offset"], units, decimals=max(units.length_decimals, 3), unit=True)
            notes.add_label(
                HOLES_OWNER, f"孔 {row['first']['name']} ↔ {row['second']['name']}\n偏移 {offset}　{row['state_text']}", middle, color,
                offset=(28, -30 - 4 * (i % 4)), key=i,
            )
        notes.reposition()

    def _mark_hole(self, row: int) -> None:
        window = self.ui.window
        if not 0 <= row < len(self.hole_rows):
            return
        data = self.hole_rows[row]
        window.display.highlight([data["first"]["component"], data["second"]["component"]], ORANGE)
        window.display.show_marks([(tuple(data["point_first"]), tuple(data["point_second"]))], RED)
        notes = annotations_of(window.viewport)
        notes.emphasise(HOLES_OWNER, row)
        notes.frame(HOLES_OWNER, row, margin=2.0)

    def clear_view(self) -> None:
        """Take everything this dialog pointed out in the view away."""
        notes = annotations_of(self.ui.window.viewport)
        for owner in (CLEARANCE_OWNER, HOLES_OWNER):
            if notes.has(owner):
                notes.clear(owner)

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        self.ui.window.display.clear_marks()
        self.ui.window.display.clear_highlight()
        self.clear_view()
        super().closeEvent(event)


# -- 面的外部參考 ---------------------------------------------------------------------------------------------------


class FaceRefDialog(QDialog):
    """Sketch on a face of another component, or a plane offset from it: pick the owner part, the source face, the kind."""

    def __init__(self, ui: "AqUi") -> None:
        super().__init__(ui.window)
        self.ui = ui
        self.setWindowTitle("面的外部參考")
        self.setModal(False)
        self.resize(420, 240)
        layout = QVBoxLayout(self)
        self.source_label = QLabel("")
        self.source_label.setWordWrap(True)
        layout.addWidget(self.source_label)
        row = QHBoxLayout()
        row.addWidget(QLabel("建立在零件："))
        self.owner = QComboBox()
        row.addWidget(self.owner, 1)
        layout.addLayout(row)
        self.sketch_radio = QRadioButton("在這個面上畫草圖")
        self.plane_radio = QRadioButton("從這個面偏移的基準面")
        self.sketch_radio.setChecked(True)
        layout.addWidget(self.sketch_radio)
        layout.addWidget(self.plane_radio)
        row = QHBoxLayout()
        row.addWidget(QLabel("偏移 (mm)"))
        self.offset = QDoubleSpinBox()
        self.offset.setRange(0.0, 10000.0)
        self.offset.setDecimals(3)
        self.offset.setValue(5.0)
        row.addWidget(self.offset)
        self.flip = QCheckBox("反向")
        row.addWidget(self.flip)
        row.addStretch(1)
        layout.addLayout(row)
        buttons = QHBoxLayout()
        self.reload_button = QPushButton("用目前選取的面")
        self.ok_button = QPushButton("建立")
        close = QPushButton("關閉")
        buttons.addWidget(self.reload_button)
        buttons.addStretch(1)
        buttons.addWidget(self.ok_button)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.plane_radio.toggled.connect(self._sync)
        self.reload_button.clicked.connect(self.reload)
        self.ok_button.clicked.connect(self.create)
        close.clicked.connect(self.close)
        self.source: tuple[str, int] | None = None
        self.reload()

    def _sync(self) -> None:
        self.offset.setEnabled(self.plane_radio.isChecked())
        self.flip.setEnabled(self.plane_radio.isChecked())

    def reload(self) -> None:
        window = self.ui.window
        self.source = None
        faces = [(p.key, p.index) for p in window.selection.items() if p.kind == "face"]
        assembly = window.controller.assembly
        self.owner.clear()
        parts = [c for c in assembly.components if not c.suppressed and not nested.is_subassembly(c.part_path)]
        picked_owner = None
        if faces:
            owner_id, index = nested.locate(assembly, faces[0][0], "face", faces[0][1])
            self.source = (owner_id, index)
            picked_owner = owner_id
        for component in parts:
            if component.id != picked_owner:
                self.owner.addItem(component.name, component.id)
        if self.source is None:
            self.source_label.setText("來源面：請先在圖形區選一個零組件的平面，再按「用目前選取的面」")
        else:
            self.source_label.setText(f"來源面：零組件「{_name(window, self.source[0])}」的面 #{self.source[1]}（要建立在另一個零件裡）")
        self._sync()

    def create(self) -> dict | None:
        if self.source is None or self.owner.currentIndex() < 0:
            self.ui.window.statusBar().showMessage("面的外部參考：請先選取來源面與要建立的零件", 6000)
            return None
        return self.ui.add_face_reference(
            self.owner.currentData(), self.source[0], self.source[1], "offset_plane" if self.plane_radio.isChecked() else "sketch",
            self.offset.value(), self.flip.isChecked(),
        )


# -- the UI object ---------------------------------------------------------------------------------------------


class AqUi(QObject):
    """Actions and dialogs of Wave AQ for one assembly window."""

    def __init__(self, window: "AssemblyWindow") -> None:
        super().__init__(window)
        self.window = window
        self.matexpert_dialog: MateXpertDialog | None = None
        self.clearance_dialog: ClearanceDialog | None = None
        self.face_ref_dialog: FaceRefDialog | None = None
        self.matexpert_action = make_action(
            window, "結合診斷…", "mate_diagnose", "結合衝突或重複時，列出有問題的結合、說明原因並建議抑制哪一個", self.show_matexpert
        )
        self.clearance_action = make_action(
            window, "間隙驗證…", "clearance", "量測零組件之間的最小距離，與要求的最小間隙比較", self.show_clearance
        )
        self.holes_action = make_action(
            window, "孔對正…", "hole_align", "找出不同零組件上軸線幾乎重合但沒有對正的孔", lambda: self.show_clearance(tab=1)
        )
        self.face_ref_action = make_action(
            window, "面的外部參考…", "face_reference", "在另一個零件裡，以選取的面建立草圖或偏移基準面（外部參考）", self.show_face_reference
        )

    # -- helpers ------------------------------------------------------------------------------------------

    def selected_components(self) -> list[str]:
        found: list[str] = []
        for pick in self.window.selection.items():
            if pick.kind in ("component", "face", "edge", "vertex"):
                top = nested.top_id(pick.key)
                if top not in found:
                    found.append(top)
        return found

    def after_refresh(self) -> None:
        """The window redrew after an assembly change: an open diagnosis follows it, point-outs that no longer fit go away."""
        self.window.display.clear_marks()
        if self.clearance_dialog is not None:
            self.clearance_dialog.clear_view()  # the lines and tags no longer match the redrawn assembly
        if self.matexpert_dialog is not None and self.matexpert_dialog.isVisible():
            self.matexpert_dialog.refresh()
        if self.clearance_dialog is not None and self.clearance_dialog.isVisible():
            self.clearance_dialog.reload_components(self.clearance_dialog.chosen())

    # -- 結合診斷 -------------------------------------------------------------------------------------------

    def show_matexpert(self) -> MateXpertDialog:
        if self.matexpert_dialog is None:
            self.matexpert_dialog = MateXpertDialog(self)
        else:
            self.matexpert_dialog.refresh()
        self.matexpert_dialog.show()
        return self.matexpert_dialog

    # -- 間隙驗證 / 孔對正 --------------------------------------------------------------------------------------

    def show_clearance(self, tab: int = 0) -> ClearanceDialog:
        if self.clearance_dialog is None:
            self.clearance_dialog = ClearanceDialog(self)
        else:
            self.clearance_dialog.reload_components()
        self.clearance_dialog.tabs.setCurrentIndex(tab)
        self.clearance_dialog.show()
        return self.clearance_dialog

    # -- 面的外部參考 ------------------------------------------------------------------------------------------

    def show_face_reference(self) -> FaceRefDialog:
        if self.face_ref_dialog is None:
            self.face_ref_dialog = FaceRefDialog(self)
        else:
            self.face_ref_dialog.reload()
        self.face_ref_dialog.show()
        return self.face_ref_dialog

    def add_face_reference(self, owner: str, source: str, face: int, kind: str, offset: float = 0.0, flip: bool = False) -> dict | None:
        context = self.window.topdown.contexts.get(owner)
        if context is not None:  # the part is open in its own window: the feature goes in there (undoable, not yet saved)
            part_controller = context.window.controller  # type: ignore[attr-defined]
            try:
                data = context.context.add_face_reference(  # type: ignore[attr-defined]
                    part_controller.session, part_controller.part, source, face, kind, offset, flip
                )
            except Exception as exc:  # noqa: BLE001  (CommandError: the message is for the user)
                self.window.statusBar().showMessage(str(exc), 8000)
                return None
            context.update_label()  # type: ignore[attr-defined]
        else:
            params: dict = {"owner": owner, "source_component": source, "face": face, "as": kind}
            if kind == "offset_plane":
                params.update(offset=offset, flip=flip)
            result = self.window.controller.execute("ext_ref_add_face", params)
            if not result.ok:
                return None
            data = result.data
        what = "偏移基準面" if kind == "offset_plane" else "面上的草圖"
        self.window.statusBar().showMessage(f"已在零件「{_name(self.window, owner)}」建立{what}，參考零組件「{_name(self.window, source)}」的面", 8000)
        return data

    # -- SpeedPak ----------------------------------------------------------------------------------------------

    def on_speedpak(self, action: str, component_id: str) -> bool:
        controller = self.window.controller
        if action == "build":
            result = controller.execute("speedpak_build", {"component_id": component_id})
            if result.ok:
                self.window.statusBar().showMessage(
                    f"已建立 SpeedPak：保留 {result.data['kept']} / {result.data['total']} 個面，顯示改用 SpeedPak（結合只能選保留的面）", 8000
                )
            return result.ok
        result = controller.execute("speedpak_use", {"component_id": component_id, "enabled": action == "use"})
        if result.ok:
            self.window.statusBar().showMessage("已改用 SpeedPak" if action == "use" else "已改用完整模型", 5000)
        return result.ok
