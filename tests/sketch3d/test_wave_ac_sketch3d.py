"""Wave AC: the 3D sketch model, its solver, curves/wires and the ``sketch3d`` feature type."""

from __future__ import annotations

import math

import pytest

from shincad.core.session import Session
from shincad.sketch3d.geometry import arc_center_radius, arc_polyline
from shincad.sketch3d.model import Sketch3D, Sketch3DError
from shincad.sketch3d.solver import solve_sketch3d
from shincad.sketch3d.wire import sketch3d_to_wire


def _frame(width=1000.0, depth=600.0, wobble=True) -> Sketch3D:
    """A rectangle in model space with slightly wrong coordinates (the relations must straighten it)."""
    sk = Sketch3D()
    jitter = (0.0, 7.0, -4.0, 9.0) if wobble else (0.0,) * 4
    pts = [
        sk.add_point(0, 0, 0),
        sk.add_point(width + jitter[1], 20, 5),
        sk.add_point(width + jitter[3], depth + jitter[2], -3),
        sk.add_point(-4, depth - 10, 7),
    ]
    lines = [sk.add_line(pts[i].id, pts[(i + 1) % 4].id) for i in range(4)]
    return sk


def _constrain_frame(sk: Sketch3D) -> None:
    p = list(sk.points)
    l = list(sk.lines)
    sk.add_constraint("fixed", [p[0]])
    sk.add_constraint("along_x", [l[0]])
    sk.add_constraint("along_y", [l[1]])
    sk.add_constraint("along_x", [l[2]])
    sk.add_constraint("along_y", [l[3]])


def test_axis_relations_straighten_a_frame():
    sk = _frame()
    _constrain_frame(sk)
    result = solve_sketch3d(sk)
    assert result.status == "ok"
    pts = [sk.points[i].xyz for i in sk.points]
    # all four corners in the z = 0 plane of the fixed corner, edges parallel to the axes
    assert all(abs(p[2]) < 1e-6 for p in pts)
    assert pts[0][1] == pytest.approx(pts[1][1], abs=1e-6)
    assert pts[1][0] == pytest.approx(pts[2][0], abs=1e-6)
    assert pts[2][1] == pytest.approx(pts[3][1], abs=1e-6)
    assert pts[3][0] == pytest.approx(pts[0][0], abs=1e-6)
    # two of the four edge lengths are still free: one width and one depth
    assert result.dof == 2


def test_dimensions_make_the_sketch_fully_defined():
    sk = _frame()
    _constrain_frame(sk)
    lines = list(sk.lines)
    sk.add_constraint("length", [lines[0]], 1200)
    sk.add_constraint("length", [lines[1]], 500)
    result = solve_sketch3d(sk)
    assert result.status == "ok" and result.dof == 0 and result.fully_defined
    pts = [sk.points[i].xyz for i in sk.points]
    assert math.dist(pts[0], pts[1]) == pytest.approx(1200, abs=1e-6)
    assert math.dist(pts[1], pts[2]) == pytest.approx(500, abs=1e-6)
    # changing a dimension moves the whole frame
    sk.set_constraint_value(next(c for c in sk.constraints if sk.constraints[c].type == "length"), 800)
    assert solve_sketch3d(sk).status == "ok"
    assert math.dist(sk.points["p1"].xyz, sk.points["p2"].xyz) == pytest.approx(800, abs=1e-6)


