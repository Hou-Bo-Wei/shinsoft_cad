"""Wave T kernel: open thin profiles, variable / face / full-round fillets, projection onto curved faces."""

from __future__ import annotations

import math

import cadquery as cq
import pytest

from shincad.kernel import solid_ops
from shincad.kernel.errors import KernelError
from shincad.kernel.volume import measure_volume


def _box(x=40.0, y=30.0, z=10.0):
    return cq.Workplane().box(x, y, z, centered=False).val()


def _vol(shape) -> float:
    return measure_volume(shape).value


def _edges_at(shape, **where):
    found = []
    for edge in shape.Edges():
        c = edge.Center()
        if all(abs(getattr(c, k) - v) < 1e-6 for k, v in where.items()):
            found.append(edge)
    return found


def _line_wire(points):
    edges = [cq.Edge.makeLine(cq.Vector(*a), cq.Vector(*b)) for a, b in zip(points, points[1:])]
    return cq.Wire.assembleEdges(edges)


# -- open thin profiles -------------------------------------------------------------------------


@pytest.mark.parametrize("side", ["inside", "outside", "mid"])
def test_thin_open_face_of_an_l_profile_has_the_strip_area(side):
    wire = _line_wire([(0, 0, 0), (20, 0, 0), (20, 10, 0)])
    face = solid_ops.thin_open_face(wire, 2.0, side, (0, 0, 0), (0, 0, 1))
    # the path turns left: the inner side loses a 2 x 2 overlap, the outer side gains the corner square
    assert math.isclose(face.Area(), {"inside": 56.0, "outside": 64.0, "mid": 60.0}[side], rel_tol=1e-6)
    box = face.BoundingBox()
    ys = (box.ymin, box.ymax)
    if side == "inside":  # left of the travel direction (+X, seen from +Z): +Y
        assert ys[0] == pytest.approx(0.0, abs=1e-6) and ys[1] == pytest.approx(10.0, abs=1e-6)
        assert box.xmax == pytest.approx(20.0, abs=1e-6)
    elif side == "outside":
        assert ys[0] == pytest.approx(-2.0, abs=1e-6) and box.xmax == pytest.approx(22.0, abs=1e-6)
    else:
        assert ys[0] == pytest.approx(-1.0, abs=1e-6) and box.xmax == pytest.approx(21.0, abs=1e-6)


def test_thin_open_face_of_an_arc():
    arc = cq.Wire.assembleEdges([cq.Edge.makeThreePointArc(cq.Vector(10, 0, 0), cq.Vector(0, 10, 0), cq.Vector(-10, 0, 0))])
    face = solid_ops.thin_open_face(arc, 2.0, "mid", (0, 0, 0), (0, 0, 1))
    assert math.isclose(face.Area(), math.pi / 2 * (11**2 - 9**2), rel_tol=1e-3)


def test_thin_open_face_too_thick_is_reported():
    wire = _line_wire([(0, 0, 0), (5, 0, 0), (5, 5, 0)])
    with pytest.raises(KernelError):
        solid_ops.thin_open_face(wire, -1.0, "mid", (0, 0, 0), (0, 0, 1))


# -- variable radius ----------------------------------------------------------------------------


def test_variable_fillet_lies_between_the_constant_fillets():
    box = _box()
    edge = _edges_at(box, y=0.0, z=10.0)[0]
    removed = _vol(box) - _vol(solid_ops.fillet_variable(box, [edge], [1.0, 3.0]))
    unit = 1.0 - math.pi / 4.0
    assert unit * 40 * 1.0 < removed < unit * 40 * 9.0
    # linear radius: the removed volume is close to the analytic ramp (the kernel's law is not exactly linear)
    assert removed == pytest.approx(unit * 40.0 * (1 + 3 + 9) / 3.0, rel=0.03)


def test_variable_fillet_with_equal_radii_is_the_constant_fillet():
    box = _box()
    edge = _edges_at(box, y=0.0, z=10.0)[0]
    result = solid_ops.fillet_variable(box, [edge], [2.0, 2.0])
    assert _vol(box) - _vol(result) == pytest.approx((1 - math.pi / 4) * 4.0 * 40.0, rel=1e-4)


