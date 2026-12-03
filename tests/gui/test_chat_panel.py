"""The 「AI 助手」 chat panel with fake clients: streaming, tool lines, undo, cancel, errors,
no-key state, threading, locking, selection context, history compaction.

No real API call is made. The panel is tested with a bare ``DocumentController`` (no VTK);
the window integration lives in ``test_chat_window.py``.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "llm"))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from assistant_fakes import call, text_reply, tools_reply  # noqa: E402
from chat_fakes import Hang, StreamingClient, wait_until  # noqa: E402
from shincad.gui import chat_panel as chat_panel_module  # noqa: E402
from shincad.gui.chat_panel import ChatPanel  # noqa: E402
from shincad.gui.document_controller import DocumentController  # noqa: E402
from shincad.gui.selection import Pick, SelectionModel  # noqa: E402
from shincad.llm.errors import LlmAuthError, LlmServerError  # noqa: E402

FAKE_KEY = "sk-ant-api03-FAKE-chat-test-key-0000000000000000zzzz"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def env(qapp):
    controller = DocumentController()
    selection = SelectionModel()
    panel = ChatPanel(controller, selection)
    panel.key_check = lambda: True
    panel.model_name = lambda: "claude-sonnet-5-5"
    panel.resize(380, 600)
    panel.refresh_state()
    yield controller, selection, panel
    panel.shutdown()
    panel.deleteLater()
    qapp.processEvents()


def box(controller, dx=10, dy=20, dz=5):
    return call("feature_add__box", {"part_id": controller.part_id, "params": {"dx": dx, "dy": dy, "dz": dz}})


def send(panel, client, text="畫一個方塊"):
    panel.client_factory = lambda: client
    panel.input.setPlainText(text)
    panel.submit()


def finish(panel):
    assert wait_until(lambda: not panel.busy), "request did not finish"
    QApplication.processEvents()


def kinds(panel):
    return [kind for kind, _ in panel.transcript()]


# -- streaming ---------------------------------------------------------------------------------------


def test_reply_streams_into_one_assistant_bubble(env):
    controller, _, panel = env
    text = "## 完成\n已建立 **方塊**，尺寸 `10×20×5`。\n- 體積 1000\n- 單位 mm"
    client = StreamingClient(text_reply(text))
    send(panel, client)
    assert panel.busy and panel.input.toPlainText() == ""
    finish(panel)
    assert kinds(panel)[0] == "user" and kinds(panel).count("assistant") == 1
    bubble = next(w for k, w, _ in panel._entries if k == "assistant")
    assert bubble.text == text
    html = bubble.view.toHtml()
    assert "font-weight" in html and "<li" in html  # bold heading/word and a list were rendered


def test_partial_text_is_visible_while_the_request_runs(env):
    _, _, panel = env
    client = StreamingClient(Hang("我先說一半"))
    send(panel, client)
    assert wait_until(client.midway.is_set)
    assert wait_until(lambda: "我先說一半" in dict(panel.transcript()).get("assistant", ""))
    assert panel.busy and panel.stop_button.isEnabled() and not panel.send_button.isEnabled()
    assert panel.status_label.text()
    panel.stop()
    finish(panel)
    assert not panel.stop_button.isEnabled() and panel.send_button.isEnabled()


# -- tool lines, undo ---------------------------------------------------------------------------------


def test_tool_lines_in_chinese_and_one_undo_step(env):
    controller, _, panel = env
    steps_before = len(controller.session.history())
    client = StreamingClient(
        tools_reply(box(controller), box(controller, 5, 5, 5), text="先建兩個方塊"),
        tools_reply(call("feature_add__box", {"part_id": controller.part_id, "params": {"dx": -1}})),
        text_reply("做好了"),
    )
    send(panel, client, "建兩個方塊")
    finish(panel)
    lines = panel.tool_lines()
    assert len(lines) == 3
    assert lines[0].ok and lines[0].text.startswith("✓ 新增特徵 ")
    assert lines[0].text != lines[1].text  # each feature has its own name
    assert lines[2].ok is False and lines[2].text.startswith("✗ 新增特徵") and "失敗：" in lines[2].text
    # details are collapsed until asked for
    assert lines[0].detail.isHidden() and lines[0].details
    lines[0].toggle.setChecked(True)
    assert not lines[0].detail.isHidden()
    assert kinds(panel).index("tool") > kinds(panel).index("assistant")  # text first, then its tools
    # the two boxes are live in the document and form ONE undo step labelled with the request
    assert len(controller.part.features) == 2
    assert controller.session.undo_label == "AI：建兩個方塊"
    assert len(controller.session.history()) == steps_before + 1
    assert controller.undo()
    assert controller.part.features == []
    assert "Ctrl+Z" in dict(panel.transcript())["usage"]


def test_tool_line_names_the_model_state_tool(env):
    controller, _, panel = env
    client = StreamingClient(tools_reply(call("model_state", {})), text_reply("看過了"))
    send(panel, client)
    finish(panel)
    assert panel.tool_lines()[0].text == "✓ 讀取模型狀態"


# -- cancel -------------------------------------------------------------------------------------------


def test_stop_mid_request_keeps_applied_changes_as_one_step(env):
    controller, _, panel = env
    client = StreamingClient(tools_reply(box(controller)), Hang("接著……"))
    send(panel, client, "先建方塊再說明")
    assert wait_until(client.midway.is_set)
    panel.stop()
    finish(panel)
    assert ("info", "已停止。") in panel.transcript()
    assert len(controller.part.features) == 1
    assert not controller.locked and controller.session.undo_label == "AI：先建方塊再說明"
    assert controller.undo() and controller.part.features == []
    # a stopped conversation can go on
    client.steps.append(text_reply("好"))
    panel.input.setPlainText("繼續")
    panel.submit()
    finish(panel)
    assert [t for k, t in panel.transcript() if k == "assistant"][-1].endswith("好")


# -- errors -------------------------------------------------------------------------------------------


def test_api_error_is_a_red_message_with_retry(env):
    controller, _, panel = env
    client = StreamingClient(LlmServerError("伺服器暫時無法使用（HTTP 529）"), text_reply("這次好了"))
    send(panel, client, "建方塊")
    finish(panel)
    notice = next(w for k, w, _ in panel._entries if k == "error")
    assert "伺服器暫時無法使用" in notice.text and notice.button is not None
    assert "background:#fde2e2" in notice.styleSheet()
    assert kinds(panel).count("user") == 1
    notice.button.click()
    finish(panel)
    assert kinds(panel).count("user") == 1  # the retry does not repeat the user bubble
    assert dict(panel.transcript())["assistant"] == "這次好了"
    assert not notice.button.isEnabled()


def test_the_key_never_appears_in_the_conversation(env):
    controller, _, panel = env
    client = StreamingClient(LlmAuthError(f"認證失敗 {FAKE_KEY}"))
    send(panel, client)
    finish(panel)
    shown = " ".join(text for _, text in panel.transcript())
    assert FAKE_KEY not in shown and "認證失敗" in shown


def test_client_creation_failure_is_reported(env):
    _, _, panel = env

    def broken():
        raise LlmAuthError("沒有金鑰")

    panel.client_factory = broken
    panel.input.setPlainText("建方塊")
    panel.submit()
    assert not panel.busy
    assert panel.transcript()[-1][0] == "error" and "沒有金鑰" in panel.transcript()[-1][1]
    assert panel.input.toPlainText() == "建方塊"  # not lost


# -- no key -------------------------------------------------------------------------------------------


def test_without_a_key_the_panel_asks_for_one(env):
    _, _, panel = env
    panel.key_check = lambda: False
    panel.refresh_state()
    assert panel.pages.currentWidget() is panel.no_key_page
    asked = []
    panel.settings_requested.connect(lambda: asked.append(True))
    panel.settings_button.click()
    assert asked == [True]
    panel.input.setPlainText("建方塊")
    panel.submit()
    assert not panel.busy and panel.transcript() == []
    panel.key_check = lambda: True
    panel.settings_changed()
    assert panel.pages.currentWidget() is panel.scroll
    assert panel.model_label.text() == "模型：claude-sonnet-5-5"


# -- threading and locking ---------------------------------------------------------------------------------


def test_model_calls_run_off_the_gui_thread_and_commands_on_it(env):
    controller, _, panel = env
    seen: list[threading.Thread] = []
    controller.document.add_listener(lambda _doc: seen.append(threading.current_thread()))
    client = StreamingClient(tools_reply(box(controller)), text_reply("好"))
    send(panel, client)
    finish(panel)
    main = threading.main_thread()
    assert client.threads and all(t is not main for t in client.threads)
    assert seen and all(t is main for t in seen)


def test_document_is_locked_while_the_assistant_works(env):
    controller, _, panel = env
    client = StreamingClient(tools_reply(box(controller)), Hang())
    send(panel, client)
    assert wait_until(client.midway.is_set)
    assert controller.locked
    errors: list[str] = []
    controller.error.connect(errors.append)
    assert not controller.execute("part_create", {"name": "X"}).ok
    assert not controller.undo() and not controller.redo()
    with pytest.raises(RuntimeError):
        controller.new()
    assert errors and "AI 助手" in errors[0]
    panel.stop()
    finish(panel)
    assert not controller.locked and controller.undo()


def test_sketch_or_form_blocks_sending(env):
    _, _, panel = env
    panel.can_start = lambda: "請先結束草圖，再請 AI 助手建模。"
    client = StreamingClient()
    send(panel, client, "建方塊")
    assert not panel.busy and panel.transcript()[-1] == ("warning", "請先結束草圖，再請 AI 助手建模。")
    assert panel.input.toPlainText() == "建方塊"


def test_closing_during_a_request_ends_it_cleanly(env):
    controller, _, panel = env
    client = StreamingClient(tools_reply(box(controller)), Hang())
    send(panel, client)
    assert wait_until(client.midway.is_set)
    panel.shutdown()
    assert not panel.busy and not controller.locked
    assert not any(t.is_alive() for t in panel.runner._threads)
    assert not controller.session.in_group  # the request's undo group was closed
    assert controller.session.undo_label == "AI：畫一個方塊"


def test_executor_refuses_and_never_runs_a_job_after_close(qapp):
    from shincad.gui.chat_runner import ExecutorClosed, GuiExecutor

    executor = GuiExecutor()
    ran: list[int] = []
    outcome: list[BaseException] = []

    def worker():
        try:
            executor(lambda: ran.append(1))
        except BaseException as exc:  # noqa: BLE001
            outcome.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    # The GUI thread is not processing events, so the job is still pending when the executor closes.
    thread.join(0.2)
    assert thread.is_alive()
    executor.close()
    thread.join(5)
    assert not thread.is_alive()
    qapp.processEvents()  # the queued job is delivered now and must not run
    assert ran == [] and len(outcome) == 1 and isinstance(outcome[0], ExecutorClosed)
    with pytest.raises(ExecutorClosed):
        executor(lambda: None)


def test_a_job_that_is_already_running_finishes_before_close_takes_effect(qapp):
    from shincad.gui.chat_runner import GuiExecutor

    executor = GuiExecutor()
    outcome: list[object] = []
    started = threading.Event()

    def job():
        started.set()
        executor.close()  # close while the job runs on the GUI thread
        return 42

    thread = threading.Thread(target=lambda: outcome.append(executor(job)))
    thread.start()
    assert wait_until(started.is_set)
    thread.join(5)
    assert outcome == [42]


# -- selection, usage, conversation ---------------------------------------------------------------------------


def test_the_selection_is_sent_with_the_request(env):
    controller, selection, panel = env
    assert controller.execute(
        "feature_add", {"part_id": controller.part_id, "type": "box", "params": {"dx": 100, "dy": 60, "dz": 20}}
    ).ok
    feature = controller.part.features[0]
    selection.set([Pick("face", 0), Pick("feature", key=feature.id)])
    assert "2" in panel.selection_label.text()
    client = StreamingClient(text_reply("收到"), text_reply("好"))
    send(panel, client, "把這個面倒角")
    finish(panel)
    turn = client.requests[0]["messages"][-1]["content"]
    assert "<selection>" in turn and '"reference"' in turn and feature.id in turn and "平面" in turn
    selection.clear()
    panel.input.setPlainText("再說一次")
    panel.submit()
    finish(panel)
    assert "<selection>" not in client.requests[1]["messages"][-1]["content"]


def test_token_usage_is_shown_per_turn_and_for_the_conversation(env):
    controller, _, panel = env
    client = StreamingClient(tools_reply(box(controller)), text_reply("好"), text_reply("再來"))
    send(panel, client)
    finish(panel)
    per_turn = dict(panel.transcript())["usage"]
    assert "輸入 150" in per_turn and "輸出 15" in per_turn and "快取讀取 60" in per_turn
    assert "對話累計" in panel.usage_label.text() and "2 次模型呼叫" in panel.usage_label.text()
    panel.input.setPlainText("再問")
    panel.submit()
    finish(panel)
    assert "3 次模型呼叫" in panel.usage_label.text()


def test_new_conversation_starts_over(env):
    controller, _, panel = env
    client = StreamingClient(text_reply("一"), text_reply("二"))
    send(panel, client, "第一個")
    finish(panel)
    panel.new_conversation()
    assert panel.transcript() == [] and panel.usage_label.text() == ""
    panel.input.setPlainText("第二個")
    panel.submit()
    finish(panel)
    roles = [m["role"] for m in client.requests[1]["messages"]]
    assert roles == ["system", "user"]  # nothing of the first conversation was sent again


def test_a_new_document_restarts_the_conversation(env):
    controller, _, panel = env
    client = StreamingClient(text_reply("一"), text_reply("二"))
    send(panel, client)
    finish(panel)
    controller.new()
    assert panel.transcript()[-1][0] == "info" and "切換文件" in panel.transcript()[-1][1]
    panel.input.setPlainText("在新文件")
    panel.submit()
    finish(panel)
    assert [m["role"] for m in client.requests[1]["messages"]] == ["system", "user"]


def test_long_conversations_are_compacted_before_the_next_request(env, monkeypatch):
    controller, _, panel = env
    monkeypatch.setattr(chat_panel_module, "COMPACT_CHARS", 500)
    client = StreamingClient(
        tools_reply(box(controller)), text_reply("好"), text_reply("二"), text_reply("三"), text_reply("最後")
    )
    send(panel, client, "第一")
    finish(panel)
    for text in ("第二", "第三", "第四"):
        panel.input.setPlainText(text)
        panel.submit()
        finish(panel)
    notices = [t for k, t in panel.transcript() if k == "info"]
    assert any("已省略較舊的" in t for t in notices)
    last = client.requests[-1]["messages"]
    assert "舊狀態已省略" in last[1]["content"]  # the first turn's model_state is gone
    assert "<model_state>\n{" in last[-1]["content"]  # the newest turn keeps its own


# -- input box ------------------------------------------------------------------------------------------------


def test_enter_sends_and_shift_enter_makes_a_newline(env):
    _, _, panel = env
    client = StreamingClient(text_reply("好"))
    panel.client_factory = lambda: client
    panel.input.insertPlainText("第一行")  # QTest.keyClicks aborts the process on non-ASCII text
    QTest.keyClick(panel.input, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    panel.input.insertPlainText("第二行")
    assert panel.input.toPlainText() == "第一行\n第二行" and not panel.busy
    QTest.keyClick(panel.input, Qt.Key.Key_Return)
    assert panel.busy
    finish(panel)
    assert dict(panel.transcript())["user"] == "第一行\n第二行"


# -- lazy tool set (Wave AO) ----------------------------------------------------------------------------


def test_the_panel_offers_core_tools_and_enables_a_category_through_more_tools(env):
    controller, _, panel = env
    client = StreamingClient(
        tools_reply(call("more_tools", {"category": "sheet_metal"})),
        tools_reply(call("model_state", {})),
        text_reply("好了"),
    )
    send(panel, client)
    finish(panel)
    assert panel._assistant.toolset.lazy
    sent = [{t["function"]["name"] for t in request["tools"]} for request in client.requests]
    assert "feature_add__box" in sent[0] and "more_tools" in sent[0] and "feature_add__base_flange" not in sent[0]
    assert "feature_add__base_flange" in sent[1] and "flat_pattern_info" in sent[1]
    assert not any(name.startswith("route_") for name in sent[1])
