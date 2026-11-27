"""Datum visibility: saved with the document, outside the undo history."""

from __future__ import annotations

import json
import zipfile

import pytest

from shincad.core.document import Document
from shincad.core.fileio import JSON_MEMBER, load_document, save_document
from shincad.core.session import Session


def _session_with_plane():
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    fid = session.execute(
        "feature_add",
        {"part_id": pid, "type": "ref_plane", "params": {"base": {"kind": "datum", "name": "top"}, "offset": 5}},
    ).data["feature_id"]
    return session, pid, fid


def test_hide_and_show_standard_items():
    session, _, _ = _session_with_plane()
    document = session.document
    assert not document.is_hidden("right")
    assert session.execute("datum_visibility_set", {"item": "right", "visible": False}).ok
    assert document.is_hidden("right")
    assert session.execute("datum_visibility_set", {"item": "right", "visible": True}).ok
    assert not document.is_hidden("right")


def test_visibility_is_not_an_undo_step_and_survives_undo():
    session, pid, fid = _session_with_plane()
    document = session.document
    depth = len(session.history())
    session.execute("datum_visibility_set", {"item": "origin", "visible": False})
    session.execute("datum_visibility_set", {"item": fid, "visible": False})
    assert len(session.history()) == depth
    session.undo()  # undoes the reference plane, not the visibility
    assert document.is_hidden("origin")


def test_view_listener_fires_without_a_document_change():
    session, _, _ = _session_with_plane()
    seen, changed = [], []
    session.document.add_view_listener(lambda d: seen.append(1))
    session.document.add_listener(lambda d: changed.append(1))
    session.execute("datum_visibility_set", {"item": "top", "visible": False})
    assert seen == [1] and changed == []


def test_unknown_item_is_refused():
    session, _, fid = _session_with_plane()
    result = session.execute("datum_visibility_set", {"item": "nonsense", "visible": False})
    assert not result.ok and "找不到可顯示或隱藏的項目" in result.message
    assert session.execute("datum_visibility_set", {"item": "reference", "visible": False}).ok
    assert session.execute("datum_visibility_set", {"item": fid, "visible": False}).ok


def test_a_feature_that_is_not_reference_geometry_is_refused():
    session = Session()
    pid = session.execute("part_create", {"name": "p"}).data["part_id"]
    box = session.execute("feature_add", {"part_id": pid, "type": "box", "params": {"dx": 1, "dy": 1, "dz": 1}})
    result = session.execute("datum_visibility_set", {"item": box.data["feature_id"], "visible": False})
    assert not result.ok


def test_hidden_state_survives_save_and_open(tmp_path):
    session, _, fid = _session_with_plane()
    session.execute("datum_visibility_set", {"item": "right", "visible": False})
    session.execute("datum_visibility_set", {"item": fid, "visible": False})
    save_document(session.document, tmp_path / "a.shcad")
    loaded = load_document(tmp_path / "a.shcad")
    assert loaded.is_hidden("right") and loaded.is_hidden(fid) and not loaded.is_hidden("top")


def test_old_files_without_view_show_everything(tmp_path):
    session, _, _ = _session_with_plane()
    path = tmp_path / "old.shcad"
    save_document(session.document, path)
    with zipfile.ZipFile(path) as zf:
        payload = json.loads(zf.read(JSON_MEMBER))
    assert "view" not in payload["document"]  # nothing hidden: nothing written
    loaded = load_document(path)
    assert loaded.view == {"hidden": []}


def test_garbage_view_data_is_ignored():
    document = Document.from_dict({"name": "x", "view": {"hidden": ["top", 3, "", "top", None]}})
    assert document.view == {"hidden": ["top"]}
    assert Document.from_dict({"name": "x", "view": "oops"}).view == {"hidden": []}


def test_snapshots_leave_the_view_out():
    document = Document("d")
    document.set_hidden("top", True)
    assert "view" not in document.to_dict()
    assert document.to_dict(with_view=True)["view"] == {"hidden": ["top"]}
    document.load_state({"name": "d", "parts": []})
    assert document.is_hidden("top")  # restoring a snapshot keeps what is shown


def test_set_hidden_reports_changes():
    document = Document("d")
    assert document.set_hidden("origin", True) is True
    assert document.set_hidden("origin", True) is False
    assert document.set_hidden("origin", False) is True


@pytest.mark.parametrize("item", ["origin", "top", "front", "right", "axes", "reference"])
def test_every_standard_item_can_be_hidden(item):
    session, _, _ = _session_with_plane()
    assert session.execute("datum_visibility_set", {"item": item, "visible": False}).ok
    assert session.document.is_hidden(item)


def test_sketches_item_hides_every_sketch_and_survives_save_and_open(tmp_path):
    session, _, _ = _session_with_plane()
    document = session.document
    assert not document.is_hidden("sketches")
    assert session.execute("datum_visibility_set", {"item": "sketches", "visible": False}).ok
    assert document.is_hidden("sketches")
    save_document(document, tmp_path / "s.shcad")
    assert load_document(tmp_path / "s.shcad").is_hidden("sketches")
    assert session.execute("datum_visibility_set", {"item": "sketches", "visible": True}).ok
    assert not document.is_hidden("sketches")
