"""Drawing document + session glue (the drawing counterpart of ``AssemblyController``)."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from shincad.core.commands import CommandResult
from shincad.core.document import Document
from shincad.core.session import Session
from shincad.drawing.fileio import DEFAULT_NAME, FILE_EXTENSION, load_drawing, new_drawing_document, save_drawing
from shincad.drawing.model import get_drawing
from shincad.drawing.render import render_sheet
from shincad.drawing.source import ModelSource, source_for
from shincad.gui.busy import BusyIndicator

UNTITLED = DEFAULT_NAME


class DrawingController(QObject):
    """Active drawing document, its session, file path and dirty state."""

    changed = Signal()
    replaced = Signal()
    state_changed = Signal()
    error = Signal(str)
    #: The document was written to a file (the path): recent files, thumbnail and autosave cleanup follow.
    saved = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path: Path | None = None
        self.document: Document
        self.session: Session
        self._saved_state: dict = {}
        self.busy = BusyIndicator()
        self._lock_reason: str | None = None
        self._install(new_drawing_document("", UNTITLED), None)

    def _install(self, document: Document, path: Path | None) -> None:
        self.document = document
        self.session = Session(document)
        self.path = path
        document.add_listener(self._on_notify)
        self._saved_state = document.to_dict(with_view=True)

    # -- lock (the AI assistant is editing) --------------------------------------------------------

    #: The assistant's chat panel reads this (a part document has a part, a drawing does not).
    part = None

    @property
    def locked(self) -> bool:
        return self._lock_reason is not None

    def set_locked(self, reason: str | None) -> None:
        """Refuse user edits, undo/redo, new and open while ``reason`` is set (the assistant uses ``Session``)."""
        if reason != self._lock_reason:
            self._lock_reason = reason
            self.state_changed.emit()

    def _refuse(self, report: bool = True) -> CommandResult:
        message = f"{self._lock_reason}，請等它完成或按「停止」"
        if report:
            self.error.emit(message)
        return CommandResult(ok=False, message=message)

    # -- lifecycle --------------------------------------------------------------------------------

    def new(self, model_path: str = "", **options) -> None:  # type: ignore[no-untyped-def]
        if self.locked:
            raise RuntimeError(self._lock_reason)
        self._install(new_drawing_document(model_path, UNTITLED, **options), None)
        self._announce()

    def open(self, path: str | os.PathLike) -> None:
        """Load a ``.shdrw`` file; ``FileFormatError`` leaves the current document alone."""
        if self.locked:
            raise RuntimeError(self._lock_reason)
        with self.busy.guard():
            document = load_drawing(path)
            self._install(document, Path(path))
            self._announce()

    def save(self, path: str | os.PathLike | None = None) -> Path:
        target = Path(path) if path is not None else self.path
        if target is None:
            raise ValueError("尚未指定儲存路徑")
        if not target.suffix:
            target = target.with_suffix(FILE_EXTENSION)
        save_drawing(self.document, target)
        self.path = target
        self._saved_state = self.document.to_dict(with_view=True)
        self.state_changed.emit()
        self.saved.emit(str(target))
        return target

    def _announce(self) -> None:
        self.replaced.emit()
        self.changed.emit()
        self.state_changed.emit()

    # -- state ---------------------------------------------------------------------------------------

    @property
    def drawing(self) -> dict:
        return get_drawing(self.document)

    @property
    def source(self) -> ModelSource:
        return source_for(self.drawing)

    @property
    def is_dirty(self) -> bool:
        return self.document.to_dict(with_view=True) != self._saved_state

    @property
    def display_name(self) -> str:
        return self.path.stem if self.path is not None else self.document.name

    def window_title(self) -> str:
        return f"ShinCAD 工程圖 - {self.display_name}{'*' if self.is_dirty else ''}"

    def effective_dimension(self, dim: dict) -> tuple[dict, str]:
        """The dimension as it is drawn now (followed the model) and the 懸置 reason, if any."""
        from shincad.drawing.model import item_by_id
        from shincad.drawing.resolve import resolve_dimension

        try:
            return resolve_dimension(self.drawing, dim, item_by_id(self.drawing, "views", dim["view"]), self.source)
        except Exception:  # noqa: BLE001  (a label must never break the tree)
            return dim, ""

    def render(self, sheet_id: str | None = None, *, edit_format: bool = False):  # type: ignore[no-untyped-def]
        with self.busy.guard():
            return render_sheet(self.document, sheet_id, edit_format=edit_format)  # the document: its 文件屬性 style the dimensions

    # -- commands ------------------------------------------------------------------------------------

    def execute(self, name: str, params: dict | None = None, *, report: bool = True) -> CommandResult:
        if self.locked:
            return self._refuse(report)
        with self.busy.guard():
            result = self.session.execute(name, params)
        self.state_changed.emit()
        if report and not result.ok:
            self.error.emit(result.message)
        return result

    def undo(self) -> bool:
        if self.locked:
            self._refuse()
            return False
        with self.busy.guard():
            done = self.session.undo()
        self.state_changed.emit()
        return done

    def redo(self) -> bool:
        if self.locked:
            self._refuse()
            return False
        with self.busy.guard():
            done = self.session.redo()
        self.state_changed.emit()
        return done

    def undo_text(self) -> str:
        label = self.session.undo_label
        return f"復原 {label}" if label else "復原"

    def redo_text(self) -> str:
        label = self.session.redo_label
        return f"重做 {label}" if label else "重做"

    def recompute(self) -> None:
        """重新計算: forget the loaded model and every cached view, then redraw."""
        from shincad.drawing import source, views

        source.invalidate()
        views.clear_cache()
        self.changed.emit()

    def _on_notify(self, _document: Document) -> None:
        self.changed.emit()
        self.state_changed.emit()
