"""Property-panel forms and dialogs of Wave AL: sheet format, layers, drawing-sketch entities, weld symbols, BOM options, tangent edges."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.drawing import bom_options, dsketch, sheet_format
from shincad.drawing.layers import LAYER_LINETYPE_LABELS, LAYER_LINETYPES, OWNER_COLLECTIONS
from shincad.drawing.model import TANGENT_LABELS, TANGENT_STYLES, item_by_id
from shincad.drawing.render import tangent_mode
from shincad.drawing.weld_symbols import WELD_LABELS

__all__ = [
    "KINDS", "LayerDialog", "bom_rows", "build", "layer_row", "pick_color", "sheet_format_rows", "tangent_rows", "tree_items", "weld_rows",
]

#: Selection kinds this module builds a form for (sketch entities and the items of the sheet format being edited).
KINDS = ("dsk", "fline", "ftext", "fimg")
LAYER_ITEM_KINDS = tuple(OWNER_COLLECTIONS)
_ANCHOR_LABELS = {
    "bl": "左下", "bc": "下中", "br": "右下", "ml": "左中", "mc": "正中", "mr": "右中", "tl": "左上", "tc": "上中", "tr": "右上",
}


def pick_color(parent: QWidget | None, current: str) -> str | None:
    """Module level so tests can replace it; ``#rrggbb`` or None when cancelled."""
    color = QColorDialog.getColor(QColor(current), parent, "圖層顏色")
    return color.name() if color.isValid() else None


def _spin(panel, key: str, value: float, low: float, high: float, decimals: int = 2, suffix: str = " mm") -> QDoubleSpinBox:  # type: ignore[no-untyped-def]
    box = QDoubleSpinBox()
    box.setRange(low, high)
    box.setDecimals(decimals)
    box.setSuffix(suffix)
    box.setValue(float(value))
    panel.fields[key] = box
    return box


def _button(panel, key: str, text: str, slot) -> QPushButton:  # type: ignore[no-untyped-def]
    button = QPushButton(text)
    button.clicked.connect(lambda _checked=False: slot())
    panel.fields[key] = button
    return button


# -- layers ---------------------------------------------------------------------------------------------------------------------


def layer_row(panel, form: QFormLayout, kind: str, item_id: str) -> None:  # type: ignore[no-untyped-def]
    """「圖層」 combo of the selected item: the layers of the drawing, or the default one."""
    drawing = panel.controller.drawing
    if kind not in LAYER_ITEM_KINDS or not drawing.get("layers"):
        return
    try:
        item = item_by_id(drawing, OWNER_COLLECTIONS[kind], item_id)
    except KeyError:
        return
    combo = QComboBox()
    combo.addItem("（預設）", "")
    for layer in drawing["layers"]:
        combo.addItem(layer["name"], layer["name"])
    combo.setCurrentIndex(max(0, combo.findData(item.get("layer", ""))))
    combo.activated.connect(lambda _i: panel._run("layer_assign", {"items": [f"{kind}:{item_id}"], "layer": combo.currentData()}))
    panel.fields["layer"] = combo
    form.addRow("圖層", combo)


