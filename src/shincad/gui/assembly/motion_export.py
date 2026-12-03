"""匯出動畫 of the 動作研究: render one run frame by frame, write a PNG sequence and / or an animated GIF."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from shincad.assembly.animation_export import frame_count, write_gif, write_png_sequence
from shincad.gui.assembly.motion_panel import MotionPanel
from shincad.gui.image_export import ImageOptions, render_image_array

_logger = logging.getLogger("shincad.gui")
__all__ = ["ExportOptions", "MotionExportDialog", "export_animation"]

FORMATS = {"png": "PNG 影格序列", "gif": "動畫 GIF", "both": "兩者都要"}
#: Frames above this make the export refuse (a minute of 30 fps is plenty).
MAX_FRAMES = 3000


@dataclass
class ExportOptions:
    folder: Path
    name: str = "動作研究"
    format: str = "gif"
    width: int = 960
    height: int = 540
    fps: int = 15
    antialias: int = 2
    background: str = "current"


@dataclass
class ExportResult:
    frames: int
    png_files: list[Path] = field(default_factory=list)
    gif_file: Path | None = None


class ExportCancelled(Exception):
    """The user cancelled the export."""


def export_animation(
    panel: MotionPanel,
    options: ExportOptions,
    progress: Callable[[int, int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> ExportResult:
    """Render the panel's current driver over one run into files. The live display is restored afterwards."""
    if panel.driver is None:
        raise ValueError("沒有可匯出的動作（請先建立馬達或關鍵影格）")
    duration = panel.duration
    if duration <= 1e-9:
        raise ValueError("動作的長度是 0 秒，沒有東西可匯出")
    count = frame_count(duration, options.fps)
    if count > MAX_FRAMES:
        raise ValueError(f"會產生 {count} 張影格（上限 {MAX_FRAMES}），請降低每秒張數")
    image_options = ImageOptions(options.width, options.height, options.background, options.antialias).validated()
    keep = panel.display.poses()
    frames: list[np.ndarray] = []
    try:
        for i, poses in enumerate(panel.animation_frames(count)):
            if cancelled is not None and cancelled():
                raise ExportCancelled()
            panel.display.set_poses(poses, render=False)
            frames.append(render_image_array(panel.display.scene, image_options)[:, :, :3])
            if progress is not None:
                progress(i + 1, count)
    finally:
        panel.display.set_poses(keep)
    result = ExportResult(len(frames))
    folder = Path(options.folder)
    folder.mkdir(parents=True, exist_ok=True)
    if options.format in ("png", "both"):
        result.png_files = write_png_sequence(folder / f"{options.name}_frames" if options.format == "both" else folder, frames, options.name)
    if options.format in ("gif", "both"):
        result.gif_file = folder / f"{options.name}.gif"
        write_gif(result.gif_file, frames, fps=options.fps)
    return result


class MotionExportDialog(QDialog):
    """Asks for format, size, frame rate and place; ``run`` is what the 匯出 button does (tests call it directly)."""

    def __init__(self, panel: MotionPanel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.panel = panel
        self.setWindowTitle("匯出動畫")
        self.result_info: ExportResult | None = None
        form = QFormLayout()
        self.format_combo = QComboBox()
        for key, label in FORMATS.items():
            self.format_combo.addItem(label, key)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(64, 3840)
        self.width_spin.setValue(960)
        self.height_spin = QSpinBox()
        self.height_spin.setRange(64, 2160)
        self.height_spin.setValue(540)
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(1, 60)
        self.fps_spin.setValue(15)
        self.name_edit = QLineEdit("動作研究")
        self.folder_edit = QLineEdit(str(Path.home() / "Pictures"))
        browse = QPushButton("瀏覽…")
        browse.clicked.connect(self._browse)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(browse)
        size_row = QHBoxLayout()
        size_row.addWidget(self.width_spin)
        size_row.addWidget(QLabel("×"))
        size_row.addWidget(self.height_spin)
        form.addRow("格式", self.format_combo)
        form.addRow("影像大小（像素）", size_row)
        form.addRow("每秒張數", self.fps_spin)
        form.addRow("檔名", self.name_edit)
        form.addRow("資料夾", folder_row)
        self.summary = QLabel()
        self.status = QLabel("")
        self.status.setWordWrap(True)
        column = QVBoxLayout(self)
        column.addLayout(form)
        column.addWidget(self.summary)
        column.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.export_button = buttons.addButton("匯出", QDialogButtonBox.ButtonRole.AcceptRole)
        self.export_button.clicked.connect(self.run)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)
        self.fps_spin.valueChanged.connect(self._update_summary)
        self._update_summary()

    def _update_summary(self) -> None:
        duration = self.panel.duration
        if duration > 1e-9:
            frames = frame_count(duration, self.fps_spin.value())
            self.summary.setText(f"動作長度 {duration:.2f} 秒 → {frames} 張影格")
        else:
            self.summary.setText("動作長度是 0 秒")

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "選擇輸出資料夾", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def options(self) -> ExportOptions:
        return ExportOptions(
            Path(self.folder_edit.text()), self.name_edit.text().strip() or "動作研究", str(self.format_combo.currentData()),
            self.width_spin.value(), self.height_spin.value(), self.fps_spin.value(),
        )

    def run(self) -> bool:
        self.status.setText("匯出中…")
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            from PySide6.QtWidgets import QApplication

            def progress(done: int, total: int) -> None:
                self.status.setText(f"匯出中… {done} / {total}")
                QApplication.processEvents()

            self.result_info = export_animation(self.panel, self.options(), progress)
        except (ValueError, OSError) as exc:
            self.status.setText(f"無法匯出：{exc}")
            return False
        except Exception as exc:  # noqa: BLE001
            _logger.exception("animation export failed")
            self.status.setText(f"匯出失敗：{exc}")
            return False
        finally:
            self.unsetCursor()
        info = self.result_info
        where = info.gif_file or (info.png_files[0].parent if info.png_files else self.options().folder)
        self.status.setText(f"已匯出 {info.frames} 張影格：{where}")
        return True
