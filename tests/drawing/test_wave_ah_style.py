"""Wave AH: dimensions follow the document's units and dimension standard (文件屬性)."""

from __future__ import annotations

import pytest
from drawing_helpers import make_dimensioned_plate

from shincad.core import doc_props
from shincad.core.session import Session
from shincad.drawing.fileio import new_drawing_document
from shincad.drawing.render import render_sheet


def ok(result):
    assert result.ok, result.message
    return result.data


@pytest.fixture()
def drawing(tmp_path):
    plate = make_dimensioned_plate(tmp_path / "p.shcad")
    session = Session(new_drawing_document(str(plate)))
    view = ok(session.execute("view_add", {"orientation": "top"}))["view_id"]
    ok(session.execute("dimension_add", {"view_id": view, "type": "horizontal", "pts": [[-50, -30], [50, -30]]}))
    ok(session.execute("dimension_add", {"view_id": view, "type": "diameter", "pts": [[-25, 0]], "radius": 5}))
    return session


def texts(render):
    return [p.text for p in render.prims if p.kind == "text" and p.layer == "DIMENSIONS"]


def prims_of_kind(render, kind):
    return [p for p in render.prims if p.layer == "DIMENSIONS" and p.kind == kind]


def test_default_document_is_unchanged(drawing):
    render = render_sheet(drawing.document)
    assert "100" in texts(render) and "Ø10" in texts(render)
    assert [t for t in texts(render)] == [t for t in texts(render_sheet(drawing.document.drawing_data))]  # dict and document agree


def test_dimensions_are_written_in_the_document_units(drawing):
    ok(drawing.execute("document_properties_set", {"units": {"system": "IPS", "length_decimals": 3}}))
    render = render_sheet(drawing.document)
    assert "3.937" in texts(render) and "Ø0.394" in texts(render)
    # a plain dict has no properties: millimetres, as before (the DXF export renders it that way)
    assert "100" in texts(render_sheet(drawing.document.drawing_data))


def test_text_height_and_arrow_style_follow_the_standard(drawing):
    base = render_sheet(drawing.document)
    base_height = {p.height for p in base.prims if p.kind == "text" and p.layer == "DIMENSIONS"}
    assert base_height == {3.5}
    solids_before = len(prims_of_kind(base, "solid"))
    assert solids_before > 0
    ok(drawing.execute("document_properties_set", {"standard": {"name": "ANSI", "text_height": 5.0}}))
    big = render_sheet(drawing.document)
    assert {p.height for p in big.prims if p.kind == "text" and p.layer == "DIMENSIONS"} == {5.0}
    ok(drawing.execute("document_properties_set", {"standard": {"name": "ISO", "arrow_style": "open"}}))
    open_arrows = render_sheet(drawing.document)
    assert len(prims_of_kind(open_arrows, "solid")) == 0 and len(prims_of_kind(open_arrows, "line")) > len(prims_of_kind(base, "line"))
    ok(drawing.execute("document_properties_set", {"standard": {"arrow_style": "closed"}}))
    closed = render_sheet(drawing.document)
    assert len(prims_of_kind(closed, "solid")) == 0 and len(prims_of_kind(closed, "poly")) >= solids_before


def test_tolerance_display_forces_a_presentation(drawing):
    dims = drawing.document.drawing_data["dimensions"]
    horizontal = next(d for d in dims if d["type"] == "horizontal")
    ok(drawing.execute("dimension_tolerance_set", {"dimension_id": horizontal["id"], "kind": "bilateral", "upper": 0.2, "lower": -0.1}))
    assert "+0.2" in texts(render_sheet(drawing.document)) and "-0.1" in texts(render_sheet(drawing.document))
    ok(drawing.execute("document_properties_set", {"standard": {"tolerance_display": "hidden"}}))
    assert "+0.2" not in texts(render_sheet(drawing.document))
    ok(drawing.execute("document_properties_set", {"standard": {"tolerance_display": "limit"}}))
    assert "100.2" in texts(render_sheet(drawing.document)) and "99.9" in texts(render_sheet(drawing.document))


def test_the_style_is_reset_after_rendering(drawing):
    from shincad.drawing import annotate

    ok(drawing.execute("document_properties_set", {"units": {"system": "IPS"}, "standard": {"text_height": 7}}))
    render_sheet(drawing.document)
    assert annotate.style().plain
    assert doc_props.get_properties(drawing.document).units.length == "in"
