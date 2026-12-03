"""選項 dialog (工具 → 選項): two groups of pages like SolidWorks, 系統選項 (the application) and 文件屬性 (this document).

The dialog only collects: ``system_changes()`` and ``document_changes()`` return what differs from what it was opened with, in the
form of the ``options_set`` and ``document_properties_set`` commands, which the caller runs.
"""

from __future__ import annotations

from collections.abc import Callable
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
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.core.doc_props import ARROW_STYLES, STANDARD_LABELS, TOLERANCE_DISPLAYS, DimensionStandard, DocumentProperties
from shincad.core.options import ASSEMBLY_RIGHT_DRAG, SystemOptions
from shincad.core.units import (
    ANGLE_LABELS,
    ANGLE_UNITS,
    CUSTOM,
    LENGTH_LABELS,
    LENGTH_UNITS,
    MASS_LABELS,
    MASS_UNITS,
    SYSTEM_NAMES,
    SYSTEMS,
    DocUnits,
    format_angle,
    format_length,
    format_mass,
)

__all__ = ["OptionsDialog", "ask_color", "ask_folder"]


def ask_color(initial: str, parent: QWidget | None) -> str | None:
    """Colour chooser (module level so tests can replace it); ``#RRGGBB`` or None."""
    color = QColorDialog.getColor(QColor(initial), parent, "選擇顏色")
    return color.name().upper() if color.isValid() else None


def ask_folder(initial: str, parent: QWidget | None) -> str:
    """Folder chooser (module level so tests can replace it)."""
    return QFileDialog.getExistingDirectory(parent, "選擇資料夾", initial)


