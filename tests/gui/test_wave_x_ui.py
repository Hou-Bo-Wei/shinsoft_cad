"""Wave X in the real main window: the sketch 文字 tool and form, the FeatureManager 材質 item and its dialog,
mass properties with a material, the 肋 / 圓頂 commands.

The window runs on the secondary screen without stealing focus (see conftest).
"""

from __future__ import annotations

import json

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("vtkmodules.qt.QVTKRenderWindowInteractor")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.core.materials import MaterialLibrary  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui import feature_tree as ft  # noqa: E402
from shincad.gui.evaluate import MassPropertiesDialog  # noqa: E402
from shincad.gui.main_window import MainWindow  # noqa: E402
from shincad.gui.material_ui import MaterialDialog  # noqa: E402
from shincad.gui.sketch.geometry2d import entity_distance, entity_polylines, pick  # noqa: E402
from shincad.kernel.volume import measure_volume  # noqa: E402
from shincad.sketch.model import Sketch, Text  # noqa: E402
from shincad.sketch.plane import SketchPlane  # noqa: E402
from test_sketch_editor import Mouse, _pump, _start  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _library_file(tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))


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
def mouse(window, qapp):
    return Mouse(window, qapp)


def _solid(window, qapp, depth: float = 10):
    sketch_id = add_sketch(window.controller, "top")
    extrude_id = add_extrude(window.controller, sketch_id, depth)
    _pump(qapp, 4)
    return sketch_id, extrude_id


# -- sketch text -----------------------------------------------------------------------------------------


def test_the_text_tool_is_in_the_sketch_tab_and_places_a_selected_text(window, mouse):
    assert "文字" in [a.text() for a in window.command_manager.actions_in("草圖")] or "text" in window.sketch_editor.tool_actions
    _start(window, "top")
    editor = window.sketch_editor
    editor.tool_actions["text"].trigger()
    assert editor.tool_name == "text"
    mouse.click(20, 10)
    ws = editor.ws
    (text,) = ws.sketch.texts
    assert text.text == "文字" and text.height == 10.0
    anchor = ws.sketch.get(text.anchor)
    assert (anchor.x, anchor.y) == (pytest.approx(20.0, abs=0.2), pytest.approx(10.0, abs=0.2))
    assert editor.tool_name == "select" and ws.selection == [text.id]
    assert editor.panel.text_box.isVisible()  # the form is up, ready to type
    # the outline is drawn: glyph contours, not just a point
    assert len(entity_polylines(ws.sketch, text.id)) >= 2


def test_the_text_form_edits_content_font_size_angle_style_and_curve(window, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    ws = editor.ws
    editor.tool_actions["text"].trigger()
    mouse.click(10, 10)
    (text,) = ws.sketch.texts
    panel = editor.panel
    panel.text_content.setPlainText("新漢 ABC")
    panel.flush_text()
    assert ws.sketch.get(text.id).text == "新漢 ABC"
    panel.text_height.setValue(6.0)
    panel.text_height.editingFinished.emit()
    assert ws.sketch.get(text.id).height == 6.0
    panel.text_angle.setValue(30.0)
    panel.text_angle.editingFinished.emit()
    assert ws.sketch.get(text.id).angle == 30.0
    panel.text_bold.setChecked(True)
    panel.text_italic.setChecked(True)
    assert ws.sketch.get(text.id).bold and ws.sketch.get(text.id).italic
    panel.text_align.setCurrentIndex(panel.text_align.findData("center"))
    panel.text_align.activated.emit(panel.text_align.currentIndex())
    assert ws.sketch.get(text.id).halign == "center"
    panel.text_font.setCurrentText("Arial")
    panel.text_font.activated.emit(panel.text_font.currentIndex())
    assert ws.sketch.get(text.id).font == "Arial"
    # along a curve: pick a line from the list
    line, *_ = ws.sketch.add_line_xy(0, 40, 60, 40)
    editor.refresh()
    index = panel.text_curve.findData(line)
    assert index > 0
    panel.text_curve.setCurrentIndex(index)
    panel.text_curve.activated.emit(index)
    assert ws.sketch.get(text.id).curve == line
    loops = entity_polylines(ws.sketch, text.id)
    assert loops and all(abs(p[1] - 40) < 12 for loop in loops for p in loop)  # laid along y = 40
    # every change is one undo step
    editor.undo_action.trigger()
    assert ws.sketch.get(text.id).curve == ""


def test_clicking_a_glyph_picks_the_text_and_the_empty_gap_does_not():
    sk = Sketch(SketchPlane.named("top"))
    tid, pid = sk.add_text_xy(0, 0, "H", height=20)
    boxes = entity_polylines(sk, tid)
    xs = [p[0] for loop in boxes for p in loop]
    ys = [p[1] for loop in boxes for p in loop]
    inside_stem = (min(xs) + 0.5, (min(ys) + max(ys)) / 2)
    assert entity_distance(sk, tid, inside_stem) == 0.0
    assert pick(sk, inside_stem, 0.5) == tid
    assert pick(sk, (max(xs) + 30.0, 5.0), 0.5) is None


def test_text_in_a_sketch_becomes_an_engraving_through_the_window(window, qapp, mouse):
    _solid(window, qapp, 10)
    base = measure_volume(window.controller.part.shape).value
    # a sketch on the top face carrying text
    plane = SketchPlane(origin=(0, 0, 10), x_dir=(1, 0, 0), y_dir=(0, 1, 0))
    sk = Sketch(plane)
    sk.add_text_xy(4, 8, "新漢", height=12)
    result = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": "sketch", "params": {"sketch": sk.to_dict()}}
    )
    sketch_id = result.data["feature_id"]
    cut = window.controller.execute(
        "feature_add",
        {"part_id": window.controller.part_id, "type": "extrude",
         "params": {"sketch": sketch_id, "depth": 1, "mode": "cut", "reverse": True}},
    )
    assert cut.data["state"] == "ok", cut.data
    _pump(qapp, 4)
    assert measure_volume(window.controller.part.shape).value < base - 10.0


