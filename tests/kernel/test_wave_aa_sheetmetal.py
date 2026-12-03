"""Wave AA sheet-metal geometry: partial-width flanges, reliefs, mitered chains, hems and closed corners.

Volumes and developed lengths are compared with analytic values of the K-factor model."""

from __future__ import annotations

import math

import cadquery as cq
import pytest

from shincad.kernel import sheetmetal as sm
from shincad.kernel import sheetmetal_ext as ext
from shincad.kernel.errors import KernelError
from shincad.kernel.topology import list_edges, list_faces

T, R, K = 1.5, 2.0, 0.4
PLATE = (100.0, 60.0)


def _plate() -> cq.Solid:
    return cq.Solid.makeBox(PLATE[0], PLATE[1], T)


def _edge(shape, **where) -> int:
    for e in list_edges(shape):
        c = dict(zip("xyz", e.center))
        if e.curve_type == "line" and all(abs(c[k] - v) < 1e-6 for k, v in where.items()):
            return e.index
    raise AssertionError(where)


def _bend_area(angle_deg: float, r_in: float = R) -> float:
    return math.radians(angle_deg) * T * (r_in + T / 2.0)


def _flat(shape):
    return sm.flat_pattern(shape, T, K)


# -- plain flange through the chain routine ---------------------------------------------------------


def test_flange_chain_matches_the_edge_flange():
    plate = _plate()
    index = _edge(plate, x=100, z=T)
    a = sm.edge_flange(plate, index, thickness=T, bend_radius=R, length=20)
    b = ext.flange_chain(plate, [index], thickness=T, bend_radius=R, length=20)
    assert b.isValid() and len(b.Solids()) == 1
    assert b.Volume() == pytest.approx(a.Volume(), rel=1e-9)


# -- partial width and reliefs ----------------------------------------------------------------------

TRIM = R + T  # material inside, 90 degrees: the bend starts R + T before the edge
STRAIGHT = 20.0 - (R + T)  # length measured from the outer virtual sharp


@pytest.mark.parametrize("start,end", [(10.0, 15.0), (0.0, 20.0), (7.5, 0.0)])
def test_partial_width_flange_volume_and_flat_length(start, end):
    plate = _plate()
    width = PLATE[1] - start - end
    result = ext.flange_chain(plate, [_edge(plate, x=100, z=T)], thickness=T, bend_radius=R, length=20,
                              start_offset=start, end_offset=end, relief_type="none")
    assert result.isValid() and len(result.Solids()) == 1
    expected = plate.Volume() - width * T * TRIM + width * (T * STRAIGHT + _bend_area(90))
    assert result.Volume() == pytest.approx(expected, rel=1e-6)
    flat = _flat(result)
    assert max(flat.bounding_box) == pytest.approx(100 - TRIM + sm.bend_allowance(R, T, K, 90) + STRAIGHT, abs=1e-6)


@pytest.mark.parametrize("kind", ["rectangular", "obround", "tear"])
def test_relief_shapes_remove_the_expected_material(kind):
    plate = _plate()
    index = _edge(plate, x=100, z=T)
    none = ext.flange_chain(plate, [index], thickness=T, bend_radius=R, length=20, start_offset=10, end_offset=15,
                            relief_type="none")
    result = ext.flange_chain(plate, [index], thickness=T, bend_radius=R, length=20, start_offset=10, end_offset=15,
                              relief_type=kind, relief_width=2.0)
    assert result.isValid() and len(result.Solids()) == 1
    width = {"rectangular": 2.0, "obround": 2.0, "tear": max(0.01, 0.02 * T)}[kind]
    area = width * TRIM + (math.pi * width * width / 8.0 if kind == "obround" else 0.0)
    assert none.Volume() - result.Volume() == pytest.approx(2 * area * T, rel=1e-6)
    # the notches show in the flat pattern: the outline loses exactly the notch area
    assert _flat(none).area - _flat(result).area == pytest.approx(2 * area, rel=0.02)


def test_relief_beside_a_flange_that_fills_the_edge_is_left_out():
    plate = _plate()
    index = _edge(plate, x=100, z=T)
    a = ext.flange_chain(plate, [index], thickness=T, bend_radius=R, length=20, relief_type="none")
    b = ext.flange_chain(plate, [index], thickness=T, bend_radius=R, length=20, relief_type="obround", relief_width=3)
    assert b.Volume() == pytest.approx(a.Volume(), rel=1e-12)


