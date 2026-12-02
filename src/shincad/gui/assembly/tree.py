"""FeatureManager of an assembly: origin and planes, components, and the 結合 folder with the mates."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QInputDialog, QMenu, QTreeWidget, QTreeWidgetItem, QWidget

from shincad.assembly.model import MATE_LABELS, Assembly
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

MATE_ICONS = {
    "coincident": "coincident",
    "parallel": "parallel",
    "perpendicular": "perpendicular",
    "tangent": "tangent",
    "concentric": "concentric",
    "distance": "distance",
    "angle": "angle",
    "lock": "fixed",
}
_PLANES = (("top", "上視基準面", "plane_top"), ("front", "前視基準面", "plane_front"), ("right", "右視基準面", "plane_right"))
_GREY = QBrush(QColor(140, 140, 140))
_RED = QBrush(QColor(200, 30, 30))


def component_prefix(fixed: bool, dof: int, solved: bool) -> str:
    """SolidWorks marks fixed components 「(f)」 and under-defined ones 「(-)」."""
    if fixed:
        return "(f) "
    return "(-) " if dof > 0 or not solved else ""


class AssemblyTree(QTreeWidget):
    """Shows the controller's assembly; edits go through its commands."""

    #: A tree item was chosen: (kind, id).
    item_chosen = Signal(str, str)
    #: Context-menu requests.
    open_part_requested = Signal(str)
    edit_mate_requested = Signal(str)

    def __init__(self, controller: AssemblyController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setHeaderHidden(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.itemSelectionChanged.connect(self._emit_chosen)
        self.itemDoubleClicked.connect(self._double_clicked)
        self._blocked = False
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
                state = status.components.get(component.id)
                prefix = component_prefix(component.fixed, state.dof if state else 0, status.solved)
                label = f"{prefix}{component.name}"
                item = self._item(root, KIND_COMPONENT, component.id, label, "part")
                if component.suppressed:
                    item.setForeground(0, _GREY)
                    item.setIcon(0, faded_icon("part"))
                    item.setText(0, f"{component.name}（抑制）")
                elif state is not None and state.state == "error":
                    item.setForeground(0, _RED)
                    item.setIcon(0, overlay_icon("part", "status_error"))
                    item.setToolTip(0, state.message)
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
            for motor in assembly.motors:
                self._item(root, KIND_MOTOR, motor.id, motor.name, "motor")
            self.expandAll()
            self._restore(keep)
        finally:
            self._blocked = False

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
            menu.addAction("開啟零件", lambda: self.open_part_requested.emit(value))
            menu.addAction("浮動" if component.fixed else "固定", lambda: self.act_toggle_fixed(value))
            menu.addAction("解除抑制" if component.suppressed else "抑制", lambda: self.act_toggle_suppressed(value))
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
        else:
            return None
        return menu

    # -- actions (also used by tests) ---------------------------------------------------------

    def act_toggle_fixed(self, component_id: str) -> None:
        fixed = self.controller.assembly.component(component_id).fixed
        self.controller.execute("component_float" if fixed else "component_fix", {"component_id": component_id})

    def act_toggle_suppressed(self, component_id: str) -> None:
        suppressed = self.controller.assembly.component(component_id).suppressed
        self.controller.execute("component_suppress", {"component_id": component_id, "suppressed": not suppressed})

    def act_toggle_mate(self, mate_id: str) -> None:
        suppressed = self.controller.assembly.mate(mate_id).suppressed
        self.controller.execute("mate_suppress", {"mate_id": mate_id, "suppressed": not suppressed})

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
