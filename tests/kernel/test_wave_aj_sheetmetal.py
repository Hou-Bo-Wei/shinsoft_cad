"""Wave AJ sheet-metal geometry: convert to sheet metal, local unfold / fold, custom-profile flange, miter corner reliefs."""

from __future__ import annotations

import math

import cadquery as cq
import pytest

from shincad.kernel import sheetmetal as sm
from shincad.kernel import sheetmetal_ext as ext
from shincad.kernel import sheetmetal_fold as fold
from shincad.kernel.errors import KernelError
from shincad.kernel.sheetmetal_convert import auto_bend_edges, auto_rip_edges, convert_to_sheet_metal, pair_edge
from shincad.kernel.sheetmetal_profile import profile_flange
from shincad.kernel.topology import list_edges, list_faces

T, R, K = 1.5, 2.0, 0.4
BA90 = sm.bend_allowance(R, T, K, 90)


def _plate(x=100.0, y=60.0) -> cq.Solid:
    return cq.Solid.makeBox(x, y, T)


def _edge(shape, **where) -> int:
    for e in list_edges(shape):
        c = dict(zip("xyz", e.center))
        if e.curve_type == "line" and all(abs(c[k] - v) < 1e-6 for k, v in where.items()):
            return e.index
    raise AssertionError(where)


def _plane(shape, normal_z, z) -> int:
    return next(
        f.index for f in list_faces(shape)
        if f.surface_type == "plane" and abs(f.normal[2] - normal_z) < 1e-6 and abs(f.center[2] - z) < 1e-6
    )


# -- convert to sheet metal ----------------------------------------------------------------------------------------------------


def _box(length=80.0, width=50.0, height=30.0) -> cq.Shape:
    return cq.Workplane("XY").box(length, width, height, centered=False).faces(">Z").shell(-T).val()


def test_convert_a_shelled_box_gives_the_flat_length_of_the_k_factor_model():
    box = _box()
    fixed = _plane(box, -1.0, 0.0)
    result = convert_to_sheet_metal(box, thickness=T, bend_radius=R, k_factor=K, fixed_face=fixed)
    assert result.isValid() and len(result.Solids()) == 1
    flat = sm.flat_pattern(result, T, K)
    assert len(flat.bends) == 4
    length, width = flat.bounding_box
    # bottom (inner span) + two walls (straight part) + two bend allowances along each direction
    assert length == pytest.approx(80 + 2 * (30 - 2 * (R + T)) + 2 * BA90, abs=1e-6)
    assert width == pytest.approx(50 + 2 * (30 - 2 * (R + T)) + 2 * BA90, abs=1e-6)
    assert all(b.inner_radius == pytest.approx(R) and b.angle == pytest.approx(90.0) for b in flat.bends)


def test_convert_rips_open_every_corner():
    box = _box()
    fixed = _plane(box, -1.0, 0.0)
    ripped = convert_to_sheet_metal(box, thickness=T, bend_radius=R, k_factor=K, fixed_face=fixed, rip_gap=0.5)
    narrow = convert_to_sheet_metal(box, thickness=T, bend_radius=R, k_factor=K, fixed_face=fixed, rip_gap=0.1)
    assert ripped.Volume() < narrow.Volume()  # a wider rip removes more material
    # every wall corner is cut through: a probe in the middle of each corner seam is outside the material
    for x, y in ((0, 0), (80, 0), (0, 50), (80, 50)):
        sx, sy = (1 if x == 0 else -1), (1 if y == 0 else -1)
        assert not ripped.isInside(cq.Vector(x + sx * T / 2, y + sy * T / 2, 20.0))


def test_convert_pairs_inner_and_outer_edges_a_thickness_apart():
    box = _box()
    fixed = _plane(box, -1.0, 0.0)
    bends = auto_bend_edges(box, fixed, T)
    assert len(bends) == 4
    pair = pair_edge(box, bends[0], T)
    edges = list_edges(box)
    assert pair.convex != pair.concave
    assert edges[pair.convex].center[2] == pytest.approx(0.0) and edges[pair.concave].center[2] == pytest.approx(T)
    assert pair.angle == pytest.approx(math.pi / 2)
    assert len(auto_rip_edges(box, fixed)) == 8  # four outer and four inner corner edges