def test_flange_offsets_must_leave_a_width():
    plate = _plate()
    with pytest.raises(KernelError, match="偏移"):
        ext.flange_chain(plate, [_edge(plate, x=100, z=T)], thickness=T, bend_radius=R, length=20,
                         start_offset=40, end_offset=30)
    with pytest.raises(KernelError, match="偏移"):
        ext.flange_chain(plate, [_edge(plate, x=100, z=T)], thickness=T, bend_radius=R, length=20, start_offset=-1)


# -- miter flange -----------------------------------------------------------------------------------


def _corner_edges(plate):
    return [_edge(plate, x=100, z=T), _edge(plate, y=60, z=T)]


def test_miter_gap_removes_a_slab_along_the_miter_plane():
    plate = _plate()
    base = ext.flange_chain(plate, _corner_edges(plate), thickness=T, bend_radius=R, length=20, gap=0.0)
    gapped = ext.flange_chain(plate, _corner_edges(plate), thickness=T, bend_radius=R, length=20, gap=0.5)
    assert base.isValid() and gapped.isValid() and len(gapped.Solids()) == 1
    section = _bend_area(90) + T * STRAIGHT
    # the miter plane cuts the flange section stretched by sqrt(2) along the diagonal
    assert base.Volume() - gapped.Volume() == pytest.approx(0.5 * math.sqrt(2.0) * section, rel=1e-6)


def test_miter_chain_has_two_bends_and_unfolds():
    plate = _plate()
    result = ext.flange_chain(plate, _corner_edges(plate), thickness=T, bend_radius=R, length=20, gap=0.5)
    flat = _flat(result)
    assert len(flat.bends) == 2 and all(b.angle == pytest.approx(90.0, abs=1e-6) for b in flat.bends)
    # plate 100 x 60, both flanges unfolded outwards: (100 - trim + BA + straight) by (60 - trim + BA + straight)
    each = TRIM * -1 + sm.bend_allowance(R, T, K, 90) + STRAIGHT
    length, width = flat.bounding_box
    assert length == pytest.approx(100 + each, abs=1e-6) and width == pytest.approx(60 + each, abs=1e-6)


def test_miter_chain_edges_may_come_in_any_order():
    plate = _plate()
    edges = _corner_edges(plate)
    a = ext.flange_chain(plate, edges, thickness=T, bend_radius=R, length=20, gap=0.3)
    b = ext.flange_chain(plate, edges[::-1], thickness=T, bend_radius=R, length=20, gap=0.3)
    assert a.Volume() == pytest.approx(b.Volume(), rel=1e-9)


def test_miter_rejects_edges_that_do_not_touch():
    plate = _plate()
    with pytest.raises(KernelError, match="連續"):
        ext.flange_chain(plate, [_edge(plate, x=100, z=T), _edge(plate, x=0, z=T)], thickness=T, bend_radius=R,
                         length=20)


@pytest.mark.parametrize("kind", ["circular", "square"])
def test_corner_relief_cuts_the_plate_at_the_bend_intersection(kind):
    plate = _plate()
    plain = ext.flange_chain(plate, _corner_edges(plate), thickness=T, bend_radius=R, length=20, gap=0.5)
    relieved = ext.flange_chain(plate, _corner_edges(plate), thickness=T, bend_radius=R, length=20, gap=0.5,
                                corner_relief=kind, corner_size=4.0)
    assert relieved.isValid() and len(relieved.Solids()) == 1
    assert 0.0 < plain.Volume() - relieved.Volume() < 16.0 * T
    assert len(_flat(relieved).bends) == 2


def test_profile_flange_with_a_second_bend_has_the_analytic_developed_length():
    plate = _plate()
    # up 20 mm (outer face, from the outer virtual sharp) then turn toward +x for 10 mm
    profile = [(0.0, 0.0), (0.0, 20.0), (10.0, 20.0)]
    result = ext.flange_chain(plate, [_edge(plate, x=100, z=T)], thickness=T, bend_radius=R, profile=profile)
    assert result.isValid() and len(result.Solids()) == 1
    flat = _flat(result)
    assert len(flat.bends) == 2
    # the polyline is the outer face of the first bend (radius R + T) and the inner face of the second (radius R)
    straight_1 = 20.0 - (R + T) - R
    straight_2 = 10.0 - R
    ba = sm.bend_allowance(R, T, K, 90)
    assert max(flat.bounding_box) == pytest.approx(100 - TRIM + ba + straight_1 + ba + straight_2, abs=1e-6)


