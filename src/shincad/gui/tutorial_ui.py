"""説明 → 新手教學…: starts a lesson in a window and runs it (one ``TutorialUi`` per window).

``TutorialUi`` owns the 新手教學… action, the lesson browser, and while a lesson runs: the ``LessonRunner`` (steps, checks,
demos), the docked ``TutorialPane`` and the ``Highlighter``. It watches the document and the window's UI signals (plus a slow
timer for what has no signal) and moves on when the step's check passes.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QMainWindow, QMenuBar, QWidget

from shincad.core.options import app_data_dir
from shincad.gui.actions import make_action
from shincad.gui.tutorial_browser import TutorialBrowser
from shincad.gui.tutorial_highlight import Highlighter
from shincad.gui.tutorial_host import GuiHost
from shincad.gui.tutorial_pane import PANE_WIDTH, TutorialDock, TutorialPane
from shincad.gui.tutorial_targets import resolve_all
from shincad.tutorials.catalog import get_lesson
from shincad.tutorials.host import DemoError
from shincad.tutorials.model import Lesson
from shincad.tutorials.progress import ProgressStore, progress_store
from shincad.tutorials.runner import LessonRunner
from shincad.tutorials.targets import parse_target

__all__ = ["TutorialUi", "lesson_workdir"]

_logger = logging.getLogger("shincad.tutorials")
#: How long the ✓ stays before the next step shows (ms), and the poll interval for state without a signal.
ADVANCE_DELAY_MS = 700
POLL_MS = 300


def lesson_workdir(lesson: Lesson) -> Path:
    """The folder of the lesson's working files (start file, the file its save step writes)."""
    return app_data_dir() / "tutorials" / lesson.id


