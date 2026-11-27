"""The assistant loop with a scripted client: success, undo, usage, every failure path."""

from __future__ import annotations

import json
import threading

import pytest
from assistant_fakes import (
    ScriptedClient,
    assert_valid_history,
    call,
    circle_sketch,
    rect_sketch,
    text_reply,
    tool_results,
    tools_reply,
)

from shincad.core.session import Session
from shincad.llm import (
    AssistantError,
    AssistantText,
    LlmCancelled,
    LlmRefusalError,
    LlmServerError,
    ModelingAssistant,
    RequestFinished,
    TokenUsage,
    ToolFinished,
    ToolStarted,
    Usage,
)

BOX_WITH_HOLE = [
    tools_reply(call("part_create", {"name": "方塊"})),
    tools_reply(
        call("feature_add__sketch", {"part_id": "part1", "params": {"sketch": rect_sketch(0, 0, 100, 60)}}),
        call("feature_add__extrude", {"part_id": "part1", "params": {"sketch": "f1", "depth": 40}}),
        call("feature_add__sketch", {"part_id": "part1", "params": {"sketch": circle_sketch(50, 30, 10)}}),
        call(
            "feature_add__extrude",
            {"part_id": "part1", "params": {"sketch": "f3", "mode": "cut", "end": "through_all_both"}},
        ),
        text="開始建模",
    ),
    tools_reply(call("model_state", {})),
    text_reply("已建立 100×60×40 的方塊並打了直徑 20 的通孔。"),
]


def _run(client, session=None, text="做一個 100×60×40 的方塊，中間打直徑 20 的通孔", **kwargs):
    session = session or Session()
    assistant = ModelingAssistant(session, client, **kwargs)
    events: list = []
    finished = assistant.run(text, events.append)
    return session, assistant, events, finished


def _geometry(session: Session) -> dict:
    return session.document.parts[0].summary()


def test_builds_the_part_and_one_undo_reverts_the_request() -> None:
    client = ScriptedClient(*BOX_WITH_HOLE)
    session, assistant, events, finished = _run(client)
    assert finished.outcome == "done" and finished.changed and finished.error is None
    assert finished.steps == 4
    assert finished.text == "開始建模\n已建立 100×60×40 的方塊並打了直徑 20 的通孔。"
    summary = _geometry(session)
    assert summary["volume"] == pytest.approx(240000 - 3.14159265 * 100 * 40, rel=1e-4)
    assert summary["bbox"]["min"] == pytest.approx([0, 0, 0], abs=1e-6)
    assert summary["bbox"]["max"] == pytest.approx([100, 60, 40], abs=1e-6)
    assert finished.summary["parts"][0]["geometry"]["size"] == [100, 60, 40]
    assert session.history() == ["AI：做一個 100×60×40 的方塊，中間打直徑 …"]
    assert session.undo() and session.document.parts == []
    assert not session.can_undo
    assert isinstance(events[-1], RequestFinished)
    started = [e for e in events if isinstance(e, ToolStarted)]
    assert [e.name for e in started][:2] == ["part_create", "feature_add__sketch"]
    assert started[0].arguments == {"name": "方塊"} and started[0].command == "part_create"
    assert all(e.ok for e in events if isinstance(e, ToolFinished))
    assert [e.text for e in events if isinstance(e, AssistantText)][0] == "開始建模"
    assert_valid_history(assistant.history)


def test_system_prompt_and_tools_are_fixed_and_history_only_grows() -> None:
    client = ScriptedClient(*BOX_WITH_HOLE, text_reply("好"))
    _, assistant, _, _ = _run(client)
    assistant.run("再說一次尺寸")
    first = client.requests[0]
    for request in client.requests:
        assert request["tools"] == first["tools"]
        assert request["messages"][0] == first["messages"][0]
        assert request["messages"][0]["role"] == "system"
        assert "繁體中文" in request["messages"][0]["content"]
    for earlier, later in zip(client.requests, client.requests[1:]):
        assert later["messages"][: len(earlier["messages"])] == earlier["messages"]
    # every user turn carries the model state of its own start
    users = [m["content"] for m in assistant.history if m["role"] == "user"]
    assert '"parts":[]' in users[0]
    assert '"volume":227433.6' in users[1] and "<model_state>" in users[1]


