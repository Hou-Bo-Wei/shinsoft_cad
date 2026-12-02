"""Wave P in the assembly window: auto-route form (避開零組件, 間隙), pick points from a list, live route preview."""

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

from assembly_helpers import make_part_file  # noqa: E402
from shincad.assembly import poses as P  # noqa: E402
from shincad.assembly import routing_wires  # noqa: E402
from shincad.assembly.routing_parts import ensure_builtin_parts  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.pick_scene import View  # noqa: E402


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


@pytest.fixture
def scene(window, tmp_path, qapp):
    """Plate, J1 (fixed), J2 (floating) and a wall between them."""
    parts = ensure_builtin_parts(tmp_path / "lib")
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 220, 120), thickness=5, name="板")
    wall = make_part_file(tmp_path / "wall.shcad", box=(100, -80, 120, 200), thickness=55, name="擋牆")

    def insert(path, name, position, fixed=True):
        result = window.controller.execute(
            "component_insert", {"path": str(path), "position": position, "fixed": fixed, "name": name}
        )
        assert result.ok, result.message
        return result.data["component_id"]

    ids = {
        "plate": insert(plate, "底板", [0, 0, 0]),
        "J1": insert(parts["connector_2pin"], "J1", [20, 50, 7]),
        "J2": insert(parts["connector_4pin"], "J2", [190, 90, 7], fixed=False),
        "wall": insert(wall, "擋牆", [0, 0, 5]),
    }
    window.viewport.scene.reset_camera_iso()
    pump(qapp)
    return ids


def marker_of(window, component_id: str, kind: str = "cpoint"):
    return next(m for m in window.routing_display.markers if m.component == component_id and m.kind == kind)


def screen_of(window, position):
    view = View(window.viewport.scene.renderer)
    xy, _ = view.project(np.array([position], dtype=float))
    return float(xy[0][0]), float(view.height - 1 - xy[0][1])


def route_with_form(window, scene, qapp):
    window.auto_route_action.trigger()
    panel = window.route_panel
    panel.add_marker(marker_of(window, scene["J1"], "cpoint"))
    panel.add_marker(marker_of(window, scene["J2"], "cpoint"))
    return panel


# ---------------------------------------------------------------------------
# the form


def test_the_form_has_avoid_and_clearance_with_the_defaults(window, scene, qapp):
    window.auto_route_action.trigger()
    panel = window.route_panel
    assert panel.avoid_check.text() == "避開零組件" and panel.avoid_check.isChecked()
    assert panel.clearance_spin.value() == pytest.approx(3.0) and "mm" in panel.clearance_spin.suffix()
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData("polyline"))
    # Wave Q: polyline and spline routes avoid components too
    assert panel.avoid_check.isEnabled() and panel.clearance_spin.isEnabled()
    panel.mode_combo.setCurrentIndex(panel.mode_combo.findData("orthogonal"))
    panel.avoid_check.setChecked(False)
    assert panel.avoid_check.isEnabled() and not panel.clearance_spin.isEnabled()


def test_the_auto_route_goes_over_the_wall_and_the_options_are_saved(window, scene, qapp):
    panel = route_with_form(window, scene, qapp)
    panel.bend_spin.setValue(6.0)
    panel.clearance_spin.setValue(5.0)
    assert panel.accept(), panel.error_label.text()
    pump(qapp)
    route = window.controller.assembly.routing.routes[0]
    assert route.avoid and route.clearance == pytest.approx(5.0)
    points = window.routing_display.centre_lines[route.id]
    assert points[:, 2].max() > 60.0 + 5.0  # over the wall top (z=60) with the clearance
    assert "avoid" not in route.to_dict()  # default stays out of the file
    # the form shows the saved options when the route is edited
    window.edit_route(route.id)
    assert window.route_panel.avoid_check.isChecked() and window.route_panel.clearance_spin.value() == pytest.approx(5.0)
    window.route_panel.avoid_check.setChecked(False)
    assert window.route_panel.accept(), window.route_panel.error_label.text()
    pump(qapp)
    assert not window.controller.assembly.routing.routes[0].avoid
    through = window.routing_display.centre_lines[route.id]
    assert through[:, 2].max() < 40.0  # straight through the wall again


def test_no_way_round_keeps_the_straight_route_and_says_why(window, scene, qapp, tmp_path):
    for k, (rect, th, z) in enumerate([
        ((170, 60, 230, 62), 60, 5), ((170, 118, 230, 120), 60, 5), ((170, 60, 172, 120), 60, 5),
        ((228, 60, 230, 120), 60, 5), ((170, 60, 230, 120), 3, 65), ((170, 60, 230, 120), 10, -5),
    ]):
        part = make_part_file(tmp_path / f"w{k}.shcad", box=rect, thickness=th, name=f"w{k}")
        assert window.controller.execute(
            "component_insert", {"path": str(part), "position": [0, 0, z], "fixed": True, "name": f"箱壁{k}"}
        ).ok
    panel = route_with_form(window, scene, qapp)
    panel.bend_spin.setValue(6.0)
    result = window.controller.execute(
        "route_create", {"nodes": panel.nodes(), "bend_radius": 6.0, "mode": "orthogonal"}, report=False
    )
    assert result.ok, result.message
    assert any("箱壁" in w and "避開" in w for w in result.warnings)


# ---------------------------------------------------------------------------
# pick from the list