class TutorialUi(QObject):
    """Tutorial support of one window (``kind``: ``part``, ``assembly`` or ``drawing``)."""

    def __init__(self, window: QMainWindow, kind: str) -> None:
        super().__init__(window)
        self.window = window
        self.kind = kind
        self.browser_action = make_action(
            window, "新手教學…", "info", "一步一步帶你做完完整的例子：說明、閃爍提示框、做完自動前進", self.open_browser
        )
        #: Replaceable for tests: runs the browser dialog (default: modal ``exec``).
        self.run_browser: Callable[[TutorialBrowser], object] = lambda dialog: dialog.exec()
        self.runner: LessonRunner | None = None
        self.host: GuiHost | None = None
        self.pane: TutorialPane | None = None
        self.dock: TutorialDock | None = None
        self.highlighter: Highlighter | None = None
        self.finished = False
        self._store: ProgressStore | None = None
        self._busy = False
        self._highlight_key: tuple = ()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_MS)
        self._poll_timer.timeout.connect(self.poll)
        self._advance_timer = QTimer(self)
        self._advance_timer.setSingleShot(True)
        self._advance_timer.setInterval(ADVANCE_DELAY_MS)
        self._advance_timer.timeout.connect(self._advance_after_done)
        self._soon_timer = QTimer(self)
        self._soon_timer.setSingleShot(True)
        self._soon_timer.setInterval(0)
        self._soon_timer.timeout.connect(self.poll)

    # -- menu and browser -------------------------------------------------------------------------------------------

    def install_help_menu(self, menu_bar: QMenuBar) -> None:
        """A 說明 menu with the 新手教學… entry (windows that have no 說明 menu yet)."""
        menu_bar.addMenu("說明").addAction(self.browser_action)

    @property
    def store(self) -> ProgressStore:
        return self._store or progress_store()

    @property
    def active(self) -> bool:
        return self.runner is not None

    def open_browser(self) -> None:
        dialog = TutorialBrowser(self.window, self.store)
        dialog.lesson_chosen.connect(self.start_lesson)
        try:
            self.run_browser(dialog)
        finally:
            dialog.deleteLater()

    # -- starting ---------------------------------------------------------------------------------------------------

    def _pristine(self) -> bool:
        """The window shows a new, untouched document, so a lesson may use it instead of opening another window."""
        controller = self.window.controller  # type: ignore[attr-defined]
        if controller.path is not None or controller.is_dirty:
            return False
        if self.kind == "part":
            part = controller.part
            return part is not None and not part.features
        if self.kind == "assembly":
            return not controller.assembly.components
        return not controller.drawing["views"]

    def start_lesson(self, lesson_id: str) -> "TutorialUi | None":
        """Start a lesson in a window of the right kind (this one when it is blank, else a new one); returns its ``TutorialUi``."""
        from shincad.gui import windows

        lesson = get_lesson(lesson_id)
        workdir = lesson_workdir(lesson)
        settings = getattr(self.window, "_settings", None)
        start_path = None
        if lesson.start is not None:
            workdir.mkdir(parents=True, exist_ok=True)
            start_path = lesson.start.build(workdir)
        if start_path is None and lesson.kind == self.kind and not self.active and self._pristine():
            target: QWidget | None = self.window
        elif start_path is not None:
            target = windows.open_any_path(settings, str(start_path), self.window)
        elif lesson.kind == "part":
            target = windows.open_part_window(settings, None, self.window)
        elif lesson.kind == "assembly":
            target = windows.open_assembly_window(settings, None, self.window)
        else:
            target = windows.open_drawing_window(settings, None, self.window)
        ui = getattr(target, "tutorial_ui", None)
        if ui is None or ui.kind != lesson.kind:
            self.window.statusBar().showMessage("無法開啟這一課的視窗", 8000)  # type: ignore[attr-defined]
            return None
        ui.begin(lesson, workdir)
        return ui

    def begin(self, lesson: Lesson, workdir: Path) -> None:
        """Run ``lesson`` in this window (its document kind must match)."""
        if lesson.kind != self.kind:
            raise ValueError(f"課程「{lesson.title}」要在{lesson.kind}視窗進行，這是 {self.kind} 視窗")
        self.end()
        self.finished = False
        self.host = GuiHost(self.window, self.kind, workdir)
        self.runner = LessonRunner(lesson, self.host, workdir)
        self.store.reset(lesson.id)
        self.pane = TutorialPane()
        self.pane.previous_requested.connect(self.previous)
        self.pane.next_requested.connect(self.next)
        self.pane.demo_requested.connect(self.demo)
        self.pane.quit_requested.connect(self.end)
        self.dock = TutorialDock(self.pane, self.window)
        self.dock.closed.connect(self._dock_closed)
        self.window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.dock.show()
        self.window.resizeDocks([self.dock], [PANE_WIDTH], Qt.Orientation.Horizontal)
        if self.kind == "drawing":  # the pane narrows the sheet area: fit the page into what is left
            QTimer.singleShot(0, self.window.fit)  # type: ignore[attr-defined]
        self.highlighter = Highlighter(self.window)
        self._connect_signals()
        self._poll_timer.start()
        self._show_step()

    def _connect_signals(self) -> None:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        for signal in (controller.changed, controller.state_changed):
            signal.connect(self.soon)
        controller.replaced.connect(self._document_replaced)
        selection = getattr(window, "selection", None)
        if selection is not None:
            selection.changed.connect(self.soon)
        manager = getattr(window, "command_manager", None)
        if manager is not None:
            manager.tabs.currentChanged.connect(self.soon)
        panel = getattr(window, "property_panel", None)
        if panel is not None:
            panel.mode_changed.connect(self.soon)
        editor = getattr(window, "sketch_editor", None)
        if editor is not None:
            editor.mode_changed.connect(self.soon)

    def _disconnect_signals(self) -> None:
        window = self.window
        controller = window.controller  # type: ignore[attr-defined]
        pairs = [(controller.changed, self.soon), (controller.state_changed, self.soon), (controller.replaced, self._document_replaced)]
        selection = getattr(window, "selection", None)
        if selection is not None:
            pairs.append((selection.changed, self.soon))
        manager = getattr(window, "command_manager", None)
        if manager is not None:
            pairs.append((manager.tabs.currentChanged, self.soon))
        panel = getattr(window, "property_panel", None)
        if panel is not None:
            pairs.append((panel.mode_changed, self.soon))
        editor = getattr(window, "sketch_editor", None)
        if editor is not None:
            pairs.append((editor.mode_changed, self.soon))
        for signal, slot in pairs:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    # -- stepping ---------------------------------------------------------------------------------------------------

    def soon(self, *_args) -> None:  # type: ignore[no-untyped-def]
        """Look at the step again in a moment (many signals in a row cost one look)."""
        if self.active and not self._soon_timer.isActive():
            self._soon_timer.start()

    def _show_step(self) -> None:
        runner, pane = self.runner, self.pane
        if runner is None or pane is None:
            return
        self._advance_timer.stop()
        step = runner.step
        pane.show_step(runner.lesson, runner.index, step, done=step.id in runner.done, can_demo=bool(step.demo))
        self._highlight_key = ()
        self._refresh_highlight(reveal=True)
        self.poll()

    def _refresh_highlight(self, reveal: bool = False) -> None:
        runner, highlighter = self.runner, self.highlighter
        if runner is None or highlighter is None or self.finished:
            return
        targets = [parse_target(text) for text in runner.step.targets]
        resolved = resolve_all(self.window, targets)
        key = tuple((r.target.text, r.what) for r in resolved)
        highlighter.set_targets(resolved, reveal=reveal or key != self._highlight_key)
        self._highlight_key = key

    def poll(self) -> None:
        """Check whether the current step is complete; keep the highlight on what is on screen."""
        runner = self.runner
        if runner is None or self._busy or self.finished:
            return
        self._busy = True
        try:
            if runner.poll():
                self._on_complete()
            self._refresh_highlight()
        finally:
            self._busy = False

    def _on_complete(self) -> None:
        runner, pane = self.runner, self.pane
        if runner is None or pane is None:
            return
        self.store.mark_step(runner.lesson.id, runner.step.id)
        pane.set_status(True, runner.step)
        if runner.at_last:
            self._finish()
        else:
            self._advance_timer.start()

    def _advance_after_done(self) -> None:
        runner = self.runner
        if runner is not None and runner.advance():
            self._show_step()

    def next(self) -> None:
        """下一步 (always allowed: it skips a step the learner does not want to do)."""
        runner = self.runner
        if runner is None or self.finished:
            return
        self._advance_timer.stop()
        runner.mark_done()
        self.store.mark_step(runner.lesson.id, runner.step.id)
        if runner.at_last:
            self._finish()
        else:
            runner.advance()
            self._show_step()

    def previous(self) -> None:
        runner = self.runner
        if runner is None or self.finished:
            return
        self._advance_timer.stop()
        if runner.back():
            self._show_step()

    def demo(self) -> None:
        """示範這一步: do what the step asks."""
        runner, pane = self.runner, self.pane
        if runner is None or pane is None or self.finished:
            return
        if self._advance_timer.isActive():  # the step is done and about to move on: a second press skips the wait
            self._advance_timer.stop()
            self._advance_after_done()
            return
        self._busy = True
        try:
            runner.run_demo()
        except DemoError as exc:
            _logger.warning("tutorial demo failed: %s", exc)
            pane.show_message(f"這一步無法示範：{exc}", error=True)
        finally:
            self._busy = False
        self.poll()

    def _finish(self) -> None:
        runner, pane = self.runner, self.pane
        if runner is None or pane is None:
            return
        self.finished = True
        self._advance_timer.stop()
        self.store.finish(runner.lesson.id)
        pane.show_finished(runner.lesson)
        if self.highlighter is not None:
            self.highlighter.clear()

    # -- ending -----------------------------------------------------------------------------------------------------

    def _dock_closed(self) -> None:
        if self.active:
            self.end()

    def _document_replaced(self) -> None:
        """The user opened or created another document: the lesson no longer has its model."""
        self.end()
        self.window.statusBar().showMessage("已結束教學（文件已更換）", 6000)  # type: ignore[attr-defined]

    def end(self) -> None:
        """結束: close the pane and the highlight (progress stays saved)."""
        self._poll_timer.stop()
        self._advance_timer.stop()
        self._soon_timer.stop()
        if self.runner is not None:
            self._disconnect_signals()
        if self.highlighter is not None:
            self.highlighter.shutdown()
            self.highlighter.deleteLater()
            self.highlighter = None
        dock, self.dock = self.dock, None
        self.pane = None
        self.runner = None
        self.host = None
        self.finished = False
        if dock is not None:
            try:
                dock.closed.disconnect(self._dock_closed)
            except (RuntimeError, TypeError):
                pass
            self.window.removeDockWidget(dock)
            dock.deleteLater()
