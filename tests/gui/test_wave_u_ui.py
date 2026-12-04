"""Wave U in the real app: the 鈑金 tab, the base flange wizard, edge flange / sketched bend forms, the flat
pattern toggle, the 平板型式 tree item and the DXF export."""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_sketch  # noqa: E402
from shincad.core.sheetmetal_commands import is_flat  # noqa: E402
from shincad.core.sheetmetal_features import flat_pattern_for_part  # noqa: E402
from shincad.gui import file_ui, icons  # noqa: E402
from shincad.gui.feature_tree import KIND_FLAT, KIND_ROLE, feature_icon_name, type_label  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.property_panel import ReferenceBox  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel import sheetmetal as sm  # noqa: E402
from shincad.kernel.references import edge_reference  # noqa: E402
from shincad.kernel.topology import list_edges  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402

T, R, K = 1.5, 2.0, 0.4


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
    yield win
    win.sketch_editor.shutdown()
    monkeypatch.setattr(file_ui, "_ask_save", lambda parent, name: file_ui.DISCARD)
    win.close()
    _pump(qapp)


def _part(window):
    return window.controller.part


def _add(window, type_name, params):
    result = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": type_name, "params": params}
    )
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _edge_ref(window, **where):
    shape = _part(window).shape
    for e in list_edges(shape):
        c = dict(zip("xyz", e.center))
        if e.curve_type == "line" and all(abs(c[k] - v) < 1e-6 for k, v in where.items()):
            return {"kind": "edge", "selector": edge_reference(shape, e.index)}, e.index
    raise AssertionError(where)


@pytest.fixture
def plate(window, qapp):
    """A 100 x 60 sheet metal plate with the 鈑金 parameters, built through commands."""
    _add(window, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K})
    sketch_id = add_sketch(window.controller)  # the helper's rectangle is 40 x 30
    window.sketch_id = sketch_id
    _add(window, "base_flange", {"sketch": sketch_id})
    _pump(qapp)
    return window


# -- tab, icons, enabling ----------------------------------------------------------------------------


def test_sheet_metal_tab_buttons_icons_and_labels(window):
    names = [a.text() for a in window.command_manager.actions_in("鈑金")]
    assert names == [
        "基材凸緣", "邊線凸緣", "斜接凸緣", "摺邊", "繪製的彎折", "閉合角落",
        "自訂輪廓凸緣", "百葉窗", "凸點", "壓筋", "抽牙孔", "卡榫", "自訂成形工具", "轉換為鈑金", "展開", "摺疊",  # wave AJ, AR
        "展平", "匯出展平圖樣", "鈑金參數",
    ]
    for name in ("sheet_metal", "base_flange", "edge_flange", "miter_flange", "hem", "closed_corner", "sketched_bend", "flatten", "flat_dxf"):
        assert name in icons.available_icons() and not icons.icon(name).isNull()
    for action in window.sheetmetal.actions():
        assert not action.icon().isNull() and action.toolTip()
    assert feature_icon_name("base_flange") == "base_flange" and feature_icon_name("sheet_metal") == "sheet_metal"
    assert feature_icon_name("edge_flange") == "edge_flange" and feature_icon_name("sketched_bend") == "sketched_bend"
    assert type_label("edge_flange", {}) == "邊線凸緣" and type_label("sheet_metal", {}) == "鈑金"
    insert_menu = next(a.menu() for a in window.menuBar().actions() if a.text().replace("&", "").startswith("插入"))
    assert "鈑金" in [a.text() for a in insert_menu.actions()]


def test_buttons_follow_the_document_state(window, qapp):
    sm_tools = window.sheetmetal
    assert sm_tools.sheet_metal_action.isEnabled()
    assert not any(a.isEnabled() for a in (
        sm_tools.base_flange_action, sm_tools.edge_flange_action, sm_tools.sketched_bend_action,
        sm_tools.flatten_action, sm_tools.export_action))
    sketch_id = add_sketch(window.controller)
    window.feature_tree.select_feature(sketch_id)
    _pump(qapp)
    assert sm_tools.base_flange_action.isEnabled() and not sm_tools.edge_flange_action.isEnabled()
    _add(window, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K})
    _add(window, "base_flange", {"sketch": sketch_id})
    window.feature_tree.select_feature(sketch_id)
    _pump(qapp)
    assert not sm_tools.base_flange_action.isEnabled()  # the base flange is the first and only one
    assert sm_tools.edge_flange_action.isEnabled() and sm_tools.sketched_bend_action.isEnabled()
    assert sm_tools.flatten_action.isEnabled() and sm_tools.export_action.isEnabled()


# -- base flange wizard ---------------------------------------------------------------------------------


