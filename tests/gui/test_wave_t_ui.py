"""Wave T in the real app: fillet kinds, guided / twisted sweeps, lofts with guides and tangency, curve and
sketch driven patterns, holes on a cylinder and the revolve axis list."""

from __future__ import annotations

import math

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui, icons  # noqa: E402
from shincad.gui.feature_tree import feature_icon_name, type_label  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.property_panel import ReferenceBox  # noqa: E402
from shincad.gui.selection import Pick  # noqa: E402
from shincad.kernel.references import edge_reference, face_reference  # noqa: E402
from shincad.kernel.topology import list_edges, list_faces  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402

H = 10.0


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


@pytest.fixture
def block(window, qapp):
    sketch_id = add_sketch(window.controller)
    window.extrude_id = add_extrude(window.controller, sketch_id, H)
    _pump(qapp)
    return window


def _part(window):
    return window.controller.part


def _volume(window) -> float:
    return measure_volume(_part(window).shape).value


def _add(window, type_name, params):
    result = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": type_name, "params": params}
    )
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _sketch_feature(window, sketch: Sketch) -> str:
    return _add(window, "sketch", {"sketch": sketch.to_dict()})


def _edge_ref(window, x=None, y=None, z=None):
    shape = _part(window).shape
    for e in list_edges(shape):
        if all(w is None or abs(e.center[i] - w) < 1e-6 for i, w in enumerate((x, y, z))):
            return {"kind": "edge", "selector": edge_reference(shape, e.index)}
    raise AssertionError((x, y, z))


def _face_ref(window, x=None, y=None, z=None):
    shape = _part(window).shape
    for f in list_faces(shape):
        if all(w is None or abs(f.center[i] - w) < 1e-6 for i, w in enumerate((x, y, z))):
            return {"kind": "face", "selector": face_reference(shape, f.index)}
    raise AssertionError((x, y, z))


# -- buttons and icons ---------------------------------------------------------------------------------


def test_new_pattern_buttons_icons_and_labels(window, qapp):
    names = [a.text() for a in window.command_manager.actions_in("特徵")]
    for text in ("曲線導出複製排列", "草圖導出複製排列"):
        assert text in names
    for name in ("pattern_curve", "pattern_sketch"):
        assert name in icons.available_icons() and not icons.icon(name).isNull()
    assert feature_icon_name("curve_pattern") == "pattern_curve"
    assert feature_icon_name("sketch_pattern") == "pattern_sketch"
    assert type_label("curve_pattern", {}) == "曲線導出複製排列"
    assert not window.curve_pattern_action.isEnabled()  # needs a solid first
    sketch_id = add_sketch(window.controller)
    add_extrude(window.controller, sketch_id, H)
    _pump(qapp)
    assert window.curve_pattern_action.isEnabled() and window.sketch_pattern_action.isEnabled()


# -- fillet kinds ----------------------------------------------------------------------------------------


def test_fillet_form_switches_fields_with_the_kind_and_builds_a_variable_fillet(block, qapp):
    window = block
    panel = window.property_panel
    assert window.insert_fillet()
    visible = set(panel.visible_field_keys())
    assert {"edges", "faces", "radius"} <= visible and not {"radii", "faces2", "center_face"} & visible
    panel.set_field("fillet_type", "variable")
    visible = set(panel.visible_field_keys())
    assert {"edges", "radii", "reverse"} <= visible and "radius" not in visible
    panel.set_field("fillet_type", "face")
    assert {"faces", "faces2", "radius"} <= set(panel.visible_field_keys())
    panel.set_field("fillet_type", "full")
    assert {"faces", "center_face"} <= set(panel.visible_field_keys())
    panel.set_field("fillet_type", "variable")
    panel.reference_box("edges").set_value([_edge_ref(window, x=20.0, y=0.0, z=H)])
    panel.set_field("radii", [1, 3])
    box = A_B_H = 40.0 * 30.0 * H
    assert panel.apply(), panel.error_label.text()
    feature = _part(window).features[-1]
    assert feature.type == "fillet" and feature.params["fillet_type"] == "variable" and feature.params["radii"] == [1, 3]
    assert box - _volume(window) == pytest.approx((1 - math.pi / 4) * 40 * 13 / 3, rel=0.03)
    # edit: the radii come back in the text field and a bad count is reported inline
    assert panel.edit_feature(feature.id)
    panel.set_field("radii", [1, 2, 3])
    assert not panel.apply()
    assert "2 個半徑" in panel.error_label.text()
    assert A_B_H


