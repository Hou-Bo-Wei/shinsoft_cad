"""Solve the electrical routing of an assembly: node positions, route paths, wire paths and lengths.

``solve_routing`` is pure: it takes the :class:`Assembly` (component poses included) and returns a
:class:`RoutingResult`. The rebuild hook runs it after the mates are solved, so routes and wires follow
their components. Steps:

1. resolve every route node to world coordinates (CPoint/RPoint of a component's part, or a via point);
2. build the *route network* -- nodes are CPoints, RPoints and via points (vias of different routes within
   ``JOIN_TOLERANCE`` of each other are one junction), edges are the pieces between consecutive route nodes;
3. every wire takes the shortest path through the network from its start CPoint to its end CPoint;
4. every route is laid out with a fillet radius of at least the largest bend radius of the wires inside it;
5. wire lengths are read off the laid-out paths; bundle diameters and clip fits are checked.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from shincad.assembly import poses as P
from shincad.assembly.library import PartPoint, library
from shincad.assembly.routing_avoid import AvoidSpec, Obstacle, component_obstacles
from shincad.assembly.model import Assembly, Component
from shincad.assembly.routing_model import Route, WireAssignment, WireEnd
from shincad.assembly.routing_path import Anchor, PathError, PathResult, layout_route

__all__ = [
    "JOIN_TOLERANCE",
    "PACKING_FACTOR",
    "ResolvedNode",
    "RouteResult",
    "RoutingResult",
    "WireResult",
    "bundle_diameter",
    "find_cpoint",
    "get_routing_result",
    "install_hook",
    "solve_routing",
    "world_point",
]

JOIN_TOLERANCE = 0.5  # mm: via points closer than this are one junction
PACKING_FACTOR = 0.75  # share of the bundle's cross-section that the wires fill
DEFAULT_ROUTE_DIAMETER = 2.0  # mm, a route with no wires yet

PointsOf = Callable[[Component], tuple[PartPoint, ...]]
ObstaclesOf = Callable[[Assembly], list[Obstacle]]
Key = tuple


def _default_points(component: Component) -> tuple[PartPoint, ...]:
    return library.routing_points(component.part_path)


def bundle_diameter(diameters: list[float], packing: float = PACKING_FACTOR) -> float:
    """Outer diameter of a bundle of round wires: one wire is itself; more fill ``packing`` of the circle."""
    if not diameters:
        return 0.0
    if len(diameters) == 1:
        return diameters[0]
    return max(max(diameters), math.sqrt(sum(d * d for d in diameters) / packing))


def world_point(component: Component, point: PartPoint) -> tuple[np.ndarray, np.ndarray]:
    """(position, direction) of a part's routing point in assembly coordinates."""
    pose = P.from_list(component.transform)
    rot, offset = pose[:3, :3], pose[:3, 3]
    position = rot @ np.array(point.origin) + offset
    direction = rot @ np.array(point.direction)
    return position, direction / (np.linalg.norm(direction) or 1.0)


def find_cpoint(
    component: Component, points: tuple[PartPoint, ...], end: WireEnd
) -> tuple[PartPoint | None, str]:
    """The CPoint of ``component`` that carries ``end.pin``; (None, zh-TW reason) when there is none."""
    cpoints = [p for p in points if p.kind == "cpoint"]
    if not cpoints:
        return None, f"零組件「{component.name}」的零件沒有連接點（請先在零件中加入「連接點」特徵）"
    if end.cpoint:
        cpoints = [p for p in cpoints if p.id == end.cpoint or p.name == end.cpoint]
        if not cpoints:
            return None, f"零組件「{component.name}」沒有名為「{end.cpoint}」的連接點"
    matches = [p for p in cpoints if end.pin in p.pins]
    if not matches:
        known = "、".join(pin for p in cpoints for pin in p.pins)
        return None, f"零組件「{component.name}」沒有腳位「{end.pin}」（現有腳位：{known or '無'}）"
    if len(matches) > 1:
        names = "、".join(p.name for p in matches)
        return None, f"腳位「{end.pin}」在零組件「{component.name}」的多個連接點上都有（{names}），請指定連接點"
    return matches[0], ""