def test_usage_is_accumulated_per_request_and_per_conversation() -> None:
    client = ScriptedClient(
        tools_reply(call("model_state"), usage=Usage(100, 10, 110, cache_read_tokens=60, cache_write_tokens=30)),
        text_reply(usage=Usage(200, 20, 220, cache_read_tokens=150)),
        text_reply(usage=Usage(300, 5, 305, cache_read_tokens=250, cache_write_tokens=10)),
    )
    _, assistant, _, first = _run(client)
    assert first.usage == TokenUsage(2, 300, 30, 210, 30)
    assert first.usage.total_tokens == 330 and first.usage.uncached_prompt_tokens == 60
    second = assistant.run("還有嗎")
    assert second.usage == TokenUsage(1, 300, 5, 250, 10)
    assert assistant.usage == second.conversation_usage == TokenUsage(3, 600, 35, 460, 40)


def test_bad_arguments_unknown_tool_and_command_failure_each_get_an_error_result() -> None:
    client = ScriptedClient(
        tools_reply(
            call("part_create", raw='{"name": '),
            call("fillet", {"radius": 2}),
            call("part_rename", {"part_id": "part9", "name": "x"}),
            call("part_create", ["not", "an", "object"]),
        ),
        text_reply("抱歉"),
    )
    _, assistant, events, finished = _run(client)
    assert finished.outcome == "done" and not finished.changed
    results = tool_results(assistant.history)
    assert len(results) == 4 and all(r["_is_error"] and not r["ok"] for r in results)
    assert "JSON" in results[0]["error"]
    assert "fillet" in results[1]["error"] and "feature_add__box" in results[1]["error"]
    assert "part9" in results[2]["error"]
    started = [e for e in events if isinstance(e, ToolStarted)]
    assert started[0].arguments is None and started[1].command is None
    assert_valid_history(assistant.history)
    # the model saw the errors in its next request
    assert client.requests[1]["messages"][-1]["role"] == "tool"


def test_a_feature_that_fails_to_rebuild_is_reported_and_taken_back() -> None:
    client = ScriptedClient(
        tools_reply(call("part_create", {})),
        tools_reply(call("feature_add__box", {"part_id": "part1", "params": {"dx": 10, "dy": 10, "dz": 10}})),
        tools_reply(
            call(
                "feature_add__extrude",
                {"part_id": "part1", "params": {"sketch": "f1", "depth": 5}},
            )
        ),
        text_reply(),
    )
    session, assistant, _, finished = _run(client)
    last = tool_results(assistant.history)[-1]
    assert last["_is_error"] and "已自動復原" in last["error"] and "不是草圖特徵" in last["error"]
    assert [f.type for f in session.document.parts[0].features] == ["box"]
    assert finished.summary["parts"][0]["geometry"]["volume"] == 1000
    assert session.undo() and session.document.parts == []


def test_cancel_during_a_tool_answers_the_remaining_calls_and_keeps_applied_changes() -> None:
    client = ScriptedClient(
        tools_reply(
            call("part_create", {}),
            call("feature_add__box", {"part_id": "part1", "params": {"dx": 1, "dy": 1, "dz": 1}}),
        ),
        text_reply("下一個請求"),
    )
    session = Session()
    assistant = ModelingAssistant(session, client)
    events: list = []

    def on_event(event):
        events.append(event)
        if isinstance(event, ToolFinished) and event.name == "part_create":
            assistant.cancel()

    finished = assistant.run("做方塊", on_event)
    assert finished.outcome == "cancelled" and finished.changed
    assert [e.kind for e in events if isinstance(e, AssistantError)] == ["cancelled"]
    results = tool_results(assistant.history)
    assert results[0]["ok"] and results[1]["_is_error"] and "中止" in results[1]["error"]
    assert len(session.document.parts) == 1 and session.document.parts[0].features == []
    assert len(client.requests) == 1
    assert_valid_history(assistant.history)
    # one undo removes what the cancelled request did
    assert session.history() == ["AI：做方塊"]
    # the next request works and tells the model what happened
    again = assistant.run("繼續")
    assert again.outcome == "done"
    note = client.requests[1]["messages"][-1]["content"]
    assert "使用者中止" in note and note.index("系統註記") < note.index("繼續")
    assert_valid_history(assistant.history)


