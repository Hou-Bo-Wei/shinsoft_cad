"""PropertyManager of 佈線: pick connection / routing points in order, choose the mode and the bend radius, ✓."""

from __future__ import annotations

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly.library import library
from shincad.assembly.model import Assembly
from shincad.assembly.routing_model import DEFAULT_CLEARANCE, ROUTE_MODE_LABELS, ROUTE_MODES, RouteNode
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.assembly.routing_display import Marker
from shincad.gui.icons import icon
from shincad.gui.unit_spin import UnitSpinBox
from shincad.gui.units_ui import units_of_controller

DEFAULT_BEND_RADIUS = 10.0

NEW_PROMPT = (
    "在圖形區依序點選連接點（藍）、線夾的佈線點（綠），最後點選另一個連接點；"
    "點在線上可加入經過點。按 ✓ 建立。"
)
EDIT_PROMPT = "點選要加入的連接點／佈線點，或點在路徑上加入經過點；也可在清單移除或調整順序。經過點可直接在圖形區拖曳。"


class RoutePanel(QWidget):
    """The 佈線 form. The node list is edited here; ✓ runs ``route_create`` / ``route_edit``."""

    #: The panel closed: True when a route was made or changed.
    finished = Signal(bool)

    def _units(self):  # type: ignore[no-untyped-def]
        return units_of_controller(self.controller)

    def __init__(self, controller: AssemblyController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.mode = "idle"  # idle | new | edit
        self.route_id: str | None = None
        #: node specs as the route commands take them
        self._nodes: list[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        header = QHBoxLayout()
        self.title = QLabel("佈線")
        self.title.setStyleSheet("font-weight: bold; font-size: 14px;")
        header.addWidget(self.title)
        header.addStretch(1)
        self.ok_button = QToolButton()
        self.ok_button.setIcon(icon("confirm"))
        self.ok_button.setIconSize(QSize(26, 26))
        self.ok_button.setToolTip("確認（建立或更新佈線）")
        self.cancel_button = QToolButton()
        self.cancel_button.setIcon(icon("cancel"))
        self.cancel_button.setIconSize(QSize(26, 26))
        self.cancel_button.setToolTip("取消")
        header.addWidget(self.ok_button)
        header.addWidget(self.cancel_button)
        layout.addLayout(header)

        self.prompt = QLabel(NEW_PROMPT)
        self.prompt.setWordWrap(True)
        self.prompt.setStyleSheet("color: #55606e;")
        layout.addWidget(self.prompt)

        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("預設「佈線1」…")
        form.addRow("名稱", self.name_edit)
        self.mode_combo = QComboBox()
        for mode in ROUTE_MODES:
            self.mode_combo.addItem(ROUTE_MODE_LABELS[mode], mode)
        self.mode_combo.setToolTip("正交＝自動以水平／垂直線段連接並圓角；折線＝只經過指定的點；曲線＝平滑曲線")
        form.addRow("佈線方式", self.mode_combo)
        self.bend_spin = UnitSpinBox("length", self._units)
        self.bend_spin.setRange(0.0, 500.0)
        self.bend_spin.setDecimals(1)
        self.bend_spin.setValue(DEFAULT_BEND_RADIUS)
        self.bend_spin.setToolTip("轉角圓角半徑；至少會取佈線內電線的最小彎折半徑")
        form.addRow("彎折半徑", self.bend_spin)
        self.diameter_spin = UnitSpinBox("length", self._units)
        self.diameter_spin.setRange(0.0, 100.0)
        self.diameter_spin.setDecimals(2)
        self.diameter_spin.setSpecialValueText("自動")
        self.diameter_spin.setToolTip("線束直徑；自動＝依指派的電線計算")
        form.addRow("線束直徑", self.diameter_spin)
        self.avoid_check = QCheckBox("避開零組件")
        self.avoid_check.setChecked(True)
        self.avoid_check.setToolTip("佈線自動繞開其他零組件（不含起點、終點與經過的接頭、線夾；正交、折線、曲線都有效）；繞不過去時改用不避障的路徑並提示")
        form.addRow("自動佈線", self.avoid_check)
        self.clearance_spin = UnitSpinBox("length", self._units)
        self.clearance_spin.setRange(0.0, 200.0)
        self.clearance_spin.setDecimals(1)
        self.clearance_spin.setValue(DEFAULT_CLEARANCE)
        self.clearance_spin.setToolTip("線束表面與零組件之間保持的間隙")
        form.addRow("間隙", self.clearance_spin)
        layout.addLayout(form)

        pick_row = QHBoxLayout()
        self.point_combo = QComboBox()
        self.point_combo.setToolTip("從清單選連接點／佈線點（也可以直接在圖形區點選標記）")
        self.point_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.point_combo.setMinimumContentsLength(14)
        pick_row.addWidget(self.point_combo, 1)
        self.add_point_button = QPushButton("加入")
        self.add_point_button.setToolTip("把清單選到的點加入下面的節點清單")
        pick_row.addWidget(self.add_point_button)
        layout.addWidget(QLabel("從清單選點（零組件名稱 – 連接點名稱）"))
        layout.addLayout(pick_row)

        layout.addWidget(QLabel("節點（依序）"))
        self.node_list = QListWidget()
        self.node_list.setMinimumHeight(120)
        layout.addWidget(self.node_list, 1)
        buttons = QHBoxLayout()
        self.remove_button = QPushButton("移除")
        self.up_button = QPushButton("上移")
        self.down_button = QPushButton("下移")
        for button in (self.remove_button, self.up_button, self.down_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #c0392b;")
        layout.addWidget(self.error_label)

        self.ok_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.cancel)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        self.avoid_check.toggled.connect(lambda _checked: self._mode_changed())
        self.add_point_button.clicked.connect(self.add_selected_point)
        self.remove_button.clicked.connect(self.remove_selected)
        self.up_button.clicked.connect(lambda: self.move_selected(-1))
        self.down_button.clicked.connect(lambda: self.move_selected(1))

    # -- lifecycle -------------------------------------------------------------------------------

    def begin_new(self, mode: str = "orthogonal") -> None:
        self.mode = "new"
        self.route_id = None
        self._nodes = []
        self.title.setText("佈線")
        self.prompt.setText(NEW_PROMPT)
        self.name_edit.setText("")
        self.mode_combo.setCurrentIndex(max(0, ROUTE_MODES.index(mode)))
        self.bend_spin.setValue(DEFAULT_BEND_RADIUS)
        self.diameter_spin.setValue(0.0)
        self.avoid_check.setChecked(True)
        self.clearance_spin.setValue(DEFAULT_CLEARANCE)
        self.error_label.setText("")
        self._fill_point_combo()
        self._refresh_list()

    def begin_edit(self, route_id: str) -> bool:
        assembly = self.controller.assembly
        route = next((r for r in assembly.routing.routes if r.id == route_id), None)
        if route is None:
            return False
        self.mode = "edit"
        self.route_id = route_id
        self._nodes = [self._spec_of(node) for node in route.nodes]
        self.title.setText(f"編輯佈線：{route.name}")
        self.prompt.setText(EDIT_PROMPT)
        self.name_edit.setText(route.name)
        self.mode_combo.setCurrentIndex(max(0, ROUTE_MODES.index(route.mode)))
        self.bend_spin.setValue(route.bend_radius)
        self.diameter_spin.setValue(route.diameter)
        self.avoid_check.setChecked(route.avoid)
        self.clearance_spin.setValue(route.clearance)
        self.error_label.setText("")
        self._fill_point_combo()
        self._refresh_list()
        return True

    def _mode_changed(self) -> None:
        self.avoid_check.setEnabled(True)
        self.clearance_spin.setEnabled(self.avoid_check.isChecked())

    def _fill_point_combo(self) -> None:
        """All connector CPoints and clip RPoints of the assembly, as 「零組件名稱 – 連接點名稱」."""
        self.point_combo.clear()
        for component in self.controller.assembly.components:
            if component.suppressed:
                continue
            for point in library.routing_points(component.part_path):
                kind = "連接點" if point.kind == "cpoint" else "佈線點"
                self.point_combo.addItem(
                    f"{component.name} – {point.name}（{kind}）", (point.kind, component.id, point.id)
                )
        self._mode_changed()

    def add_selected_point(self) -> bool:
        """加入: append the point chosen in the list (same as clicking its marker in 3D)."""
        data = self.point_combo.currentData()
        if data is None or self.mode == "idle":
            return False
        kind, component, feature = data
        if self._nodes and self._nodes[-1].get("component") == component and self._nodes[-1].get("point") == feature:
            return False
        self._nodes.append({"kind": kind, "component": component, "point": feature})
        self._refresh_list()
        return True

    def reload(self) -> None:
        """Re-read the nodes of the route being edited (a via was dragged in the view)."""
        if self.mode == "edit" and self.route_id is not None:
            route = next((r for r in self.controller.assembly.routing.routes if r.id == self.route_id), None)
            if route is not None:
                self._nodes = [self._spec_of(node) for node in route.nodes]
                self._refresh_list()

    @staticmethod
    def _spec_of(node: RouteNode) -> dict:
        if node.kind == "via":
            return {"kind": "via", "position": list(node.position or [0, 0, 0])}
        spec = {"kind": node.kind, "component": node.component, "point": node.feature}
        if node.stub is not None:
            spec["stub"] = node.stub
        return spec

    # -- nodes -------------------------------------------------------------------------------------

    def nodes(self) -> list[dict]:
        return [dict(n) for n in self._nodes]

    def add_marker(self, marker: Marker) -> None:
        """A connection or routing point was clicked in the view."""
        if marker.kind == "via" or marker.component is None or marker.feature is None:
            return
        if self._nodes and self._nodes[-1].get("component") == marker.component and self._nodes[-1].get("point") == marker.feature:
            return  # the same point twice in a row would be a zero-length piece
        self._nodes.append({"kind": marker.kind, "component": marker.component, "point": marker.feature})
        self._refresh_list()

    def add_via(self, position: list[float], index: int | None = None) -> None:
        spec = {"kind": "via", "position": [round(float(c), 3) for c in position]}
        if index is None:
            self._nodes.append(spec)
        else:
            self._nodes.insert(index, spec)
        self._refresh_list()

    def remove_selected(self) -> None:
        row = self.node_list.currentRow()
        if 0 <= row < len(self._nodes):
            del self._nodes[row]
            self._refresh_list()

    def move_selected(self, step: int) -> None:
        row = self.node_list.currentRow()
        target = row + step
        if 0 <= row < len(self._nodes) and 0 <= target < len(self._nodes):
            self._nodes[row], self._nodes[target] = self._nodes[target], self._nodes[row]
            self._refresh_list()
            self.node_list.setCurrentRow(target)

    def _refresh_list(self) -> None:
        assembly = self.controller.assembly
        self.node_list.clear()
        for number, spec in enumerate(self._nodes, start=1):
            self.node_list.addItem(f"{number}. {describe_node(assembly, spec)}")

    # -- finishing -----------------------------------------------------------------------------------

    def accept(self) -> bool:
        """Run the command; stays open (with the reason) when it fails."""
        if self.mode == "idle":
            return False
        if len(self._nodes) < 2:
            self.error_label.setText("佈線至少需要 2 個節點（兩個連接點，或連接點與經過點）。")
            return False
        params: dict = {
            "nodes": self.nodes(),
            "mode": self.mode_combo.currentData(),
            "bend_radius": self.bend_spin.value(),
            "diameter": self.diameter_spin.value(),
            "avoid": self.avoid_check.isChecked(),
            "clearance": self.clearance_spin.value(),
        }
        name = self.name_edit.text().strip()
        if self.mode == "edit":
            params["route_id"] = self.route_id
            params["name"] = name or self._current_name()
            command = "route_edit"
        else:
            if name:
                params["name"] = name
            command = "route_create"
        result = self.controller.execute(command, params, report=False)
        if not result.ok:
            self.error_label.setText(result.message)
            return False
        self._close(True)
        return True

    def cancel(self) -> None:
        if self.mode != "idle":
            self._close(False)

    def _current_name(self) -> str:
        route = next((r for r in self.controller.assembly.routing.routes if r.id == self.route_id), None)
        return route.name if route else ""

    def _close(self, changed: bool) -> None:
        self.mode = "idle"
        self.route_id = None
        self._nodes = []
        self.node_list.clear()
        self.error_label.setText("")
        self.finished.emit(changed)


def describe_node(assembly: Assembly, spec: dict) -> str:
    """zh-TW text of a node spec: 「連接器1 連接點1」 / 「經過點 (x, y, z)」."""
    if spec["kind"] == "via":
        x, y, z = spec["position"]
        return f"經過點 ({x:g}, {y:g}, {z:g})"
    component = next((c for c in assembly.components if c.id == spec.get("component")), None)
    if component is None:
        return "（零組件已不存在）"
    point = next((p for p in library.routing_points(component.part_path) if p.id == spec.get("point")), None)
    label = "連接點" if spec["kind"] == "cpoint" else "佈線點"
    return f"{component.name} {point.name if point else label}（{label}）"
