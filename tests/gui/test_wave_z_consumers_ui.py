"""Wave Z consumers in their windows (real Qt platform): the assembly tree's 組態 menu and the drawing view's 零件組態 box."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drawing"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from assembly_helpers import make_part_file  # noqa: E402
from shincad.core.fileio import load_document, save_document  # noqa: E402
from shincad.core.session import Session  # noqa: E402
from shincad.drawing.model import item_by_id  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.assembly import window as window_module  # noqa: E402
from shincad.gui.assembly.window import AssemblyWindow  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def post(tmp_path):
    path = make_part_file(tmp_path / "post.shcad", cylinders=[(0, 0, 4, 20)], name="post")
    document = load_document(path)
    session = Session(document)
    part = document.parts[0]
    extrude = next(f.id for f in part.features if f.type == "extrude")
    assert session.execute("config_add", {"part_id": part.id, "name": "長"}).ok
    assert session.execute(
        "config_set_value", {"part_id": part.id, "config": "長", "kind": "feature_param", "feature_id": extrude, "key": "depth", "value": 40}
    ).ok
    save_document(document, path)
    return path


def test_the_assembly_tree_menu_picks_a_part_configuration(qapp, post, monkeypatch):
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.show()
    pump(qapp, 5)
    try:
        monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(post))
        assert win.insert_component()
        pump(qapp)
        component = win.controller.assembly.components[0].id
        menu = win.tree.build_menu("component", component)
        submenu = next(a.menu() for a in menu.actions() if a.text() == "組態")
        assert [a.text() for a in submenu.actions()] == ["零件檔存檔時的組態", "預設", "長"]
        next(a for a in submenu.actions() if a.text() == "長").trigger()
        pump(qapp)
        assert win.controller.assembly.component(component).config == "長"
        assert any("<長>" in text for text in win.tree.labels())
        submenu = next(a.menu() for a in win.tree.build_menu("component", component).actions() if a.text() == "組態")
        assert [a.text() for a in submenu.actions() if a.isChecked()] == ["長"]
        shape, _ = window_module.library.load(post, "長")
        box = shape.BoundingBox()
        assert box.zmax - box.zmin == pytest.approx(40, abs=0.05)
    finally:
        monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
        win.close()
        pump(qapp)


def test_a_part_with_one_configuration_has_no_configuration_menu(qapp, tmp_path, monkeypatch):
    plain = make_part_file(tmp_path / "plain.shcad", cylinders=[(0, 0, 4, 20)], name="plain")
    win = AssemblyWindow()
    win._stale_check_enabled = False
    win.show()
    pump(qapp, 5)
    try:
        monkeypatch.setattr(window_module, "_pick_part_path", lambda parent: str(plain))
        assert win.insert_component()
        component = win.controller.assembly.components[0].id
        assert "組態" not in [a.text() for a in win.tree.build_menu("component", component).actions()]
    finally:
        monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
        win.close()
        pump(qapp)


def test_the_drawing_view_form_picks_a_part_configuration(qapp, post, monkeypatch):
    win = DrawingWindow()
    win.controller.new(str(post))
    win.show()
    pump(qapp, 5)
    try:
        view_id = win.run("view_add", {"orientation": "front", "position": [150, 150], "scale": 1}).data["view_id"]
        pump(qapp)
        win.properties.set_selection("view", view_id)
        box = win.properties.fields["configuration"]
        assert [box.itemText(i) for i in range(box.count())] == ["零件檔存檔時的組態", "預設", "長"]
        box.setCurrentIndex(box.findData("長"))
        box.activated.emit(box.currentIndex())
        pump(qapp)
        assert item_by_id(win.drawing, "views", view_id)["configuration"] == "長"
        assert win.properties.fields["configuration"].currentData() == "長"
    finally:
        monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
        win.close()
        pump(qapp)
