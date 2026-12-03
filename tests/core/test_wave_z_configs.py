"""Wave Z: part configurations (設定組態) and the design table, engine level (no Qt)."""

from __future__ import annotations

import json

import pytest

import shincad.sketch  # noqa: F401  (registers the sketch/extrude feature types)
from shincad.core import configurations
from shincad.core.configurations import DEFAULT_CONFIG_NAME
from shincad.core.document import Document, Part
from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane

W, D, H = 40.0, 30.0, 10.0


def ok(result):
    assert result.ok, result.message
    return result.data


def volume(part) -> float:
    return part.summary()["volume"]


@pytest.fixture
def rig():
    """A part: a 40 x 30 sketch (dimensioned) extruded 10 mm (``base``), plus a Ø10 blind hole of 5 mm (``boss``); parameter w = 40."""
    session = Session()
    part_id = ok(session.execute("part_create", {"name": "plate"}))["part_id"]
    sketch = Sketch(SketchPlane.named("top"))
    r = sketch.add_rectangle(0, 0, W, D)
    hd = sketch.add_constraint("hdistance", [r.p1, r.p2], W)
    sketch.add_constraint("vdistance", [r.p1, r.p4], D)
    sk1 = ok(session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}, "name": "底板草圖"}))["feature_id"]
    base = ok(session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sk1, "depth": H}, "name": "底板"}))["feature_id"]
    circle = Sketch(SketchPlane.named("top"))
    circle.add_circle_xy(20, 15, 5)
    sk2 = ok(session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": circle.to_dict()}}))["feature_id"]
    boss = ok(session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sk2, "depth": 5, "mode": "cut"}, "name": "凸台"}))["feature_id"]
    ok(session.execute("param_set", {"part_id": part_id, "name": "w", "value": 7}))
    part = session.document.parts[0]
    session.ids = {"part": part_id, "sk1": sk1, "base": base, "sk2": sk2, "boss": boss, "hd": hd}
    return session, part


def call(session, command, /, **params):
    params.setdefault("part_id", session.ids["part"])
    return session.execute(command, params)


PI25 = 3.141592653589793 * 25


def vol(width=W, height=H, pocket=5.0):
    """Volume of the plate (width x 30 x height) with the Ø10 hole of depth ``pocket``."""
    return width * D * height - PI25 * pocket


BASE_VOLUME = vol()


def cur(session):
    """The part object (a restore replaces the part objects, so tests that undo must fetch it again)."""
    return session.document.parts[0]


# -- model -----------------------------------------------------------------------------------------------------------


def test_a_plain_part_has_only_the_default_configuration_and_writes_nothing_extra(rig):
    session, part = rig
    assert part.configs.names() == [DEFAULT_CONFIG_NAME]
    assert part.configs.active == DEFAULT_CONFIG_NAME
    assert "configurations" not in part.to_dict()
    assert volume(part) == pytest.approx(BASE_VOLUME, rel=1e-4)


def test_an_old_file_without_configurations_loads_with_only_the_default(tmp_path, rig):
    session, part = rig
    path = tmp_path / "old.shcad"
    save_document(session.document, path)
    loaded = load_document(path).parts[0]
    assert loaded.configs.names() == [DEFAULT_CONFIG_NAME] and not loaded.configs.multi
    assert volume(loaded) == pytest.approx(BASE_VOLUME, rel=1e-4)


def test_add_activate_and_switching_changes_the_volume(rig):
    session, part = rig
    data = ok(call(session, "config_add", name="厚板"))
    assert data["configs"] == [DEFAULT_CONFIG_NAME, "厚板"] and data["active"] == DEFAULT_CONFIG_NAME
    ok(call(session, "config_activate", name="厚板"))
    assert part.configs.active == "厚板"
    ok(call(session, "feature_edit", feature_id=session.ids["base"], params={"depth": 20}))
    assert volume(part) == pytest.approx(vol(height=20), rel=1e-4)
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    assert part.find(session.ids["base"]).params["depth"] == H
    assert volume(part) == pytest.approx(BASE_VOLUME, rel=1e-4)
    ok(call(session, "config_activate", name="厚板"))
    assert part.find(session.ids["base"]).params["depth"] == 20