def test_cancel_while_the_model_is_streaming_discards_the_reply() -> None:
    session = Session()
    holder: dict = {}

    def cancel_now(messages, cancel):
        holder["assistant"].cancel()
        return tools_reply(call("part_create", {}))

    client = ScriptedClient(tools_reply(call("model_state")), cancel_now, text_reply())
    assistant = ModelingAssistant(session, client)
    holder["assistant"] = assistant
    finished = assistant.run("做方塊")
    assert finished.outcome == "cancelled" and not finished.changed
    history = assistant.history
    assert history[-1]["role"] == "tool"  # the cancelled reply was never recorded
    assert session.document.parts == []
    assert_valid_history(history)
    assert assistant.run("再試").outcome == "done"
    assert_valid_history(assistant.history)


def test_client_raising_cancelled_ends_the_request() -> None:
    client = ScriptedClient(LlmCancelled("請求已被使用者取消"), text_reply())
    _, assistant, events, finished = _run(client)
    assert finished.outcome == "cancelled" and finished.usage.model_calls == 1
    assert isinstance(events[-2], AssistantError) and isinstance(events[-1], RequestFinished)
    assert assistant.run("再一次").outcome == "done"
    assert_valid_history(assistant.history)


def test_step_limit_answers_unexecuted_calls() -> None:
    client = ScriptedClient(
        tools_reply(call("part_create", {})),
        tools_reply(call("feature_add__box", {"part_id": "part1", "params": {"dx": 1, "dy": 1, "dz": 1}})),
        text_reply(),
    )
    session, assistant, _, finished = _run(client, max_steps=2)
    assert finished.outcome == "step_limit" and finished.steps == 2
    last = tool_results(assistant.history)[-1]
    assert last["_is_error"] and "步數上限" in last["error"]
    assert session.document.parts[0].features == []  # not executed
    assert_valid_history(assistant.history)
    assert assistant.run("繼續").outcome == "done"
    assert "步數上限" in client.requests[-1]["messages"][-1]["content"]


def test_pause_turn_continues_without_a_new_user_message() -> None:
    client = ScriptedClient(text_reply("思考中", finish="pause_turn"), text_reply("完成"))
    _, assistant, _, finished = _run(client)
    assert finished.outcome == "done" and finished.steps == 2
    assert finished.text == "思考中\n完成"
    assert client.requests[1]["messages"][-1]["role"] == "assistant"
    assert_valid_history(assistant.history)


def test_truncated_reply_with_tool_calls_answers_them_and_retries() -> None:
    client = ScriptedClient(
        tools_reply(
            call("part_create", raw='{"na', invalid="回應達到 max_tokens 上限，工具輸入可能不完整"),
            finish="length",
        ),
        text_reply("太長了", finish="length"),
    )
    session, assistant, _, finished = _run(client)
    assert finished.outcome == "length" and finished.steps == 2
    first = tool_results(assistant.history)[0]
    assert first["_is_error"] and "max_tokens" in first["error"]
    assert session.document.parts == []
    assert_valid_history(assistant.history)


def test_refusal_keeps_history_valid_and_counts_usage() -> None:
    refusal = LlmRefusalError("Claude 拒絕回應這個請求", category="cyber", usage=Usage(40, 2, 42))
    client = ScriptedClient(tools_reply(call("part_create", {})), refusal, text_reply())
    session, assistant, events, finished = _run(client)
    assert finished.outcome == "refused" and "拒絕" in finished.error
    assert finished.usage.model_calls == 2 and finished.usage.prompt_tokens == 140
    assert len(session.document.parts) == 1  # the applied step is kept
    assert [m["role"] for m in assistant.history] == ["system"]  # the refused request is not resent
    assert assistant.run("換個說法").outcome == "done"
    assert_valid_history(assistant.history)