class _ColorButton(QPushButton):
    """A button that shows a colour and asks for another when pressed."""

    def __init__(self, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.color = color
        self.setFixedWidth(96)
        self.clicked.connect(self._choose)
        self._refresh()

    def _refresh(self) -> None:
        self.setText(self.color)
        light = QColor(self.color).lightness() > 140
        self.setStyleSheet(f"background: {self.color}; color: {'#000' if light else '#fff'}; border: 1px solid #555;")

    def _choose(self) -> None:
        chosen = ask_color(self.color, self.window())
        if chosen:
            self.set_color(chosen)

    def set_color(self, color: str) -> None:
        self.color = color.upper()
        self._refresh()


class _FolderEdit(QWidget):
    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(text)
        self.edit.setPlaceholderText("（系統預設）")
        browse = QPushButton("瀏覽…")
        browse.clicked.connect(self._browse)
        row.addWidget(self.edit, 1)
        row.addWidget(browse)

    def _browse(self) -> None:
        folder = ask_folder(self.edit.text(), self.window())
        if folder:
            self.edit.setText(folder)

    def text(self) -> str:
        return self.edit.text().strip()


def _spin(low: int, high: int, value: int, suffix: str = "") -> QSpinBox:
    box = QSpinBox()
    box.setRange(low, high)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


def _double(low: float, high: float, value: float, decimals: int = 3, suffix: str = "") -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setDecimals(decimals)
    box.setRange(low, high)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


class OptionsDialog(QDialog):
    """選項. ``props`` None hides the 文件屬性 group (nothing to apply it to)."""

    def __init__(
        self, options: SystemOptions, props: DocumentProperties | None, parent: QWidget | None = None, page: str | None = None,
        open_ai_settings: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("options_dialog")
        self.setWindowTitle("選項")
        self.resize(780, 520)
        self._options = options
        self._props = props
        self._open_ai_settings = open_ai_settings
        self.pages: dict[str, QWidget] = {}
        self._items: dict[str, QTreeWidgetItem] = {}

        column = QVBoxLayout(self)
        body = QHBoxLayout()
        self.tree = QTreeWidget()
        self.tree.setObjectName("options_tree")
        self.tree.setHeaderHidden(True)
        self.tree.setFixedWidth(190)
        self.stack = QStackedWidget()
        body.addWidget(self.tree)
        body.addWidget(self.stack, 1)
        column.addLayout(body, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("確定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)

        system_group = self._group("系統選項")
        self._add_page(system_group, "colors", "背景與顏色", self._build_colors())
        self._add_page(system_group, "view", "檢視", self._build_view())
        self._add_page(system_group, "sketch", "草圖", self._build_sketch())
        self._add_page(system_group, "files", "檔案與自動儲存", self._build_files())
        self._add_page(system_group, "ai", "AI 助手與語言", self._build_ai())
        if props is not None:
            doc_group = self._group("文件屬性")
            self._add_page(doc_group, "units", "單位", self._build_units())
            self._add_page(doc_group, "standard", "尺寸標準", self._build_standard())
            self._add_page(doc_group, "grid", "網格／鎖點", self._build_grid())
        self.tree.expandAll()
        self.tree.currentItemChanged.connect(self._item_changed)
        self.show_page(page or "colors")

    # -- pages -----------------------------------------------------------------------------------

    def _group(self, text: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem([text])
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self.tree.addTopLevelItem(item)
        return item

    def _add_page(self, group: QTreeWidgetItem, key: str, title: str, page: QWidget) -> None:
        item = QTreeWidgetItem(group, [title])
        item.setData(0, Qt.ItemDataRole.UserRole, key)
        page.setObjectName(f"page_{key}")
        self.stack.addWidget(page)
        self.pages[key] = page
        self._items[key] = item

    def show_page(self, key: str) -> None:
        item = self._items.get(key)
        if item is not None:
            self.tree.setCurrentItem(item)

    def current_page(self) -> str:
        item = self.tree.currentItem()
        return str(item.data(0, Qt.ItemDataRole.UserRole)) if item is not None else ""

    def _item_changed(self, item: QTreeWidgetItem | None, _previous: Any) -> None:
        key = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        if key in self.pages:
            self.stack.setCurrentWidget(self.pages[key])

    @staticmethod
    def _form(title: str) -> tuple[QWidget, QFormLayout]:
        page = QWidget()
        outer = QVBoxLayout(page)
        heading = QLabel(f"<b>{title}</b>")
        outer.addWidget(heading)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        outer.addLayout(form)
        outer.addStretch(1)
        return page, form

    def _build_colors(self) -> QWidget:
        page, form = self._form("背景與顏色")
        o = self._options
        self.gradient_check = QCheckBox("漸層背景（上下兩色）")
        self.gradient_check.setChecked(o.background_gradient)
        self.top_color = _ColorButton(o.background_top)
        self.bottom_color = _ColorButton(o.background_bottom)
        self.hover_color = _ColorButton(o.hover_color)
        self.select_color = _ColorButton(o.select_color)
        form.addRow(self.gradient_check)
        form.addRow("背景上方顏色", self.top_color)
        form.addRow("背景下方顏色（單色時用這個）", self.bottom_color)
        form.addRow("游標下的高亮顏色", self.hover_color)
        form.addRow("選取的高亮顏色", self.select_color)
        self.gradient_check.toggled.connect(self.top_color.setEnabled)
        self.top_color.setEnabled(o.background_gradient)
        return page

    def _build_view(self) -> QWidget:
        page, form = self._form("檢視")
        o = self._options
        self.animation_check = QCheckBox("切換視角時使用動畫")
        self.animation_check.setChecked(o.view_animation)
        self.animation_ms = _spin(50, 2000, o.view_animation_ms, " ms")
        self.animation_ms.setToolTip("動畫時間：數字越小越快（預設 350）")
        form.addRow(self.animation_check)
        form.addRow("動畫時間", self.animation_ms)
        self.animation_check.toggled.connect(self.animation_ms.setEnabled)
        self.animation_ms.setEnabled(o.view_animation)
        self.right_drag_combo = QComboBox()
        for key, label in ASSEMBLY_RIGHT_DRAG.items():
            self.right_drag_combo.addItem(label, key)
        self.right_drag_combo.setCurrentIndex(max(0, self.right_drag_combo.findData(o.assembly_right_drag)))
        self.right_drag_combo.setToolTip("組合件中：左鍵拖曳移動零組件；右鍵拖曳的功能在這裡選（不拖曳的右鍵點按一律開啟快顯選單）")
        form.addRow("組合件右鍵拖曳", self.right_drag_combo)
        return page

    def _build_sketch(self) -> QWidget:
        page, form = self._form("草圖（新草圖的網格預設）")
        o = self._options
        self.sys_grid_visible = QCheckBox("顯示網格")
        self.sys_grid_visible.setChecked(o.grid_visible)
        self.sys_grid_snap = QCheckBox("吸附到網格")
        self.sys_grid_snap.setChecked(o.grid_snap)
        self.sys_grid_spacing = _double(0.001, 100000, o.grid_spacing, 3, " mm")
        form.addRow(self.sys_grid_visible)
        form.addRow(self.sys_grid_snap)
        form.addRow("網格間距", self.sys_grid_spacing)
        return page

    def _build_files(self) -> QWidget:
        page, form = self._form("檔案與自動儲存")
        o = self._options
        self.autosave_check = QCheckBox("自動儲存（當機後可以復原）")
        self.autosave_check.setChecked(o.autosave_enabled)
        self.autosave_minutes = _spin(1, 240, o.autosave_minutes, " 分鐘")
        self.recent_max = _spin(0, 50, o.recent_max, " 個")
        self.large_assembly = _spin(0, 100000, o.large_assembly_threshold, " 個零組件")
        self.large_assembly.setSpecialValueText("不使用")
        self.open_folder = _FolderEdit(o.default_open_folder)
        self.save_folder = _FolderEdit(o.default_save_folder)
        form.addRow(self.autosave_check)
        form.addRow("自動儲存間隔", self.autosave_minutes)
        form.addRow("最近開啟的檔案保留", self.recent_max)
        form.addRow("大型組合件模式（輕量化開啟）門檻", self.large_assembly)
        form.addRow("開啟檔案的預設資料夾", self.open_folder)
        form.addRow("另存新檔的預設資料夾", self.save_folder)
        self.autosave_check.toggled.connect(self.autosave_minutes.setEnabled)
        self.autosave_minutes.setEnabled(o.autosave_enabled)
        return page

    def _build_ai(self) -> QWidget:
        page, form = self._form("AI 助手與語言")
        language = QComboBox()
        language.addItem("繁體中文（zh-TW）")
        language.setEnabled(False)
        language.setToolTip("介面語言固定為繁體中文")
        form.addRow("介面語言", language)
        self.ai_button = QPushButton("AI 助手設定…")
        self.ai_button.setToolTip("設定 Claude 金鑰與模型")
        self.ai_button.setEnabled(self._open_ai_settings is not None)
        if self._open_ai_settings is not None:
            self.ai_button.clicked.connect(lambda: self._open_ai_settings())  # type: ignore[misc]
        form.addRow("AI 助手", self.ai_button)
        return page

    def _build_units(self) -> QWidget:
        assert self._props is not None
        units = self._props.units
        page, form = self._form("單位（只影響顯示與輸入，模型內部永遠是 mm）")
        self.system_combo = QComboBox()
        for key in (*SYSTEMS, CUSTOM):
            self.system_combo.addItem(SYSTEM_NAMES[key], key)
        self.length_combo = self._unit_combo(LENGTH_UNITS, LENGTH_LABELS)
        self.angle_combo = self._unit_combo(ANGLE_UNITS, ANGLE_LABELS)
        self.mass_combo = self._unit_combo(MASS_UNITS, MASS_LABELS)
        self.length_decimals = _spin(0, 8, units.length_decimals)
        self.angle_decimals = _spin(0, 8, units.angle_decimals)
        self.mass_decimals = _spin(0, 8, units.mass_decimals)
        form.addRow("單位系統", self.system_combo)
        form.addRow("長度", self._pair(self.length_combo, self.length_decimals))
        form.addRow("角度", self._pair(self.angle_combo, self.angle_decimals))
        form.addRow("質量", self._pair(self.mass_combo, self.mass_decimals))
        self.units_preview = QLabel("")
        self.units_preview.setObjectName("units_preview")
        form.addRow("預覽", self.units_preview)
        self._set_units_widgets(units)
        self.system_combo.activated.connect(self._system_chosen)
        for combo in (self.length_combo, self.angle_combo, self.mass_combo):
            combo.activated.connect(self._unit_chosen)
        for spin in (self.length_decimals, self.angle_decimals, self.mass_decimals):
            spin.valueChanged.connect(lambda _v: self._refresh_preview())
        return page

    @staticmethod
    def _unit_combo(units: dict, labels: dict) -> QComboBox:
        combo = QComboBox()
        for key in units:
            combo.addItem(f"{key}（{labels[key]}）", key)
        return combo

    @staticmethod
    def _pair(combo: QComboBox, decimals: QSpinBox) -> QWidget:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(combo, 1)
        row.addWidget(QLabel("小數位數"))
        row.addWidget(decimals)
        return holder

    def _set_units_widgets(self, units: DocUnits) -> None:
        for combo, key in ((self.system_combo, units.system), (self.length_combo, units.length), (self.angle_combo, units.angle), (self.mass_combo, units.mass)):
            combo.setCurrentIndex(max(0, combo.findData(key)))
        self._refresh_preview()

    def _system_chosen(self, _index: int) -> None:
        system = self.system_combo.currentData()
        if system in SYSTEMS:
            length, angle, mass = SYSTEMS[system]
            self.length_combo.setCurrentIndex(self.length_combo.findData(length))
            self.angle_combo.setCurrentIndex(self.angle_combo.findData(angle))
            self.mass_combo.setCurrentIndex(self.mass_combo.findData(mass))
        self._refresh_preview()

    def _unit_chosen(self, _index: int) -> None:
        triple = (self.length_combo.currentData(), self.angle_combo.currentData(), self.mass_combo.currentData())
        system = next((name for name, t in SYSTEMS.items() if t == triple), CUSTOM)
        self.system_combo.setCurrentIndex(self.system_combo.findData(system))
        self._refresh_preview()

    def chosen_units(self) -> DocUnits:
        return DocUnits(
            self.system_combo.currentData(), self.length_combo.currentData(), self.angle_combo.currentData(), self.mass_combo.currentData(),
            self.length_decimals.value(), self.angle_decimals.value(), self.mass_decimals.value(),
        )

    def _refresh_preview(self) -> None:
        units = self.chosen_units()
        self.units_preview.setText(
            f"100 mm = {format_length(100.0, units, unit=True)}　　90° = {format_angle(90.0, units, unit=True)}　　1000 g = {format_mass(1000.0, units, unit=True)}"
        )

    def _build_standard(self) -> QWidget:
        assert self._props is not None
        standard = self._props.standard
        page, form = self._form("尺寸標準（工程圖與 3D 尺寸的外觀）")
        self.standard_combo = QComboBox()
        for key, label in STANDARD_LABELS.items():
            self.standard_combo.addItem(label, key)
        self.standard_combo.setCurrentIndex(self.standard_combo.findData(standard.name))
        self.arrow_combo = QComboBox()
        for key, label in ARROW_STYLES.items():
            self.arrow_combo.addItem(label, key)
        self.arrow_combo.setCurrentIndex(self.arrow_combo.findData(standard.arrow_style))
        self.text_height = _double(0.5, 50, standard.text_height, 2, " mm")
        self.tolerance_combo = QComboBox()
        for key, label in TOLERANCE_DISPLAYS.items():
            self.tolerance_combo.addItem(label, key)
        self.tolerance_combo.setCurrentIndex(self.tolerance_combo.findData(standard.tolerance_display))
        form.addRow("標準", self.standard_combo)
        form.addRow("箭頭樣式", self.arrow_combo)
        form.addRow("文字高度", self.text_height)
        form.addRow("公差顯示", self.tolerance_combo)
        self.standard_combo.activated.connect(self._standard_chosen)
        return page

    def _standard_chosen(self, _index: int) -> None:
        """Choosing a standard loads its arrow and text height (they stay editable afterwards)."""
        preset = DimensionStandard.preset(self.standard_combo.currentData())
        self.arrow_combo.setCurrentIndex(self.arrow_combo.findData(preset.arrow_style))
        self.text_height.setValue(preset.text_height)

    def _build_grid(self) -> QWidget:
        assert self._props is not None
        grid = self._props.grid
        page, form = self._form("網格／鎖點（這份文件的草圖預設）")
        self.doc_grid_visible = QCheckBox("顯示網格")
        self.doc_grid_visible.setChecked(grid.visible)
        self.doc_grid_snap = QCheckBox("吸附到網格")
        self.doc_grid_snap.setChecked(grid.snap)
        self.doc_grid_spacing = _double(0.001, 100000, grid.spacing, 3, " mm")
        form.addRow(self.doc_grid_visible)
        form.addRow(self.doc_grid_snap)
        form.addRow("網格間距", self.doc_grid_spacing)
        return page

    # -- results ------------------------------------------------------------------------------------

    def system_changes(self) -> dict[str, Any]:
        """Options that differ from what the dialog opened with (the arguments of ``options_set``)."""
        o = self._options
        now: dict[str, Any] = {
            "background_gradient": self.gradient_check.isChecked(), "background_top": self.top_color.color,
            "background_bottom": self.bottom_color.color, "hover_color": self.hover_color.color, "select_color": self.select_color.color,
            "view_animation": self.animation_check.isChecked(), "view_animation_ms": self.animation_ms.value(),
            "assembly_right_drag": self.right_drag_combo.currentData(),
            "grid_visible": self.sys_grid_visible.isChecked(), "grid_snap": self.sys_grid_snap.isChecked(),
            "grid_spacing": self.sys_grid_spacing.value(), "autosave_enabled": self.autosave_check.isChecked(),
            "autosave_minutes": self.autosave_minutes.value(), "recent_max": self.recent_max.value(),
            "large_assembly_threshold": self.large_assembly.value(),
            "default_open_folder": self.open_folder.text(), "default_save_folder": self.save_folder.text(),
        }
        return {key: value for key, value in now.items() if getattr(o, key) != value}

    def document_changes(self) -> dict[str, Any]:
        """Document properties that differ (the arguments of ``document_properties_set``); empty without a document."""
        if self._props is None:
            return {}
        result: dict[str, Any] = {}
        before = self._props
        units, was = self.chosen_units(), before.units
        unit_changes = {k: v for k, v in units.to_dict().items() if v != was.to_dict()[k]}
        if unit_changes:
            if "system" in unit_changes and units.system in SYSTEMS:  # a preset: the name alone says it (decimals separate)
                unit_changes = {k: v for k, v in unit_changes.items() if k in ("system", "length_decimals", "angle_decimals", "mass_decimals")}
            elif "system" in unit_changes:
                unit_changes = {**{k: v for k, v in unit_changes.items() if k != "system"}, "length": units.length, "angle": units.angle, "mass": units.mass}
            result["units"] = unit_changes
        standard = {
            "name": self.standard_combo.currentData(), "arrow_style": self.arrow_combo.currentData(),
            "text_height": self.text_height.value(), "tolerance_display": self.tolerance_combo.currentData(),
        }
        standard_changes = {k: v for k, v in standard.items() if v != before.standard.to_dict()[k]}
        if standard_changes:
            if "name" in standard_changes:  # a new standard loads its presets first; the other fields then overrule them
                standard_changes = {**{k: v for k, v in standard.items() if k != "name"}, "name": standard["name"]}
            result["standard"] = standard_changes
        grid = {"visible": self.doc_grid_visible.isChecked(), "snap": self.doc_grid_snap.isChecked(), "spacing": self.doc_grid_spacing.value()}
        grid_changes = {k: v for k, v in grid.items() if v != before.grid.to_dict()[k]}
        if grid_changes:
            result["grid"] = grid_changes
        return result