def test_switching_is_one_undo_step(rig):
    session, part = rig
    ok(call(session, "config_add", name="B"))
    ok(call(session, "config_set_value", config="B", kind="feature_param", feature_id=session.ids["base"], key="depth", value=25))
    ok(call(session, "config_activate", name="B"))
    assert volume(part) == pytest.approx(vol(height=25), rel=1e-4)
    assert session.undo_label == "切換組態"
    assert session.undo()
    part = cur(session)
    assert part.configs.active == DEFAULT_CONFIG_NAME and volume(part) == pytest.approx(BASE_VOLUME, rel=1e-4)
    assert session.redo()
    part = cur(session)
    assert part.configs.active == "B" and part.find(session.ids["base"]).params["depth"] == 25


def test_editing_a_dimension_in_a_non_default_configuration_overrides_only_that_one(rig):
    session, part = rig
    ok(call(session, "config_add", name="B", activate=True))
    ok(call(session, "feature_edit", feature_id=session.ids["boss"], params={"depth": 9}))
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    assert part.find(session.ids["boss"]).params["depth"] == 5
    stored = part.to_dict()["configurations"]["items"][1]
    assert stored["features"] == {session.ids["boss"]: {"set": {"depth": 9}, "remove": []}}


def test_scope_all_in_a_non_default_configuration_changes_every_configuration(rig):
    session, part = rig
    ok(call(session, "config_add", name="B"))
    ok(call(session, "config_add", name="C"))
    ok(call(session, "config_set_value", config="C", kind="feature_param", feature_id=session.ids["base"], key="depth", value=30))
    ok(call(session, "config_activate", name="B"))
    ok(call(session, "feature_edit", feature_id=session.ids["base"], params={"depth": 12}, config_scope="all"))
    for name in (DEFAULT_CONFIG_NAME, "B", "C"):
        ok(call(session, "config_activate", name=name))
        assert part.find(session.ids["base"]).params["depth"] == 12, name


def test_scope_this_in_the_default_keeps_the_values_of_the_other_configurations(rig):
    session, part = rig
    ok(call(session, "config_add", name="B"))
    ok(call(session, "feature_edit", feature_id=session.ids["base"], params={"depth": 15}, config_scope="this"))
    assert part.find(session.ids["base"]).params["depth"] == 15
    ok(call(session, "config_activate", name="B"))
    assert part.find(session.ids["base"]).params["depth"] == H  # B kept the old value
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    ok(call(session, "feature_edit", feature_id=session.ids["boss"], params={"depth": 8}))  # auto in the default = all
    ok(call(session, "config_activate", name="B"))
    assert part.find(session.ids["boss"]).params["depth"] == 8


def test_a_value_the_configuration_does_not_override_follows_the_default(rig):
    session, part = rig
    ok(call(session, "config_add", name="B", activate=True))
    ok(call(session, "feature_edit", feature_id=session.ids["boss"], params={"depth": 9}))
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    ok(call(session, "feature_edit", feature_id=session.ids["base"], params={"depth": 14}))
    ok(call(session, "config_activate", name="B"))
    assert part.find(session.ids["base"]).params["depth"] == 14 and part.find(session.ids["boss"]).params["depth"] == 9


# -- suppression, parameters, material, description ----------------------------------------------------------------


def test_suppression_applies_to_the_active_configuration(rig):
    session, part = rig
    ok(call(session, "config_add", name="無凸台", activate=True))
    ok(call(session, "feature_suppress", feature_id=session.ids["boss"], suppressed=True))
    assert part.statuses[session.ids["boss"]].state == "suppressed"
    assert volume(part) == pytest.approx(vol(pocket=0), rel=1e-4)
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    assert part.statuses[session.ids["boss"]].state == "ok" and not part.find(session.ids["boss"]).suppressed
    assert volume(part) == pytest.approx(BASE_VOLUME, rel=1e-4)
    # suppressing in the default configuration does not touch the other one
    ok(call(session, "feature_suppress", feature_id=session.ids["base"], suppressed=True))
    ok(call(session, "config_activate", name="無凸台"))
    assert not part.find(session.ids["base"]).suppressed and part.find(session.ids["boss"]).suppressed


def test_feature_suppress_can_target_another_configuration(rig):
    session, part = rig
    ok(call(session, "config_add", name="B"))
    ok(call(session, "feature_suppress", feature_id=session.ids["boss"], suppressed=True, config="B"))
    assert part.configs.active == DEFAULT_CONFIG_NAME and not part.find(session.ids["boss"]).suppressed
    ok(call(session, "config_activate", name="B"))
    assert part.find(session.ids["boss"]).suppressed
    bad = call(session, "feature_suppress", feature_id=session.ids["boss"], config="沒有")
    assert not bad.ok and "沒有" in bad.message


