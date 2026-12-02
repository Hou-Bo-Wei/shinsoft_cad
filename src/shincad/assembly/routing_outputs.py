"""Routing outputs: the from/to list (從／至清單) as CSV, the wire list (電線清單 / BOM) and the flattened harness.

- ``parse_fromto_csv`` reads rows with the columns 電線編號, 規格, 顏色, 從 零組件, 從 腳位, 至 零組件, 至 腳位
  (English aliases are accepted too);
- ``fromto_csv`` / ``wire_list_csv`` write them (the wire list adds diameter, length and the routes used);
- ``flatten_harness_dxf`` lays the route network out flat (攤平佈線) as a 2D drawing. The drawing module
  (工程圖, wave J) does not exist yet, so the flattened harness is exported as a DXF file with the branch
  lengths, the wire numbers on every branch and the connector names at the ends.
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from shincad.assembly.model import Assembly
from shincad.assembly.routing_solve import RoutingResult

__all__ = [
    "FROMTO_HEADER",
    "FromToRow",
    "WIRE_LIST_HEADER",
    "flatten_harness_dxf",
    "flatten_layout",
    "fromto_csv",
    "parse_fromto_csv",
    "wire_list_csv",
    "wire_rows",
]

FROMTO_HEADER = ["電線編號", "規格", "顏色", "從 零組件", "從 腳位", "至 零組件", "至 腳位"]
WIRE_LIST_HEADER = [
    "電線編號", "規格", "顏色", "外徑 (mm)", "從 零組件", "從 腳位", "至 零組件", "至 腳位",
    "長度 (mm)", "經過的佈線", "備註",
]

_ALIASES = {
    "number": ("電線編號", "編號", "wire", "wire no", "wire_no", "number", "id"),
    "spec": ("規格", "電線規格", "spec", "type"),
    "color": ("顏色", "color", "colour"),
    "from_component": ("從 零組件", "從零組件", "from component", "from_component", "from"),
    "from_pin": ("從 腳位", "從腳位", "from pin", "from_pin"),
    "to_component": ("至 零組件", "至零組件", "to component", "to_component", "to"),
    "to_pin": ("至 腳位", "至腳位", "to pin", "to_pin"),
}


@dataclass
class FromToRow:
    line: int  # 1-based line number in the file (header = 1)
    number: str
    spec: str
    color: str
    from_component: str
    from_pin: str
    to_component: str
    to_pin: str


def _norm(text: str) -> str:
    return " ".join(text.replace("﻿", "").strip().lower().split())


def parse_fromto_csv(text: str) -> list[FromToRow]:
    """Rows of a from/to list; ``ValueError`` (zh-TW) when the header lacks a required column."""
    text = text.lstrip("﻿")
    if not text.strip():
        raise ValueError("從／至清單是空的")
    try:
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows = list(reader)
    header = [_norm(h) for h in rows[0]]
    columns: dict[str, int] = {}
    for key, names in _ALIASES.items():
        for name in names:
            if _norm(name) in header:
                columns[key] = header.index(_norm(name))
                break
    missing = [name for key, name in (("spec", "規格"), ("from_component", "從 零組件"), ("from_pin", "從 腳位"),
                                       ("to_component", "至 零組件"), ("to_pin", "至 腳位")) if key not in columns]
    if missing:
        raise ValueError(f"從／至清單缺少欄位：{'、'.join(missing)}（欄位：{'、'.join(FROMTO_HEADER)}）")
    out: list[FromToRow] = []
    for index, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue

        def cell(key: str, row: list[str] = row) -> str:
            i = columns.get(key)
            return row[i].strip() if i is not None and i < len(row) else ""

        out.append(FromToRow(
            index, cell("number"), cell("spec"), cell("color"),
            cell("from_component"), cell("from_pin"), cell("to_component"), cell("to_pin"),
        ))
    return out


def _csv_text(header: list[str], rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue()


def _component_name(assembly: Assembly, component_id: str) -> str:
    try:
        return assembly.component(component_id).name
    except KeyError:
        return component_id


def fromto_csv(assembly: Assembly) -> str:
    rows = [
        [
            w.number, w.spec, w.color, _component_name(assembly, w.start.component), w.start.pin,
            _component_name(assembly, w.end.component), w.end.pin,
        ]
        for w in assembly.routing.wires
    ]
    return _csv_text(FROMTO_HEADER, rows)


def wire_rows(assembly: Assembly, result: RoutingResult) -> list[dict]:
    """One dict per wire for the wire list: number, spec, color, diameter, ends, length, routes, note."""
    rows = []
    for wire in assembly.routing.wires:
        wr = result.wires.get(wire.id)
        routes: list[str] = []
        if wr is not None:
            for route_id, _i, _j in wr.pieces:
                name = assembly.routing.route(route_id).name
                if name not in routes:
                    routes.append(name)
        notes = []
        if wr is not None:
            if wr.error:
                notes.append(wr.error)
            notes.extend(wr.warnings)
        rows.append({
            "id": wire.id,
            "number": wire.number,
            "spec": wire.spec,
            "color": wire.color,
            "diameter": wire.diameter,
            "from_component": _component_name(assembly, wire.start.component),
            "from_pin": wire.start.pin,
            "to_component": _component_name(assembly, wire.end.component),
            "to_pin": wire.end.pin,
            "length": wr.length if wr is not None and wr.ok else None,
            "routes": routes,
            "notes": notes,
        })
    return rows


def wire_list_csv(assembly: Assembly, result: RoutingResult) -> str:
    out = []
    for r in wire_rows(assembly, result):
        out.append([
            r["number"], r["spec"], r["color"], f"{r['diameter']:g}", r["from_component"], r["from_pin"],
            r["to_component"], r["to_pin"], "" if r["length"] is None else f"{r['length']:.1f}",
            "、".join(r["routes"]), "；".join(r["notes"]),
        ])
    return _csv_text(WIRE_LIST_HEADER, out)


def write_text(path: str | Path, text: str) -> Path:
    """UTF-8 with a BOM, so Excel opens the Chinese headers correctly."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8-sig", newline="")
    return target