def test_fillet_radii_text_is_parsed_and_face_fillet_builds(block, qapp):
    window = block
    panel = window.property_panel
    assert window.insert_fillet()
    panel.set_field("fillet_type", "variable")
    edit = panel.field_widget("radii")
    edit.setText("1, 2.5，3")
    assert panel._fields["radii"].read() == [1, 2.5, 3]
    edit.setText("")
    assert panel.cancel() is None
    assert window.insert_fillet()
    panel.set_field("fillet_type", "face")
    panel.reference_box("faces").set_value([_face_ref(window, z=H)])
    panel.reference_box("faces2").set_value([_face_ref(window, y=0.0)])
    panel.set_field("radius", 2)
    assert panel.apply(), panel.error_label.text()
    assert 40 * 30 * H - _volume(window) == pytest.approx((1 - math.pi / 4) * 4.0 * 40.0, rel=1e-4)


def test_full_round_form_on_a_wall(window, qapp):
    sk = Sketch(SketchPlane.named("top"))
    sk.add_rectangle(0, 0, 40, 6)
    sketch_id = _sketch_feature(window, sk)
    _add(window, "extrude", {"sketch": sketch_id, "depth": 20})
    _pump(qapp)
    panel = window.property_panel
    assert window.insert_fillet()
    panel.set_field("fillet_type", "full")
    panel.reference_box("faces").set_value([_face_ref(window, y=0.0), _face_ref(window, y=6.0)])
    panel.reference_box("center_face").set_value(_face_ref(window, z=20.0))
    assert panel.apply(), panel.error_label.text()
    assert _volume(window) == pytest.approx(40.0 * (6.0 * 20.0 - (1.0 - math.pi / 4.0) * 9.0 * 2.0), rel=1e-4)


# -- sweep and loft forms -----------------------------------------------------------------------------------


def _cone_sketches(window):
    profile = Sketch(SketchPlane.named("top"))
    profile.add_circle_xy(0, 0, 5)
    path = Sketch(SketchPlane.named("front"))
    path.add_line_xy(0, 0, 0, 20)
    guide = Sketch(SketchPlane.named("front"))
    guide.add_line_xy(5, 0, 10, 20)
    return _sketch_feature(window, profile), _sketch_feature(window, path), _sketch_feature(window, guide)


def test_sweep_form_guides_twist_and_thin_fields(window, qapp):
    profile, path, guide = _cone_sketches(window)
    _pump(qapp)
    window.feature_tree.select_feature(profile)
    assert window.insert_sweep("add")
    panel = window.property_panel
    visible = set(panel.visible_field_keys())
    assert "guides" in visible and not {"twist_angle", "thin_thickness"} & visible
    panel.reference_box("path").set_value({"kind": "sketch", "feature": path})
    panel.reference_box("guides").set_value([{"kind": "sketch", "feature": guide}])
    panel.set_field("orientation", "twist")
    assert "twist_angle" in panel.visible_field_keys()
    panel.set_field("twist_angle", 0)
    panel.set_field("thin", True)
    assert {"thin_thickness", "thin_side"} <= set(panel.visible_field_keys())
    panel.set_field("thin", False)
    assert panel.apply(), panel.error_label.text()
    feature = _part(window).features[-1]
    assert feature.params["guides"] == [guide]
    assert _volume(window) == pytest.approx(math.pi * 20.0 / 3.0 * (25.0 + 50.0 + 100.0), rel=1e-4)
    # the guide sketch is consumed like the profile and path
    assert guide not in window.viewport_sync.wire_sketch_ids()
    assert panel.edit_feature(feature.id)
    assert [r["feature"] for r in panel.reference_box("guides").refs()] == [guide]