@dataclass
class ResolvedNode:
    key: Key
    kind: str
    label: str
    anchor: Anchor | None = None
    error: str = ""
    #: rpoint: inner diameter of the clip (mm)
    inner_diameter: float = 0.0
    component: str | None = None


@dataclass
class RouteResult:
    route: Route
    nodes: list[ResolvedNode] = field(default_factory=list)
    path: PathResult | None = None
    error: str = ""
    #: largest bend radius required by the wires inside (mm)
    required_bend: float = 0.0
    #: fillet radius the layout was asked for
    radius: float = 0.0
    #: body diameter (mm)
    diameter: float = 0.0
    #: bundle diameter of each piece (piece i joins node i and i+1)
    piece_diameters: list[float] = field(default_factory=list)
    #: wire ids per piece
    piece_wires: list[list[str]] = field(default_factory=list)
    #: zh-TW notes that are not errors (e.g. no way around a component was found)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.error and self.path is not None

    def piece_length(self, i: int) -> float | None:
        if self.path is None:
            return None
        return abs(self.path.node_s[i + 1] - self.path.node_s[i])


@dataclass
class WireResult:
    wire: WireAssignment
    #: (route id, from node index, to node index) in travel order
    pieces: list[tuple[str, int, int]] = field(default_factory=list)
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    raw_length: float = 0.0
    length: float = 0.0
    start_label: str = ""
    end_label: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


