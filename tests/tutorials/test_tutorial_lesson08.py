"""Lesson 8 「進階結合與動作」 builds the mechanism it promises (engine level, no window)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from shincad.assembly.model import get_assembly
from shincad.assembly.problem import get_status
from shincad.tutorials import get_lesson
from shincad.tutorials.headless import HeadlessHost, load_document_of
from shincad.tutorials.runner import LessonRunner


def _open(tmp_path):
    lesson = get_lesson("advanced-mates")
    _kind, document = load_document_of(lesson.start.build(tmp_path))
    return lesson, HeadlessHost("assembly", workdir=tmp_path, document=document)


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    folder = tmp_path_factory.mktemp("lesson8")
    lesson, host = _open(folder)
    LessonRunner(lesson, host, folder).run_all()
    return host


def test_the_start_assembly_has_every_part_on_its_post(tmp_path):
    _lesson, host = _open(tmp_path)
    assembly = get_assembly(host.document)
    assert [c.name for c in assembly.components] == ["底座-1", "大齒輪-1", "小齒輪-1", "擺臂-1"]
    assert sorted(m.type for m in assembly.mates) == ["coincident"] * 3 + ["concentric"] * 3
    status = get_status(host.document)
    assert status.solved and status.total_dof == 3  # one spin per part
    assert [c.fixed for c in assembly.components] == [True, False, False, False]


def test_the_arm_angle_mate_has_a_range_of_0_to_90(finished):
    assembly = get_assembly(finished.document)
    angle = next(m for m in assembly.mates if m.type == "angle")
    assert (angle.value, angle.limit_min, angle.limit_max) == (30.0, 0.0, 90.0)


def test_the_gear_mate_uses_the_outer_circles_and_the_keys_swing_the_arm(finished):
    gear = next(m for m in get_assembly(finished.document).mates if m.type == "gear")
    assert gear.value == pytest.approx(2.0)  # outer radii 20 : 10, so the faces of the lesson are the right ones
    # the second key frame of the demo turned the arm 80 degrees about its post
    keys = get_assembly(finished.document).timeline.keys
    arm_pose = np.array(keys[1].poses["comp4"]).reshape(4, 4)
    assert math.degrees(math.atan2(arm_pose[1, 0], arm_pose[0, 0])) == pytest.approx(80.0, abs=0.5)
    assert [k.time for k in keys] == [0.0, 3.0]


def test_the_motor_drives_the_big_gear_and_the_explode_view_has_two_steps(finished):
    assembly = get_assembly(finished.document)
    assert [(m.kind, m.axis.component) for m in assembly.motors] == [("rotary", "comp2")]
    assert [s.components for s in assembly.explode.steps] == [["comp2", "comp3"], ["comp4"]]
    assert [s.distance for s in assembly.explode.steps] == [40.0, 70.0]
    assert assembly.explode.active


def test_the_file_is_saved_and_no_panel_is_left_that_blocks_the_view(finished):
    assert finished.saved_path().endswith(".shasm") and not finished.is_dirty()
    assert not finished.panel_open("mate") and not finished.panel_open("explode")


def test_a_mate_with_a_range_is_not_reported_as_redundant(finished):
    """The range-limited angle mate is inactive inside its range; the tree must not show the arm as over-defined (+)."""
    status = get_status(finished.document)
    assert status.redundant_mates == [] and status.over_defined == []