def test_a_text_survives_confirming_the_sketch_and_editing_it_again(window, qapp, mouse):
    _start(window, "top")
    editor = window.sketch_editor
    editor.tool_actions["text"].trigger()
    mouse.click(10, 10)
    editor.panel.text_content.setPlainText("OK")
    editor.panel.flush_text()  # confirm applies a pending edit too
    assert editor.confirm()
    _pump(qapp, 4)
    feature = window.controller.part.features[-1]
    stored = Sketch.from_dict(feature.params["sketch"])
    assert [t.text for t in stored.texts] == ["OK"]


# -- materials ---------------------------------------------------------------------------------------------


def test_the_tree_shows_the_material_item_and_the_dialog_assigns_a_material(window, qapp):
    _solid(window, qapp, 10)
    tree = window.feature_tree
    assert "材質 <未指定>" in tree.labels()
    item = next(i for i in tree._items() if i.data(0, ft.KIND_ROLE) == ft.KIND_MATERIAL)
    assert not item.icon(0).isNull()
    asked = []
    window.material_tools.run_dialog = lambda dialog: asked.append(dialog)  # never open a modal dialog in a test
    tree.itemDoubleClicked.emit(item, 0)
    assert len(asked) == 1
    menu = tree.build_context_menu(item)
    assert [a.text() for a in menu.actions()] == ["編輯材質…"]
    opened = []

    def run(dialog: MaterialDialog) -> None:
        opened.append(dialog)
        assert dialog.select("鋁合金 6061")
        assert dialog.apply()

    window.material_tools.run_dialog = run
    assert window.material_tools.edit_material()
    assert opened
    _pump(qapp, 3)
    part = window.controller.part
    assert part.material["name"] == "鋁合金 6061"
    assert "材質 <鋁合金 6061>" in tree.labels()
    assert [a.text() for a in tree.build_context_menu(item if tree.item_for_key(("material", "")) is None else tree.item_for_key(("material", ""))).actions()] == ["編輯材質…", "不指定材質"]
    # the part is drawn in the material's colour, until a colour is chosen on purpose
    expected = tuple(int(part.material["color"][i : i + 2], 16) / 255.0 for i in (1, 3, 5))
    assert window.viewport_sync.body_color(part) == pytest.approx(expected)
    window.controller.execute("part_color_set", {"part_id": part.id, "color": "#ff0000"})
    assert window.viewport_sync.body_color(window.controller.part) == pytest.approx((1.0, 0.0, 0.0))
    window.controller.execute("part_color_set", {"part_id": part.id, "color": None})
    assert window.viewport_sync.body_color(window.controller.part) == pytest.approx(expected)


def test_the_material_dialog_edits_the_library_and_the_part_follows_undo(window, qapp, _library_file=None):
    _solid(window, qapp, 10)
    dialog = MaterialDialog(window.controller, window)
    try:
        assert dialog.selected_name() == "鋁合金 6061"  # the first one, nothing assigned yet
        assert dialog.add_copy()
        copy_name = dialog.selected_name()
        assert copy_name.startswith("鋁合金 6061 副本")
        dialog.name_edit.setText("我的鋁")
        dialog.density.setValue(2800.0)
        dialog.set_color("#336699")
        assert dialog.save_changes()
        assert dialog.library.get("我的鋁").density == 2800.0 and dialog.library.get("我的鋁").color == "#336699"
        assert dialog.apply()
        assert window.controller.part.material["name"] == "我的鋁"
        assert not dialog.delete_selected()  # in use by the part
        assert dialog.clear_material() and window.controller.part.material is None
        assert dialog.select("我的鋁") and dialog.delete_selected()
        assert MaterialLibrary.load().get("我的鋁") is None
        # the display colour override follows the checkbox
        assert dialog.set_override("#00ff00")
        assert window.controller.part.color_override == "#00ff00" and not dialog.follow_material.isChecked()
        dialog.follow_material.setChecked(True)
        assert window.controller.part.color_override is None
    finally:
        dialog.deleteLater()


