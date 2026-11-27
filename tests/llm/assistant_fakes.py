"""Test helpers for the modeling assistant: a scripted chat client, sketch builders,
and a history validity check. Not a test module."""

from __future__ import annotations

import copy
import itertools
import json
import threading
from typing import Any, Callable, Iterator

from shincad.llm.claude_messages import convert_messages
from shincad.llm.errors import LlmCancelled
from shincad.llm.types import ChatResult, StreamDone, TextDelta, ToolCall, Usage

_ids = itertools.count(1)


def call(name: str, arguments: Any = None, *, raw: str | None = None, invalid: str | None = None) -> ToolCall:
    text = raw if raw is not None else json.dumps(arguments or {}, ensure_ascii=False)
    return ToolCall(f"toolu_{next(_ids):04d}", name, text, invalid)


def tools_reply(*calls: ToolCall, text: str = "", usage: Usage | None = None, finish: str = "tool_calls") -> ChatResult:
    return ChatResult(
        content=text,
        tool_calls=list(calls),
        finish_reason=finish,
        usage=usage or Usage(100, 10, 110, cache_read_tokens=60, cache_write_tokens=20),
    )


def text_reply(text: str = "完成", *, finish: str = "stop", usage: Usage | None = None) -> ChatResult:
    return ChatResult(content=text, finish_reason=finish, usage=usage or Usage(50, 5, 55))


Step = ChatResult | BaseException | Callable[[list[dict[str, Any]], threading.Event | None], ChatResult]


class ScriptedClient:
    """ChatClient stand-in that replays ``steps`` in order, one per model call."""

    def __init__(self, *steps: Step) -> None:
        self.steps = list(steps)
        self.requests: list[dict[str, Any]] = []

    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        *,
        cancel: threading.Event | None = None,
        **overrides: Any,
    ) -> Iterator[Any]:
        self.requests.append(
            {"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools), "overrides": dict(overrides)}
        )
        if not self.steps:
            raise AssertionError("ScriptedClient ran out of steps")
        step = self.steps.pop(0)
        if callable(step) and not isinstance(step, (ChatResult, BaseException)):
            step = step(messages, cancel)
        if isinstance(step, BaseException):
            raise step
        if cancel is not None and cancel.is_set():
            raise LlmCancelled("請求已被使用者取消")
        if step.content:
            yield TextDelta(step.content)
        yield StreamDone(step)

    def chat(self, *args: Any, **kwargs: Any) -> ChatResult:  # pragma: no cover - unused
        raise NotImplementedError


def assert_valid_history(history: list[dict[str, Any]]) -> None:
    """Every tool call is answered exactly once before the next turn; Claude accepts it."""
    pending: list[str] = []
    for message in history:
        role = message["role"]
        if role == "assistant":
            assert not pending, f"unanswered tool calls: {pending}"
            pending = [c["id"] for c in message.get("tool_calls") or []]
        elif role == "tool":
            assert message["tool_call_id"] in pending, message
            pending.remove(message["tool_call_id"])
        else:
            assert not pending, f"unanswered tool calls before {role}: {pending}"
    assert not pending, f"unanswered tool calls: {pending}"
    convert_messages(history, system_messages=True)
    convert_messages(history, system_messages=False)


def tool_results(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [json.loads(m["content"]) | {"_is_error": bool(m.get("is_error"))} for m in history if m["role"] == "tool"]


# ------------------------------------------------------------------ sketches


def _sketch(plane: str, entities: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "version": 1,
        "name": "草圖",
        "plane": {"name": plane},
        "entities": entities,
        "constraints": [],
        "counters": {},
    }


def rect_sketch(x0: float, y0: float, x1: float, y1: float, plane: str = "top") -> dict[str, Any]:
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    entities: list[dict[str, Any]] = [
        {"kind": "point", "id": f"p{i + 1}", "x": x, "y": y} for i, (x, y) in enumerate(pts)
    ]
    for i in range(4):
        entities.append(
            {"kind": "line", "id": f"l{i + 1}", "p1": f"p{i + 1}", "p2": f"p{(i + 1) % 4 + 1}", "construction": False}
        )
    return _sketch(plane, entities)


def circle_sketch(cx: float, cy: float, radius: float, plane: str = "top") -> dict[str, Any]:
    return _sketch(
        plane,
        [
            {"kind": "point", "id": "p1", "x": cx, "y": cy},
            {"kind": "circle", "id": "c1", "center": "p1", "radius": radius, "construction": False},
        ],
    )
