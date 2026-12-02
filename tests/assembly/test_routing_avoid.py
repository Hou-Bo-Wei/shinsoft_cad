"""Wave P engine: obstacle-avoiding orthogonal routes, escape-grid search, and the live preview polylines."""

from __future__ import annotations

import time

import numpy as np
import pytest

from assembly_helpers import make_part_file
from routing_helpers import build_harness
from shincad.assembly import poses as P
from shincad.assembly import routing_wires
from shincad.assembly.model import get_assembly
from shincad.assembly.routing_avoid import Obstacle, component_obstacles, find_corners, polyline_hits
from shincad.assembly.routing_model import DEFAULT_CLEARANCE, Route
from shincad.assembly.routing_path import path_samples
from shincad.assembly.routing_preview import preview_routes
from shincad.assembly.routing_solve import get_routing_result, solve_routing
from shincad.llm.assistant_tools import build_toolset


@pytest.fixture(autouse=True)
def isolated_wire_library(tmp_path, monkeypatch):
    monkeypatch.setattr(routing_wires, "library_path", lambda: tmp_path / "wires.json")


def add_block(session, tmp_path, rect, thickness, z=5.0, name="擋塊"):
    path = make_part_file(tmp_path / f"{name}.shcad", box=rect, thickness=thickness, name=name)
    result = session.execute("component_insert", {"path": str(path), "position": [0, 0, z], "fixed": True, "name": name})
    assert result.ok, result.message
    return result.data["component_id"]


def j1_j2(session, **params):
    nodes = [{"kind": "cpoint", "component": "J1"}, {"kind": "cpoint", "component": "J2"}]
    return session.execute("route_create", {"nodes": nodes, "bend_radius": 6.0, **params})


def box_distance(points, lo, hi):
    d = np.maximum(np.maximum(lo - points, points - hi), 0.0)
    return np.linalg.norm(d, axis=1)


def solved(session):
    return get_routing_result(session.document)


def samples_of(session, route_id):
    return path_samples(solved(session).routes[route_id].path, 1.0)


# ---------------------------------------------------------------------------
# the search itself


def box(lo, hi, name="B"):
    return Obstacle("id", name, np.array(lo, float), np.array(hi, float))


def test_find_corners_goes_around_a_box_between_the_points():
    wall = box([40, -50, -50], [60, 50, 50])
    boxes = [(wall, 5.0)]
    start, goal = np.array([0.0, 0.0, 0.0]), np.array([100.0, 0.0, 0.0])
    corners = find_corners(start, goal, None, None, boxes, 10.0, 12.0, None)
    assert corners is not None and corners
    polyline = [start, *corners, goal]
    assert not polyline_hits(polyline, boxes)
    for a, b in zip(polyline, polyline[1:]):  # every segment is axis-parallel
        assert np.count_nonzero(np.abs(b - a) > 1e-6) == 1


def test_find_corners_returns_no_path_when_boxed_in():
    start, goal = np.array([0.0, 0.0, 0.0]), np.array([100.0, 0.0, 0.0])
    # a hollow shell of six slabs around the goal leaves no way in
    slabs = [
        box([90, -20, -20], [92, 20, 20]), box([108, -20, -20], [110, 20, 20]),
        box([90, -20, -20], [110, -18, 20]), box([90, 18, -20], [110, 20, 20]),
        box([90, -20, -20], [110, 20, -18]), box([90, -20, 18], [110, 20, 20]),
    ]
    assert find_corners(start, goal, None, None, [(s, 2.0) for s in slabs], 10.0, 12.0, None) is None


def test_find_corners_respects_the_leaving_and_arriving_direction():
    start, goal = np.array([0.0, 0.0, 0.0]), np.array([60.0, 40.0, 0.0])
    corners = find_corners(start, goal, np.array([0.0, 1.0, 0.0]), np.array([1.0, 0.0, 0.0]), [], 10.0, 12.0, None)
    assert corners is not None
    polyline = [start, *corners, goal]
    first = polyline[1] - start
    last = goal - polyline[-2]
    assert first[1] > 0 and abs(first[0]) < 1e-9  # leaves along +Y
    assert last[0] > 0 and abs(last[1]) < 1e-9  # arrives along +X


def test_runs_between_corners_are_at_least_the_turn_length():
    wall = box([40, -50, -50], [60, 50, 50])
    start, goal = np.array([0.0, 0.0, 0.0]), np.array([100.0, 3.0, 0.0])
    corners = find_corners(start, goal, None, None, [(wall, 5.0)], 12.0, 12.0, None)
    assert corners is not None
    polyline = [start, *corners, goal]
    lengths = [float(np.linalg.norm(b - a)) for a, b in zip(polyline, polyline[1:])]
    assert all(length >= 12.0 - 1e-6 for length in lengths[1:-1])


