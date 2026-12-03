"""Wave AM: assembly configurations (suppression, part configuration, mate values per configuration) and display states."""

from __future__ import annotations

import pytest

from assembly_helpers import find_face, make_part_file, shape_of
from shincad.assembly import asm_configs
from shincad.assembly.bom import build_bom
from shincad.assembly.fileio import load_assembly, save_assembly
from shincad.assembly.model import get_assembly
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from wave_v_helpers import face, insert, new_session, position_of


@pytest.fixture()
def rig(tmp_path):
    """Plate with a block stacked 5 mm above it by a distance mate, and a pin that can be suppressed."""
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 40, 30), thickness=10, name="plate")
    block = make_part_file(tmp_path / "block.shcad", box=(0, 0, 20, 20), thickness=5, name="block")
    pin = make_part_file(tmp_path / "pin.shcad", cylinders=[(0, 0, 3, 20)], name="pin")
    document, session = new_session()
    cp, cb, cc = insert(session, plate), insert(session, block, position=[100, 0, 0]), insert(session, pin, position=[200, 0, 0])
    top = find_face(shape_of(plate), "plane", normal=(0, 0, 1))
    under = find_face(shape_of(block), "plane", normal=(0, 0, -1))
    made = session.execute("mate_add", {"type": "distance", "value": 5, "refs": [face(cp, top), face(cb, under)]})
    assert made.ok, made.message
    return document, session, cp, cb, cc, made.data["mate_id"], (plate, block, pin)


def mate_of(document, mate_id):
    return get_assembly(document).mate(mate_id)


def test_a_plain_assembly_has_one_default_configuration(rig):
    document, session, *_ = rig
    listed = session.execute("asm_config_list", {}).data
    assert [c["name"] for c in listed["configurations"]] == [asm_configs.DEFAULT_NAME]
    assert listed["active"] == asm_configs.DEFAULT_NAME
    assert get_assembly(document).configs == {}


def test_each_configuration_keeps_its_own_suppression_and_mate_value(rig):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("asm_config_add", {"name": "加高", "activate": True}).ok
    assert session.execute("mate_edit", {"mate_id": mate_id, "value": 20}).ok
    assert session.execute("component_suppress", {"component_id": cc, "suppressed": True}).ok
    assert abs(position_of(document, cb)[2] - 30.0) < 1e-6
    # back to the default configuration: pin is there, block sits 5 mm above the plate
    assert session.execute("asm_config_activate", {"name": asm_configs.DEFAULT_NAME}).ok
    assert mate_of(document, mate_id).value == 5.0
    assert not get_assembly(document).component(cc).suppressed
    assert abs(position_of(document, cb)[2] - 15.0) < 1e-6
    # and forth again
    assert session.execute("asm_config_activate", {"name": "加高"}).ok
    assert mate_of(document, mate_id).value == 20.0 and get_assembly(document).component(cc).suppressed
    assert abs(position_of(document, cb)[2] - 30.0) < 1e-6


def test_edits_in_the_default_configuration_reach_the_others_unless_overridden(rig):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("asm_config_add", {"name": "X", "activate": True}).ok
    assert session.execute("component_suppress", {"component_id": cc, "suppressed": True}).ok  # X only
    assert session.execute("asm_config_activate", {"name": asm_configs.DEFAULT_NAME}).ok
    assert session.execute("mate_edit", {"mate_id": mate_id, "value": 8}).ok  # default only; X did not override it
    assert session.execute("asm_config_activate", {"name": "X"}).ok
    assert mate_of(document, mate_id).value == 8.0
    assert get_assembly(document).component(cc).suppressed


def test_configurations_survive_a_save_and_open(rig, tmp_path):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("asm_config_add", {"name": "加高", "activate": True}).ok
    assert session.execute("mate_edit", {"mate_id": mate_id, "value": 20}).ok
    path = tmp_path / "asm.shasm"
    save_assembly(document, path)
    again = load_assembly(path)
    assert asm_configs.active_name(get_assembly(again)) == "加高"
    assert get_assembly(again).mate(mate_id).value == 20.0
    reopened = Session(again)
    assert reopened.execute("asm_config_activate", {"name": asm_configs.DEFAULT_NAME}).ok
    assert get_assembly(again).mate(mate_id).value == 5.0


def test_set_a_value_of_another_configuration_without_switching(rig):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("asm_config_add", {"name": "B"}).ok
    assert session.execute("asm_config_set", {"name": "B", "kind": "mate_value", "target_id": mate_id, "value": 12}).ok
    assert session.execute("asm_config_set", {"name": "B", "kind": "component_suppressed", "target_id": cb, "value": True}).ok
    assert mate_of(document, mate_id).value == 5.0  # the active configuration is untouched
    assert session.execute("asm_config_activate", {"name": "B"}).ok
    assert mate_of(document, mate_id).value == 12.0 and get_assembly(document).component(cb).suppressed
    cleared = session.execute("asm_config_set", {"name": "B", "kind": "mate_value", "target_id": mate_id, "clear": True})
    assert cleared.ok and mate_of(document, mate_id).value == 5.0


def test_mate_suppression_per_configuration(rig):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("asm_config_add", {"name": "自由", "activate": True}).ok
    assert session.execute("mate_suppress", {"mate_id": mate_id, "suppressed": True}).ok
    assert session.execute("asm_config_activate", {"name": asm_configs.DEFAULT_NAME}).ok
    assert not mate_of(document, mate_id).suppressed
    assert session.execute("asm_config_activate", {"name": "自由"}).ok
    assert mate_of(document, mate_id).suppressed


