"""Live preview of routes while something is dragged: centre-line polylines, no solve.

``preview_routes`` re-reads the anchors of the routes whose components moved (``poses``) or whose via point is
being dragged (``vias``) and lays out the bare polyline through them (stub, clip run, orthogonal corners; no
fillets, no obstacle search, no tube). That is a few numpy operations per route, so it can run every frame; the
full solve (tube, lengths, bend checks, auto-route) still happens once when the drag ends.
"""

from __future__ import annotations

import numpy as np

from shincad.assembly import poses as P
from shincad.assembly.model import Assembly, Component
from shincad.assembly.routing_avoid import AvoidSpec, Obstacle, component_obstacle, moved_obstacle
from shincad.assembly.routing_path import PathError, PreviewPath, preview_path
from shincad.assembly.routing_solve import (
    DEFAULT_ROUTE_DIAMETER,
    PointsOf,
    RoutingResult,
    _default_points,
    _resolve_node,
)

__all__ = ["PreviewPath", "preview_paths", "preview_routes"]

_SAME_POSE = 1e-9
#: Rotated components whose obstacle is rebuilt exactly per preview call; the rest are boxed again (cheaper).
MAX_EXACT_REBUILDS = 3


def _moved_components(
    assembly: Assembly, poses: dict[str, np.ndarray]
) -> tuple[dict[str, Component], set[str]]:
    """(every component by id, ids that moved): a component whose pose differs from the stored one gets the new transform."""
    out: dict[str, Component] = {}
    moved: set[str] = set()
    for component in assembly.components:
        pose = poses.get(component.id)
        if pose is not None and not np.allclose(pose, P.from_list(component.transform), atol=_SAME_POSE, rtol=0.0):
            moved_component = Component(
                component.id, component.name, component.part_path, P.to_list(pose),
                component.fixed, component.suppressed, component.rel_path,
            )
            out[component.id] = moved_component
            moved.add(component.id)
        else:
            out[component.id] = component
    return out, moved


def _obstacles_at(
    assembly: Assembly, obstacles: list[Obstacle], components: dict[str, Component], moved: set[str], shape_of
) -> list[Obstacle]:  # type: ignore[no-untyped-def]
    """``obstacles`` (solved at the stored poses) with the moved components at their shown poses."""
    if not moved:
        return obstacles
    stored = {c.id: c for c in assembly.components}
    rebuilds = 0
    out: list[Obstacle] = []
    for obstacle in obstacles:
        if obstacle.component not in moved:
            out.append(obstacle)
            continue
        old = P.from_list(stored[obstacle.component].transform)
        new = P.from_list(components[obstacle.component].transform)

        def rebuild(component=components[obstacle.component]):  # noqa: ANN001, ANN202
            nonlocal rebuilds
            if shape_of is None or rebuilds >= MAX_EXACT_REBUILDS:
                return None
            shape, _error = shape_of(component)
            if shape is None:
                return None
            rebuilds += 1
            return component_obstacle(component, shape, P.from_list(component.transform))

        out.append(moved_obstacle(obstacle, old, new, rebuild))
    return out


def _overlaps(lo_a: np.ndarray, hi_a: np.ndarray, lo_b: np.ndarray, hi_b: np.ndarray) -> bool:
    return bool(np.all(hi_a >= lo_b) and np.all(hi_b >= lo_a))


