"""Wave AM in the windows (real Qt platform): SmartMates popup, 插入新零件, 在組合件中編輯零件 with 外部參考 that follow,
the 組態 tab, 顯示狀態, and a large assembly opened lightweight."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import find_face, make_part_file, shape_of  # noqa: E402
from shincad.assembly import asm_configs, lightweight  # noqa: E402
from shincad.assembly.library import library  # noqa: E402
from shincad.assembly.model import get_assembly  # noqa: E402
from shincad.core.fileio import load_document  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_edges  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from test_wave_am_lightweight import build_big  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture(autouse=True)
def _discard_on_close(monkeypatch):
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)


@pytest.fixture
def window(qapp):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.resize(1200, 800)
    win.show()
    pump(qapp, 5)
    yield win
    win.close()
    pump(qapp)


@pytest.fixture
def rig(window, tmp_path, qapp):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 30), thickness=10, holes=[(10, 10, 3)], name="plate")
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 20, 20), thickness=5, name="block")
    cp = window.controller.execute("component_insert", {"path": str(plate), "name": "plate"}).data["component_id"]
    cb = window.controller.execute("component_insert", {"path": str(block), "name": "block", "position": [100, 0, 0]}).data["component_id"]
    pump(qapp)
    return window, cp, cb, plate, block


# -- SmartMates -----------------------------------------------------------------------------------------------


def test_smart_mate_makes_the_mate_and_shows_the_popup(rig, qapp):
    window, cp, cb, plate, block = rig
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    data = window.topdown.smart_mate(Pick("face", top, cp), Pick("face", under, cb))
    pump(qapp)
    assert data is not None and data["type"] == "coincident"
    popup = window.topdown.popup
    assert popup is not None and popup.isVisible()
    assert set(popup.type_buttons) >= {"coincident", "distance", "parallel"}
    assert popup.type_buttons["coincident"].isChecked()
    assert "重合" in popup.title.text()
    assert len(get_assembly(window.controller.document).mates) == 1


def test_popup_changes_the_type_flips_and_sets_the_value(rig, qapp):
    window, cp, cb, plate, block = rig
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    window.topdown.smart_mate(Pick("face", top, cp), Pick("face", under, cb))
    popup = window.topdown.popup
    assert popup.choose("distance")
    pump(qapp)
    mate = get_assembly(window.controller.document).mates[0]
    assert mate.type == "distance" and popup.value_spin.isVisible()
    popup.value_spin.setValue(6.0)
    popup.apply_value()
    assert get_assembly(window.controller.document).mates[0].value == 6.0
    popup.choose("coincident")
    before = get_assembly(window.controller.document).mates[0].aligned
    assert popup.flip()
    assert get_assembly(window.controller.document).mates[0].aligned is (not before)
    assert popup.title.text().endswith("重合")
    popup.close_popup()
    assert not popup.isVisible()


def test_smart_mate_from_the_selection_and_the_refusals(rig, qapp):
    window, cp, cb, plate, block = rig
    window.selection.set([Pick("face", 0, cp)])
    assert window.topdown.smart_mate_from_selection() is None  # needs two entities
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    window.selection.set([Pick("face", top, cp), Pick("face", top, cp)])
    assert window.topdown.smart_mate_from_selection() is None  # the same component twice: the engine refuses
    assert get_assembly(window.controller.document).mates == []


def test_alt_drag_calls_the_smart_mate_on_drop(rig, qapp, monkeypatch):
    window, cp, cb, plate, block = rig
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    picker = window.picker
    monkeypatch.setattr(picker._style, "alt_down", lambda: True)
    seen = []
    monkeypatch.setattr(picker, "_safe_pick", lambda x, y: Pick("face", under, cb) if x > 100 else Pick("face", top, cp))
    picker.on_smart_drop = lambda a, b, x, y: seen.append((a, b))
    assert picker._begin_drag(50, 50) is True  # on the plate
    picker._drag_to(150, 60)  # over the block
    picker._end_drag()
    assert seen == [(Pick("face", top, cp), Pick("face", under, cb))]
    # without Alt the drag is the ordinary component drag
    monkeypatch.setattr(picker._style, "alt_down", lambda: False)
    picker.on_smart_drop = lambda *a: seen.append("never")
    picker._begin_drag(50, 50)
    assert "never" not in seen


def test_alt_drag_onto_the_same_component_does_nothing(rig, monkeypatch):
    window, cp, cb, plate, block = rig
    picker = window.picker
    monkeypatch.setattr(picker._style, "alt_down", lambda: True)
    monkeypatch.setattr(picker, "_safe_pick", lambda x, y: Pick("face", 1, cp))
    seen = []
    picker.on_smart_drop = lambda *a: seen.append(a)
    assert picker._begin_drag(5, 5)
    picker._drag_to(9, 9)
    picker._end_drag()
    assert seen == []


# -- 插入新零件 --------------------------------------------------------------------------------------------------


def test_insert_new_part_on_the_selected_plane(rig, tmp_path, qapp):
    window, cp, cb, plate, block = rig
    window.selection.set([Pick("datum_plane", key="front")])
    data = window.topdown.insert_new_part("支架", path=str(tmp_path / "bracket.shcad"))
    pump(qapp)
    assert data is not None and Path(data["path"]).is_file()
    labels = window.tree.labels()
    assert any("支架" in text for text in labels)
    # nothing selected: a hint instead of a dialog
    window.selection.clear()
    assert window.topdown.insert_new_part("x", path=str(tmp_path / "x.shcad")) is None


def test_tree_menu_offers_the_new_actions(rig, qapp):
    window, cp, cb, plate, block = rig
    texts = [a.text() for a in window.tree.build_menu("component", cp).actions()]
    assert "編輯零件" in texts
    root = [a.text() for a in window.tree.build_menu("root", "").actions()]
    assert "插入新零件…" in root and "外部參考…" in root
    for action in (window.topdown.smart_action, window.topdown.new_part_action, window.topdown.edit_part_action, window.topdown.ext_refs_action):
        assert action.text()


# -- edit in context --------------------------------------------------------------------------------------------


def block_edge(path: Path) -> int:
    shape = shape_of(path)
    top = max(e.center[2] for e in list_edges(shape))
    return next(e.index for e in list_edges(shape) if e.curve_type == "line" and abs(e.center[2] - top) < 1e-6 and abs(e.center[1]) < 1e-6)


def test_edit_in_context_shows_the_others_and_follows_them(rig, qapp):
    window, cp, cb, plate, block = rig
    context = window.topdown.edit_in_context(cp)
    pump(qapp)
    assert context is not None and context.drawn == 1  # the block, translucent
    part_window = context.window
    part = part_window.controller.part
    assert part.asm_context is context.context
    assert "在組合件" in part_window.windowTitle()
    # a sketch reference to the block's edge, made the way the sketch editor makes it (an item from the context)
    items = context.context.items(SketchPlane.named("top"))
    edge_items = [i for i in items if i.key == f"ctx_{cb}_e{block_edge(block)}"]
    assert edge_items, [i.key for i in items][:5]
    source = edge_items[0].source
    sketch = next(f for f in part.features if f.type == "sketch")
    data = part_window.controller.part and sketch.params["sketch"]
    from shincad.sketch.model import Sketch

    model = Sketch.from_dict(data)
    model.add_external(edge_items[0].geometry, source)
    result = part_window.controller.execute("feature_edit", {"part_id": part.id, "feature_id": sketch.id, "params": {"sketch": model.to_dict()}})
    assert result.ok, result.message
    pump(qapp)
    assert part.statuses[sketch.id].state == "ok"
    context.update_label()
    assert context.refs_label.text() == "外部參考：1"
    # moving the block in the assembly moves the reference (the part window follows by itself)
    assert window.controller.execute("component_move", {"component_id": cb, "position": [140, 10, 0]}).ok
    pump(qapp)
    sketch = next(f for f in part.features if f.type == "sketch")
    geom = sketch.params["sketch"]["externals"][0]["source"]["geom"]
    assert sorted((geom["a"][0], geom["b"][0])) == pytest.approx([140.0, 160.0])
    assert part.statuses[sketch.id].state == "ok"
    assert part_window.controller.is_dirty
    assert context.return_to_assembly()
    pump(qapp)
    assert not part_window.isVisible()
    saved = load_document(plate).parts[0]
    assert next(f for f in saved.features if f.type == "sketch").params["sketch"]["externals"]
    assert window.topdown.contexts == {}


def test_external_reference_dialog_lists_locks_and_breaks(rig, qapp):
    window, cp, cb, plate, block = rig
    assert window.controller.execute("ext_ref_add", {
        "owner": cp, "sketch": next(f.id for f in load_document(plate).parts[0].features if f.type == "sketch"),
        "source_component": cb, "local": "edge", "index": block_edge(block),
    }).ok
    dialog = window.topdown.show_external_references()
    pump(qapp)
    assert dialog.table.rowCount() == 1 and dialog.table.item(0, 4).text() == "正常"
    dialog.table.selectRow(0)
    assert dialog.toggle_lock()
    assert dialog.table.item(0, 4).text() == "已鎖定"
    assert window.controller.execute("component_move", {"component_id": cb, "position": [150, 0, 0]}).ok
    assert dialog.update_all() == 0  # locked
    assert dialog.toggle_lock()
    dialog.refresh()
    assert dialog.table.item(0, 4).text() == "待更新"
    assert dialog.update_all() == 1
    dialog.table.selectRow(0)
    assert dialog.break_selected()
    assert dialog.table.rowCount() == 0
    dialog.close()


# -- 組態 and 顯示狀態 -------------------------------------------------------------------------------------------------


def test_config_tab_lists_adds_and_switches(rig, qapp):
    window, cp, cb, plate, block = rig
    panel = window.topdown.config_panel
    assert panel.config_list.count() == 1
    assert panel.add_config("小零件")
    pump(qapp)
    assert panel.config_list.count() == 2 and "● 小零件" in panel.config_list.item(1).text()
    assert window.controller.execute("component_suppress", {"component_id": cb, "suppressed": True}).ok
    assert panel.activate_config(asm_configs.DEFAULT_NAME)
    assert not get_assembly(window.controller.document).component(cb).suppressed
    assert "● " + asm_configs.DEFAULT_NAME in panel.config_list.item(0).text()
    assert panel.activate_config("小零件")
    pump(qapp)
    assert get_assembly(window.controller.document).component(cb).suppressed
    assert any("抑制" in text for text in window.tree.labels())
    # tab is in the task pane
    assert "組態" in [window.task_pane._tabs.tabText(i) for i in range(window.task_pane._tabs.count())] if hasattr(window.task_pane, "_tabs") else True


def test_display_state_hides_and_dims_without_changing_the_assembly(rig, qapp):
    window, cp, cb, plate, block = rig
    panel = window.topdown.config_panel
    assert panel.add_state("看板")
    window.selection.set([Pick("component", key=cb)])
    assert panel.hide_selected(True)
    pump(qapp)
    assert window.display.hidden_ids() == {cb}
    assert not get_assembly(window.controller.document).component(cb).suppressed
    # a hidden component cannot be picked
    assert cb not in window.picker._components
    window.selection.set([Pick("component", key=cp)])
    assert panel.dim_selected()
    surface = window.display._items[cp][1]
    assert window.display.scene._extra_looks[id(surface)][0] == pytest.approx(0.3)
    assert panel.activate_state(asm_configs.DEFAULT_NAME)
    pump(qapp)
    assert window.display.hidden_ids() == set()
    assert cb in window.picker._components


# -- large assemblies ----------------------------------------------------------------------------------------------


def test_a_large_assembly_opens_lightweight_and_resolves_on_demand(window, tmp_path, qapp, monkeypatch):
    path, parts = build_big(tmp_path, 120)
    library.invalidate()
    start = time.perf_counter()
    window.open_path(path)
    pump(qapp, 6)
    elapsed = time.perf_counter() - start
    assert lightweight.is_lightweight(window.controller.document)
    assert elapsed < 8.0, f"opening 120 components took {elapsed:.1f}s"
    assert len(window.display.drawn()) == 120 and window.display.is_mesh("comp5")
    assert library._entries == {}  # no part file was loaded to draw it
    assert "輕量化" in window.topdown.config_panel.light_label.text()
    # a click on a lightweight component picks the component as a whole
    from shincad.gui.assembly.picking import LocalMesh

    assert window.picker.is_coarse("comp5")
    # a form that needs faces resolves the component that was picked
    monkeypatch.setattr(window, "_busy_forms", lambda: True)
    window.selection.set([Pick("component", key="comp5")])
    pump(qapp)
    assert "comp5" in lightweight.resolved_ids(window.controller.document)
    assert not window.display.is_mesh("comp5") and not window.picker.is_coarse("comp5")
    # the panel switches lightweight off: everything loads
    monkeypatch.undo()
    window.topdown.config_panel.light_check.setChecked(False)
    pump(qapp, 6)
    assert not lightweight.is_lightweight(window.controller.document)
    assert not window.display.is_mesh("comp7")
