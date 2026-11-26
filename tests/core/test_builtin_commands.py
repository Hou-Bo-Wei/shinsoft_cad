"""End-to-end tests for built-in commands: geometry, params, errors, undo."""

from __future__ import annotations

import json
import math

import shincad.core  # noqa: F401  (registers built-in feature types)
from shincad.core.session import Session

TOL = 1e-6


def make_session() -> Session:
    return Session()


def test_document_rename_changes_name():
    session = make_session()
    result = session.execute("document_rename", {"name": "新的文件"})
    assert result.ok
    assert session.document.name == "新的文件"


def test_part_create_rename_delete_flow():
    session = make_session()
    created = session.execute("part_create", {"name": "底座"})
    assert created.ok
    part_id = created.data["part_id"]
    assert part_id == "part1"
    renamed = session.execute("part_rename", {"part_id": part_id, "name": "支架"})
    assert renamed.ok
    assert session.document.get_part(part_id).name == "支架"
    deleted = session.execute("part_delete", {"part_id": part_id})
    assert deleted.ok
    assert session.document.parts == []
    # errors
    missing = session.execute("part_rename", {"part_id": "nope", "name": "x"})
    assert not missing.ok
    assert "找不到零件" in missing.message
    assert "nope" in missing.message
    missing_del = session.execute("part_delete", {"part_id": "nope"})
    assert not missing_del.ok
    assert "找不到零件" in missing_del.message
    assert "nope" in missing_del.message


def test_part_create_default_name():
    session = make_session()
    result = session.execute("part_create", {})
    assert result.ok
    part = session.document.parts[0]
    assert part.name == "零件"
    assert result.data == {"part_id": part.id}


def test_blank_name_rejected_for_create_rename_commands():
    session = make_session()
    blank_part = session.execute("part_create", {"name": "   "})
    assert not blank_part.ok
    assert "零件名稱不可只有空白" in blank_part.message

    part_id = session.execute("part_create", {}).data["part_id"]
    blank_rename = session.execute("part_rename", {"part_id": part_id, "name": "\t "})
    assert not blank_rename.ok
    assert "零件名稱不可只有空白" in blank_rename.message
    assert session.document.get_part(part_id).name == "零件"

    blank_doc = session.execute("document_rename", {"name": "  "})
    assert not blank_doc.ok
    assert "文件名稱不可只有空白" in blank_doc.message


def test_box_then_cylinder_cut_volumes_through_commands():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    box = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    assert box.ok
    assert box.data["state"] == "ok"
    assert math.isclose(box.data["summary"]["volume"], 1000.0, rel_tol=TOL)
    cut = session.execute(
        "feature_add",
        {
            "part_id": part_id,
            "type": "cylinder",
            "params": {"radius": 2, "height": 10, "x": 5, "y": 5, "mode": "cut"},
        },
    )
    assert cut.ok
    assert cut.data["state"] == "ok"
    expected = 1000.0 - math.pi * 4 * 10
    assert math.isclose(cut.data["summary"]["volume"], expected, rel_tol=TOL)
    part = session.document.get_part(part_id)
    assert [feature.name for feature in part.features] == ["方塊1", "圓柱1"]


def test_feature_edit_merges_and_validates_then_volume_updates():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "cylinder", "params": {"radius": 2, "height": 10}},
    )
    feature_id = add.data["feature_id"]
    before_volume = add.data["summary"]["volume"]
    edited = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": feature_id, "params": {"radius": 4}},
    )
    assert edited.ok
    after_volume = edited.data["summary"]["volume"]
    assert math.isclose(after_volume, math.pi * 16 * 10, rel_tol=TOL)
    assert after_volume > before_volume
    # merging keeps untouched keys
    feature = session.document.get_part(part_id).features[0]
    assert feature.params["height"] == 10
    assert feature.params["radius"] == 4


def test_feature_edit_null_deletes_key():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10, "x": 3}},
    )
    feature_id = add.data["feature_id"]
    result = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": feature_id, "params": {"x": None}},
    )
    assert result.ok
    feature = session.document.get_part(part_id).features[0]
    assert feature.params == {"dx": 10, "dy": 10, "dz": 10}


