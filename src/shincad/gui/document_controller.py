"""Document + Session glue for the main window (no widgets, no viewport).

Owns the active ``Document`` and its ``Session``, the file path and the dirty
flag. Everything that changes the document goes through ``execute`` so that the
undo history stays complete.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from shincad.core.commands import CommandResult
from shincad.core.document import Document, Part
from shincad.core.features import Feature
from shincad.core.exporting import ExportResult, export_part
from shincad.core.fileio import FILE_EXTENSION, load_document, save_document
from shincad.core.session import Session
from shincad.core.sheetmetal_commands import cached_flat_pattern, is_flat
from shincad.core.sheetmetal_features import SheetMetalError, part_settings
from shincad.gui.busy import BusyIndicator

#: Feature types that only hold parameters of the whole part (the sheet thickness ...): while one is edited the
#: model stays as it is (and is previewed whole) instead of being rolled back to before the feature.
WHOLE_PART_TYPES = ("sheet_metal",)

DEFAULT_PART_NAME = "零件1"
UNTITLED = "未命名"


class DocumentController(QObject):
    """Active document, its session, file path and dirty state."""

    #: The document content changed (command, undo/redo, new/open).
    changed = Signal()
    #: What is shown or hidden changed (``datum_visibility_set``); not an undoable edit.
    view_changed = Signal()
    #: The shape shown (and picked) changed without a document change: a feature form opened or closed.
    display_changed = Signal()
    #: The flat pattern (平板型式) of a sheet-metal part was switched on or off.
    flat_changed = Signal()
    #: A different Document object is now active (new/open).
    replaced = Signal()
    #: Title, dirty flag, path or undo/redo availability changed.
    state_changed = Signal()
    #: A user-facing error message (zh-TW) from a command run with report=True.
    error = Signal(str)
    #: The document was written to a file (the path): recent files, thumbnail and autosave cleanup follow.
    saved = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.path: Path | None = None
        self.document: Document
        self.session: Session
        self._saved_state: dict = {}
        self._edit_context: str | None = None
        self._context_shape = None
        self._lock_reason: str | None = None
        self._was_flat = False
        #: wait cursor + busy bar around anything that rebuilds; the main window attaches the status-bar display
        self.busy = BusyIndicator()
        self._install(self._blank_document(), None)

    # -- document lifecycle ----------------------------------------------------

    @staticmethod
    def _blank_document() -> Document:
        document = Document(name=UNTITLED)
        session = Session(document)
        result = session.execute("part_create", {"name": DEFAULT_PART_NAME})
        if not result.ok:  # pragma: no cover - would be a programming error
            raise RuntimeError(result.message)
        return document

    def _install(self, document: Document, path: Path | None) -> None:
        self._edit_context = None
        self._context_shape = None
        self._was_flat = False
        self.document = document
        self.session = Session(document)
        self.path = path
        document.add_listener(self._on_document_notify)
        document.add_view_listener(self._on_document_view)
        self._saved_state = document.to_dict(with_view=True)

    def _announce_replacement(self) -> None:
        self.replaced.emit()
        self.changed.emit()
        self.view_changed.emit()
        self.state_changed.emit()

    # -- lock (the AI assistant is editing) ----------------------------------------------

    @property
    def locked(self) -> bool:
        return self._lock_reason is not None

    def set_locked(self, reason: str | None) -> None:
        """Refuse user edits, undo/redo, new and open while ``reason`` is set.

        The assistant's request is one open undo group: an edit made now would end up inside it
        and undo/redo would raise. The assistant itself writes through ``Session`` directly.
        """
        if reason != self._lock_reason:
            self._lock_reason = reason
            self.state_changed.emit()

    def _refuse(self, report: bool = True) -> CommandResult:
        message = f"{self._lock_reason}，請等它完成或按「停止」"
        if report:
            self.error.emit(message)
        return CommandResult(ok=False, message=message)

    def new(self) -> None:
        """Start a fresh document with one empty part; history is cleared."""
        if self.locked:
            raise RuntimeError(self._lock_reason)
        self._install(self._blank_document(), None)
        self._announce_replacement()

    def open(self, path: str | os.PathLike) -> None:
        """Load a ``.shcad`` file; raises ``FileFormatError`` and keeps the current document."""
        if self.locked:
            raise RuntimeError(self._lock_reason)
        with self.busy.guard():
            document = load_document(path)
            self._install(document, Path(path))
            self._announce_replacement()

    def save(self, path: str | os.PathLike | None = None) -> Path:
        """Write the document (to ``path`` or the current path); returns the final path."""
        target = Path(path) if path is not None else self.path
        if target is None:
            raise ValueError("尚未指定儲存路徑")
        if not target.suffix:
            target = target.with_suffix(FILE_EXTENSION)
        save_document(self.document, target)
        self.path = target
        self._saved_state = self.document.to_dict(with_view=True)
        self.state_changed.emit()
        self.saved.emit(str(target))
        return target

    def export(self, path: str | os.PathLike, **options) -> ExportResult:
        """Export the active part; raises ``ExportError`` with a zh-TW message."""
        return export_part(self.part, path, **options)

    # -- state -------------------------------------------------------------------

    @property
    def part(self) -> Part | None:
        """The (single) part of this document, or None for a part-less file."""
        return self.document.parts[0] if self.document.parts else None

    @property
    def display_shape(self):  # type: ignore[no-untyped-def]
        """The shape the viewport shows and the user picks on.

        Normally the part's shape. While a feature form is open for feature N it is the
        solid as it was just before N (SolidWorks rolls the model back while a feature is
        edited), so faces and edges that later features changed or removed can still be
        picked, and references made now resolve at that feature's position.
        """
        part = self.part
        if part is None:
            return None
        if self._edit_context is not None:
            return self._context_shape
        if self.flat_mode:
            try:
                return cached_flat_pattern(part).solid
            except SheetMetalError:
                pass  # the part cannot be unfolded right now: show it folded
        return part.shape

    @property
    def flat_mode(self) -> bool:
        """True while the viewport shows the flat pattern of a sheet-metal part (``flat_pattern_set``)."""
        part = self.part
        return part is not None and is_flat(self.document) and part_settings(part) is not None

    @property
    def edit_context(self) -> str | None:
        """Id of the feature whose form is open (the display is rolled back to before it), or None."""
        return self._edit_context

    def set_edit_context(self, feature_id: str | None) -> None:
        """Show the solid as it was before ``feature_id`` (None: the final shape again)."""
        before = self.display_shape
        self._edit_context = feature_id
        self._refresh_context()
        if self.display_shape is not before:
            self.display_changed.emit()

    def _refresh_context(self) -> None:
        part = self.part
        feature_id = self._edit_context
        if feature_id is not None and part is not None and any(f.id == feature_id for f in part.features):
            whole = part.find(feature_id).type in WHOLE_PART_TYPES
            self._context_shape = part.shape if whole else part.shape_before(feature_id)
        else:
            self._edit_context = None
            self._context_shape = None

    @property
    def part_id(self) -> str | None:
        part = self.part
        return part.id if part is not None else None

    @property
    def is_dirty(self) -> bool:
        return self.document.to_dict(with_view=True) != self._saved_state

    @property
    def display_name(self) -> str:
        return self.path.stem if self.path is not None else self.document.name

    def window_title(self) -> str:
        return f"ShinCAD - {self.display_name}{'*' if self.is_dirty else ''}"

    def preview_feature(self, type_name: str, params: dict, feature_id: str | None = None):  # type: ignore[no-untyped-def]
        """Build the part with a feature added (or, with ``feature_id``, with its parameters replaced).

        Works on a copy: the document, the undo history and the displayed model are untouched.
        Returns ``(shape, "")`` or ``(None, zh-TW message)``.
        """
        part = self.part
        if part is None:
            return None, "沒有零件"
        if part.rollback is not None:
            return None, "回溯棒不在最後時不提供預覽"
        trial = Part.from_dict(part.to_dict())
        if feature_id is None:
            trial.insert_feature(Feature(id="__preview__", type=type_name, name="預覽", params=dict(params)))
            target = "__preview__"
        else:
            trial.find(feature_id).params = dict(params)
            trial.find(feature_id).type = type_name  # a type switch (圓角 <-> 倒角) previews as the new type
            target = feature_id
            position = trial.index_of(feature_id) + 1
            if position < len(trial.features) and trial.find(feature_id).type not in WHOLE_PART_TYPES:
                # like the form: show the model up to the edited feature, later ones do not matter here
                trial.rollback = position
        with self.busy.guard():
            trial.rebuild()
        status = trial.statuses.get(target)
        if status is None or status.state == "error":
            return None, status.message if status is not None else "預覽失敗"
        return trial.shape, ""

    def rebuild(self) -> None:
        """重新計算: rebuild every feature from scratch (no document change, no undo step)."""
        part = self.part
        if part is None:
            return
        with self.busy.guard():
            part.rebuild()
            self._refresh_context()
            self.changed.emit()
            self.state_changed.emit()

    def rebuild_errors(self) -> list[tuple[str, str, str]]:
        """(feature_id, feature_name, message) for every feature that failed to build."""
        part = self.part
        if part is None:
            return []
        errors = []
        for feature in part.features:
            status = part.statuses.get(feature.id)
            if status is not None and status.state == "error":
                errors.append((feature.id, feature.name, status.message))
        return errors

    # -- commands ------------------------------------------------------------------

    def execute(self, name: str, params: dict | None = None, *, report: bool = True) -> CommandResult:
        """Run a command through the session; failures are reported via ``error``."""
        if self.locked:
            return self._refuse(report)
        with self.busy.guard():
            result = self.session.execute(name, params)
        self.state_changed.emit()
        if report and not result.ok:
            self.error.emit(result.message)
        return result

    def execute_checked(self, name: str, params: dict | None = None) -> CommandResult:
        """Like ``execute``, but a feature that fails to build counts as a failure.

        The edit is taken back (no undo entry) so an invalid form never leaves a
        broken feature behind. ``result.message`` then holds the build error.
        """
        if self.locked:
            return self._refuse(report=False)
        label = self.session.registry.get(name).label
        before = self.document.to_dict()
        self.session.begin_group(label)
        try:
            with self.busy.guard():
                result = self.session.execute(name, params)
                if result.ok and result.data.get("state") == "error":
                    message = result.data.get("message") or "特徵重建失敗"
                    self.session.revert_in_group(before)
                    result = CommandResult(ok=False, message=message)
        finally:
            self.session.end_group()
        self.state_changed.emit()
        return result

    def undo(self) -> bool:
        if self.locked:
            self.error.emit(self._refuse(report=False).message)
            return False
        with self.busy.guard():
            done = self.session.undo()
        self.state_changed.emit()
        return done

    def redo(self) -> bool:
        if self.locked:
            self.error.emit(self._refuse(report=False).message)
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

    def _on_document_view(self, _document: Document) -> None:
        flat = is_flat(self.document)
        if flat != self._was_flat:
            self._was_flat = flat
            self.flat_changed.emit()
        self.view_changed.emit()
        self.state_changed.emit()

    def _on_document_notify(self, _document: Document) -> None:
        self._refresh_context()
        self.changed.emit()
        self.state_changed.emit()
