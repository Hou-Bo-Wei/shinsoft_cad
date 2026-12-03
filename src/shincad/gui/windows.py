"""The application's top-level windows: one document per window, opened from each other.

A part opens in a ``MainWindow``, an assembly in an ``AssemblyWindow``, a drawing in a ``DrawingWindow``; this module keeps them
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


def ask_model_file(parent: QWidget | None) -> str:
    """The file dialog of 新建 → 工程圖 (a part or an assembly); tests replace this function."""
    from PySide6.QtWidgets import QFileDialog

    path, _ = QFileDialog.getOpenFileName(parent, "選擇要製作工程圖的零件或組合件", "", "零件／組合件 (*.shcad *.shasm)")
    return path


def ask_drawing_setup(parent: QWidget | None, model_path: str) -> dict | None:
    """Paper size / projection dialog; tests replace this function."""
    from shincad.gui.drawing.setup_dialog import ask_setup

    return ask_setup(parent, model_path)


def open_drawing_window(
    settings: QSettings | None = None, path: str | Path | None = None, parent: QWidget | None = None, *,
    model_path: str | None = None, setup: dict | None = None,
):  # type: ignore[no-untyped-def]
    """Show a drawing window: ``path`` opened, or a new drawing of ``model_path`` (with the ``setup`` options)."""
    from shincad.drawing.fileio import FileFormatError
    from shincad.gui.drawing.window import DrawingWindow

    window = DrawingWindow(settings)
    try:
        if path is not None:
            window.open_path(path)
        elif model_path is not None:
            options = setup or {}
            window.controller.new(
                model_path, sheet_size=options.get("sheet_size", "A3"), orientation=options.get("orientation", "landscape"),
                projection=options.get("projection", "first"), sheet_format=options.get("sheet_format", ""),
            )
            if options.get("standard_views", True) and model_path:
                result = window.controller.execute("view_standard_add", {}, report=False)
                if not result.ok:
                    window.statusBar().showMessage(result.message, 10000)
    except FileFormatError as exc:
        file_ui._show_error(parent or window, "開啟失敗", str(exc))
        window.deleteLater()
        return None
    except Exception as exc:  # noqa: BLE001  (a damaged file must not crash the app)
        file_ui._show_error(parent or window, "開啟失敗", f"無法開啟工程圖檔 '{path}'：{exc}")
        window.deleteLater()
        return None
    _keep(window)
    window.show()
    return window


def new_drawing_from_model(settings: QSettings | None, model_path: str, parent: QWidget | None = None):  # type: ignore[no-untyped-def]
    """「從零件／組合件建立工程圖」: ask the paper setup, then open the drawing window with the standard views."""
    setup = ask_drawing_setup(parent, model_path)
    if setup is None:
        return None
    return open_drawing_window(settings, None, parent, model_path=model_path, setup=setup)


def new_drawing_flow(settings: QSettings | None, parent: QWidget | None = None):  # type: ignore[no-untyped-def]
    """新建 → 工程圖: pick the part / assembly file first."""
    model = ask_model_file(parent)
    if not model:
        return None
    return new_drawing_from_model(settings, model, parent)


def open_any_path(settings: QSettings | None, path: str, parent: QWidget | None = None):  # type: ignore[no-untyped-def]
    """Open a part, assembly or drawing file in a window of its own."""
    lowered = str(path).lower()
    if lowered.endswith(".shdrw"):
        return open_drawing_window(settings, path, parent)
    if lowered.endswith(".shasm"):
        return open_assembly_window(settings, path, parent)
    return open_part_window(settings, path, parent)


def new_document_flow(settings: QSettings | None, parent: QWidget | None = None):  # type: ignore[no-untyped-def]
    """新建 from a window that does not replace its own document: always opens a new window."""
    kind = ask_new_kind(parent)
    if kind == "assembly":
        return open_assembly_window(settings, None, parent)
    if kind == "part":
        return open_part_window(settings, None, parent)
    if kind == "drawing":
        return new_drawing_flow(settings, parent)
    return None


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