@dataclass
class RoutingResult:
    routes: dict[str, RouteResult] = field(default_factory=dict)
    wires: dict[str, WireResult] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)
    #: junction key -> world position (for the network / flatten output)
    positions: dict[Key, np.ndarray] = field(default_factory=dict)
    labels: dict[Key, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.messages


def get_routing_result(document: Any) -> RoutingResult:
    result = document.runtime.get("routing")
    return result if isinstance(result, RoutingResult) else RoutingResult()


# ---------------------------------------------------------------------------


class _Net:
    """Adjacency of the route network."""

    def __init__(self) -> None:
        self.adjacent: dict[Key, list[tuple[Key, float, str, int, int]]] = {}

    def add(self, a: Key, b: Key, weight: float, route_id: str, i: int, j: int) -> None:
        self.adjacent.setdefault(a, []).append((b, weight, route_id, i, j))
        self.adjacent.setdefault(b, []).append((a, weight, route_id, j, i))

    def shortest(self, start: Key, goal: Key) -> list[tuple[str, int, int]] | None:
        if start == goal:
            return []
        best: dict[Key, float] = {start: 0.0}
        came: dict[Key, tuple[Key, str, int, int]] = {}
        queue: list[tuple[float, int, Key]] = [(0.0, 0, start)]
        counter = 0
        while queue:
            cost, _, key = heapq.heappop(queue)
            if key == goal:
                break
            if cost > best.get(key, math.inf):
                continue
            for other, weight, route_id, i, j in self.adjacent.get(key, ()):
                total = cost + weight
                if total < best.get(other, math.inf) - 1e-9:
                    best[other] = total
                    came[other] = (key, route_id, i, j)
                    counter += 1
                    heapq.heappush(queue, (total, counter, other))
        if goal not in came:
            return None
        pieces: list[tuple[str, int, int]] = []
        key = goal
        while key != start:
            previous, route_id, i, j = came[key]
            pieces.append((route_id, i, j))
            key = previous
        pieces.reverse()
        return pieces


def _cluster_vias(routes: list[Route]) -> dict[tuple[str, int], int]:
    """(route id, node index) of every via -> junction number (vias within the tolerance share one)."""
    clusters: list[np.ndarray] = []
    out: dict[tuple[str, int], int] = {}
    for route in routes:
        for k, node in enumerate(route.nodes):
            if node.kind != "via" or node.position is None:
                continue
            pos = np.array(node.position)
            for number, center in enumerate(clusters):
                if float(np.linalg.norm(center - pos)) <= JOIN_TOLERANCE:
                    out[(route.id, k)] = number
                    break
            else:
                clusters.append(pos)
                out[(route.id, k)] = len(clusters) - 1
    return out


def solve_routing(
    assembly: Assembly, points_of: PointsOf = _default_points, obstacles_of: ObstaclesOf | None = None
) -> RoutingResult:
    """Solve every route and wire. ``obstacles_of(assembly)`` lists the boxes orthogonal routes keep away from."""
    routing = assembly.routing
    result = RoutingResult()
    if routing.is_empty():
        return result
    components = {c.id: c for c in assembly.components}
    points_cache: dict[str, tuple[PartPoint, ...]] = {}

    def points(component: Component) -> tuple[PartPoint, ...]:
        if component.id not in points_cache:
            points_cache[component.id] = points_of(component)
        return points_cache[component.id]

    active_routes = [r for r in routing.routes if not r.suppressed]
    via_numbers = _cluster_vias(active_routes)

    # 1. nodes
    for route in routing.routes:
        rr = RouteResult(route)
        result.routes[route.id] = rr
        for k, node in enumerate(route.nodes):
            rr.nodes.append(_resolve_node(route, k, node, components, points, via_numbers))
        for rn in rr.nodes:
            if rn.anchor is not None:
                result.positions[rn.key] = rn.anchor.pos
                result.labels.setdefault(rn.key, rn.label)
        errors = [rn.error for rn in rr.nodes if rn.error]
        if route.suppressed:
            rr.error = ""
        elif errors:
            rr.error = errors[0]
        elif len(route.nodes) < 2:
            rr.error = "佈線至少需要兩個節點"

    # 2. network
    net = _Net()
    for route in active_routes:
        rr = result.routes[route.id]
        if rr.error:
            continue
        for i in range(len(rr.nodes) - 1):
            a, b = rr.nodes[i].anchor, rr.nodes[i + 1].anchor
            assert a is not None and b is not None
            delta = np.abs(b.pos - a.pos)
            weight = float(delta.sum()) if route.mode == "orthogonal" else float(np.linalg.norm(delta))
            net.add(rr.nodes[i].key, rr.nodes[i + 1].key, max(weight, 1e-6), route.id, i, i + 1)

    # 3. wires through the network
    for wire in routing.wires:
        wr = WireResult(wire)
        result.wires[wire.id] = wr
        _route_wire(assembly, wire, wr, components, points, net, result)

    # 4. bend radius and bundle diameters
    _collect_pieces(result)
    obstacle_cache: list[list[Obstacle]] = []

    def obstacles() -> list[Obstacle]:
        if not obstacle_cache:
            obstacle_cache.append((obstacles_of or component_obstacles)(assembly))
        return obstacle_cache[0]

    for route in active_routes:
        rr = result.routes[route.id]
        if rr.error:
            continue
        users = {wid for ids in rr.piece_wires for wid in ids}
        rr.required_bend = max((result.wires[w].wire.bend_radius for w in users), default=0.0)
        rr.radius = max(route.bend_radius, rr.required_bend)
        anchors = [rn.anchor for rn in rr.nodes]
        avoid = None
        if route.avoid and route.mode == "orthogonal":
            owners = {n.component for n in route.nodes if n.component}
            others = [o for o in obstacles() if o.component not in owners]
            if others:
                avoid = AvoidSpec(others, _estimated_diameter(result, rr) / 2.0, route.clearance)
        try:
            rr.path = layout_route(
                [a for a in anchors if a is not None], route.mode, rr.radius, rr.required_bend, avoid
            )
            rr.warnings = list(rr.path.warnings)
        except PathError as exc:
            rr.error = str(exc)
    for route in active_routes:
        rr = result.routes[route.id]
        if rr.error:
            result.messages.append(f"佈線「{route.name}」：{rr.error}")
        for text in rr.warnings:
            result.messages.append(f"佈線「{route.name}」：{text}")

    # 5. lengths and checks
    for wire in routing.wires:
        wr = result.wires[wire.id]
        if wr.error:
            continue
        total = 0.0
        for route_id, i, j in wr.pieces:
            rr = result.routes[route_id]
            if rr.path is None:
                wr.error = f"經過的佈線「{rr.route.name}」有問題：{rr.error}"
                break
            total += abs(rr.path.node_s[j] - rr.path.node_s[i])
        else:
            extra = wire.extra_pct if wire.extra_pct is not None else routing.extra_pct
            wr.raw_length = total
            wr.length = total * (1.0 + extra / 100.0)
    _diameters(result, routing.wires)
    for wire in routing.wires:
        wr = result.wires[wire.id]
        if wr.error:
            result.messages.append(f"電線「{wire.number}」：{wr.error}")
        for text in wr.warnings:
            result.messages.append(f"電線「{wire.number}」：{text}")
    return result


def _resolve_node(
    route: Route, k: int, node: Any, components: dict[str, Component],
    points: Callable[[Component], tuple[PartPoint, ...]], via_numbers: dict[tuple[str, int], int],
) -> ResolvedNode:
    if node.kind == "via":
        number = via_numbers.get((route.id, k), -1)
        return ResolvedNode(
            ("via", number if number >= 0 else (route.id, k)), "via", f"經過點",
            Anchor("via", np.array(node.position, dtype=float), label=f"{route.name} 經過點 {k + 1}"),
        )
    component = components.get(node.component or "")
    label = f"{node.kind}:{node.component}.{node.feature}"
    key: Key = ("cp" if node.kind == "cpoint" else "rp", node.component, node.feature)
    if component is None:
        return ResolvedNode(key, node.kind, label, error=f"佈線的第 {k + 1} 個節點所屬的零組件已不存在")
    if component.suppressed:
        return ResolvedNode(key, node.kind, label, error=f"零組件「{component.name}」已被抑制，佈線無法連到它")
    point = next((p for p in points(component) if p.id == node.feature and p.kind == node.kind), None)
    name = f"{component.name}.{point.name}" if point is not None else label
    if point is None:
        kind_text = "連接點" if node.kind == "cpoint" else "佈線點"
        return ResolvedNode(
            key, node.kind, name,
            error=f"零組件「{component.name}」的零件已找不到佈線用的{kind_text}（特徵 {node.feature}），請重新選取",
        )
    pos, direction = world_point(component, point)
    stub = node.stub if node.stub is not None else point.stub
    anchor = Anchor(node.kind, pos, direction, stub if node.kind == "cpoint" else 0.0, label=name)
    return ResolvedNode(key, node.kind, name, anchor, inner_diameter=point.inner_diameter, component=component.id)


def _end_node(
    assembly: Assembly, end: WireEnd, components: dict[str, Component],
    points: Callable[[Component], tuple[PartPoint, ...]],
) -> tuple[Key | None, str, str]:
    """(network key, label, error) of a wire end."""
    component = components.get(end.component)
    if component is None:
        return None, end.component, f"零組件 '{end.component}' 不存在"
    label = f"{component.name}.{end.pin}"
    if component.suppressed:
        return None, label, f"零組件「{component.name}」已被抑制"
    point, reason = find_cpoint(component, points(component), end)
    if point is None:
        return None, label, reason
    return ("cp", component.id, point.id), label, ""


def _route_wire(
    assembly: Assembly, wire: WireAssignment, wr: WireResult, components: dict[str, Component],
    points: Callable[[Component], tuple[PartPoint, ...]], net: _Net, result: RoutingResult,
) -> None:
    start, wr.start_label, error = _end_node(assembly, wire.start, components, points)
    if error:
        wr.error = error
        return
    end, wr.end_label, error = _end_node(assembly, wire.end, components, points)
    if error:
        wr.error = error
        return
    assert start is not None and end is not None
    if start == end:
        wr.error = "電線的兩端是同一個連接點"
        return
    for key, label in ((start, wr.start_label), (end, wr.end_label)):
        if key not in net.adjacent:
            point_name = result.labels.get(key, label)
            wr.error = f"{label} 所在的連接點（{point_name}）還沒有佈線，請先從它開始佈線"
            return
    pieces = net.shortest(start, end)
    if pieces is None:
        wr.error = f"從 {wr.start_label} 到 {wr.end_label} 在現有的佈線網路中找不到連通的路徑（兩者沒有連在同一個佈線網路上）"
        return
    wr.pieces = pieces


def _collect_pieces(result: RoutingResult) -> None:
    """Which wires cross each route piece. Cores of one cable travel together."""
    for rr in result.routes.values():
        count = max(len(rr.nodes) - 1, 0)
        rr.piece_wires = [[] for _ in range(count)]
        rr.piece_diameters = [0.0] * count
    for wid, wr in result.wires.items():
        if wr.error:
            continue
        for route_id, i, j in wr.pieces:
            result.routes[route_id].piece_wires[min(i, j)].append(wid)


def _wire_diameters(result: RoutingResult, wire_ids: list[str]) -> list[float]:
    diameters: list[float] = []
    seen_cables: set[str] = set()
    for wid in wire_ids:
        wire = result.wires[wid].wire
        if wire.cable:
            if wire.cable in seen_cables:
                continue
            seen_cables.add(wire.cable)
        diameters.append(wire.diameter)
    return diameters


def _estimated_diameter(result: RoutingResult, rr: RouteResult) -> float:
    """Bundle diameter of a route before it is laid out (the same rule ``_diameters`` applies afterwards)."""
    if rr.route.diameter > 0:
        return rr.route.diameter
    biggest = max((bundle_diameter(_wire_diameters(result, ids)) for ids in rr.piece_wires), default=0.0)
    return biggest or DEFAULT_ROUTE_DIAMETER


def _diameters(result: RoutingResult, wires: list[WireAssignment]) -> None:
    for rr in result.routes.values():
        if rr.error and rr.path is None:
            continue
        for i, ids in enumerate(rr.piece_wires):
            rr.piece_diameters[i] = bundle_diameter(_wire_diameters(result, ids))
        biggest = max(rr.piece_diameters, default=0.0)
        rr.diameter = rr.route.diameter if rr.route.diameter > 0 else (biggest or DEFAULT_ROUTE_DIAMETER)
        for k, node in enumerate(rr.nodes):
            if node.kind != "rpoint" or node.inner_diameter <= 0:
                continue
            touching: list[str] = []
            for i in (k - 1, k):
                if 0 <= i < len(rr.piece_wires):
                    touching.extend(w for w in rr.piece_wires[i] if w not in touching)
            if not touching:
                continue
            bundle = bundle_diameter(_wire_diameters(result, touching))
            if bundle > node.inner_diameter + 1e-9:
                biggest_wire = max(touching, key=lambda w: result.wires[w].wire.diameter)
                text = (
                    f"穿過線夾「{node.label}」的線束外徑 {bundle:.2f} mm 大於線夾內徑 {node.inner_diameter:.2f} mm"
                    f"（最粗的電線外徑 {result.wires[biggest_wire].wire.diameter:.2f} mm）"
                )
                for wid in touching:
                    if text not in result.wires[wid].warnings:
                        result.wires[wid].warnings.append(text)


# ---------------------------------------------------------------------------
# rebuild hook


def solve_document(document: Any) -> RoutingResult | None:
    if document.assembly_data is None:
        document.runtime.pop("routing", None)
        return None
    try:
        assembly = Assembly.from_dict(document.assembly_data)
    except ValueError:
        document.runtime.pop("routing", None)
        return None
    result = solve_routing(assembly)
    document.runtime["routing"] = result
    if result.messages:
        warnings = document.runtime.setdefault("warnings", [])
        warnings.extend(result.messages)
    return result


def _hook(document: Any) -> None:
    if document.assembly_data is not None or "routing" in document.runtime:
        solve_document(document)


def install_hook() -> None:
    """Run the routing solver after the mate solver on every ``Document.rebuild_all`` (idempotent)."""
    import shincad.assembly.problem  # noqa: F401  (registers the mate solver hook first)
    from shincad.core.document import Document

    if _hook not in Document.rebuild_hooks:
        Document.rebuild_hooks.append(_hook)
