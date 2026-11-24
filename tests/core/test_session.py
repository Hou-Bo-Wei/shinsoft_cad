"""Tests for Session: execution, snapshot undo/redo, command groups, notify."""

from __future__ import annotations

import math

import pytest

import shincad.core  # noqa: F401  (registers built-in feature types)
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec
from shincad.core.session import Session


class Listener:
    """Counting document change listener."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, document) -> None:
        self.calls += 1


def make_registry() -> CommandRegistry:
    return CommandRegistry()


def add_command(
    registry: CommandRegistry,
    name: str,
    label: str = "測試",
    handler=lambda document, params: None,
    schema: dict | None = None,
) -> None:
    registry.register(
        CommandSpec(
            name=name,
            description=f"test {name}",
            label=label,
            schema=schema or {"type": "object", "properties": {}},
            handler=handler,
        )
    )


def counting_command(registry: CommandRegistry, name: str = "count"):
    calls: list[dict] = []

    def handler(document, params) -> None:
        calls.append(dict(params))
        document.name = f"n-{len(calls)}"

    add_command(registry, name, label="計數", handler=handler)
    return calls


# ---------------------------------------------------------------------------
# basic execution


def test_execute_success_creates_one_undo_entry():
    registry = make_registry()
    calls = counting_command(registry)
    session = Session(registry=registry)
    result = session.execute("count")
    assert result.ok and result.message == ""
    assert calls == [{}]
    assert session.can_undo
    assert not session.can_redo
    assert session.undo_label == "計數"


def test_execute_with_params_validated_against_schema():
    registry = make_registry()
    add_command(
        registry,
        "add",
        handler=lambda document, params: document.__dict__.update(flag=params["x"]),
        schema={
            "type": "object",
            "properties": {"x": {"type": "number"}, "y": {"type": "number", "default": 7}},
            "required": ["x"],
        },
    )
    session = Session(registry=registry)
    result = session.execute("add", {"x": 3})
    assert result.ok
    assert not result.warnings

    bad = session.execute("add", {"y": 1})
    assert not bad.ok
    assert "required" in bad.message

    wrong_type = session.execute("add", {"x": "not-a-number"})
    assert not wrong_type.ok
    assert "參數不正確" in wrong_type.message


def test_execute_params_snapshot_not_mutated_by_defaults():
    registry = make_registry()
    add_command(
        registry,
        "with_default",
        handler=lambda document, params: None,
        schema={"type": "object", "properties": {"v": {"type": "number", "default": 1}}},
    )
    session = Session(registry=registry)
    provided = {}
    session.execute("with_default", provided)
    assert provided == {}


def test_unknown_command_returns_failure_message_with_name():
    session = Session(registry=make_registry())
    result = session.execute("no_such_command_name", {})
    assert not result.ok
    assert "no_such_command_name" in result.message


# ---------------------------------------------------------------------------
# undo / redo snapshots


def build_session_with_part() -> tuple[Session, str]:
    session = Session()
    result = session.execute("part_create", {})
    assert result.ok
    return session, result.data["part_id"]


def test_undo_redo_roundtrip_matches_exact_snapshots():
    session, part_id = build_session_with_part()
    before = session.document.to_dict()
    assert before["counters"] == {"part": 1}
    add = session.execute(
        "feature_add", {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}}
    )
    assert add.ok
    after = session.document.to_dict()
    assert after != before

    assert session.undo()
    assert session.document.to_dict() == before
    assert session.can_redo
    assert session.redo_label == "新增特徵"

    assert session.redo()
    assert session.document.to_dict() == after
    assert session.undo_label == "新增特徵"


def test_new_command_clears_redo():
    session, part_id = build_session_with_part()
    session.execute("document_rename", {"name": "A"})
    assert session.undo()
    assert session.can_redo
    session.execute("document_rename", {"name": "B"})
    assert not session.can_redo


def test_unchanged_commands_do_not_record_undo():
    registry = make_registry()
    add_command(registry, "noop", handler=lambda document, params: None)
    session = Session(registry=registry)
    result = session.execute("noop")
    assert result.ok
    assert not session.can_undo
    assert session.history() == []


def test_undo_without_history_and_labels_none():
    session = Session(registry=make_registry())
    assert not session.undo()
    assert not session.redo()
    assert not session.can_undo
    assert not session.can_redo
    assert session.undo_label is None
    assert session.redo_label is None
    assert session.history() == []


def test_history_lists_labels_oldest_to_newest():
    session = Session()
    session.execute("part_create", {})
    session.execute("document_rename", {"name": "改名"})
    assert session.history() == ["新增零件", "重新命名文件"]


def test_clear_history_empties_both_stacks_and_redo():
    session = Session()
    created = session.execute("part_create", {})
    assert created.ok
    session.execute("document_rename", {"name": "x"})
    assert session.can_undo
    assert session.undo()
    assert session.can_redo
    assert session.redo_label == "重新命名文件"
    session.clear_history()
    assert session.history() == []
    assert not session.can_undo
    assert not session.can_redo
    assert session.redo_label is None


def test_max_undo_drops_oldest_entries():
    session = Session(max_undo=2)
    names = ["a", "b", "c"]
    for name in names:
        session.execute("document_rename", {"name": name})
    assert session.history() == ["重新命名文件", "重新命名文件"]
    assert session.can_undo
    session.undo()
    session.undo()
    assert not session.can_undo
    assert session.document.name == "a"


# ---------------------------------------------------------------------------
# failing commands leave the document untouched


def test_failed_schema_validation_leaves_document_alone():
    session, part_id = build_session_with_part()
    undo_count = len(session.history())
    snapshot = session.document.to_dict()
    result = session.execute("feature_add", {"part_id": part_id, "type": "box"})
    assert not result.ok
    assert session.document.to_dict() == snapshot
    assert len(session.history()) == undo_count
    assert not session.can_redo


def test_unknown_command_failure_leaves_document_alone():
    session = Session()
    snapshot = session.document.to_dict()
    assert not session.execute("missing_command").ok
    assert session.document.to_dict() == snapshot
    assert not session.can_undo
    assert not session.can_redo


def test_command_error_reverts_document_and_returns_message():
    registry = make_registry()

    def handler(document, params):
        document.name = "半套"
        raise CommandError("不允許")

    add_command(registry, "boom", handler=handler)
    session = Session(registry=registry)
    snapshot = session.document.to_dict()
    result = session.execute("boom")
    assert not result.ok
    assert result.message == "不允許"
    assert session.document.to_dict() == snapshot
    assert not session.can_undo


def test_unexpected_exception_reverts_and_prefixes_internal_error():
    registry = make_registry()

    def handler(document, params):
        document.name = "半套"
        raise RuntimeError("module exploded")

    add_command(registry, "explode", handler=handler)
    session = Session(registry=registry)
    snapshot = session.document.to_dict()
    result = session.execute("explode")
    assert not result.ok
    assert result.message == "internal error: module exploded"
    assert session.document.to_dict() == snapshot
    assert not session.can_undo


def test_builtin_unknown_part_error_is_translated_and_reverted():
    session, _ = build_session_with_part()
    undo_count = len(session.history())
    snapshot = session.document.to_dict()
    result = session.execute("feature_add", {"part_id": "nope", "type": "box"})
    assert not result.ok
    assert "nope" in result.message
    assert session.document.to_dict() == snapshot
    assert len(session.history()) == undo_count


# ---------------------------------------------------------------------------
# warnings collection


def test_warnings_collect_error_features_of_all_parts():
    session, part_id = build_session_with_part()
    result = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": -1, "dy": 10, "dz": 10}},
    )
    assert result.ok  # feature kept in tree; error surfaces as warning
    assert result.warnings
    feature_id = result.data["feature_id"]
    assert result.warnings == [f"{part_id}/{feature_id}: {result.data['message']}"]


def test_data_defaults_to_empty_dict_for_none_handler():
    registry = make_registry()
    add_command(registry, "returns_none", handler=lambda document, params: None)
    session = Session(registry=registry)
    result = session.execute("returns_none")
    assert result.ok
    assert result.data == {}


# ---------------------------------------------------------------------------
# notify


def test_notify_invoked_after_execute_undo_redo():
    registry = make_registry()
    counting_command(registry)
    session = Session(registry=registry)
    listener = Listener()
    session.document.add_listener(listener)
    base = listener.calls
    session.execute("count")
    after_execute = listener.calls - base
    assert after_execute >= 1
    base = listener.calls
    session.undo()
    after_undo = listener.calls - base
    assert after_undo >= 1
    base = listener.calls
    session.redo()
    after_redo = listener.calls - base
    assert after_redo >= 1


def test_notify_counts_for_success_nochange_and_failures():
    session, part_id = build_session_with_part()
    listener = Listener()
    session.document.add_listener(listener)
    base = listener.calls

    ok = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    assert ok.ok
    assert listener.calls - base == 1  # success with change notifies once

    base = listener.calls
    nochange = session.execute(
        "feature_edit",
        {
            "part_id": part_id,
            "feature_id": ok.data["feature_id"],
            "params": {"dy": 10},
        },
    )
    assert nochange.ok
    assert listener.calls - base == 1  # handler ran; rebuilt state equals before → still 1

    base = listener.calls
    missing = session.execute("feature_add", {"part_id": "ghost", "type": "box", "params": {}})
    assert not missing.ok
    assert listener.calls - base == 1  # _restore notifies as well

    base = listener.calls
    schema_bad = session.execute("feature_add", {"part_id": part_id, "type": "BOX", "params": {}})
    assert not schema_bad.ok
    assert listener.calls - base == 0  # validation happens before any notify


# ---------------------------------------------------------------------------
# groups


def test_group_collapses_into_single_undo_entry():
    session, part_id = build_session_with_part()
    session.clear_history()
    start = session.document.to_dict()
    with session.group("群組"):
        session.execute("document_rename", {"name": "改名1"})
        add = session.execute(
            "feature_add",
            {
                "part_id": part_id,
                "type": "box",
                "params": {"dx": 10, "dy": 10, "dz": 10},
            },
        )
        assert add.ok
    assert session.history() == ["群組"]
    after = session.document.to_dict()
    assert session.undo()
    assert session.document.to_dict() == start
    assert session.redo()
    assert session.document.to_dict() == after


def test_group_with_no_change_records_nothing():
    registry = make_registry()
    add_command(registry, "noop", handler=lambda document, params: None)
    session = Session(registry=registry)
    with session.group("空群組"):
        session.execute("noop")
    assert session.history() == []
    assert not session.can_undo


def test_group_change_changed_back_to_original_records_nothing():
    session, _part_id = build_session_with_part()
    session.clear_history()
    original = session.document.to_dict()
    with session.group("來回"):
        session.execute("document_rename", {"name": "暫時"})
        session.execute("document_rename", {"name": "未命名"})
    assert session.document.to_dict() == original
    assert session.history() == []
    assert not session.can_undo


def test_nested_groups_only_outermost_records():
    session, _part_id = build_session_with_part()
    session.clear_history()
    start = session.document.to_dict()
    with session.group("外層"):
        with session.group("內層"):
            session.execute("document_rename", {"name": "改名"})
        session.execute("part_create", {})
    assert session.history() == ["外層"]
    assert session.document.name == "改名"
    # T2(b): outer and inner both have commands; single undo returns to pre-group
    after = session.document.to_dict()
    assert after != start
    assert session.undo()
    assert session.document.to_dict() == start
    assert session.redo()
    assert session.document.to_dict() == after
    # T2(a): nested group with its own commands; inner add recorded under 外層
    session2, part_id2 = build_session_with_part()
    session2.clear_history()
    start2 = session2.document.to_dict()
    with session2.group("外層2"):
        with session2.group("內層2"):
            add = session2.execute(
                "feature_add",
                {
                    "part_id": part_id2,
                    "type": "box",
                    "params": {"dx": 10, "dy": 10, "dz": 10},
                },
            )
            assert add.ok
    assert session2.history() == ["外層2"]
    after2 = session2.document.to_dict()
    assert after2 != start2
    assert session2.undo()
    assert session2.document.to_dict() == start2
    assert session2.redo()
    assert session2.document.to_dict() == after2


def test_nested_group_inner_failure_does_not_record_outer():
    session, _part_id = build_session_with_part()
    session.clear_history()
    start = session.document.to_dict()
    with session.group("外層"):
        with session.group("內層"):
            failed = session.execute(
                "feature_add", {"part_id": "ghost", "type": "box", "params": {}}
            )
            assert not failed.ok
    # T2(c): nothing usable was recorded; document unchanged
    assert session.history() == []
    assert not session.can_undo
    assert session.document.to_dict() == start
    assert not session.in_group


def test_nested_group_inner_success_then_failure_single_undo_returns_to_start():
    session = Session()
    session.execute("part_create", {"name": "p1"})
    session.clear_history()
    start = session.document.to_dict()
    with session.group("外層"):
        with session.group("內層"):
            ok_cmd = session.execute("document_rename", {"name": "改名"})
            assert ok_cmd.ok
            failed = session.execute(
                "feature_add", {"part_id": "ghost", "type": "box", "params": {}}
            )
            assert not failed.ok
    # the successful command's effect is kept, the failed one is reverted
    assert session.document.name == "改名"
    assert session.history() == ["外層"]
    # one undo returns to the outermost pre-group state
    assert session.undo()
    assert session.document.to_dict() == start
    assert session.redo()
    assert session.document.name == "改名"
def test_group_level_failure_restores_only_that_command():
    session, part_id = build_session_with_part()
    session.clear_history()
    rename = session.execute("document_rename", {"name": "改名"})
    assert rename.ok
    inside = session.document.to_dict()
    with session.group("群組"):
        session.execute("document_rename", {"name": "改名2"})
        failed = session.execute("feature_add", {"part_id": "missing_part", "type": "box"})
        assert not failed.ok
        ok = session.execute("document_rename", {"name": "改名3"})
        assert ok.ok
    assert session.history() == ["重新命名文件", "群組"]
    after = session.document.to_dict()
    assert session.document.name == "改名3"
    assert session.undo()
    # the pre-group state (including 改名) is restored
    assert session.document.to_dict() == inside
    assert session.document.name == "改名"
    assert session.redo()
    assert session.document.to_dict() == after


def test_group_failure_after_successful_command_keeps_it_immediately():
    session, _part_id = build_session_with_part()
    session.clear_history()
    with session.group("群組"):
        rename = session.execute("document_rename", {"name": "改名"})
        assert rename.ok
        # T4: right after the failure, the earlier success is already visible
        failed = session.execute("feature_add", {"part_id": "missing_part", "type": "box"})
        assert not failed.ok
        after_failure = session.document.to_dict()
    assert session.document.name == "改名"
    assert after_failure == session.document.to_dict()
    assert session.history() == ["群組"]
    after = session.document.to_dict()
    assert session.undo()
    assert session.document.name == "未命名"
    assert session.redo()
    assert session.document.to_dict() == after


def test_group_undo_redo_raises_during_group():
    session, _part_id = build_session_with_part()
    session.begin_group("群組")
    with pytest.raises(RuntimeError, match="群組進行中"):
        session.undo()
    with pytest.raises(RuntimeError, match="群組進行中"):
        session.redo()
    session.end_group()


def test_group_exception_completes_group_and_propagates():
    registry = make_registry()
    counting_command(registry)
    session = Session(registry=registry)

    def boom() -> None:
        raise ValueError("群組內炸掉")

    with pytest.raises(ValueError, match="群組內炸掉"):
        with session.group("破群組"):
            session.execute("count")
            boom()
    # the group ended cleanly: recorded undo exists for completed commands
    assert session.history() == ["破群組"]
    assert session._group is None
    # completed command effect is retained (not undone)
    assert session.document.name == "n-1"
    assert session.undo()
    assert session.document.name == "未命名"


def test_end_group_without_begin_raises():
    session = Session(registry=make_registry())
    with pytest.raises(RuntimeError, match="end_group"):
        session.end_group()


def test_begin_end_manual_group_matches_context_manager():
    session, part_id = build_session_with_part()
    session.clear_history()
    start = session.document.to_dict()
    session.begin_group("手動")
    session.execute("document_rename", {"name": "改名"})
    session.end_group()
    assert session.history() == ["手動"]
    assert session.undo()
    assert session.document.to_dict() == start


# ---------------------------------------------------------------------------
# T1: undo/redo rebuild Part.shape and statuses


def test_undo_redo_rebuild_shape_and_statuses():
    session, part_id = build_session_with_part()
    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    assert add.ok
    feature_id = add.data["feature_id"]
    edited = session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": feature_id, "params": {"dy": 20}},
    )
    assert edited.ok
    part = session.document.get_part(part_id)
    assert math.isclose(part.summary()["volume"], 2000.0, rel_tol=1e-6)

    # undo restores the pre-edit geometry and status, not just the dict
    assert session.undo()
    part = session.document.get_part(part_id)
    assert math.isclose(part.summary()["volume"], 1000.0, rel_tol=1e-6)
    assert part.statuses[feature_id].state == "ok"
    # redo restores the edited geometry again
    assert session.redo()
    part = session.document.get_part(part_id)
    assert math.isclose(part.summary()["volume"], 2000.0, rel_tol=1e-6)
    assert part.statuses[feature_id].state == "ok"


# ---------------------------------------------------------------------------
# abort_group / in_group


def test_in_group_and_abort_group_restore_to_outermost_start():
    session, part_id = build_session_with_part()
    session.clear_history()
    start = session.document.to_dict()
    session.begin_group("外")
    session.execute("document_rename", {"name": "改名"})
    session.begin_group("內")
    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    assert add.ok
    assert session.in_group
    session.abort_group()
    assert not session.in_group
    assert session.document.to_dict() == start
    assert session.document.name == "未命名"
    # abort does not record undo; history was cleared and stays empty
    assert session.history() == []
    assert not session.can_undo


def test_abort_group_without_group_raises():
    session = Session()
    assert not session.in_group
    with pytest.raises(RuntimeError, match="沒有進行中的群組"):
        session.abort_group()


def test_abort_inside_with_group_exits_cleanly():
    session, part_id = build_session_with_part()
    session.clear_history()
    start = session.document.to_dict()
    with session.group("外"):
        session.execute("document_rename", {"name": "改名"})
        session.abort_group()
    assert not session.in_group
    assert session.document.to_dict() == start
    assert session.history() == []
    assert not session.can_undo


def test_abort_inside_with_group_propagates_original_exception():
    session, part_id = build_session_with_part()
    session.clear_history()
    with pytest.raises(ValueError, match="x"):
        with session.group("外"):
            session.execute("document_rename", {"name": "改名"})
            session.abort_group()
            raise ValueError("x")
    assert not session.in_group
    assert session.history() == []
    assert not session.can_undo


def test_abort_inner_group_outer_with_exits_cleanly():
    session, part_id = build_session_with_part()
    session.clear_history()
    start = session.document.to_dict()
    with session.group("外"):
        with session.group("內"):
            session.execute("document_rename", {"name": "改名"})
            session.abort_group()
    assert not session.in_group
    assert session.document.to_dict() == start
    assert session.history() == []
    assert not session.can_undo


# ---------------------------------------------------------------------------
# full cycle with real built-in commands


def test_full_undo_redo_cycle_over_builtin_scenario():
    session = Session()
    empty = session.document.to_dict()
    r = session.execute("part_create", {})
    part_id = r.data["part_id"]
    with_box = session.document.to_dict()

    add = session.execute(
        "feature_add",
        {"part_id": part_id, "type": "box", "params": {"dx": 10, "dy": 10, "dz": 10}},
    )
    feature_id = add.data["feature_id"]
    with_edit = session.document.to_dict()
    session.execute(
        "feature_edit",
        {"part_id": part_id, "feature_id": feature_id, "params": {"dy": 20}},
    )
    edited = session.document.to_dict()

    assert session.undo()
    assert session.document.to_dict() == with_edit
    assert session.undo()
    assert session.document.to_dict() == with_box
    assert session.undo()
    assert session.document.to_dict() == empty
    assert not session.can_undo

    assert session.redo()
    assert session.document.to_dict() == with_box
    assert session.redo()
    assert session.document.to_dict() == with_edit
    assert session.redo()
    assert session.document.to_dict() == edited
    assert not session.can_redo


# ---------------------------------------------------------------------------
# defensive checks: params types, native errors, max_undo, unknown keys, enum hint


def test_params_none_treated_as_empty_and_non_dict_rejected():
    registry = make_registry()
    calls = counting_command(registry)
    session = Session(registry=registry)
    ok = session.execute("count", None)
    assert ok.ok
    assert calls == [{}]
    for bad in ([1, 2], "text", 42):
        wrong = session.execute("count", bad)
        assert not wrong.ok
        assert "params 必須是物件（object）" in wrong.message
        assert type(bad).__name__ in wrong.message
        assert wrong.message.startswith("指令 'count'")


def test_handler_non_dict_return_restores_document():
    registry = make_registry()
    add_command(registry, "bad_return", handler=lambda document, params: [1, 2])
    session = Session(registry=registry)
    snapshot = session.document.to_dict()
    result = session.execute("bad_return")
    assert not result.ok
    assert "bad_return" in result.message
    assert "必須是物件" in result.message
    assert session.document.to_dict() == snapshot
    assert not session.can_undo


def test_handler_native_errors_translated_and_reverted():
    registry = make_registry()
    for name, exc, expected in (
        ("native_key", KeyError("k1"), "k1"),
        ("native_value", ValueError("v1"), "v1"),
        ("native_index", IndexError("i1"), "i1"),
    ):

        def handler(document, params, exc=exc):
            document.name = "半套"
            raise exc

        add_command(registry, name, label=name, handler=handler)
    session = Session(registry=registry)
    snapshot = session.document.to_dict()
    for name, _exc, expected in (
        ("native_key", None, "指令 'native_key' 執行失敗：k1"),
        ("native_value", None, "指令 'native_value' 執行失敗：v1"),
        ("native_index", None, "指令 'native_index' 執行失敗：i1"),
    ):
        result = session.execute(name)
        assert not result.ok
        assert result.message == expected
        assert session.document.to_dict() == snapshot
        assert not session.can_undo


def test_keyboard_interrupt_restores_document_and_propagates():
    registry = make_registry()

    def handler(document, params):
        document.name = "半套"
        raise KeyboardInterrupt

    add_command(registry, "interrupted", handler=handler)
    session = Session(registry=registry)
    snapshot = session.document.to_dict()
    with pytest.raises(KeyboardInterrupt):
        session.execute("interrupted")
    assert session.document.to_dict() == snapshot
    assert not session.can_undo


def test_restore_failure_returns_failure_not_raise(monkeypatch):
    from shincad.core.document import Document

    registry = make_registry()

    def handler(document, params):
        document.name = "半套"
        raise CommandError("不允許")

    add_command(registry, "boom", handler=handler)
    session = Session(registry=registry)
    snapshot = session.document.to_dict()
    original_load_state = Document.load_state

    def broken_load_state(self, state):
        raise RuntimeError("load_state exploded")

    monkeypatch.setattr(Document, "load_state", broken_load_state)
    result = session.execute("boom")
    monkeypatch.setattr(Document, "load_state", original_load_state)
    assert not result.ok
    assert "還原失敗" in result.message
    assert "不允許" in result.message
    # restore failed, so document still holds the half-applied change
    assert session.document.name == "半套"
    monkeypatch.setattr(Document, "load_state", original_load_state)
    session.document.load_state(snapshot)
    session.document.rebuild_all()
    assert session.document.to_dict() == snapshot


def test_max_undo_invalid_values_rejected():
    for bad in (0, -1, True, 1.5, "3"):
        with pytest.raises(ValueError, match="max_undo"):
            Session(max_undo=bad)
    session = Session(max_undo=1)
    assert session.max_undo == 1


def test_top_level_unknown_key_lists_available_and_hints_params():
    session, _part_id = build_session_with_part()
    result = session.execute(
        "feature_add",
        {"part_id": _part_id, "type": "box", "dx": 3, "dy": 3, "dz": 3},
    )
    assert not result.ok
    assert "不接受參數 'dx'" in result.message
    assert "可用參數" in result.message
    assert "請放在 'params' 內" in result.message


def test_enum_error_lists_available_values():
    session, _part_id = build_session_with_part()
    result = session.execute(
        "feature_add", {"part_id": _part_id, "type": "BOX", "params": {}}
    )
    assert not result.ok
    assert "參數不正確" in result.message
    assert "$.type" in result.message
    assert "可用值" in result.message
    assert "box" in result.message
    assert "cylinder" in result.message


def test_unknown_key_hint_with_additional_properties_true():
    registry = make_registry()
    add_command(
        registry,
        "flexible",
        handler=lambda document, params: None,
        schema={
            "type": "object",
            "properties": {"x": {"type": "number"}},
            "additionalProperties": True,
        },
    )
    session = Session(registry=registry)
    result = session.execute("flexible", {"x": 1})
    assert result.ok
    ok = session.execute("flexible", {"x": 1, "extra": 2})
    assert ok.ok


def test_unknown_key_empty_properties_no_available_list():
    registry = make_registry()
    add_command(
        registry,
        "bare",
        handler=lambda document, params: None,
        schema={"type": "object", "properties": {}},
    )
    session = Session(registry=registry)
    result = session.execute("bare", {"zz": 1})
    assert not result.ok
    assert "不接受參數 'zz'" in result.message
    assert "可用參數" not in result.message


def test_post_rebuild_failure_returns_failure_and_restores(monkeypatch):
    from shincad.core.document import Document

    session = Session()
    session.execute("part_create", {})
    session.clear_history()
    snapshot = session.document.to_dict()
    original_rebuild_all = Document.rebuild_all

    calls = {"n": 0}

    def broken_rebuild_all(self):
        calls["n"] += 1
        raise RuntimeError("boom rebuild")

    monkeypatch.setattr(Document, "rebuild_all", broken_rebuild_all)
    result = session.execute("document_rename", {"name": "改名"})
    assert not result.ok
    assert "重建失敗" in result.message
    assert calls["n"] >= 1
    monkeypatch.setattr(Document, "rebuild_all", original_rebuild_all)
    # load_state already restored the data; failed command recorded no undo
    assert session.document.to_dict() == snapshot
    assert session.history() == []
    assert not session.can_undo
