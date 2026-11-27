"""Wave D in the real app: edit-time rollback, patterns, mirror, sweep and loft forms."""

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
from shincad.kernel import references as refs  # noqa: E402
from shincad.kernel.references import face_reference  # noqa: E402
from shincad.kernel.topology import list_edges, list_faces  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.sketch.model import Sketch  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402

A, B, H = 40.0, 30.0, 10.0  # gui_doc_helpers block: 40 x 30, extruded 10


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


def _top_face(window, shape=None) -> int:
    shape = shape if shape is not None else _part(window).shape
    return next(f.index for f in list_faces(shape) if f.normal and f.normal[2] > 0.9 and abs(f.center[2] - H) < 1e-6)


def _add(window, type_name, params):
    result = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": type_name, "params": params}
    )
    assert result.ok, result.message
    assert result.data["state"] == "ok", result.data["message"]
    return result.data["feature_id"]


def _add_hole(window, point=(8.0, 8.0), diameter=4.0):
    shape = _part(window).shape
    ref = {"kind": "face", "selector": face_reference(shape, _top_face(window))}
    return _add(
        window, "hole",
        {"face": ref, "points": [list(point)], "diameter": diameter, "end": "through_all"},
    )


def _sketch_feature(window, sketch: Sketch) -> str:
    return _add(window, "sketch", {"sketch": sketch.to_dict()})


# -- 0b: names -------------------------------------------------------------------------------------------


def test_engine_names_match_what_the_gui_shows(block):
    assert _part(block).features[-1].name == "伸長填料1"
    assert type_label("extrude", {"mode": "cut"}) == "伸長除料"
    assert type_label("sweep", {"mode": "cut"}) == "掃出除料"
    assert type_label("loft", {}) == "疊層拉伸填料"
    assert type_label("linear_pattern", {}) == "線性複製排列"


def test_new_feature_icons_exist_and_map(window):
    for name in ("pattern_linear", "pattern_circular", "mirror", "sweep_boss", "sweep_cut", "loft_boss", "loft_cut"):
        assert name in icons.available_icons()
        assert not icons.icon(name).isNull()
    assert feature_icon_name("sweep", {"mode": "cut"}) == "sweep_cut"
    assert feature_icon_name("loft", {}) == "loft_boss"
    assert feature_icon_name("linear_pattern") == "pattern_linear"
    assert feature_icon_name("circular_pattern") == "pattern_circular"
    assert feature_icon_name("mirror") == "mirror"


def test_command_manager_has_the_wave_d_buttons(window):
    names = [b.defaultAction().text() for b in window.command_manager.buttons("特徵")]
    for text in ("掃出填料", "掃出除料", "疊層拉伸填料", "疊層拉伸除料", "線性複製排列…", "環狀複製排列…", "鏡射…"):
        assert text in names


def test_pattern_buttons_need_a_solid_and_sweep_needs_two_sketches(window, qapp):
    assert not window.linear_pattern_action.isEnabled() and not window.mirror_action.isEnabled()
    assert not window.sweep_boss_action.isEnabled() and not window.loft_boss_action.isEnabled()
    sketch_id = add_sketch(window.controller)
    add_extrude(window.controller, sketch_id, H)
    _pump(qapp)
    assert window.linear_pattern_action.isEnabled() and window.circular_pattern_action.isEnabled()
    assert not window.sweep_boss_action.isEnabled()
    add_sketch(window.controller, "front")
    _pump(qapp)
    assert window.sweep_boss_action.isEnabled() and window.loft_cut_action.isEnabled()


# -- 0a: forms edit at the feature's position -----------------------------------------------------------


def test_editing_a_hole_shows_the_plate_before_the_hole_and_picks_there(block, qapp):
    window = block
    hole = _add_hole(window)
    # a later feature changes the top face the hole was made in
    top_edges = [e.index for e in list_edges(_part(window).shape) if abs(e.center[2] - H) < 1e-6 and e.length > 20]
    ref = {"kind": "edge", "selector": refs.edge_reference(_part(window).shape, top_edges[0])}
    _add(window, "fillet", {"edges": [ref], "radius": 2})
    _pump(qapp)
    final = _part(window).shape
    assert window.controller.display_shape is final

    window.edit_feature(hole)
    _pump(qapp)
    before = _part(window).shape_before(hole)
    controller = window.controller
    assert controller.edit_context == hole
    assert controller.display_shape is before and before is not final
    assert len(before.Faces()) == 6  # the plate without the hole, without the fillet
    # the 3D picker works on the shape shown, and the viewport draws it
    assert window.picker.scene.has(Pick("face", _top_face(window, before)))

    panel = window.property_panel
    window.selection.set([Pick("face", _top_face(window, before))])
    _pump(qapp)
    panel.activate_reference("face")
    _pump(qapp)
    value = panel.reference_box("face").value()
    assert value is not None and value["kind"] == "face"
    # the reference was made on the shape before the hole, so it resolves there
    assert refs.resolve_face_reference(before, value["selector"]) == _top_face(window, before)

    panel.cancel()
    _pump(qapp)
    assert controller.edit_context is None and controller.display_shape is _part(window).shape


