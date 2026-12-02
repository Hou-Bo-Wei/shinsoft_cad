"""Dialogs of the electrical routing: the editable wire library and 電線指派 (wire list, from/to import/export)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly.library import library
from shincad.assembly.routing_outputs import wire_rows
from shincad.assembly.routing_solve import get_routing_result
from shincad.assembly.routing_wires import WireLibrary, WireSpec, library_path
from shincad.gui.assembly.controller import AssemblyController

CSV_FILTER = "CSV 檔 (*.csv)"
DXF_FILTER = "DXF 檔 (*.dxf)"

LIBRARY_HEADERS = ["名稱", "面積 mm²", "AWG", "外徑 mm", "顏色", "最小彎折半徑 mm", "芯線顏色（電纜，逗號分隔）"]
WIRE_HEADERS = ["電線編號", "規格", "顏色", "從", "至", "長度 (mm)", "經過的佈線", "備註"]


def _pick_open_csv(parent: QWidget) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "匯入從／至清單", "", CSV_FILTER)
    return path


def _pick_save(parent: QWidget, title: str, suggested: str, file_filter: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, title, suggested, file_filter)
    return path


def _tell(parent: QWidget, title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)


class WireLibraryDialog(QDialog):
    """Editable table of the wire / cable specs; saved to the user's ``wires.json``."""

    def __init__(self, parent: QWidget | None = None, path: str | Path | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("電線庫")
        self.resize(820, 420)
        self._path = Path(path) if path is not None else library_path()
        try:
            self.library = WireLibrary.load(self._path)
            load_error = ""
        except ValueError as exc:
            self.library = WireLibrary()
            load_error = str(exc)
        layout = QVBoxLayout(self)
        self.note = QLabel(load_error or f"電線庫檔案：{self._path}")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.table = QTableWidget(0, len(LIBRARY_HEADERS))
        self.table.setHorizontalHeaderLabels(LIBRARY_HEADERS)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.add_button = QPushButton("新增規格")
        self.remove_button = QPushButton("刪除所選")
        self.reset_button = QPushButton("還原預設")
        for button in (self.add_button, self.remove_button, self.reset_button):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #c0392b;")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.add_button.clicked.connect(self.add_row)
        self.remove_button.clicked.connect(self.remove_selected)
        self.reset_button.clicked.connect(self.reset_defaults)
        self._fill()

    def _fill(self) -> None:
        self.table.setRowCount(0)
        for spec in self.library.specs:
            self.add_row(spec)

    def add_row(self, spec: WireSpec | None | bool = None) -> None:
        if not isinstance(spec, WireSpec):
            spec = WireSpec("新規格", 0.0, 0, 2.0, "黑", 8.0)
        row = self.table.rowCount()
        self.table.insertRow(row)
        values = [
            spec.name, f"{spec.size_mm2:g}", str(spec.awg), f"{spec.outer_diameter:g}", spec.color,
            f"{spec.bend_radius:g}", ", ".join(spec.cores),
        ]
        for column, text in enumerate(values):
            self.table.setItem(row, column, QTableWidgetItem(text))

    def remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)

    def reset_defaults(self) -> None:
        self.library = WireLibrary()
        self._fill()

    def specs_from_table(self) -> list[WireSpec]:
        """The table as specs (``ValueError`` in zh-TW on a bad cell)."""
        specs: list[WireSpec] = []
        for row in range(self.table.rowCount()):
            def cell(column: int, _row: int = row) -> str:
                item = self.table.item(_row, column)
                return item.text().strip() if item is not None else ""

            name = cell(0)
            try:
                spec = WireSpec(
                    name=name,
                    size_mm2=float(cell(1) or 0),
                    awg=int(float(cell(2) or 0)),
                    outer_diameter=float(cell(3) or 0),
                    color=cell(4),
                    bend_radius=float(cell(5) or 0),
                    cores=[c.strip() for c in cell(6).replace("，", ",").split(",") if c.strip()],
                )
            except ValueError:
                raise ValueError(f"第 {row + 1} 列有無法讀取的數字") from None
            if not name:
                raise ValueError(f"第 {row + 1} 列沒有名稱")
            specs.append(spec)
        return specs

    def save(self) -> bool:
        try:
            library_new = WireLibrary([])
            for spec in self.specs_from_table():
                library_new.add(spec)
            library_new.save(self._path)
        except (ValueError, OSError) as exc:
            self.error_label.setText(str(exc))
            return False
        self.library = library_new
        self.accept()
        return True


