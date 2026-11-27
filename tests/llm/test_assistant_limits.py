"""Size limits of tool results / state text and secret masking in assistant errors."""

from __future__ import annotations

import json

from assistant_fakes import ScriptedClient, call, text_reply, tools_reply

from shincad.core.session import Session
from shincad.llm import AssistantError, ModelingAssistant, ToolFinished
from shincad.llm.assistant_tools import (
    MAX_RESULT_CHARS,
    MAX_STATE_CHARS,
    ToolOutcome,
    bounded_state_text,
)

FAKE_KEY = "sk-ant-api03-FAKEKEYFORTESTSONLY0123456789"


def test_a_huge_tool_result_is_replaced_by_an_excerpt() -> None:
    outcome = ToolOutcome(True, {"ok": True, "data": {"blob": "x" * 50000}})
    text = outcome.to_json()
    assert len(text) < MAX_RESULT_CHARS
    data = json.loads(text)
    assert data["ok"] is True and data["truncated"] is True and data["original_chars"] > 50000
    assert "model_state" in data["note"]


def test_a_normal_tool_result_is_untouched() -> None:
    outcome = ToolOutcome(False, {"ok": False, "error": "壞掉了"})
    assert json.loads(outcome.to_json()) == {"ok": False, "error": "壞掉了"}


def _big_state(features: int) -> dict:
    entries = [
        {"id": f"f{i}", "type": "box", "name": f"方塊{i}", "state": "ok", "params": {"dx": 1, "note": "y" * 100}}
        for i in range(features)
    ]
    return {"document": "doc", "parts": [{"id": "part1", "name": "p", "features": entries, "geometry": None}]}


def test_state_text_drops_parameters_first_then_truncates() -> None:
    small = _big_state(3)
    assert bounded_state_text(small) == json.dumps(small, ensure_ascii=False, separators=(",", ":"))
    slimmed = bounded_state_text(_big_state(60))
    assert len(slimmed) <= MAX_STATE_CHARS
    assert json.loads(slimmed)["parts"][0]["features"][0] == {"id": "f0", "type": "box", "name": "方塊0", "state": "ok"}
    cut_off = bounded_state_text(_big_state(2000))
    assert len(cut_off) <= MAX_STATE_CHARS + 100 and "已截斷" in cut_off


def test_an_unexpected_client_exception_does_not_leak_the_key() -> None:
    client = ScriptedClient(RuntimeError(f"boom with Authorization x-api-key {FAKE_KEY}"))
    assistant = ModelingAssistant(Session(), client)
    events: list = []
    finished = assistant.run("做一個方塊", events.append)
    assert finished.outcome == "error"
    errors = [e for e in events if isinstance(e, AssistantError)]
    assert errors and FAKE_KEY not in errors[0].message and FAKE_KEY not in (finished.error or "")
    assert FAKE_KEY not in json.dumps(assistant.history, ensure_ascii=False)


def test_a_failing_executor_job_does_not_leak_the_key_to_the_model() -> None:
    state = {"first": True}

    def executor(fn):
        if state["first"]:
            state["first"] = False
            return fn()  # request start
        raise RuntimeError(f"cannot run: {FAKE_KEY}")

    client = ScriptedClient(tools_reply(call("model_state", {})), text_reply("結束"))
    assistant = ModelingAssistant(Session(), client, executor=executor)
    events: list = []
    assistant.run("看一下", events.append)
    results = [e for e in events if isinstance(e, ToolFinished)]
    assert results and not results[0].ok
    assert FAKE_KEY not in json.dumps(results[0].result, ensure_ascii=False)
    assert FAKE_KEY not in json.dumps(assistant.history, ensure_ascii=False)