def test_editing_a_fillet_highlights_its_edges_on_the_shape_before_it(block, qapp):
    window = block
    shape = _part(window).shape
    edge = next(e for e in list_edges(shape) if abs(e.center[2] - H) < 1e-6 and e.length > 20)
    fillet = _add(
        window, "fillet",
        {"edges": [{"kind": "edge", "selector": refs.edge_reference(shape, edge.index)}], "radius": 2},
    )
    _pump(qapp)
    window.edit_feature(fillet)
    _pump(qapp)
    picks = window.selection.of_kind("edge")
    assert len(picks) == 1
    before = _part(window).shape_before(fillet)
    assert len(before.Edges()) == 12  # the plain block: the fillet has not happened yet at this position
    assert refs.resolve_edge_reference(before, window.property_panel.reference_box("edges").value()[0]["selector"]) == picks[0].index
    window.property_panel.cancel()


def test_the_rolled_back_display_follows_an_edit_and_comes_back(block, qapp):
    window = block
    hole = _add_hole(window)
    window.edit_feature(hole)
    _pump(qapp)
    panel = window.property_panel
    panel.set_field("diameter", 6)
    assert panel.apply()
    _pump(qapp)
    assert window.controller.edit_context == hole  # the form stays open after 套用
    assert window.controller.display_shape is _part(window).shape_before(hole)
    panel.cancel()
    _pump(qapp)
    assert window.controller.display_shape is _part(window).shape
    assert _volume(window) == pytest.approx(A * B * H - math.pi * 9 * H, rel=1e-6)


def test_preview_of_a_middle_feature_shows_the_model_up_to_that_feature(block, qapp):
    window = block
    hole = _add_hole(window)
    top_edge = next(e for e in list_edges(_part(window).shape) if abs(e.center[2] - H) < 1e-6 and e.length > 20)
    _add(
        window, "fillet",
        {"edges": [{"kind": "edge", "selector": refs.edge_reference(_part(window).shape, top_edge.index)}], "radius": 2},
    )
    shape, message = window.controller.preview_feature(
        "hole", {**_part(window).find(hole).params, "diameter": 8}, hole
    )
    assert message == ""
    assert measure_volume(shape).value == pytest.approx(A * B * H - math.pi * 16 * H, rel=1e-6)


# -- patterns ------------------------------------------------------------------------------------------------


def _x_edge_ref(window):
    shape = _part(window).shape
    edge = next(e for e in list_edges(shape) if abs(e.length - A) < 1e-6 and abs(e.center[2] - H) < 1e-6)
    return edge.index


def test_linear_pattern_form_from_the_tree_selection_and_picked_edge(block, qapp):
    window = block
    hole = _add_hole(window)
    before_volume = _volume(window)
    window.feature_tree.select_feature(hole)
    _pump(qapp)
    assert window.insert_linear_pattern()
    panel = window.property_panel
    assert panel.title_label.text() == "新增特徵：線性複製排列"
    box = panel.reference_box("features")
    assert [r["feature"] for r in box.refs()] == [hole]
    assert "target" in panel.visible_field_keys() and "merge" not in panel.visible_field_keys()

    shape = _part(window).shape
    edge = next(e for e in list_edges(shape) if abs(e.length - A) < 1e-6 and abs(e.center[2] - H) < 1e-6)
    panel.activate_reference("direction")
    window.selection.set([Pick("edge", edge.index)])
    _pump(qapp)
    assert panel.reference_box("direction").value()["kind"] == "edge"
    along = refs.edge_line(shape, edge.index)[1]
    panel.set_field("spacing", 10)
    panel.set_field("count", 3)
    panel.set_field("reverse", along[0] < 0)
    assert panel.apply(), panel.error_label.text()
    _pump(qapp)
    feature = _part(window).features[-1]
    assert feature.type == "linear_pattern" and feature.name == "線性複製排列1"
    assert feature.params["features"] == [hole]
    assert _part(window).statuses[feature.id].state == "ok", _part(window).statuses[feature.id].message
    assert _volume(window) == pytest.approx(before_volume - 2 * math.pi * 4 * H, rel=1e-6)
    window.controller.undo()
    _pump(qapp)
    assert _volume(window) == pytest.approx(before_volume, rel=1e-9)


