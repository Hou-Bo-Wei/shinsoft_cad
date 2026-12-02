"""Electrical routing in the assembly window: electrical parts, 佈線 panel, FeatureManager items, wires, via drag."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "assembly"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import make_part_file  # noqa: E402
from routing_helpers import FROMTO  # noqa: E402
from shincad.assembly.routing_parts import ensure_builtin_parts  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly import wire_dialogs  # noqa: E402
from shincad.gui.assembly.picker import AssemblyPicker  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.pick_scene import View  # noqa: E402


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
def harness(window, tmp_path, qapp):
    """Plate + J1 (2 pin) + J2 (4 pin) + clips K1, K2 inserted through the window's commands."""
    parts = ensure_builtin_parts(tmp_path / "lib")
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 220, 120), thickness=5, name="板")

    def insert(path, name, position, rotation=None):
        params = {"path": str(path), "position": position, "fixed": True, "name": name}
        if rotation:
            params["rotation"] = rotation
        result = window.controller.execute("component_insert", params)
        assert result.ok, result.message
        return result.data["component_id"]

    ids = {
        "plate": insert(plate, "底板", [0, 0, 0]),
        "J1": insert(parts["connector_2pin"], "J1", [20, 50, 7]),
        "J2": insert(parts["connector_4pin"], "J2", [190, 90, 7]),
        "K1": insert(parts["p_clip"], "K1", [83, 53, 27], [0, 0, 90]),
        "K2": insert(parts["p_clip"], "K2", [133, 53, 27], [0, 0, 90]),
    }
    pump(qapp)
    return ids


def marker_of(window, component_id: str, kind: str):
    return next(m for m in window.routing_display.markers if m.component == component_id and m.kind == kind)


def make_route(window, harness, qapp):
    window.route_action.trigger()
    panel = window.route_panel
    assert panel.mode == "new"
    for name, kind in (("J1", "cpoint"), ("K1", "rpoint"), ("K2", "rpoint"), ("J2", "cpoint")):
        panel.add_marker(marker_of(window, harness[name], kind))
    panel.bend_spin.setValue(8.0)
    return panel


def screen_of(window, position):
    view = View(window.viewport.scene.renderer)
    xy, _depth = view.project(np.array([position], dtype=float))
    return float(xy[0][0]), float(view.height - 1 - xy[0][1])


def test_electrical_menu_lists_the_builtin_parts_and_inserts_one(window, tmp_path, monkeypatch, qapp):
    from shincad.assembly import routing_parts

    monkeypatch.setattr(routing_parts, "builtin_dir", lambda: tmp_path / "lib")
    assert [a.text() for a in window.electrical_menu.actions()] == [a.text() for a in window.electrical_actions.values()]
    assert len(window.electrical_actions) == 4
    window.electrical_actions["connector_2pin"].trigger()
    pump(qapp)
    assert [c.name for c in window.controller.assembly.components] and window.controller.assembly.components[0].fixed


def test_routing_tab_and_actions_exist(window):
    assert "佈線" in window.command_manager.tab_names()
    for action in (window.route_action, window.auto_route_action, window.wires_action, window.wire_library_action):
        assert not action.text() == ""


def test_markers_show_connection_and_routing_points(window, harness):
    kinds = [m.kind for m in window.routing_display.markers]
    assert kinds.count("cpoint") == 2 and kinds.count("rpoint") == 2


def test_route_panel_creates_a_route_and_the_tree_lists_it(window, harness, qapp):
    panel = make_route(window, harness, qapp)
    assert len(panel.nodes()) == 4
    assert [panel.node_list.item(i).text() for i in range(4)][0].startswith("1. J1")
    assert panel.accept()
    pump(qapp)
    routing = window.controller.assembly.routing
    assert len(routing.routes) == 1 and routing.routes[0].nodes[1].kind == "rpoint"
    labels = window.tree.labels()
    assert any("電氣佈線" in label for label in labels)
    assert any(label.strip() == "佈線1" for label in labels)
    assert any("線夾：K1" in label for label in labels)
    assert window.left_stack.currentWidget() is window.tree
    assert window.routing_display.centre_lines  # the swept body is drawn
    assert window.controller.undo() and not window.controller.assembly.routing.routes


def test_route_panel_reports_a_clear_error_and_stays_open(window, harness, qapp):
    window.route_action.trigger()
    panel = window.route_panel
    panel.add_marker(marker_of(window, harness["J1"], "cpoint"))
    assert not panel.accept()
    assert "至少需要 2 個節點" in panel.error_label.text()
    panel.add_marker(marker_of(window, harness["J2"], "cpoint"))
    panel.add_marker(marker_of(window, harness["J1"], "cpoint"))  # a route that comes back to where it started
    assert not panel.accept()
    assert panel.error_label.text() and panel.mode == "new"
    panel.cancel()
    assert panel.mode == "idle" and not window.controller.assembly.routing.routes


def test_edit_route_changes_the_mode_and_bend_radius(window, harness, qapp):
    make_route(window, harness, qapp).accept()
    route = window.controller.assembly.routing.routes[0]
    window.edit_route(route.id)
    panel = window.route_panel
    assert panel.mode == "edit" and len(panel.nodes()) == 4
    panel.bend_spin.setValue(6.0)
    assert panel.accept()
    assert window.controller.assembly.routing.routes[0].bend_radius == pytest.approx(6.0)


def test_clicking_a_marker_in_the_view_adds_it_to_the_form(window, harness, qapp):
    window.route_action.trigger()
    marker = marker_of(window, harness["J1"], "cpoint")
    x, y_top = screen_of(window, marker.position)
    assert window._routing_click(x, y_top)
    assert len(window.route_panel.nodes()) == 1


