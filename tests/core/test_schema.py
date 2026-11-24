import re

import pytest

from shincad.core.schema import SchemaError, apply_defaults, validate


def re_escape(pattern: str) -> str:
    return re.escape(pattern)


def test_type_object_pass_and_fail():
    validate({"a": 1}, {"type": "object"})
    with pytest.raises(SchemaError, match="expected object, got int"):
        validate(5, {"type": "object"})

def test_type_string_pass_and_fail():
    validate("hi", {"type": "string"})
    with pytest.raises(SchemaError, match="expected string, got int"):
        validate(3, {"type": "string"})


def test_type_number_accepts_int_and_float_rejects_bool_nan_inf():
    schema = {"type": "number"}
    validate(3, schema)
    validate(3.5, schema)
    with pytest.raises(SchemaError, match="expected number, got bool"):
        validate(True, schema)
    with pytest.raises(SchemaError, match="expected number, got bool"):
        validate(False, schema)
    with pytest.raises(SchemaError, match="expected number, got str"):
        validate("3", schema)
    with pytest.raises(SchemaError, match="expected number"):
        validate(float("nan"), schema)
    with pytest.raises(SchemaError, match="expected number"):
        validate(float("inf"), schema)


def test_type_integer_rejects_bool_and_float():
    schema = {"type": "integer"}
    validate(3, schema)
    with pytest.raises(SchemaError, match="expected integer, got bool"):
        validate(True, schema)
    with pytest.raises(SchemaError, match="expected integer, got float"):
        validate(3.0, schema)


def test_type_boolean_and_null_and_array():
    validate(True, {"type": "boolean"})
    with pytest.raises(SchemaError, match="expected boolean"):
        validate(1, {"type": "boolean"})
    validate(None, {"type": "null"})
    with pytest.raises(SchemaError, match="expected null"):
        validate("x", {"type": "null"})
    validate([1, 2], {"type": "array"})
    with pytest.raises(SchemaError, match="expected array"):
        validate({"a": 1}, {"type": "array"})


def test_type_list_allows_any_member():
    schema = {"type": ["number", "string"]}
    validate(5, schema)
    validate("five", schema)
    with pytest.raises(SchemaError, match=re_escape("expected number or string, got NoneType")):
        validate(None, schema)


def test_type_list_with_unknown_keyword_rejected():
    with pytest.raises(SchemaError, match=re_escape("'float' is not a known type keyword")):
        validate(1, {"type": ["number", "float"]})


def test_unknown_type_str_rejected_with_path():
    with pytest.raises(SchemaError, match=re_escape("$: 'float' is not a known type keyword")):
        validate(1, {"type": "float"})
    with pytest.raises(SchemaError, match=re_escape("$.a: invalid 'type' keyword: 3")):
        validate({"a": 1}, {"type": "object", "properties": {"a": {"type": 3}}})


def test_schema_not_dict_rejected_with_path():
    with pytest.raises(SchemaError, match=re_escape("$: schema must be an object, got NoneType")):
        validate(1, None)
    with pytest.raises(
        SchemaError, match=re_escape("$.a: schema must be an object, got int")
    ):
        validate({"a": 1}, {"type": "object", "properties": {"a": 5}})


def test_apply_defaults_non_dict_rejected():
    with pytest.raises(SchemaError, match=re_escape("$: apply_defaults expects an object value, got list")):
        apply_defaults([1], {})
    with pytest.raises(SchemaError, match=re_escape("$: apply_defaults schema must be an object, got NoneType")):
        apply_defaults({}, None)


def test_properties_and_nested_path():
    schema = {
        "type": "object",
        "properties": {
            "params": {
                "type": "object",
                "properties": {"dx": {"type": "number"}},
            }
        },
    }
    validate({"params": {"dx": 1.5}}, schema)
    with pytest.raises(SchemaError, match=re_escape("$.params.dx: expected number, got str")):
        validate({"params": {"dx": "wide"}}, schema)


