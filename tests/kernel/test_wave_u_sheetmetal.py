"""Wave U sheet-metal geometry: bent profiles, edge flanges, sketched bends and the flat pattern.

Volumes and developed lengths are compared with the analytic values of the K-factor model
(BA = pi * (R + K*T) * angle / 180)."""

from __future__ import annotations

import math

import cadquery as cq
import pytest

from shincad.kernel import sheetmetal as sm
from shincad.kernel.errors import KernelError
from shincad.kernel.topology import list_edges

T, R, K = 1.5, 2.0, 0.4


def _plate(x=100.0, y=60.0, t=T) -> cq.Solid:
    return cq.Solid.makeBox(x, y, t)


def _edge(shape, **where) -> int:
    for e in list_edges(shape):
        c = dict(zip("xyz", e.center))
        if e.curve_type == "line" and all(abs(c[k] - v) < 1e-6 for k, v in where.items()):
            return e.index
    raise AssertionError(where)


def _bend_area(angle_deg: float, r_in: float = R, t: float = T) -> float:
    """Cross-section area of a bend: the annular sector."""
    a = math.radians(angle_deg)
    return a * t * (r_in + t / 2.0)


def _l_bracket(l1=30.0, l2=20.0, side=1, width=10.0):
    return sm.bent_profile([(0, 0, 0), (l1, 0, 0), (l1, l2, 0)], (0, 0, 1),
                           thickness=T, bend_radius=R, width=width, side=side)


# -- bent profile -----------------------------------------------------------------------------------


@pytest.mark.parametrize("side", [1, -1])
def test_l_bracket_volume_and_developed_length(side):
    l1, l2, width = 30.0, 20.0, 10.0
    solid = _l_bracket(l1, l2, side, width)
    assert solid.isValid() and len(solid.Solids()) == 1
    # left turn: with the sheet on the left the sketch face is the outer one (radius R+T), else the inner one
    r_a = R + T if side == 1 else R
    straight = l1 + l2 - 2 * r_a  # tangent length of a 90 degree bend = its radius
    assert solid.Volume() == pytest.approx(width * (T * straight + _bend_area(90)), rel=1e-6)
    flat = sm.flat_pattern(solid, T, K)
    expected = straight + sm.bend_allowance(R, T, K, 90)
    length, w = flat.bounding_box
    assert max(length, w) == pytest.approx(expected, abs=1e-6)
    assert min(length, w) == pytest.approx(width, abs=1e-6)
    assert [b.angle for b in flat.bends] == [pytest.approx(90.0)]
    assert flat.bends[0].inner_radius == pytest.approx(R)
    assert flat.bends[0].allowance == pytest.approx(sm.bend_allowance(R, T, K, 90))


def test_45_degree_bend_developed_length():
    a = math.radians(45)
    pts = [(0, 0, 0), (40, 0, 0), (40 + 25 * math.cos(a), 25 * math.sin(a), 0)]
    solid = sm.bent_profile(pts, (0, 0, 1), thickness=T, bend_radius=R, width=12, side=1)
    flat = sm.flat_pattern(solid, T, K)
    t_a = (R + T) * math.tan(a / 2)
    expected = 40 + 25 - 2 * t_a + sm.bend_allowance(R, T, K, 45)
    assert max(flat.bounding_box) == pytest.approx(expected, abs=1e-6)
    assert flat.bends[0].angle == pytest.approx(45.0, abs=1e-6)


def test_k_factor_changes_only_the_bend_allowance():
    solid = _l_bracket()
    lengths = {k: max(sm.flat_pattern(solid, T, k).bounding_box) for k in (0.0, 0.5, 1.0)}
    step = math.pi / 2 * 0.5 * T  # d(BA)/dK = pi * T * angle / 180
    assert lengths[0.5] - lengths[0.0] == pytest.approx(step, abs=1e-6)
    assert lengths[1.0] - lengths[0.5] == pytest.approx(step, abs=1e-6)


def test_u_channel_has_two_bends_and_z_shape_alternates_direction():
    u = sm.bent_profile([(0, 20, 0), (0, 0, 0), (40, 0, 0), (40, 20, 0)], (0, 0, 1),
                        thickness=T, bend_radius=R, width=15, side=1)
    flat = sm.flat_pattern(u, T, K)
    assert len(flat.bends) == 2 and {b.direction for b in flat.bends} == {"up"}
    z = sm.bent_profile([(0, 0, 0), (30, 0, 0), (30, 20, 0), (60, 20, 0)], (0, 0, 1),
                        thickness=T, bend_radius=R, width=15, side=1)
    assert {b.direction for b in sm.flat_pattern(z, T, K).bends} == {"up", "down"}


