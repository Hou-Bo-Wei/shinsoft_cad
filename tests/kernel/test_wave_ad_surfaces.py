"""Wave AD kernel: surface bodies (listing, references, solids + surfaces in one shape) and the surface operations."""

from __future__ import annotations

import math

import cadquery as cq
import pytest

from shincad.kernel import surfaces as sf
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.volume import measure_volume

V = cq.Vector


def _polyline(points, closed=False) -> cq.Wire:
    return cq.Wire.makePolygon([V(*p) for p in points], close=closed)


def _wall(x0=0.0, x1=10.0, y=0.0, height=10.0) -> cq.Shape:
    return sf.extrude_surface([_polyline([(x0, y, 0), (x1, y, 0)])], (0, 0, 1), height)[0]


def _cube_faces(size=10.0) -> list[cq.Face]:
    box = cq.Solid.makeBox(size, size, size)
    return [cq.Face.makeFromWires(f.outerWire()) for f in box.Faces()]  # copies that share no edges yet


def _sphere(radius=10.0) -> cq.Solid:
    return cq.Solid.makeSphere(radius, angleDegrees1=-90)


# ---------------------------------------------------------------------------
# creating surfaces: areas against the analytic value
# ---------------------------------------------------------------------------


def test_extrude_surface_area_open_closed_and_two_sided():
    chain = _polyline([(0, 0, 0), (10, 0, 0), (10, 5, 0)])
    (body,) = sf.extrude_surface([chain], (0, 0, 1), 7)
    assert body.Area() == pytest.approx(15 * 7, rel=1e-12)
    (both,) = sf.extrude_surface([chain], (0, 0, 1), 3, 4)
    box = both.BoundingBox()
    assert (box.zmin, box.zmax) == (pytest.approx(-4, abs=1e-5), pytest.approx(3, abs=1e-5))
    ring = cq.Wire.makeCircle(5, V(0, 0, 0), V(0, 0, 1))
    (tube,) = sf.extrude_surface([ring], (0, 0, 1), 10)
    assert tube.Area() == pytest.approx(2 * math.pi * 5 * 10, rel=1e-9)
    with pytest.raises(KernelError):
        sf.extrude_surface([chain], (0, 0, 1), 0)


def test_revolve_surface_area_full_partial_and_two_way():
    wire = _polyline([(3, 0, 0), (3, 0, 10)])  # a vertical line, 3 mm from the Z axis
    (full,) = sf.revolve_surface([wire], (0, 0, 0), (0, 0, 1), 360)
    assert full.Area() == pytest.approx(2 * math.pi * 3 * 10, rel=1e-9)
    (quarter,) = sf.revolve_surface([wire], (0, 0, 0), (0, 0, 1), 90)
    assert quarter.Area() == pytest.approx(math.pi / 2 * 3 * 10, rel=1e-9)
    (both,) = sf.revolve_surface([wire], (0, 0, 0), (0, 0, 1), 45, 45)
    assert both.Area() == pytest.approx(math.pi / 2 * 3 * 10, rel=1e-9)
    with pytest.raises(KernelError):
        sf.revolve_surface([wire], (0, 0, 0), (0, 0, 1), 400)


def test_loft_sweep_and_planar_surface_areas():
    low = cq.Wire.makeCircle(5, V(0, 0, 0), V(0, 0, 1))
    high = cq.Wire.makeCircle(3, V(0, 0, 10), V(0, 0, 1))
    (loft,) = sf.loft_surface([low, high])
    assert loft.Area() == pytest.approx(math.pi * (5 + 3) * math.hypot(2, 10), rel=1e-9)
    with pytest.raises(KernelError):
        sf.loft_surface([low])
    with pytest.raises(KernelError):  # a closed and an open curve cannot be lofted together
        sf.loft_surface([low, _polyline([(0, 0, 10), (4, 0, 10)])])
    profile = _polyline([(0, 0, 0), (6, 0, 0)])
    path = _polyline([(0, 0, 0), (0, 0, 12)])
    (swept,) = sf.sweep_surface([profile], path)
    assert swept.Area() == pytest.approx(72.0, rel=1e-9)


