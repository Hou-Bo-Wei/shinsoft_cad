"""Electrical routing commands (佈線): routes, wires, from/to lists and outputs.

Undoable, schema-validated, shared by the GUI and the AI assistant (all flagged ``assembly_only``). Every
command that changes a route or a wire solves the routing afterwards and fails -- restoring the document --
with a clear zh-TW message when the result is not buildable: a bend radius that does not fit, a pin that is
not on any route, a wire bundle that does not fit through a clip.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from shincad.assembly.library import PartPoint, library
from shincad.assembly.model import Assembly, Component, get_assembly, set_assembly
from shincad.assembly.routing_model import (
    DEFAULT_CLEARANCE,
    ROUTE_MODES,
    Route,
    RouteNode,
    WireAssignment,
    WireEnd,
)
from shincad.assembly.routing_outputs import (
    flatten_harness_dxf,
    fromto_csv,
    parse_fromto_csv,
    wire_list_csv,
    wire_rows,
    write_text,
)
from shincad.assembly.routing_solve import RoutingResult, install_hook, solve_routing, world_point
from shincad.assembly.routing_wires import WireLibrary, WireSpec
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["drop_component", "register_routing_commands"]

_VECTOR3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
_ROUTE_ID = {"type": "string", "description": "佈線 id（例如 route1）"}
_WIRE_ID = {"type": "string", "description": "電線 id（例如 wire1）"}


# ---------------------------------------------------------------------------
# helpers


def _assembly(document: "Document") -> Assembly:
    try:
        return get_assembly(document)
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _commit(document: "Document", assembly: Assembly) -> None:
    set_assembly(document, assembly)


def _find_component(assembly: Assembly, ref: str) -> Component:
    for component in assembly.components:
        if component.id == ref:
            return component
    named = [c for c in assembly.components if c.name == ref]
    if len(named) == 1:
        return named[0]
    if len(named) > 1:
        raise CommandError(f"有多個零組件叫「{ref}」，請改用零組件 id")
    raise CommandError(f"找不到零組件「{ref}」（可用：{'、'.join(c.name for c in assembly.components) or '無'}）")


def _find_route(assembly: Assembly, route_id: str) -> Route:
    try:
        return assembly.routing.route(route_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None


def _find_wire(assembly: Assembly, wire_id: str) -> WireAssignment:
    try:
        return assembly.routing.wire(wire_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None


def _points(component: Component) -> tuple[PartPoint, ...]:
    return library.routing_points(component.part_path)


def _wire_library() -> WireLibrary:
    try:
        return WireLibrary.load()
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _node_from_spec(assembly: Assembly, spec: dict) -> RouteNode:
    kind = spec["kind"]
    if kind == "via":
        position = spec.get("position")
        if position is None:
            raise CommandError("經過點（via）需要 position [x, y, z]")
        return RouteNode("via", position=[float(c) for c in position])
    if not spec.get("component"):
        raise CommandError(f"{'連接點' if kind == 'cpoint' else '佈線點'}節點需要 component（零組件）")
    component = _find_component(assembly, spec["component"])
    candidates = [p for p in _points(component) if p.kind == kind]
    label = "連接點" if kind == "cpoint" else "佈線點"
    if not candidates:
        raise CommandError(
            f"零組件「{component.name}」的零件沒有{label}（請先在零件中加入「{label}」特徵，或改用內建的電氣零件）"
        )
    wanted = spec.get("point")
    if wanted:
        chosen = [p for p in candidates if p.id == wanted or p.name == wanted]
        if not chosen:
            names = "、".join(p.name for p in candidates)
            raise CommandError(f"零組件「{component.name}」沒有名為「{wanted}」的{label}（可用：{names}）")
        if len(chosen) > 1:
            raise CommandError(f"零組件「{component.name}」有多個{label}叫「{wanted}」，請改用特徵 id")
        point = chosen[0]
    elif len(candidates) == 1:
        point = candidates[0]
    else:
        names = "、".join(p.name for p in candidates)
        raise CommandError(f"零組件「{component.name}」有多個{label}（{names}），請用 point 指定")
    stub = spec.get("stub")
    return RouteNode(kind, component.id, point.id, stub=None if stub is None else float(stub))


def _node_text(assembly: Assembly, node: RouteNode) -> str:
    if node.kind == "via":
        assert node.position is not None
        return "經過點 (" + ", ".join(f"{c:.1f}" for c in node.position) + ")"
    try:
        component = assembly.component(node.component or "")
    except KeyError:
        return f"{node.kind}:{node.feature}"
    point = next((p for p in _points(component) if p.id == node.feature), None)
    return f"{component.name}.{point.name if point else node.feature}"


def _solve(assembly: Assembly) -> RoutingResult:
    return solve_routing(assembly)


def _check_routes(result: RoutingResult, route_ids: list[str]) -> None:
    for route_id in route_ids:
        rr = result.routes.get(route_id)
        if rr is not None and rr.error:
            raise CommandError(f"佈線「{rr.route.name}」：{rr.error}")


def _check_wires(result: RoutingResult, wire_ids: list[str]) -> None:
    for wire_id in wire_ids:
        wr = result.wires.get(wire_id)
        if wr is None:
            continue
        if wr.error:
            raise CommandError(f"電線「{wr.wire.number}」：{wr.error}")
        if wr.warnings:
            raise CommandError(f"電線「{wr.wire.number}」：{wr.warnings[0]}")


def _wire_routes(result: RoutingResult, wire_ids: list[str]) -> list[str]:
    out: list[str] = []
    for wire_id in wire_ids:
        wr = result.wires.get(wire_id)
        if wr is not None:
            out.extend(r for r, _i, _j in wr.pieces if r not in out)
    return out


def _next_number(assembly: Assembly, stem: str = "W") -> str:
    used = {w.number for w in assembly.routing.wires}
    n = 1
    while f"{stem}{n}" in used:
        n += 1
    return f"{stem}{n}"


def _next_route_name(assembly: Assembly) -> str:
    used = {r.name for r in assembly.routing.routes}
    n = 1
    while f"佈線{n}" in used:
        n += 1
    return f"佈線{n}"


def drop_component(assembly: Assembly) -> None:
    """Remove routing data that points at components that no longer exist (call after deleting one)."""
    alive = {c.id for c in assembly.components}
    routing = assembly.routing
    routing.wires = [w for w in routing.wires if w.start.component in alive and w.end.component in alive]
    kept: list[Route] = []
    for route in routing.routes:
        route.nodes = [n for n in route.nodes if n.kind == "via" or n.component in alive]
        if len(route.nodes) >= 2:
            kept.append(route)
    routing.routes = kept


# ---------------------------------------------------------------------------
# route commands


def _cmd_route_create(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    nodes = [_node_from_spec(assembly, spec) for spec in params["nodes"]]
    name = (params.get("name") or "").strip() or _next_route_name(assembly)
    if any(r.name == name for r in assembly.routing.routes):
        raise CommandError(f"已有名為「{name}」的佈線")
    route = Route(
        id=document.new_id("route"), name=name, nodes=nodes, mode=params["mode"],
        bend_radius=float(params["bend_radius"]), diameter=float(params["diameter"]),
        avoid=bool(params.get("avoid", True)), clearance=float(params.get("clearance", DEFAULT_CLEARANCE)),
    )
    assembly.routing.routes.append(route)
    result = _solve(assembly)
    _check_routes(result, [route.id])
    _commit(document, assembly)
    rr = result.routes[route.id]
    assert rr.path is not None
    return {
        "route_id": route.id,
        "name": route.name,
        "length": round(rr.path.length, 2),
        "diameter": round(rr.diameter, 3),
        "min_bend_radius": None if math.isinf(rr.path.min_radius) else round(rr.path.min_radius, 2),
        "warnings": list(rr.warnings),
    }


def _cmd_route_edit(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    route = _find_route(assembly, params["route_id"])
    if "name" in params:
        name = params["name"].strip()
        if not name:
            raise CommandError("佈線名稱不可只有空白")
        if any(r.name == name and r.id != route.id for r in assembly.routing.routes):
            raise CommandError(f"已有名為「{name}」的佈線")
        route.name = name
    if "nodes" in params:
        route.nodes = [_node_from_spec(assembly, spec) for spec in params["nodes"]]
    for key in ("mode", "bend_radius", "diameter", "clearance"):
        if key in params:
            setattr(route, key, params[key] if key == "mode" else float(params[key]))
    if "avoid" in params:
        route.avoid = bool(params["avoid"])
    return _finish_route_change(document, assembly, route)


def _finish_route_change(document: "Document", assembly: Assembly, route: Route) -> dict:
    result = _solve(assembly)
    affected = [route.id]
    wire_ids = [wid for wid, wr in result.wires.items() if any(p[0] == route.id for p in wr.pieces)]
    _check_routes(result, affected)
    _check_wires(result, wire_ids)
    _commit(document, assembly)
    rr = result.routes[route.id]
    return {
        "route_id": route.id,
        "length": None if rr.path is None else round(rr.path.length, 2),
        "diameter": round(rr.diameter, 3),
        "warnings": list(rr.warnings),
    }


def _cmd_route_delete(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    route = _find_route(assembly, params["route_id"])
    assembly.routing.routes.remove(route)
    _commit(document, assembly)
    return {"deleted": route.name}


def _cmd_route_suppress(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    route = _find_route(assembly, params["route_id"])
    route.suppressed = params["suppressed"]
    _commit(document, assembly)
    return {"route_id": route.id, "suppressed": route.suppressed}


def _nearest_slot(assembly: Assembly, route: Route, position: np.ndarray) -> int:
    """Index at which a point at ``position`` fits best in the route's node order."""
    result = _solve(assembly)
    rr = result.routes.get(route.id)
    anchors = [n.anchor.pos for n in rr.nodes if n.anchor is not None] if rr is not None else []
    if len(anchors) != len(route.nodes) or len(anchors) < 2:
        return len(route.nodes) - 1
    best, slot = math.inf, len(route.nodes) - 1
    for i in range(len(anchors) - 1):
        a, b = anchors[i], anchors[i + 1]
        ab = b - a
        t = 0.0 if float(ab @ ab) < 1e-12 else max(0.0, min(1.0, float((position - a) @ ab) / float(ab @ ab)))
        distance = float(np.linalg.norm(position - (a + ab * t)))
        if distance < best:
            best, slot = distance, i + 1
    return slot


