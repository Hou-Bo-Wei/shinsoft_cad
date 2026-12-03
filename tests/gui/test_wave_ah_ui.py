"""Wave AH in the real app: 選項 dialog, document units in the panels, shortcuts / S bar / gestures, recent files, recovery, 打包."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.core import doc_props, productivity_commands  # noqa: E402,F401
from shincad.core.options import app_options  # noqa: E402
from shincad.core.recent import recent_files  # noqa: E402
from shincad.core.thumbnail import read_thumbnail  # noqa: E402
from shincad.core.autosave import recovery_store  # noqa: E402
from shincad.gui import customize_dialog, file_ui, productivity  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.customize_dialog import CustomizeDialog  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.options_dialog import OptionsDialog  # noqa: E402
from shincad.gui.sketch import dimensioning  # noqa: E402
from shincad.gui.sketch.inline_edit import InlineValueBox  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 6) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def window(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


@pytest.fixture
def block(window, qapp):
    sketch_id = add_sketch(window.controller)
    feature_id = add_extrude(window.controller, sketch_id, 10)
    _pump(qapp)
    window.feature_id = feature_id
    return window


def _set_units(window, **units):
    result = window.controller.execute("document_properties_set", {"units": units})
    assert result.ok, result.message
    window.productivity._after_document_properties()


# -- 選項 dialog -------------------------------------------------------------------------------------------------------


def test_options_dialog_has_both_groups_and_applies_through_commands(block, qapp):
    host = block.productivity
    dialog = OptionsDialog(host.store.options, doc_props.get_properties(block.controller.document), block)
    assert {"colors", "view", "sketch", "files", "ai", "units", "standard", "grid"} <= set(dialog.pages)
    for key in dialog.pages:
        dialog.show_page(key)
        assert dialog.current_page() == key
    dialog.animation_ms.setValue(180)
    dialog.show_page("units")
    index = dialog.system_combo.findData("IPS")
    dialog.system_combo.setCurrentIndex(index)
    dialog._system_chosen(index)
    assert dialog.length_combo.currentData() == "in"
    assert dialog.document_changes()["units"]["system"] == "IPS"
    host.apply_dialog(dialog)
    assert app_options().options.view_animation_ms == 180
    assert doc_props.units_of(block.controller.document).system == "IPS"
    assert host.units_label.text() == "IPS"
    dialog.deleteLater()


def test_open_options_runs_the_dialog_and_saves_the_choice(block, monkeypatch):
    host = block.productivity

    def fake_run(dialog):
        dialog.gradient_check.setChecked(False)
        dialog.show_page("standard")
        dialog.standard_combo.setCurrentIndex(dialog.standard_combo.findData("ANSI"))
        dialog._standard_chosen(dialog.standard_combo.currentIndex())
        return True

    monkeypatch.setattr(productivity, "run_dialog", fake_run)
    assert host.open_options()
    assert app_options().options.background_gradient is False
    assert doc_props.get_properties(block.controller.document).standard.name == "ANSI"
    assert block.controller.is_dirty  # the document properties are saved with the file


def test_options_action_exists_in_the_tools_menu(window):
    assert window.options_action in window.tools_menu.actions()


# -- units in the panels ------------------------------------------------------------------------------------------------


def test_property_panel_takes_and_shows_inches(block, qapp):
    _set_units(block, system="IPS")
    panel = block.property_panel
    panel.edit_feature(block.feature_id)
    assert float(panel.field_widget("depth").text()) == pytest.approx(10 / 25.4)
    panel.set_field("depth", "1in")
    assert panel.apply()
    assert block.controller.part.find(block.feature_id).params["depth"] == pytest.approx(25.4)
    panel.edit_feature(block.feature_id)
    assert panel.field_widget("depth").text() == "1"
    panel.set_field("depth", "2")  # a bare number is in the document unit
    assert panel.apply()
    assert block.controller.part.find(block.feature_id).params["depth"] == pytest.approx(50.8)


def test_property_panel_keeps_untouched_values_exact(block, qapp):
    _set_units(block, system="IPS")
    panel = block.property_panel
    panel.edit_feature(block.feature_id)
    before = block.controller.document.to_dict()
    panel.apply()
    assert block.controller.part.find(block.feature_id).params["depth"] == 10  # not rounded through 0.3937 in
    assert block.controller.document.to_dict() == before


def test_mass_properties_are_reported_in_document_units(block):
    block.evaluate.show_result = lambda title, text: None  # the real one is a modal dialog
    _set_units(block, system="IPS")
    assert block.evaluate.mass_properties()
    text = block.evaluate.last_text
    assert "lb" in text and "in" in text
    _set_units(block, system="MMGS")
    assert block.evaluate.mass_properties()
    assert " g" in block.evaluate.last_text or "公克" in block.evaluate.last_text


def test_inline_dimension_box_uses_document_units(qapp):
    spec = dimensioning.DimensionSpec("distance", ("a", "b"), 25.4)
    box = InlineValueBox(spec, True, lambda text: float(text), None, units=doc_props.DocumentProperties().units.preset("IPS"))
    assert box.edit.text() == "1"
    assert box.unit_label.text() == "in"
    box.edit.setText("2")
    box.apply()
    assert box.value == pytest.approx(50.8)
    angle = InlineValueBox(dimensioning.DimensionSpec("angle", ("a", "b"), 90.0), True, lambda text: float(text), None,
                           units=doc_props.DocumentProperties().units.preset("IPS"))
    assert angle.edit.text() == "90"
    box.deleteLater()
    angle.deleteLater()


def test_sketch_editor_follows_the_document_units(block, qapp):
    _set_units(block, system="IPS", length_decimals=3)
    assert block.sketch_editor._units().system == "IPS"
    assert block.sketch_editor.begin_new("front")
    _pump(qapp)
    assert block.sketch_editor.ws.units.system == "IPS"
    block.sketch_editor.cancel()


def test_status_bar_units_label_opens_the_quick_menu(block, qapp):
    host = block.productivity
    assert host.units_label.text() == "MMGS"
    menu = host.show_units_menu(host.units_label.mapToGlobal(QPoint(0, 0)))
    names = [a.text() for a in menu.actions() if a.text()]
    assert any(n.startswith("IPS") for n in names) and any("更多單位設定" in n for n in names)
    next(a for a in menu.actions() if a.text().startswith("CGS")).trigger()
    assert host.units_label.text() == "CGS"
    assert doc_props.units_of(block.controller.document).system == "CGS"
    menu.close()


# -- shortcuts, S bar, gestures ---------------------------------------------------------------------------------------


def test_shortcut_assignment_conflict_and_apply(window, qapp, monkeypatch):
    host = window.productivity
    host.registry.rescan()
    assert host.registry.action("extrude_boss") is not None
    dialog = CustomizeDialog(host.registry, host.store.options, ["sketch", "part"], window)
    dialog.select_command("extrude_boss")
    assert dialog.assign_current("Ctrl+Shift+E")
    assert dialog.shortcut_entries() == {"extrude_boss": ["Ctrl+Shift+E"]}
    # a key somebody owns asks first; "no" changes nothing
    owner = next(i for i, keys in host.registry.defaults.items() if keys and i != "extrude_boss")
    taken = host.registry.defaults[owner][0]
    asked = []
    dialog.confirm_take_over = lambda sequence, owners: asked.append((sequence, owners)) or False
    assert dialog.assign_current(taken) is False and asked and asked[0][1] == [owner]
    assert dialog.shortcut_entries() == {"extrude_boss": ["Ctrl+Shift+E"]}
    dialog.confirm_take_over = lambda sequence, owners: True
    assert dialog.assign_current(taken)
    assert taken not in dialog.table.sequences(owner) and dialog.table.owners(taken) == ["extrude_boss"]
    dialog.deleteLater()
    host.store.apply({"shortcuts": {"extrude_boss": ["Ctrl+Shift+E"]}})
    assert [s.toString() for s in host.registry.action("extrude_boss").shortcuts()] == ["Ctrl+Shift+E"]
    host.store.apply({"shortcuts": {}})
    default = host.registry.defaults["extrude_boss"]
    assert [s.toString() for s in host.registry.action("extrude_boss").shortcuts()] == default


def test_open_customize_saves_the_tables(window, monkeypatch):
    host = window.productivity

    def fake_run(dialog):
        dialog.select_command("fillet")
        dialog.assign_current("Ctrl+Alt+F")
        dialog.s_add_selected("shell")
        return True

    monkeypatch.setattr(productivity, "run_dialog", fake_run)
    assert host.open_customize()
    assert app_options().options.shortcuts["fillet"] == ["Ctrl+Alt+F"]
    assert "shell" in app_options().options.s_toolbar_for("part")


def test_s_key_toolbar_lists_the_context_commands_and_runs_one(window, qapp):
    host = window.productivity
    assert host.context() == "part"
    assert host.show_s_toolbar(window.mapToGlobal(QPoint(200, 200)))
    _pump(qapp, 3)
    bar = host.s_toolbar
    assert bar.isVisible() and "extrude_boss" in bar.buttons
    assert "零件" in bar.title.text() or "part" in bar.title.text().lower()
    chosen = []
    bar.chosen.connect(chosen.append)
    bar.buttons["view_actions.fit"].click()
    assert chosen == ["view_actions.fit"] and not bar.isVisible()


def test_s_key_is_bound_to_the_toolbar_action(window):
    sequences = [s.toString() for s in window.productivity.s_toolbar_action.shortcuts()]
    assert sequences == ["S"]


def test_mouse_gesture_wheel_picks_a_direction_and_runs_the_command(window, qapp):
    host = window.productivity
    host.store.apply({"gestures": {"part": {"mode": 4, "bindings": {"up": "view_actions.fit", "down": "", "left": "", "right": ""}}}})
    gestures = host.gestures
    ran = []
    action = host.registry.action("view_actions.fit")
    action.triggered.connect(lambda *_: ran.append(1))
    gestures.on_drag(2, -40, False)
    assert gestures.active and gestures.wheel.isVisible()
    gestures.on_drag(2, -60, True)
    assert gestures.last_direction == "up" and ran and not gestures.wheel.isVisible()
    gestures.on_drag(1, 2, True)  # too short: nothing starts
    assert not gestures.active


# -- files: recent, thumbnails, autosave, recovery, pack and go -------------------------------------------------


def test_saving_attaches_a_thumbnail_and_lists_the_file_as_recent(block, qapp, tmp_path):
    path = tmp_path / "bracket.shcad"
    block.controller.save(path)
    _pump(qapp)
    png = read_thumbnail(path)
    assert png and png.startswith(b"\x89PNG")
    assert recent_files().existing()[0].path == str(path.resolve()) or recent_files().existing()[0].path == str(path)
    block.productivity.refresh_recent_menu()
    assert block.productivity.recent_pane.list.count() == 1
    assert not block.productivity.recent_pane.list.item(0).icon().isNull()
    texts = [a.text() for a in block.productivity.recent_menu.actions()]
    assert any("bracket" in t for t in texts)
    block.controller.open(path)  # still opens after the thumbnail was added to the archive
    assert block.controller.part.shape is not None


def test_recent_pane_opens_a_file_and_forgets_a_missing_one(block, qapp, tmp_path):
    host = block.productivity
    opened = []
    host._open_path = lambda path: opened.append(path) or True
    path = tmp_path / "a.shcad"
    block.controller.save(path)
    assert host.open_recent(str(path)) and opened == [str(path)]
    gone = tmp_path / "gone.shcad"
    recent_files().add(gone)
    assert host.open_recent(str(gone)) is False
    assert all(e.path != str(gone) for e in recent_files().entries)


def test_autosave_writes_a_recovery_copy_and_a_save_removes_it(block, qapp, tmp_path):
    host = block.productivity
    assert host.autosave_now()  # the new document has unsaved features
    assert host.last_autosave is not None and host.last_autosave.is_file()
    block.controller.save(tmp_path / "x.shcad")
    assert host.last_autosave is None and not recovery_store().entries()


def test_a_crashed_session_shows_the_recovery_pane(qapp, tmp_path, monkeypatch):
    store = recovery_store()

    def writer(path):
        from shincad.core.fileio import save_document
        from shincad.core.document import Document

        save_document(Document(), path)

    from shincad.core.autosave import RecoveryStore

    RecoveryStore(pid=99999999).write("old", "part", "壞掉的零件", None, writer)
    monkeypatch.setattr("shincad.core.autosave.pid_alive", lambda pid: False)
    assert [e.id for e in store.recoverable()] == ["old"]
    win = MainWindow()
    win.show()
    _pump(qapp, 8)
    try:
        host = win.productivity
        assert host.recovery_pane is not None and host.recovery_pane.entry_ids() == ["old"]
        assert "文件復原" in win.task_pane.tab_names()
        host.discard_recovery("old")
        assert host.recovery_pane.entry_ids() == []
    finally:
        win.sketch_editor.shutdown()
        monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
        win.close()
        _pump(qapp)


def test_closing_a_window_leaves_no_recovery_copy(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    _pump(qapp, 4)
    sketch_id = add_sketch(win.controller)
    add_extrude(win.controller, sketch_id, 5)
    assert win.productivity.autosave_now() and recovery_store().entries()
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)
    assert not recovery_store().entries()


def test_pack_and_go_from_the_window(block, qapp, tmp_path, monkeypatch):
    path = tmp_path / "p.shcad"
    block.controller.save(path)
    out = tmp_path / "packed"
    monkeypatch.setattr(productivity, "ask_pack_target", lambda parent, suggested: (str(out), False))
    assert block.productivity.pack_and_go()
    assert (out / "p.shcad").is_file()
    zipped = tmp_path / "packed.zip"
    monkeypatch.setattr(productivity, "ask_pack_target", lambda parent, suggested: (str(zipped), True))
    assert block.productivity.pack_and_go() and zipped.is_file()
    monkeypatch.setattr(productivity, "ask_pack_target", lambda parent, suggested: None)
    assert block.productivity.pack_and_go() is False


# -- the other windows --------------------------------------------------------------------------------------------------


def test_assembly_window_has_the_same_helpers(qapp, monkeypatch):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.show()
    _pump(qapp, 5)
    try:
        host = win.productivity
        assert host.kind == "assembly" and host.context() == "assembly"
        assert host.units_label is not None and host.units_label.text() == "MMGS"
        host.registry.rescan()
        assert "mate" in host.registry.ids() or any("mate" in i for i in host.registry.ids())
        assert win.productivity.options_action in win.tools_menu.actions()
        assert host.set_unit_system("CGS") and host.units_label.text() == "CGS"
        assert host.show_s_toolbar(win.mapToGlobal(QPoint(150, 150)))
        host.s_toolbar.close()
        assert host.gestures is not None
    finally:
        monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
        win.close()
        _pump(qapp)


def test_drawing_window_has_the_same_helpers(qapp, monkeypatch, tmp_path):
    win = DrawingWindow()
    win.show()
    _pump(qapp, 5)
    try:
        host = win.productivity
        assert host.kind == "drawing" and host.context() == "drawing"
        assert win.tools_menu is not None
        assert host.gestures is not None and host.gestures.viewport is None  # drawn with Qt, not VTK
        assert host.show_s_toolbar(win.mapToGlobal(QPoint(150, 150)))
        host.s_toolbar.close()
        assert host.set_unit_system("IPS")
    finally:
        monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
        win.close()
        _pump(qapp)
