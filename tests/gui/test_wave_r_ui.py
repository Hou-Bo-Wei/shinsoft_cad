"""Wave R in the drawing window (real Qt platform, fake AI client): the AI panel, edge-picked dimensions, offset sections."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drawing"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "llm"))

from assistant_fakes import call, text_reply, tools_reply  # noqa: E402
from chat_fakes import Hang, StreamingClient, wait_until  # noqa: E402
from drawing_helpers import make_dimensioned_plate  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.drawing.render import view_transform  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.chat_panel import ChatPanel  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402

NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    plate = make_dimensioned_plate(tmp_path / "plate.shcad")
    win = DrawingWindow()
    win.controller.new(str(plate))
    win.show()
    pump(qapp, 5)
    win.chat_panel.key_check = lambda: True
    win.chat_panel.model_name = lambda: "claude-sonnet-5-5"
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def ask(window, client, text="放三視圖"):
    panel = window.chat_panel
    panel.client_factory = lambda: client
    window.task_pane.expand("AI 助手")
    panel.input.setPlainText(text)
    panel.submit()


def finish(window, qapp):
    assert wait_until(lambda: not window.chat_panel.busy)
    pump(qapp, 3)


def click(win, x, y, mods=NONE):
    win.view.mouse_event.emit("press", x, y, mods)
    win.view.mouse_event.emit("release", x, y, mods)


def sheet_point(win, view, x, y):
    to_paper, _scale = view_transform(win.drawing, view, win.geometry(view))
    return to_paper((x, y))


# -- the AI panel -------------------------------------------------------------------------------------------------------


def test_the_drawing_window_has_the_chat_panel_with_the_drawing_toolset(window):
    assert isinstance(window.chat_panel, ChatPanel) and window.chat_panel.drawing and not window.chat_panel.assembly
    assert window.task_pane.tab_names() == ["AI 助手", "最近文件"]
    window.task_pane.expand("AI 助手")
    assert window.chat_panel.isVisible()
    assert window.task_pane_action.text() == "任務窗格"
    from shincad.llm.assistant_tools import build_toolset

    names = build_toolset(window.controller.session.registry, include_drawing=True).names()
    assert {"view_standard_add", "view_section_add", "dimension_add", "dimension_declutter", "dimension_import_model"} <= set(names)
    assert not any(n.startswith(("feature_add", "component_", "mate_")) for n in names)  # no part / assembly tools
    assert "drawing_export_dxf" not in names  # touches files
    part_names = build_toolset(window.controller.session.registry).names()
    assert "view_standard_add" not in part_names and "dimension_add" not in part_names


def test_the_assistant_builds_views_live_and_one_undo_removes_them(window, qapp):
    client = StreamingClient(
        tools_reply(call("view_standard_add", {"scale": 1.0}), text="放三視圖"), tools_reply(call("dimension_import_model", {})), text_reply("完成")
    )
    ask(window, client)
    assert wait_until(lambda: len(window.drawing["views"]) >= 3)
    finish(window, qapp)
    assert window.drawing["dimensions"]  # the second tool call ran in the same request
    assert window.controller.session.undo_label.startswith("AI：")
    first = client.requests[0]
    assert '"drawing"' in first["messages"][-1]["content"] and '"views"' in first["messages"][-1]["content"]
    window.undo_action.trigger()
    pump(qapp, 3)
    assert window.drawing["views"] == [] and window.drawing["dimensions"] == []


def test_editing_is_locked_while_the_assistant_runs(window, qapp):
    client = StreamingClient(tools_reply(call("view_standard_add", {})), Hang())
    ask(window, client)
    assert wait_until(client.midway.is_set)
    pump(qapp, 3)
    assert window.controller.locked and not window.undo_action.isEnabled()
    refused = window.controller.execute("view_standard_add", {}, report=False)
    assert not refused.ok
    window.chat_panel.stop()
    finish(window, qapp)
    assert not window.controller.locked and window.controller.execute("sheet_add", {}).ok


def test_the_selection_reaches_the_assistant(window, qapp):
    assert window.run("view_standard_add", {"scale": 1.0}).ok
    top = next(v for v in window.drawing["views"] if v.get("name") == "上視")
    window.selected = {f"view:{top['id']}"}
    client = StreamingClient(text_reply("好"))
    ask(window, client, "這個視圖")
    finish(window, qapp)
    last = client.requests[0]["messages"][-1]["content"]
    text = last if isinstance(last, str) else str(last)
    assert "<selection>" in text and top["id"] in text and "上視" in text


# -- edge dimensions from the tool and the section tool ---------------------------------------------------------------------


def test_picking_two_parallel_lines_makes_an_edge_distance_dimension(window):
    assert window.run("view_standard_add", {"scale": 1.0}).ok
    top = next(v for v in window.drawing["views"] if v.get("name") == "上視")
    window.set_tool("dimension")
    a = sheet_point(window, top, -10, -30)  # the front edge
    b = sheet_point(window, top, -10, 30)  # the back edge
    click(window, *a)
    click(window, *b)
    click(window, a[0] + 25, (a[1] + b[1]) / 2)
    dim = window.drawing["dimensions"][-1]
    assert dim["type"] == "vertical" and dim["attach"]["mode"] == "distance"
    assert abs(dim["pts"][1][1] - dim["pts"][0][1]) == pytest.approx(60)


def test_a_line_pick_ties_the_length_to_its_edge(window):
    assert window.run("view_standard_add", {"scale": 1.0}).ok
    top = next(v for v in window.drawing["views"] if v.get("name") == "上視")
    window.set_tool("dimension")
    p = sheet_point(window, top, 0, -30)
    click(window, *p)
    click(window, p[0], p[1] - 12)
    dim = window.drawing["dimensions"][-1]
    anchors = dim["attach"]["anchors"]
    assert dim["type"] == "horizontal" and anchors[0]["edge"] == anchors[1]["edge"]


def test_the_section_tool_draws_an_offset_section_with_shift_clicks(window):
    assert window.run("view_standard_add", {"scale": 1.0}).ok
    top = next(v for v in window.drawing["views"] if v.get("name") == "上視")
    window.set_tool("section")
    shift = Qt.KeyboardModifier.ShiftModifier
    p = [sheet_point(window, top, *xy) for xy in ((-50, -10), (0, -10), (0, 10), (50, 10))]
    click(window, *p[0])
    click(window, *p[1])  # first segment: a cut
    click(window, p[2][0], p[2][1], shift)  # the jog (snapped across the cut direction)
    click(window, p[3][0], p[3][1] + 3.0, shift)  # the second cut (the stray 3 mm sideways is projected away)
    assert len(window.tool.points) == 4
    click(window, p[3][0], p[3][1] + 20)  # the placing click on the arrow side
    section = next(v for v in window.drawing["views"] if v["kind"] == "section")
    path = section["section"]["path"]
    assert len(path) == 4 and path[1][1] == pytest.approx(path[0][1]) and path[2][0] == pytest.approx(path[1][0])
    assert window.tool.key == "select" and window.render is not None and not window.render.problems


def test_the_section_tool_refuses_to_end_on_a_jog(window):
    assert window.run("view_standard_add", {"scale": 1.0}).ok
    top = next(v for v in window.drawing["views"] if v.get("name") == "上視")
    window.set_tool("section")
    shift = Qt.KeyboardModifier.ShiftModifier
    a, b, c = (sheet_point(window, top, *xy) for xy in ((-50, -10), (0, -10), (0, 10)))
    click(window, *a)
    click(window, *b)
    click(window, *c, shift)
    before = len(window.drawing["views"])
    click(window, c[0], c[1] + 20)  # ends on the jog
    assert len(window.drawing["views"]) == before and window.tool.key == "section"


def test_the_property_form_of_a_section_view_edits_the_hatch(window):
    assert window.run("view_standard_add", {"scale": 1.0}).ok
    top = next(v for v in window.drawing["views"] if v.get("name") == "上視")
    result = window.run("view_section_add", {"parent_id": top["id"], "p1": [-50, -10], "p2": [50, -10]})
    section = result.data["view_id"]
    window.tree.choose("view", section)
    window.properties.set_selection("view", section)
    spin = window.properties.fields["hatch_angle"]
    spin.setValue(120.0)
    spin.editingFinished.emit()
    assert next(v for v in window.drawing["views"] if v["id"] == section)["hatch"]["angle"] == pytest.approx(120.0)
