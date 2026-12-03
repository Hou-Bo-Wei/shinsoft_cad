"""Wave AR mold tools: shut-off for edge loops on curved faces (fill surface), a single picked edge completes its loop."""

from __future__ import annotations

import math

import cadquery as cq
import pytest

from shincad.kernel import mold
from shincad.kernel.errors import KernelError

PULL = (0.0, 0.0, 1.0)


def _tube_with_side_hole():
    """A cylinder R=20 around Z (height 40) with a radial pocket of radius 5 on its +Y side at z=20 (away from the seam)."""
    body = cq.Workplane("XY").circle(20).extrude(40).val()
    hole = cq.Workplane("XZ").center(0, 20).circle(5).extrude(-30).val()
    return body.cut(hole)


def _rim_edges(shape):
    return [i for i, e in enumerate(shape.Edges()) if e.geomType() not in ("LINE",) and e.Center().y > 15 and abs(e.Center().z - 20) < 6]


def test_shut_off_fills_a_hole_in_a_curved_face_with_a_surface_that_continues_it():
    shape = _tube_with_side_hole()
    rim = _rim_edges(shape)
    assert rim
    faces = mold.shut_off_surfaces(shape, PULL, edges=rim[:1], mode="filled")
    assert len(faces) == 1
    # the patch follows the cylinder: its area is the cylindrical cap, a little more than the flat disc of radius 5
    assert math.pi * 25.0 < faces[0].Area() < math.pi * 25.0 * 1.08
    box = faces[0].BoundingBox()
    assert box.ymax == pytest.approx(20.0, abs=2e-2) and box.ymin > 18.0  # bulges out to the cylinder surface
    assert faces[0].isValid()


def test_a_single_edge_completes_the_whole_loop_and_auto_picks_the_kind():
    shape = _tube_with_side_hole()
    rim = _rim_edges(shape)
    one = mold.shut_off_surfaces(shape, PULL, edges=rim[:1], mode="filled")
    many = mold.shut_off_surfaces(shape, PULL, edges=rim, mode="filled")
    assert one[0].Area() == pytest.approx(many[0].Area(), rel=1e-6)
    # auto: the loop is not flat, so it falls back to the fill surface instead of failing like planar
    auto = mold.shut_off_surfaces(shape, PULL, edges=rim[:1], mode="auto")
    assert auto[0].Area() == pytest.approx(one[0].Area(), rel=1e-6)
    with pytest.raises(KernelError, match="同一個平面"):
        mold.shut_off_surfaces(shape, PULL, edges=rim[:1], mode="planar")


def test_a_flat_loop_in_auto_mode_stays_a_flat_disc():
    plate = cq.Workplane("XY").box(40, 40, 5).faces(">Z").workplane().hole(10).val()
    rim = [i for i, e in enumerate(plate.Edges()) if e.geomType() == "CIRCLE" and abs(e.Center().z - 2.5) < 1e-6]
    assert len(rim) == 1  # the circle edges are the rim at the top (z = 2.5 is the mid-plane of the centred box)
    faces = mold.shut_off_surfaces(plate, PULL, edges=rim[:1], mode="auto")
    assert faces[0].Area() == pytest.approx(math.pi * 25.0, rel=1e-6)
