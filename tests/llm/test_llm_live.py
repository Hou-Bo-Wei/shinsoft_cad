"""Live tests against a real OpenAI-compatible server.

Skipped unless ``SHINCAD_LLM_LIVE=1``. The API key is read by the client from the
environment variable named in the config; this file never touches its value.
"""

from __future__ import annotations

import os

import pytest

from shincad.llm import LlmClient, StreamDone, TextDelta, load_config

pytestmark = pytest.mark.skipif(
    os.environ.get("SHINCAD_LLM_LIVE") != "1",
    reason="set SHINCAD_LLM_LIVE=1 to run tests against the real LLM server",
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


@pytest.fixture(scope="module")
def client() -> LlmClient:
    return LlmClient(load_config())


def test_live_list_models(client: LlmClient) -> None:
    models = client.list_models()
    assert models
    assert all(isinstance(m, str) for m in models)


def test_live_ping(client: LlmClient) -> None:
    assert client.ping() >= 0


def test_live_simple_chat(client: LlmClient) -> None:
    result = client.chat([{"role": "user", "content": "只回答一個字：好"}], max_tokens=2000)
    assert result.content
    assert result.usage is not None


def test_live_chat_with_tools(client: LlmClient) -> None:
    result = client.chat(
        [{"role": "user", "content": "請呼叫 add_numbers 計算 17 加 25。"}],
        tools=[_ADD_TOOL],
        max_tokens=4000,
    )
    assert result.tool_calls
    call = result.tool_calls[0]
    assert call.name == "add_numbers"
    assert call.arguments == {"a": 17, "b": 25}


def test_live_stream_text(client: LlmClient) -> None:
    events = list(client.stream([{"role": "user", "content": "請說一句問候。"}], max_tokens=2000))
    assert isinstance(events[-1], StreamDone)
    assert any(isinstance(e, TextDelta) for e in events)
    assert events[-1].result.content


def test_live_stream_with_tools(client: LlmClient) -> None:
    events = list(
        client.stream(
            [{"role": "user", "content": "請呼叫 add_numbers 計算 3 加 4。"}],
            tools=[_ADD_TOOL],
            max_tokens=4000,
        )
    )
    done = events[-1]
    assert isinstance(done, StreamDone)
    assert done.result.tool_calls
    assert done.result.tool_calls[0].arguments == {"a": 3, "b": 4}
