"""DocumentController: new/open/save round trip, dirty flag, undo labels (no viewport)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.core.exporting import ExportError  # noqa: E402
from shincad.core.fileio import FileFormatError  # noqa: E402
from shincad.gui.document_controller import DocumentController  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def controller(qapp):
    return DocumentController()


def test_new_document_has_one_empty_part(controller):
    assert [part.name for part in controller.document.parts] == ["零件1"]
    assert controller.part.features == []
    assert not controller.is_dirty
    assert not controller.session.can_undo
    assert controller.window_title() == "ShinCAD - 未命名"


def test_dirty_flag_and_title_follow_edits_and_undo(controller):
    add_sketch(controller)
    assert controller.is_dirty
    assert controller.window_title() == "ShinCAD - 未命名*"
    controller.undo()
    assert not controller.is_dirty
    assert controller.window_title() == "ShinCAD - 未命名"
    controller.redo()
    assert controller.is_dirty


def test_undo_redo_labels_and_availability(controller):
    assert controller.undo_text() == "復原"
    assert controller.redo_text() == "重做"
    add_sketch(controller)
    assert controller.undo_text() == "復原 新增特徵"
    assert controller.session.can_undo and not controller.session.can_redo
    controller.undo()
    assert controller.redo_text() == "重做 新增特徵"
    assert controller.session.can_redo and not controller.session.can_undo


def test_state_changed_is_emitted_with_final_undo_state(controller):
    seen = []
    controller.state_changed.connect(lambda: seen.append((controller.session.can_undo, controller.session.can_redo)))
    add_sketch(controller)
    controller.undo()
    assert seen[-1] == (False, True)


def test_failed_command_is_reported_and_document_unchanged(controller):
    errors = []
    controller.error.connect(errors.append)
    result = controller.execute("feature_delete", {"part_id": controller.part_id, "feature_id": "nope"})
    assert not result.ok
    assert errors and "nope" in errors[0]
    assert not controller.is_dirty


def test_save_open_roundtrip(controller, tmp_path):
    sketch_id = add_sketch(controller)
    add_extrude(controller, sketch_id, depth=12)
    target = tmp_path / "demo"
    saved = controller.save(target)
    assert saved.suffix == ".shcad"
    assert not controller.is_dirty
    assert controller.window_title() == "ShinCAD - demo"

    other = DocumentController()
    other.open(saved)
    assert [f.type for f in other.part.features] == ["sketch", "extrude"]
    assert other.part.shape is not None
    assert not other.is_dirty
    assert not other.session.can_undo
    assert other.path == saved


def test_save_without_path_raises(controller):
    with pytest.raises(ValueError):
        controller.save()


def test_open_failure_keeps_current_document(controller, tmp_path):
    add_sketch(controller)
    bad = tmp_path / "bad.shcad"
    bad.write_text("not a zip")
    with pytest.raises(FileFormatError):
        controller.open(bad)
    assert len(controller.part.features) == 1
    assert controller.is_dirty


def test_new_and_open_clear_undo_history_and_signal(controller, tmp_path):
    add_sketch(controller)
    saved = controller.save(tmp_path / "a.shcad")
    add_sketch(controller)
    replaced = []
    controller.replaced.connect(lambda: replaced.append(1))
    controller.new()
    assert replaced == [1]
    assert not controller.session.can_undo and controller.part.features == []
    add_sketch(controller)
    controller.open(saved)
    assert replaced == [1, 1]
    assert not controller.session.can_undo and len(controller.part.features) == 1


def test_export_and_export_error(controller, tmp_path):
    with pytest.raises(ExportError):
        controller.export(tmp_path / "empty.stl")
    add_extrude(controller, add_sketch(controller))
    result = controller.export(tmp_path / "part.stl")
    assert (tmp_path / "part.stl").stat().st_size > 0
    assert result.format.startswith("STL")


def test_execute_checked_reverts_a_feature_that_fails_to_build(controller):
    sketch_id = add_sketch(controller)
    before = controller.document.to_dict()
    result = controller.execute_checked(
        "feature_add",
        {"part_id": controller.part_id, "type": "extrude", "params": {"sketch": sketch_id, "depth": "-5"}},
    )
    assert not result.ok
    assert "depth" in result.message
    assert controller.document.to_dict() == before
    assert controller.session.history() == ["新增特徵"]  # only the sketch


def test_execute_checked_success_is_one_undo_step(controller):
    sketch_id = add_sketch(controller)
    result = controller.execute_checked(
        "feature_add",
        {"part_id": controller.part_id, "type": "extrude", "params": {"sketch": sketch_id, "depth": 5}},
    )
    assert result.ok
    assert controller.session.history() == ["新增特徵", "新增特徵"]
    assert controller.rebuild_errors() == []


def test_rebuild_errors_lists_failing_features(controller):
    sketch_id = add_sketch(controller)
    extrude_id = add_extrude(controller, sketch_id)
    controller.execute("feature_delete", {"part_id": controller.part_id, "feature_id": sketch_id})
    errors = controller.rebuild_errors()
    assert [e[0] for e in errors] == [extrude_id]
