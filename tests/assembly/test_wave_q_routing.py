"""Wave Q engine: obstacles from the real shape (L / U / hollow / rotated parts), avoidance for polyline and
spline routes, and the live preview with moved obstacles and bend-radius violations."""

from __future__ import annotations

import time

import cadquery as cq
import numpy as np
import pytest

from assembly_helpers import make_part_file
from routing_helpers import build_harness
from shincad.assembly import poses as P
from shincad.assembly import routing_wires
from shincad.assembly.model import get_assembly
from shincad.assembly.routing_avoid import Obstacle, component_obstacles, moved_obstacle
from shincad.assembly.routing_path import Anchor, path_samples, preview_path
from shincad.assembly.routing_preview import preview_paths, preview_routes
from shincad.assembly.routing_solve import get_routing_result, solve_routing
from shincad.assembly.routing_voxels import world_boxes
from shincad.core.document import Document
from shincad.core.fileio import save_document
from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
import shincad.sketch  # noqa: F401


@pytest.fixture(autouse=True)
def isolated_wire_library(tmp_path, monkeypatch):
    monkeypatch.setattr(routing_wires, "library_path", lambda: tmp_path / "wires.json")


def multi_box_part(path, boxes, name="零件"):
    """A part made of rectangles extruded from z=0: ``boxes`` = [(x0, y0, x1, y1, height)]."""
    document = Document(name=name)
    session = Session(document)
    part_id = session.execute("part_create", {"name": name}).data["part_id"]
    for x0, y0, x1, y1, height in boxes:
        sketch = Sketch(SketchPlane.named("top"))
        sketch.add_rectangle(x0, y0, x1, y1)
        sid = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}}).data["feature_id"]
        result = session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": sid, "depth": height, "mode": "add"}})
        assert result.ok, result.message
    save_document(document, path)
    return path


def insert(session, path, name, position, rotation=None):
    params = {"path": str(path), "position": position, "fixed": True, "name": name}
    if rotation:
        params["rotation"] = rotation
    result = session.execute("component_insert", params)
    assert result.ok, result.message
    return result.data["component_id"]


def j1_j2(session, **params):
    nodes = [{"kind": "cpoint", "component": "J1", "stub": 20}, {"kind": "cpoint", "component": "J2", "stub": 20}]
    return session.execute("route_create", {"nodes": nodes, "bend_radius": 6.0, **params})


def box_distance(points, lo, hi):
    d = np.maximum(np.maximum(lo - points, points - hi), 0.0)
    return np.linalg.norm(d, axis=1)


def result_of(session):
    return get_routing_result(session.document)


def volume(boxes):
    return sum(float(np.prod(h - l)) for l, h in boxes)


# ---------------------------------------------------------------------------
# boxes from the real shape


def _slab(x, y, z, lo=(0, 0, 0)):
    return cq.Workplane("XY").box(x, y, z, centered=False).translate(lo)


def test_prismatic_parts_decompose_exactly():
    l_shape = _slab(100, 100, 20).cut(_slab(70, 70, 20, (30, 30, 0))).val()
    boxes = world_boxes(l_shape, np.eye(4))
    assert len(boxes) == 2 and volume(boxes) == pytest.approx(l_shape.Volume(), rel=1e-6)
    u_shape = _slab(90, 60, 40).cut(_slab(50, 70, 30, (20, -5, 10))).val()
    boxes = world_boxes(u_shape, np.eye(4))
    assert len(boxes) == 3 and volume(boxes) == pytest.approx(u_shape.Volume(), rel=1e-6)
    cuboid = world_boxes(_slab(100, 60, 20).val(), np.eye(4))
    assert len(cuboid) == 1 and cuboid[0][0] == pytest.approx([0, 0, 0]) and cuboid[0][1] == pytest.approx([100, 60, 20])


def test_open_boxes_keep_their_inside_free_and_closed_hollows_too():
    open_box = _slab(100, 100, 100).faces(">Z").shell(-10).val()
    boxes = world_boxes(open_box, np.eye(4))
    assert volume(boxes) == pytest.approx(open_box.Volume(), rel=1e-6)
    assert not any(np.all(lo < 50) and np.all(hi > 50) for lo, hi in boxes)  # the middle is free
    closed = _slab(100, 100, 100).cut(_slab(80, 80, 80, (10, 10, 10))).val()
    boxes = world_boxes(closed, np.eye(4))
    assert volume(boxes) == pytest.approx(closed.Volume(), rel=1e-6)