def _cmd_route_add_via(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    route = _find_route(assembly, params["route_id"])
    position = np.array([float(c) for c in params["position"]])
    index = params.get("index")
    if index is None:
        index = _nearest_slot(assembly, route, position)
    if not 1 <= index <= len(route.nodes) - 1:
        raise CommandError(f"插入位置 {index} 不正確（必須介於 1 與 {len(route.nodes) - 1}，起點與終點之間）")
    route.nodes.insert(index, RouteNode("via", position=[float(c) for c in position]))
    out = _finish_route_change(document, assembly, route)
    out["index"] = index
    return out


def _cmd_route_move_via(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    route = _find_route(assembly, params["route_id"])
    index = params["index"]
    if not 0 <= index < len(route.nodes):
        raise CommandError(f"節點編號 {index} 超出範圍（0～{len(route.nodes) - 1}）")
    node = route.nodes[index]
    if node.kind != "via":
        raise CommandError("只有經過點可以移動；連接點與佈線點跟著零組件走（移動零組件即可）")
    node.position = [float(c) for c in params["position"]]
    return _finish_route_change(document, assembly, route)


def _cmd_route_remove_node(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    route = _find_route(assembly, params["route_id"])
    index = params["index"]
    if not 0 <= index < len(route.nodes):
        raise CommandError(f"節點編號 {index} 超出範圍（0～{len(route.nodes) - 1}）")
    if route.nodes[index].kind == "cpoint":
        raise CommandError("不能移除連接點節點（要換掉端點請用 route_edit 重設 nodes，或刪除這條佈線）")
    if len(route.nodes) <= 2:
        raise CommandError("佈線至少要有兩個節點")
    del route.nodes[index]
    return _finish_route_change(document, assembly, route)


# ---------------------------------------------------------------------------
# wires


def _end_from(assembly: Assembly, spec: dict, pin: str) -> WireEnd:
    component = _find_component(assembly, spec["component"])
    return WireEnd(component.id, pin, str(spec.get("cpoint", "") or ""))


def _make_wires(
    document: "Document", assembly: Assembly, lib_spec: WireSpec, start: dict, end: dict,
    number: str | None, color: str | None, extra_pct: float | None,
) -> list[WireAssignment]:
    new: list[WireAssignment] = []
    if lib_spec.is_cable:
        starts, ends = start.get("pins"), end.get("pins")
        if not starts or not ends or len(starts) != len(ends):
            raise CommandError(f"電纜「{lib_spec.name}」需要 start.pins 與 end.pins 兩個等長的腳位清單（一條芯線一對）")
        if len(starts) > len(lib_spec.cores):
            raise CommandError(f"電纜「{lib_spec.name}」只有 {len(lib_spec.cores)} 條芯線，無法接 {len(starts)} 對腳位")
        stem = number or _next_number(assembly, "C")
        for n, (ps, pe) in enumerate(zip(starts, ends), start=1):
            new.append(WireAssignment(
                id=document.new_id("wire"), number=f"{stem}-{n}", spec=lib_spec.name, color=lib_spec.cores[n - 1],
                diameter=lib_spec.outer_diameter, bend_radius=lib_spec.bend_radius,
                start=_end_from(assembly, start, str(ps)), end=_end_from(assembly, end, str(pe)),
                cable=stem, extra_pct=extra_pct,
            ))
        return new
    if not start.get("pin") or not end.get("pin"):
        raise CommandError("電線需要 start.pin 與 end.pin（腳位名稱）")
    new.append(WireAssignment(
        id=document.new_id("wire"), number=number or _next_number(assembly), spec=lib_spec.name,
        color=color or lib_spec.color, diameter=lib_spec.outer_diameter, bend_radius=lib_spec.bend_radius,
        start=_end_from(assembly, start, str(start["pin"])), end=_end_from(assembly, end, str(end["pin"])),
        extra_pct=extra_pct,
    ))
    return new


def _lib_spec(name: str) -> WireSpec:
    spec = _wire_library().get(name)
    if spec is None:
        names = "、".join(_wire_library().names())
        raise CommandError(f"電線庫沒有規格「{name}」（可用：{names}）")
    return spec


def _unique_numbers(assembly: Assembly, new: list[WireAssignment]) -> None:
    used = {w.number for w in assembly.routing.wires}
    for wire in new:
        if wire.number in used:
            raise CommandError(f"已有編號「{wire.number}」的電線")
        used.add(wire.number)


def _cmd_wire_assign(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    spec = _lib_spec(params["spec"])
    new = _make_wires(
        document, assembly, spec, params["start"], params["end"],
        (params.get("number") or "").strip() or None, params.get("color"), params.get("extra_pct"),
    )
    _unique_numbers(assembly, new)
    assembly.routing.wires.extend(new)
    result = _solve(assembly)
    ids = [w.id for w in new]
    _check_wires(result, ids)
    _check_routes(result, _wire_routes(result, ids))
    _commit(document, assembly)
    return {
        "wires": [
            {"wire_id": w.id, "number": w.number, "length": round(result.wires[w.id].length, 1)} for w in new
        ]
    }


def _cmd_wire_edit(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    wire = _find_wire(assembly, params["wire_id"])
    if "number" in params:
        number = params["number"].strip()
        if not number:
            raise CommandError("電線編號不可只有空白")
        if any(w.number == number and w.id != wire.id for w in assembly.routing.wires):
            raise CommandError(f"已有編號「{number}」的電線")
        wire.number = number
    if "spec" in params:
        spec = _lib_spec(params["spec"])
        if spec.is_cable:
            raise CommandError("用 wire_edit 只能換成單芯電線規格；電纜請用 wire_assign 重新指派")
        wire.spec, wire.diameter, wire.bend_radius = spec.name, spec.outer_diameter, spec.bend_radius
        if "color" not in params:
            wire.color = spec.color
    if "color" in params:
        wire.color = params["color"]
    for key, attribute in (("start", "start"), ("end", "end")):
        if key in params:
            old = getattr(wire, attribute)
            item = params[key]
            component = _find_component(assembly, item["component"]).id if item.get("component") else old.component
            setattr(wire, attribute, WireEnd(component, str(item.get("pin", old.pin)), str(item.get("cpoint", "") or "")))
    if "extra_pct" in params:
        wire.extra_pct = params["extra_pct"]
    result = _solve(assembly)
    _check_wires(result, [wire.id])
    _check_routes(result, _wire_routes(result, [wire.id]))
    _commit(document, assembly)
    return {"wire_id": wire.id, "length": round(result.wires[wire.id].length, 1)}


def _cmd_wire_delete(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    wire = _find_wire(assembly, params["wire_id"])
    doomed = [w for w in assembly.routing.wires if w.id == wire.id or (wire.cable and w.cable == wire.cable)]
    assembly.routing.wires = [w for w in assembly.routing.wires if w not in doomed]
    _commit(document, assembly)
    return {"deleted": [w.number for w in doomed]}


def _cmd_routing_settings(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    if "extra_pct" in params:
        assembly.routing.extra_pct = float(params["extra_pct"])
    _commit(document, assembly)
    return {"extra_pct": assembly.routing.extra_pct}


# ---------------------------------------------------------------------------
# from/to list


def _apply_fromto(document: "Document", assembly: Assembly, text: str, replace: bool) -> dict:
    try:
        rows = parse_fromto_csv(text)
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    if replace:
        assembly.routing.wires = []
    created: list[str] = []
    skipped: list[dict] = []
    cable_groups: dict[tuple[str, str, str, str], list[Any]] = {}
    plain = []
    lib = _wire_library()
    for row in rows:
        spec = lib.get(row.spec) if row.spec else None
        if spec is not None and spec.is_cable and "-" in row.number:
            stem = row.number.rsplit("-", 1)[0]
            cable_groups.setdefault((stem, spec.name, row.from_component, row.to_component), []).append(row)
        else:
            plain.append(row)

    def attempt(rows_: list, make) -> None:  # type: ignore[no-untyped-def]
        trial = Assembly.from_dict(assembly.to_dict())
        try:
            new = make(trial)
            _unique_numbers(trial, new)
            trial.routing.wires.extend(new)
            result = _solve(trial)
            ids = [w.id for w in new]
            _check_wires(result, ids)
            _check_routes(result, _wire_routes(result, ids))
        except CommandError as exc:
            for row in rows_:
                skipped.append({"line": row.line, "number": row.number, "reason": str(exc)})
            return
        assembly.routing.wires = trial.routing.wires
        created.extend(w.number for w in new)

    for row in plain:
        def make(trial: Assembly, row=row) -> list[WireAssignment]:  # type: ignore[no-untyped-def]
            if not row.spec:
                raise CommandError("缺少規格")
            spec = _lib_spec(row.spec)
            trial.routing.wires = [w for w in trial.routing.wires if w.number != row.number]  # same number: update
            if spec.is_cable:
                raise CommandError(f"規格「{spec.name}」是電纜：電線編號請寫成「電纜編號-芯線序號」（例如 C1-1）")
            if not (row.from_component and row.from_pin and row.to_component and row.to_pin):
                raise CommandError("從／至的零組件與腳位都要填")
            return _make_wires(
                document, trial, spec, {"component": row.from_component, "pin": row.from_pin},
                {"component": row.to_component, "pin": row.to_pin}, row.number or None, row.color or None, None,
            )

        attempt([row], make)
    for (stem, spec_name, from_c, to_c), group in cable_groups.items():
        def make_cable(trial: Assembly, stem=stem, spec_name=spec_name, from_c=from_c, to_c=to_c, group=group) -> list[WireAssignment]:  # type: ignore[no-untyped-def]
            spec = _lib_spec(spec_name)
            trial.routing.wires = [w for w in trial.routing.wires if w.cable != stem]
            return _make_wires(
                document, trial, spec, {"component": from_c, "pins": [r.from_pin for r in group]},
                {"component": to_c, "pins": [r.to_pin for r in group]}, stem, None, None,
            )

        attempt(group, make_cable)
    return {"created": created, "skipped": skipped}


def _cmd_wire_fromto_import(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    out = _apply_fromto(document, assembly, params["text"], params["replace"])
    _commit(document, assembly)
    return out


def _cmd_wire_fromto_import_file(document: "Document", params: dict) -> dict:
    path = Path(params["path"])
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise CommandError(f"無法讀取從／至清單 '{path}'：{exc}") from None
    assembly = _assembly(document)
    out = _apply_fromto(document, assembly, text, params["replace"])
    _commit(document, assembly)
    return out


def _cmd_wire_fromto_export(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    path = write_text(params["path"], fromto_csv(assembly))
    return {"path": str(path), "count": len(assembly.routing.wires)}


def _cmd_wire_list_export(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    path = write_text(params["path"], wire_list_csv(assembly, _solve(assembly)))
    return {"path": str(path), "count": len(assembly.routing.wires)}


def _cmd_harness_flatten_export(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    try:
        path = flatten_harness_dxf(assembly, _solve(assembly), params["path"])
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    return {"path": str(path)}


# ---------------------------------------------------------------------------
# information


def _cmd_routing_info(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    result = _solve(assembly)
    routes = []
    for route in assembly.routing.routes:
        rr = result.routes[route.id]
        routes.append({
            "id": route.id,
            "name": route.name,
            "mode": route.mode,
            "avoid": route.avoid,
            "clearance": route.clearance,
            "suppressed": route.suppressed,
            "nodes": [_node_text(assembly, n) for n in route.nodes],
            "length": None if rr.path is None else round(rr.path.length, 2),
            "diameter": round(rr.diameter, 3) if rr.path is not None else None,
            "error": rr.error,
            "warnings": list(rr.warnings),
        })
    wires = []
    for row in wire_rows(assembly, result):
        wires.append({
            "id": row["id"], "number": row["number"], "spec": row["spec"], "color": row["color"],
            "from": f"{row['from_component']}.{row['from_pin']}", "to": f"{row['to_component']}.{row['to_pin']}",
            "length": None if row["length"] is None else round(row["length"], 1),
            "routes": row["routes"], "notes": row["notes"],
        })
    return {"routes": routes, "wires": wires, "extra_pct": assembly.routing.extra_pct, "messages": result.messages}


def _cmd_component_routing_points(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    component = _find_component(assembly, params["component_id"])
    points = []
    for point in _points(component):
        position, direction = world_point(component, point)
        points.append({
            "id": point.id,
            "name": point.name,
            "kind": point.kind,
            "pins": list(point.pins),
            "stub": point.stub if point.kind == "cpoint" else None,
            "inner_diameter": point.inner_diameter if point.kind == "rpoint" else None,
            "position": [round(float(c), 3) for c in position],
            "direction": [round(float(c), 3) for c in direction],
        })
    return {"component": component.name, "points": points}


def _cmd_wire_library_list(document: "Document", params: dict) -> dict:
    return {
        "wires": [
            {
                "name": s.name, "kind": s.kind, "size": s.size_text, "outer_diameter": s.outer_diameter,
                "color": s.color, "bend_radius": s.bend_radius, "cores": list(s.cores),
            }
            for s in _wire_library().specs
        ]
    }


# ---------------------------------------------------------------------------
# specs


def _schema(*required: str, **properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(required)}


_NODE_SCHEMA = {
    "type": "object",
    "description": (
        "佈線的一個節點。kind：cpoint（接頭的連接點，需 component，point 選填）、rpoint（線夾的佈線點，同上）、"
        "via（自由的經過點，需 position [x, y, z]，單位 mm、組合件座標）。"
        "component 是零組件 id 或名稱；point 是零件上連接點／佈線點特徵的名稱或 id（零件只有一個時可省略，"
        "可用 component_routing_points 查詢）；stub 覆寫連接點的引出長度 (mm)。"
    ),
    "properties": {
        "kind": {"type": "string", "enum": ["cpoint", "rpoint", "via"]},
        "component": {"type": "string"},
        "point": {"type": "string"},
        "position": _VECTOR3,
        "stub": {"type": "number", "minimum": 0},
    },
    "required": ["kind"],
}
_END_SCHEMA = {
    "type": "object",
    "description": (
        "電線的一端。component：零組件 id 或名稱；pin：腳位名稱（單芯電線）或 pins：腳位名稱清單（電纜，一條芯線一個）；"
        "cpoint：同一腳位名稱出現在多個連接點時，指定連接點名稱（可省略）。"
    ),
    "properties": {
        "component": {"type": "string"},
        "pin": {"type": "string"},
        "pins": {"type": "array", "items": {"type": "string"}},
        "cpoint": {"type": "string"},
    },
    "required": ["component"],
}


def _specs() -> list[CommandSpec]:
    def spec(name: str, description: str, label: str, schema: dict, handler: Any, **flags: bool) -> CommandSpec:
        return CommandSpec(
            name=name, description=description, label=label, schema=schema, handler=handler,
            assembly_only=True, **flags,
        )

    return [
        spec(
            "route_create",
            "建立電氣佈線（佈線子組合件的 3D 佈線路徑）。nodes：依序的節點（至少 2 個）：從接頭的連接點 (cpoint) 出發，"
            "依序經過線夾的佈線點 (rpoint) 與自由經過點 (via)，到另一個連接點結束。路徑從連接點沿其方向先直行（stub），"
            "mode：orthogonal 正交（自動以水平／垂直線段連接，轉角自動圓角）、polyline 折線（只經過你給的點）、"
            "spline 曲線。bend_radius：轉角圓角半徑 (mm)，至少會取佈線內電線的最小彎折半徑。"
            "佈線預設會避開零組件（avoid=true；不含它起點、終點與經過的接頭、線夾；零組件以實際形狀的幾個方盒計算，L 形、U 形、中空零件的凹處可以穿過），"
            "線束表面與零組件保持 clearance (mm，預設 3) 的間隙。正交佈線以最短、最少彎折的水平／垂直路徑繞過；折線模式只繞過會撞到零組件的那幾段；"
            "曲線模式讓曲線通過繞行的航點並取樣檢查間隙；繞不過去時改用不避障的路徑並在 warnings 說明擋住的零組件。"
            "彎折空間不足、線夾穿不過等情況會失敗並說明原因。回傳 data.route_id、路徑長度與直徑。",
            "建立佈線",
            _schema(
                "nodes",
                nodes={"type": "array", "items": _NODE_SCHEMA, "minItems": 2},
                mode={"type": "string", "enum": list(ROUTE_MODES), "default": "orthogonal", "description": "佈線方式"},
                bend_radius={"type": "number", "minimum": 0, "default": 10, "description": "轉角圓角半徑 (mm)"},
                diameter={"type": "number", "minimum": 0, "default": 0, "description": "線束直徑 (mm)；0＝依電線自動計算"},
                name={"type": "string", "description": "佈線名稱（可省略，預設「佈線1」…）"},
                avoid={"type": "boolean", "default": True, "description": "避開零組件（正交、折線、曲線都有效）"},
                clearance={"type": "number", "minimum": 0, "default": 3, "description": "線束表面與零組件的間隙 (mm)"},
            ),
            _cmd_route_create,
        ),
        spec(
            "route_edit",
            "修改佈線：名稱、方式 (mode)、轉角圓角半徑 (bend_radius)、線束直徑 (diameter)、是否避開零組件 (avoid)與間隙 (clearance, mm)，"
            "或用 nodes 整個換掉節點清單。參數 route_id。",
            "編輯佈線",
            _schema(
                "route_id",
                route_id=_ROUTE_ID,
                name={"type": "string"},
                mode={"type": "string", "enum": list(ROUTE_MODES)},
                bend_radius={"type": "number", "minimum": 0},
                diameter={"type": "number", "minimum": 0},
                avoid={"type": "boolean", "description": "避開零組件（正交、折線、曲線都有效）"},
                clearance={"type": "number", "minimum": 0, "description": "線束表面與零組件的間隙 (mm)"},
                nodes={"type": "array", "items": _NODE_SCHEMA, "minItems": 2},
            ),
            _cmd_route_edit,
        ),
        spec("route_delete", "刪除佈線（已指派的電線會因找不到路徑而顯示錯誤）。參數 route_id。", "刪除佈線",
             _schema("route_id", route_id=_ROUTE_ID), _cmd_route_delete),
        spec(
            "route_suppress", "抑制或解除抑制佈線（抑制時不顯示、電線不會走這條路）。參數 route_id；suppressed（預設 true）。",
            "抑制佈線",
            _schema("route_id", route_id=_ROUTE_ID,
                    suppressed={"type": "boolean", "default": True, "description": "true 抑制、false 解除"}),
            _cmd_route_suppress,
        ),
        spec(
            "route_add_via",
            "在佈線上新增一個經過點（拖曳路徑頂點、加點用）。position：世界座標 [x, y, z] (mm)；"
            "index：插在節點清單的哪個位置（1～節點數−1，省略＝插在離該點最近的一段）。",
            "新增經過點",
            _schema("route_id", "position", route_id=_ROUTE_ID, position=_VECTOR3,
                    index={"type": "integer", "minimum": 1}),
            _cmd_route_add_via,
        ),
        spec(
            "route_move_via",
            "移動佈線的經過點到新位置（拖曳路徑頂點）。index：節點編號（從 0 起，必須是經過點）；position：[x, y, z] (mm)。",
            "移動經過點",
            _schema("route_id", "index", "position", route_id=_ROUTE_ID,
                    index={"type": "integer", "minimum": 0}, position=_VECTOR3),
            _cmd_route_move_via,
        ),
        spec(
            "route_remove_node", "移除佈線中間的經過點或佈線點（不能移除連接點，節點至少保留 2 個）。參數 route_id、index（節點編號，從 0 起）。",
            "移除經過點",
            _schema("route_id", "index", route_id=_ROUTE_ID, index={"type": "integer", "minimum": 0}),
            _cmd_route_remove_node,
        ),
        spec(
            "wire_assign",
            "電線指派（編輯電線）：從一個零組件的腳位拉一條電線到另一個零組件的腳位，依電線庫規格 (spec，名稱見 wire_library_list)。"
            "電線會自動走現有佈線網路中最短的路徑，回傳長度（含連接點引出段與額外長度百分比）。"
            "單芯電線用 start.pin／end.pin；電纜（多芯）用 start.pins／end.pins 清單。找不到路徑、腳位不存在、"
            "線束穿不過線夾或彎折半徑不足時會失敗並說明原因。",
            "指派電線",
            _schema(
                "spec", "start", "end",
                spec={"type": "string", "description": "電線庫的規格名稱"},
                start=_END_SCHEMA,
                end=_END_SCHEMA,
                number={"type": "string", "description": "電線編號（可省略，自動 W1、W2…；電纜為 C1…）"},
                color={"type": "string", "description": "顏色（可省略，預設用規格的顏色）"},
                extra_pct={"type": "number", "description": "此電線的額外長度百分比（可省略，預設用組合件的設定）"},
            ),
            _cmd_wire_assign,
        ),
        spec(
            "wire_edit", "修改電線：編號、規格、顏色、兩端腳位或額外長度。參數 wire_id。", "編輯電線",
            _schema(
                "wire_id", wire_id=_WIRE_ID, number={"type": "string"}, spec={"type": "string"},
                color={"type": "string"}, start=_END_SCHEMA, end=_END_SCHEMA, extra_pct={"type": "number"},
            ),
            _cmd_wire_edit,
        ),
        spec("wire_delete", "刪除電線（電纜的任一芯＝整條電纜）。參數 wire_id。", "刪除電線",
             _schema("wire_id", wire_id=_WIRE_ID), _cmd_wire_delete),
        spec(
            "routing_settings", "設定組合件電線的額外長度百分比 extra_pct（預留的鬆弛與剝線長度，加在每條電線的 3D 路徑長度上）。",
            "佈線設定", _schema(extra_pct={"type": "number", "minimum": 0, "description": "百分比"}),
            _cmd_routing_settings,
        ),
        spec(
            "wire_fromto_import",
            "匯入從／至清單（CSV 文字）：欄位 電線編號、規格、顏色、從 零組件、從 腳位、至 零組件、至 腳位。"
            "每一列成為一條電線並自動走最短路徑；有問題的列會被略過並在 data.skipped 說明原因，其餘照常建立。"
            "電纜的芯線編號寫成「電纜編號-序號」（例如 C1-1、C1-2）。replace=true 先清掉現有電線。",
            "匯入從／至清單",
            _schema("text", text={"type": "string", "minLength": 1, "description": "CSV 內容"},
                    replace={"type": "boolean", "default": False, "description": "true＝先刪除全部既有電線"}),
            _cmd_wire_fromto_import,
        ),
        spec(
            "wire_fromto_import_file", "從檔案匯入從／至清單（CSV）。", "匯入從／至清單（檔案）",
            _schema("path", path={"type": "string", "minLength": 1},
                    replace={"type": "boolean", "default": False}),
            _cmd_wire_fromto_import_file, touches_files=True,
        ),
        spec("wire_fromto_export", "把電線匯出成從／至清單 CSV。", "匯出從／至清單",
             _schema("path", path={"type": "string", "minLength": 1}), _cmd_wire_fromto_export,
             touches_files=True, view_only=True),
        spec("wire_list_export", "匯出電線清單 CSV（編號、規格、顏色、從／至、長度、經過的佈線）。", "匯出電線清單",
             _schema("path", path={"type": "string", "minLength": 1}), _cmd_wire_list_export,
             touches_files=True, view_only=True),
        spec("harness_flatten_export", "把佈線網路攤平成 2D（各分支依實際長度）並匯出 DXF。", "匯出攤平佈線",
             _schema("path", path={"type": "string", "minLength": 1}), _cmd_harness_flatten_export,
             touches_files=True, view_only=True),
        spec(
            "routing_info",
            "回報電氣佈線的狀態：每條佈線（節點、長度、直徑、錯誤）與每條電線（從／至、長度、經過的佈線、備註）。不會修改文件。",
            "佈線資訊", _schema(), _cmd_routing_info, view_only=True,
        ),
        spec(
            "component_routing_points",
            "列出零組件的零件上的連接點與佈線點（名稱、腳位、世界座標位置與方向、內徑），用來決定佈線的節點。參數 component_id。",
            "查詢零組件的連接點",
            _schema("component_id", component_id={"type": "string", "description": "零組件 id 或名稱"}),
            _cmd_component_routing_points, view_only=True,
        ),
        spec("wire_library_list", "列出電線庫的規格（名稱、外徑、顏色、最小彎折半徑、電纜芯線）。", "電線庫",
             _schema(), _cmd_wire_library_list, view_only=True),
    ]


def register_routing_commands(registry: CommandRegistry) -> None:
    install_hook()
    for command in _specs():
        try:
            registry.register(command)
        except DuplicateCommandError:
            pass
