"""The application's top-level windows: one document per window, opened from each other.

A part opens in a ``MainWindow``, an assembly in an ``AssemblyWindow``; this module keeps them
alive and is the one place the windows reach each other through (and the dialogs tests replace).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QWidget

from shincad.gui import file_ui, new_document_dialog

_open: list[QWidget] = []


def _keep(window: QWidget) -> None:
    _open.append(window)
    window.destroyed.connect(lambda *_: _open.remove(window) if window in _open else None)


def open_windows() -> list[QWidget]:
    return list(_open)


def ask_new_kind(parent: QWidget | None) -> str | None:
    """The 新建 dialog (``"part"`` / ``"assembly"`` / ``None``); tests replace this function."""
    return new_document_dialog.ask_new_kind(parent)


def open_assembly_window(settings: QSettings | None = None, path: str | Path | None = None, parent: QWidget | None = None):  # type: ignore[no-untyped-def]
    """Show an assembly window (a new empty assembly, or ``path``); None when the file cannot be opened."""
    from shincad.assembly.fileio import FileFormatError
    from shincad.gui.assembly.window import AssemblyWindow

    window = AssemblyWindow(settings)
    if path is not None:
        try:
            window.open_path(path)
        except FileFormatError as exc:
            file_ui._show_error(parent or window, "開啟失敗", str(exc))
            window.deleteLater()
            return None
        except Exception as exc:  # noqa: BLE001  (a damaged file must not crash the app)
            file_ui._show_error(parent or window, "開啟失敗", f"無法開啟組合件檔 '{path}'：{exc}")
            window.deleteLater()
            return None
    _keep(window)
    window.show()
    return window


def open_part_window(settings: QSettings | None = None, path: str | Path | None = None, parent: QWidget | None = None):  # type: ignore[no-untyped-def]
    """Show a part window (an empty part, or ``path`` loaded); None when the file cannot be opened."""
    from shincad.gui.main_window import MainWindow

    window = MainWindow(settings)
    if path is not None and not window.file_ui.open_path(str(path)):
        window.deleteLater()
        return None
    _keep(window)
    window.show()
    return window
