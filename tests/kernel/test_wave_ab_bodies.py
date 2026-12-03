"""Wave AB kernel: bodies (references, combine, split, move/copy, delete, scoped cut)."""

from __future__ import annotations

import cadquery as cq
import pytest

from shincad.kernel import bodies as bd
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import list_faces
from shincad.kernel.volume import measure_volume


def _box(x, y, z, at=(0, 0, 0)):
    return cq.Workplane().box(x, y, z, centered=False).val().translate(cq.Vector(*at))


def _vol(shape) -> float:
    return measure_volume(shape).value


@pytest.fixture
def two():
    """Two overlapping blocks as separate bodies: 40x30x10 and 20x20x20 at (30, 5, 0)."""
    return bd.make_body_shape([_box(40, 30, 10), _box(20, 20, 20, (30, 5, 0))])


def test_list_bodies_and_references_survive_reordering(two):
    infos = bd.list_bodies(two)
    assert [round(i.volume) for i in infos] == [12000, 8000]
    ref = bd.body_reference(two, 1)
    assert ref["kind"] == "body"
    # the same two bodies in the other order: the reference still finds the 20x20x20 one
    flipped = bd.make_body_shape(list(reversed(two.Solids())))
    assert bd.resolve_body_reference(flipped, ref) == 0
    # a moved (resized) body is still the nearest one
    bigger = bd.make_body_shape([_box(40, 30, 10), _box(22, 22, 22, (29, 4, 0))])
    assert bd.resolve_body_reference(bigger, ref) == 1
    with pytest.raises(StaleReferenceError):
        bd.resolve_body_reference(None, ref)
    with pytest.raises(StaleReferenceError):
        bd.resolve_body_reference(two, {"kind": "face"})


def test_body_of_face(two):
    faces = list_faces(two)
    second = [f.index for f in faces if f.center[0] > 45][0]
    assert bd.body_index_of_face(two, second) == 1
    first = [f.index for f in faces if f.center[0] < 1][0]
    assert bd.body_index_of_face(two, first) == 0


def test_combine_add_merges_overlapping_bodies(two):
    merged = bd.combine_bodies(two, "add", [0, 1])
    assert len(merged.Solids()) == 1
    overlap = 10 * 20 * 10  # x 30..40, y 5..25, z 0..10
    assert _vol(merged) == pytest.approx(12000 + 8000 - overlap, rel=1e-6)


def test_combine_add_needs_contact():
    apart = bd.make_body_shape([_box(10, 10, 10), _box(10, 10, 10, (50, 0, 0))])
    with pytest.raises(KernelError, match="沒有互相接觸"):
        bd.combine_bodies(apart, "add", [0, 1])


def test_combine_subtract_and_common(two):
    cutres = bd.combine_bodies(two, "subtract", [0, 1], main=0)
    assert len(cutres.Solids()) == 1
    assert _vol(cutres) == pytest.approx(12000 - 2000, rel=1e-6)  # the second body is consumed
    kept = bd.combine_bodies(two, "subtract", [0, 1], main=0, keep_tools=True)
    assert [round(b.volume) for b in bd.list_bodies(kept)] == [10000, 8000]
    shared = bd.combine_bodies(two, "common", [0, 1])
    assert _vol(shared) == pytest.approx(2000, rel=1e-6)


def test_split_by_plane_pieces_sum_to_the_original():
    block = _box(40, 30, 10)
    plane = cq.Face.makePlane(400, 400, basePnt=cq.Vector(15, 15, 5), dir=cq.Vector(1, 0, 0))
    result = bd.split_bodies(block, [0], plane)
    pieces = result.Solids()
    assert len(pieces) == 2
    assert sorted(round(_vol(p)) for p in pieces) == [4500, 7500]
    assert sum(_vol(p) for p in pieces) == pytest.approx(_vol(block), rel=1e-9)


def test_split_leaves_other_bodies_and_misses_fail(two):
    plane = cq.Face.makePlane(400, 400, basePnt=cq.Vector(5, 0, 0), dir=cq.Vector(1, 0, 0))
    result = bd.split_bodies(two, [0], plane)
    assert len(result.Solids()) == 3
    far = cq.Face.makePlane(400, 400, basePnt=cq.Vector(500, 0, 0), dir=cq.Vector(1, 0, 0))
    with pytest.raises(KernelError, match="沒有把任何所選本體分成兩塊"):
        bd.split_bodies(two, [0], far)


def test_split_by_closed_tool_solid():
    block = _box(40, 30, 10)
    tool = _box(10, 10, 100, (15, 10, -50))
    result = bd.split_bodies(block, [0], tool)
    volumes = sorted(round(_vol(s)) for s in result.Solids())
    assert volumes == [1000, 11000]


def test_move_and_copy(two):
    moved = bd.copy_move_bodies(two, [1], translate=(100, 0, 0))
    centers = [round(b.center[0]) for b in bd.list_bodies(moved)]
    assert centers == [20, 140]
    copied = bd.copy_move_bodies(two, [1], translate=(100, 0, 0), copy=True, count=2)
    assert len(copied.Solids()) == 4
    assert sorted(round(b.center[0]) for b in bd.list_bodies(copied)) == [20, 40, 140, 240]
    rotated = bd.copy_move_bodies(two, [0], rotate=((0, 0, 0), (0, 0, 1), 90))
    assert bd.list_bodies(rotated)[0].center[0] == pytest.approx(-15, abs=1e-6)
    with pytest.raises(KernelError, match="都是 0"):
        bd.copy_move_bodies(two, [0])


def test_delete_and_keep(two):
    only_first = bd.delete_bodies(two, [1])
    assert len(only_first.Solids()) == 1 and _vol(only_first) == pytest.approx(12000)
    keep_second = bd.delete_bodies(two, [1], keep=True)
    assert _vol(keep_second) == pytest.approx(8000)
    with pytest.raises(KernelError, match="至少要留下一個"):
        bd.delete_bodies(two, [0, 1])


def test_scoped_cut_only_touches_the_chosen_body(two):
    tool = _box(60, 60, 4, (-5, -5, 3))  # a slot through both bodies at z 3..7
    only_first = bd.scoped_cut(two, tool, [0])
    # the slot cuts the first block in a lower and an upper piece; the second body is untouched
    assert [round(b.volume) for b in bd.list_bodies(only_first)] == [3600, 3600, 8000]
    both = bd.scoped_cut(two, tool, [0, 1])
    assert round(_vol(both)) == 12000 + 8000 - 40 * 30 * 4 - 20 * 20 * 4
    with pytest.raises(KernelError, match="沒有移除"):
        bd.scoped_cut(two, _box(5, 5, 5, (200, 0, 0)), [0])


def test_mass_properties_and_step_export_handle_several_bodies(tmp_path):
    from shincad.kernel.export import export_step
    from shincad.kernel.imported import read_cad_file
    from shincad.kernel.measure import mass_properties

    apart = bd.make_body_shape([_box(10, 10, 10), _box(10, 10, 10, (50, 0, 0))])
    mass = mass_properties(apart, density=1000.0)
    assert mass.volume == pytest.approx(2000.0, rel=1e-6)
    assert mass.center[0] == pytest.approx(30.0, abs=1e-6)  # halfway between the two blocks
    target = tmp_path / "two.step"
    export_step(apart, target)
    again = read_cad_file(target)
    assert len(again.Solids()) == 2 and _vol(again) == pytest.approx(2000.0, rel=1e-6)