def test_parallel_perpendicular_equal_coincident_and_coordinates():
    sk = Sketch3D()
    a, b = sk.add_point(0, 0, 0), sk.add_point(10, 3, 2)
    c, d = sk.add_point(0, 5, 0), sk.add_point(8, 9, 4)
    e, f = sk.add_point(20, 20, 20), sk.add_point(31, 22, 25)
    l1, l2, l3 = sk.add_line(a.id, b.id), sk.add_line(c.id, d.id), sk.add_line(e.id, f.id)
    sk.add_constraint("fixed", [a.id])
    sk.add_constraint("fixed", [b.id])
    sk.add_constraint("fixed", [c.id])
    sk.add_constraint("parallel", [l1.id, l2.id])
    sk.add_constraint("perpendicular", [l1.id, l3.id])
    sk.add_constraint("equal", [l1.id, l2.id])
    sk.add_constraint("coincident", [e.id, d.id])
    sk.add_constraint("coord_z", [f.id], 7.0)
    assert solve_sketch3d(sk).status == "ok"
    u = [b.x - a.x, b.y - a.y, b.z - a.z]
    v = [d.x - c.x, d.y - c.y, d.z - c.z]
    w = [f.x - e.x, f.y - e.y, f.z - e.z]
    cross = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
    assert max(abs(x) for x in cross) < 1e-6
    assert math.hypot(*u) == pytest.approx(math.hypot(*v), abs=1e-6)
    assert abs(sum(x * y for x, y in zip(u, w))) < 1e-6
    assert (e.x, e.y, e.z) == pytest.approx((d.x, d.y, d.z), abs=1e-6)
    assert f.z == pytest.approx(7.0, abs=1e-6)


def test_contradicting_relations_are_reported_with_their_ids():
    sk = Sketch3D()
    a, b = sk.add_point(0, 0, 0), sk.add_point(10, 0, 0)
    line = sk.add_line(a.id, b.id)
    sk.add_constraint("fixed", [a.id])
    first = sk.add_constraint("length", [line.id], 10)
    second = sk.add_constraint("distance", [a.id, b.id], 25)
    result = solve_sketch3d(sk, apply=False)
    assert result.status == "inconsistent"
    assert set(result.conflicting) >= {first.id, second.id}
    assert (sk.points[b.id].x, sk.points[b.id].y) == (10, 0)  # nothing was written back


def test_dragging_a_point_follows_the_pointer_and_keeps_relations():
    sk = _frame(wobble=False)
    _constrain_frame(sk)
    solve_sketch3d(sk)
    corner = list(sk.points)[2]
    result = solve_sketch3d(sk, drag={corner: (1200.0, 800.0, 0.0)})
    assert result.status == "ok"
    p = [sk.points[i].xyz for i in sk.points]
    assert p[2][0] == pytest.approx(1200, abs=1.0) and p[2][1] == pytest.approx(800, abs=1.0)
    assert p[1][0] == pytest.approx(p[2][0], abs=1e-6)  # still a rectangle


def test_model_validation_and_cascading_delete():
    sk = Sketch3D()
    a, b, c = sk.add_point(0, 0, 0), sk.add_point(1, 0, 0), sk.add_point(2, 0, 0)
    line = sk.add_line(a.id, b.id)
    with pytest.raises(Sketch3DError):
        sk.add_line(a.id, a.id)
    with pytest.raises(Sketch3DError):
        sk.add_constraint("parallel", [a.id, b.id])  # needs lines
    with pytest.raises(Sketch3DError):
        sk.add_constraint("length", [line.id], -3)
    sk.add_constraint("length", [line.id], 5)
    removed = sk.remove(a.id)
    assert line.id in removed and not sk.lines and not sk.constraints
    assert c.id in sk.points
    data = _frame().to_dict()
    data["lines"][0]["p2"] = "p99"
    with pytest.raises(Sketch3DError):
        Sketch3D.from_dict(data)


def test_serialisation_round_trip_keeps_everything():
    sk = _frame()
    _constrain_frame(sk)
    sk.add_constraint("length", [list(sk.lines)[0]], 900)
    arc = sk.add_arc(*[sk.add_point(x, y, 0).id for x, y in ((0, 0), (5, 5), (10, 0))])
    spline = sk.add_spline([sk.add_point(x, y, 3).id for x, y in ((0, 0), (5, 2), (9, -1))], closed=False)
    again = Sketch3D.from_dict(sk.to_dict())
    assert again.to_dict() == sk.to_dict()
    assert arc.id in again.arcs and spline.id in again.splines


