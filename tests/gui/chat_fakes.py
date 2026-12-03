"""Fakes for the chat panel tests: a streaming client that never touches the network."""

from __future__ import annotations

import copy
import threading
import time
from dataclasses import dataclass
from typing import Any, Iterator

from PySide6.QtWidgets import QApplication

from shincad.llm.errors import LlmCancelled
from shincad.llm.types import ChatResult, StreamDone, TextDelta

CHUNK = 5


@dataclass
class Hang:
    """Stream ``text``, then wait until the request is cancelled (raises LlmCancelled)."""

    text: str = "我先說一半"


class StreamingClient:
    """Replays steps like ``ScriptedClient`` but streams the text in small chunks.

    A step is a ChatResult, an exception to raise, a ``Hang`` or a function returning a ChatResult. ``midway`` is set once a
    ``Hang`` has delivered its text; ``threads`` records the thread of every model call.
    """

    def __init__(self, *steps: Any) -> None:
        self.steps = list(steps)
        self.requests: list[dict[str, Any]] = []
        self.threads: list[threading.Thread] = []
        self.midway = threading.Event()
        self.delay = 0.0  # seconds between streamed chunks (probes make the stream visible)

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        *,
        cancel: threading.Event | None = None,
        **overrides: Any,
    ) -> Iterator[Any]:
        self.requests.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
        self.threads.append(threading.current_thread())
        if not self.steps:
            raise AssertionError("StreamingClient ran out of steps")
        step = self.steps.pop(0)
        if callable(step) and not isinstance(step, (ChatResult, BaseException, Hang)):
            step = step(messages, cancel)  # built from the live document by the probe
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, Hang):
            yield TextDelta(step.text)
            self.midway.set()
            assert cancel is not None and cancel.wait(10), "the test never cancelled"
            raise LlmCancelled("請求已被使用者取消")
        assert isinstance(step, ChatResult)
        text = step.content
        for start in range(0, len(text), CHUNK):
            yield TextDelta(text[start : start + CHUNK])
            if self.delay:
                time.sleep(self.delay)
        yield StreamDone(step)

    def chat(self, *args: Any, **kwargs: Any) -> ChatResult:  # pragma: no cover
        raise NotImplementedError


def wait_until(condition, timeout: float = 15.0) -> bool:  # type: ignore[no-untyped-def]
    """Run the Qt event loop until ``condition()`` holds."""
    app = QApplication.instance()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    app.processEvents()
    return bool(condition())
