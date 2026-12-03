"""Wave AD in the real app: the 曲面 tab, the 插入 → 曲面 menu, surface picks and the surface forms."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel import surfaces as sf  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402

A, B, H = 40.0, 30.0, 10.0  # gui_doc_helpers block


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


def _wall_sketch(window, qapp, x0=5.0, x1=35.0, z=0.0) -> str:
    """An open line on the front plane (XZ) from x0 to x1, usable for 伸長曲面 along -Y."""
    c = window.controller
    sketch = Sketch(SketchPlane(origin=(0, 0, z), x_dir=(1, 0, 0), y_dir=(0, 0, 1)))
    a = sketch.add_point(x0, 0)
    b = sketch.add_point(x1, 0)
    sketch.add_line(a, b)
    result = c.execute("feature_add", {"part_id": c.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}})
    assert result.ok, result.message
    _pump(qapp)
    return result.data["feature_id"]


def _make_surface(window, qapp, depth=20.0) -> str:
    sid = _wall_sketch(window, qapp)
    window.feature_tree.select_feature(sid)
    _pump(qapp)
    assert window.surface_tools.insert_extrude()
    panel = window.property_panel
    panel.set_field("depth", depth)
    assert panel.apply()
    _pump(qapp)
    return window.controller.part.features[-1].id


def _tab_names(window) -> list[str]:
    tabs = window.command_manager.tabs
    return [tabs.tabText(i) for i in range(tabs.count())]


def test_surface_tab_and_menu_have_every_command_with_icons(window):
    assert "曲面" in _tab_names(window)
    tools = window.surface_tools
    actions = tools.actions()
    assert len(actions) == 14
    assert all(not a.icon().isNull() for a in actions)
    assert {a.text() for a in actions} >= {
        "伸長曲面", "旋轉曲面", "掃出曲面", "疊層拉伸曲面", "平坦曲面", "偏移曲面", "填補曲面", "延伸曲面",
        "修剪曲面", "縫織曲面", "加厚", "以曲面除料",
    }
    insert = next(m.menu() for m in window.menuBar().actions() if m.text().startswith("插入"))
    sub = next(a.menu() for a in insert.actions() if a.menu() is not None and a.text() == "曲面")
    shown = {a.text() for a in sub.actions() if a.text()}
    assert {a.text() for a in actions} <= shown
    for action in actions:
        assert window.command_manager.button_for(action) is not None, action.text()


def test_enabled_state_follows_the_document(window, qapp):
    tools = window.surface_tools
    assert not tools.thicken_action.isEnabled() and not tools.extrude_action.isEnabled()
    sid = add_sketch(window.controller)
    add_extrude(window.controller, sid, H)
    _pump(qapp)
    assert tools.offset_action.isEnabled()
    assert not tools.thicken_action.isEnabled() and not tools.cut_action.isEnabled()  # no surface yet
    _make_surface(window, qapp)
    assert tools.thicken_action.isEnabled() and tools.cut_action.isEnabled() and tools.trim_action.isEnabled()


def test_extruded_surface_form_makes_a_surface_body_in_the_tree(window, qapp):
    sid = _wall_sketch(window, qapp)
    window.feature_tree.select_feature(sid)
    _pump(qapp)
    assert window.surface_tools.insert_extrude()
    panel = window.property_panel
    assert panel.title_label.text() == "新增特徵：伸長曲面"
    panel.set_field("depth", 12)
    assert panel.apply()
    _pump(qapp)
    part = window.controller.part
    assert part.features[-1].type == "extruded_surface"
    assert part.statuses[part.features[-1].id].state == "ok"
    infos = sf.list_surface_bodies(part.shape)
    assert len(infos) == 1 and infos[0].area == pytest.approx(30 * 12, rel=1e-6)
    root = window.feature_tree.invisibleRootItem()
    texts = []

    def walk(item):
        texts.append(item.text(0))
        for i in range(item.childCount()):
            walk(item.child(i))

    walk(root)
    assert any(t.startswith("曲面實體(1)") for t in texts)
    assert any(t.startswith("曲面實體1（360 mm²）") for t in texts)


def test_extrude_and_revolve_need_a_selected_sketch(window):
    assert window.surface_tools.insert_extrude() is False
    assert window.surface_tools.insert_revolve() is False


def test_picked_surface_goes_into_the_thicken_box_and_thickens(window, qapp):
    block_sketch = add_sketch(window.controller)
    add_extrude(window.controller, block_sketch, H)
    _make_surface(window, qapp)
    part = window.controller.part
    volume = measure_volume(part.shape).value
    window.selection.set([Pick("surface", 0)])
    _pump(qapp)
    assert window.surface_tools.insert_thicken()
    panel = window.property_panel
    refs = panel.reference_box("surfaces").refs()
    assert len(refs) == 1 and refs[0]["kind"] == "surface"
    panel.set_field("thickness", 2)
    assert panel.apply()
    _pump(qapp)
    assert part.statuses[part.features[-1].id].state == "ok"
    assert not sf.has_surface_bodies(part.shape)
    assert measure_volume(part.shape).value == pytest.approx(volume + 30 * 20 * 2, rel=1e-4)


def test_a_face_picked_on_a_surface_stands_for_the_body(window, qapp):
    block_sketch = add_sketch(window.controller)
    add_extrude(window.controller, block_sketch, H)
    _make_surface(window, qapp)
    part = window.controller.part
    face_index = len(part.shape.Faces()) - 1  # the surface face comes after every solid face
    window.selection.set([Pick("face", face_index)])
    _pump(qapp)
    assert window.surface_tools.insert_thicken()
    refs = window.property_panel.reference_box("surfaces").refs()
    assert len(refs) == 1 and refs[0]["kind"] == "surface"
    window.property_panel.cancel()


def test_surface_cut_form_removes_one_side(window, qapp):
    block_sketch = add_sketch(window.controller)
    add_extrude(window.controller, block_sketch, 20)
    sid = _wall_sketch(window, qapp, x0=-5, x1=45, z=0)  # wall on the front plane: y = 0, cuts across z only
    window.feature_tree.select_feature(sid)
    # a vertical cut plane inside the block: a line on the top plane extruded up
    c = window.controller
    sketch = Sketch(SketchPlane(origin=(0, 0, -1), x_dir=(1, 0, 0), y_dir=(0, 1, 0)))
    p1 = sketch.add_point(10, -5)
    p2 = sketch.add_point(10, 40)
    sketch.add_line(p1, p2)
    cut_sketch = c.execute("feature_add", {"part_id": c.part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}).data[
        "feature_id"
    ]
    window.feature_tree.select_feature(cut_sketch)
    _pump(qapp)
    assert window.surface_tools.insert_extrude()
    window.property_panel.set_field("depth", 30)
    assert window.property_panel.apply()
    _pump(qapp)
    part = window.controller.part
    infos = sf.list_surface_bodies(part.shape)
    target = max(infos, key=lambda i: i.index)
    window.selection.set([Pick("surface", target.index)])
    _pump(qapp)
    before = measure_volume(part.shape).value
    assert window.surface_tools.insert_cut()
    panel = window.property_panel
    assert len(panel.reference_box("surface").refs()) == 1
    assert panel.apply()
    _pump(qapp)
    status = part.statuses[part.features[-1].id]
    assert status.state == "ok", status.message
    after = measure_volume(part.shape).value
    assert after < before and after > 0


def test_tree_context_delete_removes_the_surface_body(window, qapp):
    _make_surface(window, qapp)
    part = window.controller.part
    assert sf.has_surface_bodies(part.shape)
    block_sketch = add_sketch(window.controller)
    add_extrude(window.controller, block_sketch, H)  # the part keeps something after the surface is gone
    _pump(qapp)
    assert window.feature_tree.act_delete_surface(0)
    _pump(qapp)
    assert not sf.has_surface_bodies(part.shape)
    assert part.features[-1].type == "delete_surface"
