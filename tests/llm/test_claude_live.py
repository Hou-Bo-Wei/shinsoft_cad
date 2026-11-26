"""Live tests against the real Claude API. THEY COST MONEY.

Skipped unless ``SHINCAD_LLM_LIVE=1`` and ``SHINCAD_ANTHROPIC_API_KEY`` is set.
The client reads the key from the environment; this file never touches its value.
"""

from __future__ import annotations

import os
from typing import Any

import pytest

from shincad.llm import ClaudeClient, LlmConfig, tool_result_message, user_message

pytestmark = pytest.mark.skipif(
    os.environ.get("SHINCAD_LLM_LIVE") != "1" or "SHINCAD_ANTHROPIC_API_KEY" not in os.environ,
    reason="set SHINCAD_LLM_LIVE=1 and SHINCAD_ANTHROPIC_API_KEY to call the real Claude API",
)

_ADD_TOOL = {
    "type": "function",
    "function": {
        "name": "add_numbers",
        "description": "Add two integers and return the sum.",
        "parameters": {
            "type": "object",
            "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
            "required": ["a", "b"],
        },
    },
}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> ClaudeClient:
    # An empty key store, so the environment key is the one that gets used.
    monkeypatch.setenv("SHINCAD_CONFIG_DIR", str(tmp_path))
    return ClaudeClient(LlmConfig(provider="anthropic", effort="low", claude_max_tokens=4000))


def test_live_models(client: ClaudeClient) -> None:
    assert client.config.claude_model in client.list_models()
    assert client.ping() >= 0


def test_live_tool_round_trip(client: ClaudeClient) -> None:
    history = [user_message("請呼叫 add_numbers 計算 17 加 25，然後告訴我結果。")]
    first = client.chat(history, tools=[_ADD_TOOL])
    assert first.finish_reason == "tool_calls"
    assert first.tool_calls[0].arguments == {"a": 17, "b": 25}
    history += [first.to_message(), tool_result_message(first.tool_calls[0].id, "42")]
    second = client.chat(history, tools=[_ADD_TOOL])
    assert "42" in second.content
    assert second.usage is not None
