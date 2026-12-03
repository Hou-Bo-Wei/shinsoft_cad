"""SpeedPak: a simplified representation of a subassembly -- only the faces that matter from outside.

A subassembly file can carry a SpeedPak (``Assembly.speedpak``): per part of it, the faces to keep, each stored as a
persistent face selector (so it survives rebuilds of the parts). A component of a parent assembly that uses the
subassembly with the configuration :data:`SPEEDPAK` is displayed as just those faces (a shell, no volume), and the
faces a user can pick for mates are exactly the kept ones -- so the parent mates to kept faces only. The mates are
still solved on the real part geometry (the picked face is mapped back to its part, see ``nested.leaves_of``).

``exposed_faces`` finds the outer faces automatically: a face is outer when a ray along its outward normal escapes
without meeting any part of the subassembly (so faces hidden inside a housing, or pressed against a neighbour, are
dropped). No Qt.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import cadquery
import numpy as np

from shincad.assembly import nested
from shincad.assembly.model import Assembly
from shincad.kernel import references as refs
from shincad.kernel.references import StaleReferenceError

__all__ = [
    "SPEEDPAK", "Shell", "ShellLeaf", "SpeedPakError", "build_data", "build_shell", "exposed_faces", "has_speedpak",
    "check_ref", "part_leaves", "summary", "unkept_mates",
]

#: The component configuration name that selects the SpeedPak of a subassembly.
SPEEDPAK = "SpeedPak"

_logger = logging.getLogger("shincad.assembly")
_PREFIX = "_/"
#: How many points of a face are tried; one that sees the outside is enough to keep the face.
_SAMPLES = 5
_NUDGE = 1e-3


class SpeedPakError(ValueError):
    """A SpeedPak that cannot be built (zh-TW message)."""


@dataclass
class ShellLeaf:
    """The kept part of one part of the subassembly, and where its faces / edges / vertices were in the full part."""

    #: Id inside the subassembly file (``comp1`` or ``comp7/comp2`` for a part of a nested subassembly).
    local_id: str
    name: str
    faces: tuple[int, ...]
    edges: tuple[int, ...]
    vertices: tuple[int, ...]


@dataclass
class Shell:
    shape: cadquery.Shape | None
    leaves: list[ShellLeaf] = field(default_factory=list)
    #: Kept faces that could not be found any more (the part changed).
    missing: int = 0


def has_speedpak(assembly: Assembly) -> bool:
    return bool(assembly.speedpak.get("faces"))


def summary(assembly: Assembly) -> dict:
    data = assembly.speedpak
    faces = data.get("faces", {})
    return {"built": bool(faces), "mode": data.get("mode", ""), "kept": sum(len(v) for v in faces.values()), "total": data.get("total", 0)}


def part_leaves(sub_path: str) -> list[nested.Node]:
    """The parts (not the subassemblies) inside a subassembly file, depth first; ids are relative to the file."""
    out = []
    for node in nested.walk("_", sub_path):
        if node.is_sub:
            continue
        out.append(node)
    return out


def local_id(node: nested.Node) -> str:
    return node.id[len(_PREFIX):] if node.id.startswith(_PREFIX) else node.id


def _placed(shape: cadquery.Shape, pose: np.ndarray) -> cadquery.Shape:
    from shincad.assembly.problem import world_shape

    return world_shape(shape, pose)


def exposed_faces(sub_path: str, load: Callable[[str, str], tuple[cadquery.Shape | None, str]]) -> dict[str, list[int]]:
    """local id -> indices of the outer faces of each part of the subassembly file ``sub_path``."""
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

    leaves = []
    for node in part_leaves(sub_path):
        shape, _ = load(node.part_path, node.config)
        if shape is not None:
            leaves.append((node, shape, _placed(shape, node.rel)))
    if not leaves:
        raise SpeedPakError("子組合件沒有可以保留面的零件")
    everything = cadquery.Compound.makeCompound([placed for _, _, placed in leaves])
    box = everything.BoundingBox()
    nudge = max(_NUDGE, box.DiagonalLength * 1e-6)
    intersector = IntCurvesFace_ShapeIntersector()
    intersector.Load(everything.wrapped, 1e-6)
    found: dict[str, list[int]] = {}
    for node, _shape, placed in leaves:
        keep: list[int] = []
        for index, face in enumerate(placed.Faces()):
            if _face_is_exposed(face, intersector, nudge, (gp_Lin, gp_Pnt, gp_Dir)):
                keep.append(index)
        found[local_id(node)] = keep
    return found


def _face_is_exposed(face: cadquery.Face, intersector: Any, nudge: float, ocp: tuple) -> bool:
    gp_lin, gp_pnt, gp_dir = ocp
    try:
        vertices, triangles = face.tessellate(max(face.BoundingBox().DiagonalLength * 0.05, 0.1))
    except Exception:  # noqa: BLE001  (a face that cannot be meshed is kept: better a face too many than a hole)
        return True
    if not triangles:
        return True
    step = max(1, len(triangles) // _SAMPLES)
    for tri in triangles[::step][:_SAMPLES]:
        a, b, c = (vertices[i] for i in tri)
        centre = (a + b + c) * (1.0 / 3.0)
        try:
            normal = face.normalAt(centre)
        except Exception:  # noqa: BLE001
            continue
        start = centre + normal * nudge
        intersector.Perform(gp_lin(gp_pnt(start.x, start.y, start.z), gp_dir(normal.x, normal.y, normal.z)), 0.0, 1e9)
        if intersector.NbPnt() == 0:
            return True
    return False


def build_data(
    sub_path: str, load: Callable[[str, str], tuple[cadquery.Shape | None, str]], mode: str = "outer",
    picks: dict[str, list[int]] | None = None,
) -> dict:
    """The ``Assembly.speedpak`` record: ``mode="outer"`` keeps the outer faces, ``"faces"`` the ``picks``
    (local part id -> face indices)."""
    if mode == "faces":
        indices = {key: sorted(set(value)) for key, value in (picks or {}).items() if value}
        if not indices:
            raise SpeedPakError("沒有選任何要保留的面")
    elif mode == "outer":
        indices = exposed_faces(sub_path, load)
    else:
        raise SpeedPakError("mode 必須是 outer（外表面）或 faces（指定的面）")
    faces: dict[str, list[dict]] = {}
    total = 0
    for node in part_leaves(sub_path):
        shape, _ = load(node.part_path, node.config)
        if shape is None:
            continue
        total += len(shape.Faces())
        wanted = indices.get(local_id(node), [])
        if not wanted:
            continue
        try:
            faces[local_id(node)] = [refs.face_reference(shape, i) for i in wanted]
        except Exception as exc:  # noqa: BLE001
            raise SpeedPakError(f"零件「{node.name}」的面無法記錄：{exc}") from None
    if not faces:
        raise SpeedPakError("沒有可保留的面")
    return {"mode": mode, "faces": faces, "total": total}


def _index_by_hash(items: list[cadquery.Shape]) -> dict[int, list[int]]:
    table: dict[int, list[int]] = {}
    for i, item in enumerate(items):
        table.setdefault(item.hashCode(), []).append(i)
    return table


def _find(full: list[cadquery.Shape], table: dict[int, list[int]], item: cadquery.Shape) -> int:
    for i in table.get(item.hashCode(), []):
        if full[i].isSame(item):
            return i
    raise SpeedPakError("找不到保留面的邊／頂點在零件中的位置")


def build_shell(
    sub_path: str, speedpak: dict, load: Callable[[str, str], tuple[cadquery.Shape | None, str]]
) -> Shell:
    """The shell of the SpeedPak ``speedpak`` of subassembly file ``sub_path``: the kept faces, placed."""
    kept = speedpak.get("faces", {})
    pieces: list[cadquery.Shape] = []
    leaves: list[ShellLeaf] = []
    missing = 0
    for node in part_leaves(sub_path):
        specs = kept.get(local_id(node))
        if not specs:
            continue
        shape, error = load(node.part_path, node.config)
        if shape is None:
            raise SpeedPakError(f"零組件「{node.name}」：{error}")
        wanted: list[int] = []
        for spec in specs:
            try:
                wanted.append(refs.resolve_face_reference(shape, spec))
            except StaleReferenceError:
                missing += 1
        wanted = sorted(set(wanted))
        if not wanted:
            continue
        all_faces = shape.Faces()
        piece = cadquery.Compound.makeCompound([all_faces[i] for i in wanted])
        faces, edges, vertices = all_faces, shape.Edges(), shape.Vertices()
        f_table, e_table, v_table = _index_by_hash(faces), _index_by_hash(edges), _index_by_hash(vertices)
        leaves.append(
            ShellLeaf(
                local_id(node), node.name,
                tuple(_find(faces, f_table, f) for f in piece.Faces()),
                tuple(_find(edges, e_table, e) for e in piece.Edges()),
                tuple(_find(vertices, v_table, v) for v in piece.Vertices()),
            )
        )
        pieces.append(_placed(piece, node.rel))
    if not pieces:
        return Shell(None, [], missing)
    return Shell(cadquery.Compound.makeCompound(pieces), leaves, missing)


# -- mates and SpeedPak ---------------------------------------------------------------------------------------


def check_ref(assembly: Assembly, ref: Any) -> str | None:
    """zh-TW reason when mate reference ``ref`` names a face / edge / vertex that the SpeedPak of its subassembly
    component does not keep; ``None`` when it is fine (or does not concern a SpeedPak)."""
    from shincad.assembly.library import library

    if ref.kind not in ("face", "edge", "vertex") or not ref.component or not nested.is_nested(ref.component):
        return None
    try:
        top = assembly.component(nested.top_id(ref.component))
    except KeyError:
        return None
    if top.config != SPEEDPAK or top.suppressed:
        return None
    leaf = next((p for p in library.shell_leaves(top.part_path) if f"{top.id}{nested.SEP}{p.local_id}" == ref.component), None)
    if leaf is None:
        return f"SpeedPak 沒有保留零件「{ref.component}」的任何面"
    try:
        record = nested.component_record(assembly, ref.component)
    except KeyError:
        return None
    shape, _ = library.load(record.part_path, record.config)
    if shape is None or ref.selector is None:
        return None
    try:
        if ref.kind == "face":
            index, kept = refs.resolve_face_reference(shape, ref.selector), leaf.faces
        elif ref.kind == "edge":
            index, kept = refs.resolve_edge_reference(shape, ref.selector), leaf.edges
        else:
            index, kept = refs.resolve_vertex_reference(shape, ref.selector), leaf.vertices
    except StaleReferenceError:
        return None  # the usual stale-reference message comes from the mate itself
    if index not in kept:
        what = {"face": "面", "edge": "邊", "vertex": "頂點"}[ref.kind]
        return f"這個{what}不在 SpeedPak 保留的面上（SpeedPak 只保留外表面，結合只能選保留下來的面）"
    return None


def unkept_mates(assembly: Assembly, component_id: str) -> list[tuple[str, str]]:
    """``(mate name, reason)`` of the mates that point at what the SpeedPak of ``component_id`` does not keep."""
    out: list[tuple[str, str]] = []
    for mate in assembly.mates:
        if mate.suppressed:
            continue
        for ref in mate.refs:
            if ref.component and nested.top_id(ref.component) == component_id:
                reason = check_ref(assembly, ref)
                if reason:
                    out.append((mate.name, reason))
                    break
    return out