def test_profile_must_lean_toward_the_bend_side():
    plate = _plate()
    with pytest.raises(KernelError, match="彎折側"):
        ext.flange_chain(plate, [_edge(plate, x=100, z=T)], thickness=T, bend_radius=R,
                         profile=[(0.0, 0.0), (5.0, -10.0)])


def test_profile_to_local_picks_the_end_nearest_to_the_edge():
    plate = _plate()
    index = _edge(plate, x=100, z=T)
    far, near = (100.0, 0.0, 30.0), (100.0, 0.0, 0.0)
    a = ext.profile_to_local(plate, [index], [far, near], thickness=T)
    b = ext.profile_to_local(plate, [index], [near, far], thickness=T)
    assert a == b
    assert a[0] == (0.0, 0.0)
    assert a[1][1] == pytest.approx(30.0)  # z = height above the sheet


# -- hems -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind,gap", [("closed", 0.0), ("open", 3.0)])
def test_closed_and_open_hem_volume_and_developed_length(kind, gap):
    plate = _plate()
    length = 12.0
    result = ext.hem(plate, [_edge(plate, x=100, z=T)], thickness=T, kind=kind, length=length, gap=gap)
    assert result.isValid() and len(result.Solids()) == 1
    r_in = (ext.CLOSED_HEM_GAP if kind == "closed" else gap) / 2.0
    r_out = r_in + T
    straight = length - r_out
    area = _bend_area(180, r_in) + T * straight
    assert result.Volume() == pytest.approx(plate.Volume() - PLATE[1] * T * r_out + PLATE[1] * area, rel=1e-6)
    flat = _flat(result)
    assert len(flat.bends) == 1 and flat.bends[0].angle == pytest.approx(180.0, abs=1e-6)
    assert flat.bends[0].inner_radius == pytest.approx(r_in, abs=1e-9)
    expected = (100 - r_out) + sm.bend_allowance(r_in, T, K, 180) + straight
    assert max(flat.bounding_box) == pytest.approx(expected, abs=1e-6)
    assert min(flat.bounding_box) == pytest.approx(PLATE[1], abs=1e-6)
    # the folded leg lies on the sheet: the part is 2 T + the gap thick over the hem length
    box = result.BoundingBox()
    assert box.zmax == pytest.approx(2 * T + 2 * r_in, abs=1e-6)
    assert box.xmax == pytest.approx(100.0, abs=1e-6)


def test_hem_bend_outside_does_not_shorten_the_plate():
    plate = _plate()
    result = ext.hem(plate, [_edge(plate, x=100, z=T)], thickness=T, kind="open", length=8, gap=2, position="bend_outside")
    assert result.BoundingBox().xmax == pytest.approx(100 + (1.0 + T), abs=1e-6)
    assert max(_flat(result).bounding_box) == pytest.approx(100 + sm.bend_allowance(1.0, T, K, 180) + (8 - 2.5),
                                                              abs=1e-6)


@pytest.mark.parametrize("angle,radius,leg", [(215.0, 2.0, 1.0), (200.0, 3.0, 2.0)])
def test_teardrop_hem_developed_length(angle, radius, leg):
    plate = _plate()
    result = ext.hem(plate, [_edge(plate, x=100, z=T)], thickness=T, kind="teardrop", angle=angle, radius=radius,
                     length=leg)
    assert result.isValid()
    flat = _flat(result)
    assert flat.bends[0].angle == pytest.approx(angle, abs=1e-6)
    expected = (100 - (radius + T)) + sm.bend_allowance(radius, T, K, angle) + leg
    assert max(flat.bounding_box) == pytest.approx(expected, abs=1e-6)


def test_rolled_hem_is_a_bend_without_a_leg():
    plate = _plate()
    result = ext.hem(plate, [_edge(plate, x=100, z=T)], thickness=T, kind="rolled", angle=270.0, radius=2.0)
    assert result.isValid() and len(result.Solids()) == 1
    flat = _flat(result)
    assert len(flat.bends) == 1 and flat.bends[0].angle == pytest.approx(270.0, abs=1e-6)
    assert max(flat.bounding_box) == pytest.approx(100 - (2 + T) + sm.bend_allowance(2.0, T, K, 270), abs=1e-6)


