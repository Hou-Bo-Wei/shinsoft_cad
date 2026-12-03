"""Wave Y in the assembly window (real Qt platform): 彈性子組合件, mates to parts inside subassemblies, the angle
reference arrow with 「反向」, the 質量屬性 dialog and the 設計庫 page with Smart Fastener insertion."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import find_face, make_part_file, shape_of  # noqa: E402
from shincad.assembly import nested  # noqa: E402
from shincad.assembly.model import get_assembly  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from test_wave_v_sub_bom import make_pair_assembly  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture(autouse=True)
def _isolated_stdparts(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_STDPARTS", str(tmp_path / "stdparts"))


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


def assembly_of(window):
    return get_assembly(window.controller.document)


def position(window, component_id) -> np.ndarray:
    pose = nested.world_pose(assembly_of(window), component_id)
    assert pose is not None
    return pose[:3, 3]


@pytest.fixture
def sub_rig(window, tmp_path, qapp):
    pair, block = make_pair_assembly(tmp_path)
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 200, 100), thickness=5, name="底板")
    plate_id = insert(window, plate, "底板", fixed=True)
    sub_id = insert(window, pair, "子組合", [0, 0, 50])
    pump(qapp)
    return {"plate": plate_id, "sub": sub_id, "block": block, "plate_path": plate, "pair": pair}


# -- flexible subassembly ------------------------------------------------------------------------------------------


def test_flexible_toggle_in_the_tree_draws_the_parts_one_by_one(window, sub_rig, qapp):
    sub = sub_rig["sub"]
    assert sub not in nested.flexible_ids(assembly_of(window)) and f"{sub}/comp2" not in window.display.drawn()
    menu = window.tree.build_menu("component", sub)
    assert "設為彈性子組合件" in [a.text() for a in menu.actions()]
    window.tree.act_toggle_flexible(sub)
    pump(qapp)
    assert assembly_of(window).component(sub).flexible
    assert any("（彈性）" in label for label in window.tree.labels())
    assert f"{sub}/comp2" in window.display.drawn() and f"{sub}/comp1" in window.display.drawn()
    assert "設為剛性子組合件" in [a.text() for a in window.tree.build_menu("component", sub).actions()]


def test_a_flexible_part_moves_on_its_own_and_the_view_follows(window, sub_rig, qapp):
    sub = sub_rig["sub"]
    window.tree.act_toggle_flexible(sub)
    right = f"{sub}/comp2"
    before = position(window, right).copy()
    result = window.controller.execute("component_move", {"component_id": right, "position": [before[0] + 15, before[1], before[2]]})
    assert result.ok, result.message
    pump(qapp)
    moved = position(window, right)
    assert moved[0] != pytest.approx(before[0], abs=1e-6)  # the internal distance mate keeps it 10 mm off the left block
    shown = window.display.shown_poses()[right]
    assert shown[:3, 3] == pytest.approx(moved, abs=1e-6)
    window.controller.undo()
    pump(qapp)
    assert position(window, right) == pytest.approx(before, abs=1e-6)


# -- mates to parts inside subassemblies --------------------------------------------------------------------------------


def test_mate_form_mates_a_picked_part_of_a_rigid_subassembly(window, sub_rig, qapp):
    sub, plate = sub_rig["sub"], sub_rig["plate"]
    component = assembly_of(window).component(sub)
    right_leaf = nested.leaves_of(component)[1]
    block_shape = shape_of(sub_rig["block"])
    bottom_in_block = find_face(block_shape, "plane", normal=(0, 0, -1))
    plate_top = find_face(shape_of(sub_rig["plate_path"]), "plane", normal=(0, 0, 1))
    window.selection.set([Pick("face", right_leaf.faces[0] + bottom_in_block, sub), Pick("face", plate_top, plate)])
    window.begin_mate()
    pump(qapp)
    panel = window.mate_panel
    assert panel.picks.count() == 2 and "右塊" in panel.picks.item(0).text()
    panel._type_clicked("coincident")
    pump(qapp)
    assert panel.accept()
    mate = assembly_of(window).mates[-1]
    assert mate.refs[0].component == f"{sub}/comp2" and mate.refs[0].kind == "face"
    assert position(window, sub)[2] == pytest.approx(5.0, abs=1e-6)


# -- the angle reference arrow ---------------------------------------------------------------------------------------------


def _angle_rig(window, tmp_path):
    base = make_part_file(tmp_path / "base.shcad", box=(0, 0, 100, 100), thickness=10, name="底")
    arm = make_part_file(tmp_path / "arm.shcad", box=(0, 0, 40, 10), thickness=10, name="臂")
    base_id = insert(window, base, "底", fixed=True)
    arm_id = insert(window, arm, "臂", [0, 0, 10])
    top = find_face(shape_of(base), "plane", normal=(0, 0, 1))
    side = find_face(shape_of(arm), "plane", normal=(0, -1, 0))
    return base_id, arm_id, top, side


def _angle_form(window, qapp, base_id, arm_id, top, side, value):
    window.selection.set([Pick("face", top, base_id), Pick("face", side, arm_id)])
    window.begin_mate()
    pump(qapp)
    panel = window.mate_panel
    panel._type_clicked("angle")
    panel.value_spin.setValue(value)
    pump(qapp)
    return panel


def test_angle_form_shows_the_reference_arrow_and_reverse_turns_it(window, tmp_path, qapp):
    base_id, arm_id, top, side = _angle_rig(window, tmp_path)
    seen: list = []
    window.mate_panel.reference_changed.connect(seen.append)
    panel = _angle_form(window, qapp, base_id, arm_id, top, side, 30.0)
    assert panel.ref_row.isVisible() and panel.reverse_button.isVisible()
    assert window.reference_arrow.visible
    first = seen[-1]
    assert first is not None
    origin, direction = first
    assert np.linalg.norm(direction) == pytest.approx(1.0, abs=1e-6)
    poses_plain = {k: v.copy() for k, v in window.display.shown_poses().items()}
    panel.reverse_button.click()
    pump(qapp)
    direction_reversed = seen[-1][1]
    assert direction_reversed == pytest.approx(-direction, abs=1e-6)
    poses_reversed = window.display.shown_poses()
    assert not np.allclose(poses_plain[arm_id], poses_reversed[arm_id], atol=1e-6)  # the other side of the reference
    assert panel.accept()
    assert not window.reference_arrow.visible
    mate = assembly_of(window).mates[-1]
    assert mate.type == "angle" and np.dot(mate.ref_dir, direction) == pytest.approx(-1.0, abs=1e-6)


def test_reverse_is_stored_in_the_mate_and_editable(window, tmp_path, qapp):
    base_id, arm_id, top, side = _angle_rig(window, tmp_path)
    panel = _angle_form(window, qapp, base_id, arm_id, top, side, 30.0)
    plain_dir = np.array(window.reference_arrow.axes["ref"])
    panel.reverse_button.click()
    pump(qapp)
    assert panel.accept()
    pump(qapp)
    assembly = assembly_of(window)
    mate = assembly.mates[-1]
    assert np.dot(mate.ref_dir, plain_dir) == pytest.approx(-1.0, abs=1e-6)
    pose_reversed = nested.world_pose(assembly, arm_id).copy()
    window.edit_mate(mate.id)
    pump(qapp)
    assert window.reference_arrow.visible  # the arrow of the stored direction
    shown = np.array(window.reference_arrow.axes["ref"])
    assert np.dot(shown, mate.ref_dir) == pytest.approx(1.0, abs=1e-6)
    window.mate_panel.reverse_button.click()
    pump(qapp)
    assert window.mate_panel.accept()
    pump(qapp)
    again = assembly_of(window).mates[-1]
    assert np.dot(again.ref_dir, plain_dir) == pytest.approx(1.0, abs=1e-6)
    assert not np.allclose(nested.world_pose(assembly_of(window), arm_id), pose_reversed, atol=1e-6)


def test_cancelling_an_edit_keeps_the_stored_reference_direction(window, tmp_path, qapp):
    base_id, arm_id, top, side = _angle_rig(window, tmp_path)
    _angle_form(window, qapp, base_id, arm_id, top, side, 30.0)
    assert window.mate_panel.accept()
    mate = assembly_of(window).mates[-1]
    saved = list(mate.ref_dir)
    window.edit_mate(mate.id)
    pump(qapp)
    window.mate_panel.reverse_button.click()
    pump(qapp)
    window.mate_panel.cancel()
    pump(qapp)
    assert assembly_of(window).mate(mate.id).ref_dir == pytest.approx(saved, abs=1e-9)
    assert not window.reference_arrow.visible


# -- 質量屬性 ----------------------------------------------------------------------------------------------------------------


def test_mass_properties_dialog_lists_every_part(window, sub_rig, qapp):
    assert window.mass_action in window.command_manager.actions_in("評估")
    window.mass_action.trigger()
    pump(qapp)
    dialog = window.mass_dialog
    assert dialog is not None and dialog.isVisible()
    assert dialog.result is not None and dialog.result.mass > 0
    text = dialog.text.toPlainText()
    assert "質量" in text and "質心" in text and "底板" in text and "右塊" in text
    assert "沒有指定材質" in text  # no part has a material in this rig
    dialog.close()


# -- 設計庫 ---------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def hole_rig(window, tmp_path, qapp):
    plate = make_part_file(tmp_path / "hplate.shcad", box=(0, 0, 100, 100), thickness=10, holes=[(50, 50, 3.3)], name="孔板")
    plate_id = insert(window, plate, "孔板", fixed=True)
    shape = shape_of(plate)
    pump(qapp)
    return {
        "plate": plate_id, "hole": find_face(shape, "cylinder", radius=3.3),
        "top": find_face(shape, "plane", normal=(0, 0, 1)),
    }


def test_design_library_page_lists_the_standards(window, qapp):
    assert window.task_pane.tab_names() == ["AI 助手", "設計庫", "組態", "最近文件"]
    panel = window.library_panel
    panel.choose("ISO 4762", "M6", 20)
    pump(qapp)
    assert panel.designation.text() == "ISO 4762 M6x20"
    panel.choose("ISO 4032", "M6")
    assert panel.designation.text().startswith("ISO 4032 M6") and not panel.current_params().get("length")
    assert panel.tree.topLevelItemCount() >= 4


def test_design_library_smart_fastener_screw_is_mated_into_the_hole(window, hole_rig, qapp):
    window.selection.set([Pick("face", hole_rig["hole"], hole_rig["plate"]), Pick("face", hole_rig["top"], hole_rig["plate"])])
    panel = window.library_panel
    panel.choose("ISO 4762", "M6", 20)
    pump(qapp)
    hole, stop = panel.fastener_picks()
    assert hole == {"component": hole_rig["plate"], "index": hole_rig["hole"]} and stop is not None
    before = len(assembly_of(window).mates)
    assert panel.insert()
    pump(qapp)
    assembly = assembly_of(window)
    assert len(assembly.mates) == before + 2
    screw = assembly.components[-1]
    assert nested.world_pose(assembly, screw.id)[:3, 3] == pytest.approx([50, 50, 10], abs=1e-6)
    assert "ISO 4762 M6x20" in panel.status.text()


def test_design_library_without_a_hole_just_inserts_the_part(window, hole_rig, qapp):
    window.selection.clear()
    panel = window.library_panel
    panel.choose("ISO 7089", "M6")
    count = len(assembly_of(window).components)
    assert panel.insert()
    assert window.interaction.placing  # Wave BC: the part follows the cursor and a click drops it
    assert window.finish_placement([120.0, 80.0, 0.0])
    assert len(assembly_of(window).components) == count + 1 and not assembly_of(window).mates
