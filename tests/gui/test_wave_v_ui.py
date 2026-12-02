"""Wave V in the assembly window (real Qt platform): the 結合 form with the new mates, the motion study of
coupled gears, subassemblies in the tree, the 材料明細表 panel and 碰撞偵測 while dragging."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import find_circle_edge, find_face, make_part_file, shape_of  # noqa: E402
from shincad.assembly.fileio import save_assembly  # noqa: E402
from shincad.assembly.model import get_assembly  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly import bom_panel as bom_panel_module  # noqa: E402
from shincad.gui.assembly.datums import datum_plane_pick  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.pick_scene import View  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from wave_v_helpers import angle_z, line_edge, new_session, wrap  # noqa: E402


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
    win.resize(1200, 800)
    win.show()
    pump(qapp, 5)
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def insert(window, path, name, position=None, fixed=False):
    params = {"path": str(path), "fixed": fixed, "name": name}
    if position is not None:
        params["position"] = list(position)
    result = window.controller.execute("component_insert", params)
    assert result.ok, result.message
    return result.data["component_id"]


def mate_through_form(window, qapp, picks, mate_type=None, **options):
    window.selection.set(picks)
    window.begin_mate()
    pump(qapp)
    panel = window.mate_panel
    if mate_type is not None:
        assert panel.type_buttons[mate_type].isEnabled(), f"{mate_type} should be allowed for these picks"
        panel._type_clicked(mate_type)
    for key, value in options.items():
        getattr(panel, key).setValue(value) if hasattr(getattr(panel, key), "setValue") else getattr(panel, key).setChecked(value)
    pump(qapp)
    return panel


def gear_window(window, tmp_path, qapp):
    base = make_part_file(tmp_path / "base.shcad", cylinders=[(0, 0, 4, 20), (50, 0, 4, 20)], name="底座")
    gear_a = make_part_file(tmp_path / "ga.shcad", cylinders=[(0, 0, 20, 8)], name="齒輪甲")
    gear_b = make_part_file(tmp_path / "gb.shcad", cylinders=[(0, 0, 10, 8)], name="齒輪乙")
    cb = insert(window, base, "底座", fixed=True)
    ca = insert(window, gear_a, "齒輪甲", [0, 0, 0])
    cg = insert(window, gear_b, "齒輪乙", [50, 0, 0])
    sb, sa, sg = shape_of(base), shape_of(gear_a), shape_of(gear_b)
    fa, fg = find_face(sa, "cylinder"), find_face(sg, "cylinder")
    for shaft, gear, gface in ((find_face(sb, "cylinder", near=(0, 0, 10)), ca, fa), (find_face(sb, "cylinder", near=(50, 0, 10)), cg, fg)):
        window.controller.execute("mate_add", {"type": "concentric", "refs": [
            {"kind": "face", "component": cb, "index": shaft}, {"kind": "face", "component": gear, "index": gface}]})
        window.controller.execute("mate_add", {"type": "coincident", "alignment": "aligned", "refs": [
            {"kind": "plane", "name": "top"}, {"kind": "plane", "name": "top", "component": gear}]})
    pump(qapp)
    return ca, cg, fa, fg


# ---------------------------------------------------------------------------
# the 結合 form


def test_form_lists_every_mate_type_and_enables_the_ones_that_fit(window, tmp_path, qapp):
    ca, cg, fa, fg = gear_window(window, tmp_path, qapp)
    panel = mate_through_form(window, qapp, [Pick("face", fa, ca), Pick("face", fg, cg)])
    assert set(panel.type_buttons) >= {"width", "symmetric", "path", "gear", "rack_pinion", "screw"}
    assert panel.type_buttons["gear"].isEnabled() and panel.type_buttons["screw"].isEnabled()
    assert not panel.type_buttons["width"].isEnabled() and not panel.type_buttons["path"].isEnabled()
    assert panel.selected_type == "concentric"  # the usual suggestion for two cylinders is unchanged
    panel.cancel()


def test_gear_mate_through_the_form_then_a_motor_turns_both_gears(window, tmp_path, qapp):
    ca, cg, fa, fg = gear_window(window, tmp_path, qapp)
    panel = mate_through_form(window, qapp, [Pick("face", fa, ca), Pick("face", fg, cg)], "gear")
    assert panel.value_spin.value() == pytest.approx(2.0)  # seeded from the two radii
    assert panel.value_label.text().startswith("比率") and panel.flip_check.text() == "同向轉動（內齒輪）"
    assert panel.accept(), panel.message.text()
    mate = get_assembly(window.controller.document).mates[-1]
    assert mate.type == "gear" and mate.value == pytest.approx(2.0)
    assert window.tree.labels()[-1].strip() == "齒輪1" or any("齒輪1" in t for t in window.tree.labels())
    window.selection.set([Pick("face", fa, ca)])
    assert window.add_motor()
    motion = window.motion_panel
    motion.speed_spin.setValue(90.0)
    motion.end_spin.setValue(120.0)
    assert motion.play()
    for _ in range(6):
        motion.step(0.25)
    poses = window.display.poses()
    a, b = angle_z(poses[ca]), angle_z(poses[cg])
    assert wrap(b + 2.0 * a) == pytest.approx(0.0, abs=1e-3)
    assert abs(a) > 20.0
    motion.stop()
    assert angle_z(window.display.poses()[cg]) == pytest.approx(0.0, abs=1e-6)


def test_dragging_a_gear_with_the_mouse_turns_the_other(window, tmp_path, qapp):
    ca, cg, fa, fg = gear_window(window, tmp_path, qapp)
    assert window.controller.execute("mate_add", {"type": "gear", "refs": [
        {"kind": "face", "component": ca, "index": fa}, {"kind": "face", "component": cg, "index": fg}]}).ok
    window.viewport.iso_view()
    pump(qapp)
    mouse = Mouse3D(window, qapp)
    start = mouse.point((20.0, 0.0, 4.0))  # on gear A's top rim
    mouse.drag(start, mouse.point((18.0, 9.0, 4.0)), steps=8)  # along the rim, about 25 degrees round
    pump(qapp)
    a = angle_z(np.array(window.controller.assembly.component(ca).transform))
    b = angle_z(np.array(window.controller.assembly.component(cg).transform))
    assert abs(a) > 3.0
    assert wrap(b + 2.0 * a) == pytest.approx(0.0, abs=0.05)


def test_width_symmetric_and_path_forms(window, tmp_path, qapp):
    wall = make_part_file(tmp_path / "wall.shcad", box=(0, 0, 10, 30), thickness=10, name="擋板")
    tab = make_part_file(tmp_path / "tab.shcad", box=(0, 0, 12, 10), thickness=10, name="凸耳")
    w1 = insert(window, wall, "擋板1", fixed=True)
    w2 = insert(window, wall, "擋板2", [40, 0, 0], fixed=True)
    t = insert(window, tab, "凸耳", [18, 5, 0])
    sw, st = shape_of(wall), shape_of(tab)
    picks = [
        Pick("face", find_face(sw, "plane", normal=(1, 0, 0)), w1), Pick("face", find_face(sw, "plane", normal=(-1, 0, 0)), w2),
        Pick("face", find_face(st, "plane", normal=(-1, 0, 0)), t), Pick("face", find_face(st, "plane", normal=(1, 0, 0)), t),
    ]
    panel = mate_through_form(window, qapp, picks)
    assert panel.selected_type == "width" and panel.picks.count() == 4
    assert panel.type_buttons["width"].isEnabled() and not panel.type_buttons["distance"].isEnabled()
    assert panel.accept(), panel.message.text()
    assert window.controller.assembly.component(t).transform[0][3] == pytest.approx(19.0, abs=1e-6)
    # symmetric: two faces and a plane
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    a = insert(window, block, "方塊甲", [10, 100, 0], fixed=True)
    b = insert(window, block, "方塊乙", [-40, 100, 0])
    sb = shape_of(block)
    picks = [
        Pick("face", find_face(sb, "plane", normal=(-1, 0, 0)), a), Pick("face", find_face(sb, "plane", normal=(1, 0, 0)), b),
        datum_plane_pick(None, "right"),
    ]
    panel = mate_through_form(window, qapp, picks)
    assert panel.selected_type == "symmetric", panel.message.text()
    assert panel.accept(), panel.message.text()
    assert window.controller.assembly.component(b).transform[0][3] == pytest.approx(-30.0, abs=1e-5)
    # path: a vertex and an edge
    disc = make_part_file(tmp_path / "disc.shcad", cylinders=[(0, 0, 20, 5)], name="圓盤")
    ptr = make_part_file(tmp_path / "ptr.shcad", box=(0, 0, 4, 4), thickness=4, name="指標")
    d = insert(window, disc, "圓盤", [0, 300, 0], fixed=True)
    p = insert(window, ptr, "指標", [30, 303, 5])
    ring = find_circle_edge(shape_of(disc), near=(20, 0, 5), radius=20)
    panel = mate_through_form(window, qapp, [Pick("vertex", 0, p), Pick("edge", ring, d)])
    assert panel.type_buttons["path"].isEnabled()
    panel._type_clicked("path")
    assert panel.accept(), panel.message.text()
    assert get_assembly(window.controller.document).mates[-1].type == "path"


def test_distance_range_through_the_form_and_back_in_the_edit_form(window, tmp_path, qapp):
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    wall = insert(window, block, "牆", fixed=True)
    slider = insert(window, block, "滑塊", [30, 0, 0])
    shape = shape_of(block)
    picks = [Pick("face", find_face(shape, "plane", normal=(1, 0, 0)), wall), Pick("face", find_face(shape, "plane", normal=(-1, 0, 0)), slider)]
    panel = mate_through_form(window, qapp, picks, "distance")
    assert panel.limit_check.isVisible() and not panel.limit_row.isVisible()
    panel.limit_check.setChecked(True)
    pump(qapp)
    assert panel.limit_row.isVisible()
    panel.limit_min_spin.setValue(5.0)
    panel.limit_max_spin.setValue(25.0)
    assert panel.accept(), panel.message.text()
    mate = window.controller.assembly.mates[-1]
    assert (mate.limit_min, mate.limit_max) == (5.0, 25.0)
    window.edit_mate(mate.id)
    pump(qapp)
    assert window.mate_panel.limit_check.isChecked()
    assert window.mate_panel.limit_min_spin.value() == 5.0 and window.mate_panel.limit_max_spin.value() == 25.0
    window.mate_panel.limit_check.setChecked(False)
    assert window.mate_panel.accept(), window.mate_panel.message.text()
    assert not window.controller.assembly.mates[-1].limited


def test_rack_and_pinion_form(window, tmp_path, qapp):
    base = make_part_file(tmp_path / "rbase.shcad", cylinders=[(30, 15, 4, 20)], name="底座")
    pinion = make_part_file(tmp_path / "pinion.shcad", cylinders=[(0, 0, 10, 8)], name="小齒輪")
    rack = make_part_file(tmp_path / "rack.shcad", box=(0, -5, 100, 5), thickness=6, name="齒條")
    cb = insert(window, base, "底座", fixed=True)
    cp = insert(window, pinion, "小齒輪", [30, 15, 0])
    cr = insert(window, rack, "齒條", [0, 0, 0])
    fp = find_face(shape_of(pinion), "cylinder")
    window.controller.execute("mate_add", {"type": "concentric", "refs": [
        {"kind": "face", "component": cb, "index": find_face(shape_of(base), "cylinder")}, {"kind": "face", "component": cp, "index": fp}]})
    for comp in (cp, cr):
        window.controller.execute("mate_add", {"type": "coincident", "alignment": "aligned", "refs": [
            {"kind": "plane", "name": "top"}, {"kind": "plane", "name": "top", "component": comp}]})
    window.controller.execute("mate_add", {"type": "coincident", "alignment": "aligned", "refs": [
        {"kind": "plane", "name": "front"}, {"kind": "plane", "name": "front", "component": cr}]})
    top_edge = line_edge(shape_of(rack), direction=(1, 0, 0), near=(50, 5, 6))
    panel = mate_through_form(window, qapp, [Pick("face", fp, cp), Pick("edge", top_edge, cr)], "rack_pinion")
    assert panel.value_spin.value() == pytest.approx(62.832, abs=1e-3)
    assert panel.accept(), panel.message.text()
    window.selection.set([Pick("face", fp, cp)])
    assert window.add_motor()
    motion = window.motion_panel
    motion.speed_spin.setValue(180.0)
    motion.end_spin.setValue(180.0)
    assert motion.play()
    for _ in range(4):
        motion.step(0.25)
    assert window.display.poses()[cr][0, 3] == pytest.approx(-31.416, abs=1e-2)
    motion.stop()


# ---------------------------------------------------------------------------
# subassemblies and the BOM


def make_sub(tmp_path):
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    left = session.execute("component_insert", {"path": str(block), "name": "左塊", "fixed": True}).data["component_id"]
    right = session.execute("component_insert", {"path": str(block), "name": "右塊", "position": [30, 0, 0]}).data["component_id"]
    shape = shape_of(block)
    assert session.execute("mate_add", {"type": "distance", "value": 10, "refs": [
        {"kind": "face", "component": left, "index": find_face(shape, "plane", normal=(1, 0, 0))},
        {"kind": "face", "component": right, "index": find_face(shape, "plane", normal=(-1, 0, 0))}]}).ok
    target = tmp_path / "pair.shasm"
    save_assembly(document, target)
    return target, block


def test_subassembly_inserted_twice_shows_its_nested_components(window, tmp_path, qapp):
    pair, _block = make_sub(tmp_path)
    first = insert(window, pair, "子組合件", fixed=True)
    second = insert(window, pair, "子組合件2", [0, 80, 0])
    pump(qapp)
    labels = window.tree.labels()
    assert labels.count("    左塊") == 2 and labels.count("    右塊") == 2  # nested one level under each copy
    assert any("子組合件" in text for text in labels)
    assert window.display.drawn() == [first, second]
    menu = window.tree.build_menu("component", first)
    assert any(action.text() == "開啟子組合件" for action in menu.actions())


def test_bom_panel_shows_the_table_and_exports_csv(window, tmp_path, qapp, monkeypatch):
    pair, block = make_sub(tmp_path)
    insert(window, pair, "子組合件", fixed=True)
    insert(window, pair, "子組合件2", [0, 80, 0])
    insert(window, block, "方塊", [0, 160, 0])
    assert not window.bom_panel.isVisible()
    window.bom_action.setChecked(True)
    window.toggle_bom()
    pump(qapp)
    panel = window.bom_panel
    assert panel.isVisible()
    assert [panel.cell(r, 1) for r in range(panel.table.rowCount())] == ["pair", "block"]
    assert [panel.cell(r, 2) for r in range(panel.table.rowCount())] == ["2", "1"]
    panel.set_mode("indented")
    assert [panel.cell(r, 0) for r in range(panel.table.rowCount())] == ["1", "1.1", "2"]
    panel.set_mode("parts")
    assert [(panel.cell(r, 1), panel.cell(r, 2)) for r in range(panel.table.rowCount())] == [("block", "5")]
    target = tmp_path / "明細表.csv"
    monkeypatch.setattr(bom_panel_module, "_pick_csv_path", lambda parent, suggested: str(target))
    panel.export()
    assert target.read_text(encoding="utf-8-sig").splitlines()[0] == "項次,零件名稱,數量,說明,材質,檔案"
    window.controller.execute("component_suppress", {"component_id": window.controller.assembly.components[2].id, "suppressed": True})
    pump(qapp)
    assert [(panel.cell(r, 1), panel.cell(r, 2)) for r in range(panel.table.rowCount())] == [("block", "4")]  # follows edits


# ---------------------------------------------------------------------------
# collision detection while dragging


class Mouse3D:
    def __init__(self, window, qapp) -> None:
        self.window, self.qapp = window, qapp
        self.widget = window.viewport.input_widget

    def point(self, world) -> QPoint:
        view = View(self.window.viewport.scene.renderer)
        xy, _ = view.project(np.array([world], dtype=float))
        ratio = self.widget.devicePixelRatioF()
        return QPoint(round(xy[0, 0] / ratio), round((view.height - 1 - xy[0, 1]) / ratio))

    def _send(self, kind, point, button, buttons) -> None:
        local = QPointF(point)
        event = QMouseEvent(kind, local, self.widget.mapToGlobal(local), button, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.widget, event)
        pump(self.qapp, 1)

    def drag(self, start: QPoint, end: QPoint, steps: int = 6) -> None:
        left = Qt.MouseButton.LeftButton
        self._send(QEvent.Type.MouseButtonPress, start, left, left)
        for i in range(1, steps + 1):
            t = i / steps
            point = QPoint(round(start.x() + (end.x() - start.x()) * t), round(start.y() + (end.y() - start.y()) * t))
            self._send(QEvent.Type.MouseMove, point, Qt.MouseButton.NoButton, left)
        self._send(QEvent.Type.MouseButtonRelease, end, left, Qt.MouseButton.NoButton)


def blocks_window(window, tmp_path, qapp):
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    wall = insert(window, block, "牆", fixed=True)
    mover = insert(window, block, "滑塊", [60, 0, 0])
    window.viewport.set_view("top")
    window.viewport.finish_view_animation()
    window.viewport.fit_all()
    window.viewport.finish_view_animation()
    pump(qapp, 10)
    return wall, mover


def test_collision_options_set_the_drag_mode(window, qapp):
    assert window.collision_mode == "off" and window.picker.collision_mode == "off"
    window.collision_action.setChecked(True)
    window.toggle_collision()
    assert window.collision_mode == "stop" and window.picker.collision_mode == "stop"
    window.collision_stop_action.setChecked(False)
    window._collision_options_changed()
    assert window.picker.collision_mode == "highlight"
    window.collision_action.setChecked(False)
    window.toggle_collision()
    assert window.picker.collision_mode == "off"
    names = [action.text() for action in window.command_manager.actions_of("組合件")] if hasattr(window.command_manager, "actions_of") else []
    assert not names or "碰撞偵測" in names


def test_dragging_into_another_component_stops_at_the_contact(window, tmp_path, qapp):
    wall, mover = blocks_window(window, tmp_path, qapp)
    window.collision_action.setChecked(True)
    window.toggle_collision()
    marks = []
    original = window.picker.on_drag_collision

    def watch(drag):
        original(drag)
        marks.append((None if drag is None else drag.blocked, window.display.overlap_count))

    window.picker.on_drag_collision = watch
    mouse = Mouse3D(window, qapp)
    start = mouse.point((70.0, 10.0, 10.0))  # the top of the free block
    end = mouse.point((-10.0, 10.0, 10.0))  # well inside the wall
    mouse.drag(start, end, steps=10)
    x = np.array(window.controller.assembly.component(mover).transform)[0, 3]
    assert x >= 20.0 - 1e-4  # stopped by the wall (its right face is at x = 20), not inside it
    assert x < 60.0  # but it did move toward the wall
    assert any(blocked for blocked, _ in marks if blocked is not None)
    assert "停止於碰撞" in window.statusBar().currentMessage() or marks[-1][0] is None
    assert window.display.overlap_count == 0  # the red marks are gone after the drag


def test_highlight_mode_lets_the_block_through_and_marks_the_overlap(window, tmp_path, qapp):
    wall, mover = blocks_window(window, tmp_path, qapp)
    window.collision_action.setChecked(True)
    window.collision_stop_action.setChecked(False)
    window.toggle_collision()
    assert window.collision_mode == "highlight"
    seen = []
    original = window.picker.on_drag_collision

    def watch(drag):
        original(drag)
        if drag is not None:
            seen.append(window.display.overlap_count)

    window.picker.on_drag_collision = watch
    mouse = Mouse3D(window, qapp)
    start = mouse.point((70.0, 10.0, 10.0))
    mouse.drag(start, mouse.point((10.0, 10.0, 10.0)), steps=8)
    assert max(seen) >= 1  # red regions were shown while overlapping
    x = np.array(window.controller.assembly.component(mover).transform)[0, 3]
    assert x < 20.0  # it went in
