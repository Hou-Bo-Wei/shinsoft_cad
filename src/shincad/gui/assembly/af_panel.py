"""PropertyManager forms of Wave AF: 組合件除料／孔 and 零組件複製排列 (線性、環狀、特徵驅動、鏡射).

One form class with a mode: what is picked in the view (a flat face or an assembly datum plane for a cut or a hole,
the seed component and a direction edge / axis face / hole for a pattern, the components and the mirror plane for a
mirror) is read from the selection; the numbers are typed. Nothing is stored until ✓ (``accept``) runs the command.
While a cut or hole form is open the tool solid is drawn as a preview (``preview_changed``).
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
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly import asm_features, nested
from shincad.assembly.library import library
from shincad.assembly.model import AsmFeature
from shincad.assembly.problem import component_shapes
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.icons import icon
from shincad.gui.selection import Pick, SelectionModel
from shincad.gui.unit_spin import UnitLabel, UnitSpinBox
from shincad.gui.units_ui import units_of_controller

__all__ = ["AfPanel", "MODE_TITLES"]

MODE_TITLES = {
    "cut": "組合件除料",
    "hole": "組合件孔",
    "linear": "線性零組件排列",
    "circular": "環狀零組件排列",
    "feature": "特徵驅動零組件排列",
    "mirror": "鏡射零組件",
}
_PROMPTS = {
    "cut": "選取輪廓所在的平面（零組件的平面，或組合件的基準面），設定輪廓、深度與位置；穿過的零組件會列在下面。",
    "hole": "在零組件的平面上按一下孔的位置（會用按下的點當孔中心），輸入孔徑與深度。",
    "linear": "先選種子零組件，再選方向用的直線邊（或用下方的 X／Y／Z 軸），輸入間距與數量。",
    "circular": "先選種子零組件，再選旋轉軸用的圓柱面（或用下方的 X／Y／Z 軸），輸入數量與角度。",
    "feature": "先選種子零組件（例如螺釘），再選它所在的孔（圓柱面）；零件上相同的孔都會得到一個複製品。",
    "mirror": "選要鏡射的零組件，最後選鏡射面（組合件的基準面或零件的平面），或用下方的基準面。",
}
_AXES = (("X 軸", (1.0, 0.0, 0.0)), ("Y 軸", (0.0, 1.0, 0.0)), ("Z 軸", (0.0, 0.0, 1.0)))
_DATUM_PLANES = (("上視基準面", "top"), ("前視基準面", "front"), ("右視基準面", "right"))


class AfPanel(QWidget):
    """The Wave AF form (idle until one of the ``open_*`` methods runs)."""

    #: The form closed: True when it was confirmed.
    finished = Signal(bool)
    #: The tool solid (world coordinates) to draw while a cut or hole form is open; ``None`` for nothing.
    preview_changed = Signal(object)

    def __init__(self, controller: AssemblyController, selection: SelectionModel, hit_point=None, parent: QWidget | None = None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(parent)
        self.controller = controller
        self.selection = selection
        #: ``() -> (component id, world point) | None``: where the last click hit a face.
        self.hit_point = hit_point or (lambda: None)
        self.mode = "idle"
        self._edit_id: str | None = None
        self._busy = False
        self._plane: dict | None = None
        self._seed_ids: list[str] = []
        self._hole: dict | None = None
        self._edge_dir: np.ndarray | None = None
        self._detected: list[str] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        header = QHBoxLayout()
        self.title = QLabel("")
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
        self.cancel_button.setToolTip("取消")
        header.addWidget(self.ok_button)
        header.addWidget(self.cancel_button)
        layout.addLayout(header)
        self.prompt = QLabel("")
        self.prompt.setWordWrap(True)
        self.prompt.setStyleSheet("color: #55606e;")
        layout.addWidget(self.prompt)
        layout.addWidget(self._rule("已選取"))
        self.picks_label = QLabel("（尚未選取）")
        self.picks_label.setWordWrap(True)
        layout.addWidget(self.picks_label)

        # -- cut / hole
        self.box_feature = QWidget()
        form = QVBoxLayout(self.box_feature)
        form.setContentsMargins(0, 0, 0, 0)
        form.addWidget(self._rule("輪廓"))
        self.profile_combo = QComboBox()
        self.profile_combo.addItems(["圓形", "矩形"])
        self.diameter_spin = self._spin(10.0, "孔徑／直徑（mm）")
        self.width_spin = self._spin(10.0, "寬度（mm）")
        self.height_spin = self._spin(10.0, "高度（mm）")
        self.angle_spin = self._spin(0.0, "旋轉角度（度）", low=-360.0, high=360.0)
        self.row_profile = self._row("輪廓形狀", self.profile_combo)
        self.row_diameter = self._row("直徑 (mm)", self.diameter_spin)
        self.row_width = self._row("寬度 (mm)", self.width_spin)
        self.row_height = self._row("高度 (mm)", self.height_spin)
        self.row_angle = self._row("旋轉 (度)", self.angle_spin)
        for row in (self.row_profile, self.row_diameter, self.row_width, self.row_height, self.row_angle):
            form.addWidget(row)
        form.addWidget(self._rule("深度與位置"))
        self.depth_spin = self._spin(10.0, "切除深度（mm）")
        self.through_check = QCheckBox("貫穿全部")
        self.reverse_check = QCheckBox("反向")
        self.both_check = QCheckBox("兩側對稱")
        self.offset_spin = self._spin(0.0, "基準面的偏移（mm）", low=-100000.0, high=100000.0)
        self.row_depth = self._row("深度 (mm)", self.depth_spin)
        self.row_offset = self._row("基準面偏移", self.offset_spin)
        for widget in (self.row_depth, self.through_check, self.reverse_check, self.both_check, self.row_offset):
            form.addWidget(widget)
        self.center_spins = [self._spin(0.0, f"中心 {axis}（mm，組合件座標）", low=-100000.0, high=100000.0) for axis in "XYZ"]
        self.row_center = QWidget()
        center_row = QHBoxLayout(self.row_center)
        center_row.setContentsMargins(0, 0, 0, 0)
        center_row.addWidget(QLabel("中心 XYZ"))
        for spin in self.center_spins:
            center_row.addWidget(spin, 1)
        form.addWidget(self.row_center)
        self.propagate_check = QCheckBox("傳播到零件（會修改零件檔）")
        form.addWidget(self.propagate_check)
        form.addWidget(self._rule("受影響的零組件"))
        self.component_list = QListWidget()
        self.component_list.setFixedHeight(84)
        form.addWidget(self.component_list)
        self.detect_button = QPushButton("重新偵測穿過的零組件")
        form.addWidget(self.detect_button)
        layout.addWidget(self.box_feature)

        # -- patterns
        self.box_pattern = QWidget()
        pattern = QVBoxLayout(self.box_pattern)
        pattern.setContentsMargins(0, 0, 0, 0)
        pattern.addWidget(self._rule("排列"))
        self.axis_combo = QComboBox()
        self.axis_combo.addItems([name for name, _ in _AXES] + ["選取的邊／圓柱面"])
        self.axis_combo.setCurrentIndex(0)
        self.row_axis = self._row("方向／旋轉軸", self.axis_combo)
        self.spacing_spin = self._spin(30.0, "間距（mm）", low=-100000.0, high=100000.0)
        self.row_spacing = self._row("間距 (mm)", self.spacing_spin)
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 500)
        self.count_spin.setValue(3)
        self.count_spin.setToolTip("總數（含種子）")
        self.row_count = self._row("數量（含種子）", self.count_spin)
        self.second_check = QCheckBox("第二方向")
        self.axis2_combo = QComboBox()
        self.axis2_combo.addItems([name for name, _ in _AXES])
        self.axis2_combo.setCurrentIndex(1)
        self.spacing2_spin = self._spin(30.0, "第二方向間距（mm）", low=-100000.0, high=100000.0)
        self.count2_spin = QSpinBox()
        self.count2_spin.setRange(1, 500)
        self.count2_spin.setValue(2)
        self.row_second = QWidget()
        second = QHBoxLayout(self.row_second)
        second.setContentsMargins(0, 0, 0, 0)
        for widget in (self.axis2_combo, self.spacing2_spin, self.count2_spin):
            second.addWidget(widget, 1)
        self.angle_total_spin = self._spin(360.0, "總角度（度）", low=1.0, high=360.0)
        self.row_total_angle = self._row("總角度 (度)", self.angle_total_spin)
        self.equal_check = QCheckBox("平均分布")
        self.equal_check.setChecked(True)
        self.plane_combo = QComboBox()
        self.plane_combo.addItems([name for name, _ in _DATUM_PLANES] + ["選取的平面"])
        self.plane_combo.setCurrentIndex(2)
        self.row_plane = self._row("鏡射面", self.plane_combo)
        for widget in (
            self.row_axis, self.row_spacing, self.row_count, self.second_check, self.row_second, self.row_total_angle,
            self.equal_check, self.row_plane,
        ):
            pattern.addWidget(widget)
        layout.addWidget(self.box_pattern)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        layout.addStretch(1)

        selection.changed.connect(self._selection_changed)
        self.ok_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.cancel)
        self.detect_button.clicked.connect(lambda: self._refresh(detect=True))
        for spin in (
            self.diameter_spin, self.width_spin, self.height_spin, self.angle_spin, self.depth_spin, self.offset_spin,
            *self.center_spins,
        ):
            spin.valueChanged.connect(lambda *_: self._refresh(detect=True))
        for check in (self.through_check, self.reverse_check, self.both_check):
            check.toggled.connect(lambda *_: self._refresh(detect=True))
        self.profile_combo.currentIndexChanged.connect(lambda *_: self._refresh(detect=True))
        self.axis_combo.currentIndexChanged.connect(lambda *_: self._refresh_picks())
        self.plane_combo.currentIndexChanged.connect(lambda *_: self._refresh_picks())
        self.second_check.toggled.connect(lambda *_: self._layout_for_mode())
        self.hide()

    # -- widgets ---------------------------------------------------------------------------------------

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

    def _units(self):  # type: ignore[no-untyped-def]
        return units_of_controller(self.controller)

    def _spin(self, value: float, tip: str, *, low: float = 0.0, high: float = 100000.0) -> UnitSpinBox:
        spin = UnitSpinBox("angle" if "（度）" in tip else "length", self._units)
        spin.setRange(low, high)
        spin.setDecimals(3)
        spin.setSingleStep(1.0)
        spin.setValue(value)
        spin.setToolTip(tip)
        return spin

    def _row(self, text: str, widget: QWidget) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(UnitLabel(text, self._units))
        row.addWidget(widget, 1)
        return box

    # -- opening and closing -------------------------------------------------------------------------------

    def _start(self, mode: str, edit_id: str | None = None) -> None:
        self.mode = mode
        self._edit_id = edit_id
        self._plane = None
        self._seed_ids = []
        self._hole = None
        self._edge_dir = None
        self._detected = []
        self.title.setText(MODE_TITLES[mode] + ("（編輯）" if edit_id else ""))
        self.prompt.setText(_PROMPTS[mode] if edit_id is None else "修改數值後按 ✓ 套用。")
        self.message.setText("")
        self.component_list.clear()
        self.show()
        self._layout_for_mode()
        self._refresh_picks()

    def open_new(self, mode: str) -> None:
        """Start a new cut / hole / pattern form (the current selection is read at once)."""
        if mode not in MODE_TITLES:
            raise ValueError(mode)
        self._start(mode)

    def open_edit_feature(self, feature_id: str) -> None:
        feature = self.controller.assembly.feature(feature_id)
        self._start(feature.type, feature_id)
        params = feature.params
        profile = params["profile"]
        self._busy = True
        try:
            if profile["type"] == "circle":
                self.profile_combo.setCurrentIndex(0)
                self.diameter_spin.setValue(float(profile["diameter"]))
            else:
                self.profile_combo.setCurrentIndex(1)
                self.width_spin.setValue(float(profile.get("width", 10.0)))
                self.height_spin.setValue(float(profile.get("height", 10.0)))
                self.angle_spin.setValue(float(profile.get("angle", 0.0)))
            depth = params.get("depth")
            self.through_check.setChecked(depth is None)
            if depth is not None:
                self.depth_spin.setValue(float(depth))
            self.reverse_check.setChecked(bool(params.get("reverse")))
            self.both_check.setChecked(bool(params.get("both")))
        finally:
            self._busy = False
        self._detected = list(feature.components)
        self._fill_components(self._detected, checked=set(feature.components))
        self._layout_for_mode()

    def open_edit_pattern(self, pattern_id: str) -> None:
        pattern = self.controller.assembly.pattern(pattern_id)
        self._start(pattern.kind, pattern_id)
        params = pattern.params
        self._busy = True
        try:
            self.count_spin.setValue(int(params.get("count", 2)))
            if "spacing" in params:
                self.spacing_spin.setValue(float(params["spacing"]))
            if "angle" in params:
                self.angle_total_spin.setValue(float(params["angle"]))
            self.equal_check.setChecked(bool(params.get("equal", True)))
        finally:
            self._busy = False
        self._layout_for_mode()

    def _layout_for_mode(self) -> None:
        mode = self.mode
        editing = self._edit_id is not None
        feature_mode = mode in ("cut", "hole")
        self.box_feature.setVisible(feature_mode)
        self.box_pattern.setVisible(mode in ("linear", "circular", "feature", "mirror"))
        circle = self.profile_combo.currentIndex() == 0 or mode == "hole"
        self.row_profile.setVisible(mode == "cut")
        self.row_diameter.setVisible(feature_mode and circle)
        for row in (self.row_width, self.row_height, self.row_angle):
            row.setVisible(mode == "cut" and not circle)
        self.both_check.setVisible(mode == "cut")
        self.row_center.setVisible(feature_mode and not editing)
        self.row_offset.setVisible(mode == "cut" and not editing and self._plane is not None and "name" in self._plane)
        self.propagate_check.setVisible(feature_mode and not editing)
        self.row_depth.setVisible(feature_mode)
        self.depth_spin.setEnabled(not self.through_check.isChecked())
        linear, circular = mode == "linear", mode == "circular"
        self.row_axis.setVisible(linear or circular)
        self.row_spacing.setVisible(linear)
        self.row_count.setVisible(linear or circular)
        self.second_check.setVisible(linear and not editing)
        self.row_second.setVisible(linear and self.second_check.isChecked() and not editing)
        self.row_total_angle.setVisible(circular)
        self.equal_check.setVisible(circular)
        self.row_plane.setVisible(mode == "mirror")
        self.axis_combo.setEnabled(not editing)

    def accept(self) -> bool:
        """✓: run the command; the form closes when it worked (the error stays on the form otherwise)."""
        if self.mode == "idle":
            return False
        try:
            name, params = self._command()
        except ValueError as exc:
            self._say(str(exc), error=True)
            return False
        result = self.controller.execute(name, params, report=False)
        if not result.ok:
            self._say(result.message, error=True)
            return False
        self._close(True)
        return True

    def cancel(self) -> None:
        if self.mode != "idle":
            self._close(False)

    def _close(self, accepted: bool) -> None:
        was_open = self.mode != "idle"
        self.mode = "idle"
        self._edit_id = None
        self.preview_changed.emit(None)
        self.hide()
        if was_open:
            self.finished.emit(accepted)

    def _say(self, text: str, *, error: bool = False) -> None:
        self.message.setStyleSheet("color: #c0392b;" if error else "color: #55606e;")
        self.message.setText(text)

    # -- reading the selection ------------------------------------------------------------------------------

    def _selection_changed(self) -> None:
        if self.mode != "idle" and not self._busy:
            self._refresh_picks()

    def _describe(self, pick: Pick) -> dict | None:
        """What a pick is, in world coordinates: kind ``plane_face`` / ``cyl_face`` / ``line_edge`` / ``datum_plane`` /
        ``component`` (with the owning ``component``)."""
        from shincad.assembly.fasteners import describe_hole
        from shincad.kernel.topology import list_edges, list_faces

        assembly = self.controller.assembly
        if pick.kind == "datum_plane":
            component, name = (pick.key.split(":", 1) + [""])[:2] if ":" in pick.key else (None, pick.key)
            if component is None:
                return {"kind": "datum_plane", "name": name, "component": None}
            return {"kind": "component", "component": nested.top_id(component)}
        if pick.kind == "component":
            return {"kind": "component", "component": nested.top_id(pick.key), "pure": True}
        if pick.kind in ("origin", "ref_plane", "ref_axis"):
            owner = pick.key.split(":", 1)[0]
            return {"kind": "component", "component": nested.top_id(owner)} if owner else None
        if pick.kind not in ("face", "edge", "vertex") or not pick.key:
            return None
        component, index = nested.locate(assembly, pick.key, pick.kind, pick.index)
        try:
            record = nested.component_record(assembly, component)
        except KeyError:
            return None
        info: dict = {"kind": "component", "component": nested.top_id(component), "part": component, "index": index}
        shape, _ = library.load(record.part_path, record.config)
        pose = nested.world_pose(assembly, component)
        if shape is None or pose is None:
            return info
        if pick.kind == "face":
            faces = list_faces(shape)
            if 0 <= index < len(faces):
                face = faces[index]
                if face.surface_type == "plane" and face.normal is not None:
                    info.update(kind="plane_face", center=pose[:3, :3] @ np.array(face.center) + pose[:3, 3])
                elif face.surface_type == "cylinder":
                    try:
                        hole = describe_hole(assembly, component, index)
                        info.update(kind="cyl_face", point=hole.point, axis=hole.axis)
                    except Exception:  # noqa: BLE001
                        pass
        elif pick.kind == "edge":
            edges = list_edges(shape)
            if 0 <= index < len(edges) and edges[index].curve_type == "line" and edges[index].direction is not None:
                info.update(kind="line_edge", direction=pose[:3, :3] @ np.array(edges[index].direction))
        return info

    def _refresh_picks(self) -> None:
        if self.mode == "idle" or self._edit_id is not None:
            self._refresh(detect=False)
            return
        described = [d for d in (self._describe(p) for p in self.selection.items()) if d is not None]
        lines: list[str] = []
        self._plane = self._hole = self._edge_dir = None
        self._seed_ids = []
        assembly = self.controller.assembly

        def name_of(component: str | None) -> str:
            try:
                return assembly.component(component).name if component else "組合件"
            except KeyError:
                return str(component)

        if self.mode in ("cut", "hole"):
            for d in reversed(described):  # the latest flat face / datum plane clicked wins
                if d["kind"] == "plane_face" or (d["kind"] == "datum_plane" and self.mode == "cut"):
                    self._plane = d
                    break
            if self._plane is not None:
                lines.append("平面：" + (f"{name_of(self._plane['component'])} 的面" if self._plane["kind"] == "plane_face" else dict(zip((v for _, v in _DATUM_PLANES), (n for n, _ in _DATUM_PLANES)))[self._plane["name"]]))
                self._place_center(self._plane)
            else:
                lines.append("（請選取平面）")
        else:
            pure = [d["component"] for d in described if d.get("pure")]
            if self.mode == "mirror":
                planes = [d for d in described if d["kind"] in ("datum_plane", "plane_face")]
                self._plane = planes[-1] if planes else None
                self._seed_ids = list(dict.fromkeys(pure))
                if not self._seed_ids:  # parts picked by a face, other than the one that gives the mirror plane
                    self._seed_ids = list(dict.fromkeys(
                        d["component"] for d in described if d.get("component") and d is not self._plane and d["kind"] != "datum_plane"
                    ))
            else:
                if pure:
                    self._seed_ids = [pure[0]]
                else:
                    owners = [d["component"] for d in described if d.get("component") and d["kind"] in ("component", "plane_face")]
                    self._seed_ids = owners[:1]
                for d in described:
                    if d["kind"] == "cyl_face" and self._hole is None:
                        self._hole = {"component": d["part"], "index": d["index"], "axis": d["axis"], "point": d["point"]}
                    elif d["kind"] == "line_edge" and self._edge_dir is None:
                        self._edge_dir = np.array(d["direction"], dtype=float)
            if self._seed_ids:
                lines.append("種子零組件：" + "、".join(name_of(c) for c in self._seed_ids))
            else:
                lines.append("（請選取零組件）")
            if self.mode == "linear" and self._edge_dir is not None:
                lines.append("方向：選取的邊")
            if self.mode in ("circular", "feature") and self._hole is not None:
                lines.append("孔／旋轉軸：選取的圓柱面")
            if self.mode == "mirror" and self._plane is not None:
                lines.append("鏡射面：已選取")
        self.picks_label.setText("\n".join(lines))
        self._layout_for_mode()
        self._refresh(detect=True)

    def _place_center(self, plane: dict) -> None:
        """Default centre of the profile: where the click hit the face (hole), else the middle of the face / the origin."""
        point = None
        hit = self.hit_point()
        if self.mode == "hole" and hit is not None:
            point = hit[1]
        elif plane["kind"] == "plane_face":
            point = plane["center"]
        else:
            point = np.zeros(3)
        self._busy = True
        try:
            for spin, value in zip(self.center_spins, point):
                spin.setValue(float(value))
        finally:
            self._busy = False

    # -- the tool preview and the components it passes through -------------------------------------------------

    def _feature_params(self) -> tuple[dict, dict] | None:
        """(command params, feature parameters) of the cut / hole being made, or None while the plane is missing."""
        if self.mode not in ("cut", "hole") or self._plane is None:
            return None
        point = [spin.value() for spin in self.center_spins]
        plane = self._plane
        if plane["kind"] == "datum_plane":
            spec: dict = {"name": plane["name"], "offset": self.offset_spin.value()}
        else:
            spec = {"component": plane["part"], "index": plane["index"]}
        depth = None if self.through_check.isChecked() else self.depth_spin.value()
        if self.mode == "hole":
            params = {
                "face": spec, "point": point, "diameter": self.diameter_spin.value(), "depth": depth,
                "reverse": self.reverse_check.isChecked(),
            }
        else:
            if self.profile_combo.currentIndex() == 0:
                profile = {"type": "circle", "diameter": self.diameter_spin.value()}
            else:
                profile = {
                    "type": "rectangle", "width": self.width_spin.value(), "height": self.height_spin.value(),
                    "angle": self.angle_spin.value(),
                }
            params = {
                "plane": spec, "point": point, "profile": profile, "depth": depth,
                "reverse": self.reverse_check.isChecked(), "both": self.both_check.isChecked(),
            }
        if depth is None:
            del params["depth"]  # no depth = through all (the command's schema has no null here)
        return params, spec

    def _refresh(self, detect: bool) -> None:
        if self._busy or self.mode == "idle":
            return
        if self.mode not in ("cut", "hole"):
            return
        if self._edit_id is not None:
            self.preview_changed.emit(None)
            return
        built = self._feature_params()
        if built is None:
            self.preview_changed.emit(None)
            return
        from shincad.assembly import wave_af_commands as commands
        from shincad.core.commands import CommandError

        params, spec = built
        assembly = self.controller.assembly
        try:
            plane, center = commands._plane_params(assembly, spec, params["point"])
            feature_params = {
                "plane": plane, "center": center,
                "profile": params.get("profile") or {"type": "circle", "diameter": params["diameter"]},
                "depth": params.get("depth"), "reverse": params["reverse"], "both": params.get("both", False),
            }
            problem = asm_features.validate_params(feature_params)
            if problem is not None:
                raise ValueError(problem)
            feature = AsmFeature("preview", self.mode, "preview", [], feature_params)
            shapes, _ = component_shapes(assembly)
            frame = asm_features.feature_frame(assembly, feature, shapes)
            tool = asm_features.feature_tool(frame, feature_params, asm_features._union_reach(assembly, shapes, nested.stored_poses(assembly)))
            if detect:
                found = asm_features.affected_components(assembly, feature, shapes)
                self._detected = found
                self._fill_components(found)
            self.preview_changed.emit(tool)
            self._say("")
        except (CommandError, ValueError) as exc:
            self.preview_changed.emit(None)
            self._say(str(exc), error=True)
        except Exception as exc:  # noqa: BLE001  (a preview must never break the form)
            self.preview_changed.emit(None)
            self._say(f"無法預覽：{exc}", error=True)

    def _fill_components(self, ids: list[str], checked: set[str] | None = None) -> None:
        assembly = self.controller.assembly
        self.component_list.clear()
        for cid in ids:
            try:
                name = nested.component_record(assembly, cid).name
            except KeyError:
                name = cid
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, cid)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if checked is None or cid in checked else Qt.CheckState.Unchecked)
            self.component_list.addItem(item)
        if not ids:
            self.component_list.addItem(QListWidgetItem("（沒有零組件被穿過）"))

    def checked_components(self) -> list[str]:
        out = []
        for i in range(self.component_list.count()):
            item = self.component_list.item(i)
            cid = item.data(Qt.ItemDataRole.UserRole)
            if cid and item.checkState() == Qt.CheckState.Checked:
                out.append(cid)
        return out

    # -- the command ---------------------------------------------------------------------------------------------

    def _axis_vector(self, combo: QComboBox, edge: np.ndarray | None) -> list[float]:
        index = combo.currentIndex()
        if index < len(_AXES):
            return list(_AXES[index][1])
        if edge is None:
            raise ValueError("請選取一條直線邊當方向（或改用 X／Y／Z 軸）")
        return [float(v) for v in edge / np.linalg.norm(edge)]

    def _command(self) -> tuple[str, dict]:
        mode = self.mode
        if self._edit_id is not None:
            if mode in ("cut", "hole"):
                params: dict = {"feature_id": self._edit_id, "depth": None if self.through_check.isChecked() else self.depth_spin.value(),
                                "reverse": self.reverse_check.isChecked()}
                feature = self.controller.assembly.feature(self._edit_id)
                if feature.type == "hole" or feature.params["profile"]["type"] == "circle":
                    params["diameter"] = self.diameter_spin.value()
                else:
                    params["profile"] = {"type": "rectangle", "width": self.width_spin.value(), "height": self.height_spin.value(), "angle": self.angle_spin.value()}
                    params["both"] = self.both_check.isChecked()
                return "assembly_feature_edit", params  # the command finds the components the changed cut passes through
            edit: dict = {"pattern_id": self._edit_id, "count": self.count_spin.value()}
            pattern = self.controller.assembly.pattern(self._edit_id)
            if pattern.kind == "linear":
                edit["spacing"] = self.spacing_spin.value()
            if pattern.kind == "circular":
                edit["angle"] = self.angle_total_spin.value()
                edit["equal"] = self.equal_check.isChecked()
            return "component_pattern_edit", edit
        if mode in ("cut", "hole"):
            built = self._feature_params()
            if built is None:
                raise ValueError("請先選取輪廓所在的平面")
            params, _spec = built
            chosen = self.checked_components()
            if chosen:
                params["components"] = chosen
            if self.propagate_check.isChecked():
                params["propagate"] = True
            return ("assembly_cut_add" if mode == "cut" else "assembly_hole_add"), params
        if mode == "mirror":
            if not self._seed_ids:
                raise ValueError("請先選取要鏡射的零組件")
            if self.plane_combo.currentIndex() < len(_DATUM_PLANES):
                plane: dict = {"name": _DATUM_PLANES[self.plane_combo.currentIndex()][1], "offset": 0.0}
            else:
                chosen_plane = self._plane
                if chosen_plane is None:
                    raise ValueError("請選取鏡射面（平面或組合件的基準面），或改用上視／前視／右視基準面")
                plane = (
                    {"name": chosen_plane["name"], "offset": 0.0} if chosen_plane["kind"] == "datum_plane"
                    else {"component": chosen_plane["part"], "index": chosen_plane["index"]}
                )
            return "component_mirror", {"components": list(self._seed_ids), "plane": plane}
        if not self._seed_ids:
            raise ValueError("請先選取種子零組件")
        seed = self._seed_ids[0]
        if mode == "feature":
            if self._hole is None:
                raise ValueError("請選取種子所在的孔（圓柱面）")
            return "component_pattern_feature", {"component_id": seed, "driver": {"component": self._hole["component"], "index": self._hole["index"]}}
        if mode == "linear":
            params = {
                "component_id": seed, "direction": self._axis_vector(self.axis_combo, self._edge_dir),
                "spacing": self.spacing_spin.value(), "count": self.count_spin.value(),
            }
            if self.second_check.isChecked():
                params.update(
                    direction2=list(_AXES[self.axis2_combo.currentIndex()][1]), spacing2=self.spacing2_spin.value(),
                    count2=self.count2_spin.value(),
                )
            return "component_pattern_linear", params
        params = {
            "component_id": seed, "count": max(2, self.count_spin.value()), "angle": self.angle_total_spin.value(),
            "equal": self.equal_check.isChecked(),
        }
        if self.axis_combo.currentIndex() < len(_AXES):
            params["axis_dir"] = list(_AXES[self.axis_combo.currentIndex()][1])
            params["axis_point"] = [0.0, 0.0, 0.0]
        elif self._hole is not None:
            params["axis_face"] = {"component": self._hole["component"], "index": self._hole["index"]}
        else:
            raise ValueError("請選取旋轉軸用的圓柱面（或改用 X／Y／Z 軸）")
        return "component_pattern_circular", params
