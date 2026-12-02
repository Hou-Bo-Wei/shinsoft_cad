"""A small harness for routing tests: plate + two connectors + two clips from the built-in library."""

from __future__ import annotations

from pathlib import Path

from assembly_helpers import make_part_file
from shincad.assembly.fileio import new_assembly_document
from shincad.assembly.routing_parts import ensure_builtin_parts
from shincad.core.session import Session


def build_harness(tmp_path: Path, *, clip_z: float = 27.0):
    """Returns (session, parts, ids): J1 (2-pin) and J2 (4-pin) on a plate, clips K1/K2 in between.

    Connector CPoints sit at z=15 (stub 20 -> 35); the clips are rotated so their axis runs along X and
    their RPoints are at z=35, so a route J1 -> K1 -> K2 -> J2 has room for 8 mm fillets."""
    parts = ensure_builtin_parts(tmp_path / "lib")
    plate = make_part_file(tmp_path / "plate.shcad", box=(0, 0, 220, 120), thickness=5, name="板")
    session = Session(new_assembly_document())

    def insert(path, name, position, rotation=None):
        params = {"path": str(path), "position": position, "fixed": True, "name": name}
        if rotation:
            params["rotation"] = rotation
        result = session.execute("component_insert", params)
        assert result.ok, result.message
        return result.data["component_id"]

    ids = {
        "plate": insert(plate, "底板", [0, 0, 0]),
        "J1": insert(parts["connector_2pin"], "J1", [20, 50, 7]),
        "J2": insert(parts["connector_4pin"], "J2", [190, 90, 7]),
        "K1": insert(parts["p_clip"], "K1", [83, 53, clip_z], [0, 0, 90]),
        "K2": insert(parts["p_clip"], "K2", [133, 53, clip_z], [0, 0, 90]),
    }
    return session, parts, ids


def main_route(session, *, bend_radius: float = 8.0, mode: str = "orthogonal"):
    nodes = [
        {"kind": "cpoint", "component": "J1", "stub": 20},
        {"kind": "rpoint", "component": "K1"},
        {"kind": "rpoint", "component": "K2"},
        {"kind": "cpoint", "component": "J2", "stub": 20},
    ]
    result = session.execute("route_create", {"nodes": nodes, "bend_radius": bend_radius, "mode": mode})
    assert result.ok, result.message
    return result.data["route_id"]


FROMTO = (
    "電線編號,規格,顏色,從 零組件,從 腳位,至 零組件,至 腳位\n"
    "W1,AWG22 紅,,J1,1,J2,1\n"
    "W2,AWG22 黑,,J1,2,J2,2\n"
    "W3,AWG24 黑,黑,J1,1,J2,4\n"
)
