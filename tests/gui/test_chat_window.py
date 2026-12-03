"""The chat panel inside the real main window (real Qt platform, secondary monitor via conftest).

Fake clients only; no API call, no real key or config is read (see conftest).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "llm"))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from assistant_fakes import call, text_reply, tools_reply  # noqa: E402
from chat_fakes import Hang, StreamingClient, wait_until  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.chat_panel import ChatPanel  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from test_sketch_editor import _pump, _start  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, monkeypatch, tmp_path):
    win = MainWindow(QSettings(str(tmp_path / "shincad.ini"), QSettings.Format.IniFormat))
    win.resize(1280, 800)
    win.show()
    _pump(qapp, 6)
    win.chat_panel.key_check = lambda: True
    win.chat_panel.model_name = lambda: "claude-sonnet-5-5"
    win.sketch_editor.confirm_discard = lambda: True
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    yield win
    win.sketch_editor.shutdown()
    win.close()
    _pump(qapp)


def box(window, dx=100, dy=60, dz=20):
    params = {"part_id": window.controller.part_id, "params": {"dx": dx, "dy": dy, "dz": dz}}
    return call("feature_add__box", params)


def ask(window, client, text="畫一個板子"):
    panel = window.chat_panel
    panel.client_factory = lambda: client
    window.task_pane.expand("AI 助手")
    panel.input.setPlainText(text)
    panel.submit()


def finish(window):
    assert wait_until(lambda: not window.chat_panel.busy)
    _pump(QApplication.instance(), 3)


def test_the_task_pane_holds_the_chat_panel(window):
    assert isinstance(window.chat_panel, ChatPanel)
    assert window.task_pane.tab_names() == ["AI 助手", "最近文件"]
    window.task_pane.expand("AI 助手")
    assert window.chat_panel.isVisible() and window.chat_panel.model_label.text() == "模型：claude-sonnet-5-5"
    assert window.chat_panel.transcript() == []


def test_request_builds_the_part_live_and_one_undo_removes_it(window, qapp):
    controller = window.controller
    client = StreamingClient(tools_reply(box(window), text="開始建立"), text_reply("完成，板子 100×60×20 mm"))
    ask(window, client)
    assert wait_until(lambda: controller.part.shape is not None)  # the part appears while the request runs
    finish(window)
    assert controller.session.undo_label == "AI：畫一個板子"
    assert window.undo_action.isEnabled() and "AI：畫一個板子" in window.undo_action.text()
    assert window.chat_panel.tool_lines()[0].text.startswith("✓ 新增特徵 ")
    window.undo_action.trigger()
    _pump(qapp, 3)
    assert controller.part.features == [] and controller.part.shape is None


def test_editing_is_disabled_while_the_assistant_runs(window, qapp):
    client = StreamingClient(tools_reply(box(window)), Hang())
    ask(window, client)
    assert wait_until(client.midway.is_set)
    _pump(qapp, 3)
    assert not window.undo_action.isEnabled() and not window.redo_action.isEnabled()
    assert not window.new_action.isEnabled() and not window.open_action.isEnabled()
    assert not window.sketch_action.isEnabled() and not window.feature_tree.isEnabled()
    window.chat_panel.stop()
    finish(window)
    assert window.undo_action.isEnabled() and window.new_action.isEnabled() and window.feature_tree.isEnabled()
    assert window.sketch_action.isEnabled() or window.controller.part is None


def test_an_open_sketch_blocks_the_assistant(window, qapp):
    _start(window, "top")
    client = StreamingClient()
    ask(window, client)
    assert not window.chat_panel.busy
    assert window.chat_panel.transcript()[-1] == ("warning", "請先結束草圖，再請 AI 助手建模。")


def test_the_3d_selection_reaches_the_assistant(window, qapp):
    controller = window.controller
    assert controller.execute(
        "feature_add", {"part_id": controller.part_id, "type": "box", "params": {"dx": 100, "dy": 60, "dz": 20}}
    ).ok
    _pump(qapp, 4)
    window.selection.set([Pick("face", 0)])
    client = StreamingClient(text_reply("收到"))
    ask(window, client, "在這個面上做一個孔")
    finish(window)
    turn = client.requests[0]["messages"][-1]["content"]
    assert "<selection>" in turn and '"kind":"face"' in turn and '"selector"' in turn


def test_missing_key_shows_the_prompt_and_opens_the_settings(window, qapp, monkeypatch):
    from shincad.gui import ai_settings_dialog
    from PySide6.QtWidgets import QDialog

    opened: list[bool] = []

    def fake_exec(self) -> int:  # type: ignore[no-untyped-def]
        opened.append(True)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(ai_settings_dialog.AiSettingsDialog, "exec", fake_exec)
    window.chat_panel.key_check = lambda: False
    window.task_pane.expand("AI 助手")
    window.chat_panel.refresh_state()
    assert window.chat_panel.pages.currentWidget() is window.chat_panel.no_key_page
    window.chat_panel.settings_button.click()
    assert opened == [True]
    window.chat_panel.key_check = lambda: True
    window.chat_panel.settings_changed()
    assert window.chat_panel.pages.currentWidget() is window.chat_panel.scroll


def test_closing_the_window_during_a_request_does_not_crash(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win = MainWindow(QSettings(str(tmp_path / "close.ini"), QSettings.Format.IniFormat))
    win.show()
    _pump(qapp, 4)
    win.chat_panel.key_check = lambda: True
    client = StreamingClient(tools_reply(box(win)), Hang())
    ask(win, client)
    assert wait_until(client.midway.is_set)
    win.close()
    _pump(qapp, 4)
    assert not win.isVisible()
    assert not win.chat_panel.busy and not win.controller.locked
    assert not any(t.is_alive() for t in win.chat_panel.runner._threads)
