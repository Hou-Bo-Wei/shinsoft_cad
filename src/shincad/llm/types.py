"""Data types for chat messages, tool calls, results, and stream events."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .errors import LlmResponseError


@dataclass(frozen=True)
class ToolCall:
    """One function tool call requested by the model (arguments kept as JSON text)."""

    id: str
    name: str
    arguments_json: str

    def _parsed(self) -> dict[str, Any]:
        text = self.arguments_json or ""
        if not text.strip():
            text = "{}"
        try:
            value = json.loads(text)
        except (ValueError, TypeError, RecursionError) as exc:
            raise LlmResponseError(
                f"工具 {self.name!r} 的參數不是合法 JSON：{exc}（內容前 200 字：{text[:200]}）"
            ) from exc
        if not isinstance(value, dict):
            raise LlmResponseError(
                f"工具 {self.name!r} 的參數必須是 JSON 物件（內容前 200 字：{text[:200]}）"
            )
        return value

    @property
    def arguments(self) -> dict[str, Any]:
        """Parsed arguments; raises LlmResponseError on malformed JSON/non-object."""
        return self._parsed()

    def arguments_error(self) -> str | None:
        """Return the parse-error reason, or None when arguments are a valid JSON object."""
        try:
            self._parsed()
        except LlmResponseError as exc:
            return str(exc)
        return None


@dataclass(frozen=True)
class Usage:
    """Token usage counts; missing fields count as 0."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> Usage:
        if not isinstance(d, dict):
            return cls(0, 0, 0)

        def _int(name: str) -> int:
            value = d.get(name)
            return value if isinstance(value, int) and not isinstance(value, bool) else 0

        prompt = _int("prompt_tokens")
        completion = _int("completion_tokens")
        total = _int("total_tokens")
        if total == 0 and (prompt or completion):
            total = prompt + completion
        return cls(prompt, completion, total)


def user_message(text: str) -> dict[str, Any]:
    return {"role": "user", "content": text}


def system_message(text: str) -> dict[str, Any]:
    return {"role": "system", "content": text}


def assistant_message(
    content: str | None,
    tool_calls: list[ToolCall] | None = None,
    *,
    reasoning: str | None = None,
) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if reasoning:
        msg["reasoning_content"] = reasoning
    if tool_calls:
        msg["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments_json},
            }
            for call in tool_calls
        ]
    return msg


def tool_result_message(tool_call_id: str, content: Any) -> dict[str, Any]:
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    return {"role": "tool", "tool_call_id": tool_call_id, "content": content}


@dataclass
class ChatResult:
    """A completed (non-stream or accumulated stream) chat completion."""

    content: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    usage: Usage | None = None
    raw_model: str | None = None

    def to_message(self) -> dict[str, Any]:
        """Assistant message for the conversation history; reasoning is NOT included."""
        return assistant_message(self.content, self.tool_calls if self.tool_calls else None)


@dataclass(frozen=True)
class TextDelta:
    """A piece of assistant visible content."""

    text: str


@dataclass(frozen=True)
class ReasoningDelta:
    """A piece of chain-of-thought content (delta.reasoning_content)."""

    text: str


@dataclass(frozen=True)
class ToolCallDelta:
    """A piece of an incrementally streamed tool call, identified by ``index``."""

    index: int
    id: str
    name: str
    arguments_fragment: str


@dataclass(frozen=True)
class StreamDone:
    """Final event of a stream; carries the fully accumulated result."""

    result: ChatResult


StreamEvent = TextDelta | ReasoningDelta | ToolCallDelta | StreamDone
