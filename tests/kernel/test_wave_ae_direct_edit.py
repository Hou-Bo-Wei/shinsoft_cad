"""Wave AE: 刪除並填補 (fill_faces) and 取代面 (replace_faces) on bodies."""

from __future__ import annotations

import cadquery as cq
import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.gp import gp_Vec

from shincad.kernel import direct_edit
from shincad.kernel.errors import KernelError
from shincad.kernel.topology import list_faces
from shincad.kernel.volume import measure_volume

A, B, H = 40.0, 30.0, 10.0


def _box():
    return cq.Workplane("XY").box(A, B, H, centered=False).val()


def _faces(shape, pick):
    return [f.index for f in list_faces(shape) if pick(f)]


def _vol(shape):
    return measure_volume(shape).value


def _top(f):
    return f.normal is not None and f.normal[2] > 0.9


def test_fill_closes_a_through_hole_flush():
    plate = cq.Workplane("XY").box(A, B, H, centered=False).faces(">Z").workplane(origin=(0, 0, H)).moveTo(20, 15).hole(8).val()
    wall = _faces(plate, lambda f: f.surface_type == "cylinder")
    result = direct_edit.fill_faces(plate, wall)
    assert result.isValid() and len(result.Solids()) == 1
    assert _vol(result) == pytest.approx(A * B * H, rel=1e-5)
    assert not _faces(result, lambda f: f.surface_type == "cylinder")


def test_fill_differs_from_patch_on_a_fillet():
    block = cq.Workplane("XY").box(A, B, H, centered=False).edges("|Z and >X and >Y").fillet(5).val()
    fillet = _faces(block, lambda f: f.surface_type == "cylinder")
    patched = direct_edit.delete_faces(block, fillet)
    filled = direct_edit.fill_faces(block, fillet)
    assert _vol(patched) == pytest.approx(A * B * H, rel=1e-6)  # back to the sharp corner
    assert filled.isValid() and len(filled.Solids()) == 1
    assert _vol(filled) == pytest.approx(_vol(block), rel=2e-3)  # the patch follows the boundary arcs: a smooth corner again
    assert _vol(filled) < _vol(patched)
    assert not _faces(filled, lambda f: f.surface_type == "cylinder")  # but it is a fitted surface, not the old cylinder


def test_fill_rejects_missing_faces():
    with pytest.raises(KernelError):
        direct_edit.fill_faces(_box(), [])


@pytest.mark.parametrize("z", [14.0, 6.0])
def test_replace_top_with_a_parallel_plane(z):
    box = _box()
    plane = cq.Face.makePlane(500, 500, cq.Vector(0, 0, z), cq.Vector(0, 0, 1))
    result = direct_edit.replace_faces(box, _faces(box, _top), plane)
    assert result.isValid() and len(result.Solids()) == 1
    assert _vol(result) == pytest.approx(A * B * z, rel=1e-6)
    assert result.BoundingBox().zmax == pytest.approx(z)


def test_replace_with_a_slanted_plane_and_a_curved_face():
    box = _box()
    slanted = cq.Face.makePlane(500, 500, cq.Vector(0, 0, 10), cq.Vector(0.2, 0, 1))
    result = direct_edit.replace_faces(box, _faces(box, _top), slanted)
    assert _vol(result) == pytest.approx(A * B * 6.0, rel=1e-6)  # z = 10 - 0.2 x: mean height 6
    arc = cq.Edge.makeThreePointArc(cq.Vector(-5, 50, 8.3), cq.Vector(20, 50, 15), cq.Vector(45, 50, 8.3))
    patch = cq.Face(BRepPrimAPI_MakePrism(arc.wrapped, gp_Vec(0, -60, 0)).Shape())
    domed = direct_edit.replace_faces(box, _faces(box, _top), patch)
    assert domed.isValid() and any(f.geomType() == "CYLINDER" for f in domed.Faces())
    assert domed.BoundingBox().zmax == pytest.approx(15.0, abs=1e-3)
    assert A * B * 12.5 < _vol(domed) < A * B * 15.0


def test_replace_that_changes_nothing_is_an_error():
    box = _box()
    plane = cq.Face.makePlane(500, 500, cq.Vector(0, 0, H), cq.Vector(0, 0, 1))
    with pytest.raises(KernelError):
        direct_edit.replace_faces(box, _faces(box, _top), plane)


def test_replace_touches_only_the_owning_body():
    first = _box()
    second = cq.Workplane("XY").box(10, 10, 10, centered=False).translate((100, 0, 0)).val()
    two = cq.Compound.makeCompound([first, second])
    plane = cq.Face.makePlane(900, 900, cq.Vector(0, 0, 4), cq.Vector(0, 0, 1))
    result = direct_edit.replace_faces(two, _faces(two, lambda f: _top(f) and f.center[0] < 50), plane)
    volumes = sorted(_vol(s) for s in result.Solids())
    assert volumes == [pytest.approx(1000.0), pytest.approx(A * B * 4)]
