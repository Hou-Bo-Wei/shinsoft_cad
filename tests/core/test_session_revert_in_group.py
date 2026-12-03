"""Session.revert_in_group, CommandSpec flags and feature type descriptions."""

from __future__ import annotations

import pytest

from shincad.core.commands import CommandRegistry, CommandSpec, default_registry
from shincad.core.features import get_feature_type
from shincad.core.session import Session


def test_revert_in_group_takes_back_later_commands_and_the_undo_entry_follows() -> None:
    session = Session()
    session.begin_group("AI")
    session.execute("part_create", {"name": "A"})
    checkpoint = session.document.to_dict()
    session.execute("feature_add", {"part_id": "part1", "type": "box", "params": {"dx": 1, "dy": 1, "dz": 1}})
    session.revert_in_group(checkpoint)
    assert session.document.parts[0].features == []
    session.end_group()
    assert session.history() == ["AI"]
    session.undo()
    assert session.document.parts == []
    session.redo()
    # redo restores the reverted state, not the discarded box
    assert len(session.document.parts) == 1 and session.document.parts[0].features == []


def test_reverting_everything_leaves_no_undo_entry() -> None:
    session = Session()
    session.begin_group("AI")
    start = session.document.to_dict()
    session.execute("part_create", {})
    session.revert_in_group(start)
    session.end_group()
    assert not session.can_undo


def test_revert_in_group_needs_an_open_group() -> None:
    session = Session()
    with pytest.raises(RuntimeError):
        session.revert_in_group(session.document.to_dict())


def test_command_flags_default_off_and_feature_add_offers_variants() -> None:
    spec = CommandSpec("x", "d", "l", {"type": "object", "properties": {}}, lambda d, p: None)
    assert spec.touches_files is False and spec.feature_type_variants is False
    registry = default_registry()
    assert registry.get("feature_add").feature_type_variants
    # routing import/export and drawing DXF export read and write files, so the assistant never sees them
    file_commands = {s.name for s in registry.specs() if s.touches_files}
    assert file_commands <= {
        "wire_fromto_import_file", "wire_fromto_export", "wire_list_export", "harness_flatten_export",
        "drawing_export_dxf", "part_import_file", "flat_pattern_export_dxf", "bom_export", "cutlist_export_csv", "sheet_format_save",
        "pack_and_go",
    }


def test_tool_schemas_skip_file_commands() -> None:
    registry = CommandRegistry()
    registry.register(
        CommandSpec("file_open", "d", "l", {"type": "object", "properties": {}}, lambda d, p: None, touches_files=True)
    )
    assert registry.tool_schemas() == []


def test_builtin_feature_types_describe_placement() -> None:
    box = get_feature_type("box")
    assert "x..x+dx" in box.description
    assert all(prop.get("description") for prop in box.schema["properties"].values())
    cylinder = get_feature_type("cylinder")
    assert "底面圓心" in cylinder.description
