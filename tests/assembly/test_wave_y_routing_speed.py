"""Wave Y: the escape-grid search stays optimal and fast (live preview budget)."""

from __future__ import annotations

import random
import time

import numpy as np
import pytest

from routing_helpers import build_harness
from shincad.assembly import poses as P
from shincad.assembly import routing_avoid
from shincad.assembly.model import get_assembly
from shincad.assembly.routing_avoid import Obstacle, component_obstacles, find_corners, polyline_hits
from shincad.assembly.routing_preview import preview_routes
from shincad.assembly.routing_solve import get_routing_result
from test_routing_avoid import add_block, j1_j2, solved

BEND = 16.0


def cost(start, goal, corners):
    points = [start, *corners, goal]
    return sum(float(np.linalg.norm(points[i + 1] - points[i])) for i in range(len(points) - 1)) + BEND * len(corners)


def random_scene(rng):
    boxes = []
    for _ in range(rng.randint(1, 8)):
        lo = np.array([rng.uniform(0, 150) for _ in range(3)])
        boxes.append((Obstacle("b", "b", lo, lo + np.array([rng.uniform(5, 60) for _ in range(3)])), 3.0))
    start = np.array([rng.uniform(-10, 0) for _ in range(3)])
    goal = np.array([rng.uniform(160, 200) for _ in range(3)])
    out_dir = np.array([1.0, 0, 0]) if rng.random() < 0.5 else None
    in_dir = np.array([0, 0, -1.0]) if rng.random() < 0.5 else None
    return start, goal, out_dir, in_dir, boxes


def test_bend_bound_heuristic_finds_the_same_cost_as_plain_manhattan(monkeypatch):
    """The bends-still-needed term only speeds the search up: Dijkstra-like search (term off) ends at the same cost."""
    rng = random.Random(11)
    for trial in range(40):
        start, goal, out_dir, in_dir, boxes = random_scene(rng)
        pad = 60.0 if trial % 2 else None
        fast = find_corners(start, goal, out_dir, in_dir, boxes, 10.0, BEND, pad)
        monkeypatch.setattr(routing_avoid, "BEND_BOUND", False)
        slow = find_corners(start, goal, out_dir, in_dir, boxes, 10.0, BEND, pad)
        monkeypatch.setattr(routing_avoid, "BEND_BOUND", True)
        assert (fast is None) == (slow is None), trial
        if fast is not None:
            assert cost(start, goal, fast) == pytest.approx(cost(start, goal, slow), abs=1e-6), trial


def test_found_paths_are_clear_of_the_inflated_boxes():
    rng = random.Random(3)
    for _ in range(25):
        start, goal, out_dir, in_dir, boxes = random_scene(rng)
        found = find_corners(start, goal, out_dir, in_dir, boxes, 10.0, BEND, None)
        if found is None:
            continue
        inflated = [(Obstacle("b", "b", o.lo - f + 1e-3, o.hi + f - 1e-3), 0.0) for o, f in boxes]
        assert not polyline_hits([start, *found, goal], inflated)


def test_free_space_path_has_one_bend_per_extra_axis():
    start, goal = np.array([0.0, 0, 0]), np.array([100.0, 60.0, 40.0])
    assert len(find_corners(start, goal, None, None, [], 10.0, BEND, 50.0)) == 2  # three axes, two bends
    assert len(find_corners(start, goal, np.array([1.0, 0, 0]), None, [], 10.0, BEND, 50.0)) == 2
    assert find_corners(start, np.array([100.0, 0, 0]), None, None, [], 10.0, BEND, 50.0) == []


def test_search_with_many_fine_boxes_is_fast():
    """The Wave Q situation (28 boxes from clips and a plate, a 16x26x25 escape grid) must not take long."""
    rng = random.Random(1)
    boxes = []
    for i in range(28):
        lo = np.array([rng.uniform(40, 140), rng.uniform(40, 62), rng.uniform(25, 45)])
        boxes.append((Obstacle("k", "k", lo, lo + np.array([6.0, rng.uniform(1, 14), rng.uniform(1, 8)])), 3.0))
    start, goal = np.array([26.0, 53.0, 25.0]), np.array([200.0, 73.0, 25.0])
    find_corners(start, goal, None, None, boxes, 12.0, BEND, 90.0)  # warm up
    began = time.perf_counter()
    for _ in range(5):
        find_corners(start, goal, None, None, boxes, 12.0, BEND, 90.0)
    assert (time.perf_counter() - began) / 5 < 0.05


def test_preview_around_obstacles_under_50_ms(tmp_path):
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
    preview_routes(assembly, poses, solved=solved_result, obstacles=obstacles)  # warm up
    began = time.perf_counter()
    for _ in range(10):
        preview_routes(assembly, poses, solved=solved_result, obstacles=obstacles)
    assert (time.perf_counter() - began) / 10 < 0.05


def test_drag_frames_with_changing_targets_stay_fast(tmp_path):
    """Real drags move the target every frame: no frame may be slow, not just repeated identical ones."""
    session, _, ids = build_harness(tmp_path)
    add_block(session, tmp_path, (100, 30, 120, 110), 60)
    assert j1_j2(session, clearance=4.0).ok
    assembly = get_assembly(session.document)
    solved_result = solved(session)
    base = {c.id: P.from_list(c.transform) for c in assembly.components}
    obstacles = component_obstacles(assembly)
    worst = 0.0
    for step in range(12):
        moved = dict(base)
        shift = np.eye(4)
        shift[:3, 3] = [0, -5.0 * step, 2.0 * step]
        moved[ids["J2"]] = shift @ base[ids["J2"]]
        began = time.perf_counter()
        lines = preview_routes(assembly, moved, solved=solved_result, obstacles=obstacles)
        worst = max(worst, time.perf_counter() - began)
        assert bool(lines) == (step > 0)  # the first frame is where the route already is
    assert worst < 0.08, f"slowest drag frame {worst * 1000:.0f} ms"