def test_bent_profile_rejects_segments_too_short_for_the_bends():
    with pytest.raises(KernelError, match="放不下"):
        sm.bent_profile([(0, 0, 0), (2, 0, 0), (2, 20, 0)], (0, 0, 1), thickness=T, bend_radius=R, width=10)


def test_bent_profile_mid_plane_and_reverse_move_the_width():
    pts = [(0, 0, 0), (30, 0, 0), (30, 20, 0)]
    base = _l_bracket().BoundingBox()
    mid = sm.bent_profile(pts, (0, 0, 1), thickness=T, bend_radius=R, width=10, symmetric=True).BoundingBox()
    back = sm.bent_profile(pts, (0, 0, 1), thickness=T, bend_radius=R, width=10, reverse=True).BoundingBox()
    assert (base.zmin, base.zmax) == (pytest.approx(0), pytest.approx(10))
    assert (mid.zmin, mid.zmax) == (pytest.approx(-5), pytest.approx(5))
    assert (back.zmin, back.zmax) == (pytest.approx(-10), pytest.approx(0))


# -- edge flange ------------------------------------------------------------------------------------


@pytest.mark.parametrize("position", sm.FLANGE_POSITIONS)
@pytest.mark.parametrize("length_from", sm.LENGTH_FROM)
@pytest.mark.parametrize("angle", [90.0, 45.0])
def test_edge_flange_developed_length_and_volume(position, length_from, angle):
    plate = _plate()
    length = 25.0
    result = sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, angle=angle,
                            length=length, length_from=length_from, position=position)
    assert result.isValid() and len(result.Solids()) == 1
    half = math.tan(math.radians(angle) / 2)
    straight = {"outer_virtual": length - (R + T) * half, "inner_virtual": length - R * half,
                "tangent": length}[length_from]
    trim = {"material_inside": (R + T) * half, "material_outside": R * half, "bend_outside": 0.0}[position]
    ba = sm.bend_allowance(R, T, K, angle)
    expected_volume = 60 * T * ((100 - trim) + straight) + 60 * _bend_area(angle)
    assert result.Volume() == pytest.approx(expected_volume, rel=1e-6)
    flat = sm.flat_pattern(result, T, K)
    assert max(flat.bounding_box) == pytest.approx(100 - trim + ba + straight, abs=1e-6)
    assert min(flat.bounding_box) == pytest.approx(60.0, abs=1e-6)
    assert flat.bends[0].angle == pytest.approx(angle, abs=1e-6) and flat.bends[0].direction == "up"


def test_edge_flange_material_inside_keeps_the_outer_face_flush():
    plate = _plate()
    result = sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, length=20)
    box = result.BoundingBox()
    assert box.xmax == pytest.approx(100.0, abs=1e-6)  # the flange's outer face stays in the plate's end plane
    assert box.zmax == pytest.approx(20.0, abs=1e-6)  # outer virtual sharp at z = 0, length measured from it


def test_edge_flange_bend_outside_does_not_shorten_the_plate():
    plate = _plate()
    result = sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, length=20,
                            position="bend_outside")
    assert result.BoundingBox().xmax == pytest.approx(100 + R + T, abs=1e-6)
    assert result.Volume() > plate.Volume()


def test_edge_flange_flip_bends_downwards_and_from_the_bottom_edge_too():
    plate = _plate()
    down = sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, length=20, flip=True)
    assert down.BoundingBox().zmin == pytest.approx(T - 20.0, abs=1e-6)
    from_bottom = sm.edge_flange(plate, _edge(plate, x=100, z=0), thickness=T, bend_radius=R, length=20)
    assert from_bottom.BoundingBox().zmin == pytest.approx(T - 20.0, abs=1e-6)
    assert down.Volume() == pytest.approx(from_bottom.Volume(), rel=1e-9)


def test_two_flanges_on_adjacent_edges_stay_one_valid_solid():
    plate = _plate()
    first = sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, length=20)
    second = sm.edge_flange(first, _edge(first, y=60, z=T), thickness=T, bend_radius=R, length=15, relief=T / 2)
    assert second.isValid() and len(second.Solids()) == 1
    assert len(sm.flat_pattern(second, T, K).bends) == 2