def test_required_missing_property():
    schema = {
        "type": "object",
        "properties": {"name": {"type": "string"}, "size": {"type": "number"}},
        "required": ["name", "size"],
    }
    validate({"name": "box", "size": 5}, schema)
    with pytest.raises(SchemaError, match="missing required property 'size'"):
        validate({"name": "box"}, schema)


def test_additional_properties_false_rejects_unknown():
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"a": {"type": "number"}},
    }
    validate({"a": 1}, schema)
    with pytest.raises(SchemaError, match="unexpected property 'b'"):
        validate({"a": 1, "b": 2}, schema)


def test_additional_properties_default_true():
    schema = {"type": "object", "properties": {"a": {"type": "number"}}}
    validate({"a": 1, "extra": [1]}, schema)


def test_enum():
    schema = {"type": "string", "enum": ["mm", "inch"]}
    validate("mm", schema)
    with pytest.raises(SchemaError, match="not in enum"):
        validate("cm", schema)
    validate(2, {"enum": [1, 2, 3]})
    with pytest.raises(SchemaError, match="not in enum"):
        validate(4, {"enum": [1, 2, 3]})


def test_minimum_and_maximum_and_exclusive_minimum():
    with pytest.raises(SchemaError, match="below minimum"):
        validate(1, {"type": "number", "minimum": 2})
    validate(2, {"type": "number", "minimum": 2})
    with pytest.raises(SchemaError, match="above maximum"):
        validate(3, {"type": "number", "maximum": 2})
    validate(2, {"type": "number", "maximum": 2})
    with pytest.raises(SchemaError, match="not above exclusive minimum"):
        validate(2, {"type": "number", "exclusiveMinimum": 2})
    validate(2.001, {"type": "number", "exclusiveMinimum": 2})


def test_items_nested_index_path():
    schema = {
        "type": "array",
        "items": {"type": "array", "items": {"type": "number"}},
    }
    validate([[1, 2], [3]], schema)
    with pytest.raises(SchemaError, match=re_escape("$[1][0]: expected number, got str")):
        validate([[1], ["x"]], schema)


def test_min_items_and_max_items():
    with pytest.raises(SchemaError, match="below minItems"):
        validate([1], {"type": "array", "minItems": 2})
    validate([1, 2], {"type": "array", "minItems": 2})
    with pytest.raises(SchemaError, match="above maxItems"):
        validate([1, 2, 3], {"type": "array", "maxItems": 2})
    validate([1, 2], {"type": "array", "maxItems": 2})


def test_min_length():
    with pytest.raises(SchemaError, match="below minLength"):
        validate("ab", {"type": "string", "minLength": 3})
    validate("abc", {"type": "string", "minLength": 3})


def test_unknown_keywords_ignored():
    schema = {
        "type": "number",
        "description": "a size",
        "default": 5,
        "title": "size",
        "examples": [1],
    }
    validate(7, schema)
    validate("anything", {"description": "no type here", "title": "t"})


def test_apply_defaults_fills_missing_keys_only():
    schema = {
        "type": "object",
        "properties": {
            "a": {"type": "number", "default": 5},
            "b": {"type": "string", "default": "hi"},
            "c": {"type": "boolean"},
        },
    }
    result = apply_defaults({"c": False}, schema)
    assert result == {"a": 5, "b": "hi", "c": False}


def test_apply_defaults_does_not_mutate_original():
    original = {"a": 1}
    schema = {"type": "object", "properties": {"a": {"default": 9}, "b": {"default": 2}}}
    result = apply_defaults(original, schema)
    assert result == {"a": 1, "b": 2}
    assert original == {"a": 1}


def test_apply_defaults_default_values_are_copies():
    schema = {"type": "object", "properties": {"plane": {"default": {"axis": [1, 0, 0]}}}}
    result = apply_defaults({}, schema)
    result["plane"]["axis"].append(9)
    assert schema["properties"]["plane"]["default"] == {"axis": [1, 0, 0]}


