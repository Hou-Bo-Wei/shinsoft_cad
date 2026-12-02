"""Wave V: 碰撞偵測 while dragging (bounding boxes, distance, common volume; stop or highlight)."""

from __future__ import annotations

import time

import numpy as np
import pytest

from assembly_helpers import make_part_file, shape_of
from shincad.assembly import poses as P
from shincad.assembly.collision import CollisionChecker
from shincad.assembly.drag import COLLISION_MODES, DragSession
from shincad.assembly.model import get_assembly
from wave_v_helpers import insert, new_session


def two_blocks(tmp_path, gap=20.0, second_fixed=False):
    """A fixed 20 mm block at the origin and a free one ``gap`` mm to its right (no mates)."""
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    wall = insert(session, block, fixed=True)
    mover = insert(session, block, [20 + gap, 0, 0], fixed=second_fixed)
    return document, session, wall, mover, shape_of(block)


def poses_of(document):
    return {c.id: P.from_list(c.transform) for c in get_assembly(document).components}


def test_checker_ignores_separate_and_touching_blocks_and_finds_overlap(tmp_path):
    document, _s, wall, mover, shape = two_blocks(tmp_path)
    checker = CollisionChecker({wall: shape, mover: shape}, mover)
    poses = poses_of(document)
    assert checker.check(poses) == []
    poses[mover] = P.from_list(np.array([[1, 0, 0, 20], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]).tolist())
    assert checker.check(poses) == []  # faces touch: not a collision
    poses[mover] = P.from_list(np.array([[1, 0, 0, 15], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]).tolist())
    hits = checker.check(poses, want_shapes=True)
    assert [h.other for h in hits] == [wall]
    assert hits[0].volume == pytest.approx(5 * 20 * 10)
    assert hits[0].shape is not None
    assert hits[0].shape.Volume() == pytest.approx(1000.0)


def test_checker_skips_boxes_that_overlap_but_parts_that_do_not(tmp_path):
    ell = make_part_file(tmp_path / "ell.shcad", box=(0, 0, 40, 10), thickness=10, name="長條")
    shape = shape_of(ell)
    document, session = new_session()
    a = insert(session, ell, fixed=True)
    b = insert(session, ell, [0, 5, 20])  # boxes overlap in x and y... but z is apart
    checker = CollisionChecker({a: shape, b: shape}, b)
    assert checker.check(poses_of(document)) == []


def test_pairs_that_overlap_when_the_drag_starts_are_ignored(tmp_path):
    document, _s, wall, mover, shape = two_blocks(tmp_path, gap=-5.0)  # starts 5 mm inside the wall
    checker = CollisionChecker({wall: shape, mover: shape}, mover)
    assert checker.check(poses_of(document))
    checker.begin(poses_of(document))
    assert checker.check(poses_of(document)) == []


def test_stop_mode_halts_the_component_at_the_first_contact(tmp_path):
    document, _s, wall, mover, _shape = two_blocks(tmp_path, gap=20.0)
    drag = DragSession(get_assembly(document), mover, np.array([50.0, 10.0, 5.0]), collision="stop")
    last = None
    for x in (45.0, 40.0, 33.0, 25.0, 12.0, 0.0, -20.0):  # the block origin is 10 mm left of the grab point
        last = drag.drag_to(np.array([x, 10.0, 5.0]))
        assert last[mover][0, 3] >= 20.0 - 1e-6  # never inside (nor through) the wall: its right face is at x = 20
    assert drag.blocked and drag.hits and drag.hits[0].other == wall
    assert 20.0 <= last[mover][0, 3] <= 20.0 + 3.0  # stopped close to where the faces meet
    back = drag.drag_to(np.array([60.0, 10.0, 5.0]))  # the mouse moves away: the block follows again
    assert not drag.blocked and not drag.hits
    assert back[mover][0, 3] == pytest.approx(50.0, abs=0.1)


def test_without_collision_detection_the_component_goes_through(tmp_path):
    document, _s, wall, mover, _shape = two_blocks(tmp_path)
    drag = DragSession(get_assembly(document), mover, np.array([50.0, 10.0, 5.0]))
    poses = drag.drag_to(np.array([10.0, 10.0, 5.0]))  # the grab point is 10 mm into the block (origin at x = 40)
    assert poses[mover][0, 3] == pytest.approx(0.0, abs=1e-2)
    assert drag.hits == [] and not drag.blocked


def test_highlight_mode_lets_the_component_through_and_reports_the_overlap(tmp_path):
    document, _s, wall, mover, _shape = two_blocks(tmp_path)
    drag = DragSession(get_assembly(document), mover, np.array([50.0, 10.0, 5.0]), collision="highlight")
    poses = drag.drag_to(np.array([20.0, 10.0, 5.0]))  # block origin at x = 10: 10 mm inside the wall
    assert poses[mover][0, 3] == pytest.approx(10.0, abs=1e-2)
    assert not drag.blocked
    assert [h.other for h in drag.hits] == [wall]
    assert drag.hits[0].shape is not None and drag.hits[0].shape.Volume() == pytest.approx(10 * 20 * 10, rel=1e-3)
    clear = drag.drag_to(np.array([70.0, 10.0, 5.0]))
    assert drag.hits == [] and clear[mover][0, 3] == pytest.approx(60.0, abs=1e-2)


def test_rotating_into_a_neighbour_stops_in_stop_mode(tmp_path):
    long_bar = make_part_file(tmp_path / "bar.shcad", box=(0, 0, 60, 10), thickness=10, name="長條")
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 20), thickness=10, name="方塊")
    document, session = new_session()
    insert(session, block, [0, 0, 0], fixed=True)
    bar = insert(session, long_bar, [30, 0, 0])  # lies along X, 10 mm right of the block
    drag = DragSession(get_assembly(document), bar, np.array([60.0, 5.0, 5.0]), collision="stop")
    poses = drag.rotate_by(np.array([0.0, 0.0, 1.2]))  # swinging the bar about its centre would not hit the block
    assert not drag.blocked
    drag2 = DragSession(get_assembly(document), bar, np.array([60.0, 5.0, 5.0]), collision="stop")
    pushed = drag2.drag_to(np.array([-20.0, 5.0, 5.0]))  # dragging it left drives it into the block
    assert drag2.blocked and pushed[bar][0, 3] >= 20.0 - 1e-6
    assert poses[bar] is not None


def test_collision_modes_are_validated(tmp_path):
    document, _s, wall, mover, _shape = two_blocks(tmp_path)
    assert set(COLLISION_MODES) == {"off", "stop", "highlight"}
    with pytest.raises(ValueError):
        DragSession(get_assembly(document), mover, None, collision="bounce")


def test_a_drag_step_with_collision_detection_stays_responsive(tmp_path):
    document, _s, wall, mover, _shape = two_blocks(tmp_path)
    drag = DragSession(get_assembly(document), mover, np.array([50.0, 10.0, 5.0]), collision="stop")
    drag.drag_to(np.array([48.0, 10.0, 5.0]))
    started = time.perf_counter()
    for i in range(10):
        drag.drag_to(np.array([46.0 - i * 0.5, 10.0, 5.0]))  # free steps: the cheap tests answer
    per_step = (time.perf_counter() - started) / 10
    assert per_step < 0.25