def test_the_point_list_names_every_connection_and_routing_point(window, scene, qapp):
    window.route_action.trigger()
    combo = window.route_panel.point_combo
    labels = [combo.itemText(i) for i in range(combo.count())]
    assert labels == ["J1 – 連接點1（連接點）", "J2 – 連接點1（連接點）"]
    assert combo.itemData(0)[0] == "cpoint"


def test_a_route_can_be_made_from_the_list_alone(window, scene, qapp):
    window.route_action.trigger()
    panel = window.route_panel
    panel.point_combo.setCurrentIndex(0)
    assert panel.add_selected_point()
    assert not panel.add_selected_point()  # the same point twice in a row is refused
    panel.point_combo.setCurrentIndex(1)
    panel.add_point_button.click()
    assert panel.node_list.count() == 2
    assert "J1" in panel.node_list.item(0).text() and "J2" in panel.node_list.item(1).text()
    panel.bend_spin.setValue(6.0)
    assert panel.accept(), panel.error_label.text()
    route = window.controller.assembly.routing.routes[0]
    assert [n.component for n in route.nodes] == [scene["J1"], scene["J2"]]


# ---------------------------------------------------------------------------
# live follow


def test_the_route_follows_a_dragged_connector_live_and_solves_once_on_release(window, scene, qapp):
    panel = route_with_form(window, scene, qapp)
    panel.bend_spin.setValue(6.0)
    assert panel.accept(), panel.error_label.text()
    pump(qapp)
    route = window.controller.assembly.routing.routes[0]
    display = window.routing_display
    start_centre = display.centre_lines[route.id].copy()
    marker = marker_of(window, scene["J2"], "cpoint")
    undo_depth = len(window.controller.session.history())
    window.viewport.iso_view()
    pump(qapp)
    x, y_top = screen_of(window, (196.0, 93.0, 15.0))
    assert window.picker._begin_drag(x, y_top)
    shown = display.preview_count
    window.picker._drag_to(x - 60.0, y_top - 25.0)
    display.flush_preview()
    assert display.preview_count > shown
    assert route.id in display._preview_actors
    assert display._route_actors[route.id].GetVisibility() == 0  # the full body waits for the release
    moved_marker = display._marker_actors[marker]
    assert not np.allclose(moved_marker.GetUserMatrix().GetElement(0, 3), 0.0) or not np.allclose(
        [moved_marker.GetUserMatrix().GetElement(r, 3) for r in range(3)], 0.0
    )
    window.picker._end_drag()
    pump(qapp)
    assert not display._preview_actors  # replaced by the solved body
    assert len(window.controller.session.history()) == undo_depth + 1  # one undo step
    end_world = P.from_list(window.controller.assembly.component(scene["J2"]).transform)[:3, 3]
    assert np.linalg.norm(end_world - np.array([190.0, 90.0, 7.0])) > 3.0
    assert not np.allclose(display.centre_lines[route.id][-1], start_centre[-1], atol=1.0)
    assert display._route_actors[route.id].GetVisibility() == 1


def test_the_live_preview_is_throttled_to_about_30_hz(window, scene, qapp):
    panel = route_with_form(window, scene, qapp)
    panel.bend_spin.setValue(6.0)
    assert panel.accept(), panel.error_label.text()
    pump(qapp)
    display = window.routing_display
    poses = {c.id: P.from_list(c.transform) for c in window.controller.assembly.components}
    base = display.preview_count
    started = time.monotonic()
    for k in range(200):
        moved = dict(poses)
        shift = np.eye(4)
        shift[:3, 3] = [0, k * 0.1, 0]
        moved[scene["J2"]] = shift @ poses[scene["J2"]]
        display.request_preview(moved)
    elapsed = time.monotonic() - started
    drawn = display.preview_count - base
    assert drawn <= elapsed * 30.0 + 3
    time.sleep(0.06)
    pump(qapp)  # the trailing single-shot timer draws the last position
    assert display.preview_count > base
    assert display._pending is None


def test_dragging_a_via_redraws_the_route_live(window, scene, qapp):
    panel = route_with_form(window, scene, qapp)
    panel.add_via([110.0, 70.0, 80.0], index=1)
    panel.bend_spin.setValue(6.0)
    assert panel.accept(), panel.error_label.text()
    pump(qapp)
    display = window.routing_display
    route = window.controller.assembly.routing.routes[0]
    via = next(m for m in display.markers if m.kind == "via")
    x, y_top = screen_of(window, via.position)
    assert window._via_drag_begin(x, y_top)
    window._via_drag_move(x + 30.0, y_top - 20.0)
    display.flush_preview()
    assert route.id in display._preview_actors
    window._via_drag_end()
    pump(qapp)
    assert not display._preview_actors
    assert len(window.controller.session.history()) >= 1


def test_routes_are_hidden_while_the_assembly_is_exploded(window, scene, qapp):
    panel = route_with_form(window, scene, qapp)
    panel.bend_spin.setValue(6.0)
    assert panel.accept(), panel.error_label.text()
    pump(qapp)
    display = window.routing_display
    assert not display.hidden
    result = window.controller.execute(
        "explode_step_add", {"components": [scene["J1"]], "direction": {"axis": "z"}, "distance": 40}
    )
    assert result.ok, result.message
    pump(qapp)
    assert window.display.explode_scale == 1.0 and display.hidden
    assert all(a.GetVisibility() == 0 for a in display._actors)
    window.controller.execute("explode_toggle", {})
    pump(qapp)
    assert window.display.explode_scale == 0.0 and not display.hidden
    assert display._route_actors and all(a.GetVisibility() == 1 for a in display._actors)
