"""Wave N in the drawing window (real Qt platform): model items, following the model, 懸置 dimensions."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "drawing"))

from drawing_helpers import make_dimensioned_plate, make_featured_plate  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from shincad.core.fileio import load_document, save_document  # noqa: E402
from shincad.core.session import Session  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.drawing.window import DrawingWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(qapp, n: int = 4) -> None:
    for _ in range(n):
        qapp.processEvents()


@pytest.fixture
def plate(tmp_path):
    return make_featured_plate(tmp_path / "plate.shcad")


@pytest.fixture
def window(qapp, plate, monkeypatch):
    win = DrawingWindow()
    win.controller.new(str(plate))
    win.show()
    pump(qapp, 5)
    yield win
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    pump(qapp)


def edit_part(path, action):
    document = load_document(path)
    action(Session(document), document.parts[0])
    save_document(document, path)
    info = path.stat()
    os.utime(path, (info.st_atime + 5, info.st_mtime + 5))


def tree_texts(win) -> list[str]:
    out: list[str] = []

    def walk(item):
        out.append(item.text(0))
        for i in range(item.childCount()):
            walk(item.child(i))

    walk(win.tree.topLevelItem(0))
    return out


def test_model_items_button_imports_hole_fillet_and_chamfer_callouts(qapp, window):
    assert window.run("view_standard_add", {}).ok
    window.import_model_items()
    pump(qapp)
    texts = {p.text for p in window.render.prims if p.kind == "text" and p.layer == "DIMENSIONS"}
    assert {"4X Ø6 通孔", "R5", "C2"} <= texts
    assert any("標註尺寸" in t and "4X Ø6 通孔" in t for t in tree_texts(window))
    assert not window.render.dangling


def test_rebuild_follows_a_changed_part_and_the_window_flags_dangling_dimensions(qapp, window, plate):
    assert window.run("view_standard_add", {}).ok
    window.import_model_items()

    def change(session, part):
        hole = next(f for f in part.features if f.type == "hole")
        assert session.execute("feature_edit", {"part_id": part.id, "feature_id": hole.id, "params": {**hole.params, "diameter": 9.0}}).ok
        chamfer = next(f for f in part.features if f.type == "chamfer")
        assert session.execute("feature_delete", {"part_id": part.id, "feature_id": chamfer.id}).ok

    edit_part(plate, change)
    window.rebuild()
    pump(qapp)
    texts = {p.text for p in window.render.prims if p.kind == "text"}
    assert "4X Ø9 通孔" in texts
    chamfer = next(d for d in window.drawing["dimensions"] if d["ref"].get("callout") == "chamfer")
    owner = f"dim:{chamfer['id']}"
    assert owner in window.render.dangling
    # the olive primitives carry the reason as their tooltip, and the status bar and the tree mention it
    assert "懸置" in window.statusBar().currentMessage()
    assert any("（懸置）" in t for t in tree_texts(window))
    group_items = window.scene.owner_groups[(chamfer["view"], owner)].childItems()
    assert group_items and all("懸置" in item.toolTip() for item in group_items)
    window.select_owner(owner)
    pump(qapp)
    assert "dangling" in window.properties.fields
    assert "reattach" not in window.properties.fields  # a model item: delete it or import again instead
    window.import_model_items()
    pump(qapp)
    assert not window.render.dangling and not any("（懸置）" in t for t in tree_texts(window))


def test_manual_dimension_follows_and_can_be_reattached_from_the_property_panel(qapp, tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    win = DrawingWindow()
    try:
        win.controller.new(str(plate))
        win.show()
        pump(qapp, 4)
        view_id = win.run("view_add", {"orientation": "top"}).data["view_id"]
        dim_id = win.run("dimension_add", {"view_id": view_id, "type": "horizontal", "pts": [[-50, -30], [50, -30]]}).data["dimension_id"]
        make_dimensioned_plate(plate, width=130.0)
        info = plate.stat()
        os.utime(plate, (info.st_atime + 5, info.st_mtime + 5))
        win.rebuild()
        pump(qapp)
        assert any(p.kind == "text" and p.text == "130" for p in win.render.prims)

        def fillet(session, part):
            from shincad.kernel import references as refs
            from shincad.kernel.topology import list_edges

            edges = [
                e for e in list_edges(part.shape)
                if e.curve_type == "line" and e.direction and abs(abs(e.direction[2]) - 1) < 1e-6 and len(e.face_indices) == 2
                and min(abs(e.center[0]), abs(e.center[0] - 130)) < 1e-6 and min(abs(e.center[1]), abs(e.center[1] - 60)) < 1e-6
            ]
            assert session.execute("feature_add", {
                "part_id": part.id, "type": "fillet",
                "params": {"edges": [{"kind": "edge", "selector": refs.edge_reference(part.shape, e.index)} for e in edges], "radius": 4.0},
            }).ok

        edit_part(plate, fillet)
        win.rebuild()
        pump(qapp)
        assert f"dim:{dim_id}" in win.render.dangling
        win.select_owner(f"dim:{dim_id}")
        pump(qapp)
        button = win.properties.fields["reattach"]
        assert isinstance(button, QPushButton)
        win.statusBar().clearMessage()
        button.click()  # nothing lies at the old corners any more: the command reports it and the dimension stays
        pump(qapp)
        assert f"dim:{dim_id}" in win.render.dangling
        assert win.run("dimension_reattach", {"dimension_id": dim_id, "pts": [[-61, -30], [61, -30]]}).ok
        pump(qapp)
        assert not win.render.dangling
    finally:
        win.deleteLater()


def test_exploded_option_in_the_view_property_form(qapp, tmp_path):
    from drawing_helpers import make_assembly_file

    from shincad.assembly.fileio import load_assembly, save_assembly

    path = make_assembly_file(tmp_path)
    document = load_assembly(path)
    assert Session(document).execute("explode_step_add", {"components": ["comp2", "comp3"], "direction": {"axis": "z"}, "distance": 40}).ok
    save_assembly(document, path)
    win = DrawingWindow()
    try:
        win.controller.new(str(path))
        win.show()
        assert win.run("view_standard_add", {"with_iso": False}).ok
        front = next(v for v in win.drawing["views"] if v.get("name") == "前視")
        win.select_owner(f"view:{front['id']}")
        pump(qapp)
        box = win.properties.fields["exploded"]
        before = win.render.view_boxes[front["id"]]
        box.click()
        pump(qapp)
        after = win.render.view_boxes[front["id"]]
        assert next(v for v in win.drawing["views"] if v["id"] == front["id"])["exploded"] is True
        assert after[3] - after[1] > before[3] - before[1] + 10
    finally:
        win.deleteLater()
