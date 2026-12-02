"""Wave M in the assembly window (real Qt platform): mates on reference geometry by clicking, exploded view."""

from __future__ import annotations

import math
import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import make_part_file, make_part_with_datums  # noqa: E402
from shincad.assembly import poses as P  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly.tree import (  # noqa: E402
    KIND_CPLANE,
    KIND_CREF_PLANE,
    KIND_EXPLODE,
    KIND_XSTEP,
)
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.pick_scene import View  # noqa: E402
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
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


@pytest.fixture
def three(window, qapp, tmp_path):
    """Base (fixed at the origin), an arm with reference geometry and a slab, both floating above it."""
    base = make_part_file(tmp_path / "base.shcad", box=(0, 0, 80, 60), thickness=10, name="底座")
    arm = make_part_with_datums(tmp_path / "arm.shcad", name="臂")
    slab = make_part_file(tmp_path / "slab.shcad", box=(0, 0, 30, 20), thickness=6, name="蓋板")
    ids = []
    for path, position in ((base, None), (arm, [150, 0, 0]), (slab, [150, 100, 40])):
        params = {"path": str(path)}
        if position:
            params["position"] = position
            params["fixed"] = False
        result = window.controller.execute("component_insert", params)
        assert result.ok, result.message
        ids.append(result.data["component_id"])
    pump(qapp)
    return ids


def transform(window, cid):
    return P.from_list(window.controller.assembly.component(cid).transform)


def tree_labels(window) -> list[str]:
    return [text.strip() for text in window.tree.labels()]


# --------------------------------------------------------------------------- mates on reference geometry


def test_components_list_their_planes_origin_and_reference_features_in_the_tree(window, three):
    base, arm, slab = three
    labels = tree_labels(window)
    # 原點 and the three planes of the assembly, then each component with its own
    assert labels.count("原點") == 1 + 3 and labels.count("前視基準面") == 1 + 3
    assert any(text.startswith("基準面") for text in labels)  # the arm's reference plane feature
    assert any(text.startswith("基準軸") for text in labels)


def test_mate_a_component_front_plane_to_the_assembly_right_plane_by_picking(window, three, qapp):
    base, arm, slab = three
    window.selection.set([Pick("datum_plane", key="right"), Pick("datum_plane", key=f"{slab}:front")])
    window.begin_mate()
    pump(qapp)
    panel = window.mate_panel
    assert panel.picks.count() == 2
    assert [panel.picks.item(i).text() for i in range(2)] == ["右視基準面", f"{window.controller.assembly.component(slab).name} 的前視基準面"]
    assert panel.selected_type == "coincident"
    assert panel.accept(), panel.message.text()
    pump(qapp)
    mate = window.controller.assembly.mates[0]
    assert [r.kind for r in mate.refs] == ["plane", "plane"] and mate.refs[0].component is None and mate.refs[1].component == slab
    pose = transform(window, slab)
    assert pose[0, 3] == pytest.approx(0.0, abs=1e-6)  # the slab's front plane lies in the assembly's right plane
    assert abs((pose[:3, :3] @ np.array([0.0, 1.0, 0.0]))[0]) == pytest.approx(1.0, abs=1e-6)


def test_mate_on_reference_plane_origin_and_axis_features_by_picking(window, three, qapp):
    base, arm, slab = three
    datums = window.controller.execute("component_geometry", {"component_id": arm}).data["datums"]
    plane = next(d["id"] for d in datums if d["type"] == "ref_plane")
    axis = next(d["id"] for d in datums if d["type"] == "ref_axis")
    window.selection.set([Pick("datum_plane", key="top"), Pick("ref_plane", key=f"{arm}:{plane}")])
    window.begin_mate()
    pump(qapp)
    assert window.mate_panel.accept(), window.mate_panel.message.text()
    pump(qapp)
    assert transform(window, arm)[2, 3] + 15.0 == pytest.approx(0.0, abs=1e-6)
    window.selection.set([Pick("origin", key=""), Pick("origin", key=slab)])
    window.begin_mate()
    pump(qapp)
    assert window.mate_panel.selected_type == "coincident"
    assert window.mate_panel.accept()
    pump(qapp)
    assert np.allclose(transform(window, slab)[:3, 3], 0.0, atol=1e-6)
    # a reference axis can be picked too (it only fits mates between lines, so the panel says what is wrong)
    window.selection.set([Pick("ref_axis", key=f"{arm}:{axis}"), Pick("datum_plane", key="front")])
    window.begin_mate()
    pump(qapp)
    assert window.mate_panel.picks.count() == 2
    window.mate_panel.cancel()
    pump(qapp)


def test_the_tree_moves_to_a_flyout_during_a_mate_and_its_items_add_to_the_selection(window, three, qapp):
    base, arm, slab = three
    window.selection.clear()
    window.selection.set([Pick("component", key=slab)])
    window.begin_mate()
    pump(qapp)
    assert window.flyout.isVisible() and window.tree.parent() is window.flyout
    window.selection.clear()
    window._tree_chosen(KIND_CPLANE, f"{slab}:front")
    window._tree_chosen("plane", "right")
    pump(qapp)
    assert [p.kind for p in window.selection.items()] == ["datum_plane", "datum_plane"]
    assert window.mate_panel.picks.count() == 2
    window.mate_panel.cancel()
    pump(qapp)
    assert not window.flyout.isVisible() and window.left_stack.currentWidget() is window.tree


