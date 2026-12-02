"""The selection as text for the assistant (needs Qt for SelectionModel, no window)."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from shincad.gui.ai_selection import MAX_PICKS, selection_text  # noqa: E402
from shincad.gui.document_controller import DocumentController  # noqa: E402
from shincad.gui.selection import Pick, SelectionModel  # noqa: E402


@pytest.fixture
def env():
    QApplication.instance() or QApplication([])
    controller = DocumentController()
    result = controller.execute(
        "feature_add", {"part_id": controller.part_id, "type": "box", "params": {"dx": 100, "dy": 60, "dz": 20}}
    )
    assert result.ok
    return controller, SelectionModel(), result.data["feature_id"]


def test_nothing_selected_gives_none(env):
    controller, selection, _ = env
    assert selection_text(controller, selection) is None


def test_faces_edges_and_features_carry_descriptions_and_references(env):
    controller, selection, fid = env
    selection.set(
        [Pick("face", 0), Pick("edge", 0), Pick("feature", key=fid), Pick("datum_plane", key="top"), Pick("origin")]
    )
    data = json.loads(selection_text(controller, selection))["selected"]
    assert [e["kind"] for e in data] == ["face", "edge", "feature", "datum_plane", "origin"]
    assert "平面" in data[0]["description"] and data[0]["reference"]["kind"] == "face"
    assert "邊" in data[1]["description"] and data[1]["reference"]["kind"] == "edge"
    assert data[2]["feature_id"] == fid and data[2]["type"] == "box" and data[2]["name"]
    assert data[3]["reference"] == {"kind": "datum", "name": "top"}


def test_numbers_are_rounded_and_the_list_is_capped(env):
    controller, selection, _ = env
    selection.set([Pick("face", i) for i in range(6)] + [Pick("edge", i) for i in range(12)])
    payload = json.loads(selection_text(controller, selection))
    assert len(payload["selected"]) == MAX_PICKS and payload["more_not_shown"] == 18 - MAX_PICKS
    assert "e-15" not in json.dumps(payload) and "-0.0" not in json.dumps(payload)