def test_feature_edit_name_only_and_unknown_feature_errors():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 1, "dy": 1, "dz": 1}},
    )
    feature_id = add.data["feature_id"]
    result = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": feature_id, "name": "我的方塊"},
    )
    assert result.ok
    assert session.document.get_part(part_id).features[0].name == "我的方塊"
    unknown = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": "f999", "params": {"x": None}},
    )
    assert not unknown.ok
    assert "找不到特徵" in unknown.message
    assert "f999" in unknown.message


def test_feature_edit_merging_result_must_still_validate():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    feature_id = add.data["feature_id"]
    # schema-invalid merge (dz becomes a dict): rejected before touching the tree
    bad = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": feature_id, "params": {"dz": {"deep": 1}}},
    )
    assert not bad.ok
    assert "dz" in bad.message
    # document untouched
    feature = session.document.get_part(part_id).features[0]
    assert feature.params["dx"] == 10
    assert feature.params["dz"] == 10
    # schema-valid but build-invalid: ok=True, feature keeps the bad expression
    expr = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": feature_id, "params": {"dx": "oops("}},
    )
    assert expr.ok
    assert expr.data["state"] == "error"
    assert "dx" in expr.data["message"]
    assert expr.warnings
    feature = session.document.get_part(part_id).features[0]
    assert feature.params["dx"] == "oops("


def test_feature_delete_removes_and_errors_on_unknown():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    feature_id = add.data["feature_id"]
    result = session.execute("feature_delete", {"part_id": part_id, "feature_id": feature_id})
    assert result.ok
    assert session.document.get_part(part_id).features == []
    unknown = session.execute("feature_delete", {"part_id": part_id, "feature_id": feature_id})
    assert not unknown.ok
    assert "找不到特徵" in unknown.message
    assert feature_id in unknown.message

    unknown_part = session.execute("feature_delete", {"part_id": "zz", "feature_id": feature_id})
    assert not unknown_part.ok
    assert "找不到零件" in unknown_part.message
    assert "zz" in unknown_part.message


def test_feature_suppress_toggles():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    feature_id = add.data["feature_id"]
    suppress = session.execute(
        "feature_suppress", {"part_id": part_id, "feature_id": feature_id}
    )
    assert suppress.ok
    assert session.document.get_part(part_id).features[0].suppressed is True
    unsuppress = session.execute(
        "feature_suppress", {"part_id": part_id, "feature_id": feature_id, "suppressed": False}
    )
    assert unsuppress.ok
    assert session.document.get_part(part_id).features[0].suppressed is False
    # errors
    unknown = session.execute("feature_suppress", {"part_id": part_id, "feature_id": "f888"})
    assert not unknown.ok
    assert "找不到特徵" in unknown.message
    assert "f888" in unknown.message


def test_feature_move_reorders_and_validates_index():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    first = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    second = session.execute(
        "feature_add",
        {
            "part_id": part_id,
            "type": "cylinder",
            "params": {"radius": 2, "height": 10, "x": 5, "y": 5, "mode": "cut"},
        },
    )
    assert second.ok
    first_id = first.data["feature_id"]
    move = session.execute(
        "feature_move", {"part_id": part_id, "feature_id": first_id, "index": 1}
    )
    assert move.ok
    assert move.warnings
    features = session.document.get_part(part_id).features
    assert [f.id for f in features] == [second.data["feature_id"], first_id]
    # T3: summary is fresh — with the box behind the cut it rebuilds alone
    assert math.isclose(move.data["summary"]["volume"], 1000.0, rel_tol=TOL)
    out_of_range = session.execute(
        "feature_move", {"part_id": part_id, "feature_id": first_id, "index": 5}
    )
    assert not out_of_range.ok
    assert "移動特徵失敗" in out_of_range.message
    assert "超出範圍" in out_of_range.message
    assert first_id in out_of_range.message
    assert part_id in out_of_range.message


