"""Wave AF in the assembly window (real Qt platform): 組合件除料／孔 forms, component pattern forms, smart fasteners and
drops from the 設計庫, parts of subassemblies in the tree and in mates, assembly curves for 路徑結合, refresh on activate."""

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


def volume_drawn(window, component_id) -> float:
    return window.display._items[component_id][0].Volume()


@pytest.fixture
def stack(window, tmp_path, qapp):
    """Two 60 x 40 plates, 8 mm thick, one on top of the other (z 0..8 and 8..16)."""
    path = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 60, 40), thickness=8, name="板")
    lower = insert(window, path, "下板", [0, 0, 0], fixed=True)
    upper = insert(window, path, "上板", [0, 0, 8], fixed=True)
    shape = shape_of(path)
    pump(qapp)
    return {"lower": lower, "upper": upper, "top": find_face(shape, "plane", normal=(0, 0, 1)), "path": path}


# -- 組合件除料／孔 -------------------------------------------------------------------------------------------------------


def test_cut_form_cuts_both_plates_and_the_tree_lists_the_feature(window, stack, qapp):
    before = volume_drawn(window, stack["lower"])
    window.selection.set([Pick("face", stack["top"], stack["upper"])])
    window.begin_af("cut")
    pump(qapp)
    panel = window.af_panel
    assert panel.isVisible() and window.left_stack.currentWidget() is panel
    panel.diameter_spin.setValue(10.0)
    panel.through_check.setChecked(True)
    pump(qapp)
    assert window.af_overlay.tool_shown  # the preview of the solid that will be removed
    assert set(panel.checked_components()) == {stack["lower"], stack["upper"]}
    assert panel.accept()
    pump(qapp)
    assert not panel.isVisible() and not window.af_overlay.tool_shown
    assembly = assembly_of(window)
    assert len(assembly.features) == 1 and set(assembly.features[0].components) == {stack["lower"], stack["upper"]}
    assert volume_drawn(window, stack["lower"]) == pytest.approx(before - np.pi * 25.0 * 8.0, rel=1e-3)
    assert any("組合件特徵" in label for label in window.tree.labels()) and any("組合件除料1" in label for label in window.tree.labels())
    # right-click menu and suppress
    menu = window.tree.build_menu("afeature", assembly.features[0].id)
    assert {"編輯特徵", "抑制", "刪除"} <= {a.text() for a in menu.actions()}
    window.controller.execute("assembly_feature_suppress", {"feature_id": assembly.features[0].id})
    pump(qapp)
    assert volume_drawn(window, stack["lower"]) == pytest.approx(before, rel=1e-6)
    assert window.controller.undo()


def test_cut_form_edit_changes_the_depth(window, stack, qapp):
    window.selection.set([Pick("face", stack["top"], stack["upper"])])
    window.begin_af("cut")
    window.af_panel.diameter_spin.setValue(8.0)
    window.af_panel.depth_spin.setValue(4.0)
    assert window.af_panel.accept()
    pump(qapp)
    feature = assembly_of(window).features[0]
    assert feature.components == [stack["upper"]]
    window.edit_af_feature(feature.id)
    pump(qapp)
    assert window.af_panel.isVisible() and window.af_panel.depth_spin.value() == pytest.approx(4.0)
    window.af_panel.depth_spin.setValue(12.0)
    assert window.af_panel.accept()
    pump(qapp)
    again = assembly_of(window).feature(feature.id)
    assert again.params["depth"] == pytest.approx(12.0)
    assert set(again.components) == {stack["lower"], stack["upper"]}  # the deeper cut now also reaches the lower plate