def test_parameter_table_values_per_configuration(rig):
    session, part = rig
    ok(call(session, "feature_edit", feature_id=session.ids["boss"], params={"depth": "w"}))  # the boss is w mm tall
    assert volume(part) == pytest.approx(vol(pocket=7), rel=1e-4)
    ok(call(session, "config_add", name="B"))
    ok(call(session, "config_set_value", config="B", kind="param", name="w", value=2))
    ok(call(session, "config_activate", name="B"))
    assert part.params.raw("w") == 2
    assert volume(part) == pytest.approx(vol(pocket=2), rel=1e-4)
    ok(call(session, "param_set", name="w", value=3))  # auto: a non-default configuration -> only B
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    assert part.params.raw("w") == 7
    ok(call(session, "config_set_value", config="B", kind="param", name="w", clear=True))
    ok(call(session, "config_activate", name="B"))
    assert part.params.raw("w") == 7  # inherits again
    assert not call(session, "config_set_value", config="B", kind="param", name="nope", value=1).ok


def test_material_and_description_per_configuration(rig, tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))
    session, part = rig
    ok(call(session, "part_material_set", name="鋼 AISI 1020"))
    ok(call(session, "config_add", name="鋁版", description="鋁合金版本"))
    ok(call(session, "config_set_value", config="鋁版", kind="material", value="鋁合金 6061"))
    assert part.material["name"] == "鋼 AISI 1020" and part.description == ""
    ok(call(session, "config_activate", name="鋁版"))
    assert part.material["name"] == "鋁合金 6061" and part.description == "鋁合金版本"
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    ok(call(session, "config_set_value", config="鋁版", kind="material", clear=True))
    ok(call(session, "config_activate", name="鋁版"))
    assert part.material["name"] == "鋼 AISI 1020"
    assert not call(session, "config_set_value", config=DEFAULT_CONFIG_NAME, kind="material", clear=True).ok
    part = cur(session)  # a failed command restores the document: new part objects
    ok(call(session, "config_set_value", config="鋁版", kind="description", value="改過的說明"))
    assert part.description == "改過的說明"


def test_a_sketch_dimension_edited_in_a_configuration_moves_the_geometry_of_that_one_only(rig):
    session, part = rig
    ok(call(session, "config_add", name="寬", activate=True))
    from shincad.sketch.config_dims import set_dimension_value

    wide = set_dimension_value(part.find(session.ids["sk1"]).params["sketch"], session.ids["hd"], 60.0)
    ok(call(session, "feature_edit", feature_id=session.ids["sk1"], params={"sketch": wide}))
    assert volume(part) == pytest.approx(vol(width=60), rel=1e-4)
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    assert volume(part) == pytest.approx(BASE_VOLUME, rel=1e-4)


# -- the list ---------------------------------------------------------------------------------------------------------


def test_names_rename_delete_rules(rig):
    session, part = rig
    ok(call(session, "config_add", name="B"))
    assert not call(session, "config_add", name="B").ok
    assert not call(session, "config_add", name=" 空白 ").ok
    part = cur(session)
    ok(call(session, "config_rename", name="B", new_name="大"))
    ok(call(session, "config_activate", name="大"))
    ok(call(session, "config_rename", name="大", new_name="特大"))
    assert part.configs.active == "特大"
    assert not call(session, "config_delete", name="特大").ok  # in use
    assert not call(session, "config_delete", name=DEFAULT_CONFIG_NAME).ok
    part = cur(session)
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    ok(call(session, "config_delete", name="特大"))
    assert part.configs.names() == [DEFAULT_CONFIG_NAME] and "configurations" not in part.to_dict()
    ok(call(session, "config_rename", name=DEFAULT_CONFIG_NAME, new_name="標準"))
    assert part.configs.active == "標準"


def test_add_copies_the_active_configuration(rig):
    session, part = rig
    ok(call(session, "config_add", name="B", activate=True))
    ok(call(session, "feature_edit", feature_id=session.ids["base"], params={"depth": 22}))
    ok(call(session, "config_add", name="B2"))  # copy of the active B
    ok(call(session, "config_add", name="C", copy_from=DEFAULT_CONFIG_NAME))
    ok(call(session, "config_activate", name="B2"))
    assert part.find(session.ids["base"]).params["depth"] == 22
    ok(call(session, "config_activate", name="C"))
    assert part.find(session.ids["base"]).params["depth"] == H


