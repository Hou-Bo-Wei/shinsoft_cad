"""材質: the 編輯材質 dialog (opened from the FeatureManager's 材質 item) and the window glue around it."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from shincad.core.materials import CUSTOM_CATEGORY, Material, MaterialError, MaterialLibrary, normalize_color

if TYPE_CHECKING:
    from shincad.gui.document_controller import DocumentController

__all__ = ["MaterialDialog", "MaterialTools"]

_logger = logging.getLogger("shincad.materials")
_NAME_ROLE = int(Qt.ItemDataRole.UserRole)


def _swatch_style(color: str) -> str:
    return f"background-color: {color}; border: 1px solid #555; min-width: 56px; min-height: 22px;"


class MaterialDialog(QDialog):
    """Pick a material from the library (or edit the library) and assign it to the current part."""

    def __init__(self, controller: "DocumentController", parent: QWidget | None = None, library: MaterialLibrary | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self.library = library if library is not None else MaterialLibrary.load()
        self.setObjectName("material_dialog")
        self.setWindowTitle("編輯材質")
        self._loading = False
        self._color = "#c0c0c0"
        self._build()
        self._fill_tree()
        part = controller.part
        current = part.material.get("name") if part is not None and part.material else None
        if not (current and self.select(current)):
            self._select_first()
        self.resize(760, 480)

    # -- layout --------------------------------------------------------------------------------------

    def _build(self) -> None:
        root = QVBoxLayout(self)
        body = QHBoxLayout()
        root.addLayout(body, 1)

        self.tree = QTreeWidget(self)
        self.tree.setHeaderHidden(True)
        self.tree.setMinimumWidth(240)
        self.tree.currentItemChanged.connect(self._on_current_changed)
        self.tree.itemDoubleClicked.connect(lambda *_: self.apply())
        body.addWidget(self.tree, 2)

        right = QVBoxLayout()
        body.addLayout(right, 3)
        box = QGroupBox("材質屬性", self)
        form = QFormLayout(box)
        self.name_edit = QLineEdit(self)
        self.category_edit = QLineEdit(self)
        self.density = self._spin(0.01, 30000.0, 2, " kg/m³")
        self.modulus = self._spin(0.0, 2000.0, 3, " GPa")
        self.poisson = self._spin(0.0, 0.499, 3, "")
        self.yield_strength = self._spin(0.0, 20000.0, 1, " MPa")
        self.color_button = QPushButton("", self)
        self.color_button.setToolTip("按一下選擇材質顏色")
        self.color_button.clicked.connect(self._pick_color)
        form.addRow("名稱", self.name_edit)
        form.addRow("分類", self.category_edit)
        form.addRow("密度", self.density)
        form.addRow("彈性係數 E", self.modulus)
        form.addRow("浦松比 ν", self.poisson)
        form.addRow("降伏強度", self.yield_strength)
        form.addRow("顏色", self.color_button)
        right.addWidget(box)
        for edit in (self.name_edit, self.category_edit):
            edit.textEdited.connect(self._mark_dirty)

        appearance = QGroupBox("顯示", self)
        appearance_layout = QHBoxLayout(appearance)
        self.follow_material = QCheckBox("零件顏色跟隨材質", self)
        self.follow_material.toggled.connect(self._follow_toggled)
        self.override_button = QPushButton("自訂顯示顏色…", self)
        self.override_button.clicked.connect(self._pick_override)
        appearance_layout.addWidget(self.follow_material, 1)
        appearance_layout.addWidget(self.override_button)
        right.addWidget(appearance)
        part = self.controller.part
        override = part.color_override if part is not None else None
        self.follow_material.blockSignals(True)
        self.follow_material.setChecked(override is None)
        self.follow_material.blockSignals(False)
        self.override_button.setEnabled(override is not None or False)
        self.override_button.setStyleSheet(_swatch_style(override) if override else "")
        right.addStretch(1)

        self.message = QLabel("", self)
        self.message.setWordWrap(True)
        root.addWidget(self.message)

        buttons = QHBoxLayout()
        root.addLayout(buttons)
        self.new_button = QPushButton("新增", self)
        self.new_button.setToolTip("複製目前選取的材質成一筆新的自訂材質")
        self.delete_button = QPushButton("刪除", self)
        self.save_button = QPushButton("儲存變更", self)
        self.apply_button = QPushButton("套用", self)
        self.apply_button.setDefault(True)
        self.none_button = QPushButton("不指定材質", self)
        self.close_button = QPushButton("關閉", self)
        for button in (self.new_button, self.delete_button, self.save_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        for button in (self.apply_button, self.none_button, self.close_button):
            buttons.addWidget(button)
        self.new_button.clicked.connect(self.add_copy)
        self.delete_button.clicked.connect(self.delete_selected)
        self.save_button.clicked.connect(self.save_changes)
        self.apply_button.clicked.connect(self.apply)
        self.none_button.clicked.connect(self.clear_material)
        self.close_button.clicked.connect(self.accept)

    def _spin(self, low: float, high: float, decimals: int, suffix: str) -> QDoubleSpinBox:
        spin = QDoubleSpinBox(self)
        spin.setRange(low, high)
        spin.setDecimals(decimals)
        spin.setSuffix(suffix)
        spin.setSingleStep(10.0 if high > 100 else 0.01)
        spin.valueChanged.connect(self._mark_dirty)
        return spin

    # -- tree and selection ----------------------------------------------------------------------------

    def _fill_tree(self) -> None:
        self.tree.clear()
        current = self._current_part_material()
        for category in self.library.categories():
            top = QTreeWidgetItem(self.tree, [category])
            top.setFlags(top.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            for material in self.library.materials:
                if material.category != category:
                    continue
                item = QTreeWidgetItem(top, [material.name + ("  ✓" if material.name == current else "")])
                item.setData(0, _NAME_ROLE, material.name)
            top.setExpanded(True)

    def _current_part_material(self) -> str | None:
        part = self.controller.part
        return part.material.get("name") if part is not None and part.material else None

    def _item_for(self, name: str) -> QTreeWidgetItem | None:
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            for j in range(top.childCount()):
                if top.child(j).data(0, _NAME_ROLE) == name:
                    return top.child(j)
        return None

    def select(self, name: str) -> bool:
        material = self.library.get(name)
        item = self._item_for(material.name) if material else None
        if item is None:
            return False
        self.tree.setCurrentItem(item)
        return True

    def _select_first(self) -> None:
        if self.library.materials:
            self.select(self.library.materials[0].name)

    def selected_name(self) -> str | None:
        item = self.tree.currentItem()
        return item.data(0, _NAME_ROLE) if item is not None else None

    def _on_current_changed(self, item: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None) -> None:
        name = item.data(0, _NAME_ROLE) if item is not None else None
        material = self.library.get(name) if name else None
        self._loading = True
        try:
            if material is not None:
                self.name_edit.setText(material.name)
                self.category_edit.setText(material.category)
                self.density.setValue(material.density)
                self.modulus.setValue(material.elastic_modulus)
                self.poisson.setValue(material.poisson_ratio)
                self.yield_strength.setValue(material.yield_strength)
                self._set_color(material.color)
        finally:
            self._loading = False
        enabled = material is not None
        for widget in (self.name_edit, self.category_edit, self.density, self.modulus, self.poisson, self.yield_strength, self.color_button,
                       self.save_button, self.delete_button, self.new_button, self.apply_button):
            widget.setEnabled(enabled)
        self.save_button.setText("儲存變更")
        self.message.setText("")

    def _set_color(self, color: str) -> None:
        self._color = color
        self.color_button.setStyleSheet(_swatch_style(color))
        self.color_button.setText(color)

    def _mark_dirty(self, *_args) -> None:  # type: ignore[no-untyped-def]
        if not self._loading:
            self.save_button.setText("儲存變更 *")

    # -- editing the library -----------------------------------------------------------------------------

    def _edited(self) -> Material:
        return Material(
            name=self.name_edit.text(),
            density=self.density.value(),
            elastic_modulus=self.modulus.value(),
            poisson_ratio=self.poisson.value(),
            yield_strength=self.yield_strength.value(),
            color=self._color,
            category=self.category_edit.text().strip() or CUSTOM_CATEGORY,
        )

    def _report(self, text: str) -> None:
        self.message.setText(text)

    def set_color(self, color: str) -> None:
        """Set the colour of the material being edited (``#RRGGBB``)."""
        self._set_color(normalize_color(color))
        self._mark_dirty()

    def _pick_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._color), self, "材質顏色")
        if chosen.isValid():
            self.set_color(chosen.name())

    def save_changes(self) -> bool:
        """Write the edited fields into the library entry that is selected (and the library file)."""
        name = self.selected_name()
        if name is None:
            return False
        try:
            edited = self._edited()
            self.library.update(name, edited)
            self.library.save()
        except MaterialError as exc:
            self._report(str(exc))
            return False
        except OSError as exc:
            _logger.warning("could not write the material library", exc_info=True)
            self._report(f"材質庫存檔失敗：{exc}")
            return False
        self._fill_tree()
        self.select(edited.name)
        self._report(f"已儲存「{edited.name}」")
        return True

    def add_copy(self) -> bool:
        """New custom material copied from the selected one."""
        name = self.selected_name()
        source = self.library.get(name) if name else None
        if source is None:
            return False
        number, new_name = 1, f"{source.name} 副本"
        while self.library.get(new_name) is not None:
            number += 1
            new_name = f"{source.name} 副本{number}"
        try:
            self.library.add(Material(new_name, source.density, source.elastic_modulus, source.poisson_ratio, source.color, CUSTOM_CATEGORY, source.yield_strength))
            self.library.save()
        except (MaterialError, OSError) as exc:
            self._report(str(exc))
            return False
        self._fill_tree()
        self.select(new_name)
        self.name_edit.setFocus()
        self.name_edit.selectAll()
        return True

    def delete_selected(self) -> bool:
        name = self.selected_name()
        if name is None:
            return False
        if name == self._current_part_material():
            self._report("這個材質正被目前的零件使用，請先改指定其他材質")
            return False
        try:
            self.library.remove(name)
            self.library.save()
        except (MaterialError, OSError) as exc:
            self._report(str(exc))
            return False
        self._fill_tree()
        self._select_first()
        return True

    # -- the part --------------------------------------------------------------------------------------------

    def apply(self) -> bool:
        """Assign the selected material to the part (unsaved edits are saved to the library first)."""
        name = self.selected_name()
        if name is None:
            return False
        if self.save_button.text().endswith("*") and not self.save_changes():
            return False
        name = self.selected_name() or name
        result = self.controller.execute("part_material_set", {"part_id": self.controller.part.id, "name": name})
        if not result.ok:
            self._report(result.message)
            return False
        self._fill_tree()
        self.select(name)
        self._report(f"已指定材質「{name}」")
        return True

    def clear_material(self) -> bool:
        result = self.controller.execute("part_material_set", {"part_id": self.controller.part.id, "name": ""})
        if not result.ok:
            self._report(result.message)
            return False
        self._fill_tree()
        self._report("已改成未指定材質")
        return True

    def _follow_toggled(self, follow: bool) -> None:
        part = self.controller.part
        if part is None:
            return
        self.override_button.setEnabled(not follow)
        if follow:
            self.controller.execute("part_color_set", {"part_id": part.id, "color": None})
            self.override_button.setStyleSheet("")
        elif part.color_override is None:
            self.set_override(self._color)

    def set_override(self, color: str) -> bool:
        """Show the part in ``color`` instead of its material's colour."""
        part = self.controller.part
        result = self.controller.execute("part_color_set", {"part_id": part.id, "color": color})
        if not result.ok:
            self._report(result.message)
            return False
        self.follow_material.blockSignals(True)
        self.follow_material.setChecked(False)
        self.follow_material.blockSignals(False)
        self.override_button.setEnabled(True)
        self.override_button.setStyleSheet(_swatch_style(color))
        return True

    def _pick_override(self) -> None:
        part = self.controller.part
        start = QColor(part.color_override or self._color)
        chosen = QColorDialog.getColor(start, self, "零件顯示顏色")
        if chosen.isValid():
            self.set_override(chosen.name())


class MaterialTools(QObject):
    """Window glue: opens the dialog from the FeatureManager's 材質 item."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        #: Replaceable for tests: ``(dialog)`` runs it instead of ``exec()``.
        self.run_dialog = lambda dialog: dialog.exec()

    def edit_material(self) -> bool:
        controller = self.window.controller  # type: ignore[attr-defined]
        if controller.part is None:
            return False
        if getattr(self.window, "sketch_editor", None) is not None and self.window.sketch_editor.active:  # type: ignore[attr-defined]
            self.window.statusBar().showMessage("請先結束草圖再編輯材質", 5000)
            return False
        dialog = MaterialDialog(controller, self.window)
        try:
            self.run_dialog(dialog)
        finally:
            dialog.deleteLater()
        return True

