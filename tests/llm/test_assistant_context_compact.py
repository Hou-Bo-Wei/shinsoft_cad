"""ModelingAssistant: extra per-request context (the GUI's selection) and history compaction."""

from __future__ import annotations

import threading

import pytest

from assistant_fakes import ScriptedClient, assert_valid_history, call, text_reply, tools_reply
from shincad.core.document import Document
from shincad.core.session import Session
from shincad.llm import ModelingAssistant


def new_session() -> Session:
    session = Session(Document(name="t"))
    assert session.execute("part_create", {"name": "P"}).ok
    return session


def box(session: Session, dx: float = 10):
    return call("feature_add__box", {"part_id": session.document.parts[0].id, "params": {"dx": dx, "dy": 5, "dz": 5}})


def last_user(history: list[dict]) -> str:
    return [m["content"] for m in history if m["role"] == "user"][-1]


def test_context_is_appended_to_the_user_turn_and_runs_through_the_executor():
    session = new_session()
    ran: list[str] = []

    def executor(fn):
        ran.append("executor")
        return fn()

    assistant = ModelingAssistant(
        session,
        ScriptedClient(text_reply("好")),
        executor=executor,
        context_provider=lambda: ran.append("provider") or '{"selected":[1]}',
    )
    assistant.run("這個面")
    turn = last_user(assistant.history)
    assert turn.endswith('<selection>\n{"selected":[1]}\n</selection>') and "<model_state>" in turn
    assert ran.index("provider") > ran.index("executor")


def test_no_context_means_no_selection_block_and_a_broken_provider_is_ignored():
    session = new_session()
    assistant = ModelingAssistant(session, ScriptedClient(text_reply("好")), context_provider=lambda: None)
    assistant.run("一")
    assert "<selection>" not in last_user(assistant.history)

    def broken() -> str:
        raise RuntimeError("boom")

    assistant = ModelingAssistant(session, ScriptedClient(text_reply("好")), context_provider=broken)
    result = assistant.run("二")
    assert result.outcome == "done" and "<selection>" not in last_user(assistant.history)


def test_compact_history_shortens_old_turns_only_and_stays_valid():
    session = new_session()
    client = ScriptedClient(
        tools_reply(box(session), call("model_state", {})), text_reply("一"), text_reply("二"), text_reply("三")
    )
    assistant = ModelingAssistant(session, client, context_provider=lambda: '{"selected":[]}')
    for text in ("第一", "第二", "第三"):
        assistant.run(text)
    # make one old tool result long, as a big model_state would be
    index = next(i for i, m in enumerate(assistant._history) if m["role"] == "tool")
    assistant._history[index]["content"] = '{"ok":true,"data":"' + "y" * 800 + '"}'
    before = assistant.history_chars()
    changed = assistant.compact_history(keep_turns=1)
    assert changed >= 2
    history = assistant.history
    assert_valid_history(history)
    users = [m["content"] for m in history if m["role"] == "user"]
    assert "舊狀態已省略" in users[0] and "<selection>" not in users[0]
    assert "<model_state>\n{" in users[-1] and "<selection>" in users[-1]  # the newest turn is untouched
    stubs = [m["content"] for m in history if m["role"] == "tool" and "omitted" in m["content"]]
    assert stubs and all('"ok":true' in s.replace(" ", "") for s in stubs)
    assert assistant.history_chars() < before
    assert assistant.compact_history(keep_turns=1) == 0  # nothing left to shorten
    assert assistant.compact_history(keep_turns=10) == 0


def test_compact_history_is_refused_while_a_request_runs():
    session = new_session()
    inside = threading.Event()
    release = threading.Event()

    def slow(messages, cancel):
        inside.set()
        assert release.wait(10)
        return text_reply("好")

    assistant = ModelingAssistant(session, ScriptedClient(slow))
    thread = threading.Thread(target=lambda: assistant.run("x"))
    thread.start()
    assert inside.wait(10)
    with pytest.raises(RuntimeError):
        assistant.compact_history()
    release.set()
    thread.join(10)