# ---------------------------------------------------------------------------
# routes in an assembly


def test_route_goes_over_a_block_between_the_connectors(tmp_path):
    session, _, _ = build_harness(tmp_path)
    add_block(session, tmp_path, (100, -80, 120, 200), 55)  # wall wider than the plate, top at z=60
    result = j1_j2(session)
    assert result.ok, result.message
    route_id = result.data["route_id"]
    rr = solved(session).routes[route_id]
    assert rr.ok and not rr.warnings
    points = samples_of(session, route_id)
    wall_lo, wall_hi = np.array([100.0, -80, 5]), np.array([120.0, 200, 60])
    clearance = rr.diameter / 2 + DEFAULT_CLEARANCE
    assert box_distance(points, wall_lo, wall_hi).min() >= rr.diameter / 2  # the tube never touches it
    assert points[:, 2].max() >= 60 + clearance - 0.5  # went over the top, with the clearance
    # without avoidance the same route runs straight through the wall
    edit = session.execute("route_edit", {"route_id": route_id, "avoid": False})
    assert edit.ok, edit.message
    through = samples_of(session, route_id)
    assert box_distance(through, wall_lo, wall_hi).min() == 0.0


def test_route_goes_around_a_partial_block_and_keeps_the_clearance(tmp_path):
    session, _, _ = build_harness(tmp_path)
    add_block(session, tmp_path, (100, 30, 120, 110), 60)  # tall block, y 30..110
    result = j1_j2(session, clearance=6.0)
    assert result.ok, result.message
    route_id = result.data["route_id"]
    rr = solved(session).routes[route_id]
    assert rr.ok and not rr.warnings
    points = samples_of(session, route_id)
    lo, hi = np.array([100.0, 30, 5]), np.array([120.0, 110, 65])
    distance = box_distance(points, lo, hi).min()
    assert distance >= rr.diameter / 2
    # the straight parts keep the full clearance; only fillet arcs may cut a corner a little
    assert distance >= rr.diameter / 2 + 6.0 - 0.42 * 6.0 - 0.5
    assert rr.path.length < 600


def test_the_route_is_unchanged_when_nothing_is_in_the_way(tmp_path):
    session, _, _ = build_harness(tmp_path)
    plain = j1_j2(session, avoid=False)
    assert plain.ok, plain.message
    session.execute("route_delete", {"route_id": plain.data["route_id"]})
    avoiding = j1_j2(session)
    assert avoiding.ok, avoiding.message
    assert avoiding.data["length"] == pytest.approx(plain.data["length"])
    assert avoiding.data["warnings"] == []


def test_no_path_falls_back_to_the_straight_route_with_a_warning(tmp_path):
    session, _, _ = build_harness(tmp_path)
    # a closed box (shell of slabs) around J2: nothing can get in
    for k, (rect, th, z) in enumerate([
        ((170, 60, 230, 62), 60, 5), ((170, 118, 230, 120), 60, 5),
        ((170, 60, 172, 120), 60, 5), ((228, 60, 230, 120), 60, 5),
        ((170, 60, 230, 120), 3, 65), ((170, 60, 230, 120), 10, -5),
    ]):
        add_block(session, tmp_path, rect, th, z=z, name=f"牆{k}")
    result = j1_j2(session)
    assert result.ok, result.message
    assert result.data["warnings"], "the fallback must be explained"
    text = " ".join(result.data["warnings"])
    assert "牆" in text and "避開" in text and "正交" in text
    assert any("牆" in w for w in result.warnings)  # also reaches the command result (and the assistant)


def test_the_owner_components_and_clips_are_not_obstacles(tmp_path):
    session, _, ids = build_harness(tmp_path)
    nodes = [
        {"kind": "cpoint", "component": "J1", "stub": 20}, {"kind": "rpoint", "component": "K1"},
        {"kind": "rpoint", "component": "K2"}, {"kind": "cpoint", "component": "J2", "stub": 20},
    ]
    result = session.execute("route_create", {"nodes": nodes, "bend_radius": 8.0})
    assert result.ok and result.data["warnings"] == []


def test_clearance_and_avoid_round_trip_and_the_form_defaults():
    route = Route.from_dict({"id": "r", "name": "n", "nodes": []})
    assert route.avoid is True and route.clearance == DEFAULT_CLEARANCE
    assert "avoid" not in route.to_dict() and "clearance" not in route.to_dict()
    route.avoid, route.clearance = False, 7.5
    again = Route.from_dict(route.to_dict())
    assert again.avoid is False and again.clearance == 7.5


def test_assistant_tools_describe_avoid_and_clearance():
    tools = {t["function"]["name"]: t["function"] for t in build_toolset(include_assembly=True).tools}
    for name in ("route_create", "route_edit"):
        properties = tools[name]["parameters"]["properties"]
        assert properties["avoid"]["type"] == "boolean" and "避開" in properties["avoid"]["description"]
        assert properties["clearance"]["type"] == "number"


