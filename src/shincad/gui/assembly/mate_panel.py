"""PropertyManager of 結合: pick two entities, choose the mate type, preview, ✓."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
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

from shincad.assembly import nested
from shincad.assembly.couplings import default_ratio
from shincad.assembly.entities import MateReferenceError, describe_ref, entity_from_ref, make_ref
from shincad.assembly.model import LIMIT_TYPES, MATE_LABELS, MATE_TYPES, Mate, MateRef, ref_count_range
from shincad.assembly.problem import try_mate
from shincad.assembly.library import library
from shincad.assembly.solver import Constraint, Entity, mate_is_valid, measure_angle, residual
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.assembly.datums import split_key
from shincad.gui.assembly.tree import MATE_ICONS
from shincad.gui.icons import icon
from shincad.gui.selection import Pick, SelectionModel
from shincad.gui.unit_spin import UnitLabel, UnitSpinBox
from shincad.gui.units_ui import units_of_controller

DEFAULT_DISTANCE = 10.0
DEFAULT_ANGLE = 90.0
#: Mates whose value is a ratio / distance per turn / pitch rather than a distance or an angle.
COUPLING_TYPES = ("gear", "rack_pinion", "screw")
#: Types that need no alignment choice.
_NO_ALIGNMENT = ("lock", "width", "path", "gear", "rack_pinion", "screw")
_MAX_PICKS = 12
_VALUE_LABELS = {
    "distance": "距離（mm）",
    "angle": "角度（度）",
    "gear": "比率（第二個轉幾圈／第一個轉一圈）",
    "rack_pinion": "每轉一圈移動（mm）",
    "screw": "螺距（mm／圈）",
}
_FLIP_LABELS = {
    "angle": "反向尺寸",
    "tangent": "內切（曲面對曲面）",
    "gear": "同向轉動（內齒輪）",
    "rack_pinion": "反向",
    "screw": "左旋",
}
_PICKABLE = ("face", "edge", "vertex", "component", "datum_plane", "origin", "ref_plane", "ref_axis", "curve")
_PROMPT = (
    "依序在圖形區或特徵樹點選兩個要結合的面、邊、頂點、基準面、原點或參考幾何（不必按 Ctrl，也可以先選好再按「結合」）。"
    "再點一下已選的實體可取消；在下方清單點選一項後按 Delete 也可移除。"
    "寬度：4 個平面（寬度的 2 面＋凸耳的 2 面）；對稱：2 個實體＋對稱平面；路徑：1 個點＋路徑的邊（或特徵樹裡的一條組合件曲線）。"
)
_ASK_FIRST = "請選取第一個要結合的實體（面、邊、頂點、基準面或原點）。"
_ASK_SECOND = "已選第一個實體，請再選第二個（不必按 Ctrl）。"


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
    #: The angle mate's reference direction as (point, direction) in the world, or ``None`` (the small arrow).
    reference_changed = Signal(object)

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
        #: The pick behind each row of the 「要結合的實體」 box (so Delete can drop exactly that one).
        self._box_picks: list[Pick] = []
        self._type: str | None = None
        #: The type was clicked by the user (a new pick then keeps it); otherwise a new pick suggests one again.
        self._type_user = False
        self._trial_ok = False
        #: 反向 of the angle mate's reference direction, relative to what the mate has (or would get) by itself.
        self._ref_reversed = False
        self._edit_ref_dir: list[float] | None = None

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
        self.picks.setFixedHeight(92)
        self.picks.setToolTip("選取一項後按 Delete 可從結合移除該實體")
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
        self.value_label = UnitLabel("距離", self._units)
        self.value_spin = UnitSpinBox("length", self._units)  # shows the document's units, value() stays mm / degrees
        self.value_spin.setRange(-100000.0, 100000.0)
        self.value_spin.setDecimals(3)
        self.value_spin.setSingleStep(1.0)
        value_layout.addWidget(self.value_label)
        value_layout.addWidget(self.value_spin, 1)
        layout.addWidget(self.value_row)
        self.limit_check = QCheckBox("範圍限制（最小～最大）")
        layout.addWidget(self.limit_check)
        self.limit_row = QWidget()
        limit_layout = QHBoxLayout(self.limit_row)
        limit_layout.setContentsMargins(0, 0, 0, 0)
        self.limit_min_spin = UnitSpinBox("length", self._units)
        self.limit_max_spin = UnitSpinBox("length", self._units)
        for label, spin in (("最小", self.limit_min_spin), ("最大", self.limit_max_spin)):
            spin.setRange(-100000.0, 100000.0)
            spin.setDecimals(3)
            limit_layout.addWidget(QLabel(label))
            limit_layout.addWidget(spin, 1)
        layout.addWidget(self.limit_row)
        self.flip_check = QCheckBox("反轉尺寸方向")
        layout.addWidget(self.flip_check)
        self.ref_row = QWidget()
        ref_layout = QHBoxLayout(self.ref_row)
        ref_layout.setContentsMargins(0, 0, 0, 0)
        ref_layout.addWidget(QLabel("角度參考方向（圖形區的小箭頭）"), 1)
        self.reverse_button = QPushButton("反向")
        self.reverse_button.setCheckable(True)
        self.reverse_button.setToolTip("把角度的參考旋轉方向反向：同一個角度值會轉到另一側")
        ref_layout.addWidget(self.reverse_button)
        layout.addWidget(self.ref_row)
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
        self.limit_check.toggled.connect(self._limit_toggled)
        self.limit_min_spin.valueChanged.connect(self._options_changed)
        self.limit_max_spin.valueChanged.connect(self._options_changed)
        self.flip_check.toggled.connect(self._options_changed)
        self.reverse_button.clicked.connect(self._reverse_clicked)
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
        self._type_user = False
        self._ref_reversed = False
        self._edit_ref_dir = None
        self.reverse_button.setChecked(False)
        self.title.setText("結合")
        self.prompt.setText(_PROMPT)
        for button in self.type_buttons.values():
            button.setAutoExclusive(False)
            button.setChecked(False)
        self._read_selection(replace=False)

    def open_edit(self, mate_id: str) -> None:
        """Change the value, flip or alignment of an existing mate."""
        assembly = self.controller.assembly
        mate = assembly.mate(mate_id)
        self.mode = "edit"
        self._edit_id = mate_id
        self._ref_reversed = False
        self._edit_ref_dir = None if mate.ref_dir is None else [float(v) for v in mate.ref_dir]
        self.reverse_button.setChecked(False)
        self._type = mate.type
        self._user_alignment = mate.aligned
        self.title.setText(f"編輯結合：{mate.name}")
        self.prompt.setText("可以修改距離／角度、反轉方向與對齊方式。")
        self._refs = list(mate.refs)
        self._entities = []
        self.picks.clear()
        for ref in mate.refs:
            self.picks.addItem(describe_ref(ref, self._name_of(ref.component)))
        self._busy = True
        for t, button in self.type_buttons.items():
            button.setChecked(t == mate.type)
            button.setEnabled(False)
        self._update_options()  # sets the value range for this mate type first
        self.value_spin.setValue(mate.value)
        self.limit_check.setChecked(mate.limited)
        self.limit_min_spin.setValue(mate.limit_min if mate.limit_min is not None else mate.value)
        self.limit_max_spin.setValue(mate.limit_max if mate.limit_max is not None else mate.value)
        self.flip_check.setChecked(mate.flip)
        (self.aligned_radio if mate.aligned else self.anti_radio).setChecked(True)
        self._busy = False
        self._update_options()
        self._preview()

    def accept(self) -> bool:
        """✓: make (or change) the mate. Returns True when it worked; errors stay in the panel."""
        if self.mode == "edit":
            assert self._edit_id is not None
            if self._edit_ref_dir is not None:  # the preview wrote the reversed direction; the command does the reversing
                self.controller.assembly.mate(self._edit_id).ref_dir = list(self._edit_ref_dir)
            result = self.controller.execute("mate_edit", self._edit_params(), report=False)
        elif self.mode == "new":
            if self._type is None or not self._count_ok(self._type):
                self._say("請先選取要結合的實體並選擇結合類型", error=True)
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
        if not accepted and self.mode == "edit" and self._edit_ref_dir is not None and self._edit_id is not None:
            self.controller.assembly.mate(self._edit_id).ref_dir = list(self._edit_ref_dir)
        self.mode = "idle"
        self._edit_id = None
        self.preview_changed.emit(None)
        self.reference_changed.emit(None)
        if was_open:
            self.finished.emit(accepted)

    # -- selection -> references -----------------------------------------------------------------------

    def _record_of(self, component_id: str):  # type: ignore[no-untyped-def]
        """The component (or the part inside a subassembly, ``comp3/comp1``) a reference names."""
        return nested.component_record(self.controller.assembly, component_id)

    def _name_of(self, component_id: str | None) -> str | None:
        if not component_id:
            return None
        try:
            record = self._record_of(component_id)
        except KeyError:
            return None
        return record.name if not nested.is_nested(component_id) else f"{self._record_of(nested.top_id(component_id)).name}/{record.name}"

    def _shape_of(self, component_id: str):  # type: ignore[no-untyped-def]
        record = self._record_of(component_id)
        shape, _ = library.load(record.part_path, record.config)
        return shape

    def _selection_changed(self) -> None:
        if self.mode == "new" and not self._busy:
            self._read_selection(replace=True)

    def _read_selection(self, replace: bool = True) -> None:
        """Rebuild the box from the selection. With ``replace`` a pick that no mate can use together with the ones
        before it takes the place of the previous one (SolidWorks lets the newest pick win) instead of leaving a
        box nothing can be made from."""
        picks = [p for p in self.selection.items() if p.kind in _PICKABLE]
        if len(picks) > _MAX_PICKS:
            self._set_selection(picks[:_MAX_PICKS])
            picks = picks[:_MAX_PICKS]
        built = self._build(picks)
        notice = ""
        if len(built) >= 3 and not any(self._type_allowed(t) for t in MATE_TYPES):
            if replace:
                dropped = built[-2]
                picks = [p for p in picks if p != dropped[0]]
                self._set_selection(picks)
                built = self._build(picks)
                notice = "這幾個實體無法一起結合：已用新選的取代前一個。"
            else:
                notice = "選取的實體無法一起結合（一般結合只要兩個）：點選一項按 Delete 移除多餘的。"
        self._choose_default_type()
        self._update_options()
        self._preview()
        if not self._refs:
            self._say(_ASK_FIRST)
        elif len(self._refs) == 1:
            self._say(_ASK_SECOND)
        if notice:
            current = self.message.text()
            self._say(notice + (f"\n{current}" if current else ""), error=not replace)

    def _set_selection(self, picks: list[Pick]) -> None:
        self._busy = True
        try:
            self.selection.set(picks)
        finally:
            self._busy = False

    def _build(self, picks: list[Pick]) -> list[tuple[Pick, MateRef]]:
        """Refs and entities of ``picks`` (the ones that cannot be mated are named in the message and left out)."""
        self._refs, self._entities, self._box_picks = [], [], []
        self.picks.clear()
        for pick in picks:
            try:
                ref = self._ref_of(pick)
                entity = self._entity_of(ref)
            except MateReferenceError as exc:
                self._say(str(exc), error=True)
                continue
            self._refs.append(ref)
            self._entities.append(entity)
            self._box_picks.append(pick)
            self.picks.addItem(describe_ref(ref, self._name_of(ref.component)))
        return list(zip(self._box_picks, self._refs))

    def remove_entry(self, row: int | None = None) -> bool:
        """Drop one entity of the box from the selection (the current row when ``row`` is None)."""
        row = self.picks.currentRow() if row is None else row
        if self.mode != "new" or not 0 <= row < len(self._box_picks):
            return False
        gone = self._box_picks[row]
        self.selection.set([p for p in self.selection.items() if p != gone])
        return True

    def keyPressEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.mode == "new" and self.picks.currentRow() >= 0:
            self.remove_entry()
            event.accept()
            return
        super().keyPressEvent(event)

    def _entity_of(self, ref: MateRef) -> Entity | None:
        if ref.kind == "curve":  # one of the assembly's own 3D curves (only the 路徑 mate takes it)
            try:
                world = np.array(self.controller.assembly.curve(ref.name).polyline(), dtype=float)
            except KeyError as exc:
                raise MateReferenceError(str(exc)) from None
            return Entity("curve", world[0], path=world)
        return entity_from_ref(ref, self._shape_of(ref.component) if ref.component else None, self._datums_of(ref))

    def _datums_of(self, ref: MateRef) -> tuple:
        if ref.kind not in ("ref_plane", "ref_axis") or ref.component is None:
            return ()
        record = self._record_of(ref.component)
        return library.datums(record.part_path, record.config)

    def _ref_of(self, pick: Pick) -> MateRef:
        """The persistent mate reference of a pick (topology of a component, reference geometry, or a whole component)."""
        if pick.kind == "component":
            return MateRef("component", pick.key)
        if pick.kind == "curve":
            return MateRef("curve", None, name=pick.key)
        if pick.kind in ("datum_plane", "origin", "ref_plane", "ref_axis"):
            component, name = split_key(pick)
            if pick.kind == "origin":
                return MateRef("origin", component)
            if pick.kind == "datum_plane":
                return MateRef("plane", component, name=name)
            record = self._record_of(component or "")
            datums = library.datums(record.part_path, record.config)
            return make_ref(None, component, {"kind": pick.kind, "feature": name}, datums)
        # a face of a rigid subassembly's compound becomes a reference to the part it belongs to
        component, index = nested.locate(self.controller.assembly, pick.key, pick.kind, pick.index)
        return make_ref(self._shape_of(component), component, {"kind": pick.kind, "index": index})

    def _count_ok(self, mate_type: str) -> bool:
        low, high = ref_count_range(mate_type)
        return low <= len(self._refs) <= high

    def _type_allowed(self, mate_type: str) -> bool:
        """Can ``mate_type`` join the picks made so far (count and kinds of geometry)?"""
        if not self._count_ok(mate_type) or len(self._entities) != len(self._refs):
            return False
        entities, refs = self._entities, self._refs
        if mate_type == "lock":
            return len(refs) == 2
        if mate_type == "width":
            return all(e is not None and e.kind == "plane" for e in entities)
        if mate_type == "symmetric":
            first, second, plane = entities
            return (
                first is not None and second is not None and plane is not None and plane.kind == "plane"
                and first.kind == second.kind and first.kind in ("plane", "line", "point")
            )
        if mate_type == "path":
            owners = {r.component for r in refs[1:]}
            first = entities[0]
            if first is None or first.kind != "point":
                return False
            if len(refs) == 2 and refs[1].kind == "curve":
                return True
            return all(r.kind == "edge" for r in refs[1:]) and len(owners) == 1 and None not in owners
        first, second = entities[0], entities[1]
        if first is None or second is None:
            return False
        return mate_is_valid(mate_type, first.kind, second.kind)

    def _choose_default_type(self) -> None:
        for button in self.type_buttons.values():
            button.setAutoExclusive(False)
        count = len(self._refs)
        if count < 2 or len(self._entities) != count:
            self._type = None
            self._type_user = False
            for t, button in self.type_buttons.items():
                button.setEnabled(False)
                button.setChecked(False)
            return
        for t, button in self.type_buttons.items():
            button.setEnabled(self._type_allowed(t))
        if count == 2:
            kinds = [e.kind if e is not None else None for e in self._entities]
            if all(r.kind == "component" for r in self._refs) or None in kinds:
                wanted = "lock"
            elif self._refs[1].kind == "curve" and self._type_allowed("path"):
                wanted = "path"
            else:
                e1, e2 = self._entities
                assert e1 is not None and e2 is not None
                wanted = suggest_type(e1.kind, e2.kind, e1.radius is not None, e2.radius is not None)
                if not self._type_allowed(wanted):
                    wanted = next((t for t in MATE_TYPES if self._type_allowed(t)), wanted)
        else:
            wanted = next((t for t in ("width", "symmetric", "path") if self._type_allowed(t)), "")
        if self._type is None or not self._type_user or not self.type_buttons[self._type].isEnabled():
            self._type = wanted or None
        for t, button in self.type_buttons.items():
            button.setChecked(t == self._type)
        self._seed_value()

    def _seed_value(self) -> None:
        """Start a distance / angle mate from the current measurement, like SolidWorks; a gear / rack from the radii."""
        if self._type in COUPLING_TYPES and len(self._entities) == 2:
            self._seed_coupling_value()
            return
        if self._type not in ("distance", "angle") or len(self._entities) != 2:
            return
        ea, eb = self._entities
        if ea is None or eb is None:
            return
        assembly = self.controller.assembly
        ids = [r.component for r in self._refs]
        pose = lambda cid: nested.world_pose(assembly, cid) if cid else np.eye(4)  # noqa: E731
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

    def _seed_coupling_value(self) -> None:
        ea, eb = self._entities
        value = 0.0
        if ea is not None and eb is not None:
            if self._type == "gear":
                value = default_ratio(ea, eb) or 1.0
            elif self._type == "rack_pinion" and ea.radius:
                value = round(2.0 * math.pi * ea.radius, 3)
        self._busy = True
        try:
            self.value_spin.setValue(value)
        finally:
            self._busy = False

    # -- options and preview ---------------------------------------------------------------------------

    def _limit_toggled(self, _on: bool) -> None:
        self._update_options()
        self._options_changed()

    def _type_clicked(self, mate_type: str) -> None:
        if self.mode == "edit":
            return
        self._type = mate_type
        self._type_user = True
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

    def _units(self):  # type: ignore[no-untyped-def]
        return units_of_controller(self.controller)

    def _update_options(self) -> None:
        mate_type = self._type
        coupling = mate_type in COUPLING_TYPES
        has_value = mate_type in ("distance", "angle") or coupling
        self.value_row.setVisible(has_value)
        limited = mate_type in LIMIT_TYPES
        self.limit_check.setVisible(limited)
        self.limit_row.setVisible(limited and self.limit_check.isChecked())
        self.flip_check.setVisible(mate_type in ("distance", "angle", "tangent", *COUPLING_TYPES))
        self.flip_check.setText(_FLIP_LABELS.get(mate_type or "", "反轉尺寸方向"))
        self.ref_row.setVisible(mate_type == "angle")
        limit = 180.0 if mate_type == "angle" else 100000.0
        self.value_spin.setRange(-limit, limit)
        self.limit_min_spin.setRange(-limit, limit)
        self.limit_max_spin.setRange(-limit, limit)
        self.align_row.setVisible(mate_type not in (None, *_NO_ALIGNMENT))
        kind = "angle" if mate_type == "angle" else None if mate_type == "gear" else "length"
        for spin in (self.value_spin, self.limit_min_spin, self.limit_max_spin):
            spin.set_kind(kind)
        if mate_type in _VALUE_LABELS:
            self.value_label.set_template(_VALUE_LABELS[mate_type])
        self.ok_button.setEnabled(self.mode == "edit" or (self._type is not None and self._count_ok(self._type)))

    def _candidate(self) -> Mate | None:
        if self._type is None or not self._count_ok(self._type):
            return None
        refs = self._refs
        if self._type == "lock":
            refs = [MateRef("component", r.component) for r in refs]
        limited = self._type in LIMIT_TYPES and self.limit_check.isChecked()
        return Mate(
            id="__preview__",
            type=self._type,
            name="預覽",
            refs=refs,
            aligned=True if self._user_alignment is None else self._user_alignment,
            value=self.value_spin.value(),
            flip=self.flip_check.isChecked(),
            limit_min=self.limit_min_spin.value() if limited else None,
            limit_max=self.limit_max_spin.value() if limited else None,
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
            if mate.type in LIMIT_TYPES:
                limited = self.limit_check.isChecked()
                mate.limit_min = self.limit_min_spin.value() if limited else None
                mate.limit_max = self.limit_max_spin.value() if limited else None
            if mate.type in COUPLING_TYPES:
                mate.data = None
            if mate.type == "angle" and self._edit_ref_dir is not None:
                sign = -1.0 if self._ref_reversed else 1.0
                mate.ref_dir = [sign * v for v in self._edit_ref_dir]
            assembly.mates = [m for m in assembly.mates if m.id != mate.id]
            trial = try_mate(assembly, mate, "aligned" if mate.aligned else "anti_aligned")
        else:
            candidate = self._candidate()
            if candidate is None:
                self._say("")
                self.preview_changed.emit(None)
                return
            trial = try_mate(self.controller.assembly, candidate, self._alignment_text())
            if trial.ok and self._ref_reversed and trial.ref_dir is not None:
                candidate.ref_dir = [-float(v) for v in trial.ref_dir]
                candidate.aligned = trial.aligned
                trial = try_mate(self.controller.assembly, candidate, "aligned" if trial.aligned else "anti_aligned")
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
        self._show_reference(trial if trial.ok else None)

    def _reverse_clicked(self, checked: bool) -> None:
        self._ref_reversed = checked
        self._preview()

    def _pose_in(self, component_id: str | None, poses: dict) -> np.ndarray:
        if not component_id:
            return np.eye(4)
        if component_id in poses:
            return poses[component_id]
        alias = nested.alias_matrices(self.controller.assembly).get(component_id)
        if alias is not None and alias[0] in poses:
            return poses[alias[0]] @ alias[1]
        pose = nested.world_pose(self.controller.assembly, component_id)
        return np.eye(4) if pose is None else pose

    def _show_reference(self, trial) -> None:  # type: ignore[no-untyped-def]
        """Tell the window where the angle mate's reference direction points (the small arrow)."""
        entities = self._entities
        if self.mode == "edit" and self._edit_id is not None and not entities:
            try:
                entities = [self._entity_of(r) for r in self._refs]
            except (MateReferenceError, KeyError):
                entities = []
        if trial is None or self._type != "angle" or not entities or entities[0] is None:
            self.reference_changed.emit(None)
            return
        direction = trial.ref_dir
        if direction is None and self.mode == "edit" and self._edit_id is not None:
            saved = self.controller.assembly.mate(self._edit_id).ref_dir
            direction = None if saved is None else list(saved)
        if direction is None:
            self.reference_changed.emit(None)
            return
        entity = entities[0]
        first = self._refs[0].component if self._refs else None
        pose = self._pose_in(first, trial.poses)
        origin = pose[:3, :3] @ np.asarray(entity.point, dtype=float) + pose[:3, 3]
        self.reference_changed.emit((origin, pose[:3, :3] @ np.asarray(direction, dtype=float)))

    def _say(self, text: str, *, error: bool = False) -> None:
        self.message.setStyleSheet("color: #c0392b;" if error else "color: #55606e;")
        self.message.setText(text)

    def _add_params(self) -> dict:
        refs = []
        for ref in self._refs:
            if self._type == "lock" or ref.kind == "component":
                refs.append({"kind": "component", "component": ref.component})
            elif ref.kind == "curve":
                refs.append({"kind": "curve", "name": ref.name})
            elif ref.kind in ("plane", "origin", "ref_plane", "ref_axis"):
                spec = {"kind": ref.kind, "component": ref.component}
                if ref.feature:
                    spec["feature"] = ref.feature
                elif ref.kind == "plane":
                    spec["name"] = ref.name
                refs.append({k: v for k, v in spec.items() if v not in (None, "")})
            else:
                refs.append({"kind": ref.kind, "component": ref.component, "selector": ref.selector})
        params = {
            "type": self._type,
            "refs": refs,
            "alignment": self._alignment_text(),
            "value": self.value_spin.value(),
            "flip": self.flip_check.isChecked(),
        }
        if self._type in LIMIT_TYPES and self.limit_check.isChecked():
            params["min"], params["max"] = self.limit_min_spin.value(), self.limit_max_spin.value()
        if self._type == "angle" and self._ref_reversed:
            params["reverse_ref"] = True
        return params

    def _edit_params(self) -> dict:
        params: dict = {"mate_id": self._edit_id}
        mate = self.controller.assembly.mate(self._edit_id or "")
        if mate.type in ("distance", "angle", *COUPLING_TYPES):
            params["value"] = self.value_spin.value()
        if mate.type in ("distance", "angle", "tangent", *COUPLING_TYPES):
            params["flip"] = self.flip_check.isChecked()
        if mate.type in LIMIT_TYPES:
            if self.limit_check.isChecked():
                params["min"], params["max"] = self.limit_min_spin.value(), self.limit_max_spin.value()
            else:
                params["clear_limits"] = True
        if mate.type not in _NO_ALIGNMENT:
            params["alignment"] = "aligned" if self.aligned_radio.isChecked() else "anti_aligned"
        if mate.type == "angle" and self._ref_reversed:
            params["reverse_ref"] = True
        return params

    @property
    def selected_type(self) -> str | None:
        return self._type
