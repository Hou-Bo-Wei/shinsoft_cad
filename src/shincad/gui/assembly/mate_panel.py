"""PropertyManager of 結合: pick two entities, choose the mate type, preview, ✓."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QRadioButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly.entities import MateReferenceError, describe_ref, entity_from_ref, make_ref
from shincad.assembly.model import MATE_LABELS, MATE_TYPES, Mate, MateRef
from shincad.assembly.problem import try_mate
from shincad.assembly.library import library
from shincad.assembly.solver import Constraint, Entity, mate_is_valid, measure_angle, residual
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.assembly.datums import split_key
from shincad.gui.assembly.tree import MATE_ICONS
from shincad.gui.icons import icon
from shincad.gui.selection import Pick, SelectionModel

DEFAULT_DISTANCE = 10.0
DEFAULT_ANGLE = 90.0
_PICKABLE = ("face", "edge", "vertex", "component", "datum_plane", "origin", "ref_plane", "ref_axis")
_PROMPT = "在圖形區或特徵樹選取兩個要結合的面、邊、頂點、基準面、原點或參考幾何（Ctrl＋點選可取消）。"


def suggest_type(kind_a: str, kind_b: str, radius_a: bool, radius_b: bool) -> str:
    """The mate a pair of picks most likely wants (SolidWorks suggests one the same way)."""
    kinds = {kind_a, kind_b}
    if kinds == {"line"} and radius_a and radius_b:
        return "concentric"
    if kinds in ({"plane", "line"}, {"plane", "point"}) and (radius_a or radius_b):
        return "tangent"
    if kinds in ({"line", "point"}, {"point"}) and radius_a and radius_b:
        return "tangent"
    return "coincident"


class MatePanel(QWidget):
    """The 結合 form. It reads the selection model (the first two face/edge/vertex/component picks)."""

    #: The panel closed: True when a mate was made or changed.
    finished = Signal(bool)
    #: Poses of the preview solve (``None``: nothing to preview).
    preview_changed = Signal(object)

    def __init__(self, controller: AssemblyController, selection: SelectionModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.selection = selection
        self.mode = "idle"  # idle | new | edit
        self._edit_id: str | None = None
        self._user_alignment: bool | None = None
        self._busy = False
        self._refs: list[MateRef] = []
        self._entities: list[Entity | None] = []
        self._type: str | None = None
        self._trial_ok = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        header = QHBoxLayout()
        self.title = QLabel("結合")
        self.title.setStyleSheet("font-weight: bold; font-size: 14px;")
        header.addWidget(self.title)
        header.addStretch(1)
        self.ok_button = QToolButton()
        self.ok_button.setIcon(icon("confirm"))
        self.ok_button.setIconSize(QSize(26, 26))
        self.ok_button.setToolTip("確認（建立結合）")
        self.cancel_button = QToolButton()
        self.cancel_button.setIcon(icon("cancel"))
        self.cancel_button.setIconSize(QSize(26, 26))
        self.cancel_button.setToolTip("取消")
        header.addWidget(self.ok_button)
        header.addWidget(self.cancel_button)
        layout.addLayout(header)

        self.prompt = QLabel(_PROMPT)
        self.prompt.setWordWrap(True)
        self.prompt.setStyleSheet("color: #55606e;")
        layout.addWidget(self.prompt)
        layout.addWidget(QLabel("要結合的實體"))
        self.picks = QListWidget()
        self.picks.setFixedHeight(64)
        layout.addWidget(self.picks)

        layout.addWidget(self._rule("結合類型"))
        grid = QGridLayout()
        grid.setSpacing(4)
        self.type_group = QButtonGroup(self)
        self.type_group.setExclusive(True)
        self.type_buttons: dict[str, QToolButton] = {}
        for i, mate_type in enumerate(MATE_TYPES):
            button = QToolButton()
            button.setCheckable(True)
            button.setIcon(icon(MATE_ICONS[mate_type]))
            button.setIconSize(QSize(24, 24))
            button.setText(MATE_LABELS[mate_type])
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setToolTip(MATE_LABELS[mate_type])
            button.setMinimumWidth(96)
            self.type_group.addButton(button)
            self.type_buttons[mate_type] = button
            grid.addWidget(button, i // 2, i % 2)
            button.clicked.connect(lambda _checked=False, t=mate_type: self._type_clicked(t))
        layout.addLayout(grid)

        layout.addWidget(self._rule("選項"))
        self.value_row = QWidget()
        value_layout = QHBoxLayout(self.value_row)
        value_layout.setContentsMargins(0, 0, 0, 0)
        self.value_label = QLabel("距離")
        self.value_spin = QDoubleSpinBox()
        self.value_spin.setRange(-100000.0, 100000.0)
        self.value_spin.setDecimals(3)
        self.value_spin.setSingleStep(1.0)
        value_layout.addWidget(self.value_label)
        value_layout.addWidget(self.value_spin, 1)
        layout.addWidget(self.value_row)
        self.flip_check = QCheckBox("反轉尺寸方向")
        layout.addWidget(self.flip_check)
        self.align_row = QWidget()
        align_layout = QHBoxLayout(self.align_row)
        align_layout.setContentsMargins(0, 0, 0, 0)
        self.aligned_radio = QRadioButton("同向對齊")
        self.anti_radio = QRadioButton("反向對齊")
        align_layout.addWidget(self.aligned_radio)
        align_layout.addWidget(self.anti_radio)
        layout.addWidget(self.align_row)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        layout.addStretch(1)

        self.ok_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.cancel)
        self.value_spin.valueChanged.connect(self._options_changed)
        self.flip_check.toggled.connect(self._options_changed)
        self.aligned_radio.clicked.connect(lambda: self._alignment_clicked(True))
        self.anti_radio.clicked.connect(lambda: self._alignment_clicked(False))
        selection.changed.connect(self._selection_changed)
        self._update_options()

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

    def open_new(self) -> None:
        """Start a new mate from whatever is selected now."""
        self.mode = "new"
        self._edit_id = None
        self._user_alignment = None
        self._type = None
        self.title.setText("結合")
        self.prompt.setText(_PROMPT)
        for button in self.type_buttons.values():
            button.setAutoExclusive(False)
            button.setChecked(False)
        self._read_selection()

    def open_edit(self, mate_id: str) -> None:
        """Change the value, flip or alignment of an existing mate."""
        assembly = self.controller.assembly
        mate = assembly.mate(mate_id)
        self.mode = "edit"
        self._edit_id = mate_id
        self._type = mate.type
        self._user_alignment = mate.aligned
        self.title.setText(f"編輯結合：{mate.name}")
        self.prompt.setText("可以修改距離／角度、反轉方向與對齊方式。")
        self._refs = list(mate.refs)
        self._entities = []
        names = {c.id: c.name for c in assembly.components}
        self.picks.clear()
        for ref in mate.refs:
            self.picks.addItem(describe_ref(ref, names.get(ref.component) if ref.component else None))
        self._busy = True
        for t, button in self.type_buttons.items():
            button.setChecked(t == mate.type)
            button.setEnabled(False)
        self._update_options()  # sets the value range for this mate type first
        self.value_spin.setValue(mate.value)
        self.flip_check.setChecked(mate.flip)
        (self.aligned_radio if mate.aligned else self.anti_radio).setChecked(True)
        self._busy = False
        self._update_options()
        self._preview()

    def accept(self) -> bool:
        """✓: make (or change) the mate. Returns True when it worked; errors stay in the panel."""
        if self.mode == "edit":
            assert self._edit_id is not None
            result = self.controller.execute("mate_edit", self._edit_params(), report=False)
        elif self.mode == "new":
            if self._type is None or len(self._refs) != 2:
                self._say("請先選取兩個實體並選擇結合類型", error=True)
                return False
            result = self.controller.execute("mate_add", self._add_params(), report=False)
        else:
            return False
        if not result.ok:
            self._say(result.message, error=True)
            return False
        self._close(True)
        return True

    def cancel(self) -> None:
        self._close(False)

    def _close(self, accepted: bool) -> None:
        was_open = self.mode != "idle"
        self.mode = "idle"
        self._edit_id = None
        self.preview_changed.emit(None)
        if was_open:
            self.finished.emit(accepted)

    # -- selection -> references -----------------------------------------------------------------------

    def _shape_of(self, component_id: str):  # type: ignore[no-untyped-def]
        from shincad.assembly.library import library

        shape, _ = library.load(self.controller.assembly.component(component_id).part_path)
        return shape

    def _selection_changed(self) -> None:
        if self.mode == "new" and not self._busy:
            self._read_selection()

    def _read_selection(self) -> None:
        picks = [p for p in self.selection.items() if p.kind in _PICKABLE]
        if len(picks) > 2:
            self._busy = True
            try:
                self.selection.set(picks[:2])
            finally:
                self._busy = False
            picks = picks[:2]
        self._refs, self._entities = [], []
        names = {c.id: c.name for c in self.controller.assembly.components}
        self.picks.clear()
        for pick in picks:
            try:
                ref = self._ref_of(pick)
                entity = entity_from_ref(ref, self._shape_of(ref.component) if ref.component else None, self._datums_of(ref))
            except MateReferenceError as exc:
                self._say(str(exc), error=True)
                continue
            self._refs.append(ref)
            self._entities.append(entity)
            self.picks.addItem(describe_ref(ref, names.get(ref.component)))
        self._choose_default_type()
        self._update_options()
        self._preview()

    def _datums_of(self, ref: MateRef) -> tuple:
        if ref.kind not in ("ref_plane", "ref_axis") or ref.component is None:
            return ()
        return library.datums(self.controller.assembly.component(ref.component).part_path)

    def _ref_of(self, pick: Pick) -> MateRef:
        """The persistent mate reference of a pick (topology of a component, reference geometry, or a whole component)."""
        if pick.kind == "component":
            return MateRef("component", pick.key)
        if pick.kind in ("datum_plane", "origin", "ref_plane", "ref_axis"):
            component, name = split_key(pick)
            if pick.kind == "origin":
                return MateRef("origin", component)
            if pick.kind == "datum_plane":
                return MateRef("plane", component, name=name)
            datums = library.datums(self.controller.assembly.component(component or "").part_path)
            return make_ref(None, component, {"kind": pick.kind, "feature": name}, datums)
        return make_ref(self._shape_of(pick.key), pick.key, {"kind": pick.kind, "index": pick.index})

    def _choose_default_type(self) -> None:
        for button in self.type_buttons.values():
            button.setAutoExclusive(False)
        if len(self._refs) != 2:
            self._type = None
            for t, button in self.type_buttons.items():
                button.setEnabled(False)
                button.setChecked(False)
            return
        kinds = [e.kind if e is not None else None for e in self._entities]
        for t, button in self.type_buttons.items():
            button.setEnabled(mate_is_valid(t, kinds[0], kinds[1]) or (t == "lock"))
        if all(r.kind == "component" for r in self._refs):
            wanted = "lock"
        elif None in kinds:
            wanted = "lock"
        else:
            e1, e2 = self._entities
            assert e1 is not None and e2 is not None
            wanted = suggest_type(e1.kind, e2.kind, e1.radius is not None, e2.radius is not None)
        if self._type is None or not self.type_buttons[self._type].isEnabled():
            self._type = wanted
        for t, button in self.type_buttons.items():
            button.setChecked(t == self._type)
        self._seed_value()

    def _seed_value(self) -> None:
        """Start a distance / angle mate from the current measurement, like SolidWorks."""
        if self._type not in ("distance", "angle") or len(self._entities) != 2:
            return
        ea, eb = self._entities
        if ea is None or eb is None:
            return
        assembly = self.controller.assembly
        ids = [r.component for r in self._refs]
        pose = lambda cid: np.array(assembly.component(cid).transform) if cid else np.eye(4)  # noqa: E731
        constraint = Constraint("probe", self._type, 0, 1, ea, eb, value=0.0)
        try:
            r = residual(constraint, [pose(ids[0]), pose(ids[1])])
        except Exception:  # noqa: BLE001
            return
        self._busy = True
        try:
            if self._type == "distance":
                self.value_spin.setValue(round(float(r[-1]), 3))
            else:
                self.value_spin.setValue(round(abs(measure_angle(constraint, [pose(ids[0]), pose(ids[1])])), 3))
        finally:
            self._busy = False

    # -- options and preview ---------------------------------------------------------------------------

    def _type_clicked(self, mate_type: str) -> None:
        if self.mode == "edit":
            return
        self._type = mate_type
        for t, button in self.type_buttons.items():
            button.setChecked(t == mate_type)
        self._busy = True
        self.flip_check.setChecked(False)
        self._busy = False
        self._update_options()
        self._seed_value()
        self._update_options()
        self._preview()

    def _alignment_clicked(self, aligned: bool) -> None:
        self._user_alignment = aligned
        self._preview()

    def _options_changed(self, *_args: object) -> None:
        if not self._busy:
            self._preview()

    def _update_options(self) -> None:
        mate_type = self._type
        has_value = mate_type in ("distance", "angle")
        self.value_row.setVisible(has_value)
        self.flip_check.setVisible(mate_type in ("distance", "angle", "tangent"))
        self.flip_check.setText(
            {"angle": "反向尺寸", "tangent": "內切（曲面對曲面）"}.get(mate_type or "", "反轉尺寸方向")
        )
        limit = 180.0 if mate_type == "angle" else 100000.0
        self.value_spin.setRange(-limit, limit)
        self.align_row.setVisible(mate_type not in (None, "lock"))
        if mate_type == "angle":
            self.value_label.setText("角度（度）")
        elif mate_type == "distance":
            self.value_label.setText("距離（mm）")
        self.ok_button.setEnabled(self.mode == "edit" or (self._type is not None and len(self._refs) == 2))

    def _candidate(self) -> Mate | None:
        if self._type is None or len(self._refs) != 2:
            return None
        refs = self._refs
        if self._type == "lock":
            refs = [MateRef("component", r.component) for r in refs]
        return Mate(
            id="__preview__",
            type=self._type,
            name="預覽",
            refs=refs,
            aligned=True if self._user_alignment is None else self._user_alignment,
            value=self.value_spin.value(),
            flip=self.flip_check.isChecked(),
        )

    def _alignment_text(self) -> str:
        if self._user_alignment is None:
            return "auto"
        return "aligned" if self._user_alignment else "anti_aligned"

    def _preview(self) -> None:
        self._trial_ok = False
        if self.mode == "edit":
            assert self._edit_id is not None
            assembly = self.controller.assembly
            mate = assembly.mate(self._edit_id)
            mate.value, mate.flip = self.value_spin.value(), self.flip_check.isChecked()
            mate.aligned = self.aligned_radio.isChecked()
            assembly.mates = [m for m in assembly.mates if m.id != mate.id]
            trial = try_mate(assembly, mate, "aligned" if mate.aligned else "anti_aligned")
        else:
            candidate = self._candidate()
            if candidate is None:
                self._say("")
                self.preview_changed.emit(None)
                return
            trial = try_mate(self.controller.assembly, candidate, self._alignment_text())
            if trial.ok:
                self._busy = True
                (self.aligned_radio if trial.aligned else self.anti_radio).setChecked(True)
                self._busy = False
        self._trial_ok = trial.ok
        if trial.ok:
            self._say(f"預覽：剩餘自由度 {trial.dof}")
            self.preview_changed.emit(trial.poses)
        else:
            self._say(trial.message, error=True)
            self.preview_changed.emit(None)

    def _say(self, text: str, *, error: bool = False) -> None:
        self.message.setStyleSheet("color: #c0392b;" if error else "color: #55606e;")
        self.message.setText(text)

    def _add_params(self) -> dict:
        refs = []
        for ref in self._refs:
            if self._type == "lock" or ref.kind == "component":
                refs.append({"kind": "component", "component": ref.component})
            elif ref.kind in ("plane", "origin", "ref_plane", "ref_axis"):
                spec = {"kind": ref.kind, "component": ref.component}
                if ref.feature:
                    spec["feature"] = ref.feature
                elif ref.kind == "plane":
                    spec["name"] = ref.name
                refs.append({k: v for k, v in spec.items() if v not in (None, "")})
            else:
                refs.append({"kind": ref.kind, "component": ref.component, "selector": ref.selector})
        return {
            "type": self._type,
            "refs": refs,
            "alignment": self._alignment_text(),
            "value": self.value_spin.value(),
            "flip": self.flip_check.isChecked(),
        }

    def _edit_params(self) -> dict:
        params: dict = {"mate_id": self._edit_id}
        mate = self.controller.assembly.mate(self._edit_id or "")
        if mate.type in ("distance", "angle"):
            params["value"] = self.value_spin.value()
        if mate.type in ("distance", "angle", "tangent"):
            params["flip"] = self.flip_check.isChecked()
        if mate.type not in ("lock",):
            params["alignment"] = "aligned" if self.aligned_radio.isChecked() else "anti_aligned"
        return params

    @property
    def selected_type(self) -> str | None:
        return self._type