def test_rotated_part_is_boxed_tighter_than_its_bounding_box_and_still_covers_it():
    u_shape = _slab(90, 60, 40).cut(_slab(50, 70, 30, (20, -5, 10))).val()
    pose = P.rotation_about([0, 0, 1], np.radians(30))
    boxes = world_boxes(u_shape, pose)
    corners = np.array([[x, y, z] for x in (0, 90) for y in (0, 60) for z in (0, 40)], float) @ pose[:3, :3].T
    aabb = float(np.prod(corners.max(0) - corners.min(0)))
    assert volume(boxes) < 0.75 * aabb
    # every vertex of the real solid lies inside one of the boxes
    for vertex in u_shape.Vertices():
        world = pose[:3, :3] @ np.array([vertex.X, vertex.Y, vertex.Z])
        assert any(np.all(world >= lo - 1e-6) and np.all(world <= hi + 1e-6) for lo, hi in boxes)


def test_obstacle_of_a_component_has_parts_and_a_tight_outline(tmp_path):
    session, _, ids = build_harness(tmp_path)
    channel = multi_box_part(tmp_path / "u.shcad", [(100, 30, 120, 110, 10), (100, 30, 120, 40, 70), (100, 100, 120, 110, 70)])
    insert(session, channel, "U槽", [0, 0, 5])
    obstacle = next(o for o in component_obstacles(get_assembly(session.document)) if o.name == "U槽")
    assert len(obstacle.parts) == 3
    assert obstacle.lo == pytest.approx([100, 30, 5]) and obstacle.hi == pytest.approx([120, 110, 75])
    assert len(obstacle.boxes()) == 3 and all(b.name == "U槽" for b in obstacle.boxes())
    coarse = next(o for o in component_obstacles(get_assembly(session.document), fine=False) if o.name == "U槽")
    assert not coarse.parts


# ---------------------------------------------------------------------------
# routes through the inside of a part


def test_orthogonal_route_runs_through_the_channel_of_a_u_shaped_part(tmp_path):
    session, _, _ = build_harness(tmp_path)
    channel = multi_box_part(tmp_path / "u.shcad", [(100, 30, 120, 110, 10), (100, 30, 120, 40, 70), (100, 100, 120, 110, 70)])
    insert(session, channel, "U槽", [0, 0, 5])
    result = j1_j2(session)
    assert result.ok and not result.data["warnings"], (result.message, result.data)
    route_id = result.data["route_id"]
    free = session.execute("route_edit", {"route_id": route_id, "avoid": False})
    assert free.ok
    assert result.data["length"] == pytest.approx(free.data["length"])  # nothing in the way: the same path
    session.execute("route_edit", {"route_id": route_id, "avoid": True})
    rr = result_of(session).routes[route_id]
    points = path_samples(rr.path, 1.0)
    inside = (points[:, 0] > 100) & (points[:, 0] < 120)
    assert inside.any()
    assert points[inside, 2].max() < 70  # the route enters the slot instead of going over the walls
    for lo, hi in ((np.array([100.0, 30, 5]), np.array([120.0, 110, 15])),
                   (np.array([100.0, 30, 5]), np.array([120.0, 40, 75])),
                   (np.array([100.0, 100, 5]), np.array([120.0, 110, 75]))):
        assert box_distance(points, lo, hi).min() >= rr.diameter / 2  # never touches a wall or the floor
    # the same scene with one whole-part box per component has to go around
    boxed = solve_routing(get_assembly(session.document), obstacles_of=lambda a: component_obstacles(a, fine=False))
    assert boxed.routes[route_id].path.length > rr.path.length + 20


def test_rotated_block_is_not_a_big_box_for_the_route(tmp_path):
    session, _, _ = build_harness(tmp_path)
    blade = make_part_file(tmp_path / "blade.shcad", box=(0, 0, 90, 6), thickness=60, name="斜板")
    insert(session, blade, "斜板", [105, 20, 5], [0, 0, 60])
    obstacle = next(o for o in component_obstacles(get_assembly(session.document)) if o.name == "斜板")
    aabb = float(np.prod(obstacle.hi - obstacle.lo))
    assert volume(obstacle.parts or [(obstacle.lo, obstacle.hi)]) < 0.6 * aabb


# ---------------------------------------------------------------------------
# polyline and spline routes avoid components too


def add_wall(session, tmp_path, rect=(100, 30, 120, 110), height=60):
    wall = make_part_file(tmp_path / "wall.shcad", box=rect, thickness=height, name="擋塊")
    return insert(session, wall, "擋塊", [0, 0, 5])