def test_convert_reports_a_wrong_thickness_and_a_solid_without_bends():
    box = _box()
    fixed = _plane(box, -1.0, 0.0)
    with pytest.raises(KernelError, match="另一側"):
        convert_to_sheet_metal(box, thickness=3.0, bend_radius=R, k_factor=K, fixed_face=fixed)
    with pytest.raises(KernelError, match="正數"):
        convert_to_sheet_metal(box, thickness=T, bend_radius=0.0, k_factor=K, fixed_face=fixed)
    solid = cq.Solid.makeBox(10, 10, 10)
    with pytest.raises(KernelError):
        convert_to_sheet_metal(solid, thickness=T, bend_radius=R, k_factor=K, fixed_face=_plane(solid, -1.0, 0.0))


# -- local unfold / fold -------------------------------------------------------------------------------------------------------


def _bracket(k=0.5):
    plate = _plate()
    part = sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, length=20)
    return part, fold.analyze(part, thickness=T, k_factor=k, fixed_face=_plane(part, 1.0, T))


def test_unfold_flattens_the_bend_to_the_allowance_and_keeps_the_volume():
    part, plan = _bracket(k=0.5)
    flat = fold.unfold(plan)
    assert flat.isValid() and len(flat.Solids()) == 1
    ba = sm.bend_allowance(R, T, 0.5, 90)
    box = flat.BoundingBox()
    assert box.zmin == pytest.approx(0.0) and box.zmax == pytest.approx(T)
    assert box.xmax == pytest.approx(100 - (R + T) + ba + (20 - (R + T)), abs=1e-6)
    assert flat.Volume() == pytest.approx(part.Volume(), rel=1e-9)  # K = 0.5: the strip has the bend's volume


def test_unfold_with_another_k_factor_changes_the_strip_length():
    part, plan = _bracket(k=0.35)
    flat = fold.unfold(plan)
    ba = sm.bend_allowance(R, T, 0.35, 90)
    assert flat.BoundingBox().xmax == pytest.approx(100 - (R + T) + ba + (20 - (R + T)), abs=1e-6)


def test_fold_restores_the_original_part():
    part, plan = _bracket()
    folded = fold.fold(plan, fold.unfold(plan))
    assert folded.isValid() and len(folded.Solids()) == 1
    assert folded.Volume() == pytest.approx(part.Volume(), rel=1e-9)
    a, b = folded.BoundingBox(), part.BoundingBox()
    assert (a.xmax, a.zmax) == pytest.approx((b.xmax, b.zmax), abs=1e-6)


def test_a_cut_across_the_flat_strip_comes_back_as_a_wedge_of_the_bend():
    part, plan = _bracket()
    bend = plan.bends[0]
    origin = bend.frame[0]
    ba = bend.allowance
    # a 1 mm wide, 10 mm long slot across the strip, starting 1 mm from the strip's start
    slot = cq.Solid.makeBox(1.0, 10.0, 10.0, cq.Vector(origin[0] + 1.0, 20.0, -5.0))
    flat = fold.unfold(plan)
    cut_flat = flat.cut(slot)
    removed_flat = flat.Volume() - cut_flat.Volume()
    assert removed_flat == pytest.approx(1.0 * 10.0 * T, rel=1e-9)
    folded = fold.fold(plan, cut_flat)
    assert folded.isValid() and len(folded.Solids()) == 1
    dtheta = (math.pi / 2) * 1.0 / ba
    expected = 0.5 * dtheta * ((R + T) ** 2 - R ** 2) * 10.0
    assert part.Volume() - folded.Volume() == pytest.approx(expected, rel=1e-6)


def test_a_hole_in_the_flat_flange_moves_with_the_flange_when_folded():
    part, plan = _bracket()
    flat = fold.unfold(plan)
    hole = cq.Solid.makeCylinder(3.0, 10.0, cq.Vector(110.0, 30.0, -2.0), cq.Vector(0, 0, 1))  # in the unfolded flange
    folded = fold.fold(plan, flat.cut(hole))
    assert part.Volume() - folded.Volume() == pytest.approx(math.pi * 9.0 * T, rel=1e-6)
    # in the folded part the hole is in the wall: its centre is d above the start of the vertical wall
    d = 110.0 - (100 - (R + T) + sm.bend_allowance(R, T, 0.5, 90))
    z = T + R + d
    assert not folded.isInside(cq.Vector(100 - T / 2, 30.0, z))
    assert folded.isInside(cq.Vector(100 - T / 2, 30.0, z + 6.0))


def test_unfold_reports_a_missing_bend():
    plate = _plate()
    with pytest.raises(KernelError, match="沒有可以展開的彎折"):
        fold.analyze(plate, thickness=T, k_factor=K, fixed_face=_plane(plate, 1.0, T))