def test_rollback_set_positions_and_errors():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    add2 = session.execute(
        "feature_add",
        {
            "part_id": part_id,
            "type": "cylinder",
            "params": {"radius": 2, "height": 10, "x": 5, "y": 5, "mode": "cut"},
        },
    )
    assert add2.ok
    assert add2.data["state"] == "ok"
    # T3: summaries are fresh — after rollback bar they reflect the state *then*
    # index=1: rollback bar before the cut → plain box volume
    to_one = session.execute("rollback_set", {"part_id": part_id, "index": 1})
    assert to_one.ok
    assert session.document.get_part(part_id).rollback == 1
    assert math.isclose(to_one.data["summary"]["volume"], 1000.0, rel_tol=TOL)
    # index=0: rollback bar before every feature → nothing built yet
    to_zero = session.execute("rollback_set", {"part_id": part_id, "index": 0})
    assert to_zero.ok
    assert session.document.get_part(part_id).rollback == 0
    assert to_zero.data["summary"] is None
    # index=None: back to the tail → full cut volume
    to_null = session.execute("rollback_set", {"part_id": part_id, "index": None})
    assert to_null.ok
    assert session.document.get_part(part_id).rollback is None
    assert math.isclose(to_null.data["summary"]["volume"], 1000.0 - math.pi * 4 * 10, rel_tol=TOL)
    rails = session.document.get_part(part_id).summary()
    assert math.isclose(rails["volume"], 1000.0 - math.pi * 4 * 10, rel_tol=TOL)
    # errors
    out_of_range = session.execute("rollback_set", {"part_id": part_id, "index": 9})
    assert not out_of_range.ok
    assert "設定回溯失敗" in out_of_range.message
    assert "超出範圍" in out_of_range.message
    assert part_id in out_of_range.message
    bad_part = session.execute("rollback_set", {"part_id": "nope", "index": 0})
    assert not bad_part.ok
    assert "nope" in bad_part.message


def test_param_set_delete_and_expression_reference_affects_volume():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": "w", "dy": 10, "dz": 10}},
    )
    assert add.ok
    base = session.execute("param_set", {"part_id": part_id, "name": "w", "value": 10})
    assert base.ok
    volume_at_10 = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": add.data["feature_id"], "params": {}},
    ).data["summary"]["volume"]
    assert math.isclose(volume_at_10, 1000.0, rel_tol=TOL)
    updated = session.execute("param_set", {"part_id": part_id, "name": "w", "value": 20})
    assert updated.ok
    # the returned summary must reflect the state AFTER param_set ran
    assert updated.data["summary"] is not None
    assert math.isclose(updated.data["summary"]["volume"], 2000.0, rel_tol=TOL)
    volume_at_20 = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": add.data["feature_id"], "params": {}},
    ).data["summary"]["volume"]
    assert math.isclose(volume_at_20, 2000.0, rel_tol=TOL)

    # deleting an unreferenced param keeps the summary consistent with a rebuild
    fresh = session.execute("param_set", {"part_id": part_id, "name": "unused", "value": 5})
    assert fresh.ok
    assert math.isclose(fresh.data["summary"]["volume"], 2000.0, rel_tol=TOL)
    # another feature references "w" via expression, so part summary survives;
    # instead delete the unused param and check the fresh summary matches
    part = session.document.get_part(part_id)
    removed = session.execute("param_delete", {"part_id": part_id, "name": "unused"})
    assert removed.ok
    assert removed.data["summary"] is not None
    assert math.isclose(removed.data["summary"]["volume"], 2000.0, rel_tol=TOL)
    rebuilt = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": add.data["feature_id"], "params": {}},
    )
    assert rebuilt.ok
    assert math.isclose(rebuilt.data["summary"]["volume"], removed.data["summary"]["volume"], rel_tol=TOL)

    # deleting a referenced param: part summary becomes None (feature errors)
    removed_break = session.execute("param_delete", {"part_id": part_id, "name": "w"})
    assert removed_break.ok
    assert removed_break.data["summary"] is None
    broken = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": add.data["feature_id"], "params": {}},
    )
    assert broken.ok  # feature stays in the tree with an error state
    assert broken.data["state"] == "error"
    assert "無效" in broken.data["message"]
    assert "unknown parameter: 'w'" in broken.data["message"]

    # param errors
    reserved = session.execute("param_set", {"part_id": part_id, "name": "sin", "value": 1})
    assert not reserved.ok
    assert "設定參數" in reserved.message and "失敗" in reserved.message
    assert "sin" in reserved.message
    unknown_del = session.execute("param_delete", {"part_id": part_id, "name": "w"})
    assert not unknown_del.ok
    assert "刪除參數" in unknown_del.message and "失敗" in unknown_del.message
    assert "'w'" in unknown_del.message


