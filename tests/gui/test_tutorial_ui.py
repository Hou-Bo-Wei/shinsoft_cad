"""Wave BF: the in-app tutorial in the real windows.

* every target of every registered lesson exists in the real window of the lesson's kind (parametrised over the catalogue);
* lesson 1 runs in a real part window: the pane shows the step, the highlight ring sits on the target, doing the step (really
  clicking, or 示範這一步) completes it and moves on, progress is saved, the pane fits a 1600 x 852 screen.

Real Qt platform, real VTK window on the secondary screen.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.tutorial_host import GuiHost  # noqa: E402
from shincad.gui.tutorial_targets import resolve, widget_rect  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.tutorials import all_lessons, get_lesson  # noqa: E402
from shincad.tutorials.progress import progress_store  # noqa: E402
from shincad.tutorials.targets import FIXED_UI, parse_target  # noqa: E402
from shincad.tutorials.ui_ops import UI_OPS  # noqa: E402

LESSONS = all_lessons()


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


def _wait(qapp, condition, seconds: float = 3.0) -> bool:
    for _ in range(int(seconds * 50)):
        _pump(qapp, 1)
        if condition():
            return True
        QTest.qWait(20)
    return condition()


@pytest.fixture(autouse=True)
def never_ask_to_save(monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)


def _make(kind: str):
    return {"part": MainWindow, "assembly": AssemblyWindow, "drawing": DrawingWindow}[kind]()


@pytest.fixture(scope="module")
def windows_by_kind(qapp):
    made = {}
    for kind in ("part", "assembly", "drawing"):
        win = _make(kind)
        win.show()
        _pump(qapp, 5)
        made[kind] = win
    yield made
    for win in made.values():
        if hasattr(win, "sketch_editor"):
            win.sketch_editor.shutdown()
        win.close()
    _pump(qapp)


@pytest.fixture
def window(qapp):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    win.tutorial_ui._advance_timer.setInterval(20)
    yield win
    win.tutorial_ui.end()
    win.sketch_editor.shutdown()
    win.close()
    _pump(qapp)


# -- the catalogue against the real windows -----------------------------------------------------------------------------------


@pytest.mark.parametrize("lesson", LESSONS, ids=[lesson.id for lesson in LESSONS])
def test_every_target_of_a_lesson_exists_in_the_real_window(lesson, windows_by_kind):
    win = windows_by_kind[lesson.kind]
    registry = win.productivity.registry
    registry.rescan()
    problems = []
    for step in lesson.steps:
        for text in step.targets:
            target = parse_target(text)
            if target.kind == "action" and registry.action(target.value) is None:
                problems.append(f"{step.id}: {text}: no such action (known: {', '.join(registry.ids())[:200]}...)")
            elif target.kind == "tab" and target.value not in win.command_manager.tab_names():
                problems.append(f"{step.id}: {text}: no such tab ({win.command_manager.tab_names()})")
            elif target.kind == "ui" and resolve(win, target) is None:
                problems.append(f"{step.id}: {text}: the window has no such part")
            elif target.kind == "menu" and target.value.split("/")[0] not in [a.text().replace("&", "") for a in win.menuBar().actions()]:
                problems.append(f"{step.id}: {text}: no such menu")
            elif target.kind == "tree" and lesson.kind == "part":
                kind, argument = target.tree_parts()
                if kind == "material" and not win.feature_tree.findItems("材質", Qt.MatchFlag.MatchStartsWith | Qt.MatchFlag.MatchRecursive):
                    problems.append(f"{step.id}: {text}: no material row")
                if kind == "plane" and win.feature_tree.item_for_key(("plane", argument)) is None:
                    problems.append(f"{step.id}: {text}: no such plane row")
    assert problems == []


def test_the_gui_host_implements_every_ui_operation():
    for name in UI_OPS:
        assert hasattr(GuiHost, f"op_{name}"), name


@pytest.mark.parametrize("kind", ["part", "assembly", "drawing"])
def test_every_window_has_the_tutorial_entry_in_its_help_menu(kind, windows_by_kind):
    win = windows_by_kind[kind]
    help_menus = [a.menu() for a in win.menuBar().actions() if a.text() == "說明"]
    assert len(help_menus) == 1
    assert win.tutorial_ui.browser_action in help_menus[0].actions()
    assert win.tutorial_ui.browser_action.text() == "新手教學…"


# -- the lesson browser ---------------------------------------------------------------------------------------------------------


def test_the_browser_lists_the_lessons_with_their_progress_and_starts_one(window, qapp):
    from shincad.gui.tutorial_browser import TutorialBrowser

    ui = window.tutorial_ui
    opened: list[TutorialBrowser] = []

    def run(dialog):
        opened.append(dialog)
        dialog.show()
        _pump(qapp)
        card = dialog.cards["first-part"]
        assert card.start_button.text() == "開始" and "尚未開始" in card.progress_label.text()
        assert "第 1 課" in card.title_label.text() and "25 分鐘" in card.progress_label.text()
        card.start_button.click()

    ui.run_browser = run
    ui.browser_action.trigger()
    assert opened and ui.active and ui.runner.lesson.id == "first-part"
    assert window.tutorial_ui.dock.isVisible()


def test_the_browser_shows_finished_lessons_with_a_mark(window, qapp):
    from shincad.gui.tutorial_browser import TutorialBrowser

    progress_store().finish("first-part")
    dialog = TutorialBrowser(window)
    dialog.show()
    _pump(qapp)
    card = dialog.cards["first-part"]
    assert "已完成" in card.progress_label.text() and card.start_button.text() == "再做一次"
    dialog.close()


# -- lesson 1 in a real part window ---------------------------------------------------------------------------------------------


def _start(window):
    ui = window.tutorial_ui
    assert ui.start_lesson("first-part") is ui  # a blank window is used as it is
    return ui


def test_starting_in_a_blank_window_docks_the_pane_without_covering_the_graphics_area(window, qapp):
    ui = _start(window)
    _pump(qapp, 6)
    assert ui.pane.step_label.text() == "步驟 1 / 19" and "認識畫面" in ui.pane.browser.toPlainText()
    view_right = window.viewport.mapTo(window, QPoint(window.viewport.width(), 0)).x()
    assert ui.dock.x() >= view_right - 2, "the pane must sit right of the graphics area, not over it"
    assert window.viewport.width() > 500
    assert ui.dock.width() >= 280


def test_the_pane_fits_a_1600_by_852_screen(window, qapp):
    area = QApplication.screens()[-1].availableGeometry()
    window.resize(min(1600, area.width()), min(852, area.height()))
    ui = _start(window)
    _pump(qapp, 6)
    pane = ui.pane
    assert pane.isVisible() and pane.height() <= 852
    for button in (pane.previous_button, pane.next_button, pane.demo_button, pane.quit_button):
        assert button.isVisible() and button.geometry().bottom() <= pane.height()
        assert 0 <= button.mapTo(window, QPoint(0, 0)).x() and button.mapTo(window, QPoint(button.width(), 0)).x() <= window.width()
    assert window.viewport.width() >= 600


def test_the_highlight_sits_on_the_target_of_each_step(window, qapp):
    ui = _start(window)
    runner = ui.runner
    # step 2: the plane row in the tree and the 草圖 button
    ui.next()
    _pump(qapp, 4)
    assert runner.step.id == "sketch_top"
    rings = ui.highlighter.rings
    assert len(rings) == 2
    plane = resolve(window, parse_target("tree:plane.top"))
    button = resolve(window, parse_target("action:sketch"))
    wanted = {tuple(plane.rect().getRect()), tuple(button.rect().getRect())}
    assert {tuple(r.target_rect.getRect()) for r in rings} == wanted
    for ring in rings:
        assert window.rect().contains(ring.target_rect)
        assert ring.geometry().contains(ring.target_rect)  # the ring surrounds the target


def test_a_target_on_a_hidden_tab_highlights_the_tab_first(window, qapp):
    window.command_manager.set_current_tab("草圖")
    _pump(qapp)
    resolved = resolve(window, parse_target("action:extrude_boss"))
    tab = resolve(window, parse_target("tab:特徵"))
    assert resolved.rect() == tab.rect() and resolved.what.startswith("tab ")
    window.command_manager.set_current_tab("特徵")
    _pump(qapp)
    assert resolve(window, parse_target("action:extrude_boss")).what == "command button"


def test_the_property_field_and_the_form_buttons_are_highlighted_while_the_form_is_open(window, qapp):
    ui = _start(window)
    for _ in range(6):
        ui.demo()
        ui.next()
    # now at "sketch_exit"... run the lesson up to the extrude form
    while ui.runner.step.id != "extrude_open":
        ui.demo()
        ui.next()
    ui.demo()
    _pump(qapp, 4)
    assert window.property_panel.feature_type_name == "extrude"
    field = resolve(window, parse_target("field:extrude.depth"))
    ok = resolve(window, parse_target("ui:form_ok"))
    assert field is not None and field.rect() is not None and ok is not None and ok.rect() is not None
    assert field.rect().width() > 20 and window.rect().contains(field.rect())


def test_demos_and_the_automatic_advance_run_the_whole_lesson(window, qapp):
    ui = _start(window)
    runner = ui.runner
    seen = []
    for number in range(len(runner.lesson.steps)):
        assert runner.index == number, f"stuck at {runner.step.id}"
        step = runner.step
        seen.append(step.id)
        if step.targets:
            assert ui.highlighter.rings, f"no highlight for {step.id}"
            for ring in ui.highlighter.rings:
                assert window.rect().contains(ring.target_rect), step.id
        if step.check.is_manual:
            ui.next()
            continue
        ui.demo()
        assert step.id in runner.done, f"the demo did not complete {step.id}: {ui.pane.status.text()}"
        if runner.at_last:
            break
        assert _wait(qapp, lambda n=number: runner.index == n + 1), f"no automatic advance after {step.id}"
    assert ui.finished and "完成" in ui.pane.step_label.text()
    part = window.controller.part
    assert [f.type for f in part.features] == ["sketch", "extrude", "sketch", "extrude", "fillet"]
    assert measure_volume(part.shape).value == pytest.approx(80 * 50 * 20 - 3.14159265 * 100 * 20 - 4 * (1 - 3.14159265 / 4) * 9 * 20, rel=1e-3)
    assert "鋁合金" in part.material["name"] and window.controller.path is not None
    assert progress_store().is_finished("first-part") and set(progress_store().done_steps("first-part")) == set(seen)
    assert not ui.highlighter.rings
    assert window.evaluate._mass_dialog is not None and window.evaluate._mass_dialog.isVisible()
    window.evaluate._mass_dialog.close()


def test_doing_a_step_by_hand_completes_it_and_moves_on(window, qapp):
    """Real tree click and the real 草圖 button, no demo."""
    ui = _start(window)
    runner = ui.runner
    ui.next()  # past the welcome page
    assert runner.step.id == "sketch_top"
    window.feature_tree.setCurrentItem(window.feature_tree.item_for_key(("plane", "top")))
    window.sketch_action.trigger()
    assert window.sketch_editor.active
    assert _wait(qapp, lambda: runner.index == 2), "the step did not complete by itself"
    assert "sketch_top" in runner.done and "sketch_top" in progress_store().done_steps("first-part")


def test_a_step_done_ahead_of_time_is_not_asked_again(window, qapp):
    ui = _start(window)
    runner = ui.runner
    ui.next()
    window.feature_tree.setCurrentItem(window.feature_tree.item_for_key(("plane", "top")))
    window.sketch_action.trigger()
    assert _wait(qapp, lambda: runner.index == 2)
    # the learner draws the rectangle before the page asks for it: when it is shown it completes at once
    window.sketch_editor.tool_actions["center_rectangle"].trigger()
    ui.demo()
    assert _wait(qapp, lambda: runner.index == 3)


def test_previous_does_not_complete_the_old_step_again_and_next_always_works(window, qapp):
    ui = _start(window)
    runner = ui.runner
    ui.next()
    ui.demo()
    assert _wait(qapp, lambda: runner.index == 2)
    ui.previous()
    assert runner.index == 1 and ui.pane.status.text().startswith("<b")  # still marked done
    QTest.qWait(150)
    _pump(qapp, 3)
    assert runner.index == 1, "going back must stay on the step"
    assert ui.pane.previous_button.isEnabled() and ui.pane.demo_button.isEnabled()
    ui.next()
    assert runner.index == 2


def test_esc_does_not_end_the_tutorial_and_the_end_button_does(window, qapp):
    ui = _start(window)
    QTest.keyClick(window, Qt.Key.Key_Escape)
    QTest.keyClick(ui.pane.browser, Qt.Key.Key_Escape)
    _pump(qapp)
    assert ui.active and ui.dock.isVisible()
    ui.pane.quit_button.click()
    _pump(qapp)
    assert not ui.active and ui.dock is None
    assert not [w for w in window.findChildren(object, "tutorialPulseRing") if w.isVisible()]
    assert progress_store().done_steps("first-part") == []


def test_closing_the_dock_ends_the_lesson_and_starting_another_document_ends_it(window, qapp):
    ui = _start(window)
    ui.dock.close()
    _pump(qapp)
    assert not ui.active
    ui = _start(window)
    window.controller.new()
    _pump(qapp)
    assert not ui.active


def test_a_demo_that_cannot_run_explains_why_and_the_lesson_goes_on(window, qapp):
    ui = _start(window)
    ui.runner.goto(7)  # extrude_open without any sketch
    ui._show_step()
    ui.demo()
    assert ui.active and "無法示範" in ui.pane.status.text() and "草圖" in ui.pane.status.text()


def test_a_lesson_of_another_kind_opens_its_own_window(window, qapp, monkeypatch):
    from shincad.tutorials import model as tutorial_model
    from shincad.tutorials.catalog import register_lesson, reload_catalog

    assembly_lesson = tutorial_model.Lesson(
        id="mini-assembly", number=30, category="組合件", title="小組合件", summary="s", minutes=1, kind="assembly", goal="g",
        steps=tuple(tutorial_model.step(f"s{i}", f"步驟{i}", "一。二。") for i in range(8)),
    )
    register_lesson(assembly_lesson)
    try:
        ui = window.tutorial_ui.start_lesson("mini-assembly")
        assert ui is not None and ui.kind == "assembly" and ui is not window.tutorial_ui
        assert ui.active and not window.tutorial_ui.active
        ui.window.tutorial_ui.end()
        ui.window.close()
    finally:
        reload_catalog()
    assert get_lesson("first-part")
