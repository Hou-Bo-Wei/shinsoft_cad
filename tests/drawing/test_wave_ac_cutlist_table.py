"""Wave AC: the cut list table of a weldment part drawing (engine level, no Qt)."""

from __future__ import annotations

from pathlib import Path

import pytest

from shincad.core.fileio import save_document
from shincad.core.session import Session
from shincad.drawing.fileio import new_drawing_document
from shincad.drawing.model import item_by_id
from shincad.drawing.render import render_sheet, table_box
from shincad.drawing.source import source_for
from shincad.sketch3d.model import Sketch3D


def _frame_part(path: Path, *, members: bool = True) -> Path:
    session = Session()
    pid = session.execute("part_create", {"name": "frame"}).data["part_id"]
    sketch = Sketch3D()
    corners = [sketch.add_point(*xyz).id for xyz in ((0, 0, 0), (1000, 0, 0), (1000, 600, 0), (0, 600, 0))]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        sketch.add_line(a, b)
    sid = session.execute("feature_add", {"part_id": pid, "type": "sketch3d", "params": {"sketch": sketch.to_dict()}}).data["feature_id"]
    if members:
        result = session.execute(
            "feature_add",
            {"part_id": pid, "type": "structural_member", "params": {"profile_type": "square_tube", "size": "40x40x3", "groups": [{"sketch": sid}]}},
        )
        assert result.ok and result.data["state"] == "ok", result.message
    save_document(session.document, path)
    return path


def test_cutlist_table_lists_the_grouped_members(tmp_path):
    session = Session(new_drawing_document(str(_frame_part(tmp_path / "frame.shcad"))))
    result = session.execute("cutlist_table_add", {})
    assert result.ok, result.message
    drawing = session.document.drawing_data
    table = item_by_id(drawing, "tables", result.data["table_id"])
    assert table["kind"] == "cutlist" and result.data["rows"] == 2
    texts = [p.text for p in render_sheet(drawing).prims if p.owner == f"table:{table['id']}" and p.kind == "text"]
    assert texts[:6] == ["項次", "數量", "說明", "長度", "角度1", "角度2"]
    assert texts[6:9] == ["1", "2", "方管 40x40x3"] or texts[7] == "2"
    assert any("1040.00" in t for t in texts) and any("640.00" in t for t in texts)
    x0, y0, x1, y1 = table_box(drawing, table, source_for(drawing))
    assert x1 - x0 == pytest.approx(130.0) and y1 - y0 > 0


def test_cutlist_table_needs_members(tmp_path):
    session = Session(new_drawing_document(str(_frame_part(tmp_path / "plain.shcad", members=False))))
    result = session.execute("cutlist_table_add", {})
    assert not result.ok  # a part without weldment members (here without any solid) has no cut list