def test_offset_fill_and_extend_surface():
    wall = _wall()
    (moved,) = sf.offset_surface([wall], 3.0)
    assert moved.Area() == pytest.approx(100.0, rel=1e-9)
    assert abs(moved.Center().y) == pytest.approx(3.0, abs=1e-9)
    (copy,) = sf.offset_surface([wall], 0.0)
    assert copy.Area() == pytest.approx(100.0) and not copy.wrapped.IsSame(wall.wrapped)
    # the saddle patch between four lines is bigger than the flat square
    pts = [V(0, 0, 0), V(10, 0, 3), V(10, 10, 0), V(0, 10, 3)]
    patch = sf.fill_surface([cq.Edge.makeLine(pts[i], pts[(i + 1) % 4]) for i in range(4)])
    assert patch.Area() > 100.0 and patch.isValid()
    with pytest.raises(KernelError):
        sf.fill_surface([cq.Edge.makeLine(V(0, 0, 0), V(5, 0, 0))])
    top = next(e for e in wall.Edges() if abs(e.Center().z - 10) < 1e-9)
    longer = sf.extend_surface(wall, [top], 4.0)
    assert longer.Area() == pytest.approx(140.0, rel=1e-9)
    natural = sf.extend_surface(wall, [top], 4.0, linear=False)
    assert natural.Area() == pytest.approx(140.0, rel=1e-9)
    with pytest.raises(KernelError):
        sf.extend_surface(wall, [top], -1.0)


# ---------------------------------------------------------------------------
# bodies of a part shape
# ---------------------------------------------------------------------------


def test_listing_references_and_owners_in_a_mixed_shape():
    box = cq.Solid.makeBox(5, 5, 5)
    wall_a = _wall(0, 10, 20)
    wall_b = _wall(0, 4, 40, 3)
    shape = sf.join_bodies(box, [wall_a, wall_b])
    assert sf.has_surface_bodies(shape) and not sf.has_surface_bodies(box)
    infos = sf.list_surface_bodies(shape)
    assert [round(i.area) for i in infos] == [100, 12]
    assert all(i.kind == "surface" and not i.closed for i in infos)
    assert len(shape.Solids()) == 1
    ref = sf.surface_reference(shape, 1)
    assert ref["kind"] == "surface" and ref["area"] == pytest.approx(12.0)
    assert sf.resolve_surface_reference(shape, ref) == 1
    # a stale reference lands on the closest body instead of failing while there are bodies
    assert sf.resolve_surface_reference(shape, {**ref, "center": [0.1, 20.0, 5.0], "area": 99.0}) == 0
    with pytest.raises(StaleReferenceError):
        sf.resolve_surface_reference(shape, {"kind": "body"})
    with pytest.raises(StaleReferenceError):
        sf.resolve_surface_reference(box, ref)
    owners = sf.surface_face_owners(shape)
    assert owners[: len(box.Faces())] == [-1] * 6 and owners[6:] == [0, 1]
    solids, surfaces = sf.split_surface_bodies(shape)
    assert len(solids.Solids()) == 1 and len(surfaces) == 2
    assert sf.join_bodies(solids, []) is solids
    assert sf.split_surface_bodies(None) == (None, [])


def test_surface_only_shape_and_connectivity_grouping():
    a, b = _wall(), _wall(0, 10, 5)
    shape = sf.join_bodies(None, [a, b])
    assert len(sf.list_surface_bodies(shape)) == 2
    # two faces that share an edge are one body, faces that do not touch are two
    box = cq.Solid.makeBox(1, 1, 1)
    groups = sf.group_faces(box.Faces()[:3])
    assert len(groups) == 1
    far = cq.Face.makeFromWires(cq.Wire.makePolygon([V(50, 0, 0), V(51, 0, 0), V(51, 1, 0)], close=True))
    assert len(sf.group_faces([*box.Faces(), far])) == 2
    assert sorted(len(g) for g in sf.group_faces([*box.Faces(), far])) == [1, 6]
    only = sf.join_bodies(None, [a])
    assert only is a  # a single surface is the shape itself


# ---------------------------------------------------------------------------
# knit
# ---------------------------------------------------------------------------


def test_knit_six_planar_faces_into_a_closed_solid():
    solids, shells = sf.knit(_cube_faces(), 1e-4, True)
    assert len(solids) == 1 and not shells
    assert solids[0].isValid()
    assert measure_volume(solids[0]).value == pytest.approx(1000.0, rel=1e-9)


def test_knit_without_try_solid_and_with_a_gap():
    solids, shells = sf.knit(_cube_faces(), 1e-4, False)
    assert not solids and len(shells) == 1 and len(shells[0].Faces()) == 6
    open_box = _cube_faces()[:5]
    solids, shells = sf.knit(open_box, 1e-4, True)
    assert not solids and len(shells) == 1  # five faces: still an open surface
    # sewing needs the faces to meet within the tolerance
    moved = _cube_faces()
    moved[0] = moved[0].translate(V(0, 0, 0.5))
    solids, shells = sf.knit(moved, 1e-4, True)
    assert not solids
    with pytest.raises(KernelError):
        sf.knit([], 1e-4, True)