def test_client_error_ends_the_request_and_the_next_one_still_works() -> None:
    client = ScriptedClient(LlmServerError("Claude 伺服器錯誤（500）"), text_reply())
    _, assistant, events, finished = _run(client)
    assert finished.outcome == "error" and "500" in finished.error
    assert [e.kind for e in events if isinstance(e, AssistantError)] == ["error"]
    assert assistant.run("再試一次").outcome == "done"
    assert_valid_history(assistant.history)


def test_unexpected_client_exception_is_contained() -> None:
    client = ScriptedClient(RuntimeError("boom"), text_reply())
    _, assistant, _, finished = _run(client)
    assert finished.outcome == "error" and "boom" in finished.error
    assert assistant.run("再試一次").outcome == "done"


def test_executor_failure_during_a_tool_still_produces_a_result() -> None:
    calls_seen: list[str] = []

    def executor(fn):
        calls_seen.append("x")
        if len(calls_seen) == 2:  # begin is 1st; the first tool call is 2nd
            raise RuntimeError("GUI 已關閉")
        return fn()

    client = ScriptedClient(tools_reply(call("part_create", {})), text_reply())
    _, assistant, _, finished = _run(client, executor=executor)
    result = tool_results(assistant.history)[0]
    assert result["_is_error"] and "GUI 已關閉" in result["error"]
    assert finished.outcome == "done"


def test_all_document_access_goes_through_the_executor() -> None:
    owner = threading.current_thread()
    seen: list[threading.Thread] = []
    session = Session()
    original = session.execute

    def checked_execute(name, params=None):
        seen.append(threading.current_thread())
        return original(name, params)

    session.execute = checked_execute  # type: ignore[method-assign]
    lock = threading.Lock()
    jobs: list = []

    def gui_executor(fn):
        # stand-in for "post to the GUI thread and wait"
        done = threading.Event()
        box: dict = {}
        with lock:
            jobs.append((fn, done, box))
        done.wait(10)
        if "error" in box:
            raise box["error"]
        return box["value"]

    client = ScriptedClient(*BOX_WITH_HOLE)
    assistant = ModelingAssistant(session, client, executor=gui_executor)
    out: dict = {}
    worker = threading.Thread(target=lambda: out.setdefault("finished", assistant.run("做方塊")))
    worker.start()
    while worker.is_alive() or jobs:
        with lock:
            job = jobs.pop(0) if jobs else None
        if job is None:
            worker.join(0.005)
            continue
        fn, done, box = job
        try:
            box["value"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["error"] = exc
        done.set()
    assert out["finished"].outcome == "done"
    assert seen and all(thread is owner for thread in seen)
    assert session.document.parts[0].summary()["volume"] > 0


def test_listener_exceptions_do_not_break_the_request() -> None:
    client = ScriptedClient(*BOX_WITH_HOLE)
    session = Session()
    assistant = ModelingAssistant(session, client)

    def broken(event):
        raise ValueError("listener bug")

    assert assistant.run("做方塊", broken).outcome == "done"
    assert_valid_history(assistant.history)


def test_only_one_request_at_a_time_and_empty_text_is_rejected() -> None:
    release = threading.Event()
    entered = threading.Event()

    def slow(messages, cancel):
        entered.set()
        release.wait(5)
        return text_reply()

    assistant = ModelingAssistant(Session(), ScriptedClient(slow))
    worker = threading.Thread(target=assistant.run, args=("慢慢來",))
    worker.start()
    assert entered.wait(5)
    assert assistant.busy
    with pytest.raises(RuntimeError):
        assistant.run("插隊")
    release.set()
    worker.join(5)
    assert not assistant.busy
    with pytest.raises(ValueError):
        assistant.run("   ")
    with pytest.raises(ValueError):
        ModelingAssistant(Session(), ScriptedClient(), max_steps=0)


def test_client_options_are_forwarded_and_history_is_a_copy() -> None:
    client = ScriptedClient(text_reply())
    _, assistant, _, _ = _run(client, client_options={"max_tokens": 4000})
    assert client.requests[0]["overrides"] == {"max_tokens": 4000}
    history = assistant.history
    history.append({"role": "user", "content": "x"})
    assert len(assistant.history) == len(history) - 1
    assert json.dumps(assistant.tools) == json.dumps(client.requests[0]["tools"])
