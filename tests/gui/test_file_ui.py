"""FileUi: dialogs are replaced by recorded stand-ins; no window is shown."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from gui_doc_helpers import add_extrude, add_sketch  # noqa: E402
from shincad.gui import file_ui  # noqa: E402
from shincad.gui.document_controller import DocumentController  # noqa: E402
from shincad.gui.file_ui import FileUi  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class Dialogs:
    """Programmable replacement for the module-level dialog helpers."""

    def __init__(self, monkeypatch):
        self.answer = file_ui.CANCEL
        self.open_path = ""
        self.save_path = ""
        self.export_pick = ("", "")
        self.errors: list[tuple[str, str]] = []
        self.infos: list[tuple[str, str]] = []
        self.asked = 0
        monkeypatch.setattr(file_ui, "_ask_save", self._ask)
        monkeypatch.setattr(file_ui, "_pick_open_path", lambda parent: self.open_path)
        monkeypatch.setattr(file_ui, "_pick_save_path", lambda parent, suggested: self.save_path)
        monkeypatch.setattr(file_ui, "_pick_export_path", lambda parent, suggested: self.export_pick)
        monkeypatch.setattr(file_ui, "_show_error", lambda parent, title, msg: self.errors.append((title, msg)))
        monkeypatch.setattr(file_ui, "_show_info", lambda parent, title, msg: self.infos.append((title, msg)))

    def _ask(self, parent, name):
        self.asked += 1
        return self.answer


@pytest.fixture
def ui(qapp, monkeypatch):
    controller = DocumentController()
    widget = QWidget()
    ui = FileUi(widget, controller)
    ui.dialogs = Dialogs(monkeypatch)
    ui.messages = []
    ui.notify = ui.messages.append
    yield ui
    widget.deleteLater()


def test_clean_document_is_discarded_without_asking(ui):
    assert ui.new()
    assert ui.dialogs.asked == 0


def test_new_with_unsaved_changes_cancel_keeps_document(ui):
    add_sketch(ui.controller)
    ui.dialogs.answer = file_ui.CANCEL
    assert ui.new() is False
    assert ui.dialogs.asked == 1
    assert len(ui.controller.part.features) == 1


def test_new_with_unsaved_changes_discard_starts_fresh(ui):
    add_sketch(ui.controller)
    ui.dialogs.answer = file_ui.DISCARD
    assert ui.new()
    assert ui.controller.part.features == []
    assert not ui.controller.is_dirty


def test_new_with_unsaved_changes_save_writes_file_first(ui, tmp_path):
    add_sketch(ui.controller)
    ui.dialogs.answer = file_ui.SAVE
    ui.dialogs.save_path = str(tmp_path / "kept.shcad")
    assert ui.new()
    assert (tmp_path / "kept.shcad").is_file()
    assert ui.controller.part.features == []


def test_save_cancelled_in_dialog_aborts_new(ui):
    add_sketch(ui.controller)
    ui.dialogs.answer = file_ui.SAVE
    ui.dialogs.save_path = ""  # user cancels the file dialog
    assert ui.new() is False
    assert len(ui.controller.part.features) == 1


def test_save_uses_existing_path_without_dialog(ui, tmp_path):
    ui.dialogs.save_path = str(tmp_path / "first.shcad")
    assert ui.save()
    add_sketch(ui.controller)
    ui.dialogs.save_path = str(tmp_path / "never.shcad")
    assert ui.save()
    assert not (tmp_path / "never.shcad").exists()
    assert not ui.controller.is_dirty
    assert ui.messages and "first.shcad" in ui.messages[-1]


def test_save_as_changes_path(ui, tmp_path):
    ui.dialogs.save_path = str(tmp_path / "a.shcad")
    assert ui.save_as()
    ui.dialogs.save_path = str(tmp_path / "b")
    assert ui.save_as()
    assert ui.controller.path == tmp_path / "b.shcad"
    ui.dialogs.save_path = ""
    assert ui.save_as() is False


def test_save_failure_is_reported(ui, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    ui.dialogs.save_path = str(blocker / "x.shcad")  # parent is a file: cannot be created
    assert ui.save_as() is False
    assert ui.dialogs.errors and ui.dialogs.errors[0][0] == "儲存失敗"


def test_open_roundtrip_and_prompt_when_dirty(ui, tmp_path):
    add_extrude(ui.controller, add_sketch(ui.controller))
    ui.dialogs.save_path = str(tmp_path / "m.shcad")
    assert ui.save()
    add_sketch(ui.controller)
    ui.dialogs.answer = file_ui.CANCEL
    ui.dialogs.open_path = str(tmp_path / "m.shcad")
    assert ui.open() is False
    ui.dialogs.answer = file_ui.DISCARD
    assert ui.open()
    assert [f.type for f in ui.controller.part.features] == ["sketch", "extrude"]


def test_open_bad_file_shows_chinese_message_and_keeps_document(ui, tmp_path):
    add_sketch(ui.controller)
    ui.dialogs.answer = file_ui.DISCARD
    bad = tmp_path / "bad.shcad"
    bad.write_text("garbage")
    ui.dialogs.open_path = str(bad)
    assert ui.open() is False
    title, message = ui.dialogs.errors[0]
    assert title == "開啟失敗" and "專案檔" in message
    assert len(ui.controller.part.features) == 1


def test_open_cancelled_dialog_does_nothing(ui):
    ui.dialogs.open_path = ""
    assert ui.open() is False
    assert ui.dialogs.errors == []


def test_export_stl_adds_extension_from_filter(ui, tmp_path):
    add_extrude(ui.controller, add_sketch(ui.controller))
    ui.dialogs.export_pick = (str(tmp_path / "out"), "STL（網格） (*.stl)")
    assert ui.export()
    assert (tmp_path / "out.stl").stat().st_size > 0
    assert ui.dialogs.errors == []


def test_export_empty_part_reports_error(ui, tmp_path):
    ui.dialogs.export_pick = (str(tmp_path / "e.stl"), "")
    assert ui.export() is False
    assert ui.dialogs.errors[0][0] == "匯出失敗"


def test_export_warnings_are_shown(ui, tmp_path):
    sketch_id = add_sketch(ui.controller)
    add_extrude(ui.controller, sketch_id)
    add_extrude(ui.controller, sketch_id, depth=5)
    ui.controller.execute(
        "feature_edit",
        {"part_id": ui.controller.part_id, "feature_id": ui.controller.part.features[-1].id, "params": {"depth": "bogus"}},
    )
    ui.dialogs.export_pick = (str(tmp_path / "w.step"), "STEP (*.step *.stp)")
    assert ui.export()
    assert ui.dialogs.infos and "重建失敗" in ui.dialogs.infos[0][1]


def test_extension_of_filter():
    assert file_ui._extension_of_filter("STEP (*.step *.stp)") == ".step"
    assert file_ui._extension_of_filter("") == ""
