"""kernel.patterns: what a feature changed, and where its copies go."""

from __future__ import annotations

import math

import cadquery
import pytest

from shincad.kernel import patterns
from shincad.kernel.errors import KernelError
from shincad.kernel.primitives import make_box, make_cylinder
from shincad.kernel.volume import measure_volume


def _vol(shape) -> float:
    return measure_volume(shape).value


def _plate():
    return make_box(100, 60, 10)


def test_delta_of_a_boss_and_of_a_cut():
    plate = _plate()
    boss = make_box(10, 10, 5).translate((20, 20, 10))
    with_boss = plate.fuse(boss).clean()
    delta = patterns.feature_delta(plate, with_boss)
    assert delta.removed is None
    assert _vol(delta.added) == pytest.approx(500.0)

    hole = make_cylinder(3, 20, center=(30, 30, -5), axis="z")
    drilled = plate.cut(hole)
    delta = patterns.feature_delta(plate, drilled)
    assert delta.added is None
    assert _vol(delta.removed) == pytest.approx(math.pi * 9 * 10)


def test_delta_of_the_first_feature_is_everything():
    plate = _plate()
    delta = patterns.feature_delta(None, plate)
    assert _vol(delta.added) == pytest.approx(60000.0)


def test_unchanged_shape_gives_an_empty_delta():
    plate = _plate()
    assert patterns.feature_delta(plate, plate).empty


def test_linear_placements_grid_and_skip():
    grid = patterns.linear_placements((1, 0, 0), 25, 4, (0, 1, 0), 20, 3)
    assert len(grid) == 4 * 3 - 1  # the original is not a copy
    skipped = patterns.linear_placements((1, 0, 0), 25, 4, (0, 1, 0), 20, 3, skip=[[1, 1], [3, 2]])
    assert len(skipped) == len(grid) - 2
    box = make_box(1, 1, 1)
    moved = [p.move(box).Center() for p in patterns.linear_placements((1, 0, 0), 10, 3)]
    assert [round(c.x - 0.5) for c in moved] == [10, 20]


@pytest.mark.parametrize("skip", [[[0, 0]], [[5, 0]], [[0, 9]]])
def test_linear_skip_rejects_the_original_and_out_of_range(skip):
    with pytest.raises(KernelError):
        patterns.linear_placements((1, 0, 0), 10, 3, (0, 1, 0), 10, 2, skip=skip)


def test_linear_parallel_directions_are_rejected():
    with pytest.raises(KernelError, match="平行"):
        patterns.linear_placements((1, 0, 0), 10, 3, (-1, 0, 0), 10, 2)


def test_circular_placements_equal_spacing_full_turn_and_partial():
    box = make_box(1, 1, 1).translate((10, 0, 0))
    full = patterns.circular_placements((0, 0, 0), (0, 0, 1), 6)
    assert len(full) == 5
    angles = sorted(round(math.degrees(math.atan2(p.move(box).Center().y, p.move(box).Center().x)) % 360, 3) for p in full)
    first = math.degrees(math.atan2(box.Center().y, box.Center().x))
    assert [round((a - first) % 360, 1) for a in angles] == [60.0, 120.0, 180.0, 240.0, 300.0]
    partial = patterns.circular_placements((0, 0, 0), (0, 0, 1), 4, 90, True)
    centers = [p.move(box).Center() for p in partial]
    got = sorted(round(math.degrees(math.atan2(c.y, c.x)), 3) for c in centers)
    assert got == pytest.approx([first + 30, first + 60, first + 90], abs=0.1)
    stepped = patterns.circular_placements((0, 0, 0), (0, 0, 1), 3, 45, False)
    got = sorted(round(math.degrees(math.atan2(p.move(box).Center().y, p.move(box).Center().x)), 3) for p in stepped)
    assert got == pytest.approx([first + 45, first + 90], abs=0.1)


def test_circular_reverse_goes_the_other_way():
    box = make_box(1, 1, 1).translate((10, 0, 0))
    forward = patterns.circular_placements((0, 0, 0), (0, 0, 1), 4, 90, False)[0].move(box).Center()
    backward = patterns.circular_placements((0, 0, 0), (0, 0, 1), 4, 90, False, reverse=True)[0].move(box).Center()
    assert forward.y > 0 > backward.y


def test_apply_copies_adds_and_cuts_at_every_placement():
    plate = _plate()
    boss = make_box(10, 10, 5).translate((5, 5, 10))
    with_boss = plate.fuse(boss).clean()
    delta = patterns.feature_delta(plate, with_boss)
    placements = patterns.linear_placements((1, 0, 0), 30, 3)
    result = patterns.apply_copies(with_boss, [delta], placements)
    assert _vol(result) == pytest.approx(60000 + 3 * 500)
    hole = make_cylinder(3, 20, center=(50, 30, -5), axis="z")
    drilled = plate.cut(hole)
    cut_delta = patterns.feature_delta(plate, drilled)
    result = patterns.apply_copies(drilled, [cut_delta], patterns.linear_placements((0, 1, 0), 12, 3))
    assert _vol(result) == pytest.approx(60000 - 3 * math.pi * 9 * 10)


def test_a_boss_copy_that_floats_free_is_rejected_with_its_label():
    plate = _plate()
    boss = make_box(10, 10, 5).translate((5, 5, 10))
    with_boss = plate.fuse(boss).clean()
    delta = patterns.feature_delta(plate, with_boss)
    with pytest.raises(KernelError, match="不相連"):
        patterns.apply_copies(with_boss, [delta], patterns.linear_placements((0, 0, 1), 50, 2))


def test_copy_bodies_merged_and_separate():
    box = make_box(10, 10, 10)
    merged = patterns.copy_bodies(box, patterns.linear_placements((1, 0, 0), 10, 3), True)
    assert len(merged.Solids()) == 1 and _vol(merged) == pytest.approx(3000)
    apart = patterns.copy_bodies(box, patterns.linear_placements((1, 0, 0), 30, 3), False)
    assert len(apart.Solids()) == 3 and _vol(apart) == pytest.approx(3000)


def test_mirrored_copy_has_the_same_volume_on_the_other_side():
    box = make_box(10, 10, 10).translate((5, 0, 0))
    image = patterns.mirrored(box, (0, 0, 0), (1, 0, 0))
    assert _vol(image) == pytest.approx(1000)
    assert image.BoundingBox().xmax == pytest.approx(-5)
    assert image.BoundingBox().xmin == pytest.approx(-15)
