"""Wave AJ mold tools: shrink, draft classification, parting line, shut-off and parting surfaces, tooling split."""

from __future__ import annotations

import math

import cadquery as cq
import numpy as np
import pytest

from shincad.kernel import mold
from shincad.kernel.errors import KernelError
from shincad.kernel.topology import get_edge, list_faces

PULL = (0.0, 0.0, 1.0)
H = 30.0


def _cup() -> cq.Shape:
    """A drafted cup, open at the top: outer radius 20 -> 25, inner 17 -> 22, floor 3 mm."""
    outer = cq.Workplane("XY").circle(20).workplane(offset=H).circle(25).loft().val()
    inner = cq.Workplane("XY").workplane(offset=3).circle(17).workplane(offset=H - 3).circle(22).loft().val()
    return outer.cut(inner)


def test_shrink_scales_the_volume_by_the_cube_of_the_factor():
    cup = _cup()
    bigger = mold.scale_shape(cup, 1.005, (0, 0, 0))
    assert bigger.isValid() and bigger.Volume() == pytest.approx(cup.Volume() * 1.005 ** 3, rel=1e-9)
    assert len(bigger.Faces()) == len(cup.Faces())
    c = cup.Center()
    about_centre = mold.scale_shape(cup, 1.02, (c.x, c.y, c.z))
    assert about_centre.Center().z == pytest.approx(c.z, abs=1e-6)
    with pytest.raises(KernelError):
        mold.scale_shape(cup, 0.0)


def test_cup_faces_are_classified_by_draft():
    cup = _cup()
    drafts = mold.classify_faces(cup, PULL)
    infos = list_faces(cup)
    for info, kind in zip(infos, drafts.classes):
        if info.surface_type == "plane" and info.normal[2] < -0.99:
            assert kind == "negative"  # outer floor
        if info.surface_type == "plane" and info.normal[2] > 0.99:
            assert kind == "positive"  # inner floor and the rim
    assert drafts.faces("negative").__len__() == 2  # outer floor and outer wall
    assert drafts.faces("positive").__len__() == 3  # inner floor, inner wall and the rim
    assert not drafts.faces("straddle") and not drafts.faces("neutral")
    # the outer wall leans outward going up: its draft is about -10.5 degrees against +Z... (negative side)
    wall = next(i for i, f in enumerate(infos) if f.surface_type == "cone" and drafts.classes[i] == "negative")
    assert drafts.angles[wall] == pytest.approx(-math.degrees(math.atan(5.0 / H)) , abs=1.0)


def test_parting_line_of_the_cup_is_its_outer_rim():
    cup = _cup()
    found = mold.parting_edges(cup, PULL)
    assert len(found) == 1
    edge = get_edge(cup, found[0])
    assert edge.geomType() == "CIRCLE"
    assert edge.radius() == pytest.approx(25.0) and edge.Center().z == pytest.approx(H)
    # pulling the other way swaps the roles but finds the same single loop
    assert mold.parting_edges(cup, (0, 0, -1)) == found


def test_faces_without_draft_need_the_neutral_option():
    box = cq.Workplane("XY").box(20, 20, 10, centered=False).val()
    assert mold.parting_edges(box, PULL) == []
    assert mold.classify_faces(box, PULL).faces("neutral")
    bottom = mold.parting_edges(box, PULL, neutral="negative")
    assert len(bottom) == 4 and all(get_edge(box, i).Center().z == pytest.approx(10.0) for i in bottom)
    with pytest.raises(KernelError):
        mold.parting_edges(box, PULL, neutral="sideways")


def test_parting_surface_is_a_flat_ring_around_the_rim():
    cup = _cup()
    edges = mold.parting_edges(cup, PULL)
    faces = mold.parting_surface(cup, edges, PULL, 40.0)
    assert len(faces) == 1
    assert faces[0].Area() == pytest.approx(math.pi * (65.0 ** 2 - 25.0 ** 2), rel=1e-9)
    assert faces[0].Center().z == pytest.approx(H)
    with pytest.raises(KernelError):
        mold.parting_surface(cup, edges, PULL, -1.0)


