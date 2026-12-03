"""PropertyPanel: schema-generated form, apply, inline errors, new-feature flow, params table."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui.document_controller import DocumentController  # noqa: E402
from shincad.gui.param_table import ParamTable  # noqa: E402
from shincad.gui.property_panel import PropertyPanel  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def setup(qapp):
    controller = DocumentController()
    panel = PropertyPanel(controller)
    sketch_id = add_sketch(controller)
    extrude_id = add_extrude(controller, sketch_id, depth=10)
    return controller, panel, sketch_id, extrude_id


def _feature(controller, feature_id):
    return controller.part.find(feature_id)


def test_idle_panel_has_no_buttons(setup):
    _, panel, *_ = setup
    assert panel.mode == "idle"
    assert panel.apply_button.isHidden() and panel.cancel_button.isHidden()


def test_form_is_generated_from_schema(setup):
    controller, panel, sketch_id, extrude_id = setup
    assert panel.edit_feature(extrude_id)
    assert panel.mode == "edit"
    assert panel.field_keys() == [
        "__name__", "sketch", "mode", "end", "depth", "depth2", "up_to", "reverse", "direction_ref",
        "thin", "thin_thickness", "thin_side", "merge", "scope", "scope_bodies",
    ]
    assert isinstance(panel.field_widget("sketch"), QComboBox)
    assert panel.field_widget("sketch").currentData() == sketch_id
    assert isinstance(panel.field_widget("mode"), QComboBox)
    assert panel.field_widget("mode").currentData() == "add"
    assert isinstance(panel.field_widget("depth"), QLineEdit)
    assert panel.field_widget("depth").text() == "10"
    assert isinstance(panel.field_widget("reverse"), QCheckBox)
    assert "depth2" not in panel.visible_field_keys()
    panel.set_field("end", "two_sided")
    assert "depth2" in panel.visible_field_keys()
    panel.set_field("end", "through_all")
    assert "depth" not in panel.visible_field_keys()


def test_apply_edits_only_changed_params_in_one_undo_step(setup):
    controller, panel, sketch_id, extrude_id = setup
    panel.edit_feature(extrude_id)
    panel.set_field("depth", "25.5")
    assert panel.apply()
    feature = _feature(controller, extrude_id)
    assert feature.params == {"sketch": sketch_id, "depth": 25.5, "mode": "add"}
    assert controller.session.undo_label == "編輯特徵"
    assert panel.error_label.text() == ""
    controller.undo()
    assert _feature(controller, extrude_id).params["depth"] == 10
    assert panel.field_widget("depth").text() == "10"  # form reloaded after undo


def test_apply_accepts_parameter_expressions(setup):
    controller, panel, sketch_id, extrude_id = setup
    assert controller.execute("param_set", {"part_id": controller.part_id, "name": "w", "value": 4}).ok
    panel.edit_feature(extrude_id)
    panel.set_field("depth", "w*2")
    assert panel.apply()
    assert _feature(controller, extrude_id).params["depth"] == "w*2"
    assert controller.part.statuses[extrude_id].state == "ok"
    assert controller.part.shape.BoundingBox().zlen == pytest.approx(8.0)


def test_invalid_value_is_shown_inline_and_not_applied(setup):
    controller, panel, sketch_id, extrude_id = setup
    before = controller.document.to_dict()
    panel.edit_feature(extrude_id)
    panel.set_field("depth", "-5")
    assert panel.apply() is False
    assert "depth" in panel.error_label.text()
    assert "color" in panel.error_label.styleSheet()
    assert controller.document.to_dict() == before
    assert panel.mode == "edit"
    assert panel.field_widget("depth").text() == "-5"  # the user's input is kept
    panel.set_field("depth", "nonsense_name")
    assert panel.apply() is False
    assert panel.error_label.text()
    assert controller.document.to_dict() == before


def test_missing_required_value_is_shown_inline(setup):
    controller, panel, sketch_id, extrude_id = setup
    before = controller.document.to_dict()
    panel.edit_feature(extrude_id)
    panel.field_widget("sketch").setCurrentIndex(-1)  # no sketch chosen -> key deleted
    assert panel.apply() is False
    assert panel.error_label.text()
    assert controller.document.to_dict() == before


def test_cancel_returns_to_idle_without_changes(setup):
    controller, panel, sketch_id, extrude_id = setup
    before = controller.document.to_dict()
    panel.edit_feature(extrude_id)
    panel.set_field("depth", "99")
    panel.cancel_button.click()
    assert panel.mode == "idle"
    assert controller.document.to_dict() == before


def test_sketch_feature_shows_summary_and_disabled_edit_button(setup):
    controller, panel, sketch_id, extrude_id = setup
    panel.edit_feature(sketch_id)
    summary = panel.field_widget("sketch")
    assert isinstance(summary, QLabel)
    assert summary.text() == "平面：top；圖元 8 個；限制條件 4 個"
    assert not panel.edit_sketch_button.isHidden()
    assert not panel.edit_sketch_button.isEnabled()
    panel.set_field("__name__", "底板")
    assert panel.apply()
    assert _feature(controller, sketch_id).name == "底板"
    requested = []
    panel.edit_sketch_requested.connect(requested.append)
    panel.set_sketch_editing_enabled(True)
    panel.edit_feature(sketch_id)
    assert panel.edit_sketch_button.isEnabled()
    panel.edit_sketch_button.click()
    assert requested == [sketch_id]


def test_new_feature_form_prefilled_and_confirm_adds_feature(setup):
    controller, panel, sketch_id, extrude_id = setup
    created = []
    panel.feature_created.connect(created.append)
    assert panel.new_feature("extrude", {"sketch": sketch_id, "mode": "cut", "depth": 4})
    assert panel.mode == "new"
    assert panel.apply_button.text() == "確定"
    assert panel.field_widget("mode").currentData() == "cut"
    assert panel.field_widget("depth").text() == "4"
    assert panel.field_widget("sketch").currentData() == sketch_id
    assert panel.apply()
    assert panel.mode == "idle"
    feature = _feature(controller, created[0])
    assert feature.type == "extrude"
    assert feature.params["mode"] == "cut" and feature.params["depth"] == 4
    assert controller.session.undo_label == "新增特徵"


def test_new_feature_that_fails_to_build_is_not_added(setup):
    controller, panel, sketch_id, extrude_id = setup
    # the sketch lies on z=0 and extrudes up; cutting downwards by "reverse" misses nothing
    # but a cut of a second, far-away sketch would; use an unreachable cut instead.
    far = controller.execute(
        "feature_add",
        {
            "part_id": controller.part_id,
            "type": "sketch",
            "params": {
                "sketch": {
                    **_feature(controller, sketch_id).params["sketch"],
                    "plane": {"origin": [0, 0, 500], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]},
                }
            },
        },
    )
    assert far.ok, far.message
    before = controller.document.to_dict()
    panel.new_feature("extrude", {"sketch": far.data["feature_id"], "mode": "cut", "depth": 1})
    assert panel.apply() is False
    assert panel.error_label.text()
    assert controller.document.to_dict() == before
    assert panel.mode == "new"


def test_new_feature_named_by_user(setup):
    controller, panel, sketch_id, extrude_id = setup
    panel.new_feature("extrude", {"sketch": sketch_id, "depth": 3})
    panel.set_field("__name__", "凸台")
    assert panel.apply()
    assert controller.part.features[-1].name == "凸台"


def test_panel_clears_when_edited_feature_is_deleted(setup):
    controller, panel, sketch_id, extrude_id = setup
    panel.edit_feature(extrude_id)
    controller.execute("feature_delete", {"part_id": controller.part_id, "feature_id": extrude_id})
    assert panel.mode == "idle"


def test_failed_feature_shows_its_error_when_opened(setup):
    controller, panel, sketch_id, extrude_id = setup
    controller.execute("feature_delete", {"part_id": controller.part_id, "feature_id": sketch_id})
    panel.edit_feature(extrude_id)
    assert panel.error_label.text()


def test_box_feature_number_fields(qapp):
    controller = DocumentController()
    panel = PropertyPanel(controller)
    assert controller.execute(
        "feature_add", {"part_id": controller.part_id, "type": "box", "params": {"dx": 10, "dy": 20, "dz": 30}}
    ).ok
    feature_id = controller.part.features[0].id
    panel.edit_feature(feature_id)
    assert panel.field_widget("dx").text() == "10"
    assert panel.field_widget("x").text() == "0"  # schema default shown, not stored
    panel.set_field("dz", "40")
    assert panel.apply()
    assert controller.part.find(feature_id).params == {"dx": 10, "dy": 20, "dz": 40}


# -- parameter table -------------------------------------------------------------------


def test_param_table_add_edit_delete(qapp):
    controller = DocumentController()
    table = ParamTable(controller)
    table.name_edit.setText("w")
    table.value_edit.setText("12")
    assert table.set_parameter()
    table.name_edit.setText("h")
    table.value_edit.setText("w/2")
    assert table.set_parameter()
    assert table.names() == ["w", "h"]
    assert table.table.item(1, 2).text() == "6"
    table.value_edit.setText("w/4")
    assert table.set_parameter()
    assert table.table.item(1, 2).text() == "3"
    table.table.selectRow(0)
    assert table.name_edit.text() == "w"
    assert table.delete_parameter()
    assert table.names() == ["h"]
    assert controller.session.undo_label == "刪除參數"


def test_param_table_shows_errors_inline(qapp):
    controller = DocumentController()
    table = ParamTable(controller)
    table.name_edit.setText("1bad name")
    table.value_edit.setText("3")
    assert not table.set_parameter()
    assert table.error_label.text()
    table.name_edit.setText("nothing")
    assert not table.delete_parameter()
    assert table.error_label.text()
    assert not controller.is_dirty