def test_hole_form_uses_the_clicked_point(window, stack, qapp):
    window.selection.set([Pick("face", stack["top"], stack["upper"])])
    window.picker.last_hit = (stack["upper"], np.array([15.0, 10.0, 16.0]))
    window.begin_af("hole")
    pump(qapp)
    window.selection.set([Pick("face", stack["top"], stack["lower"]), Pick("face", stack["top"], stack["upper"])])
    pump(qapp)
    panel = window.af_panel
    assert [s.value() for s in panel.center_spins] == pytest.approx([15.0, 10.0, 16.0])
    panel.diameter_spin.setValue(6.0)
    panel.through_check.setChecked(True)
    assert panel.accept()
    feature = assembly_of(window).features[0]
    assert feature.type == "hole" and feature.params["profile"]["diameter"] == pytest.approx(6.0)
    assert feature.params["center"][:2] == pytest.approx([15.0, 10.0])


def test_cancel_restores_the_tree_and_nothing_is_stored(window, stack, qapp):
    window.begin_af("cut")
    pump(qapp)
    assert window.left_stack.currentWidget() is window.af_panel and window.tree.parent() is not window.left_stack
    window.confirmation_corner.cancelled.emit()
    pump(qapp)
    assert window.left_stack.currentWidget() is window.tree
    assert assembly_of(window).features == []
    assert not window.af_panel.isVisible()


def test_the_form_asks_for_a_plane_first(window, stack, qapp):
    window.begin_af("cut")
    assert not window.af_panel.accept()
    assert "平面" in window.af_panel.message.text()
    window.af_panel.cancel()


# -- component patterns ---------------------------------------------------------------------------------------------------


def test_linear_pattern_form_makes_copies_that_show_in_the_tree(window, tmp_path, qapp):
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 10, 10), thickness=5, name="方塊")
    seed = insert(window, block, "方塊", [0, 0, 0], fixed=True)
    window.selection.set([Pick("component", key=seed)])
    window.begin_af("linear")
    pump(qapp)
    panel = window.af_panel
    panel.axis_combo.setCurrentIndex(0)
    panel.spacing_spin.setValue(30.0)
    panel.count_spin.setValue(3)
    assert panel.accept()
    pump(qapp)
    assembly = assembly_of(window)
    pattern = assembly.patterns[0]
    assert len(pattern.instances) == 2 and len(assembly.components) == 3
    xs = sorted(nested.world_pose(assembly, c.id)[0, 3] for c in assembly.components)
    assert xs == pytest.approx([0.0, 30.0, 60.0])
    labels = window.tree.labels()
    assert any("線性排列" in label for label in labels) and sum("（複製品）" in label for label in labels) == 2
    assert len(window.display.drawn()) == 3
    # edit: more copies
    window.edit_af_pattern(pattern.id)
    pump(qapp)
    window.af_panel.count_spin.setValue(4)
    assert window.af_panel.accept()
    assert len(assembly_of(window).components) == 4


def test_circular_pattern_form_around_the_z_axis(window, tmp_path, qapp):
    block = make_part_file(tmp_path / "block.shcad", box=(20, 0, 30, 10), thickness=5, name="方塊")
    seed = insert(window, block, "方塊", [0, 0, 0], fixed=True)
    window.selection.set([Pick("component", key=seed)])
    window.begin_af("circular")
    panel = window.af_panel
    panel.axis_combo.setCurrentIndex(2)
    panel.count_spin.setValue(4)
    assert panel.accept()
    assembly = assembly_of(window)
    assert len(assembly.components) == 4
    centers = sorted(
        tuple(np.round((nested.world_pose(assembly, c.id) @ np.array([25.0, 5.0, 0.0, 1.0]))[:2], 3)) for c in assembly.components
    )
    assert centers == sorted([(25.0, 5.0), (-5.0, 25.0), (-25.0, -5.0), (5.0, -25.0)])


