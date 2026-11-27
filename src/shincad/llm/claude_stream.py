"""Accumulate Claude's server-sent events into stream events and a ChatResult.

The raw events are used (not the SDK's helper) so that content blocks can be
replayed byte-for-byte and tool input is parsed strictly: the SDK's tolerant
parser can silently return a truncated object.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .claude_messages import parse_tool_input
from .claude_redact import Secret
from .errors import (
    LlmAuthError,
    LlmConnectionError,
    LlmError,
    LlmRateLimitError,
    LlmRefusalError,
    LlmRequestError,
    LlmResponseError,
    LlmServerError,
    LlmTimeoutError,
)
from .types import ChatResult, ReasoningDelta, StreamEvent, TextDelta, ToolCall, ToolCallDelta, Usage

_TOOL_INPUT_BLOCKS = ("tool_use", "server_tool_use", "mcp_tool_use")
_FINISH_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
}
_NOT_RUNNABLE = {
    "max_tokens": "回應達到 max_tokens 上限，工具輸入可能不完整",
    "model_context_window_exceeded": "對話超過模型的上下文長度，工具輸入可能不完整",
}
_REFUSAL_LABELS = {
    "cyber": "網路安全",
    "bio": "生物安全",
    "frontier_llm": "前沿 AI 研發",
    "reasoning_extraction": "要求輸出內部推理",
    "general_harms": "其他使用政策",
}
_STREAM_ERRORS: dict[str, type[LlmError]] = {
    "authentication_error": LlmAuthError,
    "permission_error": LlmAuthError,
    "rate_limit_error": LlmRateLimitError,
    "overloaded_error": LlmServerError,
    "api_error": LlmServerError,
    "timeout_error": LlmTimeoutError,
    "invalid_request_error": LlmRequestError,
    "not_found_error": LlmRequestError,
    "request_too_large": LlmRequestError,
    "billing_error": LlmRequestError,
}


@dataclass
class _Block:
    data: dict[str, Any]
    tool_index: int = -1
    partial: list[str] = field(default_factory=list)
    stopped: bool = False


def _text_of(delta: dict[str, Any], name: str) -> str:
    value = delta.get(name)
    if not isinstance(value, str):
        raise LlmResponseError(f"串流事件缺少文字欄位 {name}")
    return value


def _count(usage: dict[str, Any], name: str) -> int:
    value = usage.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


class ClaudeAccumulator:
    """Feed raw events in order, then call ``finish`` once the stream ends."""

    def __init__(self, secret: Secret) -> None:
        self._secret = secret
        self._blocks: dict[int, _Block] = {}
        self._usage: dict[str, Any] = {}
        self._model: str | None = None
        self._stop_reason: Any = None
        self._stop_details: Any = None
        self._started = False
        self._tool_count = 0
        self.done = False

    def feed(self, event: str | None, data: str) -> list[StreamEvent]:
        # An event without data (say, only "retry:") carries nothing; an error always counts.
        if event == "ping" or (not data.strip() and event != "error"):
            return []
        payload: Any = None
        try:
            payload = json.loads(data)
        except (ValueError, RecursionError):
            pass
        if not isinstance(payload, dict):
            raise LlmResponseError(
                f"串流事件不是合法的 JSON 物件（前 100 字：{self._secret.scrub(data)[:100]}）"
            )
        kind = payload.get("type") or event
        if kind == "error":
            raise self._stream_error(payload.get("error"))
        if kind == "message_start":
            message = payload.get("message")
            if not isinstance(message, dict):
                raise LlmResponseError("message_start 事件缺少 message")
            self._started = True
            if isinstance(message.get("model"), str):
                self._model = message["model"]
            self._merge_usage(message.get("usage"))
            return []
        if kind not in (
            "content_block_start",
            "content_block_delta",
            "content_block_stop",
            "message_delta",
            "message_stop",
        ):
            return []  # ping and event types added later
        if not self._started:
            raise LlmResponseError("串流沒有以 message_start 開始")
        if kind == "message_stop":
            self.done = True
            return []
        if kind == "message_delta":
            delta = payload.get("delta")
            if not isinstance(delta, dict):
                raise LlmResponseError("message_delta 事件缺少 delta")
            self._stop_reason = delta.get("stop_reason", self._stop_reason)
            self._stop_details = delta.get("stop_details", self._stop_details)
            self._merge_usage(payload.get("usage"))
            return []
        index = payload.get("index")
        if not isinstance(index, int):
            raise LlmResponseError("content block 事件缺少 index")
        if kind == "content_block_start":
            return self._start_block(index, payload.get("content_block"))
        block = self._blocks.get(index)
        if block is None:
            raise LlmResponseError("收到尚未開始的 content block 事件")
        if kind == "content_block_stop":
            block.stopped = True
            return []
        delta = payload.get("delta")
        if not isinstance(delta, dict):
            raise LlmResponseError("content_block_delta 事件缺少 delta")
        return self._apply_delta(block, delta)

    def _merge_usage(self, usage: Any) -> None:
        if isinstance(usage, dict):
            self._usage.update({k: v for k, v in usage.items() if v is not None})

    def _start_block(self, index: int, content: Any) -> list[StreamEvent]:
        if not isinstance(content, dict) or not isinstance(content.get("type"), str):
            raise LlmResponseError("content_block_start 事件缺少 content_block")
        block = _Block(dict(content))
        self._blocks[index] = block
        kind = content["type"]
        if kind == "text" and content.get("text"):
            return [TextDelta(self._secret.scrub_data(content["text"]))]
        if kind == "thinking" and content.get("thinking"):
            return [ReasoningDelta(self._secret.scrub_data(content["thinking"]))]
        if kind == "tool_use":
            name, call_id = content.get("name"), content.get("id")
            if not (isinstance(name, str) and name and isinstance(call_id, str) and call_id):
                raise LlmResponseError("tool_use 區塊缺少 id 或 name")
            block.tool_index = self._tool_count
            self._tool_count += 1
            return [ToolCallDelta(block.tool_index, call_id, name, "")]
        return []

    def _apply_delta(self, block: _Block, delta: dict[str, Any]) -> list[StreamEvent]:
        data = block.data
        kind = delta.get("type")
        if kind == "text_delta" and data["type"] == "text":
            text = _text_of(delta, "text")
            data["text"] = (data.get("text") or "") + text
            return [TextDelta(self._secret.scrub_data(text))] if text else []
        if kind == "thinking_delta" and data["type"] == "thinking":
            text = _text_of(delta, "thinking")
            data["thinking"] = (data.get("thinking") or "") + text
            return [ReasoningDelta(self._secret.scrub_data(text))] if text else []
        if kind == "signature_delta" and data["type"] == "thinking":
            data["signature"] = _text_of(delta, "signature")
        elif kind == "input_json_delta" and data["type"] in _TOOL_INPUT_BLOCKS:
            fragment = _text_of(delta, "partial_json")
            block.partial.append(fragment)
            if data["type"] == "tool_use" and fragment:
                return [
                    ToolCallDelta(
                        block.tool_index, data["id"], data["name"], self._secret.scrub_data(fragment)
                    )
                ]
        elif kind == "citations_delta" and data["type"] == "text":
            data["citations"] = list(data.get("citations") or []) + [delta.get("citation")]
        elif kind == "compaction_delta" and data["type"] == "compaction":
            data.update({k: v for k, v in delta.items() if k != "type"})
        return []

    def _stream_error(self, error: Any) -> LlmError:
        error = error if isinstance(error, dict) else {}
        kind = str(error.get("type") or "unknown")
        detail = self._secret.scrub(str(error.get("message") or "（未附訊息）"))[:300]
        cls = _STREAM_ERRORS.get(kind, LlmServerError)
        hint = "請到「AI 助手設定」確認或更新 API 金鑰。" if cls is LlmAuthError else ""
        return cls(
            f"Claude 在串流中回報錯誤（{self._secret.scrub(kind)[:60]}）：{detail}{hint}"
        )

    def _total_usage(self) -> Usage | None:
        if not self._usage:
            return None
        parts = [self._usage]
        attempts = self._usage.get("iterations")
        # After a server-side fallback the top level covers only the serving attempt.
        if isinstance(attempts, list) and any(
            isinstance(a, dict) and a.get("type") == "fallback_message" for a in attempts
        ):
            parts = [a for a in attempts if isinstance(a, dict)]
        read = sum(_count(p, "cache_read_input_tokens") for p in parts)
        write = sum(_count(p, "cache_creation_input_tokens") for p in parts)
        prompt = sum(_count(p, "input_tokens") for p in parts) + read + write
        output = sum(_count(p, "output_tokens") for p in parts)
        return Usage(prompt, output, prompt + output, cache_read_tokens=read, cache_write_tokens=write)

    def _refusal(self) -> LlmRefusalError:
        details = self._stop_details if isinstance(self._stop_details, dict) else {}
        category = details.get("category")
        category = self._secret.scrub(category)[:60] if isinstance(category, str) else None
        if category is None:
            shown = "未分類"
        else:
            shown = f"{category}／{_REFUSAL_LABELS.get(category, '其他')}"
        message = f"Claude 拒絕回應這個請求（類別：{shown}）。請調整提問方式後再試一次。"
        recommended = details.get("recommended_model")
        if isinstance(recommended, str):
            message += f"可改用模型：{self._secret.scrub(recommended)[:60]}。"
        explanation = details.get("explanation")
        if isinstance(explanation, str):
            message += f"（說明：{self._secret.scrub(explanation)[:300]}）"
        return LlmRefusalError(message, category=category, usage=self._total_usage())

    def _finish_tool_input(self, block: _Block) -> tuple[str, str | None]:
        """Set the block's replayable input; return (raw argument text, problem or None)."""
        raw = "".join(block.partial)
        parsed: dict[str, Any] | None = None
        if raw.strip():
            parsed = parse_tool_input(raw)
        elif block.stopped and isinstance(block.data.get("input"), dict):
            # Nothing was streamed: the input came with the block and is checked alike.
            raw = json.dumps(block.data["input"], ensure_ascii=False)
            parsed = parse_tool_input(raw)
        problem = None
        if not block.stopped:
            problem = "工具輸入被截斷"
        elif parsed is None:
            problem = "參數不是合法的 JSON 物件"
        # The API requires an object, so unusable text is sent back wrapped.
        block.data["input"] = parsed if problem is None else {"INVALID_JSON": raw}
        return raw, problem

    def finish(self) -> ChatResult:
        if not self.done:
            raise LlmConnectionError("串流中斷：沒有收到 Claude 的結束事件（message_stop）")
        stop = self._stop_reason
        if not isinstance(stop, str):
            raise LlmResponseError("回應缺少 stop_reason")
        if stop == "refusal":
            raise self._refusal()
        blocks = [self._blocks[index] for index in sorted(self._blocks)]
        # Position of the last server-side fallback switch point, if any.
        boundary = max(
            (i for i, b in enumerate(blocks) if b.data["type"] == "fallback"), default=-1
        )
        answered = {b.data.get("tool_use_id") for b in blocks} - {None}
        tool_calls: list[ToolCall] = []
        replay: list[dict[str, Any]] = []
        for position, block in enumerate(blocks):
            data = block.data
            kind = data["type"]
            raw, problem = "", None
            if kind in _TOOL_INPUT_BLOCKS:
                raw, problem = self._finish_tool_input(block)
            if position < boundary:
                # Replay rule after a fallback: the declined model's thinking and unanswered
                # calls are omitted; text, answered server tools and the marker stay.
                keep = kind in ("text", "fallback", "compaction", "container_upload")
                keep = keep or kind.endswith("_tool_result")
                keep = keep or (kind != "tool_use" and data.get("id") in answered)
                if not keep:
                    continue
            if kind == "tool_use":
                if stop != "tool_use":
                    problem = _NOT_RUNNABLE.get(stop, f"回應因 {stop} 結束，這次的工具呼叫不可執行")
                tool_calls.append(
                    ToolCall(data["id"], data["name"], self._secret.scrub_data(raw), problem)
                )
            if kind == "thinking" and not (block.stopped and data.get("signature")):
                continue  # an unsigned block is rejected on replay
            if kind == "text" and not data.get("text"):
                continue
            replay.append(data)
        if stop == "tool_use" and not tool_calls:
            raise LlmResponseError("Claude 回報要呼叫工具，但回應中沒有任何工具呼叫")
        model = self._model
        if boundary >= 0:
            target = blocks[boundary].data.get("to")
            if isinstance(target, dict) and isinstance(target.get("model"), str):
                model = target["model"]
        content = "".join(b.data.get("text") or "" for b in blocks if b.data["type"] == "text")
        reasoning = "".join(
            b.data.get("thinking") or "" for b in blocks if b.data["type"] == "thinking"
        )
        return ChatResult(
            content=self._secret.scrub_data(content),
            reasoning=self._secret.scrub_data(reasoning),
            tool_calls=tool_calls,
            finish_reason=_FINISH_REASONS.get(stop, stop),
            usage=self._total_usage(),
            raw_model=model,
            content_blocks=self._secret.scrub_data(replay) or None,
            stop_reason=stop,
        )