def test_param_set_expression_string_value():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    session.execute("param_set", {"part_id": part_id, "name": "w", "value": 10})
    result = session.execute(
        "param_set", {"part_id": part_id, "name": "h", "value": "w*2"}
    )
    assert result.ok
    part = session.document.get_part(part_id)
    assert part.params.raw("h") == "w*2"
    assert math.isclose(part.params.evaluate("h"), 20.0, rel_tol=TOL)


def test_feature_add_unknown_type_and_unknown_part_errors():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    unknown_type = session.execute(
        "feature_add", {"part_id": part_id, "type": "torus", "params": {}}
    )
    assert not unknown_type.ok
    assert "參數不正確" in unknown_type.message
    assert "torus" in unknown_type.message
    unknown_part = session.execute(
        "feature_add", {"part_id": "ghost", "type": "box", "params": {}}
    )
    assert not unknown_part.ok
    assert "找不到零件" in unknown_part.message
    assert "ghost" in unknown_part.message


def test_feature_add_param_errors_bad_type_negative_and_bad_expression():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    # dict instead of number: schema error -> ok=False
    wrong = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "cylinder", "params": {"radius": {}, "height": 10}},
    )
    assert not wrong.ok
    assert "radius" in wrong.message
    # negative number: schema-valid, geometric failure -> ok=True with error state
    negative = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "cylinder", "params": {"radius": -2, "height": 10}},
    )
    assert negative.ok  # negative is accepted by schema (number), caught at build
    assert negative.data["state"] == "error"
    assert negative.warnings

    # string that is not a valid expression: build-time failure -> ok=True + error
    bad_expr = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "cylinder", "params": {"radius": "wide", "height": 10}},
    )
    assert bad_expr.ok
    assert bad_expr.data["state"] == "error"
    assert "radius" in bad_expr.data["message"]
    assert bad_expr.warnings

    unexpected = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 1, "dy": 1, "dz": 1, "foo": 1}},
    )
    assert not unexpected.ok


def test_feature_add_cut_without_base_is_ok_with_error_state_and_warnings():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    result = session.execute(
        "feature_add",
        {
            "part_id": part_id,
            "type": "cylinder",
            "params": {"radius": 2, "height": 10, "mode": "cut"},
        },
    )
    assert result.ok
    assert result.data["state"] == "error"
    assert "切除" in result.data["message"]
    assert result.warnings
    # the feature stays in the tree; one undo removes it, a second removes the part
    assert len(session.document.get_part(part_id).features) == 1
    assert session.undo()
    snapshot = session.document.to_dict()
    assert snapshot["parts"][0]["features"] == []
    assert session.undo()
    assert session.document.to_dict()["parts"] == []


def test_feature_add_respects_index_changes_order():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    first = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    second = session.execute(
        "feature_add",
        {
            "part_id": part_id,
            "type": "box",
            "params": {"dx": 5, "dy": 5, "dz": 5},
            "index": 0,
        },
    )
    assert first.ok and second.ok
    features = session.document.get_part(part_id).features
    assert features[0].id == second.data["feature_id"]
    assert features[1].id == first.data["feature_id"]
    # out of bounds
    bad = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 1, "dy": 1, "dz": 1}, "index": 9},
    )
    assert not bad.ok
    assert "加入特徵失敗" in bad.message
    assert "超出範圍" in bad.message
    assert part_id in bad.message


def test_feature_add_stores_params_without_defaults():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    result = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    assert result.ok
    feature = session.document.get_part(part_id).features[0]
    assert feature.params == {"dx": 10, "dy": 10, "dz": 10}