def test_hem_rejects_impossible_requests():
    plate = _plate()
    index = _edge(plate, x=100, z=T)
    with pytest.raises(KernelError, match="太短"):
        ext.hem(plate, [index], thickness=T, kind="closed", length=1.0)
    with pytest.raises(KernelError, match="干涉"):
        ext.hem(plate, [index], thickness=T, kind="teardrop", angle=215.0, radius=2.0, length=12.0)
    with pytest.raises(KernelError, match="類型"):
        ext.hem(plate, [index], thickness=T, kind="bogus")
    with pytest.raises(KernelError, match="間隙"):
        ext.hem(plate, [index], thickness=T, kind="open", gap=0.0)


def test_partial_width_hem_keeps_the_plate_next_to_it():
    plate = _plate()
    result = ext.hem(plate, [_edge(plate, x=100, z=T)], thickness=T, kind="open", gap=2.0, length=9, start_offset=10,
                     end_offset=10, relief_type="none")
    assert result.isValid() and len(result.Solids()) == 1
    assert len(_flat(result).bends) == 1


# -- closed corner ----------------------------------------------------------------------------------


def _two_flanges():
    plate = _plate()
    first = ext.flange_chain(plate, [_edge(plate, x=100, z=T)], thickness=T, bend_radius=R, length=20)
    second = ext.flange_chain(first, [_edge(first, y=60, z=T)], thickness=T, bend_radius=R, length=20)
    return second


def _faces_for_corner(shape):
    cap = wall = None
    for f in list_faces(shape):
        if f.surface_type != "plane" or not f.normal or abs(abs(f.normal[0]) - 1.0) > 1e-6:
            continue
        if abs(f.center[0] - 96.5) < 1e-6 and f.normal[0] > 0:
            cap = f.index
        if abs(f.center[0] - 98.5) < 1e-6 and f.normal[0] < 0:
            wall = f.index
    assert cap is not None and wall is not None
    return cap, wall


def test_closed_corner_extends_the_flange_toward_the_neighbour():
    shape = _two_flanges()
    cap, wall = _faces_for_corner(shape)
    butt = ext.closed_corner(shape, cap, wall, thickness=T, gap=0.1, corner_type="butt")
    wide = ext.closed_corner(shape, cap, wall, thickness=T, gap=0.8, corner_type="butt")
    overlap = ext.closed_corner(shape, cap, wall, thickness=T, corner_type="overlap")
    for result in (butt, wide, overlap):
        assert result.isValid() and len(result.Solids()) == 1
        assert result.Volume() > shape.Volume()
    assert shape.Volume() < wide.Volume() < butt.Volume() < overlap.Volume()
    assert len(_flat(butt).bends) == 2


def test_closed_corner_rejects_a_gap_larger_than_the_opening_and_bad_faces():
    shape = _two_flanges()
    cap, wall = _faces_for_corner(shape)
    with pytest.raises(KernelError, match="間隙"):
        ext.closed_corner(shape, cap, wall, thickness=T, gap=5.0)
    with pytest.raises(KernelError, match="不同"):
        ext.closed_corner(shape, cap, cap, thickness=T)
    outer = next(f.index for f in list_faces(shape) if f.surface_type == "plane" and f.normal
                 and f.normal[0] > 0.99 and abs(f.center[0] - 100.0) < 1e-6)
    with pytest.raises(KernelError, match="前方"):
        ext.closed_corner(shape, outer, cap, thickness=T)


# -- flat pattern keeps working for bends of 180 degrees and more ------------------------------------


def test_bent_section_face_is_the_extruded_profile():
    face = sm.bent_section_face([(0, 0, 0), (30, 0, 0), (30, 20, 0)], (0, 0, 1), thickness=T, bend_radius=R)
    assert face.isValid()
    solid = sm.bent_profile([(0, 0, 0), (30, 0, 0), (30, 20, 0)], (0, 0, 1), thickness=T, bend_radius=R, width=10)
    assert solid.Volume() == pytest.approx(face.Area() * 10, rel=1e-9)
