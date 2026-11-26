"""Turn ShinCAD's OpenAI-style messages and tools into Claude request parameters.

The conversion is deterministic and only ever appends as the history grows:
Claude's preserved thinking and the prompt cache both require an unchanged prefix.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from typing import Any

from .errors import LlmRequestError
from .types import CLAUDE_BLOCKS_KEY

FALLBACK_BETA = "server-side-fallback-2026-07-01"
_CACHE = {"type": "ephemeral"}

_FALLBACK_MODELS = frozenset(
    {"claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}
)
_SYSTEM_MESSAGE_MODELS = frozenset(
    {
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
        "claude-opus-4-8",
        "claude-opus-5",
        "claude-opus-5-5",
        "claude-fable-5",
        "claude-fable-5-1",
        "claude-fable-5-2",
        "claude-mythos-5",
        "claude-mythos-5-1",
        "claude-mythos-5-2",
    }
)
# Models that predate adaptive thinking reject both it and the effort setting.
_NO_ADAPTIVE_PREFIXES = (
    "claude-3",
    "claude-haiku-4",
    "claude-sonnet-4-0",
    "claude-sonnet-4-2",
    "claude-sonnet-4-5",
    "claude-opus-4-0",
    "claude-opus-4-1",
    "claude-opus-4-2",
    "claude-opus-4-5",
)
# Models that take adaptive thinking but have no "xhigh" effort level.
_NO_XHIGH_MODELS = frozenset({"claude-opus-4-6", "claude-sonnet-4-6"})
_DATE_SUFFIX_RE = re.compile(r"-\d{8}$")
_TOOL_ID_RE = re.compile(r"[a-zA-Z0-9_-]+")
# An error result must have content.
_NO_ERROR_DETAIL = "工具執行失敗，沒有提供錯誤訊息。"


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):  # e.g. 1e999, which JSON cannot carry back
        raise ValueError("number is out of range")
    return value


def parse_tool_input(text: str) -> dict[str, Any] | None:
    """Strictly parse tool arguments; None unless a valid JSON object with finite numbers."""
    try:
        value = json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _text_blocks(content: Any, role: str) -> list[dict[str, Any]]:
    """Text blocks for ``content``, without blank ones: the API rejects those."""
    if isinstance(content, str):
        texts = [content]
    elif isinstance(content, list) and all(
        isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
        for part in content
    ):
        texts = [part["text"] for part in content]
    else:
        raise LlmRequestError(f"「{role}」訊息的 content 必須是字串或文字片段清單")
    return [{"type": "text", "text": text} for text in texts if text.strip()]


def _safe_id(original: str, used: set[str]) -> str:
    """A unique id Claude accepts; ids from other servers may be repeated or use other characters."""
    base = original
    if not _TOOL_ID_RE.fullmatch(base):
        digest = hashlib.sha256(original.encode("utf-8", "surrogatepass")).hexdigest()[:8]
        base = re.sub(r"[^a-zA-Z0-9_-]", "_", original) + "_" + digest
    candidate, number = base, 1
    while candidate in used:
        number += 1
        candidate = f"{base}_{number}"
    used.add(candidate)
    return candidate


def _assistant_blocks(
    message: dict[str, Any], used_ids: set[str], id_map: dict[str, str]
) -> list[dict[str, Any]]:
    """Content blocks for one assistant turn; fills id_map for the tool results that follow."""
    raw = message.get(CLAUDE_BLOCKS_KEY)
    if raw is not None:
        if not isinstance(raw, list) or not all(
            isinstance(block, dict) and isinstance(block.get("type"), str) for block in raw
        ):
            raise LlmRequestError(f"助理訊息的「{CLAUDE_BLOCKS_KEY}」格式錯誤")
        if raw:
            for block in raw:
                if block["type"] == "tool_use" and isinstance(block.get("id"), str):
                    used_ids.add(block["id"])
            return copy.deepcopy(raw)
    content = message.get("content")
    blocks = [] if content is None else _text_blocks(content, "assistant")
    calls = message.get("tool_calls") or []
    if not isinstance(calls, list):
        raise LlmRequestError("助理訊息的 tool_calls 必須是陣列")
    for call in calls:
        function = call.get("function") if isinstance(call, dict) else None
        if (
            not isinstance(function, dict)
            or not isinstance(function.get("name"), str)
            or not isinstance(call.get("id"), str)
            or not call["id"]
        ):
            raise LlmRequestError("助理訊息的 tool_calls 項目缺少 id 或 name")
        arguments = function.get("arguments")
        if isinstance(arguments, dict):
            parsed: dict[str, Any] | None = copy.deepcopy(arguments)
        else:
            text = arguments if isinstance(arguments, str) else ""
            parsed = parse_tool_input(text) if text.strip() else {}
            if parsed is None:
                parsed = {"INVALID_JSON": text}
        new_id = _safe_id(call["id"], used_ids)
        id_map[call["id"]] = new_id
        blocks.append({"type": "tool_use", "id": new_id, "name": function["name"], "input": parsed})
    return blocks


def _tool_result(message: dict[str, Any], id_map: dict[str, str]) -> dict[str, Any]:
    call_id = message.get("tool_call_id")
    if not isinstance(call_id, str) or not call_id:
        raise LlmRequestError("工具結果訊息缺少 tool_call_id")
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": id_map.get(call_id, call_id)}
    content = message.get("content")
    if isinstance(content, list):
        content = _text_blocks(content, "tool")
    elif content is not None and not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    if isinstance(content, str) and not content.strip():
        content = None
    if message.get("is_error"):
        block["is_error"] = True
        content = content or _NO_ERROR_DETAIL
    if content:
        block["content"] = content
    return block


def convert_messages(
    messages: list[dict[str, Any]], *, system_messages: bool
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (top-level system blocks, Claude messages).

    Leading system messages become the system prompt. Later ones stay in place as
    mid-conversation system messages (or reminder text where the model lacks them),
    after the user turn they belong to. All tool results of a turn share one user
    message, ahead of any user text.
    """
    system: list[dict[str, Any]] = []
    converted: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []
    notices: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    id_map: dict[str, str] = {}
    started = False
    asked = False  # the pending turn includes a user message

    def flush() -> None:
        nonlocal asked
        content = results + texts
        if asked and not content:
            raise LlmRequestError("使用者訊息是空白的，沒有內容可傳給 Claude；請輸入文字後再送出")
        asked = False
        if notices:
            if not content:
                raise LlmRequestError("對話中途的系統訊息必須接在使用者訊息或工具結果之後")
            if not system_messages:
                content += [
                    {"type": "text", "text": f"<system-reminder>\n{n['text']}\n</system-reminder>"}
                    for n in notices
                ]
        if content:
            converted.append({"role": "user", "content": content})
        if notices and system_messages:
            converted.append({"role": "system", "content": list(notices)})
        results.clear()
        texts.clear()
        notices.clear()

    for message in messages:
        if not isinstance(message, dict):
            raise LlmRequestError("每一則訊息都必須是物件")
        role = message.get("role")
        if role == "system":
            blocks = _text_blocks(message.get("content"), "system")
            (notices if started else system).extend(blocks)
            continue
        if role == "user":
            texts.extend(_text_blocks(message.get("content"), "user"))
            asked = True
        elif role == "tool":
            results.append(_tool_result(message, id_map))
        elif role == "assistant":
            turn_ids: dict[str, str] = {}
            blocks = _assistant_blocks(message, used_ids, turn_ids)
            if not blocks:
                continue  # the API rejects empty turns
            flush()
            id_map = turn_ids
            converted.append({"role": "assistant", "content": blocks})
        else:
            raise LlmRequestError(f"不支援的訊息角色：{role!r}")
        started = True
    flush()
    if not converted:
        raise LlmRequestError("沒有可傳給 Claude 的對話訊息")
    return system, converted