def test_feature_add_deep_copies_caller_params():
    from shincad.sketch.model import Sketch, SketchPlane

    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 10, 10)
    sketch_dict = sketch.to_dict()
    caller = {"sketch": sketch_dict}
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    result = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "sketch", "params": caller},
    )
    assert result.ok
    sketch_dict["name"] = "caller-side 改名"
    sketch_dict["entities"][0]["x"] = 999.0
    feature = session.document.get_part(part_id).features[0]
    assert feature.params["sketch"]["name"] != "caller-side 改名"
    assert feature.params["sketch"]["entities"][0]["x"] == 0.0


def test_feature_edit_deep_copies_caller_params():
    from shincad.sketch.model import Sketch, SketchPlane

    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 10, 10)
    sketch_dict = sketch.to_dict()
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    # the sketch feature exists first; then edit its params in place
    added = session.execute(
        "feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sketch_dict}}
    )
    assert added.ok
    feature_id = session.document.get_part(part_id).features[0].id
    patch = {"sketch": dict(sketch_dict)}
    result = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": feature_id, "params": patch},
    )
    assert result.ok
    patch["sketch"]["name"] = "patch 改名"
    patch["sketch"]["entities"][0]["x"] = 123.0
    feature = session.document.get_part(part_id).features[0]
    assert feature.params["sketch"]["name"] != "patch 改名"
    assert feature.params["sketch"]["entities"][0]["x"] == 0.0


def test_feature_add_default_names_increment_per_type():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 1, "dy": 1, "dz": 1}},
    )
    session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 1, "dy": 1, "dz": 1}},
    )
    session.execute(
        "feature_add",
        {"part_id": part_id, "type": "cylinder", "params": {"radius": 1, "height": 1}},
    )
    # note: 第二個 box 名稱為 方塊2；cylinder 是同 part 的第一個圓柱 → 圓柱1
    assert session.document.get_part(part_id).features[1].name == "方塊2"
    assert session.document.get_part(part_id).features[2].name == "圓柱1"
    # explicit name wins
    named = session.execute(
        "feature_add",
        {
            "part_id": part_id,
            "type": "box",
            "params": {"dx": 1, "dy": 1, "dz": 1},
            "name": "自訂",
        },
    )
    assert named.ok
    assert session.document.get_part(part_id).features[3].name == "自訂"


def test_feature_add_blank_name_treated_as_unspecified():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    blank = session.execute(
        "feature_add",
        {
            "part_id": part_id,
            "type": "box",
            "params": {"dx": 1, "dy": 1, "dz": 1},
            "name": "   ",
        },
    )
    assert blank.ok
    assert session.document.get_part(part_id).features[0].name == "方塊1"
    second = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 2, "dy": 2, "dz": 2}},
    )
    assert second.ok
    assert session.document.get_part(part_id).features[1].name == "方塊2"

    blank_name_edit = session.execute(
        "feature_edit",
        {
            "part_id": part_id,
            "feature_id": blank.data["feature_id"],
            "name": "  ",
        },
    )
    assert not blank_name_edit.ok
    assert "新名稱不可只有空白" in blank_name_edit.message


def test_result_data_is_json_serializable():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    result = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    payload = result.to_dict()
    json.dumps(payload, ensure_ascii=False)