def test_parting_surface_of_a_polyline_loop_is_a_planar_ring():
    block = cq.Workplane("XY").box(20, 20, 10, centered=False).val()
    edges = mold.parting_edges(block, PULL, neutral="negative")
    ring = mold.parting_surface(block, edges, PULL, 5.0)
    assert len(ring) == 1 and ring[0].Area() == pytest.approx((30 * 30) - (20 * 20), rel=1e-6)


def _plate_with_hole() -> cq.Shape:
    return cq.Workplane("XY").box(40, 40, 5).faces(">Z").workplane().hole(10).val()


def test_shut_off_closes_a_through_hole_with_a_planar_face():
    plate = _plate_with_hole()
    faces = mold.shut_off_surfaces(plate, PULL)
    assert len(faces) == 1
    assert faces[0].Area() == pytest.approx(math.pi * 25.0, rel=1e-6)
    assert faces[0].Center().z == pytest.approx(2.5)
    filled = mold.shut_off_surfaces(plate, PULL, mode="filled")
    assert sum(f.Area() for f in filled) == pytest.approx(math.pi * 25.0, rel=1e-2)


def test_shut_off_ignores_blind_holes_and_takes_picked_edges():
    blind = cq.Workplane("XY").box(40, 40, 10).faces(">Z").workplane().hole(10, 4).val()
    with pytest.raises(KernelError, match="貫穿孔"):
        mold.shut_off_surfaces(blind, PULL)
    rim = [i for i, e in enumerate(blind.Edges()) if e.geomType() == "CIRCLE" and abs(e.Center().z - 5.0) < 1e-6]
    assert len(rim) == 1
    faces = mold.shut_off_surfaces(blind, PULL, edges=rim)
    assert faces[0].Area() == pytest.approx(math.pi * 25.0, rel=1e-6)


def test_tooling_split_core_and_cavity_fill_the_block_minus_the_part():
    cup = _cup()
    edges = mold.parting_edges(cup, PULL)
    block, _levels = mold.oriented_box(cup, np.array(PULL), 10.0)
    ring = mold.parting_surface(cup, edges, PULL, 80.0)
    result = mold.tooling_split(cup, ring, PULL, block=block)
    assert result.core.isValid() and result.cavity.isValid()
    assert result.core.Volume() + result.cavity.Volume() == pytest.approx(block.Volume() - cup.Volume(), rel=1e-9)
    # the core is the half on the pull side: it fills the inside of the cup and everything above the rim
    assert result.core.Center().z > result.cavity.Center().z
    assert result.core.isInside(cq.Vector(0, 0, 15.0)) and not result.cavity.isInside(cq.Vector(0, 0, 15.0))
    assert result.cavity.isInside(cq.Vector(32, 0, 10.0)) and not result.core.isInside(cq.Vector(32, 0, 10.0))


def test_tooling_split_default_block_and_separation():
    cup = _cup()
    edges = mold.parting_edges(cup, PULL)
    ring = mold.parting_surface(cup, edges, PULL, 80.0)
    closed = mold.tooling_split(cup, ring, PULL, margin=8.0)
    opened = mold.tooling_split(cup, ring, PULL, margin=8.0, separation=12.0)
    assert opened.core.Volume() == pytest.approx(closed.core.Volume(), rel=1e-9)
    assert opened.core.BoundingBox().zmin == pytest.approx(closed.core.BoundingBox().zmin + 12.0, abs=1e-6)
    assert opened.cavity.BoundingBox().zmax == pytest.approx(closed.cavity.BoundingBox().zmax - 12.0, abs=1e-6)
    block_box = closed.block.BoundingBox()
    part_box = cup.BoundingBox()
    assert block_box.xmax - part_box.xmax == pytest.approx(8.0, abs=1e-6)


def test_tooling_split_needs_a_surface_that_reaches_the_block_sides():
    cup = _cup()
    edges = mold.parting_edges(cup, PULL)
    short = mold.parting_surface(cup, edges, PULL, 3.0)  # does not reach the block's sides
    with pytest.raises(KernelError, match="切成兩半"):
        mold.tooling_split(cup, short, PULL, margin=10.0)