def test_base_flange_asks_for_the_sheet_parameters_first_then_the_flange(window, qapp):
    sketch_id = add_sketch(window.controller)
    window.feature_tree.select_feature(sketch_id)
    _pump(qapp)
    panel = window.property_panel
    assert window.sheetmetal.insert_base_flange()
    assert panel.mode == "new" and panel._type_name == "sheet_metal"
    assert set(panel.field_keys()) >= {"thickness", "bend_radius", "k_factor", "relief_type", "relief_ratio"}
    panel.set_field("thickness", "2")
    panel.set_field("bend_radius", "3")
    assert panel.apply(), panel.error_label.text()
    _pump(qapp)
    assert panel.mode == "new" and panel._type_name == "base_flange"  # the second form opens by itself
    assert panel._fields["sketch"].read() == sketch_id  # the selected sketch is already filled in
    assert panel.apply(), panel.error_label.text()
    _pump(qapp)
    types = [f.type for f in _part(window).features]
    assert types == ["sketch", "sheet_metal", "base_flange"]
    assert measure_volume(_part(window).shape).value == pytest.approx(40 * 30 * 2)
    assert float(_part(window).features[1].params["thickness"]) == 2.0


def test_cancelling_the_sheet_parameter_form_drops_the_pending_flange(window, qapp):
    sketch_id = add_sketch(window.controller)
    window.feature_tree.select_feature(sketch_id)
    assert window.sheetmetal.insert_base_flange()
    window.property_panel.cancel()
    _pump(qapp, 6)
    assert window.sheetmetal._pending is None and window.property_panel.mode == "idle"
    assert [f.type for f in _part(window).features] == ["sketch"]
    # with the parameters present the flange form opens straight away
    _add(window, "sheet_metal", {"thickness": T, "bend_radius": R, "k_factor": K})
    window.feature_tree.select_feature(sketch_id)
    assert window.sheetmetal.insert_base_flange()
    assert window.property_panel._type_name == "base_flange"
    window.property_panel.cancel()


def test_base_flange_needs_a_selected_sketch(window, qapp):
    assert not window.sheetmetal.insert_base_flange()
    assert "草圖" in window.statusBar().currentMessage()
    assert window.property_panel.mode == "idle"


def test_sheet_parameters_can_be_edited_later(plate, qapp):
    window = plate
    assert window.sheetmetal.edit_sheet_parameters()
    panel = window.property_panel
    assert panel.mode == "edit" and panel._type_name == "sheet_metal"
    panel.set_field("thickness", "3")
    assert panel.apply(), panel.error_label.text()
    box = _part(window).shape.BoundingBox()
    assert box.zmax - box.zmin == pytest.approx(3.0)


# -- edge flange / sketched bend forms -------------------------------------------------------------------


def test_edge_flange_form_takes_the_selected_edge_and_builds(plate, qapp):
    window = plate
    _ref, index = _edge_ref(window, x=40, z=T)
    window.selection.set([Pick("edge", index)])
    _pump(qapp)
    assert window.sheetmetal.insert_edge_flange()
    panel = window.property_panel
    assert panel._type_name == "edge_flange" and "edge" in panel.field_keys()
    assert isinstance(panel.field_widget("edge"), ReferenceBox) and panel.reference_box("edge").value() is not None
    assert panel.field_widget("length").text() == "20"
    panel.set_field("length", "15")
    panel.set_field("position", "bend_outside")
    assert panel.apply(), panel.error_label.text()
    feature = _part(window).features[-1]
    assert feature.type == "edge_flange" and feature.params["position"] == "bend_outside"
    assert feature.name.startswith("邊線凸緣")
    assert _part(window).statuses[feature.id].state == "ok"
    assert _part(window).shape.BoundingBox().zmax > 14  # the flange rises above the plate
    assert len(flat_pattern_for_part(_part(window)).bends) == 1


def test_edge_flange_form_reports_a_wrong_edge_inline(plate, qapp):
    window = plate
    ref, _index = _edge_ref(window, x=20, y=0, z=T)  # a long edge along x: not an end edge of the sheet's thin face
    assert window.sheetmetal.insert_edge_flange()
    panel = window.property_panel
    panel.reference_box("edge").set_value(ref)
    panel.set_field("length", "1")
    assert not panel.apply()
    assert panel.error_label.text()
    panel.cancel()


def test_sketched_bend_form(plate, qapp):
    window = plate
    from shincad.kernel.references import face_reference
    from shincad.kernel.topology import list_faces

    shape = _part(window).shape
    top = next(f for f in list_faces(shape) if f.normal == pytest.approx((0, 0, 1)))
    sketch = Sketch(SketchPlane.named("top"))
    sid = _add(window, "sketch", {
        "sketch": sketch.to_dict(), "face_ref": {"kind": "face", "selector": face_reference(shape, top.index)},
    })
    plane = _part(window).resolved[sid]["plane"]
    o, xd, yd = plane["origin"], plane["x_dir"], plane["y_dir"]

    def uv(p):
        rel = [p[i] - o[i] for i in range(3)]
        return sum(a * b for a, b in zip(rel, xd)), sum(a * b for a, b in zip(rel, yd))

    sketch = Sketch(SketchPlane(tuple(o), tuple(xd), tuple(yd)))
    a, b = sketch.add_point(*uv((15, 0, T))), sketch.add_point(*uv((15, 30, T)))
    sketch.add_line(a, b)
    assert window.controller.execute("feature_edit", {
        "part_id": window.controller.part_id, "feature_id": sid, "params": {"sketch": sketch.to_dict()},
    }).ok
    window.feature_tree.select_feature(sid)
    _pump(qapp)
    assert window.sheetmetal.insert_sketched_bend()
    panel = window.property_panel
    assert panel._type_name == "sketched_bend"
    panel.set_field("angle", "90")
    assert panel.apply(), panel.error_label.text()
    assert _part(window).features[-1].type == "sketched_bend"
    assert _part(window).shape.BoundingBox().zmax > 20
    assert max(flat_pattern_for_part(_part(window)).bounding_box) == pytest.approx(40.0, abs=1e-5)


