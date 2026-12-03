"""Every command the AI may use is offered with a complete JSON schema and Chinese text.

Walks the command registry through ``build_toolset`` (what the model really sees: the command
schemas plus ``llm/tool_docs.py``) for the part, assembly and drawing document kinds.
"""

from __future__ import annotations

import re
import warnings
from typing import Any

import pytest

from shincad.core.commands import default_registry
from shincad.llm.assistant_tools import MODEL_STATE_TOOL, build_toolset
from shincad.llm.tool_docs import PARAMETER_DOCS, has_documentation
from shincad.llm.tool_groups import MORE_TOOLS_TOOL, OTHER_GROUP

CJK = re.compile(r"[぀-ヿ㐀-鿿]")
JSON_TYPES = {"string", "number", "integer", "boolean", "array", "object", "null"}
MODES = {
    "part": {},
    "assembly": {"include_assembly": True},
    "drawing": {"include_drawing": True},
}


def _structure_problems(path: str, schema: Any, *, refinement: bool = False) -> list[str]:
    """Types, enums, required and array items of a (sub)schema, recursively."""
    if not isinstance(schema, dict):
        return [f"{path}: schema is not an object"]
    problems: list[str] = []
    for key in ("oneOf", "anyOf", "allOf"):
        for index, branch in enumerate(schema.get(key, [])):
            # a branch only refines the parent (e.g. which refs a constraint type takes)
            problems += _structure_problems(f"{path}.{key}[{index}]", branch, refinement=True)
    declared = schema.get("type")
    kinds = declared if isinstance(declared, list) else [declared] if declared else []
    if not refinement and not kinds and not any(k in schema for k in ("oneOf", "anyOf", "allOf", "enum", "const")):
        # an untyped parameter ("number or expression string") must at least say what it takes
        if not CJK.search(str(schema.get("description") or "")):
            problems.append(f"{path}: no type and no description")
    for kind in kinds:
        if kind not in JSON_TYPES:
            problems.append(f"{path}: unknown type {kind!r}")
    if "enum" in schema:
        values = schema["enum"]
        if not isinstance(values, list) or not values:
            problems.append(f"{path}: enum must be a non-empty list")
        elif len({repr(v) for v in values}) != len(values):
            problems.append(f"{path}: duplicate enum values")
    properties = schema.get("properties")
    if properties is not None:
        if not isinstance(properties, dict):
            return problems + [f"{path}: properties is not an object"]
        for name in schema.get("required", []):
            if name not in properties:
                problems.append(f"{path}: required {name!r} is not a property")
        for name, sub in properties.items():
            problems += _structure_problems(f"{path}.{name}", sub, refinement=refinement)
    if kinds == ["array"] and not refinement:  # a union such as ["array", "object"] is described in words
        if "items" not in schema:
            problems.append(f"{path}: array without items")
    if "items" in schema:
        problems += _structure_problems(f"{path}[]", schema["items"], refinement=refinement)
    return problems


def _tool_problems(tool: dict[str, Any]) -> list[str]:
    function = tool["function"]
    name = function["name"]
    schema = function["parameters"]
    problems: list[str] = []
    if not CJK.search(function["description"]):
        problems.append(f"{name}: description has no Chinese text")
    if schema.get("type") != "object":
        problems.append(f"{name}: parameters must be an object schema")
    problems += [f"{name}{p}" for p in _structure_problems("", schema)]
    for prop, sub in (schema.get("properties") or {}).items():
        if not isinstance(sub, dict):
            continue
        if not has_documentation(prop, sub, function["description"]):
            problems.append(f"{name}.{prop}: parameter is not documented (add a description in the command schema or llm/tool_docs.py)")
        if sub.get("type") == "object" and "properties" not in sub and not CJK.search(str(sub.get("description") or "")):
            problems.append(f"{name}.{prop}: object parameter without properties or description")
    if prop_params := (schema.get("properties") or {}).get("params"):
        # feature variants: the feature type's own parameters
        for prop, sub in (prop_params.get("properties") or {}).items():
            if isinstance(sub, dict) and not has_documentation(prop, sub, function["description"]):
                problems.append(f"{name}.params.{prop}: parameter is not documented")
    return problems


