"""Builders for the wave V tests: gear / rack / screw rigs and small helpers (sessions, poses, mate calls)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from assembly_helpers import find_face, make_part_file, shape_of
from shincad.assembly.fileio import new_assembly_document
from shincad.assembly.model import get_assembly
from shincad.core.session import Session
from shincad.kernel.topology import list_edges


def new_session():
    document = new_assembly_document()
    return document, Session(document)


def insert(session, path, position=None, **kwargs) -> str:
    params = {"path": str(path), **kwargs}
    if position is not None:
        params["position"] = list(position)
    result = session.execute("component_insert", params)
    assert result.ok, result.message
    return result.data["component_id"]


def add_mate(session, params):
    result = session.execute("mate_add", params)
    assert result.ok, result.message
    return result


def face(component, index) -> dict:
    return {"kind": "face", "component": component, "index": index}


def edge(component, index) -> dict:
    return {"kind": "edge", "component": component, "index": index}


def pose_of(document, component_id) -> np.ndarray:
    return np.array(get_assembly(document).component(component_id).transform)


def position_of(document, component_id) -> np.ndarray:
    return pose_of(document, component_id)[:3, 3]


def angle_z(pose: np.ndarray) -> float:
    """Rotation of a pose about +Z in degrees, (-180, 180]."""
    return math.degrees(math.atan2(pose[1, 0], pose[0, 0]))


def wrap(angle: float) -> float:
    return (angle + 180.0) % 360.0 - 180.0


def line_edge(shape, *, direction, near) -> int:
    best, best_d = None, None
    for e in list_edges(shape):
        if e.curve_type != "line" or abs(abs(sum(a * b for a, b in zip(e.direction, direction))) - 1.0) > 1e-6:
            continue
        d = sum((a - b) ** 2 for a, b in zip(e.center, near))
        if best_d is None or d < best_d:
            best, best_d = e.index, d
    assert best is not None
    return best


@dataclass
class Gears:
    document: object
    session: Session
    base: str
    a: str
    b: str
    face_a: int
    face_b: int
    shapes: dict = field(default_factory=dict)

    def mate(self, **params):
        refs = [face(self.a, self.face_a), face(self.b, self.face_b)]
        return add_mate(self.session, {"type": "gear", "refs": refs, **params})


def gear_rig(folder: Path, radius_a: float = 20.0, radius_b: float = 10.0, centre_distance: float = 50.0) -> Gears:
    """Two cylindrical 'gears' turning on two shafts of a fixed base; each has one rotational degree of freedom."""
    base = make_part_file(folder / "base.shcad", cylinders=[(0, 0, 4, 20), (centre_distance, 0, 4, 20)], name="底座")
    gear_a = make_part_file(folder / "gear_a.shcad", cylinders=[(0, 0, radius_a, 8)], name="齒輪甲")
    gear_b = make_part_file(folder / "gear_b.shcad", cylinders=[(0, 0, radius_b, 8)], name="齒輪乙")
    document, session = new_session()
    cb = insert(session, base)
    ca = insert(session, gear_a, [0, 0, 0])
    cg = insert(session, gear_b, [centre_distance, 0, 0])
    sb, sa, sg = shape_of(base), shape_of(gear_a), shape_of(gear_b)
    fa, fg = find_face(sa, "cylinder"), find_face(sg, "cylinder")
    shaft_a = find_face(sb, "cylinder", near=(0, 0, 10))
    shaft_b = find_face(sb, "cylinder", near=(centre_distance, 0, 10))
    add_mate(session, {"type": "concentric", "refs": [face(cb, shaft_a), face(ca, fa)]})
    add_mate(session, {"type": "concentric", "refs": [face(cb, shaft_b), face(cg, fg)]})
    for component in (ca, cg):
        add_mate(session, {"type": "coincident", "alignment": "aligned", "refs": [
            {"kind": "plane", "name": "top"}, {"kind": "plane", "name": "top", "component": component}]})
    return Gears(document, session, cb, ca, cg, fa, fg, {"base": sb, "a": sa, "b": sg})


@dataclass
class Rack:
    document: object
    session: Session
    base: str
    pinion: str
    rack: str
    face_pinion: int
    edge_rack: int

    def mate(self, **params):
        refs = [face(self.pinion, self.face_pinion), edge(self.rack, self.edge_rack)]
        return add_mate(self.session, {"type": "rack_pinion", "refs": refs, **params})


def rack_rig(folder: Path, pinion_radius: float = 10.0) -> Rack:
    """A pinion on a fixed shaft above a rack that can only slide along X."""
    base = make_part_file(folder / "rbase.shcad", cylinders=[(30, 5 + pinion_radius, 4, 20)], name="底座")
    pinion = make_part_file(folder / "pinion.shcad", cylinders=[(0, 0, pinion_radius, 8)], name="小齒輪")
    rack = make_part_file(folder / "rack.shcad", box=(0, -5, 100, 5), thickness=6, name="齒條")
    document, session = new_session()
    cb = insert(session, base)
    cp = insert(session, pinion, [30, 5 + pinion_radius, 0])
    cr = insert(session, rack, [0, 0, 0])
    sb, sp, sr = shape_of(base), shape_of(pinion), shape_of(rack)
    fp = find_face(sp, "cylinder")
    add_mate(session, {"type": "concentric", "refs": [face(cb, find_face(sb, "cylinder")), face(cp, fp)]})
    for component in (cp, cr):
        add_mate(session, {"type": "coincident", "alignment": "aligned", "refs": [
            {"kind": "plane", "name": "top"}, {"kind": "plane", "name": "top", "component": component}]})
    add_mate(session, {"type": "coincident", "alignment": "aligned", "refs": [
        {"kind": "plane", "name": "front"}, {"kind": "plane", "name": "front", "component": cr}]})
    top_edge = line_edge(sr, direction=(1, 0, 0), near=(50, 5, 6))
    return Rack(document, session, cb, cp, cr, fp, top_edge)
