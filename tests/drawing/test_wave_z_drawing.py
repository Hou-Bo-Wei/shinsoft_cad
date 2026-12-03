"""Wave Z: a drawing view shows a configuration (組態) of the part."""

from __future__ import annotations

import pytest
from drawing_helpers import make_part_file

from shincad.core.fileio import load_document, save_document
from shincad.core.session import Session
from shincad.drawing.fileio import load_drawing, new_drawing_document, save_drawing
from shincad.drawing.model import item_by_id
from shincad.drawing.render import render_sheet
from shincad.drawing.source import source_for
from shincad.drawing.views import compute_view, view_configuration


def ok(result):
    assert result.ok, result.message
    return result.data


@pytest.fixture
def post(tmp_path):
    """A Ø8 post 20 mm tall with the configuration 長 (40 mm)."""
    path = make_part_file(tmp_path / "post.shcad", cylinders=[(0, 0, 4, 20)], name="post")
    document = load_document(path)
    session = Session(document)
    part = document.parts[0]
    extrude = next(f.id for f in part.features if f.type == "extrude")
    ok(session.execute("config_add", {"part_id": part.id, "name": "長"}))
    ok(session.execute("config_set_value", {"part_id": part.id, "config": "長", "kind": "feature_param", "feature_id": extrude, "key": "depth", "value": 40}))
    save_document(document, path)
    return path


def height_of(drawing, view_id) -> float:
    view = item_by_id(drawing, "views", view_id)
    box = compute_view(drawing, view, source_for(drawing)).bbox()
    return box[3] - box[1]


def test_a_view_can_show_another_configuration(post):
    session = Session(new_drawing_document(str(post)))
    front = ok(session.execute("view_add", {"orientation": "front", "position": [100, 100], "scale": 1}))["view_id"]
    tall = ok(session.execute("view_add", {"orientation": "front", "position": [200, 100], "scale": 1}))["view_id"]
    drawing = session.document.drawing_data
    assert height_of(drawing, front) == pytest.approx(20) and height_of(drawing, tall) == pytest.approx(20)
    data = ok(session.execute("view_configuration_set", {"view_id": tall, "configuration": "長"}))
    assert data["configuration"] == "長"
    assert height_of(drawing, front) == pytest.approx(20)
    assert height_of(drawing, tall) == pytest.approx(40)
    assert not render_sheet(drawing).problems


def test_derived_views_follow_the_configuration_of_their_parent(post):
    session = Session(new_drawing_document(str(post)))
    front = ok(session.execute("view_add", {"orientation": "front", "position": [100, 100], "scale": 1}))["view_id"]
    ok(session.execute("view_configuration_set", {"view_id": front, "configuration": "長"}))
    child_id = ok(session.execute("view_projected_add", {"parent_id": front, "direction": "right", "position": [200, 100]}))["view_id"]
    drawing = session.document.drawing_data
    child = item_by_id(drawing, "views", child_id)
    assert view_configuration(drawing, child) == "長"
    assert height_of(drawing, child_id) == pytest.approx(40)


def test_a_missing_configuration_is_refused_and_clearing_returns_to_the_saved_one(post):
    session = Session(new_drawing_document(str(post)))
    view = ok(session.execute("view_add", {"orientation": "front", "position": [100, 100], "scale": 1}))["view_id"]
    bad = session.execute("view_configuration_set", {"view_id": view, "configuration": "沒有"})
    assert not bad.ok and "沒有" in bad.message
    ok(session.execute("view_configuration_set", {"view_id": view, "configuration": "長"}))
    ok(session.execute("view_configuration_set", {"view_id": view, "configuration": ""}))
    assert "configuration" not in item_by_id(session.document.drawing_data, "views", view)
    assert height_of(session.document.drawing_data, view) == pytest.approx(20)


def test_the_view_configuration_survives_save_and_reopen(post, tmp_path):
    session = Session(new_drawing_document(str(post)))
    view = ok(session.execute("view_add", {"orientation": "front", "position": [100, 100], "scale": 1}))["view_id"]
    ok(session.execute("view_configuration_set", {"view_id": view, "configuration": "長"}))
    target = tmp_path / "post.shdrw"
    save_drawing(session.document, target)
    reopened = load_drawing(target)
    assert item_by_id(reopened.drawing_data, "views", view)["configuration"] == "長"
    assert height_of(reopened.drawing_data, view) == pytest.approx(40)


def test_model_items_of_a_configured_view_come_from_that_configuration(post):
    from shincad.drawing.model_items import model_dimensions

    session = Session(new_drawing_document(str(post)))
    view = ok(session.execute("view_add", {"orientation": "front", "position": [100, 100], "scale": 1}))["view_id"]
    ok(session.execute("view_configuration_set", {"view_id": view, "configuration": "長"}))
    drawing = session.document.drawing_data
    dims = model_dimensions(drawing, item_by_id(drawing, "views", view), source_for(drawing))
    depths = [d for d in dims if d.get("ref", {}).get("kind") == "extrude" or "depth" in str(d.get("ref"))]
    lengths = {round(abs(d["pts"][1][1] - d["pts"][0][1]), 3) for d in dims if d["type"] == "vertical" or d["type"] == "aligned"}
    assert 40.0 in lengths or any(abs(abs(d["pts"][1][1] - d["pts"][0][1]) - 40) < 1e-6 for d in dims), (dims, depths)
