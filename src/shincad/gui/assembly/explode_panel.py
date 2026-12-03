"""PropertyManager of 爆炸視圖: the list of 爆炸步驟 and the form that makes or edits one.

A step is the components picked in the 3D view, a direction (a triad axis, or an edge / face / axis picked
in the view) and a distance that can be typed or dragged on the triad. Everything shown while the form is
open is a preview built from the real assembly plus the step being made; nothing is stored until
「新增步驟」/「套用變更」 (or ✓) runs the command.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly.entities import MateReferenceError, make_ref
from shincad.assembly.explode import ExplodeError, component_center, direction_of, explode_offsets
from shincad.assembly.library import library
from shincad.assembly.model import Assembly, ExplodeStep, MateRef
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.assembly.datums import component_of_pick, split_key
from shincad.gui.icons import icon
from shincad.gui.selection import Pick, SelectionModel
from shincad.gui.unit_spin import UnitLabel, UnitSpinBox
from shincad.gui.units_ui import units_of_controller

DEFAULT_DISTANCE = 50.0
DEFAULT_SPACING = 20.0
_COMPONENT_KINDS = ("component", "face", "edge", "vertex")
_DIRECTION_KINDS = ("face", "edge", "datum_plane", "ref_plane", "ref_axis")
_DIRECTION_CHOICES = ("X 軸", "Y 軸", "Z 軸", "選取的邊／面／基準軸")
_PROMPT = "在圖形區（或特徵樹）選取要爆炸的零組件，再拖曳箭頭或輸入距離，按「新增步驟」。"


class ExplodePanel(QWidget):
    """The 爆炸視圖 form (idle until :meth:`open`)."""

    #: The panel closed: True when it was confirmed.
    finished = Signal(bool)
    #: ``dict[component id, offset]`` to show while the form is open; ``None`` when it closed.
    preview_changed = Signal(object)
    #: ``dict(anchor, length, axes, active)`` of the triad to draw, or ``None`` for no triad.
    triad_changed = Signal(object)

    def __init__(self, controller: AssemblyController, selection: SelectionModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.selection = selection
        self.mode = "idle"  # idle | open
        self._busy = False
        self._executed = 0
        self._editing: str | None = None
        self._components: list[str] = []
        self._focus = "components"
        self._ref_dir: dict | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        header = QHBoxLayout()
        self.title = QLabel("爆炸視圖")
        self.title.setStyleSheet("font-weight: bold; font-size: 14px;")
        header.addWidget(self.title)
        header.addStretch(1)
        self.ok_button = QToolButton()
        self.ok_button.setIcon(icon("confirm"))
        self.ok_button.setIconSize(QSize(26, 26))
        self.ok_button.setToolTip("確認")
        self.cancel_button = QToolButton()
        self.cancel_button.setIcon(icon("cancel"))
        self.cancel_button.setIconSize(QSize(26, 26))
        self.cancel_button.setToolTip("取消（還原這次編輯期間新增的步驟）")
        header.addWidget(self.ok_button)
        header.addWidget(self.cancel_button)
        layout.addLayout(header)

        self.prompt = QLabel(_PROMPT)
        self.prompt.setWordWrap(True)
        self.prompt.setStyleSheet("color: #55606e;")
        layout.addWidget(self.prompt)

        layout.addWidget(self._rule("爆炸步驟"))
        self.step_list = QListWidget()
        self.step_list.setFixedHeight(96)
        layout.addWidget(self.step_list)
        buttons = QHBoxLayout()
        self.up_button = QToolButton()
        self.up_button.setText("上移")
        self.down_button = QToolButton()
        self.down_button.setText("下移")
        self.remove_button = QToolButton()
        self.remove_button.setText("刪除步驟")
        for button in (self.up_button, self.down_button, self.remove_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        layout.addWidget(self._rule("設定"))
        layout.addWidget(QLabel("爆炸步驟零組件"))
        self.component_list = QListWidget()
        self.component_list.setFixedHeight(64)
        layout.addWidget(self.component_list)
        layout.addWidget(QLabel("爆炸方向"))
        self.direction_combo = QComboBox()
        self.direction_combo.addItems(list(_DIRECTION_CHOICES))
        self.direction_combo.setCurrentIndex(2)
        layout.addWidget(self.direction_combo)
        self.reverse_check = QCheckBox("反向")
        layout.addWidget(self.reverse_check)
        row = QHBoxLayout()
        row.addWidget(UnitLabel("爆炸距離（mm）", self._units))
        self.distance_spin = self._spin(DEFAULT_DISTANCE)
        row.addWidget(self.distance_spin, 1)
        layout.addLayout(row)
        self.auto_check = QCheckBox("自動間隔零組件")
        layout.addWidget(self.auto_check)
        spacing_row = QHBoxLayout()
        self.spacing_label = UnitLabel("間距（mm）", self._units)
        spacing_row.addWidget(self.spacing_label)
        self.spacing_spin = self._spin(DEFAULT_SPACING)
        spacing_row.addWidget(self.spacing_spin, 1)
        layout.addLayout(spacing_row)
        step_buttons = QHBoxLayout()
        self.add_button = QPushButton("新增步驟")
        self.apply_button = QPushButton("套用變更")
        step_buttons.addWidget(self.add_button)
        step_buttons.addWidget(self.apply_button)
        layout.addLayout(step_buttons)
        self.lines_check = QCheckBox("顯示爆炸直線")
        layout.addWidget(self.lines_check)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        layout.addStretch(1)

        self.ok_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.cancel)
        self.add_button.clicked.connect(self.add_step)
        self.apply_button.clicked.connect(self.apply_step)
        self.remove_button.clicked.connect(self.remove_step)
        self.up_button.clicked.connect(lambda: self.move_step(-1))
        self.down_button.clicked.connect(lambda: self.move_step(1))
        self.step_list.currentRowChanged.connect(self._step_row_changed)
        self.direction_combo.currentIndexChanged.connect(self._direction_changed)
        for spin in (self.distance_spin, self.spacing_spin):
            spin.valueChanged.connect(self._form_changed)
        self.reverse_check.toggled.connect(self._form_changed)
        self.auto_check.toggled.connect(self._form_changed)
        selection.changed.connect(self._selection_changed)
        controller.changed.connect(self._document_changed)
        self._update_controls()

    def _units(self):  # type: ignore[no-untyped-def]
        return units_of_controller(self.controller)

    def _spin(self, value: float) -> UnitSpinBox:
        spin = UnitSpinBox("length", self._units)
        spin.setRange(-100000.0, 100000.0)
        spin.setDecimals(2)
        spin.setSingleStep(5.0)
        spin.setValue(value)
        return spin

    @staticmethod
    def _rule(text: str) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 4, 0, 0)
        row.addWidget(QLabel(f"<b>{text}</b>"))
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        row.addWidget(line, 1)
        return box

    # -- opening and closing -----------------------------------------------------------------------

    @property
    def assembly(self) -> Assembly:
        return self.controller.assembly

    def open(self, step_id: str | None = None) -> None:
        """Show the form; ``step_id`` selects that step for editing."""
        self.mode = "open"
        self._executed = 0
        before = [p for p in self.selection.items() if p.kind in ("component", "face", "edge", "vertex")]
        self._busy = True
        self._reset_form()
        self._busy = False
        self._reload_steps()
        if step_id is not None:
            self.select_step(step_id)
        else:
            self._refresh()
            if before:  # components picked before the command are the first step's components
                self.selection.set(before)

    def accept(self) -> bool:
        """✓: a pending step (components chosen, not yet added) is added first."""
        if self.mode != "open":
            return False
        if self._editing is None and self._components and self._draft() is not None:
            if not self.add_step():
                return False
        self._close(True)
        return True

    def cancel(self) -> None:
        if self.mode != "open":
            return
        undone = 0
        while undone < self._executed and self.controller.undo():
            undone += 1
        self._close(False)

    def _close(self, accepted: bool) -> None:
        self.mode = "idle"
        self._editing = None
        self.preview_changed.emit(None)
        self.triad_changed.emit(None)
        self.finished.emit(accepted)

    # -- form state ---------------------------------------------------------------------------------

    def _reset_form(self) -> None:
        self._editing = None
        self._components = []
        self._ref_dir = None
        self._focus = "components"
        self.direction_combo.setCurrentIndex(2)
        self.reverse_check.setChecked(False)
        self.distance_spin.setValue(DEFAULT_DISTANCE)
        self.auto_check.setChecked(False)
        self.spacing_spin.setValue(DEFAULT_SPACING)
        if len(self.selection):
            self.selection.clear()
        self.step_list.setCurrentRow(-1)

    def _reload_steps(self, keep: str | None = None) -> None:
        names = {c.id: c.name for c in self.assembly.components}
        self._busy = True
        try:
            self.step_list.clear()
            for step in self.assembly.explode.steps:
                members = "、".join(names.get(c, "?") for c in step.components)
                item = QListWidgetItem(f"{step.name}（{members}）")
                item.setData(Qt.ItemDataRole.UserRole, step.id)
                self.step_list.addItem(item)
                if step.id == keep:
                    self.step_list.setCurrentItem(item)
        finally:
            self._busy = False

    def _document_changed(self) -> None:
        if self.mode == "open" and not self._busy:
            self._reload_steps(self._editing)
            self._refresh()

    def _selected_step_id(self) -> str | None:
        item = self.step_list.currentItem()
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    def _step_row_changed(self, _row: int) -> None:
        if self._busy or self.mode != "open":
            return
        step_id = self._selected_step_id()
        if step_id is not None:
            self.select_step(step_id)
        else:
            self._update_controls()

    def select_step(self, step_id: str) -> None:
        """Load a step into the form for editing."""
        step = self.assembly.explode.step(step_id)
        self._busy = True
        try:
            self._editing = step.id
            self._components = [c for c in step.components if any(x.id == c for x in self.assembly.components)]
            self._focus = "components"
            if "axis" in step.direction:
                self._ref_dir = None
                self.direction_combo.setCurrentIndex("xyz".index(step.direction["axis"]))
            else:
                self._ref_dir = None if "ref" not in step.direction else dict(step.direction)
                if "vector" in step.direction:
                    self._ref_dir = dict(step.direction)
                self.direction_combo.setCurrentIndex(3)
            self.reverse_check.setChecked(step.reverse)
            self.distance_spin.setValue(step.distance)
            self.auto_check.setChecked(step.auto_space)
            self.spacing_spin.setValue(step.spacing)
            for i in range(self.step_list.count()):
                if self.step_list.item(i).data(Qt.ItemDataRole.UserRole) == step.id:
                    self.step_list.setCurrentRow(i)
            self.selection.set([Pick("component", key=c) for c in self._components])
        finally:
            self._busy = False
        self._refresh()

    # -- selection -------------------------------------------------------------------------------------

    def _selection_changed(self) -> None:
        if self.mode != "open" or self._busy:
            return
        picks = self.selection.items()
        if self._focus == "direction":
            for pick in reversed(picks):
                if pick.kind in _DIRECTION_KINDS:
                    direction = self._direction_of_pick(pick)
                    if direction is None:
                        return
                    self._ref_dir = direction
                    self._focus = "components"
                    self._busy = True
                    try:
                        self.selection.set([Pick("component", key=c) for c in self._components])
                    finally:
                        self._busy = False
                    self._refresh()
                    return
            return
        ids: list[str] = []
        for pick in picks:
            cid = pick.key if pick.kind in _COMPONENT_KINDS else component_of_pick(pick)
            if cid and cid not in ids and any(c.id == cid for c in self.assembly.components):
                ids.append(cid)
        self._components = ids
        self._refresh()

    def _direction_of_pick(self, pick: Pick) -> dict | None:
        """A direction record from a picked face / edge / plane / axis (and say why when it does not work)."""
        component, name = split_key(pick) if pick.kind != "face" and pick.kind != "edge" else (pick.key, "")
        try:
            if pick.kind == "datum_plane":
                ref = MateRef("plane", component, name=name)
            elif pick.kind in ("ref_plane", "ref_axis"):
                datums = library.datums(self.assembly.component(component or "").part_path)
                ref = make_ref(None, component, {"kind": pick.kind, "feature": name}, datums)
            else:
                shape, _ = library.load(self.assembly.component(pick.key).part_path)
                ref = make_ref(shape, pick.key, {"kind": pick.kind, "index": pick.index})
            direction = {"ref": ref.to_dict()}
            direction_of(self.assembly, direction)
            return direction
        except (MateReferenceError, ExplodeError, KeyError) as exc:
            self._say(str(exc.args[0] if isinstance(exc, KeyError) else exc), error=True)
            return None

    def _direction_changed(self, index: int) -> None:
        if self._busy or self.mode != "open":
            return
        if index == 3:
            # the next face / edge / axis clicked in the view becomes the direction
            self._focus = "direction"
            self._ref_dir = None
            self._busy = True
            try:
                self.selection.clear()
            finally:
                self._busy = False
            self._say("請在圖形區點選一條邊、一個面或一個基準軸（平面取法線方向）。")
        else:
            self._focus = "components"
            self._ref_dir = None
        self._refresh()

    def _form_changed(self, *_args: object) -> None:
        if self._busy or self.mode != "open":
            return
        self._refresh()

    # -- the step being made ----------------------------------------------------------------------------

    def _direction_record(self) -> dict | None:
        index = self.direction_combo.currentIndex()
        if index < 3:
            return {"axis": "xyz"[index]}
        return None if self._ref_dir is None else dict(self._ref_dir)

    def _draft(self) -> ExplodeStep | None:
        direction = self._direction_record()
        if not self._components or direction is None:
            return None
        return ExplodeStep(
            id=self._editing or "__draft__",
            name="預覽",
            components=list(self._components),
            direction=direction,
            distance=self.distance_spin.value(),
            reverse=self.reverse_check.isChecked(),
            auto_space=self.auto_check.isChecked(),
            spacing=self.spacing_spin.value(),
        )

    def _trial_without_draft(self) -> Assembly:
        trial = Assembly.from_dict(self.assembly.to_dict())
        if self._editing is not None:
            trial.explode.steps = [s for s in trial.explode.steps if s.id != self._editing]
        return trial

    def _refresh(self) -> None:
        """Preview and triad for the current form; also keeps the buttons and lists in step."""
        self._fill_component_list()
        self._update_controls()
        if self.mode != "open":
            return
        draft = self._draft()
        base = self._trial_without_draft()
        if self._editing is not None:
            # the steps after the edited one keep their order: put the edited step back in place
            original = [s.id for s in self.assembly.explode.steps].index(self._editing)
        else:
            original = len(base.explode.steps)
        trial = Assembly.from_dict(base.to_dict())
        if draft is not None:
            trial.explode.steps.insert(original, draft)
        offsets = explode_offsets(trial)
        self.preview_changed.emit(offsets)
        self.triad_changed.emit(self._triad(base, draft))

    def _triad(self, base: Assembly, draft: ExplodeStep | None) -> dict | None:
        if not self._components or self.mode != "open":
            return None
        before = explode_offsets(base)
        centers = [component_center(self.assembly, c) + before.get(c, np.zeros(3)) for c in self._components]
        anchor = np.mean(centers, axis=0)
        size = 0.0
        for component in self.assembly.components:
            shape, _ = library.load(component.part_path)
            if shape is not None:
                box = shape.BoundingBox()
                size = max(size, box.xlen, box.ylen, box.zlen)
        length = max(30.0, 0.9 * size)
        direction = self._direction_record()
        if direction is not None and "axis" not in direction:
            try:
                vector = direction_of(self.assembly, direction, self.reverse_check.isChecked())
            except ExplodeError:
                return None
            return {"anchor": anchor, "length": length, "axes": {"ref": vector}, "active": "ref"}
        axes = {"x": np.array([1.0, 0, 0]), "y": np.array([0, 1.0, 0]), "z": np.array([0, 0, 1.0])}
        active = direction["axis"] if direction is not None else None
        if active is not None and self.reverse_check.isChecked():
            axes[active] = -axes[active]
        return {"anchor": anchor, "length": length, "axes": axes, "active": active}

    def drag_axis(self, name: str, distance: float) -> None:
        """The triad arrow ``name`` was dragged ``distance`` mm (from the anchor along its arrow)."""
        self._busy = True
        try:
            if name in ("x", "y", "z"):
                self.direction_combo.setCurrentIndex("xyz".index(name))
                self.reverse_check.setChecked(False)
            self.distance_spin.setValue(round(distance, 2))
        finally:
            self._busy = False
        self._refresh()

    # -- commands ----------------------------------------------------------------------------------------

    def _params(self, draft: ExplodeStep) -> dict:
        return {
            "components": list(draft.components),
            "direction": draft.direction,
            "distance": draft.distance,
            "reverse": draft.reverse,
            "auto_space": draft.auto_space,
            "spacing": draft.spacing,
        }

    def add_step(self) -> bool:
        draft = self._draft()
        if draft is None:
            self._say("請先選取零組件與爆炸方向", error=True)
            return False
        result = self.controller.execute("explode_step_add", self._params(draft), report=False)
        if not result.ok:
            self._say(result.message, error=True)
            return False
        self._executed += 1
        self._busy = True
        try:
            self._editing = None
            self._components = []
            self._ref_dir = None if self.direction_combo.currentIndex() == 3 else self._ref_dir
            self.selection.clear()
        finally:
            self._busy = False
        self._reload_steps()
        self._say(f"已新增「{result.data['name']}」")
        self._refresh()
        return True

    def apply_step(self) -> bool:
        draft = self._draft()
        if draft is None or self._editing is None:
            return False
        params = {"step_id": self._editing, **self._params(draft)}
        result = self.controller.execute("explode_step_edit", params, report=False)
        if not result.ok:
            self._say(result.message, error=True)
            return False
        self._executed += 1
        self._reload_steps(self._editing)
        self._say("已套用變更")
        self._refresh()
        return True

    def remove_step(self) -> bool:
        step_id = self._selected_step_id()
        if step_id is None:
            return False
        result = self.controller.execute("explode_step_delete", {"step_id": step_id}, report=False)
        if not result.ok:
            self._say(result.message, error=True)
            return False
        self._executed += 1
        self._busy = True
        try:
            self._editing = None
            self._components = []
            self.selection.clear()
        finally:
            self._busy = False
        self._reload_steps()
        self._refresh()
        return True

    def move_step(self, delta: int) -> bool:
        step_id = self._selected_step_id()
        if step_id is None:
            return False
        steps = self.assembly.explode.steps
        index = [s.id for s in steps].index(step_id) + delta
        if not 0 <= index < len(steps):
            return False
        result = self.controller.execute("explode_step_reorder", {"step_id": step_id, "index": index}, report=False)
        if result.ok:
            self._executed += 1
            self._reload_steps(step_id)
            self._refresh()
        return result.ok

    # -- display -----------------------------------------------------------------------------------------

    def _fill_component_list(self) -> None:
        names = {c.id: c.name for c in self.assembly.components}
        self.component_list.clear()
        for cid in self._components:
            self.component_list.addItem(names.get(cid, cid))

    def _update_controls(self) -> None:
        editing = self._editing is not None
        has_step = self._selected_step_id() is not None
        self.add_button.setEnabled(self._draft() is not None)
        self.apply_button.setEnabled(editing and self._draft() is not None)
        for button in (self.remove_button, self.up_button, self.down_button):
            button.setEnabled(has_step)
        self.spacing_spin.setEnabled(self.auto_check.isChecked())
        self.spacing_label.setEnabled(self.auto_check.isChecked())
        self.prompt.setText(f"編輯「{self.assembly.explode.step(self._editing).name}」" if editing and self._editing in {s.id for s in self.assembly.explode.steps} else _PROMPT)

    def _say(self, text: str, *, error: bool = False) -> None:
        self.message.setStyleSheet("color: #c0392b;" if error else "color: #55606e;")
        self.message.setText(text)
