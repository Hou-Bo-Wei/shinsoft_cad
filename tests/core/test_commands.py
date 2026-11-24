"""Tests for the command registry and tool schema generation."""

from __future__ import annotations

import json

import pytest

import shincad.core  # noqa: F401  (registers built-in feature types)
from shincad.core.commands import (
    CommandRegistry,
    CommandResult,
    CommandSpec,
    default_registry,
)
from shincad.core.schema import SchemaError, validate


def make_spec(name: str = "test_cmd", schema: dict | None = None) -> CommandSpec:
    return CommandSpec(
        name=name,
        description="測試指令",
        label="測試",
        schema=schema or {"type": "object", "properties": {}},
        handler=lambda document, params: None,
    )


def test_registry_register_and_lookup():
    registry = CommandRegistry()
    spec = make_spec()
    registry.register(spec)
    assert registry.names() == ["test_cmd"]
    assert registry.get("test_cmd") is spec
    assert registry.specs() == [spec]
    with pytest.raises(KeyError, match="missing"):
        registry.get("missing")


def test_registry_duplicate_name_rejected():
    registry = CommandRegistry()
    registry.register(make_spec())
    with pytest.raises(ValueError, match="test_cmd"):
        registry.register(make_spec())


def test_registry_replace_allows_duplicate():
    registry = CommandRegistry()
    registry.register(make_spec())
    replacement = make_spec()
    registry.register(replacement, replace=True)
    assert registry.get("test_cmd") is replacement
    assert len(registry.names()) == 1


def test_registry_invalid_names_rejected():
    for bad in ("", "Uppercase", "has-dash", "9start", "has space", "a" * 64):
        registry = CommandRegistry()
        with pytest.raises(ValueError, match="invalid command name"):
            registry.register(make_spec(bad))
    registry = CommandRegistry()
    registry.register(make_spec("a" * 63))
    assert "a" * 63 in registry.names()


def test_result_to_dict_is_json_safe():
    result = CommandResult(ok=True, message="好", data={"x": 1}, warnings=["w"])
    assert json.dumps(result.to_dict(), ensure_ascii=False)
    empty = CommandResult(ok=False).to_dict()
    assert empty == {"ok": False, "message": "", "data": {}, "warnings": []}


def test_default_registry_singleton_with_builtin_commands():
    registry = default_registry()
    again = default_registry()
    assert again is registry
    expected = {
        "document_rename",
        "part_create",
        "part_rename",
        "part_delete",
        "feature_add",
        "feature_edit",
        "feature_delete",
        "feature_suppress",
        "feature_move",
        "rollback_set",
        "param_set",
        "param_delete",
    }
    assert expected.issubset(set(registry.names()))


def test_tool_schemas_are_openai_compatible_and_json_safe():
    registry = default_registry()
    schemas = registry.tool_schemas()
    assert all(tool["type"] == "function" for tool in schemas)
    assert all(
        set(tool["function"]) >= {"name", "description", "parameters"} for tool in schemas
    )
    assert all(
        tool["function"]["parameters"].get("type") == "object" for tool in schemas
    )
    serialized = json.dumps(schemas, ensure_ascii=False)
    assert isinstance(serialized, str)


def test_tool_schema_names_match_llm_tool_pattern():
    registry = default_registry()
    import re

    for tool in registry.tool_schemas():
        name = tool["function"]["name"]
        assert re.fullmatch(r"^[a-zA-Z0-9_-]{1,64}$", name)


def test_default_registry_idempotent_registration():
    registry = default_registry()
    count = len(registry.names())
    from shincad.core.builtin_commands import register_builtin_commands

    register_builtin_commands(registry)
    register_builtin_commands(registry)
    assert len(registry.names()) == count


def test_register_builtin_commands_skips_duplicates_and_propagates_invalid(monkeypatch):
    from shincad.core import builtin_commands
    from shincad.core.commands import (
        CommandRegistry,
        CommandSpec,
        DuplicateCommandError,
        default_registry,
    )

    # duplicate names are silently skipped
    registry = default_registry()
    count = len(registry.names())
    builtin_commands.register_builtin_commands(registry)
    assert len(registry.names()) == count

    # invalid names in a registry are NOT swallowed: ValueError propagates
    fresh = CommandRegistry()
    bad = CommandSpec(
        name="Bad-Name",
        description="d",
        label="l",
        schema={"type": "object", "properties": {}},
        handler=lambda document, params: None,
    )
    original_specs = builtin_commands._builtin_specs
    monkeypatch.setattr(
        builtin_commands,
        "_builtin_specs",
        lambda: [bad] + list(original_specs()),
    )
    try:
        with pytest.raises(ValueError, match="invalid command name"):
            builtin_commands.register_builtin_commands(fresh)
    finally:
        monkeypatch.undo()
    assert fresh.names() == []


