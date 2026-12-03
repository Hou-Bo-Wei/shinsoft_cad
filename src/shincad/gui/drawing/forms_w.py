"""Property-panel forms of the wave-W drawing items: symbols, dimension tolerances, view features and editable tables."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from shincad.drawing.breaks import BREAK_STYLE_LABELS
from shincad.drawing.model import item_by_id
from shincad.drawing.symbols import GDT_LABELS, MACHINING_LABELS, MODIFIER_LABELS
from shincad.drawing.tables import TABLE_KIND_LABELS
from shincad.gui.unit_spin import spin_for_suffix

__all__ = ["TOLERANCE_LABELS", "anno_form", "table_form", "tolerance_rows", "view_feature_rows"]

TOLERANCE_LABELS = {"none": "無公差", "symmetric": "對稱（±）", "bilateral": "雙向（+上／−下）", "limit": "極限尺寸", "fit": "配合（H7/g6）"}


def _spin(panel, key: str, value: float, low: float, high: float, decimals: int = 3, suffix: str = " mm") -> QDoubleSpinBox:  # type: ignore[no-untyped-def]
    box = spin_for_suffix(suffix, panel.controller)  # shows the drawing's units (文件屬性); the value stays mm / degrees
    box.setRange(low, high)
    box.setDecimals(decimals)
    box.setValue(float(value))
    panel.fields[key] = box
    return box


def _button(panel, key: str, text: str, slot) -> QPushButton:  # type: ignore[no-untyped-def]
    button = QPushButton(text)
    button.clicked.connect(lambda _checked=False: slot())
    panel.fields[key] = button
    return button


# -- views ------------------------------------------------------------------------------------------------------------------


def view_feature_rows(panel, form: QFormLayout, view: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
    """Rows for the special-view features of ``view``: auxiliary flip, breaks, broken-out sections and the crop."""
    view_id = view["id"]
    run = panel._run
    if view["kind"] == "auxiliary":
        flip = QCheckBox("放在參考邊的另一側")
        flip.setChecked(bool((view.get("aux") or {}).get("flip")))
        flip.clicked.connect(lambda checked: run("view_edit", {"view_id": view_id, "flip": bool(checked)}))
        panel.fields["aux_flip"] = flip
        form.addRow(flip)
        horizontal = QCheckBox("旋轉到水平")
        horizontal.setToolTip("勾選：把視圖轉到參考邊呈水平；不勾：視圖跟著參考邊傾斜，箭頭方向就是圖形的垂直軸")
        horizontal.setChecked(bool((view.get("aux") or {}).get("horizontal", True)))
        horizontal.clicked.connect(lambda checked: run("view_edit", {"view_id": view_id, "horizontal": bool(checked)}))
        panel.fields["aux_horizontal"] = horizontal
        form.addRow(horizontal)
    for index, entry in enumerate(view.get("breaks") or []):
        axis = "水平" if entry["axis"] == "x" else "垂直"
        form.addRow(QLabel(f"<b>斷裂 {index + 1}</b>　{axis} {entry['from']:g} → {entry['to']:g}"))
        style = QComboBox()
        for key, label in BREAK_STYLE_LABELS.items():
            style.addItem(label, key)
        style.setCurrentIndex(style.findData(entry.get("style", "zigzag")))
        style.activated.connect(lambda _i, e=entry, s=style: run("view_break_edit", {"view_id": view_id, "break_id": e["id"], "style": s.currentData()}))
        panel.fields[f"break_style_{index}"] = style
        form.addRow("斷裂線", style)
        gap = _spin(panel, f"break_gap_{index}", float(entry.get("gap", 6.0)), 0.0, 100.0, 1)
        gap.editingFinished.connect(lambda e=entry, g=gap: run("view_break_edit", {"view_id": view_id, "break_id": e["id"], "gap": g.value()}))
        form.addRow("間距", gap)
        form.addRow(_button(panel, f"break_delete_{index}", "移除斷裂", lambda e=entry: run("view_break_delete", {"view_id": view_id, "break_id": e["id"]})))
    for index, entry in enumerate(view.get("broken_out") or []):
        form.addRow(QLabel(f"<b>局部剖視 {index + 1}</b>"))
        depth = _spin(panel, f"broken_out_depth_{index}", float(entry["depth"]), 0.001, 100000.0, 2)
        depth.editingFinished.connect(
            lambda e=entry, d=depth: run("view_broken_out_edit", {"view_id": view_id, "broken_out_id": e["id"], "depth": d.value()}) if d.value() > 0 else None
        )
        form.addRow("深度", depth)
        form.addRow(_button(panel, f"broken_out_delete_{index}", "移除局部剖視", lambda e=entry: run("view_broken_out_delete", {"view_id": view_id, "broken_out_id": e["id"]})))
    if view.get("crop"):
        form.addRow(QLabel("<b>已裁剪</b>（只顯示範圍內的線條）"))
        form.addRow(_button(panel, "crop_clear", "取消裁剪", lambda: run("view_crop_clear", {"view_id": view_id})))


# -- dimensions -------------------------------------------------------------------------------------------------------------


def tolerance_rows(panel, form: QFormLayout, dim: dict[str, Any]) -> None:  # type: ignore[no-untyped-def]
    """The 尺寸公差 rows of a dimension form."""
    tol = dim.get("tol") or {}
    kind = QComboBox()
    for key, label in TOLERANCE_LABELS.items():
        kind.addItem(label, key)
    kind.setCurrentIndex(kind.findData(tol.get("kind", "none")))
    panel.fields["tol_kind"] = kind
    form.addRow("尺寸公差", kind)
    upper = _spin(panel, "tol_upper", float(tol.get("upper", 0.1)), -1000.0, 1000.0)
    lower = _spin(panel, "tol_lower", float(tol.get("lower", -0.1)), -1000.0, 1000.0)
    from PySide6.QtWidgets import QLineEdit

    fit = QLineEdit(str(tol.get("fit", "")))
    fit.setPlaceholderText("H7/g6")
    panel.fields["tol_fit"] = fit
    form.addRow("上偏差（±）", upper)
    form.addRow("下偏差", lower)
    form.addRow("配合代號", fit)

    def visibility() -> None:
        current = kind.currentData()
        for row, shown in ((upper, current in ("symmetric", "bilateral", "limit")), (lower, current in ("bilateral", "limit")), (fit, current == "fit")):
            form.setRowVisible(row, shown)

    def apply() -> None:
        params: dict[str, Any] = {"dimension_id": dim["id"], "kind": kind.currentData()}
        current = kind.currentData()
        if current in ("symmetric", "bilateral", "limit"):
            params["upper"] = upper.value()
        if current in ("bilateral", "limit"):
            params["lower"] = lower.value()
        if current == "fit":
            params["fit"] = fit.text().strip()
        panel._run("dimension_tolerance_set", params)

    kind.currentIndexChanged.connect(lambda _i: visibility())
    form.addRow(_button(panel, "tol_apply", "套用公差", apply))
    visibility()


# -- annotations ------------------------------------------------------------------------------------------------------------


def anno_form(panel, form: QFormLayout, drawing: dict[str, Any], anno_id: str) -> None:  # type: ignore[no-untyped-def]
    """Form of a surface finish symbol, a GD&T frame or a datum feature symbol."""
    from PySide6.QtWidgets import QLineEdit

    anno = item_by_id(drawing, "annotations", anno_id)
    kind = anno["kind"]
    run = panel._run

    def text_field(key: str, label: str) -> None:
        edit = panel._line(key, str(anno.get(key, "")), lambda text, k=key: run("annotation_edit", {"annotation_id": anno_id, k: text}) if text != str(anno.get(k, "")) else None)
        form.addRow(label, edit)

    if kind == "weld":
        from shincad.gui.drawing import al_forms

        al_forms.weld_rows(panel, form, anno)
        form.addRow(_button(panel, "delete", "刪除符號", lambda: run("annotation_delete", {"annotation_id": anno_id})))
        return
    if kind == "surface_finish":
        form.addRow(QLabel("<b>表面粗糙度</b>"))
        machining = QComboBox()
        for key, label in MACHINING_LABELS.items():
            machining.addItem(label, key)
        machining.setCurrentIndex(machining.findData(anno.get("machining", "required")))
        machining.activated.connect(lambda _i: run("annotation_edit", {"annotation_id": anno_id, "machining": machining.currentData()}))
        panel.fields["machining"] = machining
        form.addRow("加工方式", machining)
        text_field("ra", "Ra 值")
        text_field("method", "加工方法")
        text_field("lay", "紋理方向")
        text_field("allowance", "加工餘量")
        angle = _spin(panel, "angle", float(anno.get("angle", 90.0)), -360.0, 360.0, 1, "°")
        angle.editingFinished.connect(lambda: run("annotation_edit", {"annotation_id": anno_id, "angle": angle.value()}))
        form.addRow("表面法線角度", angle)
    elif kind == "gdt":
        form.addRow(QLabel("<b>幾何公差</b>"))
        symbol = QComboBox()
        for key, label in GDT_LABELS.items():
            symbol.addItem(label, key)
        symbol.setCurrentIndex(symbol.findData(anno.get("symbol")))
        symbol.activated.connect(lambda _i: run("annotation_edit", {"annotation_id": anno_id, "symbol": symbol.currentData()}))
        panel.fields["symbol"] = symbol
        form.addRow("符號", symbol)
        text_field("tolerance", "公差值")
        diameter = QCheckBox("公差帶為直徑（Ø）")
        diameter.setChecked(bool(anno.get("diameter")))
        diameter.clicked.connect(lambda checked: run("annotation_edit", {"annotation_id": anno_id, "diameter": bool(checked)}))
        panel.fields["diameter"] = diameter
        form.addRow(diameter)
        modifier = QComboBox()
        for key, label in MODIFIER_LABELS.items():
            modifier.addItem(label, key)
        modifier.setCurrentIndex(modifier.findData(anno.get("modifier", "")))
        modifier.activated.connect(lambda _i: run("annotation_edit", {"annotation_id": anno_id, "modifier": modifier.currentData()}))
        panel.fields["modifier"] = modifier
        form.addRow("實體修飾", modifier)
        datums = list(anno.get("datums") or [])
        for index in range(3):
            current = datums[index] if index < len(datums) else {"label": "", "modifier": ""}
            edit = QLineEdit(str(current.get("label", "")))
            edit.setPlaceholderText("基準代號，例如 A")
            edit.setMaxLength(2)
            edit.editingFinished.connect(lambda: _apply_datums(panel, anno_id))
            panel.fields[f"datum_{index}"] = edit
            mod = QComboBox()
            for key, label in MODIFIER_LABELS.items():
                mod.addItem(label, key)
            mod.setCurrentIndex(mod.findData(current.get("modifier", "")))
            mod.activated.connect(lambda _i: _apply_datums(panel, anno_id))
            panel.fields[f"datum_mod_{index}"] = mod
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(edit, 1)
            layout.addWidget(mod, 1)
            form.addRow(f"基準 {index + 1}", row)
    else:
        form.addRow(QLabel("<b>基準特徵符號</b>"))
        text_field("label", "基準代號")
    form.addRow(_button(panel, "delete", "刪除符號", lambda: run("annotation_delete", {"annotation_id": anno_id})))


def _apply_datums(panel, anno_id: str) -> None:  # type: ignore[no-untyped-def]
    datums = []
    for index in range(3):
        label = panel.fields[f"datum_{index}"].text().strip()
        if label:
            datums.append({"label": label, "modifier": panel.fields[f"datum_mod_{index}"].currentData() or ""})
    panel._run("annotation_edit", {"annotation_id": anno_id, "datums": datums})


# -- tables -----------------------------------------------------------------------------------------------------------------


def table_form(panel, form: QFormLayout, drawing: dict[str, Any], table_id: str) -> None:  # type: ignore[no-untyped-def]
    """Form of a table: editable cells for revision and general tables, the origin of a hole table, delete for all."""
    table = item_by_id(drawing, "tables", table_id)
    kind = table.get("kind", "bom")
    run = panel._run
    form.addRow(QLabel(f"<b>{TABLE_KIND_LABELS.get(kind, '表格')}</b>"))
    if kind == "hole":
        origin = table.get("origin") or [0.0, 0.0]
        ox = _spin(panel, "origin_x", float(origin[0]), -100000.0, 100000.0, 2)
        oy = _spin(panel, "origin_y", float(origin[1]), -100000.0, 100000.0, 2)
        form.addRow("原點 X", ox)
        form.addRow("原點 Y", oy)
        form.addRow(_button(panel, "origin_apply", "套用原點", lambda: run("hole_table_edit", {"table_id": table_id, "origin": [ox.value(), oy.value()]})))
        form.addRow(_button(panel, "origin_reset", "還原預設原點", lambda: run("hole_table_edit", {"table_id": table_id, "clear_origin": True})))
    if kind in ("revision", "general"):
        columns, rows = table["columns"] if kind == "general" else _revision_columns(table), table.get("rows", [])
        grid = QTableWidget(len(rows) + 1, len(columns))
        grid.setMinimumHeight(150)
        grid.horizontalHeader().setVisible(False)
        grid.verticalHeader().setVisible(False)
        grid.blockSignals(True)
        for column, head in enumerate(columns):
            item = QTableWidgetItem(str(head[0]))
            item.setBackground(Qt.GlobalColor.lightGray)
            grid.setItem(0, column, item)
        for r, row in enumerate(rows, start=1):
            for column in range(len(columns)):
                grid.setItem(r, column, QTableWidgetItem(str(row[column]) if column < len(row) else ""))
        grid.blockSignals(False)
        grid.itemChanged.connect(
            lambda item: run("table_cell_set", {"table_id": table_id, "row": item.row(), "column": item.column(), "text": item.text()})
        )
        panel.fields["cells"] = grid
        form.addRow(grid)

        def current_row() -> int:
            return grid.currentRow()

        if kind == "revision":
            form.addRow(_button(panel, "row_add", "新增修訂列", lambda: run("revision_row_add", {"table_id": table_id})))
        else:
            form.addRow(_button(panel, "row_add", "新增列", lambda: run("table_row_add", {"table_id": table_id})))
            form.addRow(_button(panel, "column_add", "新增欄", lambda: run("table_column_add", {"table_id": table_id})))
            form.addRow(_button(panel, "column_delete", "刪除選取欄", lambda: run("table_column_delete", {"table_id": table_id, "column": max(grid.currentColumn(), 0)}) if len(columns) > 1 else None))
        form.addRow(_button(panel, "row_delete", "刪除選取列", lambda: run("table_row_delete", {"table_id": table_id, "row": current_row()}) if current_row() >= 1 else None))
    if kind == "bom":
        from shincad.gui.drawing import al_forms

        al_forms.bom_rows(panel, form, drawing, table)
    form.addRow(_button(panel, "delete", "刪除表格", lambda: run("table_delete", {"table_id": table_id})))


def _revision_columns(table: dict[str, Any]) -> list[list[Any]]:
    from shincad.drawing.tables import REVISION_COLUMNS

    return [[name, width] for name, width in REVISION_COLUMNS]
