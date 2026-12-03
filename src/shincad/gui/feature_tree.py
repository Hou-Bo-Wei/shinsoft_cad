"""Feature tree dock widget: part, datum items, features and the rollback bar."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QKeyEvent, QPixmap
from PySide6.QtWidgets import QInputDialog, QMenu, QTreeWidget, QTreeWidgetItem, QWidget

from shincad.core.features import get_feature_type
from shincad.core.sheetmetal_features import part_settings
from shincad.kernel.bodies import body_reference, list_bodies
from shincad.gui.document_controller import DocumentController
from shincad.gui.icons import faded_icon, icon, overlay_icon
from shincad.gui import mold_ui, sheetmetal_ui, shape_ui
from shincad.gui.surface_ui import SURFACE_FEATURE_ICONS
from shincad.kernel.surfaces import list_surface_bodies, surface_reference

KIND_ROLE = int(Qt.ItemDataRole.UserRole)
VALUE_ROLE = KIND_ROLE + 1

KIND_PART = "part"
KIND_ORIGIN = "origin"
KIND_PLANE = "plane"
KIND_FEATURE = "feature"
KIND_ROLLBACK = "rollback"
KIND_FLAT = "flat_pattern"
KIND_MATERIAL = "material"
KIND_BODIES = "bodies_folder"  # the 實體 folder of a multibody part
KIND_BODY = "body"  # one body in it (value = its index in the part's shape)
KIND_SURFACES = "surfaces_folder"  # the 曲面實體 folder (Wave AD)
KIND_SURFACE = "surface"  # one surface body in it (value = its index among the part's surface bodies)
KIND_CUTLIST = "cutlist_folder"  # the 除料清單 folder of a weldment (Wave AC)
KIND_CUTLIST_ROW = "cutlist_row"  # one row in it (value = the row's 項次)

#: Fixed datum items; the plane names are the ones the sketch plane API uses.
DATUM_ITEMS = (
    (KIND_ORIGIN, "", "原點"),
    (KIND_PLANE, "top", "上視基準面"),
    (KIND_PLANE, "front", "前視基準面"),
    (KIND_PLANE, "right", "右視基準面"),
)
ROLLBACK_TEXT = "— 回溯控制棒 —"

_GREY = QBrush(QColor(140, 140, 140))
_RED = QBrush(QColor(200, 30, 30))

Key = tuple[str, str]

#: Reference geometry feature types: they can be shown and hidden like the datum items.
REFERENCE_TYPES = ("ref_plane", "ref_axis")

_ICON_SIZE = 16

#: Icon of each datum item of the tree (kind, value) -> icon name.
_DATUM_ICONS = {
    (KIND_ORIGIN, ""): "origin",
    (KIND_PLANE, "top"): "plane_top",
    (KIND_PLANE, "front"): "plane_front",
    (KIND_PLANE, "right"): "plane_right",
}


#: Icons of the wave AB feature types (imported bodies, multibody editing, direct face editing).
BODY_FEATURE_ICONS = {
    "imported_body": "import_body",
    "combine": "body_combine",
    "split_body": "body_split",
    "move_body": "body_move",
    "delete_body": "body_delete",
    "move_face": "face_move",
    "offset_face": "face_offset",
    "delete_face": "face_delete",
    **SURFACE_FEATURE_ICONS,
    **sheetmetal_ui.FEATURE_ICONS,
    **mold_ui.FEATURE_ICONS,
    **shape_ui.FEATURE_ICONS,
    "sketch3d": "sketch3d",
    "structural_member": "structural_member",
    "weld_trim": "weld_trim",
    "end_cap": "end_cap",
    "gusset": "gusset",
}


def feature_icon_name(type_name: str, params: dict | None = None) -> str:
    """Icon name of a feature type ('' for types without an icon)."""
    cut = (params or {}).get("mode") == "cut"
    if type_name == "forming_tool":
        return "forming_" + str((params or {}).get("tool", "dimple"))
    if type_name == "extrude":
        return "extrude_cut" if cut else "extrude_boss"
    if type_name == "revolve":
        return "revolve_cut" if cut else "revolve_boss"
    if type_name == "sweep":
        return "sweep_cut" if cut else "sweep_boss"
    if type_name == "loft":
        return "loft_cut" if cut else "loft_boss"
    return {
        "linear_pattern": "pattern_linear",
        "circular_pattern": "pattern_circular",
        "curve_pattern": "pattern_curve",
        "sketch_pattern": "pattern_sketch",
        "rib": "rib",
        "dome": "dome",
        "mirror": "mirror",
        "sheet_metal": "sheet_metal",
        "base_flange": "base_flange",
        "edge_flange": "edge_flange",
        "sketched_bend": "sketched_bend",
        "miter_flange": "miter_flange",
        "hem": "hem",
        "closed_corner": "closed_corner",
        "sketch": "sketch",
        "ref_plane": "ref_plane",
        "ref_axis": "ref_axis",
        "cpoint": "point",
        "rpoint": "point",
        "fillet": "fillet",
        "chamfer": "chamfer",
        "hole": "hole",
        "shell": "shell",
        "draft": "draft",
    }.get(type_name) or BODY_FEATURE_ICONS.get(type_name) or {"cosmetic_thread": "cosmetic_thread", "thread": "thread", "replace_face": "face_replace"}.get(type_name, "")


def blank_icon() -> QIcon:
    """Transparent icon: keeps rows aligned with the ones that have icons."""
    pixmap = QPixmap(_ICON_SIZE, _ICON_SIZE)
    pixmap.fill(Qt.GlobalColor.transparent)
    return QIcon(pixmap)


def datum_icon(kind: str, name: str = "", hidden: bool = False) -> QIcon:
    """Icon of a datum item or reference feature; faded when the item is hidden."""
    icon_name = _DATUM_ICONS.get((kind, name)) or {"ref_plane": "ref_plane", "ref_axis": "ref_axis"}.get(kind, "")
    if not icon_name:
        return blank_icon()
    return faded_icon(icon_name) if hidden else icon(icon_name)


def _ask_name(parent: QWidget, current: str) -> str | None:
    text, ok = QInputDialog.getText(parent, "重新命名", "特徵名稱：", text=current)
    return text if ok else None


def type_label(type_name: str, params: dict | None = None) -> str:
    """Display label of a feature type (extrudes, revolves, sweeps and lofts depend on their ``mode``)."""
    try:
        return get_feature_type(type_name).display_label(params)
    except KeyError:
        return type_name


def _key_of(item: QTreeWidgetItem | None) -> Key | None:
    if item is None:
        return None
    return (item.data(0, KIND_ROLE), item.data(0, VALUE_ROLE) or "")


class FeatureTree(QTreeWidget):
    """Shows the controller's part; every edit goes through controller commands."""

    #: Current item changed (use the ``selected_*`` accessors).
    selection_changed = Signal()
    #: User asked to edit a feature (menu 編輯特徵); argument is the feature id.
    edit_requested = Signal(str)
    #: User asked to edit a sketch feature's geometry (menu 編輯草圖); the feature id.
    edit_sketch_requested = Signal(str)
    #: 草圖 on a plane of the tree (right-click): the Pick kind ("datum_plane" / "ref_plane") and its key.
    sketch_on_plane_requested = Signal(str, str)
    #: User double-clicked a feature: show its dimensions in the graphics area (as SolidWorks does).
    dimensions_requested = Signal(str)
    #: The 平板型式 item was double-clicked or its menu asked to switch between folded and flat.
    flat_pattern_requested = Signal()
    #: The 平板型式 menu asked for the DXF export.
    flat_export_requested = Signal()
    #: User asked to edit the part's material (double-click or menu on the 材質 item).
    material_requested = Signal()
    #: The 除料清單 folder was double-clicked or its menu asked to show the table.
    cutlist_requested = Signal()
    #: The 除料清單 menu asked for the CSV export.
    cutlist_export_requested = Signal()

    def __init__(self, controller: DocumentController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setHeaderHidden(True)
        self.setIconSize(QSize(20, 20))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu_requested)
        self.currentItemChanged.connect(lambda *_: self.selection_changed.emit())
        self.itemDoubleClicked.connect(self._on_double_clicked)
        controller.changed.connect(self.refresh)
        controller.view_changed.connect(self.refresh)
        self.refresh()

    # -- content -------------------------------------------------------------------

    def refresh(self) -> None:
        """Rebuild the items from the document, keeping the selection if it still exists."""
        before = _key_of(self.currentItem())
        self.blockSignals(True)
        self.clear()
        part = self.controller.part
        if part is not None:
            self._fill(part)
        target = next((item for item in self._items() if _key_of(item) == before), None)
        self.setCurrentItem(target)
        self.blockSignals(False)
        if _key_of(self.currentItem()) != before:
            self.selection_changed.emit()

    def _fill(self, part) -> None:  # type: ignore[no-untyped-def]
        multi = part.configs.multi  # SolidWorks shows the active configuration next to the part name
        root = QTreeWidgetItem(self, [f"{part.name} <{part.configs.active}>" if multi else part.name])
        root.setData(0, KIND_ROLE, KIND_PART)
        root.setIcon(0, icon("part"))
        document = self.controller.document
        for kind, value, text in DATUM_ITEMS:
            item = QTreeWidgetItem(root, [text])
            item.setData(0, KIND_ROLE, kind)
            item.setData(0, VALUE_ROLE, value)
            hidden = document.is_hidden(value or "origin")
            item.setIcon(0, datum_icon(kind, value, hidden))
            if hidden:
                item.setForeground(0, _GREY)
        self._add_material(root, part)
        self._add_bodies(root, part)
        self._add_surface_bodies(root, part)
        self._add_cutlist(root, part)
        for index, feature in enumerate(part.features):
            if part.rollback is not None and index == part.rollback:
                self._add_rollback_marker(root)
            self._add_feature(root, part, feature)
        self._add_flat_pattern(root, part)
        root.setExpanded(True)

    def _add_flat_pattern(self, root: QTreeWidgetItem, part) -> None:  # type: ignore[no-untyped-def]
        """SolidWorks' 平板型式 item, at the end of a sheet-metal part's tree (not a feature record)."""
        if part.shape is None or part_settings(part) is None:
            return
        flat = self.controller.flat_mode
        item = QTreeWidgetItem(root, ["平板型式" + ("（已展平）" if flat else "")])
        item.setData(0, KIND_ROLE, KIND_FLAT)
        item.setIcon(0, icon("flatten"))
        item.setToolTip(0, "按兩下展平／摺疊；按右鍵可匯出 DXF")

    def _add_material(self, root: QTreeWidgetItem, part) -> None:  # type: ignore[no-untyped-def]
        name = part.material.get("name") if part.material else None
        item = QTreeWidgetItem(root, [f"材質 <{name or '未指定'}>"])
        item.setData(0, KIND_ROLE, KIND_MATERIAL)
        item.setIcon(0, icon("material"))
        item.setToolTip(0, "按兩下或按右鍵編輯材質")
        if name is None:
            item.setForeground(0, _GREY)

    def _add_bodies(self, root: QTreeWidgetItem, part) -> None:  # type: ignore[no-untyped-def]
        """SolidWorks' 實體 folder; shown once the part has more than one body."""
        bodies = list_bodies(part.shape)
        if len(bodies) < 2:
            return
        folder = QTreeWidgetItem(root, [f"實體({len(bodies)})"])
        folder.setData(0, KIND_ROLE, KIND_BODIES)
        folder.setIcon(0, icon("bodies"))
        folder.setToolTip(0, "零件裡的所有本體；點選本體可在組合、分割、移動等表單中使用")
        for info in bodies:
            item = QTreeWidgetItem(folder, [f"本體{info.index + 1}（{info.volume:.0f} mm³）"])
            item.setData(0, KIND_ROLE, KIND_BODY)
            item.setData(0, VALUE_ROLE, str(info.index))
            item.setIcon(0, icon("body"))
        folder.setExpanded(True)

    def _add_surface_bodies(self, root: QTreeWidgetItem, part) -> None:  # type: ignore[no-untyped-def]
        """SolidWorks' 曲面實體 folder; shown as soon as the part has a surface body."""
        infos = list_surface_bodies(part.shape)
        if not infos:
            return
        folder = QTreeWidgetItem(root, [f"曲面實體({len(infos)})"])
        folder.setData(0, KIND_ROLE, KIND_SURFACES)
        folder.setIcon(0, icon("surfaces"))
        folder.setToolTip(0, "零件裡的所有曲面實體；點選曲面實體可在修剪、縫織、加厚等表單中使用")
        for info in infos:
            state = "（封閉）" if info.closed else ""
            item = QTreeWidgetItem(folder, [f"曲面實體{info.index + 1}（{info.area:.0f} mm²）{state}"])
            item.setData(0, KIND_ROLE, KIND_SURFACE)
            item.setData(0, VALUE_ROLE, str(info.index))
            item.setIcon(0, icon("surface"))
        folder.setExpanded(True)

    def _add_cutlist(self, root: QTreeWidgetItem, part) -> None:  # type: ignore[no-untyped-def]
        """SolidWorks' 除料清單 folder of a weldment: one row per group of identical members."""
        from shincad.core.cutlist import cut_list

        try:
            rows = cut_list(part)
        except Exception:  # noqa: BLE001  (a list that cannot be made must not break the tree)
            rows = []
        if not rows:
            return
        folder = QTreeWidgetItem(root, [f"除料清單({sum(r.quantity for r in rows)})"])
        folder.setData(0, KIND_ROLE, KIND_CUTLIST)
        folder.setIcon(0, icon("cutlist"))
        folder.setToolTip(0, "熔接件的構件，相同的合併成一列；按兩下開啟表格，按右鍵可匯出 CSV")
        for row in rows:
            item = QTreeWidgetItem(folder, [f"{row.name}  {row.description}  L={row.length:g}"])
            item.setData(0, KIND_ROLE, KIND_CUTLIST_ROW)
            item.setData(0, VALUE_ROLE, str(row.item))
            item.setIcon(0, icon("body"))
        folder.setExpanded(True)

    def _add_rollback_marker(self, root: QTreeWidgetItem) -> None:
        marker = QTreeWidgetItem(root, [ROLLBACK_TEXT])
        marker.setData(0, KIND_ROLE, KIND_ROLLBACK)
        marker.setIcon(0, icon("rollback"))
        marker.setForeground(0, _GREY)

    def _add_feature(self, root: QTreeWidgetItem, part, feature) -> None:  # type: ignore[no-untyped-def]
        label = type_label(feature.type, feature.params)
        text = f"{feature.name}（{label}）"
        status = part.statuses.get(feature.id)
        state = status.state if status is not None else "ok"
        tooltip = f"{label}：{feature.name}"
        if state == "suppressed":
            text += " （已壓縮）"
        item = QTreeWidgetItem(root, [text])
        item.setData(0, KIND_ROLE, KIND_FEATURE)
        item.setData(0, VALUE_ROLE, feature.id)
        base = feature_icon_name(feature.type, feature.params)
        item.setIcon(0, icon(base) if base else blank_icon())
        if feature.type in REFERENCE_TYPES:
            hidden = self.feature_hidden(feature.id)
            item.setIcon(0, datum_icon(feature.type, "", hidden))
            if hidden:
                item.setForeground(0, _GREY)
        if state in ("suppressed", "rolled_back"):
            item.setForeground(0, _GREY)
            if base:
                item.setIcon(0, overlay_icon(base, "status_suppressed") if state == "suppressed" else faded_icon(base))
        elif state == "error":
            item.setIcon(0, overlay_icon(base, "status_error") if base else icon("status_error"))
            item.setForeground(0, _RED)
            tooltip = f"重建失敗：{status.message}"
        item.setToolTip(0, tooltip)

    def feature_hidden(self, feature_id: str) -> bool:
        """True when a reference plane/axis is hidden (itself or with all reference geometry)."""
        document = self.controller.document
        return document.is_hidden(feature_id) or document.is_hidden("reference")

    def _items(self) -> list[QTreeWidgetItem]:
        root = self.topLevelItem(0)
        if root is None:
            return []
        return [root] + [root.child(i) for i in range(root.childCount())]

    def labels(self) -> list[str]:
        """Texts of the part item followed by its children, for tests and tooling."""
        return [item.text(0) for item in self._items()]

    def item_for_feature(self, feature_id: str) -> QTreeWidgetItem | None:
        return next((i for i in self._items() if _key_of(i) == (KIND_FEATURE, feature_id)), None)

    # -- selection -------------------------------------------------------------------

    def selected_feature_id(self) -> str | None:
        key = _key_of(self.currentItem())
        return key[1] if key is not None and key[0] == KIND_FEATURE else None

    def item_for_key(self, key: Key) -> QTreeWidgetItem | None:
        """Tree item of ``(kind, value)`` (datum item or feature), else None."""
        found = next((i for i in self._items() if _key_of(i) == key), None)
        if found is not None or key is None or key[0] not in (KIND_BODY, KIND_SURFACE):
            return found
        folder_kind = KIND_BODIES if key[0] == KIND_BODY else KIND_SURFACES
        folder = next((i for i in self._items() if _key_of(i) == (folder_kind, "")), None)
        children = [folder.child(n) for n in range(folder.childCount())] if folder is not None else []
        return next((c for c in children if _key_of(c) == key), None)

    def selected_key(self) -> Key | None:
        return _key_of(self.currentItem())

    def selected_plane(self) -> str | None:
        """Name of the selected datum plane ("top" / "front" / "right"), else None."""
        key = _key_of(self.currentItem())
        return key[1] if key is not None and key[0] == KIND_PLANE else None

    def selected_feature(self):  # type: ignore[no-untyped-def]
        part = self.controller.part
        feature_id = self.selected_feature_id()
        if part is None or feature_id is None:
            return None
        try:
            return part.find(feature_id)
        except KeyError:
            return None

    def select_feature(self, feature_id: str) -> bool:
        item = self.item_for_feature(feature_id)
        if item is None:
            return False
        self.setCurrentItem(item)
        return True

    # -- commands ----------------------------------------------------------------------

    def _run(self, command: str, **params) -> bool:  # type: ignore[no-untyped-def]
        part_id = self.controller.part_id
        if part_id is None:
            return False
        return self.controller.execute(command, {"part_id": part_id, **params}).ok

    def act_delete(self, feature_id: str) -> bool:
        return self._run("feature_delete", feature_id=feature_id)

    def act_delete_body(self, index: int, *, keep: bool) -> bool:
        """Add a 刪除／保留本體 feature for body ``index`` of the part."""
        part = self.controller.part
        if part is None or part.shape is None:
            return False
        reference = body_reference(part.shape, index)
        result = self.controller.execute(
            "feature_add",
            {"part_id": part.id, "type": "delete_body", "params": {"bodies": [reference], "keep": keep}},
        )
        return result.ok

    def act_delete_surface(self, index: int) -> bool:
        """Add a 刪除曲面實體 feature for surface body ``index`` of the part."""
        part = self.controller.part
        if part is None or part.shape is None:
            return False
        reference = surface_reference(part.shape, index)
        result = self.controller.execute(
            "feature_add", {"part_id": part.id, "type": "delete_surface", "params": {"surfaces": [reference]}}
        )
        return result.ok

    def act_set_suppressed(self, feature_id: str, suppressed: bool) -> bool:
        return self._run("feature_suppress", feature_id=feature_id, suppressed=suppressed)

    def act_move(self, feature_id: str, delta: int) -> bool:
        part = self.controller.part
        if part is None:
            return False
        index = part.index_of(feature_id) + delta
        if not 0 <= index < len(part.features):
            return False
        return self._run("feature_move", feature_id=feature_id, index=index)

    def act_rollback_to(self, feature_id: str) -> bool:
        """Roll back so that ``feature_id`` is the last active feature."""
        part = self.controller.part
        if part is None:
            return False
        return self._run("rollback_set", index=part.index_of(feature_id) + 1)

    def act_rollback_end(self) -> bool:
        return self._run("rollback_set", index=None)

    def act_set_visible(self, item: str, visible: bool) -> bool:
        """Show or hide a datum item ("origin", a plane name) or a reference feature id."""
        return self.controller.execute("datum_visibility_set", {"item": item, "visible": visible}).ok

    def act_rename(self, feature_id: str, name: str) -> bool:
        return self._run("feature_edit", feature_id=feature_id, name=name)

    def _rename_interactively(self, feature_id: str) -> None:
        part = self.controller.part
        if part is None:
            return
        new_name = _ask_name(self, part.find(feature_id).name)
        if new_name is not None and new_name.strip():
            self.act_rename(feature_id, new_name)

    # -- interaction ----------------------------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Delete:
            feature_id = self.selected_feature_id()
            if feature_id is not None:
                self.act_delete(feature_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        """Double-click shows the feature's dimensions; editing is in the right-click menu."""
        if item.data(0, KIND_ROLE) == KIND_FEATURE:
            self.dimensions_requested.emit(item.data(0, VALUE_ROLE))
        elif item.data(0, KIND_ROLE) == KIND_MATERIAL:
            self.material_requested.emit()
        elif item.data(0, KIND_ROLE) == KIND_FLAT:
            self.flat_pattern_requested.emit()
        elif item.data(0, KIND_ROLE) in (KIND_CUTLIST, KIND_CUTLIST_ROW):
            self.cutlist_requested.emit()

    def _on_context_menu_requested(self, pos: QPoint) -> None:
        item = self.itemAt(pos)
        if item is None:
            return
        self.setCurrentItem(item)
        menu = self.build_context_menu(item)
        if menu.actions():
            menu.exec(self.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def build_context_menu(self, item: QTreeWidgetItem) -> QMenu:
        """Context menu for ``item`` (empty for items without actions)."""
        menu = QMenu(self)
        kind = item.data(0, KIND_ROLE)
        if kind == KIND_ROLLBACK:
            menu.addAction("回溯到最後", self.act_rollback_end)
            return menu
        part = self.controller.part
        if kind == KIND_FLAT:
            flat = self.controller.flat_mode
            menu.addAction(icon("flatten"), "摺疊" if flat else "展平", self.flat_pattern_requested.emit)
            menu.addAction(icon("flat_dxf"), "匯出展平圖樣為 DXF…", self.flat_export_requested.emit)
            return menu
        if kind == KIND_MATERIAL:
            menu.addAction(icon("material"), "編輯材質…", self.material_requested.emit)
            if part is not None and part.material is not None:
                menu.addAction("不指定材質", lambda: self._run("part_material_set", part_id=part.id, name=""))
            return menu
        if kind in (KIND_CUTLIST, KIND_CUTLIST_ROW):
            menu.addAction(icon("cutlist"), "顯示除料清單", self.cutlist_requested.emit)
            menu.addAction("匯出 CSV…", self.cutlist_export_requested.emit)
            return menu
        if kind == KIND_BODY and part is not None:
            index = int(item.data(0, VALUE_ROLE))
            menu.addAction(icon("body_delete"), "刪除本體", lambda: self.act_delete_body(index, keep=False))
            menu.addAction(icon("body"), "保留本體（刪除其他本體）", lambda: self.act_delete_body(index, keep=True))
            return menu
        if kind == KIND_SURFACE and part is not None:
            index = int(item.data(0, VALUE_ROLE))
            menu.addAction(icon("surface_delete"), "刪除曲面實體", lambda: self.act_delete_surface(index))
            return menu
        if kind in (KIND_PLANE, KIND_ORIGIN):
            token = item.data(0, VALUE_ROLE) or "origin"
            hidden = self.controller.document.is_hidden(token)
            if kind == KIND_PLANE:
                menu.addAction(icon("sketch"), "草圖", lambda: self.sketch_on_plane_requested.emit("datum_plane", token))
            menu.addAction("顯示" if hidden else "隱藏", lambda: self.act_set_visible(token, hidden))
            return menu
        if kind != KIND_FEATURE or part is None:
            return menu
        feature_id = item.data(0, VALUE_ROLE)
        index = part.index_of(feature_id)
        feature = part.features[index]
        if feature.type in ("sketch", "sketch3d"):
            menu.addAction(icon("edit_sketch"), "編輯草圖", lambda: self.edit_sketch_requested.emit(feature_id))
        else:
            menu.addAction(icon("edit_feature"), "編輯特徵", lambda: self.edit_requested.emit(feature_id))
        if feature.type == "ref_plane":
            menu.addAction(icon("sketch"), "草圖", lambda: self.sketch_on_plane_requested.emit("ref_plane", feature_id))
        if feature.type in REFERENCE_TYPES:
            hidden = self.controller.document.is_hidden(feature_id)
            menu.addAction("顯示" if hidden else "隱藏", lambda: self.act_set_visible(feature_id, hidden))
        menu.addAction("重新命名", lambda: self._rename_interactively(feature_id))
        menu.addAction("刪除", lambda: self.act_delete(feature_id))
        # SolidWorks 壓縮／恢復壓縮: applies to the active configuration
        suppress_text = "恢復壓縮" if feature.suppressed else "壓縮"
        menu.addAction(suppress_text, lambda: self.act_set_suppressed(feature_id, not feature.suppressed))
        menu.addSeparator()
        up = menu.addAction("上移", lambda: self.act_move(feature_id, -1))
        up.setEnabled(index > 0)
        down = menu.addAction("下移", lambda: self.act_move(feature_id, +1))
        down.setEnabled(index < len(part.features) - 1)
        menu.addSeparator()
        menu.addAction("回溯到此", lambda: self.act_rollback_to(feature_id))
        to_end = menu.addAction("回溯到最後", self.act_rollback_end)
        to_end.setEnabled(part.rollback is not None)
        return menu