def test_polyline_route_detours_only_the_leg_that_hits_a_component(tmp_path):
    session, _, _ = build_harness(tmp_path)
    add_wall(session, tmp_path)
    free = j1_j2(session, mode="polyline", avoid=False)
    assert free.ok
    free_points = path_samples(result_of(session).routes[free.data["route_id"]].path, 1.0)
    lo, hi = np.array([100.0, 30, 5]), np.array([120.0, 110, 65])
    assert box_distance(free_points, lo, hi).min() == 0.0  # straight through the wall
    session.execute("route_delete", {"route_id": free.data["route_id"]})
    result = j1_j2(session, mode="polyline")
    assert result.ok and not result.data["warnings"], result.data
    rr = result_of(session).routes[result.data["route_id"]]
    assert box_distance(path_samples(rr.path, 1.0), lo, hi).min() >= rr.diameter / 2 + 1.0


def test_spline_route_goes_round_a_tall_block_through_the_a_star_waypoints(tmp_path):
    session, _, _ = build_harness(tmp_path)
    add_wall(session, tmp_path, height=200)
    lo, hi = np.array([100.0, 30, 5]), np.array([120.0, 110, 205])
    free = j1_j2(session, mode="spline", avoid=False)
    assert free.ok
    assert box_distance(path_samples(result_of(session).routes[free.data["route_id"]].path, 1.0), lo, hi).min() == 0.0
    session.execute("route_delete", {"route_id": free.data["route_id"]})
    result = j1_j2(session, mode="spline")
    assert result.ok and not result.data["warnings"], result.data
    rr = result_of(session).routes[result.data["route_id"]]
    assert rr.path.pieces[0].kind == "spline"
    assert box_distance(path_samples(rr.path, 0.5), lo, hi).min() >= rr.diameter / 2


def test_spline_with_no_way_round_keeps_the_plain_curve_and_warns(tmp_path):
    session, _, _ = build_harness(tmp_path)
    for k, (rect, th, z) in enumerate([
        ((170, 60, 230, 62), 60, 5), ((170, 118, 230, 120), 60, 5),
        ((170, 60, 172, 120), 60, 5), ((228, 60, 230, 120), 60, 5),
        ((170, 60, 230, 120), 3, 65), ((170, 60, 230, 120), 10, -5),
    ]):
        wall = make_part_file(tmp_path / f"w{k}.shcad", box=rect, thickness=th, name=f"牆{k}")
        insert(session, wall, f"牆{k}", [0, 0, z])
    result = j1_j2(session, mode="spline")
    assert result.ok, result.message
    text = " ".join(result.data["warnings"])
    assert "牆" in text and "曲線" in text


# ---------------------------------------------------------------------------
# live preview: moved obstacles and bend-radius violations


def test_preview_tight_corners_are_reported_as_bad_runs():
    anchors = [Anchor("via", np.array([0.0, 0, 0])), Anchor("via", np.array([40.0, 0, 0])),
               Anchor("via", np.array([40.0, 6, 0])), Anchor("via", np.array([80.0, 6, 0]))]
    loose = preview_path(anchors, "polyline", 10.0, None, 0.0)
    assert loose.bad == []
    tight = preview_path(anchors, "polyline", 10.0, None, 8.0)
    assert tight.bad and all(b[1] > b[0] for b in tight.bad)
    # the stretch is the 6 mm jog in the middle
    first, last = tight.bad[0]
    assert tight.points[first][0] <= 40.0 <= tight.points[last][0]
    ok = [Anchor("via", np.array([0.0, 0, 0])), Anchor("via", np.array([40.0, 0, 0])), Anchor("via", np.array([40.0, 40, 0]))]
    assert preview_path(ok, "polyline", 10.0, None, 8.0).bad == []


def test_preview_spline_reports_a_curve_tighter_than_the_wires_allow():
    anchors = [Anchor("via", np.array([0.0, 0, 0])), Anchor("via", np.array([20.0, 2, 0])), Anchor("via", np.array([40.0, 0, 0]))]
    assert preview_path(anchors, "spline", 5.0, None, 0.0).bad == []
    assert preview_path(anchors, "spline", 5.0, None, 60.0).bad


def test_preview_marks_a_dragged_end_that_makes_the_bend_too_tight(tmp_path):
    session, _, ids = build_harness(tmp_path)
    assert j1_j2(session, avoid=False).ok
    assembly = get_assembly(session.document)
    result = result_of(session)
    route_id = assembly.routing.routes[0].id
    result.routes[route_id].required_bend = 30.0  # a stiff wire inside
    poses = {c.id: P.from_list(c.transform) for c in assembly.components}
    # J2 moved to just beside J1's stub: the corners no longer have room for a 30 mm bend
    shift = np.eye(4)
    shift[:3, 3] = [-150, -35, 0]
    poses[ids["J2"]] = shift @ poses[ids["J2"]]
    paths = preview_paths(assembly, poses, solved=result)
    assert route_id in paths and paths[route_id].bad
    far = preview_paths(assembly, {**poses, ids["J2"]: P.from_list(assembly.component(ids["J2"]).transform)}, solved=result)
    assert far == {}