def test_edge_flange_rejects_wrong_edges_and_impossible_lengths():
    plate = _plate()
    with pytest.raises(KernelError, match="端面"):
        sm.edge_flange(plate, _edge(plate, x=100, y=0, z=T / 2), thickness=T, bend_radius=R, length=20)
    with pytest.raises(KernelError, match="太短"):
        sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, length=3.0)
    with pytest.raises(KernelError, match="角度"):
        sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, length=20, angle=180)
    small = _plate(x=3.0)
    with pytest.raises(KernelError, match="太短"):
        sm.edge_flange(small, _edge(small, x=3, z=T), thickness=T, bend_radius=R, length=20)


# -- sketched bend ----------------------------------------------------------------------------------


@pytest.mark.parametrize("position", sm.SKETCH_BEND_POSITIONS)
@pytest.mark.parametrize("fixed", ["left", "right"])
@pytest.mark.parametrize("angle", [90.0, 45.0])
def test_sketched_bend_keeps_the_developed_length(position, fixed, angle):
    plate = _plate()
    result = sm.sketched_bend(plate, (40, 0, T), (40, 60, T), (0, 0, 1), thickness=T, bend_radius=R,
                              k_factor=K, angle=angle, fixed_side=fixed, position=position)
    assert result.isValid() and len(result.Solids()) == 1
    flat = sm.flat_pattern(result, T, K)
    assert max(flat.bounding_box) == pytest.approx(100.0, abs=1e-5)
    assert min(flat.bounding_box) == pytest.approx(60.0, abs=1e-6)
    assert len(flat.bends) == 1 and flat.bends[0].angle == pytest.approx(angle, abs=1e-5)
    # the sector replaces BA of flat material by an annular sector: the volume stays close to the plate's
    assert result.Volume() == pytest.approx(plate.Volume(), rel=0.02)


def test_sketched_bend_swings_the_moving_side_up_or_down():
    plate = _plate()
    args = dict(thickness=T, bend_radius=R, k_factor=K, angle=90, fixed_side="left")
    up = sm.sketched_bend(plate, (40, 0, T), (40, 60, T), (0, 0, 1), **args)
    down = sm.sketched_bend(plate, (40, 0, T), (40, 60, T), (0, 0, 1), flip=True, **args)
    assert up.BoundingBox().zmax > 55 and up.BoundingBox().zmin == pytest.approx(0, abs=1e-6)
    assert down.BoundingBox().zmin < -55 and down.BoundingBox().zmax == pytest.approx(T, abs=1e-6)


def test_sketched_bend_rejects_a_line_off_the_sheet():
    plate = _plate()
    args = dict(thickness=T, bend_radius=R, k_factor=K, angle=90)
    with pytest.raises(KernelError):
        sm.sketched_bend(plate, (40, 0, 30), (40, 60, 30), (0, 0, 1), **args)
    with pytest.raises(KernelError):
        sm.sketched_bend(plate, (140, 0, T), (140, 60, T), (0, 0, 1), **args)


# -- flat pattern -----------------------------------------------------------------------------------


def test_flat_pattern_keeps_holes_and_reports_the_area():
    plate = cq.Workplane("XY").box(100, 60, T, centered=False).faces(">Z").workplane().center(20, 20).hole(8).val()
    flanged = sm.edge_flange(plate, _edge(plate, x=100, z=T), thickness=T, bend_radius=R, angle=60, length=25)
    flat = sm.flat_pattern(flanged, T, K)
    assert len(flat.outline) == 1 and len(flat.outline[0].innerWires()) == 1
    ba = sm.bend_allowance(R, T, K, 60)
    trim = (R + T) * math.tan(math.radians(30))
    straight = 25 - trim
    assert flat.area == pytest.approx(60 * (100 - trim + ba + straight) - math.pi * 16, rel=1e-6)
    assert flat.bends[0].note.endswith("60° R2")


def test_flat_pattern_display_solid_has_the_sheet_thickness():
    flat = sm.flat_pattern(_l_bracket(), T, K)
    box = flat.solid.BoundingBox()
    assert box.zmax - box.zmin == pytest.approx(T, abs=1e-6)
    assert flat.solid.Volume() == pytest.approx(flat.area * T, rel=1e-6)


def test_flat_pattern_input_checks():
    with pytest.raises(KernelError):
        sm.flat_pattern(_l_bracket(), 0.0, K)
    with pytest.raises(KernelError):
        sm.flat_pattern(_l_bracket(), T, 1.5)
    with pytest.raises(KernelError):
        sm.flat_pattern(None, T, K)