def test_builtin_schemas_accept_valid_and_reject_invalid_examples():
    registry = default_registry()
    # Invalid examples must raise SchemaError with a path message.
    bad_examples = {
        "part_create": {"name": 123},
        "document_rename": {},
        "feature_add": {"part_id": "p1", "type": "wrench"},
        "feature_edit": {"part_id": "p1", "feature_id": "f1", "params": 5},
        "feature_delete": {"feature_id": "f1"},
        "feature_suppress": {"part_id": "p1", "feature_id": "f1", "suppressed": "yes"},
        "feature_move": {"part_id": "p1", "feature_id": "f1", "index": "2"},
        "rollback_set": {"part_id": "p1", "index": "2"},
        "param_set": {"part_id": "p1"},
        "param_delete": {"part_id": "p1", "name": 5},
    }
    for name, bad in bad_examples.items():
        with pytest.raises(SchemaError, match=r"\$"):
            validate(bad, registry.get(name).get_schema())
    # Valid examples must validate cleanly.
    good_examples = {
        "part_create": {},
        "document_rename": {"name": "文件"},
        "feature_add": {"part_id": "p1", "type": "box", "params": {"dx": 1}},
        "feature_edit": {"part_id": "p1", "feature_id": "f1", "params": {"dx": 2}},
        "feature_delete": {"part_id": "p1", "feature_id": "f1"},
        "feature_suppress": {"part_id": "p1", "feature_id": "f1"},
        "feature_move": {"part_id": "p1", "feature_id": "f1", "index": 2},
        "rollback_set": {"part_id": "p1", "index": None},
        "param_set": {"part_id": "p1", "name": "w", "value": 20},
        "param_delete": {"part_id": "p1", "name": "w"},
    }
    for name, good in good_examples.items():
        validate(good, registry.get(name).get_schema())


def test_feature_add_schema_requires_part_id_and_type():
    schema = default_registry().get("feature_add").get_schema()
    assert schema["required"] == ["part_id", "type"]
    assert "params" in schema["properties"]
    assert schema["properties"]["params"].get("default") == {}


def test_tool_schemas_include_dynamically_registered_types():
    from shincad.core import features as features_module
    from shincad.core.features import FeatureType, register_feature_type

    registry = default_registry()
    try:
        register_feature_type(
            FeatureType(
                name="tool_schema_probe",
                label="探測",
                schema={"type": "object", "properties": {}},
                build=lambda ctx: None,
            )
        )
        schemas = registry.tool_schemas()
        feature_add = next(tool for tool in schemas if tool["function"]["name"] == "feature_add")
        enum = feature_add["function"]["parameters"]["properties"]["type"]["enum"]
        assert "tool_schema_probe" in enum
        assert "box" in enum
        assert "cylinder" in enum
    finally:
        features_module._REGISTRY.pop("tool_schema_probe", None)
    # teardown really removed it
    remaining = [tool for tool in registry.tool_schemas() if tool["function"]["name"] == "feature_add"]
    assert "tool_schema_probe" not in remaining[0]["function"]["parameters"]["properties"]["type"]["enum"]


def test_tool_schemas_deepcopy_no_pollution():
    registry = default_registry()
    baseline = json.dumps(registry.tool_schemas(), sort_keys=True, ensure_ascii=False)
    assert baseline

    tools = registry.tool_schemas()
    # part_id is a shared property dict reused by several command schemas; if
    # tool_schemas() did not deep-copy, mutating it would leak across commands.
    target = next(tool for tool in tools if tool["function"]["name"] == "part_rename")
    target["function"]["parameters"]["properties"]["part_id"]["description"] = "MUTANT"
    target["function"]["parameters"]["properties"]["part_id"]["minLength"] = -999

    assert json.dumps(registry.tool_schemas(), sort_keys=True, ensure_ascii=False) == baseline
