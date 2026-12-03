"""外觀 and 輸出影像: the appearance dialog, its commands (外觀 tab, right-click menu) and 檔案 → 另存影像."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from shincad.core.appearance import PRESETS
from shincad.gui.actions import make_action
from shincad.gui.icons import icon
from shincad.gui.image_export import BACKGROUNDS, MAX_SIZE, ImageOptions, render_image
from shincad.gui.selection import Pick, reference_from_pick

__all__ = ["APPEARANCE_TAB", "AppearanceDialog", "AppearanceTools", "ImageDialog"]

_logger = logging.getLogger("shincad.appearance")
APPEARANCE_TAB = "外觀"
_SCOPE_TEXT = {"part": "整個零件", "body": "所選本體", "face": "所選的面"}


def _swatch_style(color: str) -> str:
    return f"background-color: {color}; border: 1px solid #555; min-width: 56px; min-height: 22px;"


class AppearanceDialog(QDialog):
    """Pick a finish (preset), a colour and a transparency for the target; the result is an appearance dict."""

    def __init__(self, target_text: str, parent: QWidget | None = None, initial: dict | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("appearance_dialog")
        self.setWindowTitle("外觀")
        initial = initial or {}
        self._color = initial.get("color", "#8fb2dc")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"套用到：{target_text}"))
        form = QFormLayout()
        self.preset_combo = QComboBox()
        self.preset_combo.setObjectName("preset_combo")
        self.preset_combo.addItem("（沿用）", "")
        for key, preset in PRESETS.items():
            self.preset_combo.addItem(preset.label, key)
        self.preset_combo.setCurrentIndex(max(0, self.preset_combo.findData(initial.get("preset", ""))))
        form.addRow("光澤／材質", self.preset_combo)
        self.color_check = QCheckBox("指定顏色")
        self.color_check.setChecked("color" in initial)
        self.color_button = QPushButton()
        self.color_button.setObjectName("color_button")
        self.color_button.setStyleSheet(_swatch_style(self._color))
        self.color_button.clicked.connect(self._pick_color)
        form.addRow(self.color_check, self.color_button)
        self.opacity_check = QCheckBox("指定不透明度")
        self.opacity_check.setChecked("opacity" in initial)
        self.opacity_spin = QSpinBox()
        self.opacity_spin.setObjectName("opacity_spin")
        self.opacity_spin.setRange(0, 100)
        self.opacity_spin.setSuffix(" %")
        self.opacity_spin.setValue(int(round(100 * initial.get("opacity", 1.0))))
        form.addRow(self.opacity_check, self.opacity_spin)
        self.specular_check = QCheckBox("指定光澤強度")
        self.specular_check.setChecked("specular" in initial)
        self.specular_spin = QDoubleSpinBox()
        self.specular_spin.setObjectName("specular_spin")
        self.specular_spin.setRange(0.0, 1.0)
        self.specular_spin.setSingleStep(0.05)
        self.specular_spin.setValue(initial.get("specular", 0.5))
        form.addRow(self.specular_check, self.specular_spin)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _pick_color(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._color), self, "選擇顏色")
        if chosen.isValid():
            self._color = chosen.name()
            self.color_button.setStyleSheet(_swatch_style(self._color))
            self.color_check.setChecked(True)

    def appearance(self) -> dict:
        """The appearance dict of what the dialog shows (only what is switched on)."""
        out: dict = {}
        if self.preset_combo.currentData():
            out["preset"] = self.preset_combo.currentData()
        if self.color_check.isChecked():
            out["color"] = self._color
        if self.opacity_check.isChecked():
            out["opacity"] = self.opacity_spin.value() / 100.0
        if self.specular_check.isChecked():
            out["specular"] = self.specular_spin.value()
        return out

    def set_color(self, color: str) -> None:
        """Choose the colour without the colour dialog (tests, scripts)."""
        self._color = color
        self.color_check.setChecked(True)
        self.color_button.setStyleSheet(_swatch_style(color))


class ImageDialog(QDialog):
    """Size, background and anti-aliasing of an exported image."""

    SIZES = {"1280 x 720": (1280, 720), "1920 x 1080": (1920, 1080), "2560 x 1440": (2560, 1440), "3840 x 2160": (3840, 2160)}

    def __init__(self, parent: QWidget | None = None, options: ImageOptions | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("image_dialog")
        self.setWindowTitle("另存影像")
        options = options or ImageOptions()
        form = QFormLayout()
        self.size_combo = QComboBox()
        self.size_combo.setObjectName("size_combo")
        for text, size in self.SIZES.items():
            self.size_combo.addItem(text, size)
        self.size_combo.addItem("自訂", None)
        index = self.size_combo.findData((options.width, options.height))
        self.size_combo.setCurrentIndex(index if index >= 0 else self.size_combo.count() - 1)
        form.addRow("影像大小", self.size_combo)
        self.width_spin = QSpinBox()
        self.width_spin.setObjectName("width_spin")
        self.height_spin = QSpinBox()
        self.height_spin.setObjectName("height_spin")
        for spin, value in ((self.width_spin, options.width), (self.height_spin, options.height)):
            spin.setRange(16, MAX_SIZE)
            spin.setSuffix(" 像素")
            spin.setValue(value)
        form.addRow("寬", self.width_spin)
        form.addRow("高", self.height_spin)
        self.background_combo = QComboBox()
        self.background_combo.setObjectName("background_combo")
        for key, text in BACKGROUNDS.items():
            self.background_combo.addItem(text, key)
        self.background_combo.setCurrentIndex(max(0, self.background_combo.findData(options.background)))
        form.addRow("背景", self.background_combo)
        self.antialias_combo = QComboBox()
        self.antialias_combo.setObjectName("antialias_combo")
        for factor, text in ((1, "關"), (2, "2 倍超取樣"), (3, "3 倍超取樣"), (4, "4 倍超取樣")):
            self.antialias_combo.addItem(text, factor)
        self.antialias_combo.setCurrentIndex(max(0, self.antialias_combo.findData(options.antialias)))
        form.addRow("anti-aliasing 平滑邊緣", self.antialias_combo)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.size_combo.currentIndexChanged.connect(self._preset_chosen)

    def _preset_chosen(self) -> None:
        size = self.size_combo.currentData()
        if size is not None:
            self.width_spin.setValue(size[0])
            self.height_spin.setValue(size[1])

    def options(self) -> ImageOptions:
        return ImageOptions(
            self.width_spin.value(), self.height_spin.value(), self.background_combo.currentData(), self.antialias_combo.currentData()
        )


class AppearanceTools(QObject):
    """Window glue: the 外觀 tab, the right-click entry and 另存影像."""

    def __init__(self, window: QMainWindow) -> None:
        super().__init__(window)
        self.window = window
        #: Replaceable for tests: ``(dialog)`` runs it instead of ``exec()``.
        self.run_dialog = lambda dialog: dialog.exec()
        #: ``(parent, suggested name) -> path or ""``; replaceable for tests.
        self.ask_path = self._ask_path
        self.last_options = ImageOptions()
        self.apply_action: QAction = make_action(
            window, "外觀…", "appearance", "設定所選的面、本體（沒選取時是整個零件）的顏色、光澤與透明度", self.apply_appearance
        )
        self.clear_action: QAction = make_action(
            window, "清除外觀", "appearance_clear", "清除所選的面或本體的外觀（沒選取時清除整個零件的所有外觀）", self.clear_appearance
        )
        self.image_action: QAction = make_action(
            window, "另存影像…", "save_image", "把目前的視圖存成 PNG 影像（可選大小、背景與平滑邊緣）", self.save_image
        )

    # -- menus and tab -------------------------------------------------------------------------------

    def command_items(self) -> list:
        return [self.apply_action, self.clear_action, None, self.image_action]

    def add_to_file_menu(self, menu, before=None) -> None:  # type: ignore[no-untyped-def]
        """``檔案 → 另存影像…`` (placed before ``before`` when given)."""
        if before is not None:
            menu.insertAction(before, self.image_action)
        else:
            menu.addAction(self.image_action)

    def add_context_actions(self, menu, pick: Pick | None) -> None:  # type: ignore[no-untyped-def]
        """右鍵 → 外觀 for a face or a body."""
        if pick is None or pick.kind not in ("face", "body"):
            return
        if menu.actions():
            menu.addSeparator()
        menu.addAction(icon("appearance"), "外觀…", self.apply_appearance)
        menu.addAction(icon("appearance_clear"), "清除外觀", self.clear_appearance)

    def refresh_state(self) -> None:
        controller = self.window.controller  # type: ignore[attr-defined]
        frozen = self.window.sketch_editor.active or controller.locked  # type: ignore[attr-defined]
        has_shape = controller.part is not None and controller.part.shape is not None
        self.apply_action.setEnabled(not frozen and has_shape)
        self.clear_action.setEnabled(not frozen and controller.part is not None)
        self.image_action.setEnabled(has_shape)

    # -- the target ----------------------------------------------------------------------------------

    def target(self) -> tuple[str, list[dict]]:
        """``(scope, references)`` of the selection: faces, else bodies, else the whole part."""
        window = self.window
        shape = window.controller.display_shape  # type: ignore[attr-defined]
        selection = window.selection  # type: ignore[attr-defined]
        for kind, scope in (("face", "face"), ("body", "body")):
            picks = selection.of_kind(kind)
            refs = [r for r in (reference_from_pick(p, shape) for p in picks) if r is not None]
            if refs:
                return scope, refs
        return "part", []

    def _current_appearance(self, scope: str, refs: list[dict]) -> dict:
        part = self.window.controller.part  # type: ignore[attr-defined]
        for entry in getattr(part, "appearances", []):
            if entry.get("scope") == scope and (scope == "part" or entry.get("ref") == (refs[0] if refs else None)):
                return dict(entry["appearance"])
        return {}

    # -- commands ------------------------------------------------------------------------------------

    def apply_appearance(self) -> bool:
        controller = self.window.controller  # type: ignore[attr-defined]
        part = controller.part
        if part is None:
            return False
        scope, refs = self.target()
        text = _SCOPE_TEXT[scope] + (f"（{len(refs)} 個）" if refs else "")
        dialog = AppearanceDialog(text, self.window, self._current_appearance(scope, refs))
        try:
            self.run_dialog(dialog)
            if dialog.result() != QDialog.DialogCode.Accepted:
                return False
            appearance = dialog.appearance()
        finally:
            dialog.deleteLater()
        if not appearance:
            return False
        return self.set_appearance(scope, refs, appearance)

    def set_appearance(self, scope: str, refs: list[dict], appearance: dict | None) -> bool:
        controller = self.window.controller  # type: ignore[attr-defined]
        params: dict = {"part_id": controller.part_id, "scope": scope, "appearance": appearance}
        if scope != "part":
            params["targets"] = refs
        return bool(controller.execute("part_appearance_set", params).ok)

    def clear_appearance(self) -> bool:
        controller = self.window.controller  # type: ignore[attr-defined]
        if controller.part is None:
            return False
        scope, refs = self.target()
        if scope == "part":
            return bool(controller.execute("part_appearance_set", {"part_id": controller.part_id, "clear_all": True}).ok)
        return self.set_appearance(scope, refs, None)

    # -- image ---------------------------------------------------------------------------------------

    @staticmethod
    def _ask_path(parent: QWidget, suggested: str) -> str:
        path, _ = QFileDialog.getSaveFileName(parent, "另存影像", suggested, "PNG 影像 (*.png)")
        return path

    def save_image(self) -> bool:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        if controller.part is None or controller.part.shape is None:
            return False
        dialog = ImageDialog(window, self.last_options)
        try:
            self.run_dialog(dialog)
            if dialog.result() != QDialog.DialogCode.Accepted:
                return False
            options = dialog.options()
        finally:
            dialog.deleteLater()
        suggested = str(Path(controller.path).with_suffix(".png")) if getattr(controller, "path", None) else f"{controller.part.name}.png"
        path = self.ask_path(window, suggested)
        if not path:
            return False
        return self.export_image(path, options)

    def export_image(self, path: str, options: ImageOptions) -> bool:
        """Render the current view into ``path``; the result is reported in the status bar."""
        window = self.window
        if not str(path).lower().endswith(".png"):
            path = f"{path}.png"
        try:
            extra = list(window.viewport_sync.threads.actors)  # type: ignore[attr-defined]
            section = getattr(window.viewport, "section_view", None)  # type: ignore[attr-defined]
            if section is not None and section.active:
                extra += section.export_actors()  # the cut is clipped on the shared mappers; the caps close it
            width, height = render_image(window.viewport.scene, path, options, extra_actors=extra)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001  (a failed export is reported, not raised)
            _logger.exception("image export failed")
            window.statusBar().showMessage(f"影像輸出失敗：{exc}", 8000)
            return False
        self.last_options = options
        window.statusBar().showMessage(f"已輸出影像 {path}（{width} x {height}）", 8000)
        return True
