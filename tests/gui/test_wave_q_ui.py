"""Wave Q in the assembly window: signed angle mate and tangent mate in the 結合 form, routing preview with
moved obstacles and bend-radius violations."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import find_face, make_part_file, shape_of  # noqa: E402
from shincad.assembly import poses as P  # noqa: E402
from shincad.assembly import routing_wires  # noqa: E402
from shincad.assembly.routing_parts import ensure_builtin_parts  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture(autouse=True)
def isolated_wire_library(tmp_path, monkeypatch):
    monkeypatch.setattr(routing_wires, "library_path", lambda: tmp_path / "wires.json")


@pytest.fixture
def window(qapp, monkeypatch):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.resize(1100, 760)
    win.show()
    pump(qapp, 5)
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def insert(window, path, name, position, fixed=False):
    result = window.controller.execute(
        "component_insert", {"path": str(path), "position": position, "fixed": fixed, "name": name}
    )
    assert result.ok, result.message
    return result.data["component_id"]


# ---------------------------------------------------------------------------
# mates


def test_tangent_between_two_cylinders_through_the_form(window, tmp_path, qapp):
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 5, 30)], name="銷")
    a = insert(window, pin, "銷甲", [0, 0, 0], fixed=True)
    b = insert(window, pin, "銷乙", [3, 4, 2])
    shape = shape_of(pin)
    face = find_face(shape, "cylinder")
    window.selection.set([Pick("face", face, a), Pick("face", face, b)])
    window.begin_mate()
    pump(qapp)
    panel = window.mate_panel
    assert panel.type_buttons["tangent"].isEnabled()
    panel._type_clicked("tangent")
    assert not panel.flip_check.isHidden() and "內切" in panel.flip_check.text()
    assert panel.accept(), panel.message.text()
    pump(qapp)
    pose = P.from_list(window.controller.assembly.component(b).transform)
    assert math.hypot(pose[0, 3], pose[1, 3]) == pytest.approx(10.0, abs=1e-4)


def test_angle_mate_form_is_signed_with_a_reverse_dimension_toggle(window, tmp_path, qapp):
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 40), name="板")
    a = insert(window, plate, "板甲", [0, 0, 0], fixed=True)
    b = insert(window, plate, "板乙", [0, 0, 0])
    assert window.controller.execute("mate_add", {"type": "coincident", "refs": [
        {"kind": "origin", "component": a}, {"kind": "origin", "component": b}]}).ok
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    window.selection.set([Pick("face", top, a), Pick("face", top, b)])
    window.begin_mate()
    pump(qapp)
    panel = window.mate_panel
    panel._type_clicked("angle")
    assert not panel.flip_check.isHidden() and panel.flip_check.text() == "反向尺寸"
    assert panel.value_spin.minimum() == -180.0 and panel.value_spin.maximum() == 180.0
    panel.value_spin.setValue(30.0)
    assert panel.accept(), panel.message.text()
    pump(qapp)
    assembly = window.controller.assembly
    mate = next(m for m in assembly.mates if m.type == "angle")
    assert mate.ref_dir is not None
    plus = P.from_list(assembly.component(b).transform)[:3, :3] @ np.array([0.0, 0.0, 1.0])

    panel.open_edit(mate.id)
    pump(qapp)
    assert not panel.flip_check.isHidden() and panel.value_spin.value() == pytest.approx(30.0)
    panel.flip_check.setChecked(True)  # 反向尺寸: +30 becomes -30
    assert panel.accept(), panel.message.text()
    pump(qapp)
    minus = P.from_list(window.controller.assembly.component(b).transform)[:3, :3] @ np.array([0.0, 0.0, 1.0])
    assert window.controller.assembly.mate(mate.id).flip is True
    assert math.degrees(math.acos(float(minus[2]))) == pytest.approx(30.0, abs=1e-3)
    assert float(plus @ minus) < math.cos(math.radians(59.0))


# ---------------------------------------------------------------------------
# routing preview


@pytest.fixture
def scene(window, tmp_path, qapp):
    parts = ensure_builtin_parts(tmp_path / "lib")
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 220, 120), thickness=5, name="板")
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 80), thickness=60, name="擋塊")
    ids = {
        "plate": insert(window, plate, "底板", [0, 0, 0], fixed=True),
        "J1": insert(window, parts["connector_2pin"], "J1", [20, 50, 7], fixed=True),
        "J2": insert(window, parts["connector_4pin"], "J2", [190, 90, 7], fixed=True),
        "block": insert(window, block, "擋塊", [100, 30, 5], fixed=True),
    }
    window.viewport.scene.reset_camera_iso()
    pump(qapp)
    return ids


def make_route(window, **params):
    nodes = [{"kind": "cpoint", "component": "J1", "stub": 20}, {"kind": "cpoint", "component": "J2", "stub": 20}]
    result = window.controller.execute("route_create", {"nodes": nodes, "bend_radius": 6.0, **params})
    assert result.ok, result.message
    return result.data["route_id"]


def shifted(window, component_id, shift):
    poses = {c.id: P.from_list(c.transform) for c in window.controller.assembly.components}
    move = np.eye(4)
    move[:3, 3] = shift
    poses[component_id] = move @ poses[component_id]
    return poses


def test_preview_redraws_a_route_when_an_obstacle_is_dragged_onto_it(window, scene, qapp):
    route_id = make_route(window)
    pump(qapp)
    display = window.routing_display
    assert not display._preview_actors
    # the route goes round the +y end of the block (at y = 114); drag the block (not part of the route) onto that run
    display.request_preview(shifted(window, scene["block"], [-60, 40, 0]))
    display.flush_preview()
    assert route_id in display._preview_actors
    assert display._route_actors[route_id].GetVisibility() == 0
    # dragged back to where it was solved: the solved body is shown again
    display.request_preview(shifted(window, scene["block"], [0, 0, 0]))
    display.flush_preview()
    assert not display._preview_actors
    assert display._route_actors[route_id].GetVisibility() == 1


def test_preview_shows_a_bend_radius_violation_in_red(window, scene, qapp):
    route_id = make_route(window, avoid=False)
    pump(qapp)
    display = window.routing_display
    display._result.routes[route_id].required_bend = 40.0  # a stiff wire: nothing tighter than 40 mm
    display.request_preview(shifted(window, scene["J2"], [-150, -35, 0]))
    display.flush_preview()
    assert display.preview_violations.get(route_id, 0) >= 1
    assert display._bad_actors[route_id]
    display.request_preview(shifted(window, scene["J2"], [0, 0, 0]))
    display.flush_preview()
    assert not display._bad_actors and not display.preview_violations