def convert_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for tool in tools or []:
        function = tool.get("function") if isinstance(tool, dict) else None
        if (
            not isinstance(function, dict)
            or tool.get("type") != "function"
            or not isinstance(function.get("name"), str)
            or not function["name"]
        ):
            raise LlmRequestError("工具定義必須是 {\"type\": \"function\", \"function\": {\"name\": ...}} 格式")
        item: dict[str, Any] = {"name": function["name"]}
        if function.get("description"):
            item["description"] = function["description"]
        schema = function.get("parameters") or {"type": "object", "properties": {}}
        item["input_schema"] = dict(schema) if isinstance(schema, dict) else schema
        # The server then streams input unbuffered and unvalidated; the accumulator validates it.
        item["eager_input_streaming"] = True
        converted.append(item)
    return converted


def convert_tool_choice(choice: Any) -> dict[str, str] | None:
    if choice in (None, "auto") or choice == {"type": "auto"}:
        return None
    if choice == "none" or choice == {"type": "none"}:
        return {"type": "none"}
    raise LlmRequestError("Claude 不支援強制指定工具：tool_choice 只能是 \"auto\" 或 \"none\"")


def build_params(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    tool_choice: Any,
    *,
    model: str,
    max_tokens: int,
    effort: str,
) -> dict[str, Any]:
    """Keyword arguments for ``client.beta.messages.create`` (without ``stream``)."""
    base_model = _DATE_SUFFIX_RE.sub("", model)
    system, converted = convert_messages(
        messages, system_messages=base_model in _SYSTEM_MESSAGE_MODELS
    )
    params: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": converted,
        # Automatic breakpoint that follows the growing conversation.
        "cache_control": dict(_CACHE),
    }
    api_tools = convert_tools(tools)
    choice = convert_tool_choice(tool_choice)
    if api_tools:
        params["tools"] = api_tools
        if choice is not None:
            params["tool_choice"] = choice
    # A second breakpoint closes the static prefix (tools, then system).
    if system:
        system[-1] = {**system[-1], "cache_control": dict(_CACHE)}
        params["system"] = system
    elif api_tools:
        api_tools[-1]["cache_control"] = dict(_CACHE)
    if not model.startswith(_NO_ADAPTIVE_PREFIXES):
        params["thinking"] = {"type": "adaptive", "display": "summarized"}
        if effort == "xhigh" and base_model in _NO_XHIGH_MODELS:
            effort = "high"
        params["output_config"] = {"effort": effort}
    fallbacks = base_model in _FALLBACK_MODELS
    if fallbacks:
        params["fallbacks"] = "default"
    replays_fallback = any(
        block.get("type") == "fallback"
        for message in converted
        if message["role"] == "assistant"
        for block in message["content"]
    )
    if fallbacks or replays_fallback:
        params["betas"] = [FALLBACK_BETA]
    failure: str | None = None
    try:
        json.dumps(params, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        failure = f"請求內容無法轉成 JSON：{type(exc).__name__}"
    if failure is not None:
        raise LlmRequestError(failure)
    return params