def test_picking_the_wall_of_a_hole_selects_its_feature_for_the_pattern(block, qapp):
    window = block
    hole = _add_hole(window)
    wall = next(f.index for f in list_faces(_part(window).shape) if f.surface_type == "cylinder")
    assert window.insert_linear_pattern()
    panel = window.property_panel
    panel.activate_reference("features")
    window.selection.set([Pick("face", wall)])
    _pump(qapp)
    assert [r["feature"] for r in panel.reference_box("features").refs()] == [hole]
    assert panel.reference_box("features").edit.text() == _part(window).find(hole).name


def test_skip_field_parses_instances_and_the_bodies_option_swaps_fields(block, qapp):
    window = block
    _add_hole(window)
    assert window.insert_linear_pattern()
    panel = window.property_panel
    panel.set_field("skip", [[1, 0], [2, 1]])
    assert panel._fields["skip"].widget.text() == "1, 0; 2, 1"
    panel._fields["skip"].widget.setText("1;3, 2")
    assert panel._fields["skip"].read() == [[1], [3, 2]]
    panel.set_field("target", "bodies")
    _pump(qapp)
    assert "merge" in panel.visible_field_keys() and "features" not in panel.visible_field_keys()
    assert window.insert_circular_pattern()
    panel._fields["skip"].widget.setText("2, 4")
    assert panel._fields["skip"].read() == [2, 4]


def test_circular_pattern_of_a_hole_about_a_reference_axis(block, qapp):
    window = block
    hole = _add_hole(window, point=(20.0, 10.0))
    axis = _add(window, "ref_axis", {"mode": "edge", "edge": {"kind": "datum_axis", "name": "z"}})
    base = _volume(window)
    window.feature_tree.select_feature(hole)
    _pump(qapp)
    assert window.insert_circular_pattern()
    panel = window.property_panel
    panel.activate_reference("axis")
    window.feature_tree.select_feature(axis)
    _pump(qapp)
    assert panel.reference_box("axis").value() == {"kind": "axis_feature", "feature": axis}
    panel.set_field("count", 3)
    panel.set_field("angle", 45)
    panel.set_field("equal_spacing", True)
    assert panel.apply(), panel.error_label.text()
    _pump(qapp)
    feature = _part(window).features[-1]
    assert feature.name == "環狀複製排列1"
    assert _part(window).statuses[feature.id].state == "ok", _part(window).statuses[feature.id].message
    assert _volume(window) == pytest.approx(base - 2 * math.pi * 4 * H, rel=1e-6)


def test_mirror_a_boss_about_the_right_datum_plane(window, qapp):
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(-20, -15, 20, 15)
    sk = _sketch_feature(window, sketch)
    add_extrude(window.controller, sk, H)
    boss_sketch = Sketch(SketchPlane.from_dict({"origin": [0, 0, H], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}))
    boss_sketch.add_rectangle(5, -5, 15, 5)
    bs = _sketch_feature(window, boss_sketch)
    boss = add_extrude(window.controller, bs, 5)
    _pump(qapp)
    base = _volume(window)
    window.feature_tree.select_feature(boss)
    _pump(qapp)
    assert window.insert_mirror()
    panel = window.property_panel
    assert [r["feature"] for r in panel.reference_box("features").refs()] == [boss]
    panel.activate_reference("plane")
    window.selection.set([Pick("datum_plane", key="right")])
    _pump(qapp)
    assert panel.reference_box("plane").value() == {"kind": "datum", "name": "right"}
    assert panel.apply(), panel.error_label.text()
    _pump(qapp)
    feature = _part(window).features[-1]
    assert feature.type == "mirror" and feature.name == "鏡射1"
    assert _volume(window) == pytest.approx(base + 500, rel=1e-6)


# -- sweep and loft ----------------------------------------------------------------------------------------


def _pipe_sketches(window):
    profile = Sketch(SketchPlane.named("top"))
    profile.add_circle_xy(0, 0, 5)
    path = Sketch(SketchPlane.named("front"))
    a, b, c = path.add_point(0, 0), path.add_point(0, 40), path.add_point(30, 40)
    path.add_line(a, b)
    path.add_line(b, c)
    return _sketch_feature(window, profile), _sketch_feature(window, path)


