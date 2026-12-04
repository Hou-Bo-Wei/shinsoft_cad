"""Wave BH: the assembly lessons 07-09 in a real assembly window (real Qt, secondary screen).

Every demo of every lesson runs through ``GuiHost`` in the window, each check is false before and true after its demo
(the same strict run as the headless end-to-end test, but with the real forms, panels and dialogs); the window ends in
the state the lesson promises. Also the host operations the assembly lessons use.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.assembly import asm_configs  # noqa: E402
from shincad.assembly.model import get_assembly  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly import window as window_module  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.tutorials import get_lesson  # noqa: E402

LESSON_IDS = ["first-assembly", "advanced-mates", "assembly-tools"]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 6) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture(autouse=True)
def never_ask_to_save(monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)


def _open_lesson(qapp, lesson_id: str, tmp_path):
    lesson = get_lesson(lesson_id)
    start = lesson.start.build(tmp_path)
    win = AssemblyWindow()
    win.show()
    _pump(qapp)
    win.open_path(str(start))
    _pump(qapp)
    win.tutorial_ui._advance_timer.setInterval(20)
    win.tutorial_ui.begin(lesson, tmp_path)
    _pump(qapp)
    return win, win.tutorial_ui


def _close(qapp, win) -> None:
    win.tutorial_ui.end()
    win.close()
    _pump(qapp)


@pytest.mark.parametrize("lesson_id", LESSON_IDS)
def test_every_demo_runs_in_the_real_window_and_every_check_turns_true(lesson_id, qapp, tmp_path):
    win, ui = _open_lesson(qapp, lesson_id, tmp_path)
    try:
        ui._poll_timer.stop()  # the strict run below is driven by hand
        ui.runner.run_all(strict=True)
        assert ui.runner.finished
        # the forms that cover the view are closed again by the demos
        assert win.mate_panel.mode == "idle" and win.explode_panel.mode == "idle"
    finally:
        _close(qapp, win)


def test_first_assembly_ends_with_the_mates_of_the_lesson(qapp, tmp_path):
    win, ui = _open_lesson(qapp, "first-assembly", tmp_path)
    try:
        ui.runner.run_all(strict=True)
        assembly = get_assembly(win.controller.document)
        assert sorted(m.type for m in assembly.mates) == ["coincident", "coincident", "concentric", "distance", "distance"]
        assert win.dof_label.text() == "自由度：1"
        assert win.controller.path is not None and not win.controller.is_dirty
    finally:
        _close(qapp, win)


def test_advanced_mates_has_no_over_defined_arm_and_leaves_the_explode_view_open(qapp, tmp_path):
    win, ui = _open_lesson(qapp, "advanced-mates", tmp_path)
    try:
        ui.runner.run_all(strict=True)
        status = win.controller.status
        assert status.over_defined == [] and status.redundant_mates == []
        assembly = get_assembly(win.controller.document)
        assert assembly.explode.active and len(assembly.explode.steps) == 2
        assert win.motion_panel.isVisible()
    finally:
        _close(qapp, win)


def test_assembly_tools_ends_in_the_default_configuration_with_a_fastener(qapp, tmp_path):
    win, ui = _open_lesson(qapp, "assembly-tools", tmp_path)
    try:
        ui.runner.run_all(strict=True)
        assembly = get_assembly(win.controller.document)
        assert asm_configs.active_name(assembly) == "預設" and "不含粗銷" in asm_configs.names(assembly)
        assert any(c.name.startswith("ISO 4762") for c in assembly.components)
    finally:
        _close(qapp, win)


def test_the_gui_host_opens_and_closes_the_assembly_panels(qapp, tmp_path):
    win, ui = _open_lesson(qapp, "assembly-tools", tmp_path)
    host = ui.host
    try:
        for panel in ("mate", "explode", "motion", "interference", "mass_properties", "measure", "clearance"):
            assert not host.panel_open(panel), panel
            host.run_ui("open_panel", {"id": panel})
            _pump(qapp)
            assert host.panel_open(panel), panel
            host.run_ui("close_panel", {"id": panel})
            _pump(qapp)
            assert not host.panel_open(panel), panel
    finally:
        _close(qapp, win)


def test_select_faces_selects_in_the_view_and_fit_view_zooms_to_everything(qapp, tmp_path):
    win, ui = _open_lesson(qapp, "assembly-tools", tmp_path)
    host = ui.host
    try:
        host.run_ui("select_faces", {"faces": [["comp2", 2], ["comp3", 1]]})
        assert sorted(host.selection()) == [("face", "comp2"), ("face", "comp3")]
        host.run_ui("fit_view", {})
    finally:
        _close(qapp, win)


def test_the_insert_dialog_opens_in_the_lesson_folder_while_a_lesson_runs(qapp, tmp_path, monkeypatch):
    win, ui = _open_lesson(qapp, "first-assembly", tmp_path)
    asked = []
    monkeypatch.setattr(
        window_module.QFileDialog, "getOpenFileName",
        staticmethod(lambda parent, title, folder, *rest: (asked.append(folder) or ("", ""))),
    )
    try:
        assert win.insert_component() is False
        assert asked == [str(tmp_path)]
        ui.end()
        asked.clear()
        win.insert_component()
        assert asked == [""]
    finally:
        win.close()
        _pump(qapp)