def test_full_scenario_with_suppress_move_rollback_then_undo_redo_roundtrip():
    session = make_session()
    empty = session.document.to_dict()

    part_id = session.execute("part_create", {}).data["part_id"]
    after_part = session.document.to_dict()

    box = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    box_id = box.data["feature_id"]
    after_box = session.document.to_dict()
    assert math.isclose(box.data["summary"]["volume"], 1000.0, rel_tol=TOL)

    cut = session.execute(
        "feature_add",
        {
            "part_id": part_id,
            "type": "cylinder",
            "params": {"radius": 2, "height": 10, "x": 5, "y": 5, "mode": "cut"},
        },
    )
    cut_id = cut.data["feature_id"]
    after_cut = session.document.to_dict()
    assert math.isclose(cut.data["summary"]["volume"], 1000.0 - math.pi * 4 * 10, rel_tol=TOL)

    # edit radius
    edit = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": cut_id, "params": {"radius": 4}},
    )
    assert edit.ok
    after_edit = session.document.to_dict()

    # suppress the cut: volume returns to 1000
    suppress = session.execute(
        "feature_suppress", {"part_id": part_id, "feature_id": cut_id}
    )
    assert suppress.ok
    after_suppress = session.document.to_dict()
    summary = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": box_id, "params": {}},
    ).data["summary"]
    assert math.isclose(summary["volume"], 1000.0, rel_tol=TOL)

    # move the box feature to index 1 (below the cylinder)
    move = session.execute(
        "feature_move", {"part_id": part_id, "feature_id": box_id, "index": 1}
    )
    assert move.ok
    after_move = session.document.to_dict()
    order = [f.id for f in session.document.get_part(part_id).features]
    assert order == [cut_id, box_id]

    # rollback bar at 1: only the first feature is active
    rollback = session.execute("rollback_set", {"part_id": part_id, "index": 1})
    assert rollback.ok
    after_rollback = session.document.to_dict()
    # the only active feature is the cut -> no shape at all
    assert rollback.data["summary"] is None
    part = session.document.get_part(part_id)
    assert part.shape is None
    assert part.statuses[box_id].state == "rolled_back"
    assert part.statuses[cut_id].state == "suppressed"

    # param w and box dx references w
    session.execute("rollback_set", {"part_id": part_id, "index": None})
    after_unrollback = session.document.to_dict()
    param = session.execute("param_set", {"part_id": part_id, "name": "w", "value": 10})
    assert param.ok
    after_w10 = session.document.to_dict()
    ref = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": box_id, "params": {"dx": "w"}},
    )
    assert ref.ok
    after_ref = session.document.to_dict()
    # change w to 20: box grows (the cut stays suppressed the whole time)
    grow = session.execute("param_set", {"part_id": part_id, "name": "w", "value": 20})
    assert grow.ok
    after_grow = session.document.to_dict()
    check = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": box_id, "params": {}},
    )
    assert math.isclose(check.data["summary"]["volume"], 2000.0, rel_tol=TOL)
    assert session.document.get_part(part_id).statuses[cut_id].state == "suppressed"

    # undo all the way back to the empty document; {} edits made no change,
    # so one entry per executed changing command, 11 in total. Undo undoes the
    # newest command first, so after_grow (w=20 applied) is never an undo image.
    undo_images = [
        after_ref,
        after_w10,
        after_unrollback,
        after_rollback,
        after_move,
        after_suppress,
        after_edit,
        after_cut,
        after_box,
        after_part,
        empty,
    ]
    for expected in undo_images:
        assert session.can_undo
        label = session.undo_label
        assert label
        assert session.undo()
        assert session.document.to_dict() == expected

    assert not session.can_undo

    # redo walks the undone trajectory back forward (oldest entry first) and
    # ends at the newest after-state (w=20 applied)
    redo_images = [
        image for image in reversed(undo_images) if image is not empty
    ] + [after_grow]
    for expected in redo_images:
        assert session.redo()
        assert session.document.to_dict() == expected
    assert not session.can_redo


def test_every_failed_command_keeps_document_and_notification_consistent():
    session = make_session()
    part_id = session.execute("part_create", {}).data["part_id"]
    session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    baseline = session.document.to_dict()
    calls: list[int] = []

    def listener(document) -> None:
        calls.append(len(session.history()))

    session.document.add_listener(listener)
    failing = [
        ("feature_add", {"part_id": "ghost", "type": "box", "params": {}}),
        ("feature_delete", {"part_id": part_id, "feature_id": "f999"}),
        ("feature_move", {"part_id": part_id, "feature_id": "f1", "index": 9}),
        ("param_set", {"part_id": part_id, "name": "1bad", "value": 1}),
        ("rollback_set", {"part_id": part_id, "index": 99}),
    ]
    for name, params in failing:
        result = session.execute(name, params)
        assert not result.ok, f"{name} should fail: {params}"
        assert session.document.to_dict() == baseline
    # each failed command still notifies once (restore notification)
    assert len(calls) == len(failing)
    # a failed command never adds undo entries mid-loop
    assert calls == [len(session.history())] * len(failing)
