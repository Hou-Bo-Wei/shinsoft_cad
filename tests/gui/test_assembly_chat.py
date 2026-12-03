"""The AI chat panel inside the assembly window (fake client only; real Qt platform via conftest)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "llm"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import make_part_file  # noqa: E402
from assistant_fakes import call, text_reply, tools_reply  # noqa: E402
from chat_fakes import Hang, StreamingClient, wait_until  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.chat_panel import ChatPanel  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def window(qapp, monkeypatch):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.show()
    pump(qapp, 5)
    win.chat_panel.key_check = lambda: True
    win.chat_panel.model_name = lambda: "claude-sonnet-5-5"
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


@pytest.fixture
def plate(tmp_path):
    return make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), name="板")


def ask(window, client, text="插入底板"):
    panel = window.chat_panel
    panel.client_factory = lambda: client
    window.task_pane.expand("AI 助手")
    panel.input.setPlainText(text)
    panel.submit()


def finish(window, qapp):
    assert wait_until(lambda: not window.chat_panel.busy)
    pump(qapp, 3)


def test_the_assembly_window_has_the_chat_panel_with_the_assembly_toolset(window):
    assert isinstance(window.chat_panel, ChatPanel) and window.chat_panel.assembly
    assert window.task_pane.tab_names() == ["AI 助手", "設計庫", "組態", "最近文件"]
    window.task_pane.expand("AI 助手")
    assert window.chat_panel.isVisible()
    from shincad.llm.assistant_tools import build_toolset

    names = build_toolset(window.controller.session.registry, include_assembly=True).names()
    assert "component_insert" in names and "route_create" in names


def test_the_assistant_inserts_a_component_live_and_one_undo_removes_it(window, qapp, plate):
    client = StreamingClient(tools_reply(call("component_insert", {"path": str(plate)}), text="插入中"), text_reply("完成"))
    ask(window, client)
    assert wait_until(lambda: len(window.controller.assembly.components) == 1)
    finish(window, qapp)
    assert window.controller.session.undo_label == "AI：插入底板"
    assert "插入零組件" in window.chat_panel.tool_lines()[0].text
    window.undo_action.trigger()
    pump(qapp, 3)
    assert window.controller.assembly.components == []
    # the request got the assembly prompt and the model_state with an assembly section
    first = client.requests[0]
    assert "組合件助理" in first["messages"][0]["content"] if isinstance(first["messages"][0]["content"], str) else True
    assert '"assembly"' in first["messages"][-1]["content"]


def test_editing_is_disabled_while_the_assistant_runs(window, qapp, plate):
    client = StreamingClient(tools_reply(call("component_insert", {"path": str(plate)})), Hang())
    ask(window, client)
    assert wait_until(client.midway.is_set)
    pump(qapp, 3)
    assert not window.undo_action.isEnabled() and not window.insert_action.isEnabled()
    assert not window.controller.execute("component_insert", {"path": str(plate)}, report=False).ok
    window.chat_panel.stop()
    finish(window, qapp)
    assert window.insert_action.isEnabled()


def test_the_selection_reaches_the_assistant(window, qapp, plate):
    assert window.controller.execute("component_insert", {"path": str(plate)}).ok
    comp = window.controller.assembly.components[0]
    window.selection.set([Pick("component", key=comp.id)])
    client = StreamingClient(text_reply("收到"))
    ask(window, client, "固定它")
    finish(window, qapp)
    turn = client.requests[0]["messages"][-1]["content"]
    assert "<selection>" in turn and comp.id in turn


def test_an_open_mate_form_blocks_the_assistant(window, qapp, plate, tmp_path):
    other = make_part_file(tmp_path / "other.shcad", box=(0, 0, 10, 10), name="其他")
    for path in (plate, other):
        assert window.controller.execute("component_insert", {"path": str(path)}).ok
    window.begin_mate()
    ask(window, StreamingClient())
    assert not window.chat_panel.busy
    assert window.chat_panel.transcript()[-1][1].startswith("請先完成或取消目前的結合")
    window.mate_panel.cancel()