def test_arc_geometry_and_curves_api():
    center, radius, normal = arc_center_radius((10, 0, 0), (0, 10, 0), (-10, 0, 0))
    assert center == pytest.approx((0, 0, 0), abs=1e-9) and radius == pytest.approx(10)
    poly = arc_polyline((10, 0, 0), (0, 10, 0), (-10, 0, 0))
    assert poly[0] == (10, 0, 0) and poly[-1] == (-10, 0, 0)
    assert all(math.hypot(*p) == pytest.approx(10, abs=1e-6) for p in poly)
    assert any(p[1] > 9.9 for p in poly)  # it goes over the top, through the middle point
    assert arc_center_radius((0, 0, 0), (1, 0, 0), (2, 0, 0)) is None
    sk = Sketch3D()
    ids = [sk.add_point(*p).id for p in ((0, 0, 0), (100, 0, 0), (100, 50, 0), (150, 80, 30))]
    sk.add_line(ids[0], ids[1])
    sk.add_arc(ids[1], sk.add_point(110, 25, 0).id, ids[2])
    sk.add_line(ids[2], ids[3], construction=True)
    curves = sk.curves()
    assert [c.kind for c in curves] == ["line", "arc"]
    assert len(sk.curves(include_construction=True)) == 3
    chain = sk.chains()
    assert len(chain) == 1 and [c.id for c in chain[0]] == ["l1", "a1"]
    polyline = sk.polyline()
    assert polyline[0] == (0, 0, 0) and polyline[-1] == (100, 50, 0)
    assert sum(math.dist(p, q) for p, q in zip(polyline, polyline[1:])) == pytest.approx(sum(c.length for c in curves))


def test_wire_of_a_connected_sketch_and_errors():
    sk = Sketch3D()
    ids = [sk.add_point(*p).id for p in ((0, 0, 0), (0, 0, 100), (100, 0, 100), (100, 100, 150))]
    for i in range(3):
        sk.add_line(ids[i], ids[i + 1])
    wire = sketch3d_to_wire(sk)
    assert wire.Length() == pytest.approx(100 + 100 + math.hypot(100, 50), rel=1e-9)
    sk.add_line(ids[0], ids[3])  # closes a loop through the start: three lines meet nowhere, but it is a chain with a branch at ids[0]/ids[3]
    sk.add_line(ids[1], ids[3])  # now ids[1] and ids[3] have three lines each
    with pytest.raises(Sketch3DError):
        sketch3d_to_wire(sk)
    empty = Sketch3D()
    with pytest.raises(Sketch3DError):
        sketch3d_to_wire(empty)


def _session():
    session = Session()
    part_id = session.execute("part_create", {"name": "p"}).data["part_id"]
    return session, session.document.parts[0], part_id


def test_feature_type_is_registered_and_validates_data():
    from shincad.core.features import get_feature_type

    feature_type = get_feature_type("sketch3d")
    assert feature_type.produces_geometry is False and feature_type.label == "3D 草圖"
    session, part, part_id = _session()
    sk = _frame(wobble=False)
    result = session.execute("feature_add", {"part_id": part_id, "type": "sketch3d", "params": {"sketch": sk.to_dict()}})
    assert result.ok and result.data["state"] == "ok", result.data
    assert part.features[0].name.startswith("3D 草圖")
    broken = sk.to_dict()
    broken["lines"][0]["p1"] = "nope"
    bad = session.execute("feature_add", {"part_id": part_id, "type": "sketch3d", "params": {"sketch": broken}})
    assert bad.ok and bad.data["state"] == "error"


def test_sweep_along_a_3d_sketch():
    session, part, part_id = _session()
    sk = Sketch3D()
    ids = [sk.add_point(*p).id for p in ((0, 0, 0), (0, 0, 100), (100, 0, 100), (100, 100, 150))]
    for i in range(3):
        sk.add_line(ids[i], ids[i + 1])
    path = session.execute("feature_add", {"part_id": part_id, "type": "sketch3d", "params": {"sketch": sk.to_dict()}}).data["feature_id"]
    from shincad.sketch.model import Sketch
    from shincad.sketch.plane import SketchPlane

    prof = Sketch(SketchPlane.named("top"))
    prof.add_circle_xy(0, 0, 5)
    profile_id = session.execute(
        "feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": prof.to_dict()}}
    ).data["feature_id"]
    result = session.execute("feature_add", {"part_id": part_id, "type": "sweep", "params": {"profile": profile_id, "path": path}})
    assert result.data["state"] == "ok", result.data["message"]
    expected = math.pi * 25 * (100 + 100 + math.hypot(100, 50))
    assert part.shape.Volume() == pytest.approx(expected, rel=1e-3)