def test_mirror_form_uses_a_datum_plane(window, tmp_path, qapp):
    block = make_part_file(tmp_path / "block.shcad", box=(10, 0, 20, 10), thickness=5, name="方塊")
    seed = insert(window, block, "方塊", [0, 0, 0], fixed=True)
    window.selection.set([Pick("component", key=seed)])
    window.begin_af("mirror")
    panel = window.af_panel
    panel.plane_combo.setCurrentIndex(2)  # 右視基準面: x = 0
    assert panel.accept()
    assembly = assembly_of(window)
    assert len(assembly.components) == 2
    copy = next(c for c in assembly.components if c.id != seed)
    assert copy.derived
    box = shape_of(block).BoundingBox()
    centre = nested.world_pose(assembly, copy.id) @ np.array([(box.xmin + box.xmax) / 2, 0, 0, 1.0])
    assert centre[0] == pytest.approx(-15.0, abs=1e-6)


def test_feature_driven_pattern_follows_the_holes(window, tmp_path, qapp):
    plate = make_part_file(tmp_path / "hp.shcad", box=(0, 0, 60, 40), thickness=8,
                           holes=[(10, 10, 3.3), (50, 10, 3.3), (10, 30, 3.3), (50, 30, 3.3)], name="孔板")
    plate_id = insert(window, plate, "孔板", fixed=True)
    hole = find_face(shape_of(plate), "cylinder", near=(10, 10, 4))
    result = window.controller.execute(
        "stdpart_insert", {"standard": "ISO 4762", "size": "M6", "length": 12, "auto_stop": True, "hole": {"component": plate_id, "index": hole}}
    )
    assert result.ok, result.message
    screw = result.data["component_id"]
    window.selection.set([Pick("component", key=screw), Pick("face", hole, plate_id)])
    window.begin_af("feature")
    pump(qapp)
    assert "孔" in window.af_panel.picks_label.text()
    assert window.af_panel.accept(), window.af_panel.message.text()
    assembly = assembly_of(window)
    assert len(assembly.patterns[0].instances) == 3 and len(assembly.components) == 1 + 4


# -- 智慧扣件 and the 設計庫 -----------------------------------------------------------------------------------------------


@pytest.fixture
def hole_plate(window, tmp_path, qapp):
    plate = make_part_file(
        tmp_path / "hp2.shcad", box=(0, 0, 60, 40), thickness=8, holes=[(10, 10, 3.3), (50, 10, 3.3), (10, 30, 3.3), (50, 30, 3.3)], name="孔板"
    )
    plate_id = insert(window, plate, "孔板", fixed=True)
    pump(qapp)
    shape = shape_of(plate)
    return {"plate": plate_id, "hole": find_face(shape, "cylinder", near=(10, 10, 4)), "top": find_face(shape, "plane", normal=(0, 0, 1))}


def test_smart_fasteners_button_fills_the_four_holes(window, hole_plate, qapp):
    panel = window.library_panel
    assert not panel.smart_fasteners()  # nothing selected
    window.selection.set([Pick("face", hole_plate["hole"], hole_plate["plate"])])
    panel.washer_check.setChecked(True)
    panel.nut_check.setChecked(True)
    assert panel.smart_fasteners(), panel.status.text()
    assembly = assembly_of(window)
    assert len(assembly.components) == 1 + 4 * 3  # per hole: washer under the head, screw, nut
    assert "4 個孔" in panel.status.text()


def test_the_smart_fastener_action_uses_the_library_page(window, hole_plate, qapp):
    window.selection.set([Pick("face", hole_plate["hole"], hole_plate["plate"])])
    window.library_panel.nut_check.setChecked(False)
    window.library_panel.similar_check.setChecked(False)
    window.fastener_action.trigger()
    pump(qapp)
    assert window.task_pane.expanded and window.task_pane.current_name() == "設計庫"
    assert len(assembly_of(window).components) == 2


def test_drop_of_a_standard_part_on_a_hole_mates_it(window, hole_plate, qapp):
    params = window.library_panel.params_of("ISO 4762")
    assert params["standard"] == "ISO 4762"
    assert not window.drop_standard_part_on(params, Pick("face", hole_plate["top"], hole_plate["plate"]))  # a flat face: nothing happens
    assert len(assembly_of(window).components) == 1
    assert window.drop_standard_part_on(params, Pick("face", hole_plate["hole"], hole_plate["plate"]))
    assembly = assembly_of(window)
    assert len(assembly.components) == 2 and len(assembly.mates) == 2
    mime = window.library_panel.tree.mimeData([window.library_panel.tree.currentItem()])
    assert mime.hasFormat("application/x-shincad-stdpart")