def test_wire_dialog_adds_imports_and_exports(window, harness, qapp, tmp_path, monkeypatch):
    make_route(window, harness, qapp).accept()
    window.edit_wires()
    dialog = window.wire_dialog
    assert dialog is not None and dialog.from_component.count() == 2
    dialog.from_component.setCurrentIndex(dialog.from_component.findText("J1"))
    dialog.to_component.setCurrentIndex(dialog.to_component.findText("J2"))
    dialog.spec_combo.setCurrentText("AWG22 紅")
    assert dialog.add_wire()
    assert dialog.table.rowCount() == 1 and dialog.table.item(0, 5).text()  # a length
    source = tmp_path / "fromto.csv"
    source.write_text(FROMTO, encoding="utf-8")
    monkeypatch.setattr(wire_dialogs, "_pick_open_csv", lambda parent: str(source))
    assert dialog.import_fromto()
    assert dialog.table.rowCount() >= 3
    saved = tmp_path / "wires.csv"
    monkeypatch.setattr(wire_dialogs, "_pick_save", lambda parent, title, suggested, file_filter: str(saved))
    assert dialog.export_wire_list() and "電線編號" in saved.read_text(encoding="utf-8-sig")
    flat = tmp_path / "flat.dxf"
    monkeypatch.setattr(wire_dialogs, "_pick_save", lambda parent, title, suggested, file_filter: str(flat))
    assert dialog.export_flatten() and flat.is_file()
    # the wires appear under their route in the FeatureManager
    assert any(label.strip().startswith("電線 W") for label in window.tree.labels())
    dialog.table.selectRow(0)
    dialog.delete_selected()
    assert dialog.table.rowCount() >= 2
    dialog.close()


def test_wire_dialog_shows_the_reason_when_no_route_exists(window, harness, qapp):
    window.edit_wires()
    dialog = window.wire_dialog
    dialog.from_component.setCurrentIndex(dialog.from_component.findText("J1"))
    dialog.to_component.setCurrentIndex(dialog.to_component.findText("J2"))
    assert not dialog.add_wire()
    assert dialog.message.text()
    dialog.close()


def test_via_drag_moves_the_via_in_the_view_plane_and_is_undoable(window, harness, qapp):
    panel = make_route(window, harness, qapp)
    panel.add_via([110.0, 53.0, 35.0], index=2)  # a via between the two clips
    assert panel.accept(), panel.error_label.text()
    pump(qapp)
    route = window.controller.assembly.routing.routes[0]
    via_index = next(i for i, n in enumerate(route.nodes) if n.kind == "via")
    marker = next(m for m in window.routing_display.markers if m.kind == "via")
    x, y_top = screen_of(window, marker.position)
    assert window._via_drag_begin(x, y_top)
    window._via_drag_move(x, y_top - 6.0)
    window._via_drag_end()
    pump(qapp)
    moved = window.controller.assembly.routing.routes[0].nodes[via_index].position
    delta = np.array(moved) - np.array(marker.position)
    view_direction = View(window.viewport.scene.renderer).direction
    assert float(np.linalg.norm(delta)) > 0.1
    assert abs(float(delta @ view_direction)) < 1e-3  # stays in the plane facing the camera
    assert window.controller.undo()
    assert window.controller.assembly.routing.routes[0].nodes[via_index].position == pytest.approx(marker.position)


def test_the_route_follows_a_moved_connector_in_the_display(window, harness, qapp):
    make_route(window, harness, qapp).accept()
    before = window.routing_display.centre_lines[window.controller.assembly.routing.routes[0].id].copy()
    window.controller.execute("component_float", {"component_id": harness["J2"]})
    result = window.controller.execute(
        "component_move", {"component_id": harness["J2"], "transform": _shifted(window, harness["J2"], (0, -10, 0))}
    )
    assert result.ok, result.message
    pump(qapp)
    after = window.routing_display.centre_lines[window.controller.assembly.routing.routes[0].id]
    assert not np.allclose(before[-1], after[-1])


def _shifted(window, component_id, offset):
    from shincad.assembly import poses as P

    pose = P.from_list(window.controller.assembly.component(component_id).transform).copy()
    pose[:3, 3] += np.array(offset, dtype=float)
    return P.to_list(pose)


def test_wire_library_dialog_edits_and_saves(window, tmp_path, qapp):
    path = tmp_path / "wires.json"
    dialog = wire_dialogs.WireLibraryDialog(window, path)
    count = dialog.table.rowCount()
    dialog.add_row()
    dialog.table.item(count, 0).setText("測試線 1.0")
    dialog.table.item(count, 3).setText("2.2")
    dialog.table.item(count, 5).setText("9")
    assert dialog.save()
    from shincad.assembly.routing_wires import WireLibrary

    saved = WireLibrary.load(path)
    assert saved.get("測試線 1.0").bend_radius == 9.0 and len(saved.specs) == count + 1


def test_wire_library_dialog_rejects_a_bad_number(window, tmp_path, qapp):
    dialog = wire_dialogs.WireLibraryDialog(window, tmp_path / "wires.json")
    dialog.table.item(0, 3).setText("abc")
    assert not dialog.save()
    assert "第 1 列" in dialog.error_label.text()


def test_ai_is_blocked_while_the_route_form_is_open(window, harness):
    window.route_action.trigger()
    assert "佈線" in (window._ai_blocker() or "")
    window.route_panel.cancel()
    assert window._ai_blocker() is None


def test_picker_has_the_handle_hooks(window):
    assert isinstance(window.picker, AssemblyPicker) and window.picker.handle_begin is not None