def preview_paths(
    assembly: Assembly,
    poses: dict[str, np.ndarray] | None = None,
    vias: dict[tuple[str, int], np.ndarray] | None = None,
    solved: RoutingResult | None = None,
    points_of: PointsOf = _default_points,
    obstacles: list[Obstacle] | None = None,
    shape_of=None,  # type: ignore[no-untyped-def]
) -> dict[str, PreviewPath]:
    """route id -> live centre line (and its too-tight stretches) of every route that the drag changes.

    ``poses``: component id -> solved 4x4 pose being shown; ``vias``: (route id, node index) -> new position of
    a via point; ``solved``: the last full solve (its bend radii give the stub lengths a realistic size and the
    minimum bend radius to check). ``obstacles``: boxes of the components where they were solved; those of the
    components in ``poses`` that moved are moved with them (a translation exactly, a few rotated ones rebuilt
    from ``shape_of``, the rest boxed again), so a route that avoids a component keeps its distance from it
    as it is dragged, and a route near a moved component is redrawn although none of its own nodes moved.
    Routes with a problem (missing point, a CPoint in the middle) are left out.
    """
    poses = poses or {}
    vias = vias or {}
    components, moved = _moved_components(assembly, poses)
    if obstacles is not None and moved:
        now = _obstacles_at(assembly, obstacles, components, moved, shape_of)
    else:
        now = obstacles
    old_boxes = {o.component: o for o in obstacles or ()}
    new_boxes = {o.component: o for o in now or ()}
    cache: dict[str, tuple] = {}

    def points(component: Component) -> tuple:
        if component.id not in cache:
            cache[component.id] = points_of(component)
        return cache[component.id]

    out: dict[str, PreviewPath] = {}
    for route in assembly.routing.routes:
        if route.suppressed or len(route.nodes) < 2:
            continue
        owners = {n.component for n in route.nodes if n.component}
        touched = any(n in moved for n in owners) or any((route.id, k) in vias for k in range(len(route.nodes)))
        if not touched and not (route.avoid and (moved - owners)):
            continue
        anchors = []
        for k, node in enumerate(route.nodes):
            if node.kind == "via" and (route.id, k) in vias:
                node = type(node)("via", position=[float(c) for c in vias[(route.id, k)]])
            resolved = _resolve_node(route, k, node, components, points, {})
            if resolved.anchor is None:
                anchors = []
                break
            anchors.append(resolved.anchor)
        if len(anchors) < 2:
            continue
        rr = solved.routes.get(route.id) if solved is not None else None
        diameter = rr.diameter if rr is not None and rr.diameter > 0 else DEFAULT_ROUTE_DIAMETER
        if not touched:
            # only an obstacle moved: redraw when it is (or was) next to the route
            near = route.clearance + diameter / 2.0 + 1.0
            pts = [a.pos for a in anchors]
            if rr is not None and rr.path is not None:
                pts += [v for v, _n in rr.path.vertices]
            lo, hi = np.min(pts, axis=0) - near, np.max(pts, axis=0) + near
            if not any(
                _overlaps(lo, hi, box.lo, box.hi)
                for cid in moved - owners
                for box in (old_boxes.get(cid), new_boxes.get(cid))
                if box is not None
            ):
                continue
        radius = max(route.bend_radius, rr.required_bend if rr is not None else 0.0)
        min_radius = rr.required_bend if rr is not None else 0.0
        avoid = None
        if now and route.avoid:
            others = [o for o in now if o.component not in owners]
            if others:
                avoid = AvoidSpec(others, diameter / 2.0, route.clearance)
        try:
            path = preview_path(anchors, route.mode, radius, avoid, min_radius)
        except PathError:
            continue
        if not touched and not path.bad and _same_as_solved(path.points, rr, route.mode):
            continue  # an obstacle moved but the route did not need to change
        out[route.id] = path
    return out


def _same_as_solved(points: np.ndarray, rr, mode: str) -> bool:  # type: ignore[no-untyped-def]
    if rr is None or rr.path is None or mode == "spline":
        return False
    solved = [v for v, _n in rr.path.vertices]
    return len(solved) == len(points) and bool(np.allclose(np.array(solved), points, atol=1e-6))


def preview_routes(
    assembly: Assembly,
    poses: dict[str, np.ndarray] | None = None,
    vias: dict[tuple[str, int], np.ndarray] | None = None,
    solved: RoutingResult | None = None,
    points_of: PointsOf = _default_points,
    obstacles: list[Obstacle] | None = None,
    shape_of=None,  # type: ignore[no-untyped-def]
) -> dict[str, np.ndarray]:
    """route id -> centre-line polyline (n x 3) of every route the drag changes (see :func:`preview_paths`)."""
    paths = preview_paths(assembly, poses, vias, solved, points_of, obstacles, shape_of)
    return {route_id: path.points for route_id, path in paths.items()}
