"""Runs the modeling assistant on a worker thread while the document stays on the GUI thread.

``ModelingAssistant.run`` blocks, so it lives on a plain daemon thread. Everything it does to the
document goes through ``GuiExecutor``: the worker posts a job to the GUI thread (a queued signal)
and waits; the GUI thread runs it and wakes the worker. The GUI thread never waits for the worker
except in ``AssistantRunner.shutdown``, after the executor has been closed (so the worker can no
longer be waiting for it).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal, Slot

_logger = logging.getLogger("shincad.gui.chat")
_POLL_SECONDS = 0.05


class ExecutorClosed(RuntimeError):
    """The GUI thread can no longer run document jobs (the window is closing)."""


class _Job:
    def __init__(self, fn: Callable[[], Any]) -> None:
        self.fn = fn
        self.lock = threading.Lock()
        self.state = "pending"  # pending -> running -> done, or pending -> abandoned
        self.done = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None


class GuiExecutor(QObject):
    """``ModelingAssistant`` executor: call it from any thread, ``fn`` runs on this object's thread."""

    _requested = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._closed = threading.Event()
        self._requested.connect(self._run, Qt.ConnectionType.QueuedConnection)

    def close(self) -> None:
        """From now on jobs are refused; jobs that have not started are never run."""
        self._closed.set()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def __call__(self, fn: Callable[[], Any]) -> Any:
        if self._closed.is_set():
            raise ExecutorClosed("視窗正在關閉")
        job = _Job(fn)
        try:
            self._requested.emit(job)
        except RuntimeError as exc:  # the C++ object is already gone
            raise ExecutorClosed("視窗已關閉") from exc
        while not job.done.wait(_POLL_SECONDS):
            if self._closed.is_set():
                with job.lock:
                    if job.state == "pending":
                        job.state = "abandoned"
                        raise ExecutorClosed("視窗正在關閉")
                # Already running on the GUI thread: it will finish by itself.
        if job.error is not None:
            raise job.error
        return job.result

    @Slot(object)
    def _run(self, job: _Job) -> None:
        with job.lock:
            if job.state != "pending":
                return
            job.state = "running"
        try:
            job.result = job.fn()
        except BaseException as exc:  # noqa: BLE001 - handed back to the waiting worker
            job.error = exc
        finally:
            job.state = "done"
            job.done.set()


class AssistantRunner(QObject):
    """One request at a time: ``start`` runs ``assistant.run`` on a worker thread.

    ``event`` carries every assistant event (the last one of a request is ``RequestFinished``);
    ``failed`` is emitted instead when ``run`` itself raised. Both arrive on the GUI thread.
    ``busy_changed`` follows ``busy``, which is true from ``start`` until the request's last event.
    """

    event = Signal(object)
    failed = Signal(str)
    busy_changed = Signal(bool)
    _raw = Signal(object)
    _raw_failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.executor = GuiExecutor(self)
        self._assistant: Any = None
        self._busy = False
        self._threads: list[threading.Thread] = []
        self._raw.connect(self._on_event, Qt.ConnectionType.QueuedConnection)
        self._raw_failed.connect(self._on_failed, Qt.ConnectionType.QueuedConnection)

    @property
    def busy(self) -> bool:
        return self._busy

    def start(self, assistant: Any, text: str) -> None:
        """Begin a request on a new worker thread; raises RuntimeError while one is running."""
        if self._busy:
            raise RuntimeError("助理正在處理上一個請求")
        self._assistant = assistant
        self._set_busy(True)
        thread = threading.Thread(target=self._work, args=(assistant, text), daemon=True, name="shincad-ai-request")
        self._threads = [t for t in self._threads if t.is_alive()] + [thread]
        thread.start()

    def cancel(self) -> None:
        assistant = self._assistant
        if self._busy and assistant is not None:
            assistant.cancel()

    def shutdown(self, wait: float = 3.0) -> bool:
        """Stop for good: cancel, refuse further jobs, give the worker ``wait`` seconds to end.

        Returns False when a worker is still running (stuck in the network); it is a daemon
        thread and ends with the process. Safe to call twice.
        """
        self.cancel()
        self.executor.close()
        deadline = time.monotonic() + wait
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        return not any(t.is_alive() for t in self._threads)

    # -- worker thread --------------------------------------------------------------------------

    def _post(self, event: Any) -> None:
        try:
            self._raw.emit(event)
        except RuntimeError:  # the runner was deleted while the worker was still unwinding
            pass

    def _work(self, assistant: Any, text: str) -> None:
        try:
            assistant.run(text, self._post)
        except BaseException as exc:  # noqa: BLE001 - never let a worker die silently
            _logger.exception("assistant request raised")
            try:
                self._raw_failed.emit(f"{type(exc).__name__}：{exc}")
            except RuntimeError:
                pass

    # -- GUI thread -------------------------------------------------------------------------------

    @Slot(object)
    def _on_event(self, event: Any) -> None:
        from shincad.llm import RequestFinished

        if isinstance(event, RequestFinished):
            self._set_busy(False)
        self.event.emit(event)

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        self._set_busy(False)
        self.failed.emit(message)

    def _set_busy(self, flag: bool) -> None:
        if flag != self._busy:
            self._busy = flag
            self.busy_changed.emit(flag)