# ---------------------------------------------------------------------------
# thicken
# ---------------------------------------------------------------------------


def test_thicken_volumes_for_flat_curved_and_closed_surfaces():
    plate = cq.Face.makeFromWires(_polyline([(0, 0, 0), (20, 0, 0), (20, 10, 0), (0, 10, 0)], closed=True))
    for side in ("side1", "side2"):
        (solid,) = sf.thicken([plate], 3.0, side)
        assert measure_volume(solid).value == pytest.approx(600.0, rel=1e-9)
        assert solid.isValid()
    sides = [sf.thicken([plate], 3.0, s)[0].Center().z for s in ("side1", "side2")]
    assert sides[0] * sides[1] < 0
    (both,) = sf.thicken([plate], 3.0, "both")
    box = both.BoundingBox()
    assert (box.zmin, box.zmax) == (pytest.approx(-1.5, abs=1e-5), pytest.approx(1.5, abs=1e-5))
    tube = sf.extrude_surface([cq.Wire.makeCircle(10, V(0, 0, 0), V(0, 0, 1))], (0, 0, 1), 20)[0]
    (wall,) = sf.thicken([tube], 1.0, "both")
    assert measure_volume(wall).value == pytest.approx(math.pi * (10.5**2 - 9.5**2) * 20, rel=1e-4)
    ball = sf._make_shell(_sphere().Faces())
    (outer,) = sf.thicken([ball], 1.0, "side1")
    (inner,) = sf.thicken([ball], 1.0, "side2")
    shell_volumes = sorted([measure_volume(outer).value, measure_volume(inner).value])
    assert shell_volumes[0] == pytest.approx(4 / 3 * math.pi * (10**3 - 9**3), rel=1e-4)
    assert shell_volumes[1] == pytest.approx(4 / 3 * math.pi * (11**3 - 10**3), rel=1e-4)
    with pytest.raises(KernelError):
        sf.thicken([plate], 0.0)
    with pytest.raises(KernelError):
        sf.thicken([plate], 1.0, "sideways")


# ---------------------------------------------------------------------------
# trim
# ---------------------------------------------------------------------------


def test_plane_tool_trim_keeps_the_chosen_side():
    wall = _wall()
    tool = sf.plane_tool((4, 0, 0), (1, 0, 0), [wall])
    (right,) = sf.trim_standard([wall], tool, "positive")
    assert right.Area() == pytest.approx(60.0, rel=1e-9)
    assert right.BoundingBox().xmin == pytest.approx(4.0, abs=1e-5)
    (left,) = sf.trim_standard([wall], tool, "negative")
    assert left.Area() == pytest.approx(40.0, rel=1e-9)
    assert left.BoundingBox().xmax == pytest.approx(4.0, abs=1e-5)
    flipped = sf.plane_tool((4, 0, 0), (-1, 0, 0), [wall])
    (also_left,) = sf.trim_standard([wall], flipped, "positive")
    assert also_left.Area() == pytest.approx(40.0, rel=1e-9)
    with pytest.raises(KernelError):
        sf.trim_standard([wall], sf.plane_tool((-5, 0, 0), (1, 0, 0), [wall]), "negative")  # nothing on that side
    with pytest.raises(KernelError):
        sf.trim_standard([wall], tool, "up")


def test_trim_by_picked_pieces_and_multi_face_bodies():
    # an L: two walls knitted into one body; the plane at x = 4 only cuts the first one
    first = sf.extrude_surface([_polyline([(0, 0, 0), (10, 0, 0), (10, 10, 0)])], (0, 0, 1), 10)[0]
    assert len(first.Faces()) == 2
    tool = sf.plane_tool((4, 0, 0), (1, 0, 0), [first])
    kept = sf.trim_standard([first], tool, "positive")
    assert sum(k.Area() for k in kept) == pytest.approx(60 + 100, rel=1e-9)
    assert len(kept) == 1 and len(kept[0].Faces()) == 2  # still one connected body
    only_small = sf.trim_standard([first], tool, "positive", [(2.0, 0.0, 5.0)], "keep")
    assert sum(k.Area() for k in only_small) == pytest.approx(40.0, rel=1e-9)  # the picked piece is on the negative side
    drop = sf.trim_standard([first], tool, "positive", [(2.0, 0.0, 5.0)], "remove")
    assert sum(k.Area() for k in drop) == pytest.approx(60 + 100, rel=1e-9)