def test_two_bends_unfold_in_a_chain():
    plate = _plate()
    one = sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, length=20)
    # the opposite edge too: a U channel with two bends and a fixed bottom
    two = sm.edge_flange(one, _edge(one, x=0, z=T), thickness=T, bend_radius=R, length=20)
    plan = fold.analyze(two, thickness=T, k_factor=0.5, fixed_face=_plane(two, 1.0, T))
    assert len(plan.bends) == 2
    flat = fold.unfold(plan)
    ba = sm.bend_allowance(R, T, 0.5, 90)
    box = flat.BoundingBox()
    assert box.xmax - box.xmin == pytest.approx(100 - 2 * (R + T) + 2 * ba + 2 * (20 - (R + T)), abs=1e-6)
    back = fold.fold(plan, flat)
    assert back.Volume() == pytest.approx(two.Volume(), rel=1e-9)


# -- custom profile flange -----------------------------------------------------------------------------------------------------


def test_profile_flange_volume_follows_the_trapezoid():
    plate = _plate()
    polygon = [(100, 10, 0), (100, 50, 0), (100, 40, 25), (100, 20, 25)]
    result = profile_flange(plate, _edge(plate, x=100, z=T), polygon, thickness=T, bend_radius=R)
    assert result.isValid() and len(result.Solids()) == 1
    t_len = R + T
    bend = 40 * (math.pi / 2) * T * (R + T / 2)
    flat = T * ((40 * (25 - t_len)) - 0.4 * (25 ** 2 - t_len ** 2))  # width(h) = 40 - 0.8 h
    expected = bend + flat - 40 * T * (R + T)
    assert result.Volume() - plate.Volume() == pytest.approx(expected, rel=2e-5)  # the cut starts 1 µm past the bend
    top = result.BoundingBox()
    assert top.zmax == pytest.approx(25.0, abs=1e-6)


def test_profile_flange_with_a_notch_has_less_material_than_the_plain_flange():
    plate = _plate()
    index = _edge(plate, x=100, z=T)
    plain = sm.edge_flange(plate, index, thickness=T, bend_radius=R, length=25)
    notched = profile_flange(
        plate, index, [(100, 0, 0), (100, 60, 0), (100, 60, 25), (100, 40, 25), (100, 40, 15), (100, 20, 15), (100, 20, 25), (100, 0, 25)],
        thickness=T, bend_radius=R,
    )
    assert notched.isValid() and len(notched.Solids()) == 1
    assert plain.Volume() - notched.Volume() == pytest.approx(20 * (25 - 15) * T, rel=1e-6)


def test_profile_flange_errors():
    plate = _plate()
    index = _edge(plate, x=100, z=T)
    with pytest.raises(KernelError, match="超出"):
        profile_flange(plate, index, [(100, -5, 0), (100, 50, 0), (100, 50, 20), (100, -5, 20)], thickness=T, bend_radius=R)
    with pytest.raises(KernelError, match="不夠高"):
        profile_flange(plate, index, [(100, 10, 0), (100, 50, 0), (100, 50, 2), (100, 10, 2)], thickness=T, bend_radius=R)


# -- miter flange corner relief options ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["circular", "square", "obround", "tear"])
def test_every_corner_relief_cuts_material_at_the_miter_corner(kind):
    plate = _plate()
    chain = [_edge(plate, x=100, z=T), _edge(plate, y=60, z=T)]
    base = ext.flange_chain(plate, chain, thickness=T, bend_radius=R, length=20, gap=0.1)
    relieved = ext.flange_chain(plate, chain, thickness=T, bend_radius=R, length=20, gap=0.1, corner_relief=kind, corner_size=3.0)
    assert relieved.isValid() and len(relieved.Solids()) == 1
    assert relieved.Volume() < base.Volume() - 1e-3
    assert kind in ext.CORNER_RELIEF_TYPES


def test_tear_relief_is_much_smaller_than_an_obround_one():
    plate = _plate()
    chain = [_edge(plate, x=100, z=T), _edge(plate, y=60, z=T)]
    tear = ext.flange_chain(plate, chain, thickness=T, bend_radius=R, length=20, gap=0.1, corner_relief="tear", corner_size=3.0)
    obround = ext.flange_chain(plate, chain, thickness=T, bend_radius=R, length=20, gap=0.1, corner_relief="obround", corner_size=3.0)
    assert tear.Volume() > obround.Volume() + 5.0