def test_a_feature_added_in_a_configuration_is_shared_and_a_deleted_one_is_forgotten(rig):
    session, part = rig
    ok(call(session, "config_add", name="B", activate=True))
    ok(call(session, "feature_edit", feature_id=session.ids["boss"], params={"depth": 9}))
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_circle_xy(5, 5, 2)
    sk3 = ok(call(session, "feature_add", type="sketch", params={"sketch": sketch.to_dict()}))["feature_id"]
    extra = ok(call(session, "feature_add", type="extrude", params={"sketch": sk3, "depth": 3}, name="額外"))["feature_id"]
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    assert extra in part.statuses and part.statuses[extra].state == "ok" and part.find(extra).params["depth"] == 3
    ok(call(session, "config_activate", name="B"))
    ok(call(session, "feature_delete", feature_id=session.ids["boss"]))
    assert session.ids["boss"] not in part.to_dict()["configurations"]["items"][1].get("features", {})


# -- save / reopen ---------------------------------------------------------------------------------------------------


def test_save_and_reopen_keep_configurations_and_the_active_one(tmp_path, rig):
    session, part = rig
    ok(call(session, "config_add", name="B", description="薄"))
    ok(call(session, "config_set_value", config="B", kind="feature_param", feature_id=session.ids["base"], key="depth", value=4))
    ok(call(session, "config_set_value", config="B", kind="suppressed", feature_id=session.ids["boss"], value=True))
    ok(call(session, "config_activate", name="B"))
    path = tmp_path / "multi.shcad"
    save_document(session.document, path)
    raw = json.dumps(session.document.to_dict())
    assert '"configurations"' in raw
    loaded = load_document(path).parts[0]
    assert loaded.configs.names() == [DEFAULT_CONFIG_NAME, "B"] and loaded.configs.active == "B"
    assert loaded.find(session.ids["base"]).params["depth"] == 4
    assert volume(loaded) == pytest.approx(vol(height=4, pocket=0), rel=1e-4)
    assert loaded.description == "薄"
    # the saved base data is the default configuration's
    assert loaded.to_dict()["features"][1]["params"]["depth"] == H
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    assert volume(part) == pytest.approx(BASE_VOLUME, rel=1e-4)
    assert loaded.to_dict() == json.loads(json.dumps(loaded.to_dict()))


def test_undo_restores_a_configuration_edit(rig):
    session, part = rig
    ok(call(session, "config_add", name="B", activate=True))
    ok(call(session, "feature_edit", feature_id=session.ids["base"], params={"depth": 33}))
    assert session.undo()
    part = cur(session)
    assert part.find(session.ids["base"]).params["depth"] == H and part.configs.active == "B"
    assert session.undo() and session.undo()
    assert cur(session).configs.names() == [DEFAULT_CONFIG_NAME]


# -- rebuild cache ---------------------------------------------------------------------------------------------------


def test_switching_back_to_a_configuration_reuses_the_cached_build(rig, monkeypatch):
    session, part = rig
    configurations.cache_clear()
    ok(call(session, "config_add", name="B"))
    ok(call(session, "config_set_value", config="B", kind="feature_param", feature_id=session.ids["base"], key="depth", value=18))
    calls = []
    original = Part._rebuild_uncached
    monkeypatch.setattr(Part, "_rebuild_uncached", lambda self: (calls.append(1), original(self))[1])
    ok(call(session, "config_activate", name="B"))
    first = len(calls)
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    ok(call(session, "config_activate", name="B"))
    ok(call(session, "config_activate", name=DEFAULT_CONFIG_NAME))
    assert len(calls) == first  # every later switch hit the cache
    assert volume(part) == pytest.approx(BASE_VOLUME, rel=1e-4)


# -- design table ----------------------------------------------------------------------------------------------------


def test_design_table_creates_configurations_in_one_step(rig):
    session, part = rig
    columns = ["w", "depth@底板", "$壓縮@凸台", "$說明"]
    rows = [
        {"config": DEFAULT_CONFIG_NAME, "values": [7, 10, "恢復壓縮", "標準"]},
        {"config": "高", "values": [3, 30, "恢復壓縮", "高版"]},
        {"config": "平", "values": ["", 5, "壓縮", ""]},
    ]
    data = ok(call(session, "design_table_set", columns=columns, rows=rows))
    assert data["created"] == ["高", "平"]
    assert session.undo_label == "套用設計表格"
    assert session.undo() and cur(session).configs.names() == [DEFAULT_CONFIG_NAME]  # one step
    assert session.redo()
    part = cur(session)
    ok(call(session, "config_activate", name="高"))
    assert part.params.raw("w") == 3 and part.find(session.ids["base"]).params["depth"] == 30 and part.description == "高版"
    ok(call(session, "config_activate", name="平"))
    assert part.params.raw("w") == 7  # empty cell: inherits
    assert part.find(session.ids["boss"]).suppressed and volume(part) == pytest.approx(vol(height=5, pocket=0), rel=1e-4)