def test_loft_form_tangency_fields_and_a_normal_start(window, qapp):
    def square(half, z):
        sketch = Sketch(SketchPlane.from_dict({"origin": [0, 0, z], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}))
        sketch.add_rectangle(-half, -half, half, half)
        return _sketch_feature(window, sketch)

    a, b = square(5, 0), square(10, 20)
    _pump(qapp)
    assert window.insert_loft("add")
    panel = window.property_panel
    assert "guides" in panel.visible_field_keys()
    assert not {"start_length", "start_direction", "start_faces"} & set(panel.visible_field_keys())
    panel.reference_box("profiles").set_value([{"kind": "sketch", "feature": a}, {"kind": "sketch", "feature": b}])
    panel.set_field("start_tangency", "direction")
    assert {"start_direction", "start_length"} <= set(panel.visible_field_keys())
    panel.set_field("start_tangency", "face")
    assert {"start_faces", "start_length"} <= set(panel.visible_field_keys())
    assert "start_direction" not in panel.visible_field_keys()
    panel.set_field("start_tangency", "normal")
    panel.set_field("end_tangency", "normal")
    assert panel.apply(), panel.error_label.text()
    feature = _part(window).features[-1]
    assert feature.params["start_tangency"] == "normal"
    assert _volume(window) > 20.0 / 3.0 * (100.0 + 200.0 + 400.0)
    # the direction vector field takes x, y, z text
    assert panel.edit_feature(feature.id)
    panel.set_field("start_tangency", "direction")
    panel.field_widget("start_direction").setText("1, 0, 1")
    assert panel._fields["start_direction"].read() == [1, 0, 1]


# -- hole on a cylinder -----------------------------------------------------------------------------------------


def test_hole_form_places_a_hole_on_a_cylinder_by_clicking(window, qapp):
    circle = Sketch(SketchPlane.named("top"))
    circle.add_circle_xy(0, 0, 10)
    sketch_id = _sketch_feature(window, circle)
    _add(window, "extrude", {"sketch": sketch_id, "depth": 20})
    _pump(qapp)
    shape = _part(window).shape
    side = next(f for f in list_faces(shape) if f.surface_type == "cylinder")
    panel = window.property_panel
    assert window.insert_hole()
    panel.set_field("end", "blind")
    panel.set_field("depth", 5)
    panel.set_field("diameter", 4)
    assert panel.place_hole_point(side.index, (10.3, 0.0, 10.0))
    assert panel.field_widget("points").edit.toPlainText().count(",") == 2  # x, y, z
    assert panel.reference_box("face").value() is not None
    before = _volume(window)
    assert panel.apply(), panel.error_label.text()
    assert _volume(window) < before - 55.0
    feature = _part(window).features[-1]
    assert len(feature.params["points"][0]) == 3
    assert panel.edit_feature(feature.id)
    assert panel.field_widget("points").edit.toPlainText().count(",") == 2


# -- revolve: any line of the sketch ---------------------------------------------------------------------------------


