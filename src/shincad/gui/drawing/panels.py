"""Left pane of the drawing window: the 工程圖 tree (sheets, views, annotations), property forms and tool options."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.drawing.annotate import dim_text
from shincad.drawing.model import (
    DIM_LABELS,
    DISPLAY_LABELS,
    DISPLAY_MODES,
    ORIENTATION_LABELS,
    ORIENTATIONS,
    PROJECTIONS,
    SHEET_SIZES,
    STANDARD_SCALES,
    TITLE_FIELDS,
    TITLE_LABELS,
    format_scale,
    view_scale,
)
from shincad.drawing.symbols import annotation_summary
from shincad.drawing.tables import TABLE_KIND_LABELS
from shincad.gui.drawing import al_forms, forms_w
from shincad.gui.drawing.controller import DrawingController
from shincad.gui.icons import icon
from shincad.gui.unit_spin import spin_for_suffix

KIND_ROLE = int(Qt.ItemDataRole.UserRole)
VALUE_ROLE = KIND_ROLE + 1

VIEW_ICONS = {"model": "drawing_view", "projected": "projected_view", "section": "section_view", "detail": "detail_view", "harness": "harness", "auxiliary": "aux_view", "flat": "flat_view"}
KIND_LABELS = {"model": "模型視角", "projected": "投影視圖", "section": "剖面視圖", "detail": "細部放大圖", "harness": "攤平佈線", "auxiliary": "輔助視圖", "flat": "平板型式"}


class DrawingTree(QTreeWidget):
    """FeatureManager of a drawing: sheets with their views (children under their parents) and annotations."""

    #: An item was chosen: (kind, id) with kind in sheet / view / dim / mark / note / balloon / table / root.
    item_chosen = Signal(str, str)

    def __init__(self, controller: DrawingController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setHeaderHidden(True)
        self.itemSelectionChanged.connect(self._emit)
        self._blocked = False
        controller.changed.connect(self.rebuild)
        self.rebuild()

    def rebuild(self) -> None:
        keep = self.chosen()
        self._blocked = True
        try:
            self.clear()
            drawing = self.controller.drawing
            root = QTreeWidgetItem([f"工程圖：{self.controller.display_name}"])
            root.setIcon(0, icon("drawing"))
            root.setData(0, KIND_ROLE, "root")
            root.setData(0, VALUE_ROLE, "")
            self.addTopLevelItem(root)
            model = drawing.get("model", {})
            if model.get("path"):
                from pathlib import Path

                label = QTreeWidgetItem([f"模型：{Path(model['path']).name}"])
                label.setIcon(0, icon("assembly" if model.get("kind") == "assembly" else "part"))
                label.setData(0, KIND_ROLE, "model")
                label.setData(0, VALUE_ROLE, "")
                root.addChild(label)
            for sheet in drawing["sheets"]:
                sheet_item = self._add(root, "sheet", sheet["id"], f"{sheet['name']}（{sheet['size']}，{format_scale(sheet['scale'])}）", "sheet")
                views = [v for v in drawing["views"] if v["sheet"] == sheet["id"]]
                by_parent: dict[str | None, list[dict[str, Any]]] = {}
                for view in views:
                    by_parent.setdefault(view.get("parent") if view.get("parent") in {v["id"] for v in views} else None, []).append(view)

                def add_views(parent_item: QTreeWidgetItem, parent_id: str | None) -> None:
                    for view in by_parent.get(parent_id, []):
                        text = f"{view.get('name') or KIND_LABELS[view['kind']]}（{format_scale(view_scale(drawing, view))}）"
                        item = self._add(parent_item, "view", view["id"], text, VIEW_ICONS.get(view["kind"], "drawing_view"))
                        add_views(item, view["id"])
                        for dim in drawing["dimensions"]:
                            if dim["view"] == view["id"]:
                                effective, dangling = self.controller.effective_dimension(dim)
                                label = f"{DIM_LABELS[dim['type']]}尺寸 {dim_text(effective).splitlines()[0] if dim_text(effective) else ''}"
                                dim_item = self._add(item, "dim", dim["id"], label + ("（懸置）" if dangling else ""), "dimension")
                                if dangling:
                                    dim_item.setToolTip(0, dangling)
                                    dim_item.setForeground(0, QBrush(QColor("#8a7a1e")))
                        for mark in drawing["marks"]:
                            if mark["view"] == view["id"]:
                                self._add(item, "mark", mark["id"], "中心符號線" if mark["kind"] == "center_mark" else "中心線", "center_mark")
                        for balloon in drawing["balloons"]:
                            if balloon["view"] == view["id"]:
                                self._add(item, "balloon", balloon["id"], f"零件號球 {balloon['item']}", "balloon")
                        for anno in drawing.get("annotations", []):
                            if anno["view"] == view["id"]:
                                self._add(item, "anno", anno["id"], annotation_summary(anno), {"surface_finish": "surface_finish", "gdt": "gdt", "datum": "datum", "weld": "weld_symbol"}.get(anno["kind"], "note"))
                        al_forms.tree_items(self, item, "view", view["id"], drawing)

                add_views(sheet_item, None)
                al_forms.tree_items(self, sheet_item, "sheet", sheet["id"], drawing)
                for note in drawing["notes"]:
                    if note["sheet"] == sheet["id"]:
                        self._add(sheet_item, "note", note["id"], "註解：" + note["text"].split("\n")[0][:20], "note")
                for table in drawing["tables"]:
                    if table["sheet"] == sheet["id"]:
                        icon_name = {"hole": "hole_table", "revision": "revision_table", "general": "table"}.get(table["kind"], "bom")
                        self._add(sheet_item, "table", table["id"], TABLE_KIND_LABELS.get(table["kind"], "表格"), icon_name)
            self.expandAll()
        finally:
            self._blocked = False
        if keep is not None:
            self.choose(*keep)

    @staticmethod
    def _add(parent: QTreeWidgetItem, kind: str, item_id: str, text: str, icon_name: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([text])
        item.setIcon(0, icon(icon_name))
        item.setData(0, KIND_ROLE, kind)
        item.setData(0, VALUE_ROLE, item_id)
        parent.addChild(item)
        return item

    def chosen(self) -> tuple[str, str] | None:
        items = self.selectedItems()
        if not items:
            return None
        return (items[0].data(0, KIND_ROLE), items[0].data(0, VALUE_ROLE))

    def choose(self, kind: str, item_id: str) -> bool:
        iterator = self.findItems("*", Qt.MatchFlag.MatchWildcard | Qt.MatchFlag.MatchRecursive)
        for item in iterator:
            if item.data(0, KIND_ROLE) == kind and item.data(0, VALUE_ROLE) == item_id:
                self._blocked = True
                try:
                    self.setCurrentItem(item)
                finally:
                    self._blocked = False
                return True
        return False

    def clear_choice(self) -> None:
        self._blocked = True
        try:
            self.clearSelection()
        finally:
            self._blocked = False

    def _emit(self) -> None:
        if self._blocked:
            return
        chosen = self.chosen()
        if chosen is not None:
            self.item_chosen.emit(*chosen)


class PropertiesPanel(QWidget):
    """Form for what is selected: nothing (drawing and sheet settings), a view, a dimension or a note."""

    def __init__(self, controller: DrawingController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.selection: tuple[str, str] | None = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(6, 6, 6, 6)
        self._form_widget: QWidget | None = None
        self.fields: dict[str, QWidget] = {}
        controller.changed.connect(self.refresh)

    def set_selection(self, kind: str, item_id: str) -> None:
        self.selection = (kind, item_id) if kind and item_id else None
        self.refresh()

    # -- building -----------------------------------------------------------------------------------

    def refresh(self) -> None:
        if self._form_widget is not None:
            self._layout.removeWidget(self._form_widget)
            self._form_widget.hide()
            self._form_widget.setParent(None)  # type: ignore[call-overload]
            self._form_widget.deleteLater()
        self.fields = {}
        widget = QWidget()
        form = QFormLayout(widget)
        form.setContentsMargins(0, 0, 0, 0)
        drawing = self.controller.drawing
        kind, item_id = self.selection or ("", "")
        try:
            if kind == "view":
                self._view_form(form, drawing, item_id)
            elif kind == "dim":
                self._dim_form(form, drawing, item_id)
            elif kind == "note":
                self._note_form(form, drawing, item_id)
            elif kind == "anno":
                forms_w.anno_form(self, form, drawing, item_id)
            elif kind == "table":
                forms_w.table_form(self, form, drawing, item_id)
            elif kind in al_forms.KINDS:
                al_forms.build(self, form, drawing, kind, item_id)
            elif kind in ("mark", "balloon"):
                button = QPushButton("刪除")
                button.clicked.connect(lambda: self._run({"mark": "mark_delete", "balloon": "balloon_delete"}[kind], {f"{kind}_id": item_id}))
                form.addRow(QLabel({"mark": "中心符號線／中心線", "balloon": "零件號球"}[kind]))
                form.addRow(button)
                self.fields["delete"] = button
            else:
                self._drawing_form(form, drawing, item_id if kind == "sheet" else None)
        except KeyError:
            form.addRow(QLabel("（項目已不存在）"))
        if kind in ("dim", "mark", "note", "balloon", "table", "anno"):  # 圖層 of the selected item (the sketch form adds its own row)
            try:
                al_forms.layer_row(self, form, kind, item_id)
            except KeyError:
                pass
        self._layout.addWidget(widget)
        self._form_widget = widget

    def _run(self, name: str, params: dict) -> None:
        self.controller.execute(name, params)

    def _line(self, key: str, text: str, on_done) -> QLineEdit:  # type: ignore[no-untyped-def]
        edit = QLineEdit(text)
        edit.editingFinished.connect(lambda: on_done(edit.text()))
        self.fields[key] = edit
        return edit

    def _drawing_form(self, form: QFormLayout, drawing: dict[str, Any], sheet_id: str | None) -> None:
        form.addRow(QLabel("<b>工程圖屬性</b>"))
        projection = QComboBox()
        for key, label in PROJECTIONS.items():
            projection.addItem(label, key)
        projection.setCurrentIndex(projection.findData(drawing.get("projection", "first")))
        projection.activated.connect(lambda _i: self._run("drawing_properties", {"projection": projection.currentData()}))
        self.fields["projection"] = projection
        form.addRow("投影法", projection)
        title = drawing.get("title", {})
        for key in TITLE_FIELDS:
            form.addRow(TITLE_LABELS[key], self._line(key, str(title.get(key, "")), lambda text, k=key: self._set_title(k, text)))
        sheet = next((s for s in drawing["sheets"] if s["id"] == sheet_id), drawing["sheets"][0])
        form.addRow(QLabel(f"<b>圖頁：{sheet['name']}</b>"))
        size = QComboBox()
        size.addItems(list(SHEET_SIZES))
        size.setCurrentText(sheet["size"])
        size.activated.connect(lambda _i: self._run("sheet_edit", {"sheet_id": sheet["id"], "size": size.currentText()}))
        self.fields["sheet_size"] = size
        form.addRow("紙張大小", size)
        orientation = QComboBox()
        orientation.addItem("橫式", "landscape")
        orientation.addItem("直式", "portrait")
        orientation.setCurrentIndex(orientation.findData(sheet["orientation"]))
        orientation.activated.connect(lambda _i: self._run("sheet_edit", {"sheet_id": sheet["id"], "orientation": orientation.currentData()}))
        self.fields["sheet_orientation"] = orientation
        form.addRow("方向", orientation)
        form.addRow("比例", self._scale_combo("sheet_scale", sheet["scale"], lambda text: self._run("sheet_edit", {"sheet_id": sheet["id"], "scale": text})))
        al_forms.sheet_format_rows(self, form, drawing, sheet)

    def _set_title(self, key: str, text: str) -> None:
        if text != str(self.controller.drawing.get("title", {}).get(key, "")):
            self._run("drawing_properties", {key: text})

    def _scale_combo(self, key: str, value: float, on_done) -> QComboBox:  # type: ignore[no-untyped-def]
        box = QComboBox()
        box.setEditable(True)
        for scale in STANDARD_SCALES:
            box.addItem(format_scale(scale))
        box.setCurrentText(format_scale(value))
        box.activated.connect(lambda _i: on_done(box.currentText()))
        box.lineEdit().editingFinished.connect(lambda: on_done(box.currentText()) if box.currentText() != format_scale(value) else None)
        self.fields[key] = box
        return box

    def _view_form(self, form: QFormLayout, drawing: dict[str, Any], view_id: str) -> None:
        from shincad.drawing.model import item_by_id

        view = item_by_id(drawing, "views", view_id)
        form.addRow(QLabel(f"<b>{KIND_LABELS[view['kind']]}</b>"))
        form.addRow("名稱", self._line("name", view.get("name", ""), lambda text: self._run("view_edit", {"view_id": view_id, "name": text}) if text != view.get("name") else None))
        form.addRow("比例", self._scale_combo("scale", view_scale(drawing, view), lambda text: self._run("view_edit", {"view_id": view_id, "scale": text})))
        if view["kind"] == "model":
            orientation = QComboBox()
            for key in ORIENTATIONS:
                orientation.addItem(ORIENTATION_LABELS[key], key)
            orientation.setCurrentIndex(orientation.findData(view.get("orientation", "front")))
            orientation.activated.connect(lambda _i: self._run("view_edit", {"view_id": view_id, "orientation": orientation.currentData()}))
            self.fields["orientation"] = orientation
            form.addRow("視角", orientation)
            part = getattr(self.controller.source, "part", None)
            if part is not None and part.configs.multi:  # 設定組態: which configuration of the part this view shows
                config = QComboBox()
                config.addItem("零件檔存檔時的組態", "")
                for name in part.configs.names():
                    config.addItem(name, name)
                config.setCurrentIndex(max(0, config.findData(view.get("configuration", ""))))
                config.activated.connect(lambda _i: self._run("view_configuration_set", {"view_id": view_id, "configuration": config.currentData()}))
                self.fields["configuration"] = config
                form.addRow("零件組態", config)
            if self.controller.source.assembly is not None:
                exploded = QCheckBox("以爆炸狀態顯示")
                exploded.setToolTip("使用組合件的爆炸視圖步驟；由它產生的投影、剖面、細部視圖會跟著")
                exploded.setChecked(bool(view.get("exploded")))
                exploded.clicked.connect(lambda checked: self._run("view_edit", {"view_id": view_id, "exploded": bool(checked)}))
                self.fields["exploded"] = exploded
                form.addRow(exploded)
        if view["kind"] != "harness":
            display = QComboBox()
            for key in DISPLAY_MODES:
                display.addItem(DISPLAY_LABELS[key], key)
            display.setCurrentIndex(display.findData(view.get("display", "hidden_removed")))
            display.activated.connect(lambda _i: self._run("view_edit", {"view_id": view_id, "display": display.currentData()}))
            self.fields["display"] = display
            form.addRow("顯示樣式", display)
            al_forms.tangent_rows(self, form, view)  # 相切邊線 visible / dashed / removed and the thread switch
        if view["kind"] == "section":
            flip = QCheckBox("反向")
            flip.setChecked(bool(view["section"].get("flip")))
            flip.clicked.connect(lambda checked: self._run("view_edit", {"view_id": view_id, "flip": bool(checked)}))
            self.fields["flip"] = flip
            form.addRow(flip)
            hatch = view.get("hatch") or {}
            for key, label, low, high, default, unit in (
                ("hatch_angle", "剖面線角度", -180.0, 180.0, 45.0, "°"), ("hatch_spacing", "剖面線間距", 0.5, 20.0, 3.0, " mm"),
            ):
                spin = spin_for_suffix(unit, self.controller)
                spin.setRange(low, high)
                spin.setDecimals(1)
                spin.setValue(float(hatch.get(key.split("_")[1], default)))
                spin.editingFinished.connect(lambda s=spin, k=key: self._run("view_edit", {"view_id": view_id, k: s.value()}))
                self.fields[key] = spin
                form.addRow(label, spin)
        forms_w.view_feature_rows(self, form, view)
        button = QPushButton("刪除視圖")
        button.clicked.connect(lambda: self._run("view_delete", {"view_id": view_id}))
        self.fields["delete"] = button
        form.addRow(button)

    def _dim_form(self, form: QFormLayout, drawing: dict[str, Any], dim_id: str) -> None:
        from shincad.drawing.model import item_by_id

        dim = item_by_id(drawing, "dimensions", dim_id)
        effective, dangling = self.controller.effective_dimension(dim)
        form.addRow(QLabel(f"<b>{DIM_LABELS[dim['type']]}尺寸　{dim_text({**effective, 'text': ''}).replace(chr(10), ' / ')}</b>"))
        if dangling:
            warning = QLabel(f"<span style='color:#8a7a1e'><b>懸置</b>：{dangling}</span>")
            warning.setWordWrap(True)
            self.fields["dangling"] = warning
            form.addRow(warning)
            if dim["type"] != "callout" and dim.get("source") != "model":
                reattach = QPushButton("重新吸附")
                reattach.setToolTip("綁到尺寸最後顯示位置上的模型頂點或圓心（也可刪除尺寸後重新標註）")
                reattach.clicked.connect(lambda: self._run("dimension_reattach", {"dimension_id": dim_id}))
                self.fields["reattach"] = reattach
                form.addRow(reattach)
        if dim["type"] != "callout":
            forms_w.tolerance_rows(self, form, dim)
        form.addRow("取代文字", self._line("text", dim.get("text", ""), lambda text: self._run("dimension_edit", {"dimension_id": dim_id, "text": text}) if text != dim.get("text", "") else None))
        hint = QLabel("文字可用 <DIM> 代表量測值，例如 <DIM> 通孔")
        hint.setWordWrap(True)
        form.addRow(hint)
        form.addRow(QLabel("來源：模型項目" if dim.get("source") == "model" else "來源：手動（從動尺寸）"))
        button = QPushButton("刪除尺寸")
        button.clicked.connect(lambda: self._run("dimension_delete", {"dimension_id": dim_id}))
        self.fields["delete"] = button
        form.addRow(button)

    def _note_form(self, form: QFormLayout, drawing: dict[str, Any], note_id: str) -> None:
        from shincad.drawing.model import item_by_id

        note = item_by_id(drawing, "notes", note_id)
        form.addRow(QLabel("<b>註解</b>"))
        edit = QPlainTextEdit(note["text"])
        edit.setFixedHeight(90)
        apply = QPushButton("套用文字")
        apply.clicked.connect(lambda: self._run("note_edit", {"note_id": note_id, "text": edit.toPlainText()}) if edit.toPlainText().strip() else None)
        self.fields["text"] = edit
        self.fields["apply"] = apply
        form.addRow(edit)
        form.addRow(apply)
        delete = QPushButton("刪除註解")
        delete.clicked.connect(lambda: self._run("note_delete", {"note_id": note_id}))
        self.fields["delete"] = delete
        form.addRow(delete)


class ToolPanel(QWidget):
    """PropertyManager page of the active tool: its name, a hint, options of the 模型視角 tool and a cancel button."""

    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.title = QLabel("")
        self.title.setStyleSheet("font-weight: bold; font-size: 14px;")
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.hint)
        self.options = QWidget()
        form = QFormLayout(self.options)
        self.orientation = QComboBox()
        for key in ORIENTATIONS:
            self.orientation.addItem(ORIENTATION_LABELS[key], key)
        self.display = QComboBox()
        for key in DISPLAY_MODES:
            self.display.addItem(DISPLAY_LABELS[key], key)
        self.tangent = QCheckBox("顯示相切邊線")
        self.scale = QComboBox()
        self.scale.setEditable(True)
        self.scale.addItem("（沿用圖頁）")
        for value in STANDARD_SCALES:
            self.scale.addItem(format_scale(value))
        form.addRow("視角", self.orientation)
        form.addRow("顯示樣式", self.display)
        form.addRow(self.tangent)
        form.addRow("比例", self.scale)
        layout.addWidget(self.options)
        self.cancel_button = QPushButton("取消（Esc）")
        self.cancel_button.clicked.connect(self.cancelled.emit)
        layout.addWidget(self.cancel_button)
        layout.addStretch(1)

    def show_tool(self, title: str, hint: str, with_view_options: bool) -> None:
        self.title.setText(title)
        self.hint.setText(hint)
        self.options.setVisible(with_view_options)

    def view_options(self) -> dict[str, Any]:
        params: dict[str, Any] = {
            "orientation": self.orientation.currentData(),
            "display": self.display.currentData(),
            "tangent": self.tangent.isChecked(),
        }
        text = self.scale.currentText().strip()
        if text and not text.startswith("（"):
            params["scale"] = text
        return params