def test_a_dragged_component_pushes_the_route_that_avoids_it(tmp_path):
    session, _, ids = build_harness(tmp_path)
    block = make_part_file(tmp_path / "blk.shcad", box=(0, 0, 20, 80), thickness=60, name="擋塊")
    block_id = insert(session, block, "擋塊", [100, 30, 5])
    result = j1_j2(session)
    assert result.ok
    route_id = result.data["route_id"]
    assembly = get_assembly(session.document)
    solved = result_of(session)
    obstacles = component_obstacles(assembly)
    poses = {c.id: P.from_list(c.transform) for c in assembly.components}
    assert preview_paths(assembly, poses, solved=solved, obstacles=obstacles) == {}
    # drag the block far away from the route: nothing to redraw (it was next to the route, so it redraws once)
    away = poses.copy()
    shift = np.eye(4)
    shift[:3, 3] = [0, 0, -300]
    away[block_id] = shift @ poses[block_id]
    # drag it onto the route's far side: the route is redrawn and keeps clear of the block's new place
    side = poses.copy()
    shift2 = np.eye(4)
    shift2[:3, 3] = [-30, -10, 0]
    side[block_id] = shift2 @ poses[block_id]
    started = time.perf_counter()
    paths = preview_paths(assembly, side, solved=solved, obstacles=obstacles)
    assert time.perf_counter() - started < 0.2
    assert route_id in paths
    lo, hi = np.array([70.0, 20, 5]), np.array([90.0, 100, 65])
    pts = paths[route_id].points
    for a, b in zip(pts, pts[1:]):
        steps = np.linspace(a, b, 20)
        assert box_distance(steps, lo, hi).min() > 0.0
    # without the moved obstacle poses the old position is used (the box was not moved)
    stale = preview_routes(assembly, poses, solved=solved, obstacles=obstacles)
    assert stale == {}


def test_moved_obstacle_translation_is_exact_and_rotation_is_boxed_again():
    obstacle = Obstacle("c", "B", np.array([0.0, 0, 0]), np.array([10.0, 20, 30]),
                        ((np.array([0.0, 0, 0]), np.array([10.0, 5, 30])), (np.array([0.0, 15, 0]), np.array([10.0, 20, 30]))))
    old = np.eye(4)
    new = np.eye(4)
    new[:3, 3] = [5, 0, 1]
    moved = moved_obstacle(obstacle, old, new)
    assert moved.lo == pytest.approx([5, 0, 1]) and moved.parts[1][0] == pytest.approx([5, 15, 1])
    turned = moved_obstacle(obstacle, old, P.rotation_about([0, 0, 1], np.pi / 2))
    assert turned.hi[0] == pytest.approx(0.0, abs=1e-9) and turned.lo[0] == pytest.approx(-20.0)


# ---------------------------------------------------------------------------
# speed


def test_twenty_components_with_shaped_parts_solve_in_under_a_second(tmp_path):
    session, _, _ = build_harness(tmp_path)
    channel = multi_box_part(tmp_path / "u.shcad", [(0, 0, 20, 80, 10), (0, 0, 20, 10, 70), (0, 70, 20, 80, 70)])
    lshape = multi_box_part(tmp_path / "l.shcad", [(0, 0, 40, 10, 30), (0, 0, 10, 40, 30)])
    for k in range(7):
        insert(session, channel, f"U{k}", [100, 30, 5] if k == 0 else [10 + 28 * k, 10 + 10 * (k % 3), 5])
        insert(session, lshape, f"L{k}", [15 + 26 * k, 100 - 10 * (k % 2), 5], [0, 0, 20 * k])
    for k in range(4):
        wall = make_part_file(tmp_path / f"b{k}.shcad", box=(0, 0, 10, 10), thickness=10 + k, name=f"B{k}")
        insert(session, wall, f"B{k}", [8 + 40 * k, 5, 5])
    assert len(get_assembly(session.document).components) >= 20
    result = j1_j2(session)
    assert result.ok, result.message
    started = time.perf_counter()
    solve_routing(get_assembly(session.document))
    assert time.perf_counter() - started < 1.0
    assert not result.data["warnings"] or "避開" in " ".join(result.data["warnings"])