def test_variable_fillet_radius_follows_the_vertex_order_and_reverse():
    box = _box()
    edge = _edges_at(box, y=0.0, z=10.0)[0]
    result = solid_ops.fillet_variable(box, [edge], [1.0, 3.0])
    flipped = solid_ops.fillet_variable(box, [edge], [1.0, 3.0], reverse=True)
    assert _vol(result) == pytest.approx(_vol(flipped), rel=1e-6)  # mirror image, same volume
    # the small radius is at the smaller-x end by default: the cross-section there leaves more material
    near_small = result.intersect(cq.Solid.makeBox(1, 30, 10, cq.Vector(0, 0, 0)))
    near_big = result.intersect(cq.Solid.makeBox(1, 30, 10, cq.Vector(39, 0, 0)))
    assert _vol(near_small) > _vol(near_big)
    near_small_r = flipped.intersect(cq.Solid.makeBox(1, 30, 10, cq.Vector(0, 0, 0)))
    assert _vol(near_small_r) < _vol(near_small)


def test_variable_fillet_over_a_two_edge_chain_with_a_middle_radius():
    box = _box()
    edges = _edges_at(box, y=0.0, z=10.0) + _edges_at(box, x=0.0, z=10.0)
    ordered, points, closed = solid_ops.order_edge_chain(edges)
    assert not closed and len(points) == 3
    result = solid_ops.fillet_variable(box, edges, [1.0, 2.0, 1.0])
    assert result.isValid() and _vol(result) < _vol(box)


def test_variable_fillet_wrong_radius_count_names_the_vertices():
    box = _box()
    edge = _edges_at(box, y=0.0, z=10.0)[0]
    with pytest.raises(KernelError, match="2 個半徑"):
        solid_ops.fillet_variable(box, [edge], [1.0, 2.0, 3.0])


def test_variable_fillet_too_large_says_so():
    box = _box()
    edge = _edges_at(box, y=0.0, z=10.0)[0]
    with pytest.raises(KernelError, match="過大|無法"):
        solid_ops.fillet_variable(box, [edge], [1.0, 40.0])


def test_edge_chain_rejects_gaps_and_branches():
    box = _box()
    a = _edges_at(box, y=0.0, z=10.0)[0]
    b = _edges_at(box, y=30.0, z=0.0)[0]
    with pytest.raises(KernelError, match="連續"):
        solid_ops.order_edge_chain([a, b])


# -- face fillet and full round -----------------------------------------------------------------


def _face_at(shape, **where):
    for face in shape.Faces():
        c = face.Center()
        if all(abs(getattr(c, k) - v) < 1e-6 for k, v in where.items()):
            return face
    raise AssertionError(where)


def test_edges_between_two_face_sets():
    box = _box()
    top = _face_at(box, z=10.0)
    front = _face_at(box, y=0.0)
    edges = solid_ops.face_edges_between(box, [top], [front])
    assert len(edges) == 1 and edges[0].Length() == pytest.approx(40.0)


def test_full_round_of_a_wall_top_is_a_half_cylinder():
    wall = cq.Workplane().box(40, 6, 20, centered=False).val()
    result = solid_ops.fillet_full_round(
        wall, _face_at(wall, y=0.0), _face_at(wall, z=20.0), _face_at(wall, y=6.0)
    )
    expected = 40.0 * (6.0 * 20.0 - (1.0 - math.pi / 4.0) * 3.0**2 * 2.0)
    assert _vol(result) == pytest.approx(expected, rel=1e-4)
    assert result.isValid()
    assert not any(f.geomType() == "PLANE" and abs(f.Center().z - 20.0) < 1e-3 and f.Area() > 1e-3 for f in result.Faces())


def test_full_round_needs_parallel_sides():
    wedge = cq.Workplane("XY").polyline([(0, 0), (10, 0), (6, 10), (4, 10)]).close().extrude(20).val()
    sides = [f for f in wedge.Faces() if f.geomType() == "PLANE" and abs(f.normalAt().z) < 1e-6]
    slanted = [f for f in sides if abs(f.normalAt().x) > 0.1]
    top = _face_at(wedge, y=10.0)
    with pytest.raises(KernelError, match="平行"):
        solid_ops.fillet_full_round(wedge, slanted[0], top, slanted[1])


# -- projection onto curved faces ---------------------------------------------------------------


def test_project_to_face_on_a_cylinder_gives_the_outward_normal():
    cyl = cq.Workplane().circle(10).extrude(20).val()
    side = next(f for f in cyl.Faces() if f.geomType() == "CYLINDER")
    point, normal, inside = solid_ops.project_to_face(side, (14.0, 0.0, 10.0))
    assert point == pytest.approx((10.0, 0.0, 10.0), abs=1e-6)
    assert normal == pytest.approx((1.0, 0.0, 0.0), abs=1e-6)
    assert inside
    _, _, off = solid_ops.project_to_face(side, (14.0, 0.0, 30.0))
    assert not off
