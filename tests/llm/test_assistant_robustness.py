"""The assistant loop under hostile conditions: broken executors and listeners,
truncated, refused and cancelled replies, and what is left behind for the next request."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest
from assistant_fakes import (
    ScriptedClient,
    assert_valid_history,
    call,
    text_reply,
    tool_results,
    tools_reply,
)

import shincad.llm.assistant as assistant_module
from shincad.core.builtin_commands import register_builtin_commands
from shincad.core.commands import CommandRegistry, CommandSpec
from shincad.core.session import Session
from shincad.llm import (
    AssistantError,
    AssistantText,
    LlmRefusalError,
    LlmServerError,
    ModelingAssistant,
    RequestFinished,
    TokenUsage,
    ToolFinished,
    ToolStarted,
    Usage,
)
from shincad.llm.claude_messages import convert_messages
from shincad.llm.types import ChatResult


def _box_call(part_id: str = "part1"):
    return call("feature_add__box", {"part_id": part_id, "params": {"dx": 1, "dy": 1, "dz": 1}})


def _two_parts():
    return tools_reply(call("part_create", {}), call("part_create", {}))


def _failing_executor(fail_on: int, error: BaseException | None = None, *, run_first: bool = False):
    """Executor that raises on its ``fail_on``-th job (1 is the request's start)."""
    seen = [0]

    def executor(fn):
        seen[0] += 1
        if seen[0] == fail_on:
            if run_first:
                fn()
            raise error if error is not None else TimeoutError("GUI busy")
        return fn()

    return executor


def _assert_group_closed_and_undoable(session: Session) -> None:
    assert not session.in_group
    while session.can_undo:
        assert session.undo()
    assert session.document.parts == []


def _wire(history) -> bytes:
    """What the Claude client would put on the wire; raises when it cannot."""
    _, messages = convert_messages(history, system_messages=True)
    return json.dumps(messages, ensure_ascii=False, allow_nan=False).encode("utf-8")


# ------------------------------------------------------------ the undo group


def test_a_failed_closing_job_is_reported_and_the_group_is_closed_by_the_next_request() -> None:
    client = ScriptedClient(
        tools_reply(call("part_create", {})),
        text_reply(),
        tools_reply(call("part_create", {})),
        text_reply(),
    )
    session = Session()
    # jobs: 1 begin, 2 tool, 3 closing
    assistant = ModelingAssistant(session, client, executor=_failing_executor(3))
    events: list = []
    first = assistant.run("first", events.append)
    assert first.outcome == "error" and "GUI busy" in first.error
    assert first.changed and first.summary is None
    assert [e.kind for e in events if isinstance(e, AssistantError)] == ["error"]
    assert events[-1] == first and not assistant.busy

    second = assistant.run("second")
    assert second.outcome == "done" and second.changed
    assert session.history() == ["AI：first", "AI：second"]
    _assert_group_closed_and_undoable(session)


def test_changed_is_reported_when_closing_fails_even_if_nothing_ran() -> None:
    assistant = ModelingAssistant(Session(), ScriptedClient(text_reply()), executor=_failing_executor(2))
    finished = assistant.run("x")
    assert finished.outcome == "error" and finished.changed


def test_a_closing_job_that_returns_nothing_is_a_failed_closing() -> None:
    seen = [0]

    def executor(fn):
        seen[0] += 1
        return None if seen[0] == 2 else fn()

    session = Session()
    assistant = ModelingAssistant(session, ScriptedClient(text_reply(), text_reply()), executor=executor)
    finished = assistant.run("x")
    assert finished.outcome == "error" and finished.changed
    assert assistant.run("y").outcome == "done"
    assert not session.in_group


def test_a_late_closing_job_cannot_end_a_newer_requests_group() -> None:
    late: list = []
    seen = [0]

    def executor(fn):
        seen[0] += 1
        if seen[0] == 2:  # the first request's closing job times out but runs later
            late.append(fn)
            raise TimeoutError("GUI busy")
        return fn()

    session = Session()
    open_after_late: list[bool] = []

    def model(messages, cancel):
        late.pop()()
        open_after_late.append(session.in_group)
        return text_reply()

    assistant = ModelingAssistant(session, ScriptedClient(text_reply(), model), executor=executor)
    assistant.run("first")
    assert assistant.run("second").outcome == "done"
    assert open_after_late == [True] and not session.in_group


@pytest.mark.parametrize("event_type", [AssistantText, ToolStarted, ToolFinished])
def test_a_base_exception_from_the_listener_leaves_history_and_group_consistent(event_type) -> None:
    client = ScriptedClient(
        tools_reply(call("part_create", {}), call("part_create", {}), text="好"),
        text_reply(),
    )
    session = Session()
    assistant = ModelingAssistant(session, client)
    events: list = []
    raised = []

    def listener(event):
        events.append(event)
        if isinstance(event, event_type) and not raised:
            raised.append(event)
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        assistant.run("做兩個零件", listener)
    assert not assistant.busy and not session.in_group
    assert_valid_history(assistant.history)
    finished = events[-1]
    assert isinstance(finished, RequestFinished) and finished.outcome == "error"
    assert finished.usage.model_calls == 1 and assistant.usage.model_calls == 1
    assert finished.changed == (event_type is ToolFinished)
    assert assistant.run("繼續").outcome == "done"
    assert_valid_history(assistant.history)
    _assert_group_closed_and_undoable(session)


@pytest.mark.parametrize("event_type", [AssistantError, RequestFinished])
def test_a_base_exception_from_a_closing_event_still_closes_everything(event_type) -> None:
    session = Session()
    assistant = ModelingAssistant(
        session, ScriptedClient(tools_reply(call("part_create", {})), LlmServerError("500"), text_reply())
    )
    events: list = []

    def listener(event):
        events.append(event)
        if isinstance(event, event_type):
            raise SystemExit(3)

    with pytest.raises(SystemExit):
        assistant.run("x", listener)
    # raising on an earlier closing event must not swallow the final one
    assert isinstance(events[-1], RequestFinished) and events[-1].outcome == "error"
    assert not assistant.busy and not session.in_group
    assert_valid_history(assistant.history)
    assert assistant.run("y").outcome == "done"


def test_a_base_exception_from_the_executor_answers_every_tool_call() -> None:
    client = ScriptedClient(_two_parts(), text_reply())
    session = Session()
    assistant = ModelingAssistant(
        session, client, executor=_failing_executor(3, asyncio.CancelledError())
    )
    with pytest.raises(asyncio.CancelledError):
        assistant.run("x")
    results = tool_results(assistant.history)
    assert len(results) == 2 and results[0]["ok"] and results[1]["_is_error"]
    assert not session.in_group and not assistant.busy
    assert_valid_history(assistant.history)
    assert assistant.run("y").outcome == "done"
    _assert_group_closed_and_undoable(session)


def test_a_start_job_that_ran_but_raised_does_not_leave_the_group_open() -> None:
    session = Session()
    inside = [False]
    ended_inside: list[bool] = []
    original = session.end_group

    def end_group():
        ended_inside.append(inside[0])
        return original()

    session.end_group = end_group
    jobs = [0]

    def executor(fn):
        jobs[0] += 1
        inside[0] = True
        try:
            result = fn()
        finally:
            inside[0] = False
        if jobs[0] == 1:  # the job ran, but its result never reached the worker
            raise TimeoutError("GUI busy")
        return result

    assistant = ModelingAssistant(session, ScriptedClient(text_reply()), executor=executor)
    finished = assistant.run("x")
    assert finished.outcome == "error" and not finished.changed and finished.steps == 0
    assert not session.in_group and len(assistant.history) == 1
    assert ended_inside == [True]


def test_a_base_exception_from_the_closing_job_is_raised_after_the_request_is_reported() -> None:
    session = Session()
    assistant = ModelingAssistant(
        session,
        ScriptedClient(tools_reply(call("part_create", {})), text_reply(), text_reply()),
        executor=_failing_executor(3, asyncio.CancelledError()),
    )
    events: list = []
    with pytest.raises(asyncio.CancelledError):
        assistant.run("x", events.append)
    finished = events[-1]
    assert isinstance(finished, RequestFinished)
    assert finished.outcome == "error" and finished.changed and not assistant.busy
    assert assistant.run("y").outcome == "done" and not session.in_group


def test_a_failure_while_reading_the_state_closes_the_group(monkeypatch) -> None:
    def broken(document):
        raise RuntimeError("summary bug")

    monkeypatch.setattr(assistant_module, "summarize_document", broken)
    session = Session()
    closed_in_job: list[bool] = []

    def executor(fn):
        try:
            return fn()
        finally:
            closed_in_job.append(not session.in_group)

    assistant = ModelingAssistant(session, ScriptedClient(), executor=executor)
    finished = assistant.run("x")
    assert finished.outcome == "error" and "summary bug" in finished.error
    # closed by the start job itself, not by a later clean-up job
    assert closed_in_job[0] and not session.in_group


def test_the_group_is_opened_and_closed_only_inside_the_executor() -> None:
    session = Session()
    inside = [False]
    calls: list[tuple[str, bool]] = []

    def spy(name):
        original = getattr(session, name)

        def wrapper(*args):
            calls.append((name, inside[0]))
            return original(*args)

        setattr(session, name, wrapper)

    spy("begin_group")
    spy("end_group")

    def executor(fn):
        inside[0] = True
        try:
            return fn()
        finally:
            inside[0] = False

    assistant = ModelingAssistant(
        session, ScriptedClient(tools_reply(call("part_create", {})), text_reply()), executor=executor
    )
    assert assistant.run("x").outcome == "done"
    assert calls == [("begin_group", True), ("end_group", True)]


def test_a_group_the_caller_already_holds_stays_open() -> None:
    session = Session()
    session.begin_group("outer")
    assistant = ModelingAssistant(session, ScriptedClient(text_reply()))
    assert assistant.run("x").outcome == "done"
    assert session.in_group
    session.end_group()
    assert not session.in_group


# ----------------------------------------------------------- truncated replies


def _truncated(*calls_):
    return tools_reply(
        *calls_, finish="length", usage=Usage(1000, 64000, 65000)
    )


def _cut_call():
    return call("feature_add__box", raw='{"par', invalid="回應達到 max_tokens 上限，工具輸入可能不完整")


def test_two_truncated_replies_in_a_row_end_the_request() -> None:
    client = ScriptedClient(*[_truncated(_cut_call()) for _ in range(30)])
    assistant = ModelingAssistant(Session(), client)
    finished = assistant.run("x")
    assert finished.outcome == "length" and finished.steps == 2
    assert finished.usage.completion_tokens == 128000
    assert len(tool_results(assistant.history)) == 2
    assert_valid_history(assistant.history)


def test_the_second_truncated_reply_runs_no_tool() -> None:
    session = Session()
    client = ScriptedClient(_truncated(_cut_call()), _truncated(call("part_create", {})))
    finished = ModelingAssistant(session, client).run("x")
    assert finished.outcome == "length" and session.document.parts == []


def test_truncated_replies_that_are_not_consecutive_do_not_end_the_request() -> None:
    client = ScriptedClient(
        _truncated(_cut_call()),
        tools_reply(call("part_create", {})),
        _truncated(_cut_call()),
        text_reply(),
    )
    finished = ModelingAssistant(Session(), client).run("x")
    assert finished.outcome == "done" and finished.steps == 4


# ------------------------------------------------------ results that cannot be sent


def _odd_registry(value):
    registry = CommandRegistry()
    register_builtin_commands(registry)
    registry.register(
        CommandSpec("odd", "d", "l", {"type": "object", "properties": {}}, lambda d, p: {"v": value})
    )
    return registry


def _cycle():
    items: list = []
    items.append(items)
    return items


class _Unprintable:
    def __repr__(self) -> str:
        raise RuntimeError("no repr")


@pytest.mark.parametrize(
    "value",
    [{1, 2}, object(), float("nan"), [float("inf")], {(1, 2): "tuple key"}, _cycle(), "\ud800", 10**6000, _Unprintable(), b"raw"],
    ids=["set", "object", "nan", "inf", "tuple-key", "cycle", "surrogate", "huge-int", "no-repr", "bytes"],
)
def test_command_data_that_is_not_json_still_gets_a_sendable_result(value) -> None:
    session = Session(registry=_odd_registry(value))
    assistant = ModelingAssistant(
        session, ScriptedClient(tools_reply(call("odd", {}), call("part_create", {})), text_reply(), text_reply())
    )
    events: list = []
    finished = assistant.run("x", events.append)
    assert finished.outcome == "done", finished.error
    results = tool_results(assistant.history)
    assert len(results) == 2 and results[0]["ok"] and results[1]["ok"]
    for event in events:
        if isinstance(event, ToolFinished):
            json.dumps(event.result, allow_nan=False)
    assert assistant.run("y").outcome == "done"
    assert_valid_history(assistant.history)
    _wire(assistant.history)


def test_text_that_cannot_be_encoded_never_poisons_the_history() -> None:
    session = Session()
    session.execute("part_create", {"name": "bad\ud800name"})
    assistant = ModelingAssistant(session, ScriptedClient(text_reply()))
    assert assistant.run("看看\udfff").outcome == "done"
    _wire(assistant.history)


def test_an_executor_that_returns_nothing_for_a_tool_still_answers_the_call() -> None:
    seen = [0]

    def executor(fn):
        seen[0] += 1
        return None if seen[0] == 2 else fn()

    assistant = ModelingAssistant(Session(), ScriptedClient(_two_parts(), text_reply()), executor=executor)
    finished = assistant.run("x")
    assert finished.outcome == "done", finished.error
    results = tool_results(assistant.history)
    assert len(results) == 2 and results[0]["_is_error"] and "model_state" in results[0]["error"]
    assert results[1]["ok"]
    assert_valid_history(assistant.history)


def test_an_internal_failure_between_tool_calls_answers_the_rest(monkeypatch) -> None:
    def broken(self, call_, on_event):
        raise RuntimeError("loop bug")

    monkeypatch.setattr(ModelingAssistant, "_run_one", broken)
    assistant = ModelingAssistant(Session(), ScriptedClient(_two_parts(), text_reply()))
    events: list = []
    finished = assistant.run("x", events.append)
    assert finished.outcome == "error" and "loop bug" in finished.error
    results = tool_results(assistant.history)
    assert len(results) == 2 and all(r["_is_error"] and not r["ok"] for r in results)
    assert len([e for e in events if isinstance(e, ToolFinished)]) == 2
    assert isinstance(events[-1], RequestFinished)
    assert_valid_history(assistant.history)


# ------------------------------------------------------- starting the next request


def test_the_next_request_can_start_inside_the_finished_callback() -> None:
    assistant = ModelingAssistant(
        Session(), ScriptedClient(tools_reply(call("part_create", {})), text_reply("一"), text_reply("二"))
    )
    nested: list = []

    def listener(event):
        if isinstance(event, RequestFinished):
            assert not assistant.busy
            nested.append(assistant.run("第二個"))

    first = assistant.run("第一個", listener)
    assert first.outcome == "done" and first.text == "一"
    assert [(f.outcome, f.text) for f in nested] == [("done", "二")]
    assert not assistant.busy
    assert_valid_history(assistant.history)


def test_the_next_request_can_start_after_a_request_that_could_not_begin() -> None:
    assistant = ModelingAssistant(Session(), ScriptedClient(text_reply()), executor=_failing_executor(1))
    nested: list = []

    def listener(event):
        if isinstance(event, RequestFinished):
            nested.append(assistant.run("再一次"))

    assert assistant.run("x", listener).outcome == "error"
    assert [f.outcome for f in nested] == ["done"]


def test_the_ending_request_does_not_mark_a_newer_one_idle() -> None:
    entered = threading.Event()
    release = threading.Event()

    def slow(messages, cancel):
        entered.set()
        release.wait(5)
        return text_reply()

    assistant = ModelingAssistant(Session(), ScriptedClient(text_reply(), slow))
    workers: list[threading.Thread] = []

    def listener(event):
        if isinstance(event, RequestFinished):
            workers.append(threading.Thread(target=assistant.run, args=("第二個",)))
            workers[0].start()
            assert entered.wait(5)

    assistant.run("第一個", listener)
    try:
        assert assistant.busy
        with pytest.raises(RuntimeError):
            assistant.run("插隊")
    finally:
        release.set()
        workers[0].join(5)
    assert not assistant.busy


# ----------------------------------------------------------------- refusal


def test_a_refused_request_is_removed_from_the_conversation() -> None:
    client = ScriptedClient(
        text_reply("第一個完成"),
        tools_reply(call("part_create", {"name": "AI"})),
        LlmRefusalError("Claude 拒絕回應這個請求", category="cyber", usage=Usage(40, 2, 42)),
        text_reply(),
    )
    session = Session()
    assistant = ModelingAssistant(session, client)
    assistant.run("正常請求")
    before = assistant.history
    finished = assistant.run("REFUSED-REQUEST-TEXT")
    assert finished.outcome == "refused" and finished.changed
    assert assistant.history == before
    assert len(session.document.parts) == 1

    assert assistant.run("換個說法").outcome == "done"
    sent = client.requests[-1]["messages"]
    assert sent[: len(before)] == before and len(sent) == len(before) + 1
    assert "REFUSED-REQUEST-TEXT" not in json.dumps(sent, ensure_ascii=False)
    note = sent[-1]["content"]
    assert "拒絕" in note and "已套用的變更" in note and "不要" in note
    assert note.index("系統註記") < note.index("換個說法")
    assert_valid_history(assistant.history)


def test_a_refusal_keeps_the_notes_the_refused_message_was_carrying() -> None:
    client = ScriptedClient(LlmServerError("500"), LlmRefusalError("拒絕"), text_reply())
    assistant = ModelingAssistant(Session(), client)
    assistant.run("甲")
    assistant.run("乙")
    assistant.run("丙")
    note = client.requests[-1]["messages"][-1]["content"]
    assert "發生錯誤" in note and "拒絕" in note
    assert note.index("發生錯誤") < note.index("拒絕")


def test_reset_starts_a_new_conversation() -> None:
    client = ScriptedClient(LlmServerError("500"), text_reply("舊"), text_reply("新"))
    assistant = ModelingAssistant(Session(), client)
    assistant.run("甲")
    assistant.run("乙")
    assistant.reset()
    assert [m["role"] for m in assistant.history] == ["system"]
    assert assistant.usage == TokenUsage()
    assistant.run("丙")
    sent = client.requests[-1]["messages"]
    assert [m["role"] for m in sent] == ["system", "user"]
    assert sent[0] == client.requests[0]["messages"][0]
    assert assistant.usage.model_calls == 1


def test_reset_drops_pending_notes() -> None:
    client = ScriptedClient(LlmServerError("500"), text_reply())
    assistant = ModelingAssistant(Session(), client)
    assistant.run("甲")
    assistant.reset()
    assistant.run("乙")
    assert "系統註記" not in client.requests[-1]["messages"][-1]["content"]


def test_reset_is_rejected_while_busy() -> None:
    errors: list = []

    def model(messages, cancel):
        try:
            assistant.reset()
        except RuntimeError as exc:
            errors.append(exc)
        return text_reply()

    assistant = ModelingAssistant(Session(), ScriptedClient(model))
    assert assistant.run("x").outcome == "done"
    assert errors and len(assistant.history) == 3


# --------------------------------------------------------- thinking-only replies


@pytest.mark.parametrize("finish", ["stop", "length"])
@pytest.mark.parametrize("kind", ["thinking", "redacted_thinking"])
def test_a_reply_of_only_thinking_is_not_recorded(finish: str, kind: str) -> None:
    block = (
        {"type": "thinking", "thinking": "t", "signature": "s"}
        if kind == "thinking"
        else {"type": "redacted_thinking", "data": "d"}
    )
    reply = ChatResult(content="", finish_reason=finish, content_blocks=[block], usage=Usage(1, 2, 3))
    client = ScriptedClient(reply, text_reply())
    assistant = ModelingAssistant(Session(), client)
    finished = assistant.run("x")
    assert finished.outcome == ("done" if finish == "stop" else "length")
    assert finished.usage.completion_tokens == 2
    assert [m["role"] for m in assistant.history] == ["system", "user"]
    assistant.run("y")
    _, sent = convert_messages(client.requests[-1]["messages"], system_messages=True)
    assert [m["role"] for m in sent] == ["user"]


def test_a_reply_with_thinking_and_text_is_recorded_unchanged() -> None:
    blocks = [
        {"type": "thinking", "thinking": "t", "signature": "s"},
        {"type": "text", "text": "好"},
    ]
    reply = ChatResult(content="好", finish_reason="stop", content_blocks=blocks)
    assistant = ModelingAssistant(Session(), ScriptedClient(reply))
    assistant.run("x")
    assert assistant.history[-1]["anthropic_content"] == blocks


# ------------------------------------------------------------- usage and notes


def test_cancel_after_a_complete_reply_discards_it_but_counts_its_tokens() -> None:
    usage = Usage(5000, 700, 5700, cache_read_tokens=4000, cache_write_tokens=100)
    assistant = ModelingAssistant(Session(), ScriptedClient(text_reply("hi", usage=usage)))
    finished = assistant.run(
        "x", lambda e: assistant.cancel() if isinstance(e, AssistantText) else None
    )
    assert finished.outcome == "cancelled"
    assert finished.usage == TokenUsage(1, 5000, 700, 4000, 100)
    assert assistant.usage == finished.usage
    assert [m["role"] for m in assistant.history] == ["system", "user"]


def test_the_conversation_total_includes_failed_calls() -> None:
    client = ScriptedClient(
        text_reply(usage=Usage(10, 1, 11)),
        LlmRefusalError("拒絕", usage=Usage(40, 2, 42)),
    )
    assistant = ModelingAssistant(Session(), client)
    assistant.run("甲")
    refused = assistant.run("乙")
    assert refused.usage == TokenUsage(1, 40, 2)
    assert assistant.usage == refused.conversation_usage == TokenUsage(2, 50, 3)


def test_cancel_during_the_last_allowed_step_is_reported_as_cancel() -> None:
    session = Session()
    assistant = ModelingAssistant(session, ScriptedClient(tools_reply(call("part_create", {}))), max_steps=1)
    finished = assistant.run(
        "x", lambda e: assistant.cancel() if isinstance(e, ToolFinished) else None
    )
    assert finished.outcome == "cancelled"


def test_a_note_is_sent_exactly_once() -> None:
    client = ScriptedClient(LlmServerError("500"), text_reply(), text_reply())
    assistant = ModelingAssistant(Session(), client)
    for text in ("甲", "乙", "丙"):
        assistant.run(text)
    users = [m["content"] for m in assistant.history if m["role"] == "user"]
    assert ["系統註記" in content for content in users] == [False, True, False]


def test_the_note_does_not_promise_changes_survive_and_forbids_resuming() -> None:
    client = ScriptedClient(tools_reply(call("part_create", {})), LlmServerError("500"), text_reply())
    session = Session()
    assistant = ModelingAssistant(session, client)
    assert assistant.run("甲").changed
    assert session.undo()
    assistant.run("乙")
    note = client.requests[-1]["messages"][-1]["content"].split("\n\n")[0]
    assert "已套用的變更都保留著" not in note
    assert "復原" in note and "model_state" in note
    assert "不要" in note and "繼續" in note and "除非" in note


def test_the_note_says_when_nothing_was_changed() -> None:
    client = ScriptedClient(LlmServerError("500"), text_reply())
    assistant = ModelingAssistant(Session(), client)
    assistant.run("甲")
    assistant.run("乙")
    note = client.requests[-1]["messages"][-1]["content"].split("\n\n")[0]
    assert "沒有變更模型" in note and "不要" in note
