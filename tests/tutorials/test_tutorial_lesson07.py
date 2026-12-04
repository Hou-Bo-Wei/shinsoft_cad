"""Lesson 7 「第一個組合件」 builds the assembly it promises (engine level, no window)."""

from __future__ import annotations

import numpy as np
import pytest

from shincad.assembly.model import get_assembly
from shincad.assembly.problem import get_status
from shincad.tutorials import get_lesson
from shincad.tutorials.headless import HeadlessHost, load_document_of
from shincad.tutorials.runner import LessonRunner


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    folder = tmp_path_factory.mktemp("lesson7")
    lesson = get_lesson("first-assembly")
    _kind, document = load_document_of(lesson.start.build(folder))
    host = HeadlessHost("assembly", workdir=folder, document=document)
    LessonRunner(lesson, host, folder).run_all()
    return host


def _position(host, name: str) -> np.ndarray:
    comp = next(c for c in get_assembly(host.document).components if c.name.startswith(name))
    return np.array(comp.transform)[:3, 3]


def test_the_start_folder_has_the_three_part_files_and_an_empty_assembly(tmp_path):
    lesson = get_lesson("first-assembly")
    path = lesson.start.build(tmp_path)
    assert path.suffix == ".shasm" and get_assembly(load_document_of(path)[1]).components == []
    assert {p.name for p in tmp_path.glob("*.shcad")} == {"底板.shcad", "插銷.shcad", "蓋板.shcad"}


def test_the_base_is_fixed_and_the_other_two_float(finished):
    components = {c.name: c.fixed for c in get_assembly(finished.document).components}
    assert components == {"底板-1": True, "插銷-1": False, "蓋板-1": False}


def test_the_mates_put_the_parts_where_the_lesson_says(finished):
    # pin: axis at the hole (-25, 0), its top datum plane on the plate top (z = 10); cover 5 mm / 15 mm from the plate edges
    assert _position(finished, "插銷") == pytest.approx((-25, 0, 10), abs=1e-3)
    assert _position(finished, "蓋板") == pytest.approx((20, 0, 10), abs=1e-3)
    types = sorted(m.type for m in get_assembly(finished.document).mates)
    assert types == ["coincident", "coincident", "concentric", "distance", "distance"]


def test_only_the_pin_can_still_turn(finished):
    status = get_status(finished.document)
    assert status.solved and status.total_dof == 1


def test_the_assembly_is_saved_and_no_form_is_left_open(finished):
    assert finished.saved_path().endswith(".shasm") and not finished.is_dirty()
    assert not finished.panel_open("mate")