# -- parts of subassemblies in the tree and in mates -----------------------------------------------------------------------


@pytest.fixture
def sub_rig(window, tmp_path, qapp):
    pair, block = make_pair_assembly(tmp_path)
    plate = make_part_file(tmp_path / "plate2.shcad", box=(0, 0, 200, 100), thickness=5, name="底板")
    plate_id = insert(window, plate, "底板", fixed=True)
    sub_id = insert(window, pair, "子組合", [0, 0, 50])
    window.tree.act_toggle_flexible(sub_id)
    pump(qapp)
    return {"plate": plate_id, "sub": sub_id, "plate_path": plate, "block": block}


def test_tree_lists_the_datums_of_parts_inside_a_subassembly(window, sub_rig, qapp):
    left = f"{sub_rig['sub']}/comp1"
    items = [i for i in window.tree._all_items() if i.data(0, int(0x100)) == "subcomp"]
    assert {i.data(0, int(0x101)) for i in items} >= {left, f"{sub_rig['sub']}/comp2"}
    kinds = [(i.data(0, 0x100), i.data(0, 0x101)) for i in window.tree._all_items()]
    assert ("corigin", left) in kinds and ("cplane", f"{left}:top") in kinds


def test_clicking_subcomponent_datums_in_the_tree_makes_a_mate(window, sub_rig, qapp):
    sub, plate = sub_rig["sub"], sub_rig["plate"]
    right = f"{sub}/comp2"
    window.begin_mate()
    pump(qapp)
    window._tree_chosen("cplane", f"{right}:top")
    window._tree_chosen("plane", "top")  # the assembly's own 上視基準面
    pump(qapp)
    panel = window.mate_panel
    assert panel.picks.count() == 2 and "右塊" in panel.picks.item(0).text()
    window._tree_chosen("subcomp", f"{sub}/comp1")  # a part of the subassembly adds a whole-component pick
    assert Pick("component", key=f"{sub}/comp1") in window.selection.items()
    window.selection.set([Pick("datum_plane", key=f"{right}:top"), Pick("datum_plane", key="top")])
    pump(qapp)
    assert panel.picks.count() == 2
    panel._type_clicked("coincident")
    assert panel.accept(), panel.message.text()
    mate = assembly_of(window).mates[-1]
    assert mate.refs[0].component == right and mate.refs[0].kind == "plane"
    z = nested.world_pose(assembly_of(window), right)[2, 3]
    assert z == pytest.approx(0.0, abs=1e-6)


def test_reference_geometry_of_nested_parts_can_be_drawn_and_picked(window, sub_rig, qapp):
    window._set_view("comp_planes", True)
    pump(qapp)
    right = f"{sub_rig['sub']}/comp2"
    assert f"{right}" in window._datum_cache
    items, shown = window._world_datum_items({})
    assert Pick("datum_plane", key=f"{right}:top") in shown
    assert window.picker.scene.has_datum(Pick("datum_plane", key=f"{right}:top"))


# -- 路徑結合 with an assembly curve ---------------------------------------------------------------------------------------


