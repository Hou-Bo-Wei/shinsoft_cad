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
from shincad.assembly.routing_avoid import AvoidSpec, Obstacle
from shincad.assembly.routing_path import PathError, preview_polyline
from shincad.assembly.routing_solve import (
    DEFAULT_ROUTE_DIAMETER,
    PointsOf,
    RoutingResult,
    _default_points,
    _resolve_node,
)

__all__ = ["preview_routes"]

_SAME_POSE = 1e-9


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


def preview_routes(
    assembly: Assembly,
    poses: dict[str, np.ndarray] | None = None,
    vias: dict[tuple[str, int], np.ndarray] | None = None,
    solved: RoutingResult | None = None,
    points_of: PointsOf = _default_points,
    obstacles: list[Obstacle] | None = None,
) -> dict[str, np.ndarray]:
    """route id -> centre-line polyline (n x 3) of every route that the moved components or vias change.

    ``poses``: component id -> solved 4x4 pose being shown; ``vias``: (route id, node index) -> new position of
    a via point; ``solved``: the last full solve (its bend radii give the stub lengths a realistic size).
    ``obstacles``: world boxes of the components; orthogonal routes with 避開零組件 on go around them (as at the
    full solve, but with the obstacles where they were solved). Routes with a problem (missing point, a CPoint in
    the middle) are left out.
    """
    poses = poses or {}
    vias = vias or {}
    components, moved = _moved_components(assembly, poses)
    cache: dict[str, tuple] = {}

    def points(component: Component) -> tuple:
        if component.id not in cache:
            cache[component.id] = points_of(component)
        return cache[component.id]

    out: dict[str, np.ndarray] = {}
    for route in assembly.routing.routes:
        if route.suppressed or len(route.nodes) < 2:
            continue
        touched = any(n.component in moved for n in route.nodes if n.component) or any(
            (route.id, k) in vias for k in range(len(route.nodes))
        )
        if not touched:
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
        radius = max(route.bend_radius, rr.required_bend if rr is not None else 0.0)
        avoid = None
        if obstacles and route.avoid and route.mode == "orthogonal":
            owners = {n.component for n in route.nodes if n.component}
            others = [o for o in obstacles if o.component not in owners]
            if others:
                diameter = rr.diameter if rr is not None and rr.diameter > 0 else DEFAULT_ROUTE_DIAMETER
                avoid = AvoidSpec(others, diameter / 2.0, route.clearance)
        try:
            out[route.id] = preview_polyline(anchors, route.mode, radius, avoid)
        except PathError:
            continue
    return out