# -- flat pattern ------------------------------------------------------------------------------------------


def test_flat_pattern_item_toggle_and_view(plate, qapp):
    window = plate
    ref, _index = _edge_ref(window, x=40, z=T)
    _add(window, "edge_flange", {"edge": ref, "length": 12})
    _pump(qapp)
    labels = window.feature_tree.labels()
    assert labels[-1] == "平板型式"
    item = window.feature_tree.topLevelItem(0).child(window.feature_tree.topLevelItem(0).childCount() - 1)
    assert item.data(0, KIND_ROLE) == KIND_FLAT
    folded = _part(window).shape
    assert window.controller.display_shape is folded
    window.feature_tree.flat_pattern_requested.emit()  # a double-click on the item
    _pump(qapp)
    assert is_flat(window.controller.document) and window.controller.flat_mode
    assert window.sheetmetal.flatten_action.isChecked()
    assert window.feature_tree.labels()[-1] == "平板型式（已展平）"
    flat_shape = window.controller.display_shape
    box = flat_shape.BoundingBox()
    assert box.zmax - box.zmin == pytest.approx(T, abs=1e-6)  # a plate, one sheet thick
    length = 40 - (R + T) + sm.bend_allowance(R, T, K, 90) + 12 - (R + T)
    assert max(box.xlen, box.ylen) == pytest.approx(length, abs=1e-5)
    assert window.viewport.scene.model_bounds() is not None
    assert window.controller.part.shape is folded  # the part itself is untouched
    assert not window.sheetmetal.base_flange_action.isEnabled()
    window.sheetmetal.flatten_action.trigger()  # the button folds it again
    _pump(qapp)
    assert not window.controller.flat_mode and window.controller.display_shape is folded
    assert not window.sheetmetal.flatten_action.isChecked()
    assert window.feature_tree.labels()[-1] == "平板型式"


def test_flat_view_is_dropped_for_a_form_and_for_a_new_document(plate, qapp):
    window = plate
    ref, _index = _edge_ref(window, x=40, z=T)
    flange_id = _add(window, "edge_flange", {"edge": ref, "length": 12})
    window.sheetmetal.toggle_flat(True)
    _pump(qapp)
    assert window.controller.flat_mode
    flat_shape = window.controller.display_shape
    assert window.property_panel.edit_feature(flange_id)  # a form shows the part folded as it was before the feature
    folded_before = window.controller.display_shape
    assert folded_before is not flat_shape and folded_before is _part(window).shape_before(flange_id)
    window.property_panel.cancel()
    assert window.controller.display_shape is flat_shape  # back to the flat pattern once the form is closed
    window.controller.new()
    _pump(qapp)
    assert not window.controller.flat_mode and not window.sheetmetal.flatten_action.isChecked()


def test_flat_pattern_menu_of_the_tree_item(plate, qapp):
    window = plate
    tree = window.feature_tree
    root = tree.topLevelItem(0)
    item = root.child(root.childCount() - 1)
    menu = tree.build_context_menu(item)
    assert [a.text() for a in menu.actions()] == ["展平", "匯出展平圖樣為 DXF…"]
    window.sheetmetal.toggle_flat(True)
    _pump(qapp)
    root = tree.topLevelItem(0)
    menu = tree.build_context_menu(root.child(root.childCount() - 1))
    assert [a.text() for a in menu.actions()][0] == "摺疊"


def test_dxf_export_button_writes_a_file_with_the_bend_notes(plate, qapp, tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    window = plate
    ref, _index = _edge_ref(window, x=40, z=T)
    _add(window, "edge_flange", {"edge": ref, "length": 12})
    target = tmp_path / "flat"
    window.sheetmetal.ask_save_path = lambda name: str(target)
    assert window.sheetmetal.export_action.isEnabled()
    assert window.sheetmetal.export_dxf()
    path = tmp_path / "flat.dxf"
    assert path.is_file() and window.sheetmetal.last_export["bends"] == 1
    msp = ezdxf.readfile(path).modelspace()
    assert [e.dxf.text for e in msp.query("TEXT")] == ["上 90° R2"]
    window.sheetmetal.ask_save_path = lambda name: None
    assert not window.sheetmetal.export_dxf()  # the dialog was cancelled


def test_flatten_is_refused_for_a_part_without_sheet_metal(window, qapp):
    assert not window.sheetmetal.toggle_flat(True)
    assert not window.controller.flat_mode
    assert "鈑金" in window.statusBar().currentMessage()