class WireDialog(QDialog):
    """電線指派: the wires of the assembly, adding a wire, from/to import and the output files."""

    def __init__(self, controller: AssemblyController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle("電線指派")
        self.resize(980, 560)
        layout = QVBoxLayout(self)

        self.table = QTableWidget(0, len(WIRE_HEADERS))
        self.table.setHorizontalHeaderLabels(WIRE_HEADERS)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table, 1)

        form = QFormLayout()
        self.spec_combo = QComboBox()
        self.from_component = QComboBox()
        self.from_pin = QComboBox()
        self.to_component = QComboBox()
        self.to_pin = QComboBox()
        self.number_edit = QLineEdit()
        self.number_edit.setPlaceholderText("自動（W1、W2…；電纜 C1…）")
        ends = QHBoxLayout()
        for text, component, pin in (("從", self.from_component, self.from_pin), ("至", self.to_component, self.to_pin)):
            ends.addWidget(QLabel(text))
            ends.addWidget(component, 1)
            ends.addWidget(pin)
        form.addRow("規格", self.spec_combo)
        form.addRow("兩端", ends)
        form.addRow("編號", self.number_edit)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.add_button = QPushButton("新增電線")
        self.delete_button = QPushButton("刪除所選")
        self.library_button = QPushButton("電線庫…")
        row.addWidget(self.add_button)
        row.addWidget(self.delete_button)
        row.addWidget(self.library_button)
        row.addStretch(1)
        row.addWidget(QLabel("額外長度"))
        self.extra_spin = QDoubleSpinBox()
        self.extra_spin.setRange(0.0, 200.0)
        self.extra_spin.setDecimals(1)
        self.extra_spin.setSuffix(" %")
        self.extra_spin.setToolTip("預留的鬆弛與剝線長度，加在每條電線的 3D 路徑長度上")
        row.addWidget(self.extra_spin)
        layout.addLayout(row)
        files = QHBoxLayout()
        self.import_button = QPushButton("匯入從／至清單…")
        self.export_fromto_button = QPushButton("匯出從／至清單…")
        self.export_list_button = QPushButton("匯出電線清單…")
        self.export_flat_button = QPushButton("匯出攤平佈線（DXF）…")
        for button in (self.import_button, self.export_fromto_button, self.export_list_button, self.export_flat_button):
            files.addWidget(button)
        layout.addLayout(files)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        close.accepted.connect(self.accept)
        layout.addWidget(close)

        self.add_button.clicked.connect(self.add_wire)
        self.delete_button.clicked.connect(self.delete_selected)
        self.library_button.clicked.connect(self.edit_library)
        self.import_button.clicked.connect(self.import_fromto)
        self.export_fromto_button.clicked.connect(self.export_fromto)
        self.export_list_button.clicked.connect(self.export_wire_list)
        self.export_flat_button.clicked.connect(self.export_flatten)
        self.from_component.currentIndexChanged.connect(lambda _i: self._fill_pins(self.from_component, self.from_pin))
        self.to_component.currentIndexChanged.connect(lambda _i: self._fill_pins(self.to_component, self.to_pin))
        self.extra_spin.editingFinished.connect(self.apply_extra)
        controller.changed.connect(self.refresh)
        self.refresh()

    # -- content ---------------------------------------------------------------------------------

    def refresh(self) -> None:
        assembly = self.controller.assembly
        result = get_routing_result(self.controller.document)
        rows = wire_rows(assembly, result)
        self.table.setRowCount(len(rows))
        for r, data in enumerate(rows):
            length = "" if data["length"] is None else f"{data['length']:.1f}"
            values = [
                data["number"], data["spec"], data["color"],
                f"{data['from_component']}.{data['from_pin']}", f"{data['to_component']}.{data['to_pin']}",
                length, "、".join(data["routes"]), "；".join(data["notes"]),
            ]
            for c, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, data["id"])
                if data["length"] is None:
                    item.setForeground(Qt.GlobalColor.red)
                self.table.setItem(r, c, item)
        self._fill_components()
        self._fill_specs()
        self.extra_spin.blockSignals(True)
        self.extra_spin.setValue(assembly.routing.extra_pct)
        self.extra_spin.blockSignals(False)

    def _fill_specs(self) -> None:
        current = self.spec_combo.currentText()
        self.spec_combo.clear()
        try:
            names = WireLibrary.load().names()
        except ValueError as exc:
            names = WireLibrary().names()
            self.message.setText(str(exc))
        self.spec_combo.addItems(names)
        if current in names:
            self.spec_combo.setCurrentText(current)

    def _fill_components(self) -> None:
        for combo in (self.from_component, self.to_component):
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for component in self.controller.assembly.components:
                if any(p.kind == "cpoint" for p in library.routing_points(component.part_path)):
                    combo.addItem(component.name, component.id)
            index = combo.findData(current)
            combo.setCurrentIndex(max(0, index))
            combo.blockSignals(False)
        self._fill_pins(self.from_component, self.from_pin)
        self._fill_pins(self.to_component, self.to_pin)

    def _fill_pins(self, component_combo: QComboBox, pin_combo: QComboBox) -> None:
        current = pin_combo.currentText()
        pin_combo.clear()
        component = next((c for c in self.controller.assembly.components if c.id == component_combo.currentData()), None)
        if component is None:
            return
        pins = [pin for p in library.routing_points(component.part_path) if p.kind == "cpoint" for pin in p.pins]
        pin_combo.addItems(pins)
        if current in pins:
            pin_combo.setCurrentText(current)

    def wire_ids(self) -> list[str]:
        return [self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in range(self.table.rowCount())]

    # -- actions -------------------------------------------------------------------------------------

    def _run(self, name: str, params: dict) -> bool:
        result = self.controller.execute(name, params, report=False)
        text = result.message if not result.ok else (result.message or "完成")
        skipped = result.data.get("skipped") if result.ok else None
        if skipped:
            text += "\n略過的列：" + "；".join(
                f"第 {item['line']} 列 {item['number']}：{item['reason']}" for item in skipped
            )
        self.message.setText(text)
        return result.ok

    def add_wire(self) -> bool:
        if self.from_component.currentData() is None or self.to_component.currentData() is None:
            self.message.setText("組合件中沒有帶連接點的零組件，請先插入電氣零件。")
            return False
        params = {
            "spec": self.spec_combo.currentText(),
            "start": {"component": self.from_component.currentData(), "pin": self.from_pin.currentText()},
            "end": {"component": self.to_component.currentData(), "pin": self.to_pin.currentText()},
        }
        spec = WireLibrary.load().get(self.spec_combo.currentText())
        if spec is not None and spec.is_cable:
            params["start"] = {"component": params["start"]["component"], "pins": [params["start"]["pin"]]}
            params["end"] = {"component": params["end"]["component"], "pins": [params["end"]["pin"]]}
        if self.number_edit.text().strip():
            params["number"] = self.number_edit.text().strip()
        return self._run("wire_assign", params)

    def delete_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        ids = [self.table.item(r, 0).data(Qt.ItemDataRole.UserRole) for r in rows]
        for wire_id in dict.fromkeys(ids):
            self._run("wire_delete", {"wire_id": wire_id})

    def apply_extra(self) -> None:
        if abs(self.extra_spin.value() - self.controller.assembly.routing.extra_pct) > 1e-9:
            self._run("routing_settings", {"extra_pct": self.extra_spin.value()})

    def edit_library(self) -> None:
        dialog = WireLibraryDialog(self)
        dialog.exec()
        dialog.deleteLater()
        self._fill_specs()

    def import_fromto(self) -> bool:
        path = _pick_open_csv(self)
        if not path:
            return False
        ok = self._run("wire_fromto_import_file", {"path": path, "replace": False})
        return ok

    def export_fromto(self) -> bool:
        path = _pick_save(self, "匯出從／至清單", "從至清單.csv", CSV_FILTER)
        return bool(path) and self._run("wire_fromto_export", {"path": path})

    def export_wire_list(self) -> bool:
        path = _pick_save(self, "匯出電線清單", "電線清單.csv", CSV_FILTER)
        return bool(path) and self._run("wire_list_export", {"path": path})

    def export_flatten(self) -> bool:
        path = _pick_save(self, "匯出攤平佈線（DXF）", "攤平佈線.dxf", DXF_FILTER)
        return bool(path) and self._run("harness_flatten_export", {"path": path})
