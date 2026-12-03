"""File menu behavior: dialogs and unsaved-changes prompts around DocumentController.

The module-level ``_ask_*`` / ``_pick_*`` / ``_show_*`` helpers are the only
places that open modal UI, so tests can replace them.
"""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from shincad.core.exporting import ExportError, export_filter_string
from shincad.core.fileio import FILE_EXTENSION, FileFormatError
from shincad.core.options import start_path
from shincad.gui.document_controller import DocumentController
from shincad.kernel.imported import IMPORT_EXTENSIONS

NATIVE_FILTER = f"ShinCAD 專案 (*{FILE_EXTENSION})"
ASSEMBLY_EXTENSION = ".shasm"
DRAWING_EXTENSION = ".shdrw"
#: STEP / IGES files open (or insert) as a part's 輸入 body.
CAD_FILTER = "STEP／IGES 實體 (*.step *.stp *.iges *.igs)"
OPEN_FILTER = (
    f"ShinCAD 檔案 (*{FILE_EXTENSION} *{ASSEMBLY_EXTENSION} *{DRAWING_EXTENSION} *.step *.stp *.iges *.igs);;"
    f"零件 (*{FILE_EXTENSION});;組合件 (*{ASSEMBLY_EXTENSION});;工程圖 (*{DRAWING_EXTENSION});;{CAD_FILTER}"
)

SAVE = "save"
DISCARD = "discard"
CANCEL = "cancel"


def _ask_save(parent: QWidget, name: str) -> str:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("ShinCAD")
    box.setText(f"是否儲存變更？\n（{name}）")
    save = box.addButton("儲存", QMessageBox.ButtonRole.AcceptRole)
    discard = box.addButton("不儲存", QMessageBox.ButtonRole.DestructiveRole)
    cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(save)
    box.setEscapeButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    if clicked is save:
        return SAVE
    if clicked is discard:
        return DISCARD
    return CANCEL


def _pick_open_path(parent: QWidget) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "開啟專案", start_path("open"), OPEN_FILTER)
    return path


def _pick_insert_path(parent: QWidget) -> str:
    path, _ = QFileDialog.getOpenFileName(parent, "插入檔案", "", CAD_FILTER)
    return path


def is_cad_file(path: str) -> bool:
    """True for the STEP / IGES files that come in as an imported body."""
    return Path(str(path)).suffix.lower() in IMPORT_EXTENSIONS


def _pick_save_path(parent: QWidget, suggested: str) -> str:
    path, _ = QFileDialog.getSaveFileName(parent, "另存新檔", start_path("save", suggested), NATIVE_FILTER)
    return path


def _pick_export_path(parent: QWidget, suggested: str) -> tuple[str, str]:
    return QFileDialog.getSaveFileName(parent, "匯出", suggested, export_filter_string())


def _show_error(parent: QWidget, title: str, message: str) -> None:
    QMessageBox.critical(parent, title, message)


def _show_info(parent: QWidget, title: str, message: str) -> None:
    QMessageBox.information(parent, title, message)


def _extension_of_filter(selected_filter: str) -> str:
    """First ``*.ext`` of a Qt filter string such as ``STL（網格） (*.stl)``."""
    match = re.search(r"\*(\.[A-Za-z0-9]+)", selected_filter)
    return match.group(1) if match else ""


class FileUi:
    """New / open / save / export flows; every method returns True when it completed."""

    def __init__(self, parent: QWidget, controller: DocumentController) -> None:
        self.parent = parent
        self.controller = controller
        #: Set by the owner to show short status-bar messages.
        self.notify = lambda text: None
        #: Set by the owner: opens a ``.shasm`` file in an assembly window (returns True when it did).
        self.open_assembly = lambda path: False
        #: Set by the owner: opens a ``.shdrw`` file in a drawing window.
        self.open_drawing = lambda path: False

    def confirm_discard(self) -> bool:
        """True when it is fine to drop the current document (saved, or user said so)."""
        if not self.controller.is_dirty:
            return True
        answer = _ask_save(self.parent, self.controller.display_name)
        if answer == SAVE:
            return self.save()
        return answer == DISCARD

    def new(self) -> bool:
        if not self.confirm_discard():
            return False
        self.controller.new()
        return True

    def open(self) -> bool:
        if not self.confirm_discard():
            return False
        path = _pick_open_path(self.parent)
        if not path:
            return False
        return self.open_path(path)

    def open_any(self) -> bool:
        """開啟…: a part replaces this document, an assembly opens in a window of its own."""
        path = _pick_open_path(self.parent)
        if not path:
            return False
        if path.lower().endswith(ASSEMBLY_EXTENSION):
            return bool(self.open_assembly(path))
        if path.lower().endswith(DRAWING_EXTENSION):
            return bool(self.open_drawing(path))
        if not self.confirm_discard():
            return False
        return self.open_path(path)

    def open_cad_file(self, path: str) -> bool:
        """STEP／IGES: a new document whose part starts with the imported body 輸入1."""
        self.controller.new()
        return self._import(path)

    def insert_file(self) -> bool:
        """插入 → 輸入檔案…: add a STEP／IGES file to the current part as one more body."""
        path = _pick_insert_path(self.parent)
        if not path:
            return False
        return self._import(path)

    def _import(self, path: str) -> bool:
        part_id = self.controller.part_id
        if part_id is None:
            return False
        result = self.controller.execute_checked("part_import_file", {"part_id": part_id, "path": str(path)})
        if not result.ok:
            _show_error(self.parent, "輸入失敗", result.message)
            return False
        self.notify(f"已輸入 {Path(path).name}")
        return True

    def open_path(self, path: str) -> bool:
        if str(path).lower().endswith(ASSEMBLY_EXTENSION):
            return bool(self.open_assembly(path))
        if str(path).lower().endswith(DRAWING_EXTENSION):
            return bool(self.open_drawing(path))
        if is_cad_file(path):
            return self.open_cad_file(str(path))
        try:
            self.controller.open(path)
        except FileFormatError as exc:
            _show_error(self.parent, "開啟失敗", str(exc))
            return False
        except Exception as exc:  # noqa: BLE001  (a damaged file must not crash the app)
            _show_error(self.parent, "開啟失敗", f"無法開啟專案檔 '{path}'：{exc}")
            return False
        return True

    def save(self) -> bool:
        if self.controller.path is None:
            return self.save_as()
        return self._write(None)

    def save_as(self) -> bool:
        current = self.controller.path
        suggested = str(current) if current else f"{self.controller.display_name}{FILE_EXTENSION}"
        path = _pick_save_path(self.parent, suggested)
        if not path:
            return False
        return self._write(path)

    def _write(self, path: str | None) -> bool:
        try:
            saved = self.controller.save(path)
        except (FileFormatError, ValueError) as exc:
            _show_error(self.parent, "儲存失敗", str(exc))
            return False
        self.notify(f"已儲存 {saved}")
        return True

    def export(self) -> bool:
        part = self.controller.part
        if part is None:
            _show_error(self.parent, "匯出失敗", "沒有可匯出的零件")
            return False
        path, selected = _pick_export_path(self.parent, part.name)
        if not path:
            return False
        if not Path(path).suffix:
            path += _extension_of_filter(selected)
        try:
            result = self.controller.export(path)
        except ExportError as exc:
            _show_error(self.parent, "匯出失敗", str(exc))
            return False
        if result.warnings:
            _show_info(self.parent, "匯出完成（有警告）", "\n".join(result.warnings))
        self.notify(f"已匯出 {result.path}（{result.format}）")
        return True
