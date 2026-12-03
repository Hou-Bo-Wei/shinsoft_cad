"""Components inside subassemblies: nested ids, flexible subassemblies and the frames of rigid ones.

A component of a ``.shasm`` file is addressed by an id path: ``comp3/comp1`` is component ``comp1`` of the
subassembly ``comp3`` (and ``comp3/comp7/comp2`` goes one level deeper).

* A *rigid* subassembly is one body of the parent (its parts are one compound). A mate that names a part inside
  it (``comp3/comp1``) is solved on that body: the geometry of the part is moved by the part's pose inside the
  subassembly (an *alias* with a 4x4 matrix).
* A *flexible* subassembly (``Component.flexible``) is expanded: every part inside it becomes a body of the
  parent's problem (``comp3/comp1``), the subassembly's own mates become mates between those bodies, and the
  parts that are fixed in the subassembly file are locked to the frame of the subassembly (the real component
  ``comp3``, which keeps no geometry of its own then). Where the parts end up is stored in
  ``Component.sub_poses`` relative to the frame.

No Qt; used by ``problem`` (solver glue), the commands and the GUI.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from shincad.assembly import poses as P
from shincad.assembly.library import ASSEMBLY_SUFFIX, SPEEDPAK, library
from shincad.assembly.model import Assembly, Component, Mate, MateRef
from shincad.assembly.solver import Entity

__all__ = [
    "Node",
    "Plan",
    "SEP",
    "alias_matrices",
    "anchor_frames",
    "component_record",
    "flexible_ids",
    "is_nested",
    "is_subassembly",
    "leaf_of_face",
    "locate",
    "leaves_of",
    "load_sub",
    "plan_for",
    "plans_of",
    "stored_poses",
    "top_id",
    "transform_entity",
    "world_pose",
    "virtual_components",
    "write_poses",
]

SEP = "/"
_MAX_DEPTH = 6
_SUB_CACHE: dict[str, tuple[Any, Assembly]] = {}


def is_nested(component_id: str | None) -> bool:
    return bool(component_id) and SEP in component_id  # type: ignore[operator]


def top_id(component_id: str) -> str:
    """The id of the component of the assembly itself that ``component_id`` lives in."""
    return component_id.split(SEP, 1)[0]


def is_subassembly(path: str) -> bool:
    return str(path).lower().endswith(ASSEMBLY_SUFFIX)


def load_sub(path: str | os.PathLike) -> Assembly | None:
    """The (solved) assembly record of a ``.shasm`` file, cached while the file stays the same; None when unreadable."""
    from shincad.assembly.fileio import load_assembly
    from shincad.assembly.model import get_assembly

    key = str(Path(path))
    try:
        info = Path(path).stat()
    except OSError:
        _SUB_CACHE.pop(key, None)
        return None
    stamp = (info.st_mtime_ns, info.st_size)
    cached = _SUB_CACHE.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        assembly = get_assembly(load_assembly(path))
    except Exception:  # noqa: BLE001  (a damaged subassembly is reported by the library when it is loaded)
        return None
    _SUB_CACHE[key] = (stamp, assembly)
    return assembly


@dataclass
class Node:
    """One component somewhere inside a subassembly."""

    id: str  # full id path, e.g. "comp3/comp1"
    name: str
    part_path: str
    config: str
    #: default pose relative to the frame of the top-level component (from the subassembly files)
    rel: np.ndarray
    is_sub: bool
    flexible: bool
    fixed: bool
    #: id of the frame it sits in (the top-level component or a nested subassembly)
    parent: str
    #: its id inside its own subassembly file
    local: str


def _children(frame_id: str, sub_path: str, frame_rel: np.ndarray, depth: int) -> list[Node]:
    if depth > _MAX_DEPTH:
        return []
    sub = load_sub(sub_path)
    if sub is None:
        return []
    out: list[Node] = []
    for comp in sub.components:
        if comp.suppressed:
            continue
        out.append(
            Node(
                f"{frame_id}{SEP}{comp.id}", comp.name, comp.part_path, comp.config,
                frame_rel @ P.from_list(comp.transform), is_subassembly(comp.part_path), comp.flexible,
                comp.fixed, frame_id, comp.id,
            )
        )
    return out


def walk(frame_id: str, sub_path: str, frame_rel: np.ndarray | None = None, depth: int = 0):  # noqa: ANN201
    """Every component below a subassembly, depth first (a subassembly before its own parts)."""
    base = np.eye(4) if frame_rel is None else frame_rel
    for node in _children(frame_id, sub_path, base, depth):
        yield node
        if node.is_sub:
            yield from walk(node.id, node.part_path, node.rel, depth + 1)


def find_node(assembly: Assembly, component_id: str) -> Node | None:
    """The nested component ``component_id`` of ``assembly`` (None when it does not exist)."""
    parts = component_id.split(SEP)
    try:
        top = assembly.component(parts[0])
    except KeyError:
        return None
    if len(parts) == 1 or not is_subassembly(top.part_path):
        return None
    frame_id, path, rel = top.id, top.part_path, np.eye(4)
    found: Node | None = None
    for depth, local in enumerate(parts[1:]):
        found = next((n for n in _children(frame_id, path, rel, depth) if n.local == local), None)
        if found is None:
            return None
        frame_id, path, rel = found.id, found.part_path, found.rel
    return found


def component_record(assembly: Assembly, component_id: str) -> Component:
    """A ``Component`` for a top-level or nested id (``KeyError`` when there is none); nested ones are synthetic."""
    if not is_nested(component_id):
        return assembly.component(component_id)
    node = find_node(assembly, component_id)
    if node is None:
        raise KeyError(f"找不到零組件 '{component_id}'")
    record = Component(node.id, node.name, node.part_path, P.to_list(node.rel))
    record.config = node.config
    return record


# ---------------------------------------------------------------------------
# plans: what a subassembly component turns into in the solver problem


@dataclass
class Plan:
    """What one subassembly component adds to the problem."""

    top: Component
    #: flexible only: the parts (and rigid / nested flexible subassemblies) that become bodies, in order
    bodies: list[Node] = field(default_factory=list)
    #: ids of the frames (the top component and nested flexible subassemblies)
    frames: set[str] = field(default_factory=set)
    #: nested id -> (body id, matrix from the part's own coordinates to the body's coordinates)
    aliases: dict[str, tuple[str, np.ndarray]] = field(default_factory=dict)
    #: the subassemblies' own mates, between the bodies above
    mates: list[Mate] = field(default_factory=list)
    #: (frame id, body id, pose of the body in the frame) -- the parts that are fixed in the subassembly
    locks: list[tuple[str, str, np.ndarray]] = field(default_factory=list)
    #: effective pose relative to the top component of every body (stored or from the files)
    rel: dict[str, np.ndarray] = field(default_factory=dict)


def plan_for(component: Component) -> Plan | None:
    """The plan of a subassembly component (None for a part or a suppressed component)."""
    if component.suppressed or not is_subassembly(component.part_path):
        return None
    plan = Plan(component)
    if component.flexible:
        plan.frames.add(component.id)
        plan.rel[component.id] = np.eye(4)
        _expand(plan, component.id, component.part_path, np.eye(4), 0)
    else:
        _aliases(plan, component.id, component.id, component.part_path, np.eye(4), 0)
    return plan


def _local_key(plan: Plan, body_id: str) -> str:
    return body_id[len(plan.top.id) + 1:]


def _expand(plan: Plan, frame_id: str, sub_path: str, frame_rel: np.ndarray, depth: int) -> None:
    sub = load_sub(sub_path)
    if sub is None or depth > _MAX_DEPTH:
        return
    stored = plan.top.sub_poses
    children = _children(frame_id, sub_path, np.eye(4), depth)
    ground = {n.id for n in children if n.fixed} or {n.id for n in children[:1]}
    for node in children:
        local = node.rel  # pose inside its subassembly file
        key = _local_key(plan, node.id)
        rel = P.from_list(stored[key]) if key in stored else frame_rel @ local
        plan.rel[node.id] = rel
        plan.bodies.append(node)
        if node.id in ground:
            plan.locks.append((frame_id, node.id, local))
        if node.is_sub:
            if node.flexible:
                plan.frames.add(node.id)
                _expand(plan, node.id, node.part_path, rel, depth + 1)
            else:
                _aliases(plan, node.id, node.id, node.part_path, np.eye(4), depth + 1)
    for mate in sub.mates:
        if not mate.suppressed:
            plan.mates.append(_mapped_mate(mate, frame_id))


def _aliases(plan: Plan, body_id: str, frame_id: str, sub_path: str, base: np.ndarray, depth: int) -> None:
    """Every part below a rigid subassembly points at its body (matrix = the part's pose inside the subassembly)."""
    if depth > _MAX_DEPTH:
        return
    for node in _children(frame_id, sub_path, base, depth):
        plan.aliases[node.id] = (body_id, node.rel)
        if node.is_sub:
            _aliases(plan, body_id, node.id, node.part_path, node.rel, depth + 1)


def _mapped_mate(mate: Mate, frame_id: str) -> Mate:
    """A mate of a subassembly file as a mate between the bodies of ``frame_id`` (ids carry the frame as a prefix)."""
    refs = []
    for ref in mate.refs:
        refs.append(
            MateRef(
                ref.kind,
                frame_id if ref.component is None else f"{frame_id}{SEP}{ref.component}",
                ref.selector, ref.name, ref.feature,
            )
        )
    mapped = Mate.from_dict(mate.to_dict())
    mapped.id = f"{frame_id}{SEP}{mate.id}"
    mapped.name = f"{frame_id}{SEP}{mate.name}"
    mapped.refs = refs
    if mate.type in ("gear", "rack_pinion", "screw"):
        mapped.data = None  # the axes / phase it captured are world values of the subassembly file
    return mapped


def plans_of(assembly: Assembly) -> dict[str, Plan]:
    """component id -> plan, for every active subassembly component."""
    plans: dict[str, Plan] = {}
    for component in assembly.components:
        plan = plan_for(component)
        if plan is not None:
            plans[component.id] = plan
    return plans


def flexible_ids(assembly: Assembly) -> set[str]:
    """Ids of the frames of every flexible subassembly (shown through their parts, no geometry of their own)."""
    found: set[str] = set()
    for plan in plans_of(assembly).values():
        if plan.top.flexible:
            found |= plan.frames
    return found


def virtual_components(assembly: Assembly, plans: dict[str, Plan] | None = None) -> list[Component]:
    """The bodies a flexible subassembly adds, as ``Component`` records at their world poses."""
    out: list[Component] = []
    for plan in (plans if plans is not None else plans_of(assembly)).values():
        if not plan.top.flexible:
            continue
        frame = P.from_list(plan.top.transform)
        for node in plan.bodies:
            record = Component(node.id, node.name, node.part_path, P.to_list(frame @ plan.rel[node.id]))
            record.config = node.config
            out.append(record)
    return out


def alias_matrices(assembly: Assembly, plans: dict[str, Plan] | None = None) -> dict[str, tuple[str, np.ndarray]]:
    found: dict[str, tuple[str, np.ndarray]] = {}
    for plan in (plans if plans is not None else plans_of(assembly)).values():
        found.update(plan.aliases)
    return found


def stored_poses(assembly: Assembly) -> dict[str, np.ndarray]:
    """Pose of every component and every body of a flexible subassembly, as stored in the document."""
    poses = {c.id: P.from_list(c.transform) for c in assembly.components}
    for record in virtual_components(assembly):
        poses[record.id] = P.from_list(record.transform)
    return poses


def world_pose(assembly: Assembly, component_id: str) -> np.ndarray | None:
    """World pose of a component, of a part of a flexible subassembly, or of a part inside a rigid subassembly."""
    poses = stored_poses(assembly)
    if component_id in poses:
        return poses[component_id]
    aliased = alias_matrices(assembly).get(component_id)
    if aliased is not None and aliased[0] in poses:
        return poses[aliased[0]] @ aliased[1]
    return None


def write_poses(assembly: Assembly, poses: dict[str, np.ndarray]) -> bool:
    """Store solved poses (components and flexible parts) into ``assembly``; True when something moved."""
    changed = False
    for component in assembly.components:
        pose = poses.get(component.id)
        if pose is None:
            continue
        if float(np.max(np.abs(P.from_list(component.transform) - pose))) > 1e-9:
            component.transform = P.to_list(pose)
            changed = True
    for plan in plans_of(assembly).values():
        top = assembly.component(plan.top.id)
        if not top.flexible:
            continue
        frame = poses.get(top.id)
        if frame is None:
            continue
        inverse = P.inverse(frame)
        for node in plan.bodies:
            pose = poses.get(node.id)
            if pose is None:
                continue
            rel = inverse @ pose
            key = _local_key(plan, node.id)
            old = top.sub_poses.get(key)
            if old is None or float(np.max(np.abs(P.from_list(old) - rel))) > 1e-9:
                top.sub_poses[key] = P.to_list(rel)
                changed = True
    return changed


def anchor_frames(assembly: Assembly) -> bool:
    """Pin the frame of every flexible subassembly to its grounded (first fixed) part, exactly.

    The frame has no geometry, it only exists to hold ``sub_poses``; the solver ties it to the grounded part with a
    lock, which is only as exact as the solve. Here the frame is set to ``pose(grounded part) @ inverse(where the
    part sits in the subassembly file)`` -- rotation included -- and the parts' poses relative to it are rewritten, so
    the world poses stay the same and repeated moves cannot make the frame wander. True when something was changed.
    """
    changed = False
    for plan in plans_of(assembly).values():
        top = assembly.component(plan.top.id)
        if not top.flexible or not plan.locks:
            continue
        frame_old = P.from_list(top.transform)
        ground = next(((body, local) for frame_id, body, local in plan.locks if frame_id == top.id), None)
        if ground is None:
            continue
        body_id, local = ground
        key = _local_key(plan, body_id)
        if key not in top.sub_poses:
            continue
        world = {node.id: frame_old @ P.from_list(top.sub_poses[_local_key(plan, node.id)])
                 for node in plan.bodies if _local_key(plan, node.id) in top.sub_poses}
        frame_new = world[body_id] @ P.inverse(local)
        if float(np.max(np.abs(frame_new - frame_old))) < 1e-10:
            continue
        top.transform = P.to_list(frame_new)
        inverse = P.inverse(frame_new)
        for node_id, pose in world.items():
            top.sub_poses[_local_key(plan, node_id)] = P.to_list(inverse @ pose)
        changed = True
    return changed


# ---------------------------------------------------------------------------
# geometry helpers


def transform_entity(entity: Entity, matrix: np.ndarray) -> Entity:
    """``entity`` (in a part's own coordinates) in the coordinates of the body the part sits in."""
    rot, shift = matrix[:3, :3], matrix[:3, 3]
    path = None if entity.path is None else entity.path @ rot.T + shift
    direction = None if entity.direction is None else rot @ entity.direction
    return Entity(entity.kind, rot @ entity.point + shift, direction, entity.radius, path, entity.circle)


@dataclass(frozen=True)
class Leaf:
    """A part inside a (rigid) subassembly compound: where its faces / edges / vertices start in the compound."""

    id: str
    name: str
    faces: tuple[int, int]
    edges: tuple[int, int]
    vertices: tuple[int, int]
    #: SpeedPak shells only: the index in the full part of each face / edge / vertex of the shell (empty = the same index).
    face_map: tuple[int, ...] = ()
    edge_map: tuple[int, ...] = ()
    vertex_map: tuple[int, ...] = ()


def leaves_of(component: Component) -> list[Leaf]:
    """The parts of a rigid subassembly in the order their faces appear in the compound shape."""
    if component.suppressed or not is_subassembly(component.part_path):
        return []
    if component.config == SPEEDPAK:
        return _shell_leaves(component)
    out: list[Leaf] = []
    face_at = edge_at = vertex_at = 0
    for node in walk(component.id, component.part_path):
        if node.is_sub:
            continue
        shape, _error = library.load(node.part_path, node.config)
        if shape is None:
            continue
        nf, ne, nv = len(shape.Faces()), len(shape.Edges()), len(shape.Vertices())
        out.append(
            Leaf(node.id, node.name, (face_at, face_at + nf), (edge_at, edge_at + ne), (vertex_at, vertex_at + nv))
        )
        face_at, edge_at, vertex_at = face_at + nf, edge_at + ne, vertex_at + nv
    return out


def _shell_leaves(component: Component) -> list[Leaf]:
    out: list[Leaf] = []
    face_at = edge_at = vertex_at = 0
    for piece in library.shell_leaves(component.part_path):
        nf, ne, nv = len(piece.faces), len(piece.edges), len(piece.vertices)
        out.append(
            Leaf(
                f"{component.id}{SEP}{piece.local_id}", piece.name, (face_at, face_at + nf), (edge_at, edge_at + ne),
                (vertex_at, vertex_at + nv), piece.faces, piece.edges, piece.vertices,
            )
        )
        face_at, edge_at, vertex_at = face_at + nf, edge_at + ne, vertex_at + nv
    return out


def locate(assembly: Assembly, component_id: str, kind: str, index: int) -> tuple[str, int]:
    """The part a picked face / edge / vertex really belongs to: a pick on a rigid subassembly's compound
    (``component_id`` = the subassembly) becomes (nested id of the part, index in that part); anything else is kept."""
    try:
        component = assembly.component(component_id)
    except KeyError:
        return component_id, index
    if component.flexible or component.suppressed or not is_subassembly(component.part_path):
        return component_id, index
    found = leaf_of_face(component, kind, index)
    return found if found is not None else (component_id, index)


def leaf_of_face(component: Component, kind: str, index: int) -> tuple[str, int] | None:
    """(nested id, index inside that part) of face / edge / vertex ``index`` of a rigid subassembly's compound."""
    slot = {"face": "faces", "edge": "edges", "vertex": "vertices"}.get(kind)
    if slot is None:
        return None
    for leaf in leaves_of(component):
        lo, hi = getattr(leaf, slot)
        if lo <= index < hi:
            mapping = getattr(leaf, {"faces": "face_map", "edges": "edge_map", "vertices": "vertex_map"}[slot])
            return leaf.id, mapping[index - lo] if mapping else index - lo
    return None
