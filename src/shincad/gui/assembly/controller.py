"""Assembly document + session glue (the assembly counterpart of ``DocumentController``)."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from shincad.assembly.fileio import FILE_EXTENSION, load_assembly, new_assembly_document, save_assembly
from shincad.assembly.model import Assembly, get_assembly
from shincad.assembly.problem import AssemblyStatus, get_status
from shincad.core.commands import CommandResult
from shincad.core.document import Document
from shincad.core.session import Session
from shincad.gui.busy import BusyIndicator

UNTITLED = "未命名組合件"


class AssemblyController(QObject):
    """Active assembly document, its session, file path and dirty state."""

    #: The document changed (command, undo/redo, new/open).
    changed = Signal()
    #: A different document is active (new/open).
    replaced = Signal()
    #: Title, dirty flag, path or undo availability changed.
    state_changed = Signal()
    #: A user-facing error (zh-TW) from a command run with report=True.
    error = Signal(str)
    #: The document was written to a file (the path): recent files, thumbnail and autosave cleanup follow.
    saved = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path: Path | None = None
        self.document: Document
        self.session: Session
        self._saved_state: dict = {}
        self._lock_reason: str | None = None
        self.busy = BusyIndicator()
        self._install(new_assembly_document(UNTITLED), None)

    def _install(self, document: Document, path: Path | None) -> None:
        self.document = document
        self.session = Session(document)
        self.path = path
        document.add_listener(self._on_notify)
        self._saved_state = document.to_dict(with_view=True)

    # -- lock (the AI assistant is editing) --------------------------------------------------

    #: The assistant's chat panel reads this (a part document has a part, an assembly does not).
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

    # -- lifecycle -------------------------------------------------------------------------

    def new(self) -> None:
        if self.locked:
            raise RuntimeError(self._lock_reason)
        self._install(new_assembly_document(UNTITLED), None)
        self._announce()

    def open(self, path: str | os.PathLike) -> None:
        """Load a ``.shasm`` file; ``FileFormatError`` leaves the current document alone."""
        if self.locked:
            raise RuntimeError(self._lock_reason)
        with self.busy.guard():
            document = load_assembly(path)
            self._install(document, Path(path))
            self._announce()

    def save(self, path: str | os.PathLike | None = None) -> Path:
        target = Path(path) if path is not None else self.path
        if target is None:
            raise ValueError("尚未指定儲存路徑")
        if not target.suffix:
            target = target.with_suffix(FILE_EXTENSION)
        save_assembly(self.document, target)
        self.path = target
        self._saved_state = self.document.to_dict(with_view=True)
        self.state_changed.emit()
        self.saved.emit(str(target))
        return target

    def _announce(self) -> None:
        self.replaced.emit()
        self.changed.emit()
        self.state_changed.emit()

    # -- state -------------------------------------------------------------------------------

    @property
    def assembly(self) -> Assembly:
        return get_assembly(self.document)

    @property
    def status(self) -> AssemblyStatus:
        return get_status(self.document)

    @property
    def is_dirty(self) -> bool:
        return self.document.to_dict(with_view=True) != self._saved_state

    @property
    def display_name(self) -> str:
        return self.path.stem if self.path is not None else self.document.name

    def window_title(self) -> str:
        return f"ShinCAD 組合件 - {self.display_name}{'*' if self.is_dirty else ''}"

    # -- commands ------------------------------------------------------------------------------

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

    def _on_notify(self, _document: Document) -> None:
        self.changed.emit()
        self.state_changed.emit()