def test_component_part_configuration_per_assembly_configuration(rig, tmp_path):
    document, session, cp, cb, cc, mate_id, (plate, block, pin) = rig
    from shincad.core.fileio import load_document

    part_doc = load_document(pin)
    part_session = Session(part_doc)
    part = part_doc.parts[0]
    extrude = next(f.id for f in part.features if f.type == "extrude")
    assert part_session.execute("config_add", {"part_id": part.id, "name": "長"}).ok
    assert part_session.execute("config_set_value", {"part_id": part.id, "config": "長", "kind": "feature_param", "feature_id": extrude, "key": "depth", "value": 50}).ok
    save_document(part_doc, pin)
    assert session.execute("asm_config_add", {"name": "長柱", "activate": True}).ok
    assert session.execute("component_config_set", {"component_id": cc, "config": "長"}).ok
    assert any("長" in str(row) for row in build_bom(get_assembly(document)))  # the BOM lists the part configuration
    assert session.execute("asm_config_activate", {"name": asm_configs.DEFAULT_NAME}).ok
    assert get_assembly(document).component(cc).config == ""
    assert session.execute("asm_config_activate", {"name": "長柱"}).ok
    assert get_assembly(document).component(cc).config == "長"


def test_rename_delete_and_the_default_is_protected(rig):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("asm_config_add", {"name": "A"}).ok
    assert not session.execute("asm_config_add", {"name": "A"}).ok  # duplicate
    assert session.execute("asm_config_rename", {"name": "A", "new_name": "甲"}).ok
    assert not session.execute("asm_config_delete", {"name": asm_configs.DEFAULT_NAME}).ok
    assert session.execute("asm_config_activate", {"name": "甲"}).ok
    assert not session.execute("asm_config_delete", {"name": "甲"}).ok  # in use
    assert session.execute("asm_config_activate", {"name": asm_configs.DEFAULT_NAME}).ok
    assert session.execute("asm_config_delete", {"name": "甲"}).ok
    assert get_assembly(document).configs == {}  # only the default is left: a plain assembly again
    assert not session.execute("asm_config_activate", {"name": "不存在"}).ok


def test_a_component_added_in_another_configuration_is_in_all_of_them(rig, tmp_path):
    document, session, cp, cb, cc, mate_id, (plate, block, pin) = rig
    assert session.execute("asm_config_add", {"name": "B", "activate": True}).ok
    extra = insert(session, pin, position=[300, 0, 0])
    assert session.execute("asm_config_activate", {"name": asm_configs.DEFAULT_NAME}).ok
    assert not get_assembly(document).component(extra).suppressed


def test_undo_restores_the_configuration_state(rig):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("asm_config_add", {"name": "B", "activate": True}).ok
    assert session.execute("mate_edit", {"mate_id": mate_id, "value": 20}).ok
    assert session.undo()
    assert mate_of(document, mate_id).value == 5.0
    assert asm_configs.active_name(get_assembly(document)) == "B"


# -- 顯示狀態 --------------------------------------------------------------------------------------------------


def test_display_states_hide_and_colour_components_without_touching_the_assembly(rig):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("display_state_add", {"name": "只看板", "activate": True}).ok
    result = session.execute("display_state_set", {"component_ids": [cb, cc], "hidden": True})
    assert result.ok and result.data["components"][cb]["hidden"]
    assert session.execute("display_state_set", {"component_ids": [cp], "color": "#ff8800", "opacity": 0.5}).ok
    listed = session.execute("display_state_list", {}).data
    assert listed["active"] == "只看板" and listed["components"][cp] == {"hidden": False, "color": "#FF8800", "opacity": 0.5}
    assert not get_assembly(document).component(cb).suppressed  # display only
    assert session.execute("display_state_activate", {"name": asm_configs.DEFAULT_NAME}).ok
    assert not any(v["hidden"] for v in session.execute("display_state_list", {}).data["components"].values())
    assert session.execute("display_state_set", {"component_ids": [cb], "clear": True, "name": "只看板"}).ok
    assert not session.execute("display_state_set", {"component_ids": [cb], "color": "red"}).ok
    assert not session.execute("display_state_set", {"component_ids": [cb], "opacity": 3}).ok


def test_display_states_are_saved_with_the_assembly(rig, tmp_path):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("display_state_add", {"name": "隱藏塊", "activate": True}).ok
    assert session.execute("display_state_set", {"component_ids": [cb], "hidden": True}).ok
    path = tmp_path / "asm.shasm"
    save_assembly(document, path)
    again = load_assembly(path)
    effective = asm_configs.display_effective(get_assembly(again))
    assert effective[cb]["hidden"] and not effective[cp]["hidden"]
    assert asm_configs.display_active(get_assembly(again)) == "隱藏塊"


def test_display_state_rename_and_delete_rules(rig):
    document, session, cp, cb, cc, mate_id, _ = rig
    assert session.execute("display_state_add", {"name": "甲"}).ok
    assert session.execute("display_state_rename", {"name": "甲", "new_name": "乙"}).ok
    assert not session.execute("display_state_delete", {"name": asm_configs.DEFAULT_NAME}).ok
    assert session.execute("display_state_delete", {"name": "乙"}).ok
    assert get_assembly(document).display_states == {}