def test_surface_and_sketch_tools_and_mutual_trim():
    wall = _wall()
    cross = sf.extrude_surface([_polyline([(5, -5, 0), (5, 5, 0)])], (0, 0, 1), 10)[0]
    tool = sf.faces_tool(cross.Faces())
    pieces = sf.trim_standard([wall], tool, "positive")
    assert sum(p.Area() for p in pieces) == pytest.approx(50.0, rel=1e-9)
    mutual = sf.trim_mutual([wall, cross], "positive")
    assert sorted(round(m.Area()) for m in mutual) == [50, 50]
    with pytest.raises(KernelError):
        sf.trim_mutual([wall], "positive")
    # a closed sketch: outside is the positive side, whatever the loop's direction
    for normal in ((0, 0, 1), (0, 0, -1)):
        ring = cq.Wire.makeCircle(5, V(0, 0, 0), V(*normal))
        sk = sf.sketch_tool([ring], (0, 0, 1), [wall])
        assert sk.side.sign((0, 0, 0)) == -1 and sk.side.sign((30, 0, 0)) == 1
    big = _wall(-20, 20, 0, 4)
    inside = sf.trim_standard([big], sf.sketch_tool([cq.Wire.makeCircle(5, V(0, 0, 0), V(0, 0, 1))], (0, 0, 1), [big]), "negative")
    assert sum(p.Area() for p in inside) == pytest.approx(10 * 4, rel=1e-6)  # the 10 mm chord of the circle


# ---------------------------------------------------------------------------
# cut a solid with a surface
# ---------------------------------------------------------------------------


def test_cut_with_surface_removes_one_side_and_demands_a_full_cut():
    block = cq.Solid.makeBox(10, 10, 10)
    tool = sf.plane_tool((3, 0, 0), (1, 0, 0), [block])
    (kept,) = sf.cut_with_surface([block], tool, "positive")
    assert measure_volume(kept).value == pytest.approx(300.0, rel=1e-9)
    (other,) = sf.cut_with_surface([block], tool, "negative")
    assert measure_volume(other).value == pytest.approx(700.0, rel=1e-9)
    patch = cq.Face.makeFromWires(_polyline([(5, 2, 2), (5, 6, 2), (5, 6, 6), (5, 2, 6)], closed=True))
    with pytest.raises(KernelError):
        sf.cut_with_surface([block], sf.faces_tool([patch]), "positive")
    far = sf.plane_tool((30, 0, 0), (1, 0, 0), [block])
    with pytest.raises(KernelError):
        sf.cut_with_surface([block], far, "positive")
    with pytest.raises(KernelError):
        sf.cut_with_surface([block], tool, "middle")


def test_cut_with_a_curved_surface():
    block = cq.Solid.makeBox(10, 10, 10)
    cylinder = sf.extrude_surface([cq.Wire.makeCircle(4, V(5, 5, -5), V(0, 0, 1))], (0, 0, 1), 20)[0]
    tool = sf.faces_tool(cylinder.Faces())
    sign_in = tool.side.sign((5, 5, 5))
    assert sign_in in (-1, 1) and tool.side.sign((0, 0, 5)) == -sign_in
    (core,) = sf.cut_with_surface([block], tool, "positive" if sign_in < 0 else "negative")
    assert measure_volume(core).value == pytest.approx(math.pi * 16 * 10, rel=1e-6)


# ---------------------------------------------------------------------------
# delete faces
# ---------------------------------------------------------------------------


def test_delete_faces_turns_a_solid_into_a_surface_and_trims_surfaces():
    box = cq.Solid.makeBox(10, 10, 10)
    shape = sf.join_bodies(box, [_wall(0, 4, 40, 3)])
    top = next(i for i, f in enumerate(shape.Faces()) if abs(f.Center().z - 10) < 1e-9 and len(f.Edges()) == 4 and f.Area() == pytest.approx(100.0))
    result = sf.delete_faces_to_surface(shape, [top])
    assert not result.Solids()
    infos = sf.list_surface_bodies(result)
    assert sorted(round(i.area) for i in infos) == [12, 500]
    wall_face = next(i for i, f in enumerate(shape.Faces()) if f.Area() == pytest.approx(12.0))
    with pytest.raises(KernelError):
        sf.delete_faces_to_surface(sf.join_bodies(None, [_wall()]), [0])  # nothing would be left
    with pytest.raises(KernelError):
        sf.delete_faces_to_surface(shape, [99])
    with pytest.raises(KernelError):
        sf.delete_faces_to_surface(shape, [])
    kept = sf.delete_faces_to_surface(shape, [wall_face])
    assert len(kept.Solids()) == 1 and not sf.has_surface_bodies(kept)
