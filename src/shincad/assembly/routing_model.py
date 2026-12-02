"""Electrical routing data stored in the assembly: routes (佈線) and wires (電線).

A :class:`Route` is the 3D routing sketch of a harness branch: an ordered list of nodes -- connector
CPoints, clip RPoints and free via points -- joined by an orthogonal, polyline or spline path. Nodes that
belong to a component are stored as (component id, feature id of the CPoint/RPoint in the part), so the
route follows the component when it moves. A :class:`WireAssignment` is one wire (or one core of a cable)
from a pin of one component to a pin of another; which routes it follows is decided by the shortest path
through the route network (see ``routing_solve``).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "DEFAULT_CLEARANCE",
    "NODE_KINDS",
    "ROUTE_MODES",
    "ROUTE_MODE_LABELS",
    "Route",
    "RouteNode",
    "Routing",
    "WireAssignment",
    "WireEnd",
]

NODE_KINDS = ("cpoint", "rpoint", "via")
ROUTE_MODES = ("orthogonal", "polyline", "spline")
ROUTE_MODE_LABELS = {"orthogonal": "正交", "polyline": "折線（手動）", "spline": "曲線"}
#: Default gap (mm) between the bundle surface and the components an orthogonal route keeps away from.
DEFAULT_CLEARANCE = 3.0


def _vec3(value: Any, what: str) -> list[float]:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 3
        or not all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in value)
    ):
        raise ValueError(f"{what}必須是 3 個數值 [x, y, z]")
    return [float(c) for c in value]


@dataclass
class RouteNode:
    """One point of a route. ``component``/``feature`` for cpoint and rpoint, ``position`` (world mm) for via."""

    kind: str
    component: str | None = None
    feature: str | None = None
    position: list[float] | None = None
    #: cpoint only: override of the CPoint's own stub length (mm); None keeps the part's value
    stub: float | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind}
        if self.component is not None:
            data["component"] = self.component
        if self.feature is not None:
            data["feature"] = self.feature
        if self.position is not None:
            data["position"] = list(self.position)
        if self.stub is not None:
            data["stub"] = self.stub
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "RouteNode":
        if not isinstance(d, dict):
            raise ValueError("佈線節點必須是物件")
        kind = d.get("kind")
        if kind not in NODE_KINDS:
            raise ValueError(f"佈線節點的種類 {kind!r} 不正確（可用：{'、'.join(NODE_KINDS)}）")
        component, feature = d.get("component"), d.get("feature")
        position = d.get("position")
        if kind == "via":
            position = _vec3(position, "經過點的 position")
        else:
            if not isinstance(component, str) or not isinstance(feature, str):
                raise ValueError("連接點／佈線點節點需要 component 與 feature")
            position = None
        stub = d.get("stub")
        return cls(kind, component, feature, position, None if stub is None else float(stub))

    def clone(self) -> "RouteNode":
        return RouteNode.from_dict(self.to_dict())


@dataclass
class Route:
    id: str
    name: str
    nodes: list[RouteNode] = field(default_factory=list)
    mode: str = "orthogonal"
    #: Fillet radius (mm) wanted at the corners; never smaller than the bend radius of the wires inside.
    bend_radius: float = 10.0
    #: Bundle diameter override (mm); 0 = computed from the wires.
    diameter: float = 0.0
    suppressed: bool = False
    #: 避開零組件: an orthogonal route searches a path around the components (not the ones it starts, ends or
    #: passes through), keeping ``clearance`` mm between the bundle surface and them.
    avoid: bool = True
    clearance: float = DEFAULT_CLEARANCE

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "nodes": [n.to_dict() for n in self.nodes],
            "mode": self.mode,
            "bend_radius": self.bend_radius,
            "diameter": self.diameter,
            "suppressed": self.suppressed,
        }
        if not self.avoid:
            data["avoid"] = False
        if self.clearance != DEFAULT_CLEARANCE:
            data["clearance"] = self.clearance
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Route":
        if not isinstance(d, dict):
            raise ValueError("佈線記錄必須是物件")
        for key in ("id", "name"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"佈線記錄缺少有效的 {key!r}")
        mode = d.get("mode", "orthogonal")
        if mode not in ROUTE_MODES:
            raise ValueError(f"佈線方式 {mode!r} 不正確（可用：{'、'.join(ROUTE_MODES)}）")
        nodes = d.get("nodes", [])
        if not isinstance(nodes, list):
            raise ValueError("佈線的 nodes 必須是清單")
        return cls(
            id=d["id"],
            name=d["name"],
            nodes=[RouteNode.from_dict(n) for n in nodes],
            mode=mode,
            bend_radius=float(d.get("bend_radius", 10.0)),
            diameter=float(d.get("diameter", 0.0)),
            suppressed=bool(d.get("suppressed", False)),
            avoid=bool(d.get("avoid", True)),
            clearance=max(0.0, float(d.get("clearance", DEFAULT_CLEARANCE))),
        )


@dataclass
class WireEnd:
    """One end of a wire: a pin of a component. ``cpoint`` (the CPoint feature's name or id) is only needed
    when several CPoints of the part carry a pin of that name."""

    component: str
    pin: str
    cpoint: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"component": self.component, "pin": self.pin}
        if self.cpoint:
            data["cpoint"] = self.cpoint
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "WireEnd":
        if not isinstance(d, dict) or not isinstance(d.get("component"), str) or not d.get("component"):
            raise ValueError("電線的端點需要 component")
        pin = d.get("pin")
        if not isinstance(pin, str) or not pin.strip():
            raise ValueError("電線的端點需要 pin（腳位名稱）")
        return cls(d["component"], pin.strip(), str(d.get("cpoint", "") or ""))


@dataclass
class WireAssignment:
    id: str
    number: str
    spec: str
    color: str
    #: Outer diameter (mm) -- of the wire, or of the whole cable for a core of a cable.
    diameter: float
    #: Smallest bend radius (mm) the wire tolerates.
    bend_radius: float
    start: WireEnd
    end: WireEnd
    #: Cable group id ("" for a single wire): the cores of one cable share the diameter and the path.
    cable: str = ""
    #: Extra length in percent for this wire; None = the assembly's setting.
    extra_pct: float | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "number": self.number,
            "spec": self.spec,
            "color": self.color,
            "diameter": self.diameter,
            "bend_radius": self.bend_radius,
            "start": self.start.to_dict(),
            "end": self.end.to_dict(),
        }
        if self.cable:
            data["cable"] = self.cable
        if self.extra_pct is not None:
            data["extra_pct"] = self.extra_pct
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "WireAssignment":
        if not isinstance(d, dict):
            raise ValueError("電線記錄必須是物件")
        for key in ("id", "number"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"電線記錄缺少有效的 {key!r}")
        extra = d.get("extra_pct")
        return cls(
            id=d["id"],
            number=d["number"],
            spec=str(d.get("spec", "") or ""),
            color=str(d.get("color", "") or ""),
            diameter=float(d.get("diameter", 0.0)),
            bend_radius=float(d.get("bend_radius", 0.0)),
            start=WireEnd.from_dict(d.get("start")),
            end=WireEnd.from_dict(d.get("end")),
            cable=str(d.get("cable", "") or ""),
            extra_pct=None if extra is None else float(extra),
        )


@dataclass
class Routing:
    """Everything electrical in one assembly."""

    routes: list[Route] = field(default_factory=list)
    wires: list[WireAssignment] = field(default_factory=list)
    #: Extra wire length in percent (slack, strip allowance) added to every 3D path length.
    extra_pct: float = 0.0

    def route(self, route_id: str) -> Route:
        for r in self.routes:
            if r.id == route_id:
                return r
        raise KeyError(f"找不到佈線 '{route_id}'")

    def wire(self, wire_id: str) -> WireAssignment:
        for w in self.wires:
            if w.id == wire_id:
                return w
        raise KeyError(f"找不到電線 '{wire_id}'")

    def is_empty(self) -> bool:
        return not self.routes and not self.wires

    def to_dict(self) -> dict[str, Any]:
        return {
            "routes": [r.to_dict() for r in self.routes],
            "wires": [w.to_dict() for w in self.wires],
            "extra_pct": self.extra_pct,
        }

    @classmethod
    def from_assembly_dict(cls, d: dict[str, Any]) -> "Routing":
        routes = d.get("routes", [])
        wires = d.get("wires", [])
        if not isinstance(routes, list) or not isinstance(wires, list):
            raise ValueError("組合件的 routes 與 wires 必須是清單")
        return cls(
            routes=[Route.from_dict(r) for r in routes],
            wires=[WireAssignment.from_dict(w) for w in wires],
            extra_pct=float(d.get("extra_pct", 0.0)),
        )

    def clone(self) -> "Routing":
        return Routing.from_assembly_dict(copy.deepcopy(self.to_dict()))
