"""Wave AA in the real app: the new sheet-metal buttons and forms, the 平板型式 drawing view, the N-point aligned section tool
and the 「旋轉到水平」 option of auxiliary views."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drawing"))

from drawing_helpers import make_featured_plate  # noqa: E402
from gui_doc_helpers import add_sketch  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.drawing.model import item_by_id  # noqa: E402
from shincad.drawing.render import view_transform  # noqa: E402
from shincad.gui import file_ui, icons  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402
from shincad.gui.feature_tree import feature_icon_name, type_label  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402

T, R, K = 1.5, 2.0, 0.4
NONE = Qt.KeyboardModifier.NoModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


# -- sheet metal buttons and forms -----------------------------------------------------------------------------------------------


@pytest.fixture
def main(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def _add(win, type_name, params):
    result = win.controller.execute("feature_add", {"part_id": win.controller.part_id, "type": type_name, "params": params})
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def test_new_sheet_metal_buttons_have_icons_labels_and_open_their_forms(main, qapp):
    tools = main.sheetmetal
    for name in ("miter_flange", "hem", "closed_corner"):
        assert name in icons.available_icons() and not icons.icon(name).isNull()
        assert feature_icon_name(name) == name
    assert type_label("miter_flange", {}) == "斜接凸緣" and type_label("hem", {}) == "摺邊" and type_label("closed_corner", {}) == "閉合角落"
    assert not any(a.isEnabled() for a in (tools.miter_flange_action, tools.hem_action, tools.closed_corner_action))
    _add(main, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K})
    sketch = add_sketch(main.controller)
    _add(main, "base_flange", {"sketch": sketch})
    pump(qapp)
    assert all(a.isEnabled() for a in (tools.miter_flange_action, tools.hem_action, tools.closed_corner_action))
    panel = main.property_panel
    assert tools.insert_hem() and panel.mode == "new" and panel._type_name == "hem"
    assert {"edges", "hem_type", "length", "gap", "position"} <= set(panel.field_keys())
    panel.cancel() if hasattr(panel, "cancel") else None
    assert tools.insert_miter_flange() and panel._type_name == "miter_flange"
    assert {"edges", "angle", "length", "gap"} <= set(panel.field_keys())
    assert tools.insert_closed_corner() and panel._type_name == "closed_corner"
    assert {"cap_face", "wall_face", "corner_type", "gap"} <= set(panel.field_keys())


# -- drawing window ---------------------------------------------------------------------------------------------------------------


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    plate = make_featured_plate(tmp_path / "plate.shcad", fillet=None, chamfer=None)
    win = DrawingWindow()
    win.controller.new(str(plate))
    win.show()
    pump(qapp, 5)
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def add_view(win, orientation="top", position=(150, 200)):
    result = win.run("view_add", {"orientation": orientation, "position": list(position), "scale": 1})
    assert result.ok, result.message
    pump(QApplication.instance())
    return result.data["view_id"]


def view_of(win, view_id):
    return item_by_id(win.drawing, "views", view_id)


def sheet_point(win, view_id, x, y):
    view = view_of(win, view_id)
    to_paper, _scale = view_transform(win.drawing, view, win.geometry(view))
    return to_paper((x - 50.0, y - 30.0))


def click(win, x, y, mods=NONE):
    win.view.mouse_event.emit("press", x, y, mods)
    win.view.mouse_event.emit("release", x, y, mods)


def test_flat_view_action_is_only_for_sheet_metal_parts(window):
    assert window.flat_view_action.text() == "平板型式" and not window.flat_view_action.icon().isNull()
    assert "flat_view" in icons.available_icons()
    assert not window.flat_view_action.isEnabled()  # the plate is a plain extrusion


def test_flat_view_action_adds_the_view_and_the_bend_table(qapp, tmp_path, monkeypatch):
    from test_wave_aa import make_sheet_metal_part  # noqa: PLC0415

    path = make_sheet_metal_part(tmp_path / "bracket.shcad")
    win = DrawingWindow()
    try:
        win.controller.new(str(path))
        win.show()
        pump(qapp, 5)
        assert win.flat_view_action.isEnabled()
        win.flat_view_action.trigger()
        pump(qapp)
        views = win.drawing["views"]
        assert [v["kind"] for v in views] == ["flat"] and [t["kind"] for t in win.drawing["tables"]] == ["bend"]
        assert win.render is not None and not win.render.dangling
        win.select_owner(f"view:{views[0]['id']}")
        pump(qapp)
        assert "平板型式" in win.statusBar().currentMessage() or win.tree.chosen()[0] == "view"
        assert any(p.text == "B1" for p in win.render.prims if p.kind == "text" and p.owner.startswith("table:"))
    finally:
        monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
        win.close()
        pump(qapp)


def test_aligned_section_tool_takes_more_points_with_shift(qapp, window):
    vid = add_view(window)
    window.set_tool("aligned_section")
    for x, y in ((10, 30), (50, 30), (70, 50)):
        click(window, *sheet_point(window, vid, x, y))
    click(window, *sheet_point(window, vid, 90, 50), SHIFT)  # a fourth point instead of placing the view
    assert len(window.drawing["views"]) == 1 and len(window.tool.points) == 4
    click(window, *sheet_point(window, vid, 50, 90))
    views = window.drawing["views"]
    assert len(views) == 2, window.statusBar().currentMessage()
    assert views[-1]["kind"] == "section" and len(views[-1]["section"]["path"]) == 4


def test_auxiliary_form_has_the_rotate_to_horizontal_option(qapp, window):
    vid = add_view(window, "front")
    result = window.run("view_auxiliary_add", {"parent_id": vid, "p1": [-50, -5], "p2": [0, 45]})
    assert result.ok, result.message
    aux_id = result.data["view_id"]
    window.select_owner(f"view:{aux_id}")
    pump(qapp)
    box = window.properties.fields["aux_horizontal"]
    assert box.text() == "旋轉到水平" and not box.isChecked()  # a new auxiliary view is drawn tilted
    box.click()
    pump(qapp)
    assert view_of(window, aux_id)["aux"]["horizontal"] is True