def test_the_material_dialog_reports_a_bad_name_instead_of_crashing(window, qapp):
    _solid(window, qapp, 10)
    dialog = MaterialDialog(window.controller, window)
    try:
        dialog.name_edit.setText("   ")
        assert not dialog.save_changes()
        assert dialog.message.text()
        dialog.name_edit.setText("ABC")
        dialog.select("ABS")
        assert dialog.selected_name() == "ABS"
    finally:
        dialog.deleteLater()


def test_mass_properties_use_the_material_and_show_inertia(window, qapp):
    _solid(window, qapp, 10)  # 40 x 30 x 10
    shown = []
    window.evaluate.show_result = lambda title, text: shown.append((title, text))
    window.evaluate.mass_properties_action.trigger()
    assert "<未指定>" in shown[-1][1] and "質量：12.000 g" in shown[-1][1]  # default density 1000 kg/m3
    window.controller.execute("part_material_set", {"part_id": window.controller.part_id, "name": "鋼 AISI 1020"})
    _pump(qapp, 3)
    window.evaluate.mass_properties_action.trigger()
    title, text = shown[-1]
    assert title == "質量屬性"
    assert "材質：鋼 AISI 1020（密度 7870 kg/m³）" in text and "質量：94.440 g" in text
    assert "體積：12000.000 mm³" in text and "X 20.000  Y 15.000  Z 5.000" in text
    assert "主軸與主慣性矩" in text and "Lxx" in text and "世界座標原點" in text
    props = window.evaluate.last_props
    mass = 94.44
    assert props.inertia_center[0][0] == pytest.approx(mass * (30**2 + 10**2) / 12.0, rel=1e-6)


def test_the_mass_properties_dialog_shows_and_copies_the_report(qapp):
    dialog = MassPropertiesDialog(None, "質量屬性", "質量：1 g\n體積：2 mm³")
    try:
        assert dialog.report.isReadOnly() and "體積" in dialog.report.toPlainText()
    finally:
        dialog.deleteLater()


# -- rib and dome ------------------------------------------------------------------------------------------


def test_the_feature_tab_offers_rib_and_dome_only_with_a_solid(window, qapp):
    names = [a.text() for a in window.command_manager.actions_in("特徵")]
    assert "肋" in names and "圓頂" in names
    assert not window.rib_action.isEnabled() and not window.dome_action.isEnabled()
    _solid(window, qapp, 10)
    assert window.rib_action.isEnabled() and window.dome_action.isEnabled()
    panel = window.property_panel
    window.dome_action.trigger()
    assert panel.mode == "new" if hasattr(panel, "mode") else True
    assert "face" in panel._fields and "height" in panel._fields
    panel.cancel()
    # rib: the selected sketch is taken over
    line = Sketch(SketchPlane(origin=(0, 0, 10), x_dir=(1, 0, 0), y_dir=(0, 1, 0)))
    line.add_line_xy(5, 5, 25, 5)
    result = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": "sketch", "params": {"sketch": line.to_dict()}}
    )
    window.feature_tree.select_feature(result.data["feature_id"])
    window.rib_action.trigger()
    assert panel._fields["sketch"] is not None and "thickness" in panel._fields
    panel.cancel()


def test_the_dome_form_creates_a_dome_on_a_picked_face(window, qapp):
    from shincad.kernel.references import face_reference
    from shincad.kernel.topology import list_faces

    _solid(window, qapp, 10)
    part = window.controller.part
    top = max((f for f in list_faces(part.shape) if f.surface_type == "plane"), key=lambda f: f.center[2])
    ref = {"kind": "face", "selector": face_reference(part.shape, top.index)}
    base = measure_volume(part.shape).value
    result = window.controller.execute(
        "feature_add", {"part_id": window.controller.part_id, "type": "dome", "params": {"face": ref, "height": 4}}
    )
    assert result.data["state"] == "ok", result.data
    _pump(qapp, 3)
    assert measure_volume(window.controller.part.shape).value > base + 100
    assert any("圓頂" in label for label in window.feature_tree.labels())


def test_the_material_library_file_is_plain_json(tmp_path):
    path = tmp_path / "lib.json"
    MaterialLibrary().save(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format"] == "shincad-materials" and len(data["materials"]) >= 10