def test_component_planes_are_clickable_by_their_border_when_shown(window, three, qapp):
    base, arm, slab = three
    window.view_comp_planes_action.trigger()
    pump(qapp)
    assert window.component_datums.is_visible("planes")
    window.viewport.scene.reset_camera_iso()
    window.viewport.render()
    pump(qapp)
    scene = window.picker.scene
    corners = scene._d_planes[Pick("datum_plane", key=f"{slab}:front")]
    view = View(window.viewport.scene.renderer)
    middle = (corners[0] + corners[1]) / 2.0
    xy, _depth = view.project(middle[None, :])
    found = window.picker.pick_at(float(xy[0, 0]), float(view.height - 1 - xy[0, 1]))
    assert found == Pick("datum_plane", key=f"{slab}:front")
    # hidden planes cannot be clicked, but their highlight geometry still exists for the tree selection
    window.view_comp_planes_action.trigger()
    pump(qapp)
    assert window.picker.pick_at(float(xy[0, 0]), float(view.height - 1 - xy[0, 1])) != Pick("datum_plane", key=f"{slab}:front")
    assert window.picker.scene.has_datum(Pick("datum_plane", key=f"{slab}:front"))


def test_angle_mate_through_zero_and_180_in_the_panel(window, three, qapp):
    base, arm, slab = three
    window.selection.set([Pick("datum_plane", key="top"), Pick("datum_plane", key=f"{slab}:top")])
    window.begin_mate()
    pump(qapp)
    panel = window.mate_panel
    panel.type_buttons["angle"].click()
    panel.value_spin.setValue(0.0)
    assert panel.accept(), panel.message.text()
    pump(qapp)
    mate_id = window.controller.assembly.mates[0].id
    for value in (180.0, 0.0, 179.999, 0.001):
        result = window.controller.execute("mate_edit", {"mate_id": mate_id, "value": value})
        assert result.ok, result.message
        normal = transform(window, slab)[:3, :3] @ np.array([0.0, 0.0, 1.0])
        assert math.degrees(math.atan2(np.linalg.norm(np.cross([0, 0, 1], normal)), normal[2])) == pytest.approx(value, abs=1e-3)


# --------------------------------------------------------------------------- exploded view


def make_steps(window, qapp, arm, slab):
    window.begin_explode()
    pump(qapp)
    panel = window.explode_panel
    window.selection.set([Pick("component", key=arm)])
    panel.direction_combo.setCurrentIndex(2)
    panel.distance_spin.setValue(40.0)
    assert panel.add_step(), panel.message.text()
    window.selection.set([Pick("component", key=slab)])
    panel.distance_spin.setValue(70.0)
    assert panel.add_step(), panel.message.text()
    return panel


def test_explode_form_makes_steps_with_a_live_preview_and_the_tree_shows_them(window, three, qapp):
    base, arm, slab = three
    window.begin_explode()
    pump(qapp)
    panel = window.explode_panel
    assert window.flyout.isVisible() and window.left_stack.currentWidget() is panel
    window.selection.set([Pick("component", key=arm), Pick("face", index=0, key=slab)])
    assert panel.component_list.count() == 2
    panel.auto_check.setChecked(True)
    panel.spacing_spin.setValue(25.0)
    panel.distance_spin.setValue(30.0)
    # the preview moves the parts before anything is stored
    assert window.controller.assembly.explode.is_empty()
    z_arm = window.display.shown_poses()[arm][2, 3]
    assert z_arm == pytest.approx(transform(window, arm)[2, 3] + 30.0)
    assert window.explode_triad.visible
    assert panel.add_step()
    assert [window.explode_panel.step_list.item(i).text().split("（")[0] for i in range(panel.step_list.count())] == ["步驟1"]
    assert panel.accept()
    pump(qapp)
    assert window.controller.assembly.explode.active and window.display.explode_scale == 1.0
    labels = tree_labels(window)
    assert "爆炸視圖1" in labels and any(text.startswith("步驟1") for text in labels)
    assert not window.flyout.isVisible() and not window.explode_triad.visible
    # the stored poses never moved
    assert transform(window, arm)[2, 3] == pytest.approx(0.0, abs=1e-6)


def test_cancel_removes_the_steps_added_during_the_form(window, three, qapp):
    base, arm, slab = three
    panel = make_steps(window, qapp, arm, slab)
    assert len(window.controller.assembly.explode.steps) == 2
    panel.cancel()
    pump(qapp)
    assert window.controller.assembly.explode.is_empty() and window.display.explode_scale == 0.0