def test_apply_defaults_list_defaults_copied():
    schema = {"type": "object", "properties": {"tags": {"type": "array", "default": [1]}}}
    result = apply_defaults({}, schema)
    result["tags"].append(2)
    assert schema["properties"]["tags"]["default"] == [1]


def test_validate_top_level_non_object_raises():
    with pytest.raises(SchemaError, match="expected object"):
        validate([1], {"type": "object", "properties": {"a": {}}})


def test_validate_nested_object_inside_array():
    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
        },
    }
    validate([{"id": "a"}], schema)
    with pytest.raises(SchemaError, match="missing required property 'id'"):
        validate([{"x": 1}], schema)


def test_schema_error_is_value_error():
    assert issubclass(SchemaError, ValueError)
    with pytest.raises(ValueError):
        validate(1, {"type": "string"})


# ------------------------------------------------------------------ fix round 1


def test_huge_int_accepted_for_number():
    validate(10**400, {"type": "number"})
    validate(-(10**400), {"type": "number"})


def test_huge_int_against_int_bounds_no_overflow():
    validate(10**400, {"type": "number", "maximum": 10**401})
    validate(10**400, {"type": "number", "minimum": 0})
    validate(-10**400, {"type": "number", "minimum": -(10**401)})
    with pytest.raises(SchemaError, match="above maximum"):
        validate(10**400, {"type": "number", "maximum": 10**399})
    with pytest.raises(SchemaError, match="below minimum"):
        validate(-10**400, {"type": "number", "minimum": -(10**399)})
    with pytest.raises(SchemaError, match="not above exclusive minimum"):
        validate(10**400, {"type": "number", "exclusiveMinimum": 10**400})


def test_huge_int_against_float_bounds_no_overflow():
    validate(10**400, {"type": "number", "minimum": 0.5})
    validate(-10**400, {"type": "number", "maximum": 0.5})
    with pytest.raises(SchemaError, match="below minimum"):
        validate(-10**400, {"type": "number", "minimum": 5.5})
    with pytest.raises(SchemaError, match="above maximum"):
        validate(10**400, {"type": "number", "maximum": 5.5})


def test_number_type_rejects_non_finite_float_only():
    validate(10**400, {"type": "number"})
    with pytest.raises(SchemaError, match="expected number"):
        validate(float("inf"), {"type": "number"})
    with pytest.raises(SchemaError, match="expected number"):
        validate(float("nan"), {"type": "number"})


def test_enum_bool_not_equal_to_number():
    validate(True, {"enum": [True]})
    validate(False, {"enum": [False, "off"]})
    with pytest.raises(SchemaError, match="not in enum"):
        validate(True, {"enum": [1]})
    with pytest.raises(SchemaError, match="not in enum"):
        validate(False, {"enum": [0]})
    with pytest.raises(SchemaError, match="not in enum"):
        validate(1, {"enum": [True]})
    with pytest.raises(SchemaError, match="not in enum"):
        validate(0, {"enum": [False]})


def test_enum_int_and_float_equal():
    validate(1, {"enum": [1.0]})
    validate(1.0, {"enum": [1]})
    validate(2.5, {"enum": [2.5]})


def test_enum_non_number_types_strict():
    validate("a", {"enum": ["a"]})
    validate(None, {"enum": [None]})
    with pytest.raises(SchemaError, match="not in enum"):
        validate(1, {"enum": ["1"]})
    with pytest.raises(SchemaError, match="not in enum"):
        validate(1, {"enum": [[1]]})
    with pytest.raises(SchemaError, match="not in enum"):
        validate("a", {"enum": [{"a": "a"}]})
    validate([1, "x", 2.0], {"enum": [[1.0, "x", 2]]})
    validate({"n": 1}, {"enum": [{"n": 1.0}]})
