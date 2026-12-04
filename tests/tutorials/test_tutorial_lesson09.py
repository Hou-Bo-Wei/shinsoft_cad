"""Lesson 9 「組合件工具」: the start assembly has the faults the lesson looks for, and the steps fix them (engine level)."""

from __future__ import annotations

import pytest

from shincad.assembly import asm_configs
from shincad.assembly.interference import check_interference
from shincad.assembly.model import get_assembly
from shincad.core.session import Session
from shincad.tutorials import get_lesson
from shincad.tutorials.headless import HeadlessHost, load_document_of
from shincad.tutorials.runner import LessonRunner


def _open(tmp_path):
    lesson = get_lesson("assembly-tools")
    _kind, document = load_document_of(lesson.start.build(tmp_path))
    return lesson, HeadlessHost("assembly", workdir=tmp_path, document=document)


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    folder = tmp_path_factory.mktemp("lesson9")
    lesson, host = _open(folder)
    runner = LessonRunner(lesson, host, folder)
    runner.run_all()
    return host


def test_the_start_assembly_has_one_interference_and_one_pair_that_is_too_close(tmp_path):
    _lesson, host = _open(tmp_path)
    assembly = get_assembly(host.document)
    found = check_interference(assembly)
    assert [(i.first, i.second) for i in found] == [("comp1", "comp2")]
    assert found[0].volume == pytest.approx(345.575, abs=0.01)  # the ring between the 12 mm pin and the 10 mm hole
    result = Session(host.document).execute("clearance_check", {"minimum": 1.0})
    states = {tuple(p["names"]): p["state"] for p in result.data["pairs"]}
    assert states[("底板-1", "蓋板-1")] == "too_close" and not result.data["passed"]
    assert states[("底板-1", "粗銷-1")] == "interference"


def test_raising_the_cover_to_2_mm_passes_the_clearance_check(finished):
    cover = get_assembly(finished.document).component("comp3")
    assert cover.transform[2][3] == pytest.approx(12.0, abs=1e-3)  # plate top 10 + 2
    result = Session(finished.document).execute("clearance_check", {"minimum": 1.0, "components": ["comp1", "comp3"]})
    assert result.data["passed"]


def test_the_fastener_fills_the_free_hole_and_the_pin_hole_is_left_alone(finished):
    assembly = get_assembly(finished.document)
    names = [c.name for c in assembly.components]
    assert any(n.startswith("ISO 4762 M8") for n in names), names  # an 8 mm hole takes an M8 screw
    assert not any(c.name.startswith("ISO") and c.suppressed for c in assembly.components)


def test_the_extra_configuration_hides_the_pin_and_the_interference_goes_with_it(finished):
    assembly = get_assembly(finished.document)
    assert asm_configs.names(assembly) == ["預設", "不含粗銷"] and asm_configs.active_name(assembly) == "預設"
    session = Session(finished.document)
    session.execute("asm_config_activate", {"name": "不含粗銷"})
    pin = get_assembly(finished.document).component("comp2")
    assert pin.suppressed
    assert check_interference(get_assembly(finished.document)) == []
    session.execute("asm_config_activate", {"name": "預設"})
    assert not get_assembly(finished.document).component("comp2").suppressed
    assert [(i.first, i.second) for i in check_interference(get_assembly(finished.document))] == [("comp1", "comp2")]


def test_the_assembly_is_saved(finished):
    assert finished.saved_path().endswith(".shasm") and not finished.is_dirty()
