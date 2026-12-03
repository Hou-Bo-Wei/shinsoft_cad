"""評估 tab: 量測 (picked faces, edges, vertices) and 質量屬性 (volume, surface area, center of mass)."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QAction, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout

from shincad.core.materials import Material, MaterialError
from shincad.gui.actions import make_action
from shincad.gui.units_ui import mass_report_in_units, units_of_controller
from shincad.kernel import measure
from shincad.kernel.errors import KernelError


#: Density (kg/m³) used for the mass of a part without a material (SolidWorks' default is water).
DEFAULT_DENSITY = 1000.0


class MassPropertiesDialog(QDialog):
    """質量屬性 result: a read-only monospaced report that can be copied."""

    def __init__(self, parent: QMainWindow | None, title: str, text: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName("mass_properties_dialog")
        layout = QVBoxLayout(self)
        self.report = QPlainTextEdit(text, self)
        self.report.setReadOnly(True)
        self.report.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.report.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self.report)
        buttons = QDialogButtonBox(self)
        buttons.addButton("關閉", QDialogButtonBox.ButtonRole.RejectRole)
        copy_button = QPushButton("複製", self)
        copy_button.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.report.toPlainText()))
        buttons.addButton(copy_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        width = self.fontMetrics().horizontalAdvance("0") * (max((len(l) for l in text.splitlines()), default=40) + 6)
        self.resize(min(max(width, 520), 1100), min(max(24 * self.fontMetrics().lineSpacing(), 360), 760))


def _show_dialog(window: QMainWindow, title: str, text: str) -> None:
    if title == "質量屬性":
        dialog = MassPropertiesDialog(window, title, text)
        dialog.exec()
        dialog.deleteLater()
        return
    box = QMessageBox(QMessageBox.Icon.NoIcon, title, text, QMessageBox.StandardButton.Ok, window)
    box.exec()
    box.deleteLater()


class EvaluateTools(QObject):
    """The two evaluation commands of the command manager."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        #: Replaceable for tests: ``(title, text)``.
        self.show_result: Callable[[str, str], None] = self._default_show
        self._measure_tool = None  # Wave BD: created with the first use
        self._mass_annotator = None  # created with the first use (the viewport does not exist yet)
        self._mass_dialog: MassPropertiesDialog | None = None
        self.measure_action: QAction = make_action(
            window, "量測", "measure",
            "量測面、邊、頂點與基準面：在圖形區顯示距離、長度、面積、角度與 XYZ 分量，點選即可加入或移除項目", self.measure,
        )
        self.mass_properties_action: QAction = make_action(
            window, "質量屬性", "mass_props", "計算實體的體積、表面積與質心", self.mass_properties
        )

    def _default_show(self, title: str, text: str) -> None:
        if title == "質量屬性":
            self._show_mass_dialog(text)  # Wave BE: modeless, with the marker and axes in the view
            return
        _show_dialog(self.window, title, text)

    @property
    def measure_tool(self):  # type: ignore[no-untyped-def]
        """The 量測 tool (Wave BD), created on first use."""
        if self._measure_tool is None:
            from shincad.gui.measure_tool import MeasureTool, PartMeasureHost

            self._measure_tool = MeasureTool(self.window, PartMeasureHost(self.window))
        return self._measure_tool

    def measure(self) -> bool:
        """量測: open the tool; what is selected is measured at once, and clicks in the view add or remove items."""
        self.measure_tool.start()
        return True

    def mass_properties(self) -> bool:
        """質量屬性 of the part's solid, with the mass of its material (density 1000 kg/m³ without one)."""
        status = self.window.statusBar()  # type: ignore[attr-defined]
        part = self.window.controller.part  # type: ignore[attr-defined]
        if part is None or part.shape is None:
            status.showMessage("沒有實體可計算質量屬性", 6000)
            return False
        material = None
        if part.material is not None:
            try:
                material = Material.from_dict(part.material)
            except MaterialError:
                material = None
        try:
            props = measure.mass_properties(part.shape, material.density if material else DEFAULT_DENSITY)
        except KernelError as exc:
            status.showMessage(str(exc), 6000)
            return False
        units = units_of_controller(self.window.controller)  # type: ignore[attr-defined]
        if units.is_default:
            self.last_text = measure.mass_report(props, material.name if material else None, part.name)
        else:
            density = props.density if props.density is not None else 0.0
            note = (f"材質：{material.name}（密度 {density:g} kg/m³）" if material
                    else f"材質：<未指定>（以預設密度 {density:g} kg/m³ 計算）")
            self.last_text = mass_report_in_units(props, units, title=f"零件：{part.name}", material_line=note)
        self.last_props = props
        self._annotate_mass(props, material.name if material else None, units)
        self.show_result("質量屬性", self.last_text)
        return True

    # -- 質量屬性 in the graphics area (Wave BE) --------------------------------------------------------------

    @property
    def mass_annotator(self):  # type: ignore[no-untyped-def]
        if self._mass_annotator is None:
            from shincad.gui.mass_display import MassAnnotator

            self._mass_annotator = MassAnnotator(self.window.viewport)  # type: ignore[attr-defined]
            self.window.controller.changed.connect(self._mass_stale)  # type: ignore[attr-defined]
        return self._mass_annotator

    def _annotate_mass(self, props, material_name, units) -> None:  # type: ignore[no-untyped-def]
        """Centre-of-mass marker and principal-axes triad in the view (taken away when the report closes)."""
        self.mass_annotator.show(props.center, props.principal_axes, props.principal_moments, props.mass, units)

    def _mass_stale(self) -> None:
        """The model changed: the marker no longer matches the report."""
        if self._mass_annotator is not None and self._mass_annotator.shown:
            self._mass_annotator.clear()
            if self._mass_dialog is not None:
                self._mass_dialog.report.setPlainText("模型已變更，這份報告已過期。請再執行一次「質量屬性」。" + chr(10) * 2 + self._mass_dialog.report.toPlainText())

    def _show_mass_dialog(self, text: str) -> None:
        """Modeless report: the view (with the marker and axes) stays usable while it is open."""
        from shincad.gui.view_annotations import place_right

        dialog = self._mass_dialog
        if dialog is None:
            dialog = MassPropertiesDialog(self.window, "質量屬性", text)
            dialog.setWindowFlag(Qt.WindowType.Tool, True)
            dialog.finished.connect(self._mass_closed)
            self._mass_dialog = dialog
        else:
            dialog.report.setPlainText(text)
        dialog.show()
        place_right(dialog, self.window.viewport)  # type: ignore[attr-defined]
        dialog.raise_()

    def _mass_closed(self, *_args) -> None:
        if self._mass_annotator is not None:
            self._mass_annotator.clear()
        dialog, self._mass_dialog = self._mass_dialog, None
        if dialog is not None:
            dialog.deleteLater()
