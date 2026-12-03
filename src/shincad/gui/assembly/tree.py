"""FeatureManager of an assembly: origin and planes, components, and the 結合 folder with the mates."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QInputDialog, QMenu, QTreeWidget, QTreeWidgetItem, QWidget

from shincad.assembly import asm_configs, nested
from shincad.assembly.library import ASSEMBLY_SUFFIX, SubNode, library
from shincad.assembly.model import MATE_LABELS, Assembly
from shincad.assembly.routing_solve import get_routing_result
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.icons import faded_icon, icon, overlay_icon

KIND_ROLE = int(Qt.ItemDataRole.UserRole)
VALUE_ROLE = KIND_ROLE + 1

KIND_ROOT = "root"
KIND_ORIGIN = "origin"
KIND_PLANE = "plane"
KIND_COMPONENT = "component"
KIND_FOLDER = "mates"
KIND_MATE = "mate"
KIND_MOTOR = "motor"
KIND_ROUTING = "routing"
KIND_ROUTE = "route"
KIND_WIRE = "wire"
KIND_CLIP = "clip"
#: Reference geometry of a component (value: ``"<component id>:<name>"``; origin: the component id).
KIND_CPLANE = "cplane"
KIND_CORIGIN = "corigin"
KIND_CREF_PLANE = "cref_plane"
KIND_CREF_AXIS = "cref_axis"
KIND_EXPLODE = "explode"
KIND_XSTEP = "xstep"
#: A component inside a subassembly (read-only, value: ``"<component id>/<path of names>"``).
KIND_SUBCOMP = "subcomp"
#: Wave AF: an assembly feature (除料／孔), a component pattern (value: its id) and an assembly 3D curve.
KIND_AFEATURE = "afeature"
KIND_PATTERN = "cpattern"
KIND_CURVE = "curve"
#: Wave AQ: a feature of the part that is being edited in context (value: ``"<component id>:<feature id>"``).
KIND_EDIT_FEATURE = "editfeature"
DATUM_KINDS = (KIND_ORIGIN, KIND_PLANE, KIND_CPLANE, KIND_CORIGIN, KIND_CREF_PLANE, KIND_CREF_AXIS)

MATE_ICONS = {
    "coincident": "coincident",
    "parallel": "parallel",
    "perpendicular": "perpendicular",
    "tangent": "tangent",
    "concentric": "concentric",
    "distance": "distance",
    "angle": "angle",
    "lock": "fixed",
    "width": "equal",
    "symmetric": "symmetric",
    "path": "spline",
    "gear": "motor",
    "rack_pinion": "move_component",
    "screw": "rotate_component",
}
_PLANES = (("top", "上視基準面", "plane_top"), ("front", "前視基準面", "plane_front"), ("right", "右視基準面", "plane_right"))
_GREY = QBrush(QColor(140, 140, 140))
_RED = QBrush(QColor(200, 30, 30))


def component_prefix(fixed: bool, dof: int, solved: bool, over: bool = False) -> str:
    """SolidWorks marks fixed components 「(f)」, under-defined ones 「(-)」 and over-defined ones 「(+)」."""
    if fixed:
        return "(f) "
    if over:
        return "(+) "
    return "(-) " if dof > 0 or not solved else ""


class AssemblyTree(QTreeWidget):
    """Shows the controller's assembly; edits go through its commands."""

    #: A tree item was chosen: (kind, id).
    item_chosen = Signal(str, str)
    #: Context-menu requests.
    open_part_requested = Signal(str)
    edit_mate_requested = Signal(str)
    edit_route_requested = Signal(str)
    edit_wires_requested = Signal()
    #: 編輯爆炸視圖 (the step id to select first, or "").
    edit_explode_requested = Signal(str)
    #: 動畫爆炸 (True) / 動畫解除爆炸 (False).
    animate_explode_requested = Signal(bool)
    #: Edit an assembly feature / a component pattern (its id).
    edit_feature_requested = Signal(str)
    edit_pattern_requested = Signal(str)
    #: Wave AM: 編輯零件 (in the assembly) / 還原 a lightweight component (its id); 插入新零件; 外部參考.
    edit_context_requested = Signal(str)
    resolve_requested = Signal(str)
    new_part_requested = Signal()
    ext_refs_requested = Signal()
    #: Wave AQ: SpeedPak of a subassembly component ("build" / "use" / "full", component id); a feature of the part that is
    #: edited in context was double-clicked (component id, feature id).
    speedpak_requested = Signal(str, str)
    #: Wave BC: 智慧型扣件… from a component's menu (the component's id).
    smart_fasteners_requested = Signal(str)
    edit_feature_in_context_requested = Signal(str, str)

    def __init__(self, controller: AssemblyController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setHeaderHidden(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.itemSelectionChanged.connect(self._emit_chosen)
        self.itemDoubleClicked.connect(self._double_clicked)
        self._blocked = False
        #: component id -> ``(feature id, name, state)`` of the part being edited in context (shown under the component).
        self.editing: dict[str, list[tuple[str, str, str]]] = {}
        controller.changed.connect(self.rebuild)
        self.rebuild()

    # -- content ----------------------------------------------------------------------------

    def rebuild(self) -> None:
        keep = self.chosen()
        self._blocked = True
        try:
            self.clear()
            assembly = self.controller.assembly
            status = self.controller.status
            root = self._item(None, KIND_ROOT, "", f"{self.controller.display_name}（組合件）", "assembly")
            self._item(root, KIND_ORIGIN, "", "原點", "origin")
            for name, text, icon_name in _PLANES:
                self._item(root, KIND_PLANE, name, text, icon_name)
            for component in assembly.components:
                if component.derived:  # shown under its pattern
                    continue
                state = status.components.get(component.id)
                over = component.id in status.over_defined
                prefix = component_prefix(component.fixed, state.dof if state else 0, status.solved, over)
                label = f"{prefix}{component.name}" + (f" <{component.config}>" if component.config else "")
                if component.flexible:
                    label += "（彈性）"
                is_sub = component.part_path.lower().endswith(ASSEMBLY_SUFFIX)
                item = self._item(root, KIND_COMPONENT, component.id, label, "assembly" if is_sub else "part")
                if is_sub and not component.suppressed:
                    self._sub_items(item, component.id, library.children(component.part_path))
                self._component_datums(item, component)
                if component.suppressed:
                    item.setForeground(0, _GREY)
                    item.setIcon(0, faded_icon("part"))
                    item.setText(0, f"{component.name}（抑制）")
                elif state is not None and state.state == "error":
                    item.setForeground(0, _RED)
                    item.setIcon(0, overlay_icon("part", "status_error"))
                    item.setToolTip(0, state.message)
                elif over:
                    item.setForeground(0, _RED)
                    item.setIcon(0, overlay_icon("assembly" if is_sub else "part", "status_error"))
                    item.setToolTip(0, "過度定義：有結合互相衝突或重複（工具 → 結合診斷可以看原因）")
                if component.id in self.editing:
                    item.setText(0, item.text(0) + "（編輯中）")
                    for feature_id, name, feature_state in self.editing[component.id]:
                        child = self._item(item, KIND_EDIT_FEATURE, f"{component.id}:{feature_id}", name, "part")
                        if feature_state == "error":
                            child.setForeground(0, _RED)
                        elif feature_state in ("suppressed", "rolled_back"):
                            child.setForeground(0, _GREY)
            folder = self._item(root, KIND_FOLDER, "", "結合", "mate_folder")
            for mate in assembly.mates:
                state_name, message = status.mates.get(mate.id, ("ok", ""))
                item = self._item(folder, KIND_MATE, mate.id, mate.name, MATE_ICONS[mate.type])
                if mate.suppressed:
                    item.setForeground(0, _GREY)
                    item.setIcon(0, faded_icon(MATE_ICONS[mate.type]))
                elif state_name == "error":
                    item.setForeground(0, _RED)
                    item.setIcon(0, overlay_icon(MATE_ICONS[mate.type], "status_error"))
                    item.setToolTip(0, message)
                elif mate.id in status.redundant_mates:
                    item.setForeground(0, _RED)
                    item.setIcon(0, overlay_icon(MATE_ICONS[mate.type], "status_error"))
                    item.setToolTip(0, "這個結合與其他結合重複（過度定義）：工具 → 結合診斷")
            self._af_items(root, assembly)
            for motor in assembly.motors:
                self._item(root, KIND_MOTOR, motor.id, motor.name, "motor")
            self._explode_items(root, assembly)
            self._routing_items(root, assembly)
            self.expandAll()
            for i in range(root.childCount()):
                child = root.child(i)
                if child.data(0, KIND_ROLE) == KIND_COMPONENT:
                    child.setExpanded(
                        (keep is not None and keep[1].split(":")[0] == child.data(0, VALUE_ROLE))
                        or child.data(0, VALUE_ROLE) in self.editing  # the features of the part being edited
                    )
                    if self._has_subcomponents(child):
                        child.setExpanded(True)
            for item in self._all_items():  # the copies of a pattern stay folded (their datums would fill the tree)
                parent = item.parent()
                if parent is not None and parent.data(0, KIND_ROLE) == KIND_PATTERN and item.data(0, KIND_ROLE) == KIND_COMPONENT:
                    item.setExpanded(False)
            self._restore(keep)
        finally:
            self._blocked = False

    @staticmethod
    def _has_subcomponents(item: QTreeWidgetItem) -> bool:
        return any(item.child(i).data(0, KIND_ROLE) == KIND_SUBCOMP for i in range(item.childCount()))

    def _sub_items(self, parent: QTreeWidgetItem, prefix: str, nodes: tuple[SubNode, ...]) -> None:
        """The components of a subassembly under its node, nested as deep as the subassemblies go.

        Items carry the nested id (``comp3/comp1``) so a click can be used in a mate; a part has its own 原點,
        基準面 and reference features below it, like a top-level component."""
        for i, node in enumerate(nodes):
            key = f"{prefix}/{node.id or i}"
            item = self._item(parent, KIND_SUBCOMP, key, node.name, "assembly" if node.kind == "assembly" else "part")
            item.setToolTip(0, node.path)
            if node.suppressed:
                item.setForeground(0, _GREY)
                item.setText(0, f"{node.name}（抑制）")
            self._sub_items(item, key, node.children)
            if node.kind != "assembly" and not node.suppressed and node.id:
                self._datum_items(item, key, node.path, node.config)
            if node.children:
                item.setExpanded(True)

    def _component_datums(self, parent: QTreeWidgetItem, component) -> None:  # type: ignore[no-untyped-def]
        """Under a component: its 原點, 前／上／右基準面 and the 基準面／基準軸 features of its part (clickable in a mate)."""
        runtime = self.controller.document.runtime
        unloaded = bool(runtime.get("lightweight")) and component.id not in runtime.get("resolved", ())
        # a lightweight component keeps its part file closed: the part's own datums show once it is resolved
        self._datum_items(parent, component.id, "" if component.suppressed or unloaded else component.part_path, component.config, component.suppressed)

    def _datum_items(self, parent: QTreeWidgetItem, owner: str, part_path: str, config: str = "", suppressed: bool = False) -> None:
        self._item(parent, KIND_CORIGIN, owner, "原點", "origin")
        for name, text, icon_name in _PLANES:
            self._item(parent, KIND_CPLANE, f"{owner}:{name}", text, icon_name)
        if suppressed or not part_path:
            return
        for datum in library.datums(part_path, config):
            kind = KIND_CREF_PLANE if datum.kind == "plane" else KIND_CREF_AXIS
            self._item(parent, kind, f"{owner}:{datum.id}", datum.name, "ref_plane" if datum.kind == "plane" else "ref_axis")

    def _af_items(self, root: QTreeWidgetItem, assembly: Assembly) -> None:
        """Wave AF: 組合件特徵 (除料、孔), 零組件排列 (with the copies below) and 曲線."""
        from shincad.assembly import asm_features

        names = {c.id: c.name for c in assembly.components}
        if assembly.features:
            folder = self._item(root, KIND_FOLDER, "features", "組合件特徵", "mate_folder")
            for feature in assembly.features:
                label = feature.name + ("（抑制）" if feature.suppressed else "")
                item = self._item(folder, KIND_AFEATURE, feature.id, label, "extrude_cut" if feature.type == "cut" else "hole")
                hit = "、".join(self._name_in(assembly, c, names) for c in feature.components) or "（沒有）"
                item.setToolTip(0, f"受影響的零組件：{hit}" + ("\n已傳播到零件檔" if feature.propagated else ""))
                error = None if feature.suppressed else asm_features.feature_error(assembly, feature)
                if feature.suppressed:
                    item.setForeground(0, _GREY)
                elif error:
                    item.setForeground(0, _RED)
                    item.setToolTip(0, error)
        for pattern in assembly.patterns:
            label = {"linear": "線性排列", "circular": "環狀排列", "feature": "特徵驅動排列", "mirror": "鏡射"}.get(pattern.kind, "排列")
            item = self._item(root, KIND_PATTERN, pattern.id, f"{pattern.name}（{label}）", {"linear": "pattern_linear", "circular": "pattern_circular", "mirror": "mirror"}.get(pattern.kind, "pattern_linear"))
            item.setToolTip(0, f"種子：{self._name_in(assembly, pattern.seed, names)}；複製品 {len(pattern.instances)} 個")
            for cid in pattern.instances:
                if cid in names:
                    child = self._item(item, KIND_COMPONENT, cid, f"{names[cid]}（複製品）", "part")
                    self._component_datums(child, assembly.component(cid))
        if assembly.curves:
            folder = self._item(root, KIND_FOLDER, "curves", "曲線", "sweep_boss")
            for curve in assembly.curves:
                self._item(folder, KIND_CURVE, curve.id, curve.name, "sweep_boss")

    @staticmethod
    def _name_in(assembly: Assembly, component_id: str, names: dict[str, str]) -> str:
        if component_id in names:
            return names[component_id]
        try:
            return nested.component_record(assembly, component_id).name
        except KeyError:
            return component_id

    def _explode_items(self, root: QTreeWidgetItem, assembly: Assembly) -> None:
        """爆炸視圖1 with its 爆炸步驟."""
        view = assembly.explode
        if view.is_empty():
            return
        names = {c.id: c.name for c in assembly.components}
        item = self._item(root, KIND_EXPLODE, "", "爆炸視圖1", "assembly")
        item.setToolTip(0, "已爆炸" if view.active else "已解除爆炸（右鍵可再爆炸）")
        if not view.active:
            item.setForeground(0, _GREY)
        for step in view.steps:
            members = "、".join(names.get(c, "?") for c in step.components)
            self._item(item, KIND_XSTEP, step.id, f"{step.name}（{members}）", "distance")

    def _routing_items(self, root: QTreeWidgetItem, assembly: Assembly) -> None:
        """電氣佈線 folder: 佈線N with its 電線 and 線夾, then the wires that follow no route."""
        routing = assembly.routing
        if routing.is_empty():
            return
        result = get_routing_result(self.controller.document)
        folder = self._item(root, KIND_ROUTING, "", "電氣佈線", "assembly")
        placed: set[str] = set()
        names = {c.id: c.name for c in assembly.components}
        for route in routing.routes:
            rr = result.routes.get(route.id)
            item = self._item(folder, KIND_ROUTE, route.id, route.name, "sweep_boss")
            if route.suppressed:
                item.setForeground(0, _GREY)
                item.setText(0, f"{route.name}（抑制）")
            elif rr is not None and rr.error:
                item.setForeground(0, _RED)
                item.setToolTip(0, rr.error)
            elif rr is not None and rr.path is not None:
                item.setToolTip(0, f"長度 {rr.path.length:.1f} mm，直徑 {rr.diameter:.2f} mm")
            wire_ids: list[str] = []
            for group in (rr.piece_wires if rr is not None else []):
                for wire_id in group:
                    if wire_id not in wire_ids:
                        wire_ids.append(wire_id)
            for wire_id in wire_ids:
                wire = next((w for w in routing.wires if w.id == wire_id), None)
                if wire is not None:
                    self._wire_item(item, wire, result, names)
                    placed.add(wire_id)
            for node in route.nodes:
                if node.kind == "rpoint" and node.component in names:
                    self._item(item, KIND_CLIP, node.component or "", f"線夾：{names[node.component]}", "point")
        loose = [w for w in routing.wires if w.id not in placed]
        if loose:
            parent = self._item(folder, KIND_ROUTING, "loose", "未佈線的電線", "assembly")
            for wire in loose:
                self._wire_item(parent, wire, result, names)

    def _wire_item(self, parent: QTreeWidgetItem, wire, result, names: dict[str, str]) -> QTreeWidgetItem:  # type: ignore[no-untyped-def]
        wr = result.wires.get(wire.id)
        length = f" {wr.length:.1f} mm" if wr is not None and wr.ok else ""
        text = f"電線 {wire.number}（{wire.spec}）{names.get(wire.start.component, '?')}.{wire.start.pin} → "                f"{names.get(wire.end.component, '?')}.{wire.end.pin}{length}"
        item = self._item(parent, KIND_WIRE, wire.id, text, "distance")
        if wr is not None and not wr.ok:
            item.setForeground(0, _RED)
            item.setToolTip(0, wr.error)
        return item

    def _item(self, parent: QTreeWidgetItem | None, kind: str, value: str, text: str, icon_name: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent if parent is not None else self.invisibleRootItem(), [text])
        item.setData(0, KIND_ROLE, kind)
        item.setData(0, VALUE_ROLE, value)
        item.setIcon(0, icon(icon_name))
        return item

    def _restore(self, key: tuple[str, str] | None) -> None:
        if key is None:
            return
        for item in self._all_items():
            if (item.data(0, KIND_ROLE), item.data(0, VALUE_ROLE) or "") == key:
                item.setSelected(True)
                self.setCurrentItem(item)
                return

    def _all_items(self) -> list[QTreeWidgetItem]:
        items: list[QTreeWidgetItem] = []

        def walk(parent: QTreeWidgetItem) -> None:
            for i in range(parent.childCount()):
                child = parent.child(i)
                items.append(child)
                walk(child)

        walk(self.invisibleRootItem())
        return items

    # -- reading ----------------------------------------------------------------------------

    def labels(self) -> list[str]:
        """Item texts, top to bottom (indented by depth with two spaces)."""
        out: list[str] = []

        def walk(parent: QTreeWidgetItem, depth: int) -> None:
            for i in range(parent.childCount()):
                child = parent.child(i)
                out.append("  " * depth + child.text(0))
                walk(child, depth + 1)

        walk(self.invisibleRootItem(), 0)
        return out

    def chosen(self) -> tuple[str, str] | None:
        item = self.currentItem()
        if item is None:
            return None
        return item.data(0, KIND_ROLE), item.data(0, VALUE_ROLE) or ""

    def select_route(self, route_id: str) -> None:
        self._blocked = True
        try:
            self.clearSelection()
            self._restore((KIND_ROUTE, route_id))
        finally:
            self._blocked = False

    def select_item(self, kind: str, value: str) -> None:
        """Select one tree item without announcing it (the 3D view already did)."""
        self._blocked = True
        try:
            self.clearSelection()
            self._restore((kind, value))
            item = self.currentItem()
            parent = item.parent() if item is not None else None
            if parent is not None:
                parent.setExpanded(True)
        finally:
            self._blocked = False

    def select_component(self, component_id: str | None) -> None:
        self._blocked = True
        try:
            self.clearSelection()
            if component_id is not None:
                self._restore((KIND_COMPONENT, component_id))
        finally:
            self._blocked = False

    def _emit_chosen(self) -> None:
        if self._blocked:
            return
        key = self.chosen()
        if key is not None:
            self.item_chosen.emit(*key)

    def _double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        kind, value = item.data(0, KIND_ROLE), item.data(0, VALUE_ROLE) or ""
        if kind == KIND_MATE:
            self.edit_mate_requested.emit(value)
        elif kind == KIND_COMPONENT:
            self.open_part_requested.emit(value)
        elif kind == KIND_ROUTE:
            self.edit_route_requested.emit(value)
        elif kind == KIND_WIRE:
            self.edit_wires_requested.emit()
        elif kind == KIND_EXPLODE:
            self.edit_explode_requested.emit("")
        elif kind == KIND_XSTEP:
            self.edit_explode_requested.emit(value)
        elif kind == KIND_AFEATURE:
            self.edit_feature_requested.emit(value)
        elif kind == KIND_PATTERN:
            self.edit_pattern_requested.emit(value)
        elif kind == KIND_EDIT_FEATURE:
            component_id, _, feature_id = value.partition(":")
            self.edit_feature_in_context_requested.emit(component_id, feature_id)

    def set_editing(self, component_id: str, features: list[tuple[str, str, str]] | None) -> None:
        """Show (or, with ``None``, stop showing) the features of the part edited in context under its component."""
        if features is None:
            if self.editing.pop(component_id, None) is None:
                return
        elif self.editing.get(component_id) == features:
            return
        else:
            self.editing[component_id] = features
        self.rebuild()

    # -- context menu -----------------------------------------------------------------------

    def _context_menu(self, pos: QPoint) -> None:
        item = self.itemAt(pos)
        if item is None:
            return
        self.setCurrentItem(item)
        menu = self.build_menu(item.data(0, KIND_ROLE), item.data(0, VALUE_ROLE) or "")
        if menu is not None:
            menu.exec(self.viewport().mapToGlobal(pos))

    def build_menu(self, kind: str, value: str) -> QMenu | None:
        """The right-click menu of an item (separate so tests can inspect it)."""
        menu = QMenu(self)
        assembly: Assembly = self.controller.assembly
        if kind == KIND_COMPONENT:
            component = assembly.component(value)
            sub = component.part_path.lower().endswith(ASSEMBLY_SUFFIX)
            menu.addAction("開啟子組合件" if sub else "開啟零件", lambda: self.open_part_requested.emit(value))
            if not sub:
                menu.addAction("編輯零件", lambda: self.edit_context_requested.emit(value))
            if self.controller.document.runtime.get("lightweight") and value not in self.controller.document.runtime.get("resolved", ()):
                menu.addAction("還原（完整載入）", lambda: self.resolve_requested.emit(value))
            menu.addAction("浮動" if component.fixed else "固定", lambda: self.act_toggle_fixed(value))
            if sub:
                menu.addAction(
                    "設為剛性子組合件" if component.flexible else "設為彈性子組合件",
                    lambda: self.act_toggle_flexible(value),
                )
                if not component.flexible:
                    from shincad.assembly.library import SPEEDPAK

                    menu.addAction("建立 SpeedPak（簡化外表面）", lambda: self.speedpak_requested.emit("build", value))
                    if component.config == SPEEDPAK:
                        menu.addAction("改用完整模型", lambda: self.speedpak_requested.emit("full", value))
                    else:
                        menu.addAction("使用 SpeedPak", lambda: self.speedpak_requested.emit("use", value))
            self._add_configuration_menu(menu, component)
            self._add_display_menu(menu, component)
            menu.addAction("解除抑制" if component.suppressed else "抑制", lambda: self.act_toggle_suppressed(value))
            if not sub:
                menu.addAction("智慧型扣件…", lambda: self.smart_fasteners_requested.emit(value))
            menu.addAction("重新命名…", lambda: self.act_rename(value))
            menu.addSeparator()
            menu.addAction("刪除", lambda: self.act_delete_component(value))
        elif kind == KIND_MATE:
            mate = assembly.mate(value)
            menu.addAction("編輯結合", lambda: self.edit_mate_requested.emit(value))
            menu.addAction("解除抑制" if mate.suppressed else "抑制", lambda: self.act_toggle_mate(value))
            menu.addSeparator()
            menu.addAction("刪除", lambda: self.act_delete_mate(value))
        elif kind == KIND_MOTOR:
            menu.addAction("刪除", lambda: self.controller.execute("motor_delete", {"motor_id": value}))
        elif kind == KIND_ROUTE:
            route = assembly.routing.route(value)
            menu.addAction("編輯佈線", lambda: self.edit_route_requested.emit(value))
            menu.addAction("解除抑制" if route.suppressed else "抑制", lambda: self.act_toggle_route(value))
            menu.addSeparator()
            menu.addAction("刪除", lambda: self.controller.execute("route_delete", {"route_id": value}))
        elif kind == KIND_EXPLODE:
            active = assembly.explode.active
            menu.addAction("編輯爆炸視圖", lambda: self.edit_explode_requested.emit(""))
            menu.addAction("解除爆炸" if active else "爆炸", lambda: self.controller.execute("explode_toggle", {}))
            menu.addAction("動畫解除爆炸" if active else "動畫爆炸", lambda: self.animate_explode_requested.emit(not active))
            menu.addSeparator()
            menu.addAction("刪除", lambda: self.controller.execute("explode_clear", {}))
        elif kind == KIND_XSTEP:
            menu.addAction("編輯", lambda: self.edit_explode_requested.emit(value))
            menu.addAction("刪除", lambda: self.controller.execute("explode_step_delete", {"step_id": value}))
        elif kind == KIND_AFEATURE:
            feature = assembly.feature(value)
            menu.addAction("編輯特徵", lambda: self.edit_feature_requested.emit(value))
            menu.addAction(
                "解除抑制" if feature.suppressed else "抑制",
                lambda: self.controller.execute("assembly_feature_suppress", {"feature_id": value, "suppressed": not feature.suppressed}),
            )
            menu.addSeparator()
            menu.addAction("刪除", lambda: self.controller.execute("assembly_feature_delete", {"feature_id": value}))
        elif kind == KIND_PATTERN:
            menu.addAction("編輯排列", lambda: self.edit_pattern_requested.emit(value))
            menu.addSeparator()
            menu.addAction("刪除（複製品一併刪除）", lambda: self.controller.execute("component_pattern_delete", {"pattern_id": value}))
        elif kind == KIND_CURVE:
            menu.addAction("刪除曲線", lambda: self.controller.execute("assembly_curve_delete", {"curve_id": value}))
        elif kind == KIND_WIRE:
            menu.addAction("電線指派…", self.edit_wires_requested.emit)
            menu.addAction("刪除", lambda: self.controller.execute("wire_delete", {"wire_id": value}))
        elif kind == KIND_ROOT:
            menu.addAction("插入新零件…", self.new_part_requested.emit)
            menu.addAction("外部參考…", self.ext_refs_requested.emit)
        else:
            return None
        return menu

    def _add_configuration_menu(self, menu: QMenu, component) -> None:  # type: ignore[no-untyped-def]
        """「組態」 submenu: which configuration of the part file the component uses (only parts with several)."""
        if component.part_path.lower().endswith(ASSEMBLY_SUFFIX):
            return
        names = library.configurations(component.part_path)
        if len(names) < 2:
            return
        submenu = menu.addMenu("組態")
        for name, text in (("", "零件檔存檔時的組態"), *((n, n) for n in names)):
            action = submenu.addAction(text, lambda n=name: self.act_set_configuration(component.id, n))
            action.setCheckable(True)
            action.setChecked(name == component.config)

    #: 變更透明度: the opacity choices (value, label).
    OPACITIES = ((1.0, "不透明"), (0.75, "75%"), (0.5, "50%"), (0.25, "25%"))

    def _add_display_menu(self, menu: QMenu, component) -> None:  # type: ignore[no-untyped-def]
        """隱藏／顯示 and 變更透明度 (the active 顯示狀態 holds both; they change nothing in mates or BOM)."""
        look = asm_configs.display_effective(self.controller.assembly).get(component.id, {})
        hidden = bool(look.get("hidden"))
        menu.addAction("顯示" if hidden else "隱藏", lambda: self.act_set_hidden(component.id, not hidden))
        submenu = menu.addMenu("變更透明度")
        current = look.get("opacity")
        current = 1.0 if current is None else float(current)
        for value, text in self.OPACITIES:
            action = submenu.addAction(text, lambda v=value: self.act_set_opacity(component.id, v))
            action.setCheckable(True)
            action.setChecked(abs(value - current) < 1e-6)

    def act_set_hidden(self, component_id: str, hidden: bool) -> None:
        self.controller.execute("display_state_set", {"component_ids": [component_id], "hidden": hidden})

    def act_set_opacity(self, component_id: str, opacity: float) -> None:
        self.controller.execute("display_state_set", {"component_ids": [component_id], "opacity": opacity})

    def act_set_configuration(self, component_id: str, config: str) -> None:
        self.controller.execute("component_config_set", {"component_id": component_id, "config": config})

    # -- actions (also used by tests) ---------------------------------------------------------

    def act_toggle_fixed(self, component_id: str) -> None:
        fixed = self.controller.assembly.component(component_id).fixed
        self.controller.execute("component_float" if fixed else "component_fix", {"component_id": component_id})

    def act_toggle_flexible(self, component_id: str) -> None:
        flexible = self.controller.assembly.component(component_id).flexible
        self.controller.execute("component_flexible", {"component_id": component_id, "flexible": not flexible})

    def act_toggle_suppressed(self, component_id: str) -> None:
        suppressed = self.controller.assembly.component(component_id).suppressed
        self.controller.execute("component_suppress", {"component_id": component_id, "suppressed": not suppressed})

    def act_toggle_mate(self, mate_id: str) -> None:
        suppressed = self.controller.assembly.mate(mate_id).suppressed
        self.controller.execute("mate_suppress", {"mate_id": mate_id, "suppressed": not suppressed})

    def act_toggle_route(self, route_id: str) -> None:
        suppressed = self.controller.assembly.routing.route(route_id).suppressed
        self.controller.execute("route_suppress", {"route_id": route_id, "suppressed": not suppressed})

    def act_delete_component(self, component_id: str) -> None:
        self.controller.execute("component_delete", {"component_id": component_id})

    def act_delete_mate(self, mate_id: str) -> None:
        self.controller.execute("mate_delete", {"mate_id": mate_id})

    def act_rename(self, component_id: str) -> None:
        current = self.controller.assembly.component(component_id).name
        text, ok = QInputDialog.getText(self, "重新命名", "零組件名稱：", text=current)
        if ok and text.strip():
            self.controller.execute("component_rename", {"component_id": component_id, "name": text})

    def mate_label(self, mate_id: str) -> str:
        mate = self.controller.assembly.mate(mate_id)
        return f"{mate.name}（{MATE_LABELS[mate.type]}）"
