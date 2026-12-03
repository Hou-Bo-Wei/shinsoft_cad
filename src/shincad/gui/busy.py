"""Busy feedback for long operations (rebuilds, feature commands).

The kernel runs on the GUI thread, so the only moments the interface can repaint
are the start of the operation and the start of each feature of a rebuild.
The wait cursor is set at once; the status-bar busy bar 「重新計算中…」 appears
as soon as the operation has been running longer than ``SHOW_AFTER`` seconds at
such a moment, or immediately when the previous operation was slow too.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import contextmanager

from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtWidgets import QApplication

from shincad.core import document as document_module

SHOW_AFTER = 0.5
SLOW_PREVIOUS = 0.4
BUSY_TEXT = "重新計算中…"


class BusyIndicator:
    """Wait cursor plus a progress report for as long as an operation runs."""

    def __init__(
        self,
        show: Callable[[str, int, int], None] | None = None,
        hide: Callable[[], None] | None = None,
        *,
        wait_cursor: bool = True,
    ) -> None:
        self._show = show or (lambda _text, _value, _total: None)
        self._hide = hide or (lambda: None)
        self._wait_cursor = wait_cursor
        self._depth = 0
        self._t0 = 0.0
        self._visible = False
        self._slow_last = False
        self.last_duration = 0.0
        self.shown_count = 0  # how many operations displayed the busy bar (for tests)
        self._previous_hook: Callable[[int, int, str], None] | None = None

    def attach(self, show: Callable[[str, int, int], None], hide: Callable[[], None]) -> None:
        """Connect the display (the main window's status bar)."""
        self._show = show
        self._hide = hide

    @property
    def active(self) -> bool:
        return self._depth > 0

    @property
    def visible(self) -> bool:
        return self._visible

    def begin(self) -> None:
        self._depth += 1
        if self._depth > 1:
            return
        self._t0 = time.monotonic()
        self._previous_hook = document_module.rebuild_progress
        document_module.rebuild_progress = self._on_feature
        if self._wait_cursor and QApplication.instance() is not None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        if self._slow_last:
            self._display(BUSY_TEXT, 0, 0)

    def end(self) -> None:
        if self._depth == 0:
            return
        self._depth -= 1
        if self._depth > 0:
            return
        self.last_duration = time.monotonic() - self._t0
        self._slow_last = self.last_duration > SLOW_PREVIOUS
        document_module.rebuild_progress = self._previous_hook
        self._previous_hook = None
        if self._wait_cursor and QApplication.instance() is not None:
            QApplication.restoreOverrideCursor()
        if self._visible:
            self._visible = False
            self._hide()

    @contextmanager
    def guard(self):  # type: ignore[no-untyped-def]
        self.begin()
        try:
            yield self
        finally:
            self.end()

    def _on_feature(self, index: int, total: int, name: str) -> None:
        if threading.current_thread() is not threading.main_thread():
            return  # a preview rebuilding on a worker thread must not touch the status bar
        if not self._visible and time.monotonic() - self._t0 <= SHOW_AFTER:
            return
        self._display(f"{BUSY_TEXT}（{name}　{index + 1}/{total}）", index, total)

    def _display(self, text: str, value: int, total: int) -> None:
        if not self._visible:
            self._visible = True
            self.shown_count += 1
        self._show(text, value, total)
        app = QApplication.instance()
        if app is not None:
            app.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