def test_curve_from_edges_and_a_path_mate_through_the_form(window, tmp_path, qapp):
    rail = make_part_file(tmp_path / "rail.shcad", box=(0, 0, 100, 10), thickness=10, name="導軌")
    slider = make_part_file(tmp_path / "slider.shcad", box=(0, 0, 10, 10), thickness=10, name="滑塊")
    rail_id = insert(window, rail, "導軌", [0, 0, 0], fixed=True)
    slide_id = insert(window, slider, "滑塊", [0, 40, 0])
    assert not window.curve_from_selected_edges()  # no edges selected
    result = window.controller.execute(
        "assembly_curve_add", {"points": [[0, 5, 10], [100, 5, 10]], "name": "軌跡"}
    )
    assert result.ok
    curve_id = result.data["curve_id"]
    pump(qapp)
    assert any("曲線" in label for label in window.tree.labels()) and "軌跡" in "".join(window.tree.labels())
    assert window.af_overlay.curve_count == 1
    vertex = _first_vertex(slider)
    window.selection.set([Pick("vertex", vertex, slide_id), Pick("curve", key=curve_id)])
    window.begin_mate()
    pump(qapp)
    panel = window.mate_panel
    assert panel.picks.count() == 2 and "曲線" in panel.picks.item(1).text()
    assert panel.type_buttons["path"].isEnabled()
    assert panel.selected_type == "path"
    assert panel.accept(), panel.message.text()
    mate = assembly_of(window).mates[-1]
    assert mate.type == "path" and mate.refs[1].kind == "curve"
    pump(qapp)
    pose = nested.world_pose(assembly_of(window), slide_id)
    corner = pose @ np.array([*_vertex_xyz(slider, vertex), 1.0])
    assert corner[1] == pytest.approx(5.0, abs=1e-3) and corner[2] == pytest.approx(10.0, abs=1e-3)
    assert rail_id


def _first_vertex(path) -> int:
    return 0


def _vertex_xyz(path, index: int):
    v = shape_of(path).Vertices()[index]
    return (v.X, v.Y, v.Z)


def test_curve_from_selected_edges(window, tmp_path, qapp):
    rail = make_part_file(tmp_path / "rail2.shcad", box=(0, 0, 100, 10), thickness=10, name="導軌")
    rail_id = insert(window, rail, "導軌", fixed=True)
    shape = shape_of(rail)
    from shincad.kernel.topology import list_edges

    long_edges = [e.index for e in list_edges(shape) if e.length > 99 and abs(e.center[2]) < 1e-6 and abs(e.center[1]) < 1e-6]
    assert long_edges
    window.selection.set([Pick("edge", long_edges[0], rail_id)])
    assert window.curve_from_selected_edges()
    assert len(assembly_of(window).curves) == 1
    window.controller.undo()
    assert assembly_of(window).curves == []


# -- refresh on activate (in-context editing) --------------------------------------------------------------------------------


def test_a_changed_part_file_is_reloaded_and_the_mates_are_kept(window, tmp_path, qapp):
    base = make_part_file(tmp_path / "base.shcad", box=(0, 0, 100, 100), thickness=10, name="底")
    cap = make_part_file(tmp_path / "cap.shcad", box=(0, 0, 40, 40), thickness=10, name="蓋")
    base_id = insert(window, base, "底", fixed=True)
    cap_id = insert(window, cap, "蓋", [10, 10, 0])
    top = find_face(shape_of(base), "plane", normal=(0, 0, 1))
    bottom = find_face(shape_of(cap), "plane", normal=(0, 0, -1))
    r = window.controller.execute(
        "mate_add",
        {"type": "coincident", "refs": [{"kind": "face", "component": base_id, "index": top}, {"kind": "face", "component": cap_id, "index": bottom}]},
    )
    assert r.ok, r.message
    assert nested.world_pose(assembly_of(window), cap_id)[2, 3] == pytest.approx(10.0, abs=1e-6)
    # the part is edited elsewhere (another window / program): the base becomes 25 mm thick
    import os
    import time

    make_part_file(base, box=(0, 0, 100, 100), thickness=25, name="底")
    os.utime(base, (time.time() + 5, time.time() + 5))
    window._stale_check_enabled = True
    assert window.reload_changed_parts()
    pump(qapp)
    assert len(assembly_of(window).mates) == 1  # the mate survived the reload
    assert nested.world_pose(assembly_of(window), cap_id)[2, 3] == pytest.approx(25.0, abs=1e-6)  # and re-solved against the new part