@pytest.mark.parametrize("mode", list(MODES))
def test_every_offered_tool_has_a_complete_schema_and_chinese_text(mode: str) -> None:
    toolset = build_toolset(**MODES[mode])
    problems: list[str] = []
    for tool in toolset.tools:
        problems += _tool_problems(tool)
    assert not problems, "\n".join(problems)


def test_parameter_docs_only_describe_parameters_that_exist() -> None:
    registry = default_registry()
    for command, docs in PARAMETER_DOCS.items():
        properties = registry.get(command).get_schema().get("properties", {})
        for name, text in docs.items():
            assert name in properties, f"{command}.{name} is described in tool_docs.py but is not a parameter"
            assert CJK.search(text), f"{command}.{name}: description has no Chinese text"


def test_every_command_is_offered_to_exactly_the_documents_it_belongs_to() -> None:
    sets = {mode: set(build_toolset(**kw).all_names()) for mode, kw in MODES.items()}
    for spec in default_registry().specs():
        if spec.touches_files:
            for names in sets.values():
                assert spec.name not in names
            continue
        offered = {mode for mode, names in sets.items() if spec.name in names or any(
            n.startswith(f"{spec.name}__") for n in names
        )}
        if spec.drawing_only:
            assert offered == {"drawing"}, spec.name
        elif spec.assembly_only:
            assert offered == {"assembly"}, spec.name
        else:
            assert offered == {"part", "assembly"}, spec.name
    for names in sets.values():
        assert MODEL_STATE_TOOL in names


def test_every_command_the_ai_may_use_is_a_valid_tool_name_with_its_command_flags() -> None:
    registry = default_registry()
    for spec in registry.specs():
        if spec.touches_files:
            continue
        assert CJK.search(spec.description), f"{spec.name}: description has no Chinese text"
        assert CJK.search(spec.label), f"{spec.name}: label has no Chinese text"
        assert spec.get_schema().get("type") == "object", spec.name


# ---------------------------------------------------------------- lazy tool sets


@pytest.mark.parametrize("mode", list(MODES))
def test_lazy_toolset_offers_the_core_and_every_other_tool_is_reachable_through_more_tools(mode: str) -> None:
    full = build_toolset(**MODES[mode])
    lazy = build_toolset(**MODES[mode], lazy=True)
    assert lazy.lazy and not full.lazy
    assert lazy.all_names() == full.all_names() + [MORE_TOOLS_TOOL]
    core = set(lazy.names())
    assert MODEL_STATE_TOOL in core and MORE_TOOLS_TOOL in core
    grouped = {name for _, names in lazy.groups().values() for name in names}
    assert not core & grouped
    assert core | grouped == set(lazy.all_names())
    if OTHER_GROUP in lazy.groups():
        warnings.warn(
            f"{mode}: tools not classified in llm/tool_groups.py (offered only through more_tools "
            f"category 'other'): {lazy.groups()[OTHER_GROUP][1]}",
            stacklevel=1,
        )
    # enabling every group restores the full tool list
    for key in lazy.groups():
        assert lazy.enable(key)
    assert set(lazy.names()) == set(lazy.all_names())
    lazy.reset()
    assert set(lazy.names()) == core


@pytest.mark.parametrize("mode", list(MODES))
def test_lazy_toolset_is_much_smaller_than_the_full_one(mode: str) -> None:
    import json

    full = len(json.dumps(build_toolset(**MODES[mode]).tools, ensure_ascii=False))
    lazy = len(json.dumps(build_toolset(**MODES[mode], lazy=True).tools, ensure_ascii=False))
    assert lazy < full * 0.5, (mode, lazy, full)
    assert lazy < 60_000, (mode, lazy)


def test_more_tools_description_names_every_category_and_its_tools() -> None:
    lazy = build_toolset(lazy=True)
    tool = next(t for t in lazy.tools if t["function"]["name"] == MORE_TOOLS_TOOL)
    text = tool["function"]["description"]
    enum = tool["function"]["parameters"]["properties"]["category"]["enum"]
    assert tool["function"]["parameters"]["required"] == ["category"]
    assert set(enum) == set(lazy.groups())
    for key, (group, names) in lazy.groups().items():
        assert f"- {key}（{group.label}）" in text
        for name in names:
            assert name.removeprefix("feature_add__") in text
    assert len(text) < 6000