def test_obstacles_are_world_boxes_of_the_components(tmp_path):
    session, _, ids = build_harness(tmp_path)
    obstacles = {o.name: o for o in component_obstacles(get_assembly(session.document))}
    plate = obstacles["底板"]
    assert plate.lo == pytest.approx([0, 0, 0]) and plate.hi == pytest.approx([220, 120, 5])
    assert set(obstacles) == {"底板", "J1", "J2", "K1", "K2"}


def test_typical_assembly_solves_fast(tmp_path):
    session, _, _ = build_harness(tmp_path)
    for k in range(14):  # 14 more components lying around
        add_block(session, tmp_path, (10 + 14 * k, 5, 20 + 14 * k, 15), 12 + k, z=5.0, name=f"零件{k}")
    add_block(session, tmp_path, (100, 30, 120, 110), 60, name="擋塊")
    result = j1_j2(session)
    assert result.ok, result.message
    started = time.perf_counter()
    solve_routing(get_assembly(session.document))
    assert time.perf_counter() - started < 1.0
    assert len(get_assembly(session.document).components) >= 20


# ---------------------------------------------------------------------------
# live preview


def test_preview_follows_a_moved_component_and_is_fast(tmp_path):
    session, _, ids = build_harness(tmp_path)
    nodes = [
        {"kind": "cpoint", "component": "J1", "stub": 20}, {"kind": "rpoint", "component": "K1"},
        {"kind": "rpoint", "component": "K2"}, {"kind": "cpoint", "component": "J2", "stub": 20},
    ]
    assert session.execute("route_create", {"nodes": nodes, "bend_radius": 8.0}).ok
    for _ in range(5):  # a few more routes between the same connectors
        assert session.execute("route_create", {"nodes": [nodes[0], nodes[3]], "bend_radius": 8.0, "avoid": False}).ok
    assembly = get_assembly(session.document)
    result = solved(session)
    poses = {c.id: P.from_list(c.transform) for c in assembly.components}
    assert preview_routes(assembly, poses, solved=result) == {}  # nothing moved, nothing to redraw
    moved = poses.copy()
    shift = np.eye(4)
    shift[:3, 3] = [0, 30, 0]
    moved[ids["J1"]] = shift @ poses[ids["J1"]]
    started = time.perf_counter()
    for _ in range(20):
        lines = preview_routes(assembly, moved, solved=result)
    per_call = (time.perf_counter() - started) / 20
    assert per_call < 0.033, f"{per_call * 1000:.1f} ms per preview"
    assert len(lines) == 6
    first = next(iter(lines.values()))
    assert first[0] == pytest.approx([26, 83, 15])  # J1's CPoint moved by +30 in Y


def test_preview_follows_a_dragged_via(tmp_path):
    session, _, ids = build_harness(tmp_path)
    nodes = [
        {"kind": "cpoint", "component": "J1", "stub": 20},
        {"kind": "via", "position": [100, 70, 60]},
        {"kind": "cpoint", "component": "J2", "stub": 20},
    ]
    result = session.execute("route_create", {"nodes": nodes, "bend_radius": 6.0, "avoid": False})
    assert result.ok, result.message
    route_id = result.data["route_id"]
    assembly = get_assembly(session.document)
    lines = preview_routes(assembly, vias={(route_id, 1): np.array([100.0, 70.0, 90.0])})
    assert route_id in lines
    assert any(np.allclose(p, [100, 70, 90]) for p in lines[route_id])


def test_preview_goes_around_obstacles_too_and_stays_fast(tmp_path):
    session, _, ids = build_harness(tmp_path)
    add_block(session, tmp_path, (100, 30, 120, 110), 60)
    result = j1_j2(session, clearance=4.0)
    assert result.ok, result.message
    assembly = get_assembly(session.document)
    solved_result = solved(session)
    poses = {c.id: P.from_list(c.transform) for c in assembly.components}
    shift = np.eye(4)
    shift[:3, 3] = [0, -20, 0]
    poses[ids["J2"]] = shift @ poses[ids["J2"]]
    obstacles = component_obstacles(assembly)
    started = time.perf_counter()
    for _ in range(10):
        lines = preview_routes(assembly, poses, solved=solved_result, obstacles=obstacles)
    per_call = (time.perf_counter() - started) / 10
    polyline = next(iter(lines.values()))
    lo, hi = np.array([100.0, 30, 5]), np.array([120.0, 110, 65])
    assert not polyline_hits(list(polyline), [(Obstacle("x", "block", lo, hi), 0.0)])
    assert per_call < 0.1, f"{per_call * 1000:.1f} ms per preview with obstacle search"