def test_dragging_the_triad_arrow_sets_the_distance(window, three, qapp):
    base, arm, slab = three
    window.begin_explode()
    pump(qapp)
    window.selection.set([Pick("component", key=arm)])
    panel = window.explode_panel
    panel.direction_combo.setCurrentIndex(2)
    panel.distance_spin.setValue(0.0)
    pump(qapp)
    triad = window.explode_triad
    assert triad.visible and triad.active == "z"
    window.viewport.scene.reset_camera_iso()
    window.viewport.render()
    pump(qapp)
    view = View(window.viewport.scene.renderer)
    tip = triad.anchor + triad.axes["z"] * triad.length * 0.5
    farther = triad.anchor + triad.axes["z"] * triad.length * 0.9
    (x0, y0), (x1, y1) = (view.project(np.array([p]))[0][0] for p in (tip, farther))
    assert window._handle_begin(float(x0), float(view.height - 1 - y0))
    window._handle_move(float(x1), float(view.height - 1 - y1))
    window._handle_end()
    assert panel.distance_spin.value() == pytest.approx(0.4 * triad.length, rel=0.15)
    assert window.display.explode_offsets[arm][2] == pytest.approx(panel.distance_spin.value())
    panel.cancel()
    pump(qapp)


def test_toggle_and_animate_explode(window, three, qapp):
    base, arm, slab = three
    make_steps(window, qapp, arm, slab).accept()
    pump(qapp)
    assert window.explode_toggle_action.text() == "解除爆炸" and window.display.explode_scale == 1.0
    window.toggle_explode()
    pump(qapp)
    assert window.display.explode_scale == 0.0 and window.explode_toggle_action.text() == "爆炸"
    window.explode_animation_enabled = True
    assert window.animate_explode(True)
    assert window.animating and window.display.explode_scale == pytest.approx(0.0)
    deadline = time.time() + 10
    seen = set()
    while window.animating and time.time() < deadline:
        qapp.processEvents()
        seen.add(round(window.display.explode_scale, 2))
        time.sleep(0.005)
    assert not window.animating and window.display.explode_scale == 1.0
    assert len(seen) > 3  # it really passed through in-between positions
    assert window.animate_explode(False)
    while window.animating and time.time() < deadline:
        qapp.processEvents()
    assert window.display.explode_scale == 0.0 and not window.controller.assembly.explode.active


def test_tree_menu_edits_and_deletes_the_explosion_and_steps_reopen_for_editing(window, three, qapp):
    base, arm, slab = three
    make_steps(window, qapp, arm, slab).accept()
    pump(qapp)
    menu = window.tree.build_menu(KIND_EXPLODE, "")
    assert [a.text() for a in menu.actions() if a.text()] == ["編輯爆炸視圖", "解除爆炸", "動畫解除爆炸", "刪除"]
    step = window.controller.assembly.explode.steps[1]
    assert [a.text() for a in window.tree.build_menu(KIND_XSTEP, step.id).actions()] == ["編輯", "刪除"]
    window.begin_explode(step.id)
    pump(qapp)
    panel = window.explode_panel
    assert panel.distance_spin.value() == 70.0 and panel.component_list.count() == 1
    panel.distance_spin.setValue(90.0)
    assert panel.apply_step()
    assert window.controller.assembly.explode.steps[1].distance == 90.0
    assert panel.accept()
    pump(qapp)
    window.controller.execute("explode_clear", {})
    pump(qapp)
    assert "爆炸視圖1" not in tree_labels(window)


def test_steps_survive_save_and_reopen_and_dragging_works_while_exploded(window, three, qapp, tmp_path):
    base, arm, slab = three
    make_steps(window, qapp, arm, slab).accept()
    pump(qapp)
    path = tmp_path / "exploded.shasm"
    window.controller.save(path)
    other = AssemblyWindow()
    other._stale_check_enabled = False
    other.show()
    try:
        other.open_path(path)
        pump(qapp, 6)
        steps = other.controller.assembly.explode.steps
        assert [s.name for s in steps] == ["步驟1", "步驟2"] and other.display.explode_scale == 1.0
        assert other.display.shown_poses()[arm][2, 3] == pytest.approx(40.0)
        # the picker maps a point on the exploded part back before it solves the drag
        assert np.allclose(other._offset_of(arm), [0, 0, 40.0])
        other.picker.assembly_source = lambda: other.controller.assembly
        shown_before = other.display.shown_poses()[slab][2, 3]
        other.display.set_poses({**other.display.poses(), slab: P.translation(150, 100, 60)})
        assert other.display.shown_poses()[slab][2, 3] == pytest.approx(60 + 70)  # explosion stays relative
        assert shown_before == pytest.approx(40 + 70)
    finally:
        other.controller._saved_state = other.controller.document.to_dict(with_view=True)
        other.close()
        pump(qapp)


def test_explode_lines_are_drawn_for_exploded_components(window, three, qapp):
    base, arm, slab = three
    make_steps(window, qapp, arm, slab).accept()
    pump(qapp)
    window.explode_lines_action.trigger()
    pump(qapp)
    assert window.display._line_actor is not None
    window.explode_lines_action.trigger()
    assert window.display._line_actor is None