def test_design_table_is_atomic(rig):
    session, part = rig
    rows = [{"config": "好", "values": [3]}, {"config": "壞", "values": ["not a (number"]}]
    assert not call(session, "design_table_set", columns=["w"], rows=rows).ok
    part = cur(session)
    assert part.configs.names() == [DEFAULT_CONFIG_NAME] and part.params.raw("w") == 7
    assert not call(session, "design_table_set", columns=["不存在"], rows=[{"config": "X", "values": [1]}]).ok
    assert not call(session, "design_table_set", columns=["w"], rows=[{"config": "X", "values": [1, 2]}]).ok
    assert not call(session, "design_table_set", columns=["$壓縮@凸台"], rows=[{"config": "X", "values": ["也許"]}]).ok


def test_design_table_sets_sketch_dimensions_and_material(rig, tmp_path, monkeypatch):
    monkeypatch.setenv("SHINCAD_MATERIALS", str(tmp_path / "materials.json"))
    session, part = rig
    hd = session.ids["hd"]
    rows = [{"config": "寬", "values": [60, "鋁合金 6061"]}]
    ok(call(session, "design_table_set", columns=[f"{hd}@底板草圖", "$材質"], rows=rows))
    ok(call(session, "config_activate", name="寬"))
    assert volume(part) == pytest.approx(vol(width=60), rel=1e-4)
    assert part.material["name"] == "鋁合金 6061"
    bad = call(session, "design_table_set", columns=[f"{hd}@底板草圖"], rows=[{"config": "寬", "values": [-5]}])
    assert not bad.ok


def test_design_table_get_and_csv_round_trip(rig):
    from shincad.core import design_table as dt

    session, part = rig
    ok(call(session, "design_table_set", columns=["w", "depth@底板"], rows=[{"config": "B", "values": [3, 25]}]))
    data = ok(call(session, "design_table_get", columns=["w", "depth@底板", "$壓縮@凸台", "$材質", "$說明"]))
    assert data["rows"][0] == {"config": DEFAULT_CONFIG_NAME, "values": [7, 10, "恢復壓縮", "", ""]}
    assert data["rows"][1]["values"][:2] == [3, 25]
    assert "depth@底板" in data["available_columns"] and "$壓縮@底板" in data["available_columns"]
    assert any(c.endswith("@底板草圖") for c in data["available_columns"])
    text = dt.table_csv(data["columns"], data["rows"])
    columns, rows = dt.parse_csv("﻿" + text)
    assert columns == data["columns"] and [r["config"] for r in rows] == [DEFAULT_CONFIG_NAME, "B"]
    ok(call(session, "config_delete", name="B"))
    ok(call(session, "design_table_set", columns=columns, rows=rows))  # the CSV text applies as it is
    ok(call(session, "config_activate", name="B"))
    assert part.params.raw("w") == 3 and part.find(session.ids["base"]).params["depth"] == 25


def test_design_table_delete_missing(rig):
    session, part = rig
    ok(call(session, "design_table_set", columns=["w"], rows=[{"config": "A", "values": [1]}, {"config": "B", "values": [2]}]))
    ok(call(session, "config_activate", name="B"))
    ok(call(session, "design_table_set", columns=["w"], rows=[{"config": "A", "values": [1]}], delete_missing=True))
    assert part.configs.names() == [DEFAULT_CONFIG_NAME, "A"] and part.configs.active == DEFAULT_CONFIG_NAME


def test_ai_tools_list_the_configuration_commands(rig):
    session, _ = rig
    names = {t["function"]["name"] for t in session.registry.tool_schemas()}
    assert {"config_add", "config_rename", "config_delete", "config_activate", "config_set_value", "design_table_set"} <= names
    schema = next(t for t in session.registry.tool_schemas() if t["function"]["name"] == "feature_suppress")
    assert "config_scope" in schema["function"]["parameters"]["properties"]
