"""連接點 / 佈線點 in the part window: 插入 → 電氣佈線, selection box, pins field."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.topology import list_faces  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def window(qapp, monkeypatch):
    win = MainWindow()
    win.show()
    _pump(qapp, 5)
    win.sketch_editor.confirm_discard = lambda: True
    sketch_id = add_sketch(win.controller)
    add_extrude(win.controller, sketch_id, 10)
    _pump(qapp)
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


def _menu(window, *path: str):
    menu = None
    for action in window.menuBar().actions():
        if action.text() == path[0]:
            menu = action.menu()
    for name in path[1:]:
        menu = next(a for a in menu.actions() if a.text() == name).menu()
    return menu


def test_insert_menu_has_the_routing_submenu(window):
    assert [a.text() for a in _menu(window, "插入", "電氣佈線").actions()] == ["連接點", "佈線點"]


def test_create_a_connection_point_on_a_face_with_pins(window, qapp):
    top = next(f.index for f in list_faces(window.controller.part.shape) if f.normal and f.normal[2] > 0.9)
    window.picker.click(Pick("face", top))
    window.cpoint_action.trigger()
    panel = window.property_panel
    assert panel.mode == "new" and "連接點" in panel.title_label.text()
    assert panel.reference_box("source").value()["kind"] == "face"
    panel.set_field("pins", ["1", "2"])
    panel.set_field("stub", 12)
    assert panel.apply()
    part = window.controller.part
    feature = part.features[-1]
    assert feature.type == "cpoint"
    data = part.resolved[feature.id]
    assert data["kind"] == "cpoint" and data["pins"] == ["1", "2"] and data["stub"] == 12
    assert data["direction"] == pytest.approx([0, 0, 1])


def test_create_a_routing_point_from_a_face(window, qapp):
    top = next(f.index for f in list_faces(window.controller.part.shape) if f.normal and f.normal[2] > 0.9)
    window.picker.click(Pick("face", top))
    window.rpoint_action.trigger()
    panel = window.property_panel
    panel.set_field("inner_diameter", 8)
    assert panel.apply()
    part = window.controller.part
    assert part.features[-1].type == "rpoint"
    assert part.resolved[part.features[-1].id]["inner_diameter"] == 8