# ---------------------------------------------------------------------------
# flattened harness


@dataclass
class FlatBranch:
    route_id: str
    index: int  # piece index inside the route
    a: tuple
    b: tuple
    length: float
    wires: list[str]  # wire numbers


def flatten_layout(assembly: Assembly, result: RoutingResult) -> tuple[dict[tuple, np.ndarray], list[FlatBranch]]:
    """2D positions of the network nodes with every branch drawn at its true length.

    The network is walked from a connector; a node's children fan out symmetrically around the direction
    they were reached in. A loop in the network keeps its closing branch as a straight line between the
    two (already placed) ends, so its drawn length may differ from the real one.
    """
    branches: list[FlatBranch] = []
    for route in assembly.routing.routes:
        rr = result.routes.get(route.id)
        if route.suppressed or rr is None or rr.path is None:
            continue
        for i in range(len(rr.nodes) - 1):
            length = rr.piece_length(i)
            if length is None:
                continue
            numbers = [result.wires[w].wire.number for w in rr.piece_wires[i]] if i < len(rr.piece_wires) else []
            branches.append(FlatBranch(route.id, i, rr.nodes[i].key, rr.nodes[i + 1].key, length, numbers))
    adjacent: dict[tuple, list[FlatBranch]] = {}
    for branch in branches:
        adjacent.setdefault(branch.a, []).append(branch)
        adjacent.setdefault(branch.b, []).append(branch)
    positions: dict[tuple, np.ndarray] = {}
    placed: set[int] = set()

    def walk(key: tuple, angle: float) -> None:
        children = [b for b in adjacent.get(key, ()) if id(b) not in placed]
        count = len(children)
        for n, branch in enumerate(children):
            if id(branch) in placed:
                continue
            placed.add(id(branch))
            other = branch.b if branch.a == key else branch.a
            spread = 0.0 if count == 1 else math.radians(-70 + 140 * n / (count - 1))
            direction = angle + spread
            if other in positions:
                continue
            positions[other] = positions[key] + branch.length * np.array([math.cos(direction), math.sin(direction)])
            walk(other, direction)

    starts = sorted((k for k in adjacent if k[0] == "cp"), key=lambda k: result.labels.get(k, ""))
    for start in starts or sorted(adjacent, key=str):
        if start in positions:
            continue
        positions[start] = np.array([0.0, -len(positions) * 100.0]) if positions else np.zeros(2)
        walk(start, 0.0)
    return positions, branches


def flatten_harness_dxf(assembly: Assembly, result: RoutingResult, path: str | Path) -> Path:
    """Write the flattened harness to a DXF file (millimetres)."""
    import ezdxf

    positions, branches = flatten_layout(assembly, result)
    if not branches:
        raise ValueError("沒有可攤平的佈線（請先建立佈線）")
    doc = ezdxf.new("R2010", setup=True)
    doc.units = ezdxf.units.MM
    msp = doc.modelspace()
    doc.layers.add("HARNESS", color=7)
    doc.layers.add("TEXT", color=3)
    for branch in branches:
        a, b = positions[branch.a], positions[branch.b]
        msp.add_line((float(a[0]), float(a[1])), (float(b[0]), float(b[1])), dxfattribs={"layer": "HARNESS", "lineweight": 50})
        mid = (a + b) / 2
        label = f"{branch.length:.1f}" + (f"  [{', '.join(branch.wires)}]" if branch.wires else "")
        angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if angle > 90 or angle < -90:
            angle += 180
        msp.add_text(label, height=4.0, dxfattribs={"layer": "TEXT", "rotation": angle, "insert": (float(mid[0]), float(mid[1]) + 3)})
    for key, pos in positions.items():
        msp.add_circle((float(pos[0]), float(pos[1])), 1.5, dxfattribs={"layer": "HARNESS"})
        label = result.labels.get(key, "")
        if key[0] == "cp" and label:
            msp.add_text(label, height=5.0, dxfattribs={"layer": "TEXT", "insert": (float(pos[0]) + 3, float(pos[1]) + 3)})
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(target)
    return target
