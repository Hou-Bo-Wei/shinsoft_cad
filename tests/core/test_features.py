import math

import pytest

from shincad.core.features import (
    BuildContext,
    Feature,
    FeatureError,
    FeatureType,
    get_feature_type,
    list_feature_types,
    register_feature_type,
)
from shincad.core.params import ParameterTable


def test_feature_to_dict_roundtrip():
    feature = Feature(
        id="f1",
        type="box",
        name="方塊",
        params={"dx": 10, "dy": "w*2", "dz": 5.5, "nested": {"a": [1, 2]}},
        suppressed=True,
    )
    d = feature.to_dict()
    restored = Feature.from_dict(d)
    assert restored == feature
    assert restored.params["nested"]["a"] == [1, 2]


def test_to_dict_is_json_safe_and_deep_copies():
    params = {"dx": 10, "nested": {"a": [1, 2]}}
    feature = Feature(id="f1", type="box", name="b", params=params)
    d = feature.to_dict()
    import json

    json.dumps(d)
    d["params"]["nested"]["a"].append(3)
    d["params"]["dx"] = 999
    assert feature.params["nested"]["a"] == [1, 2]
    assert feature.params["dx"] == 10
    assert d["suppressed"] is False


def test_from_dict_missing_required_keys_raise():
    for missing in ("id", "type", "name", "params"):
        full = {"id": "f1", "type": "box", "name": "b", "params": {"dx": 1}}
        del full[missing]
        with pytest.raises(ValueError, match=missing):
            Feature.from_dict(full)


def test_from_dict_rejects_invalid_id_type_name():
    bad_values = [None, "", 123, ["x"]]
    for value in bad_values:
        for key in ("id", "type", "name"):
            d = {"id": "f1", "type": "box", "name": "b", "params": {"dx": 1}}
            d[key] = value
            with pytest.raises(ValueError, match=key):
                Feature.from_dict(d)


def test_from_dict_rejects_non_dict_params():
    for value in (None, "dx=1", [1], 3.5):
        d = {"id": "f1", "type": "box", "name": "b", "params": {"dx": 1}}
        d["params"] = value
        with pytest.raises(ValueError, match="params"):
            Feature.from_dict(d)


def test_from_dict_rejects_non_bool_suppressed():
    for value in ("true", 1, None):
        d = {"id": "f1", "type": "box", "name": "b", "params": {"dx": 1}, "suppressed": value}
        with pytest.raises(ValueError, match="suppressed"):
            Feature.from_dict(d)
    feature = Feature.from_dict({"id": "f1", "type": "box", "name": "b", "params": {}})
    assert feature.suppressed is False


def test_from_dict_defaults_suppressed_false_and_ignores_unknown_keys():
    feature = Feature.from_dict(
        {"id": "f1", "type": "box", "name": "b", "params": {"dx": 1}, "extra": "ignored"}
    )
    assert feature.suppressed is False
    assert not hasattr(feature, "extra")


def test_build_context_num_expression():
    table = ParameterTable()
    table.set("width", 10.0)
    feature = Feature(id="f1", type="box", name="b", params={"dx": "width/2"})
    ctx = BuildContext(table, feature, None)
    assert math.isclose(ctx.num("dx"), 5.0)
    assert ctx.num("missing", 3.0) == 3.0


def test_build_context_num_missing_key_raises():
    feature = Feature(id="f1", type="box", name="b", params={})
    ctx = BuildContext(ParameterTable(), feature, None)
    with pytest.raises(FeatureError, match="dx"):
        ctx.num("dx")


def test_build_context_num_invalid_expression_raises_feature_error():
    feature = Feature(id="f1", type="box", name="b", params={"dx": "width*"})
    ctx = BuildContext(ParameterTable(), feature, None)
    with pytest.raises(FeatureError, match="無效"):
        ctx.num("dx")


def test_build_context_num_non_finite_raises_feature_error(monkeypatch):
    table = ParameterTable()
    monkeypatch.setattr(
        ParameterTable, "evaluate", lambda self, expr: float("inf"), raising=False
    )
    feature = Feature(id="f1", type="box", name="b", params={"dx": 5})
    ctx = BuildContext(table, feature, None)
    with pytest.raises(FeatureError, match="有限"):
        ctx.num("dx")


def test_build_context_positive_rejects_non_finite_default():
    feature = Feature(id="f1", type="box", name="b", params={})
    ctx = BuildContext(ParameterTable(), feature, None)
    with pytest.raises(FeatureError, match="有限"):
        ctx.positive("a", float("inf"))


def test_build_context_num_parameter_error_wrapped():
    table = ParameterTable()
    table.set("width", 10.0)
    feature = Feature(id="f1", type="box", name="b", params={"dx": "unknown_param*2"})
    ctx = BuildContext(table, feature, None)
    with pytest.raises(FeatureError) as exc_info:
        ctx.num("dx")
    assert exc_info.value.__cause__ is None
    assert "unknown_param" in str(exc_info.value)
    assert type(exc_info.value) is FeatureError


def test_build_context_positive_rejects_non_positive():
    feature = Feature(id="f1", type="box", name="b", params={"a": 0, "b": -1.5})
    ctx = BuildContext(ParameterTable(), feature, None)
    with pytest.raises(FeatureError, match="a"):
        ctx.positive("a")
    with pytest.raises(FeatureError, match="b"):
        ctx.positive("b")
    missing = Feature(id="f2", type="box", name="b", params={})
    ctx2 = BuildContext(ParameterTable(), missing, None)
    assert math.isclose(ctx2.positive("a", 2.0), 2.0)


def test_build_context_choice():
    feature = Feature(id="f1", type="box", name="b", params={"mode": "cut"})
    ctx = BuildContext(ParameterTable(), feature, None)
    assert ctx.choice("mode", ("add", "cut"), "add") == "cut"
    assert ctx.choice("axis", ("x", "y", "z"), "z") == "z"
    bad = Feature(id="f2", type="box", name="b", params={"mode": "weird"})
    with pytest.raises(FeatureError, match="mode"):
        BuildContext(ParameterTable(), bad, None).choice("mode", ("add", "cut"), "add")


def test_register_feature_type_duplicate_and_replace():
    seen = [ft.name for ft in list_feature_types()]
    assert "box" in seen
    ft = get_feature_type("box")
    with pytest.raises(ValueError, match="box"):
        register_feature_type(ft)
    assert get_feature_type("box") is ft


def test_register_feature_type_replace_slots_new_object():
    original = get_feature_type("box")
    try:
        impostor = FeatureType(
            name="box", label="假方塊", schema=original.schema, build=original.build
        )
        register_feature_type(impostor, replace=True)
        assert get_feature_type("box") is impostor
        assert get_feature_type("box") is not original
        assert get_feature_type("box").label == "假方塊"
    finally:
        register_feature_type(original, replace=True)
    assert get_feature_type("box") is original


def test_get_feature_type_unknown_raises():
    with pytest.raises(KeyError, match="no_such_type"):
        get_feature_type("no_such_type")
