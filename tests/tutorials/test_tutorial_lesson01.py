"""Lesson 1 「第一個零件」 builds the part it promises (engine level)."""

from __future__ import annotations

import math

import pytest

from shincad.kernel.volume import measure_volume
from shincad.tutorials import get_lesson
from shincad.tutorials.headless import HeadlessHost
from shincad.tutorials.runner import LessonRunner


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    folder = tmp_path_factory.mktemp("lesson1")
    lesson = get_lesson("first-part")
    host = HeadlessHost("part", workdir=folder)
    runner = LessonRunner(lesson, host, folder)
    runner.run_all()
    return host


def test_the_part_has_the_features_of_the_lesson_in_order(finished):
    part = finished.document.parts[0]
    assert [(f.type, f.params.get("mode")) for f in part.features] == [
        ("sketch", None), ("extrude", "add"), ("sketch", None), ("extrude", "cut"), ("fillet", None),
    ]
    assert all(s.state != "error" for s in part.statuses.values())


def test_the_solid_is_a_filleted_80_by_50_by_20_block_with_a_20_mm_hole(finished):
    volume = measure_volume(finished.document.parts[0].shape).value
    block = 80 * 50 * 20 - math.pi * 10**2 * 20
    corners = 4 * (1 - math.pi / 4) * 3**2 * 20
    assert volume == pytest.approx(block - corners, rel=1e-3)


def test_the_material_is_aluminium_and_the_file_is_saved(finished):
    assert "鋁合金" in finished.document.parts[0].material["name"]
    assert finished.saved_path().endswith(".shcad") and not finished.is_dirty()
    assert "mass_properties" in {p for p in ("mass_properties",) if finished.panel_open(p)}


def test_the_first_sketch_is_centred_on_the_origin_and_fully_dimensioned(finished):
    sketch = finished.document.parts[0].features[0].params["sketch"]
    xs = [e["x"] for e in sketch["entities"] if e["kind"] == "point"]
    ys = [e["y"] for e in sketch["entities"] if e["kind"] == "point"]
    assert (min(xs), max(xs), min(ys), max(ys)) == pytest.approx((-40, 40, -25, 25))