def test_sweep_form_picks_profile_then_path_and_builds_an_l_shaped_pipe(window, qapp):
    profile, path = _pipe_sketches(window)
    _pump(qapp)
    window.feature_tree.select_feature(profile)
    _pump(qapp)
    assert window.insert_sweep("add")
    panel = window.property_panel
    assert panel.title_label.text() == "新增特徵：掃出填料"
    assert [r["feature"] for r in panel.reference_box("profile").refs()] == [profile]
    # the next empty box is active now: selecting the path sketch fills it
    window.feature_tree.select_feature(path)
    _pump(qapp)
    assert [r["feature"] for r in panel.reference_box("path").refs()] == [path]
    assert panel.apply(), panel.error_label.text()
    _pump(qapp)
    feature = _part(window).features[-1]
    assert feature.type == "sweep" and feature.name == "掃出填料1"
    assert feature.params["profile"] == profile and feature.params["path"] == path
    assert _volume(window) == pytest.approx(math.pi * 25 * 70, rel=1e-6)
    # the sketches the sweep consumed are no longer drawn as wires
    assert profile not in window.viewport_sync.wire_sketch_ids()
    assert path not in window.viewport_sync.wire_sketch_ids()
    window.feature_tree.select_feature(feature.id)
    window.edit_feature(feature.id)
    assert window.property_panel.reference_box("profile").refs()[0]["feature"] == profile


def test_loft_form_collects_sketches_in_order(window, qapp):
    square = Sketch(SketchPlane.named("top"))
    square.add_rectangle(-20, -20, 20, 20)
    circle = Sketch(SketchPlane.from_dict({"origin": [0, 0, 50], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}))
    circle.add_circle_xy(0, 0, 15)
    s1, s2 = _sketch_feature(window, square), _sketch_feature(window, circle)
    _pump(qapp)
    assert window.insert_loft("add")
    panel = window.property_panel
    panel.activate_reference("profiles")
    window.feature_tree.select_feature(s1)
    _pump(qapp)
    window.feature_tree.select_feature(s2)
    _pump(qapp)
    box = panel.reference_box("profiles")
    assert [r["feature"] for r in box.refs()] == [s1, s2]
    assert panel.apply(), panel.error_label.text()
    _pump(qapp)
    feature = _part(window).features[-1]
    assert feature.params["profiles"] == [s1, s2]
    assert feature.name == "疊層拉伸填料1"
    assert _part(window).statuses[feature.id].state == "ok"
    assert 50 * math.pi * 225 < _volume(window) < 50 * 1600


def test_a_failing_sweep_reports_the_reason_and_leaves_no_feature(window, qapp):
    profile, _ = _pipe_sketches(window)
    flat = Sketch(SketchPlane.named("top"))
    flat.add_line_xy(0, 0, 30, 0)
    flat_id = _sketch_feature(window, flat)
    _pump(qapp)
    assert window.insert_sweep("add")
    panel = window.property_panel
    panel.reference_box("profile").set_value({"kind": "sketch", "feature": profile})
    panel.reference_box("path").set_value({"kind": "sketch", "feature": flat_id})
    count = len(_part(window).features)
    assert not panel.apply()
    assert "平行" in panel.error_label.text()
    assert len(_part(window).features) == count


def test_editing_an_existing_pattern_reloads_its_references_and_applies_changes(block, qapp):
    window = block
    hole = _add_hole(window)
    shape = _part(window).shape
    edge = next(e for e in list_edges(shape) if abs(e.length - A) < 1e-6 and abs(e.center[2] - H) < 1e-6)
    along = refs.edge_line(shape, edge.index)[1]
    pattern = _add(
        window, "linear_pattern",
        {"features": [hole], "direction": {"kind": "edge", "selector": refs.edge_reference(shape, edge.index)},
         "spacing": 10, "count": 3, "reverse": along[0] < 0, "skip": [[1]]},
    )
    one_skipped = _volume(window)
    window.edit_feature(pattern)
    _pump(qapp)
    panel = window.property_panel
    assert [r["feature"] for r in panel.reference_box("features").refs()] == [hole]
    assert panel.reference_box("direction").value()["kind"] == "edge"
    assert panel._fields["skip"].widget.text() == "1"
    panel.set_field("skip", [])
    assert panel.apply(), panel.error_label.text()
    _pump(qapp)
    assert "skip" not in _part(window).find(pattern).params
    assert _volume(window) == pytest.approx(one_skipped - math.pi * 4 * H, rel=1e-6)
    panel.cancel()