class LayerDialog(QDialog):
    """圖層 manager: name, colour, line type, visible and print flags; every edit is a command (so it can be undone)."""

    def __init__(self, controller, parent: QWidget | None = None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("圖層")
        self.resize(560, 320)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["名稱", "顏色", "線型", "顯示", "列印"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 160)
        self.table.setColumnWidth(1, 90)
        self.table.setColumnWidth(2, 110)
        layout.addWidget(self.table)
        row = QHBoxLayout()
        self.add_button = QPushButton("新增圖層")
        self.delete_button = QPushButton("刪除圖層")
        row.addWidget(self.add_button)
        row.addWidget(self.delete_button)
        row.addStretch(1)
        layout.addLayout(row)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.button(QDialogButtonBox.StandardButton.Close).setText("關閉")
        box.rejected.connect(self.reject)
        box.accepted.connect(self.accept)
        layout.addWidget(box)
        self.add_button.clicked.connect(self._add)
        self.delete_button.clicked.connect(self._delete)
        self.table.itemChanged.connect(self._renamed)
        controller.changed.connect(self.reload)
        self.reload()

    def done(self, result: int) -> None:  # noqa: D102
        try:
            self.controller.changed.disconnect(self.reload)
        except (RuntimeError, TypeError):
            pass
        super().done(result)

    def layers(self) -> list[dict[str, Any]]:
        return list(self.controller.drawing.get("layers", []))

    def reload(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for index, layer in enumerate(self.layers()):
            self.table.insertRow(index)
            self.table.setItem(index, 0, QTableWidgetItem(layer["name"]))
            color = QPushButton(layer.get("color", "#000000"))
            color.setStyleSheet(f"background-color: {layer.get('color', '#000000')}; color: {'#fff' if QColor(layer.get('color', '#000000')).lightness() < 128 else '#000'};")
            color.clicked.connect(lambda _c=False, n=layer["name"], c=layer.get("color", "#000000"): self._recolor(n, c))
            self.table.setCellWidget(index, 1, color)
            linetype = QComboBox()
            for key in LAYER_LINETYPES:
                linetype.addItem(LAYER_LINETYPE_LABELS[key], key)
            linetype.setCurrentIndex(linetype.findData(layer.get("linetype", "continuous")))
            linetype.activated.connect(lambda _i, n=layer["name"], box=linetype: self._run("layer_edit", {"name": n, "linetype": box.currentData()}))
            self.table.setCellWidget(index, 2, linetype)
            for column, key in ((3, "visible"), (4, "print")):
                check = QCheckBox()
                check.setChecked(bool(layer.get(key, True)))
                check.clicked.connect(lambda checked, n=layer["name"], k=key: self._run("layer_edit", {"name": n, k: bool(checked)}))
                holder = QWidget()
                inner = QHBoxLayout(holder)
                inner.setContentsMargins(0, 0, 0, 0)
                inner.setAlignment(Qt.AlignmentFlag.AlignCenter)
                inner.addWidget(check)
                self.table.setCellWidget(index, column, holder)
        self.table.blockSignals(False)
        self.delete_button.setEnabled(self.table.rowCount() > 0)

    def _run(self, name: str, params: dict) -> None:
        self.controller.execute(name, params)

    def _add(self) -> None:
        names = {layer["name"] for layer in self.layers()}
        n = len(names) + 1
        while f"圖層{n}" in names:
            n += 1
        self._run("layer_add", {"name": f"圖層{n}"})

    def _delete(self) -> None:
        row = self.table.currentRow()
        layers = self.layers()
        if 0 <= row < len(layers):
            self._run("layer_delete", {"name": layers[row]["name"]})

    def _renamed(self, item: QTableWidgetItem) -> None:
        layers = self.layers()
        if item.column() == 0 and 0 <= item.row() < len(layers) and item.text() != layers[item.row()]["name"]:
            result = self.controller.execute("layer_edit", {"name": layers[item.row()]["name"], "new_name": item.text()})
            if not result.ok:
                self.reload()

    def _recolor(self, name: str, current: str) -> None:
        color = pick_color(self, current)
        if color:
            self._run("layer_edit", {"name": name, "color": color})


# -- sheet format ---------------------------------------------------------------------------------------------------------------------


def sheet_format_rows(panel, form: QFormLayout, drawing: dict[str, Any], sheet: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
    """The 圖頁格式 part of the drawing / sheet form: the current format, the built-in ones, edit / load / save and custom properties."""
    run = panel._run
    fmt = sheet.get("format")
    form.addRow(QLabel("<b>圖頁格式</b>"))
    form.addRow("目前", QLabel(fmt.get("name", "自訂") if fmt else "預設標題欄"))
    combo = QComboBox()
    for name in sheet_format.builtin_format_names():
        combo.addItem(name, name)
    panel.fields["format_builtin"] = combo
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(combo, 1)
    apply = QPushButton("套用")
    apply.clicked.connect(lambda _c=False: run("sheet_format_apply", {"sheet_id": sheet["id"], "format": combo.currentData()}))
    panel.fields["format_apply"] = apply
    layout.addWidget(apply)
    form.addRow("內建格式", row)
    host = getattr(panel, "al", None)
    if host is not None:
        form.addRow(_button(panel, "format_edit", "編輯圖頁格式", host.start_format_edit))
        form.addRow(_button(panel, "format_load", "載入圖頁格式檔…", host.load_format))
        form.addRow(_button(panel, "format_save", "儲存圖頁格式檔…", host.save_format))
    if fmt:
        form.addRow(_button(panel, "format_clear", "還原預設標題欄", lambda: run("sheet_format_clear", {"sheet_id": sheet["id"]})))
    custom = drawing.get("properties") or {}
    form.addRow(QLabel("<b>自訂屬性</b>（圖頁格式文字用 $PRP:\"名稱\" 連結）"))
    for name, value in custom.items():
        edit = panel._line(f"prop_{name}", str(value), lambda text, n=name, v=str(value): run("drawing_property_set", {"name": n, "value": text}) if text != v else None)
        form.addRow(name, edit)
    new_name, new_value = QLineEdit(), QLineEdit()
    new_name.setPlaceholderText("名稱")
    new_value.setPlaceholderText("值")
    panel.fields["prop_new_name"], panel.fields["prop_new_value"] = new_name, new_value
    holder = QWidget()
    inner = QHBoxLayout(holder)
    inner.setContentsMargins(0, 0, 0, 0)
    inner.addWidget(new_name, 1)
    inner.addWidget(new_value, 1)
    form.addRow(holder)
    form.addRow(_button(panel, "prop_add", "新增／設定屬性", lambda: run("drawing_property_set", {"name": new_name.text(), "value": new_value.text()}) if new_name.text().strip() else None))


def _format_item(drawing: dict[str, Any], sheet_id: str, item_id: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    sheet = item_by_id(drawing, "sheets", sheet_id)
    fmt = sheet.get("format") or {}
    for key in ("lines", "texts", "images"):
        for item in fmt.get(key, []):
            if item["id"] == item_id:
                return sheet, item, key
    raise KeyError(item_id)


def _format_form(panel, form: QFormLayout, drawing: dict[str, Any], kind: str, item_id: str) -> None:  # type: ignore[no-untyped-def]
    current = getattr(panel, "current_sheet", None)
    sheet_id = current() if current is not None else drawing["sheets"][0]["id"]
    sheet, item, key = _format_item(drawing, sheet_id, item_id)
    run = panel._run
    to_abs = lambda rel: sheet_format.to_sheet(sheet, rel)  # noqa: E731
    base = {"sheet_id": sheet["id"], "item_id": item_id}

    def pair(prefix: str, label: str, point: tuple[float, float], on_apply) -> None:  # type: ignore[no-untyped-def]
        x = _spin(panel, f"{prefix}_x", point[0], -10000, 10000)
        y = _spin(panel, f"{prefix}_y", point[1], -10000, 10000)
        form.addRow(f"{label} X", x)
        form.addRow(f"{label} Y", y)
        x.editingFinished.connect(lambda: on_apply([x.value(), y.value()]))
        y.editingFinished.connect(lambda: on_apply([x.value(), y.value()]))

    if key == "lines":
        form.addRow(QLabel("<b>圖頁格式：線</b>"))
        pair("p1", "起點", to_abs(item["a"]), lambda p: run("sheet_format_item_edit", {**base, "p1": p}))
        pair("p2", "終點", to_abs(item["b"]), lambda p: run("sheet_format_item_edit", {**base, "p2": p}))
        width = _spin(panel, "width", float(item.get("width", 0.35)), 0.05, 2.0, 2)
        width.editingFinished.connect(lambda: run("sheet_format_item_edit", {**base, "width": width.value()}))
        form.addRow("線寬", width)
    elif key == "texts":
        form.addRow(QLabel("<b>圖頁格式：文字</b>"))
        edit = panel._line("text", str(item.get("text", "")), lambda text: run("sheet_format_item_edit", {**base, "text": text}) if text and text != item.get("text") else None)
        form.addRow("文字", edit)
        link = QComboBox()
        link.addItem("插入連結屬性…", "")
        for name in sheet_format.PROPERTY_NAMES:
            link.addItem(name, name)
        panel.fields["link"] = link

        def insert() -> None:
            if link.currentData():
                text = edit.text() + f'$PRP:"{link.currentData()}"'
                edit.setText(text)
                run("sheet_format_item_edit", {**base, "text": text})

        link.activated.connect(lambda _i: insert())
        form.addRow("連結屬性", link)
        pair("pos", "位置", to_abs(item["pos"]), lambda p: run("sheet_format_item_edit", {**base, "position": p}))
        height = _spin(panel, "height", float(item.get("height", 3.5)), 0.5, 50, 2)
        height.editingFinished.connect(lambda: run("sheet_format_item_edit", {**base, "height": height.value()}))
        form.addRow("字高", height)
        anchor = QComboBox()
        for code, label in _ANCHOR_LABELS.items():
            anchor.addItem(label, code)
        anchor.setCurrentIndex(max(0, anchor.findData(item.get("anchor", "bl"))))
        anchor.activated.connect(lambda _i: run("sheet_format_item_edit", {**base, "anchor": anchor.currentData()}))
        panel.fields["anchor"] = anchor
        form.addRow("對齊點", anchor)
    else:
        form.addRow(QLabel(f"<b>圖頁格式：圖片 {item.get('name', '')}</b>"))
        pair("pos", "左下角", to_abs(item["pos"]), lambda p: run("sheet_format_item_edit", {**base, "position": p}))
        width = _spin(panel, "width", float(item["width"]), 1, 400, 1)
        height = _spin(panel, "height", float(item["height"]), 1, 400, 1)
        width.editingFinished.connect(lambda: run("sheet_format_item_edit", {**base, "width": width.value()}))
        height.editingFinished.connect(lambda: run("sheet_format_item_edit", {**base, "height": height.value()}))
        form.addRow("寬度", width)
        form.addRow("高度", height)
    form.addRow(_button(panel, "delete", "刪除", lambda: run("sheet_format_item_delete", base)))


# -- sketch entities -------------------------------------------------------------------------------------------------------------------


def _sketch_form(panel, form: QFormLayout, drawing: dict[str, Any], item_id: str) -> None:  # type: ignore[no-untyped-def]
    item = item_by_id(drawing, "sketch_items", item_id)
    kind = item["kind"]
    run = panel._run
    where = "視圖內（隨視圖移動）" if item.get("view") else "圖紙上"
    form.addRow(QLabel(f"<b>工程圖草圖：{dsketch.KIND_LABELS[kind]}</b>"))
    form.addRow(QLabel(where))
    if kind == "text":
        edit = panel._line("text", str(item.get("text", "")), lambda text: run("drawing_sketch_edit", {"item_id": item_id, "text": text}) if text.strip() and text != item.get("text") else None)
        form.addRow("文字", edit)
        height = _spin(panel, "height", float(item.get("height", 3.5)), 0.5, 50, 2)
        height.editingFinished.connect(lambda: run("drawing_sketch_edit", {"item_id": item_id, "height": height.value()}))
        form.addRow("字高", height)
    else:
        style = QComboBox()
        for key in LAYER_LINETYPES:
            style.addItem(LAYER_LINETYPE_LABELS[key], key)
        style.setCurrentIndex(max(0, style.findData(item.get("style", "continuous"))))
        style.activated.connect(lambda _i: run("drawing_sketch_edit", {"item_id": item_id, "style": style.currentData()}))
        panel.fields["style"] = style
        form.addRow("線型", style)
    if kind in ("circle", "arc"):
        radius = _spin(panel, "radius", float(item["radius"]), 0.01, 100000, 3)
        radius.editingFinished.connect(lambda: run("drawing_sketch_edit", {"item_id": item_id, "radius": radius.value()}))
        form.addRow("半徑", radius)
    if kind == "hatch":
        angle = _spin(panel, "angle", float(item.get("angle", 45.0)), -180, 180, 1, "°")
        spacing = _spin(panel, "spacing", float(item.get("spacing", 3.0)), 0.3, 100, 2)
        angle.editingFinished.connect(lambda: run("drawing_sketch_edit", {"item_id": item_id, "angle": angle.value()}))
        spacing.editingFinished.connect(lambda: run("drawing_sketch_edit", {"item_id": item_id, "spacing": spacing.value()}))
        form.addRow("填充線角度", angle)
        form.addRow("填充線間距", spacing)
    layer_row(panel, form, "dsk", item_id)
    form.addRow(_button(panel, "delete", "刪除", lambda: run("drawing_sketch_delete", {"item_id": item_id})))


def build(panel, form: QFormLayout, drawing: dict[str, Any], kind: str, item_id: str) -> None:  # type: ignore[no-untyped-def]
    if kind == "dsk":
        _sketch_form(panel, form, drawing, item_id)
    else:
        _format_form(panel, form, drawing, kind, item_id)


def tree_items(tree, parent, scope: str, scope_id: str, drawing: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
    """Tree entries for the sketch entities of a view (``scope`` = "view") or of the sheet itself ("sheet")."""
    for item in drawing.get("sketch_items", []):
        if (scope == "view" and item.get("view") == scope_id) or (scope == "sheet" and not item.get("view") and item.get("sheet") == scope_id):
            tree._add(parent, "dsk", item["id"], dsketch.item_summary(item), "hatch_region" if item["kind"] == "hatch" else ("text" if item["kind"] == "text" else "sketch"))


# -- weld symbols -------------------------------------------------------------------------------------------------------------------------


def weld_rows(panel, form: QFormLayout, anno: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
    anno_id = anno["id"]
    run = panel._run
    form.addRow(QLabel("<b>熔接符號（ISO 2553）</b>"))
    for key, label in (("arrow_side", "箭頭側焊道"), ("other_side", "另一側焊道")):
        combo = QComboBox()
        combo.addItem("（無）", "")
        for code, name in WELD_LABELS.items():
            combo.addItem(name, code)
        combo.setCurrentIndex(max(0, combo.findData(anno.get(key, ""))))
        combo.activated.connect(lambda _i, k=key, c=combo: run("weld_symbol_edit", {"annotation_id": anno_id, k: c.currentData()}))
        panel.fields[key] = combo
        form.addRow(label, combo)
    form.addRow(_button(panel, "both_sides", "兩側都焊（複製成同一符號）", lambda: run("weld_symbol_edit", {"annotation_id": anno_id, "both_sides": True})))
    for key, label in (("all_around", "全周焊接"), ("field", "現場焊接")):
        check = QCheckBox(label)
        check.setChecked(bool(anno.get(key)))
        check.clicked.connect(lambda checked, k=key: run("weld_symbol_edit", {"annotation_id": anno_id, k: bool(checked)}))
        panel.fields[key] = check
        form.addRow(check)
    for key, label in (("arrow_size", "箭頭側尺寸"), ("arrow_length", "箭頭側長度"), ("other_size", "另一側尺寸"), ("other_length", "另一側長度"), ("tail", "尾端說明")):
        edit = panel._line(key, str(anno.get(key, "")), lambda text, k=key, old=str(anno.get(key, "")): run("weld_symbol_edit", {"annotation_id": anno_id, k: text}) if text != old else None)
        form.addRow(label, edit)


# -- BOM options ----------------------------------------------------------------------------------------------------------------------------


def bom_rows(panel, form: QFormLayout, drawing: dict[str, Any], table: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
    """Layout, columns and cells of a BOM table (材料明細表選項)."""
    table_id = table["id"]
    run = panel._run
    options = bom_options.options_of(table) or {}
    form.addRow(QLabel("<b>明細表選項</b>"))
    mode = QComboBox()
    for key, label in bom_options.BOM_MODE_LABELS.items():
        mode.addItem(label, key)
    mode.setCurrentIndex(max(0, mode.findData(options.get("mode", "top"))))
    mode.activated.connect(lambda _i: run("bom_options_set", {"table_id": table_id, "mode": mode.currentData()}))
    panel.fields["bom_mode"] = mode
    form.addRow("方式", mode)
    shown = [c["key"] for c in bom_options.table_columns(table)]
    custom_keys = [k for k in shown if k.startswith(bom_options.CUSTOM_PREFIX)]
    columns = QListWidget()
    columns.setMaximumHeight(120)
    keys = shown + [k for k in bom_options.BASE_COLUMNS if k not in shown]  # shown ones first, in their order
    for key in keys:
        entry = QListWidgetItem(bom_options.column_title(key))
        entry.setData(Qt.ItemDataRole.UserRole, key)
        entry.setFlags(entry.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        entry.setCheckState(Qt.CheckState.Checked if key in shown else Qt.CheckState.Unchecked)
        columns.addItem(entry)
    panel.fields["bom_columns"] = columns

    def apply_columns() -> None:
        chosen = [columns.item(i).data(Qt.ItemDataRole.UserRole) for i in range(columns.count()) if columns.item(i).checkState() == Qt.CheckState.Checked]
        if chosen:
            run("bom_options_set", {"table_id": table_id, "columns": chosen})

    columns.itemChanged.connect(lambda _item: apply_columns())
    form.addRow("欄位", columns)
    form.addRow(_button(panel, "bom_up", "選取的欄往上移", lambda: _move_column(panel, table_id, columns, -1)))
    new_column = QLineEdit()
    new_column.setPlaceholderText("自訂欄名稱，例如 熱處理")
    panel.fields["bom_new_column"] = new_column
    form.addRow(new_column)
    form.addRow(_button(panel, "bom_add_column", "新增自訂欄", lambda: run("bom_options_set", {"table_id": table_id, "columns": [*shown, f"custom:{new_column.text().strip()}"]}) if new_column.text().strip() else None))
    from shincad.drawing.source import source_for

    try:
        widths, rows = bom_options.table_data(drawing, table, source_for(drawing))
    except Exception:  # noqa: BLE001  (a broken model must not break the form)
        return
    cols = bom_options.table_columns(table)
    grid = QTableWidget(len(rows) - 1, len(cols))
    grid.setHorizontalHeaderLabels([c["title"] for c in cols])
    grid.setMinimumHeight(120)
    mode_rows = bom_options.bom_rows(source_for(drawing), options.get("mode", "top"))
    grid.blockSignals(True)
    for r, row in enumerate(rows[1:]):
        for c, text in enumerate(row):
            entry = QTableWidgetItem(text)
            if cols[c]["key"] in ("item", "qty"):
                entry.setFlags(entry.flags() & ~Qt.ItemFlag.ItemIsEditable)
            grid.setItem(r, c, entry)
    grid.blockSignals(False)
    grid.itemChanged.connect(
        lambda entry: run("bom_cell_set", {"table_id": table_id, "item": mode_rows[entry.row()].item, "column": cols[entry.column()]["key"], "text": entry.text()})
        if entry.row() < len(mode_rows) and cols[entry.column()]["key"] not in ("item", "qty") else None
    )
    panel.fields["bom_cells"] = grid
    form.addRow(grid)
    if options:
        form.addRow(_button(panel, "bom_reset", "還原預設明細表", lambda: run("bom_options_set", {"table_id": table_id, "reset": True})))
    _ = (widths, custom_keys)


def _move_column(panel, table_id: str, columns: QListWidget, step: int) -> None:  # type: ignore[no-untyped-def]
    row = columns.currentRow()
    target = row + step
    if row < 0 or not 0 <= target < columns.count():
        return
    keys = [columns.item(i).data(Qt.ItemDataRole.UserRole) for i in range(columns.count()) if columns.item(i).checkState() == Qt.CheckState.Checked]
    key = columns.item(row).data(Qt.ItemDataRole.UserRole)
    if key not in keys:
        return
    index = keys.index(key)
    if 0 <= index + step < len(keys):
        keys[index], keys[index + step] = keys[index + step], keys[index]
        panel._run("bom_options_set", {"table_id": table_id, "columns": keys})


# -- views ------------------------------------------------------------------------------------------------------------------------------------


def tangent_rows(panel, form: QFormLayout, view: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
    """相切邊線 (visible / dashed / removed) and the thread display switch of a view."""
    view_id = view["id"]
    combo = QComboBox()
    for key in TANGENT_STYLES:
        combo.addItem(TANGENT_LABELS[key], key)
    combo.setCurrentIndex(combo.findData(tangent_mode(view)))
    combo.activated.connect(lambda _i: panel._run("view_edit", {"view_id": view_id, "tangent_style": combo.currentData()}))
    panel.fields["tangent_style"] = combo
    form.addRow("相切邊線", combo)
    threads = QCheckBox("顯示裝飾螺紋")
    threads.setChecked(bool(view.get("threads", True)))
    threads.clicked.connect(lambda checked: panel._run("view_edit", {"view_id": view_id, "threads": bool(checked)}))
    panel.fields["threads"] = threads
    form.addRow(threads)