def test_revolve_form_lists_the_sketch_lines_and_uses_the_chosen_one(window, qapp):
    sketch = Sketch(SketchPlane.named("front"))
    a, b, c, d = (sketch.add_point(*p) for p in ((0, 0), (5, 0), (5, 10), (0, 10)))
    sketch.add_line(a, b)
    sketch.add_line(b, c)
    sketch.add_line(c, d)
    axis_line = sketch.add_line(d, a)
    sketch.add_line_xy(30, 0, 30, 10, construction=True)
    sketch.add_line_xy(40, 0, 40, 10, construction=True)
    sketch_id = _sketch_feature(window, sketch)
    _pump(qapp)
    window.feature_tree.select_feature(sketch_id)
    _pump(qapp)
    assert window.insert_revolve("add")
    panel = window.property_panel
    chooser = panel.field_widget("__axis_line__")
    assert chooser.count() == 1 + 6  # automatic + the 6 lines of the sketch
    assert not panel.apply()  # two construction lines: no automatic axis
    assert "建構線" in panel.error_label.text()
    index = chooser.findData(axis_line)
    assert index > 0
    chooser.setCurrentIndex(index)
    chooser.activated.emit(index)
    assert panel.reference_box("axis").value() == {"kind": "sketch_line", "line": axis_line}
    assert panel.apply(), panel.error_label.text()
    assert _volume(window) == pytest.approx(math.pi * 25.0 * 10.0, rel=1e-6)
    feature = _part(window).features[-1]
    assert feature.params["axis"] == {"kind": "sketch_line", "line": axis_line}
    assert panel.edit_feature(feature.id)
    assert panel.field_widget("__axis_line__").currentData() == axis_line
    panel.field_widget("__axis_line__").activated.emit(0)  # back to automatic
    assert panel.reference_box("axis").value() is None


# -- curve and sketch driven patterns ---------------------------------------------------------------------------


def _drill(window, center, radius=3.0):
    sketch = Sketch(SketchPlane.from_dict({"origin": [0, 0, H], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}))
    sketch.add_circle_xy(*center, radius)
    sketch_id = _sketch_feature(window, sketch)
    return _add(window, "extrude", {"sketch": sketch_id, "depth": H, "mode": "cut", "reverse": True})


def test_curve_pattern_form_builds_a_row_of_holes(block, qapp):
    window = block
    hole = _drill(window, (8, 15))
    one = 40 * 30 * H - _volume(window)
    curve = Sketch(SketchPlane.named("top"))
    curve.add_line_xy(0, 15, 24, 15)
    curve_id = _sketch_feature(window, curve)
    _pump(qapp)
    window.feature_tree.select_feature(curve_id)
    _pump(qapp)
    assert window.insert_curve_pattern()
    panel = window.property_panel
    assert panel.title_label.text() == "新增特徵：曲線導出複製排列"
    assert [r["feature"] for r in panel.reference_box("sketch").refs()] == [curve_id]
    assert "spacing" not in panel.visible_field_keys()
    panel.set_field("equal_spacing", False)
    assert "spacing" in panel.visible_field_keys()
    panel.set_field("equal_spacing", True)
    panel.reference_box("features").set_value([{"kind": "feature", "feature": hole}])
    panel.set_field("count", 4)
    assert panel.apply(), panel.error_label.text()
    feature = _part(window).features[-1]
    assert feature.type == "curve_pattern" and feature.name == "曲線導出複製排列1"
    assert 40 * 30 * H - _volume(window) == pytest.approx(4 * one, rel=1e-6)
    assert curve_id not in window.viewport_sync.wire_sketch_ids()
    assert window.feature_tree.item_for_feature(feature.id).text(0) == "曲線導出複製排列1（曲線導出複製排列）"


def test_sketch_pattern_form_builds_holes_at_the_sketch_points(block, qapp):
    window = block
    hole = _drill(window, (8, 8))
    one = 40 * 30 * H - _volume(window)
    points = Sketch(SketchPlane.named("top"))
    for xy in ((8, 8), (20, 20), (32, 8)):
        points.add_point(*xy)
    points_id = _sketch_feature(window, points)
    _pump(qapp)
    window.feature_tree.select_feature(points_id)
    _pump(qapp)
    assert window.insert_sketch_pattern()
    panel = window.property_panel
    assert [r["feature"] for r in panel.reference_box("sketch").refs()] == [points_id]
    panel.reference_box("features").set_value([{"kind": "feature", "feature": hole}])
    assert "reference_point" not in panel.visible_field_keys()
    panel.set_field("reference", "point")
    assert "reference_point" in panel.visible_field_keys()
    panel.set_field("reference", "centroid")
    assert panel.apply(), panel.error_label.text()
    assert 40 * 30 * H - _volume(window) == pytest.approx(3 * one, rel=1e-6)
