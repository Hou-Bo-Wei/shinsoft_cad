"""What a tutorial needs from the application: the ``TutorialHost`` protocol (no Qt).

Document checks read ``host.document``; checks about what is on screen (an open sketch, an open form, the selection,
an open panel) and the UI operations of a demo go through the other methods. The GUI implements the protocol
(``gui/tutorial_host.py``); ``tutorials.headless.HeadlessHost`` implements it without any window so lessons can be
tested quickly.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from shincad.core.commands import CommandResult
from shincad.core.document import Document
from shincad.sketch.model import Sketch

__all__ = ["DemoError", "TutorialHost"]


class DemoError(RuntimeError):
    """A demo action failed (the message is zh-TW and says which one)."""


@runtime_checkable
class TutorialHost(Protocol):
    """The window (or the headless stand-in) a lesson runs in."""

    #: ``"part"``, ``"assembly"`` or ``"drawing"``.
    kind: str

    @property
    def document(self) -> Document:
        """The open document."""

    def execute(self, name: str, params: dict[str, Any]) -> CommandResult:
        """Run a Session command (undoable, like the AI assistant does)."""

    # -- what is on screen ---------------------------------------------------------------------------------------

    def sketch(self) -> Sketch | None:
        """The sketch being edited right now (the live object), or None."""

    def sketch_fully_defined(self) -> bool:
        """The open sketch is fully defined (False when none is open)."""

    def sketch_tool(self) -> str | None:
        """Name of the active sketch tool (``center_rectangle``, ``dimension``, ``select``...), or None."""

    def form(self) -> str | None:
        """Feature type of the open PropertyManager form (``extrude``, ``fillet``...), or None."""

    def form_value(self, key: str) -> Any:
        """Current value of field ``key`` of the open form (None when unset or no form)."""

    def selection(self) -> list[tuple[str, str]]:
        """The selected things as ``(kind, key)``: ``("datum_plane", "top")``, ``("face", "3")``, ``("edge", "7")``,
        ``("feature", "<id>")``..."""

    def panel_open(self, panel_id: str) -> bool:
        """A result panel (``mass_properties``, ``measure``...) is open."""

    def current_tab(self) -> str:
        """The CommandManager tab on top."""

    def saved_path(self) -> str | None:
        """Path of the file the document was saved to (None: never saved)."""

    def is_dirty(self) -> bool:
        """The document changed since it was saved."""

    # -- UI operations of a demo ---------------------------------------------------------------------------------

    def run_ui(self, op: str, params: dict[str, Any]) -> None:
        """Do what the user would do (see ``tutorials.ui_ops``); ``DemoError`` when it cannot be done."""
