"""From an :class:`Assembly` to a solver problem, and the rebuild hook that keeps it solved.

``refresh`` is what ``Document.rebuild_all`` calls for an assembly document: it loads the part
shapes, solves the mates starting from the stored component poses, writes the solved poses back
(only when they really moved) and records a status (per mate, per component, degrees of freedom).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import cadquery
import numpy as np

from shincad.assembly import poses as P
from shincad.assembly.entities import MateReferenceError, entity_from_ref
from shincad.assembly.library import library
from shincad.assembly.model import FEATURE_KINDS, MATE_LABELS, Assembly, Component, Mate
from shincad.assembly.solver import (
    TANGENT_HELP,
    Body,
    Constraint,
    Entity,
    analyze,
    diagnose,
    mate_is_valid,
    solve,
    tangent_error,
)

__all__ = [
    "AssemblyStatus",
    "ComponentStatus",
    "Problem",
    "auto_alignment",
    "reference_axis_for",
    "build_problem",
    "component_shapes",
    "get_status",
    "refresh",
    "settle_mate",
    "TrialResult",
    "try_mate",
    "world_shape",
]

_logger = logging.getLogger("shincad.assembly")

ShapeOf = Callable[[Component], tuple[cadquery.Shape | None, str]]


@dataclass
class ComponentStatus:
    #: "fixed" | "fully_defined" | "under_defined" | "suppressed" | "error"
    state: str
    message: str = ""
    dof: int = 0
    rotational: int = 0
    translational: int = 0


@dataclass
class AssemblyStatus:
    components: dict[str, ComponentStatus] = field(default_factory=dict)
    #: mate id -> (state "ok" | "error" | "suppressed", message)
    mates: dict[str, tuple[str, str]] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)
    total_dof: int = 0
    solved: bool = True
    conflict: str | None = None  # id of the mate that could not be satisfied


def library_shape(component: Component) -> tuple[cadquery.Shape | None, str]:
    return library.load(component.part_path)


@dataclass
class Problem:
    assembly: Assembly
    bodies: list[Body]
    index: dict[str, int]
    constraints: list[Constraint]
    #: mate id -> why it could not be turned into a constraint
    mate_errors: dict[str, str]
    shapes: dict[str, cadquery.Shape | None]
    component_errors: dict[str, str]

    def constraint_of(self, mate_id: str) -> Constraint | None:
        return next((c for c in self.constraints if c.id == mate_id), None)

    def poses(self) -> dict[str, np.ndarray]:
        return {cid: self.bodies[i].pose for cid, i in self.index.items()}


def component_shapes(
    assembly: Assembly, shape_of: ShapeOf = library_shape
) -> tuple[dict[str, cadquery.Shape | None], dict[str, str]]:
    shapes: dict[str, cadquery.Shape | None] = {}
    errors: dict[str, str] = {}
    for component in assembly.components:
        if component.suppressed:
            shapes[component.id] = None
            continue
        shape, error = shape_of(component)
        shapes[component.id] = shape
        if shape is None:
            errors[component.id] = error or "沒有實體"
    return shapes, errors


def world_shape(shape: cadquery.Shape, pose: np.ndarray) -> cadquery.Shape:
    """``shape`` moved by the 4x4 ``pose`` (a new shape; the part's own shape stays untouched)."""
    from OCP.gp import gp_Trsf

    trsf = gp_Trsf()
    trsf.SetValues(*[float(v) for v in pose[:3].ravel()])
    return shape.moved(cadquery.Location(trsf))


def _mate_name(mate: Mate) -> str:
    return mate.name


def build_problem(assembly: Assembly, shape_of: ShapeOf = library_shape) -> Problem:
    shapes, component_errors = component_shapes(assembly, shape_of)
    active = [c for c in assembly.components if not c.suppressed]
    index = {c.id: i for i, c in enumerate(active)}
    bodies = [Body(c.id, P.from_list(c.transform), c.fixed) for c in active]
    constraints: list[Constraint] = []
    errors: dict[str, str] = {}
    for mate in assembly.mates:
        if mate.suppressed:
            continue
        involved = mate.components()
        if any(cid not in index for cid in involved):
            if all(cid in {c.id for c in assembly.components} for cid in involved):
                continue  # one of its components is suppressed: the mate rests with it
            errors[mate.id] = "結合參考的零組件已不存在"
            continue
        try:
            constraint = _constraint_of(mate, index, shapes, bodies, assembly)
        except MateReferenceError as exc:
            errors[mate.id] = str(exc)
            continue
        if constraint is not None:
            constraints.append(constraint)
    return Problem(assembly, bodies, index, constraints, errors, shapes, component_errors)


def _datums_of(assembly: Assembly, ref: Any) -> tuple:
    """Reference planes/axes of the part behind ``ref`` (only looked up for ``ref_plane``/``ref_axis``)."""
    if ref.kind not in FEATURE_KINDS or ref.component is None:
        return ()
    return library.datums(assembly.component(ref.component).part_path)


def _constraint_of(
    mate: Mate, index: dict[str, int], shapes: dict[str, cadquery.Shape | None], bodies: list[Body],
    assembly: Assembly,
) -> Constraint | None:
    ref_a, ref_b = mate.refs
    a = index[ref_a.component] if ref_a.component else -1
    b = index[ref_b.component] if ref_b.component else -1
    if mate.type == "lock":
        if a == b:
            raise MateReferenceError("鎖定需要兩個不同的零組件")
        relative = mate.relative
        if relative is None:
            base_a = np.eye(4) if a < 0 else bodies[a].pose
            base_b = np.eye(4) if b < 0 else bodies[b].pose
            rel = P.inverse(base_a) @ base_b
        else:
            rel = P.from_list(relative)
        return Constraint(mate.id, "lock", a, b, relative=rel)
    ea = entity_from_ref(ref_a, shapes.get(ref_a.component) if ref_a.component else None, _datums_of(assembly, ref_a))
    eb = entity_from_ref(ref_b, shapes.get(ref_b.component) if ref_b.component else None, _datums_of(assembly, ref_b))
    assert ea is not None and eb is not None
    if a == b:
        raise MateReferenceError("結合的兩個參考不可屬於同一個零組件")
    if not mate_is_valid(mate.type, ea.kind, eb.kind):
        hint = f"。{TANGENT_HELP}" if mate.type == "tangent" else ""
        raise MateReferenceError(
            f"「{MATE_LABELS[mate.type]}」結合不適用於這兩種幾何（{_kind_text(ea)}、{_kind_text(eb)}）{hint}"
        )
    if mate.type == "tangent":
        reason = tangent_error(ea, eb)
        if reason is not None:
            raise MateReferenceError(reason)
    ref_dir = None if mate.ref_dir is None or mate.type != "angle" else np.array(mate.ref_dir, dtype=float)
    return Constraint(
        mate.id, mate.type, a, b, ea, eb, value=mate.value, flip=mate.flip, aligned=mate.aligned, ref_dir=ref_dir
    )


def _kind_text(entity: Entity) -> str:
    if entity.kind == "plane":
        return "平面"
    if entity.kind == "line":
        return "圓柱／圓形邊的軸線" if entity.radius is not None else "直線"
    return "球面" if entity.radius is not None else "點"


def auto_alignment(constraint: Constraint, poses: list[np.ndarray]) -> bool:
    """Alignment that fits the current positions best: same direction when the directions agree."""
    ea, eb = constraint.ea, constraint.eb
    if constraint.type == "tangent" and ea is not None and eb is not None and "plane" in (ea.kind, eb.kind):
        return _tangent_side_is_outside(constraint, poses)
    if ea is None or eb is None or ea.direction is None or eb.direction is None:
        return True
    pose_a = np.eye(4) if constraint.a < 0 else poses[constraint.a]
    pose_b = np.eye(4) if constraint.b < 0 else poses[constraint.b]
    return float((pose_a[:3, :3] @ ea.direction) @ (pose_b[:3, :3] @ eb.direction)) >= 0.0


def _tangent_side_is_outside(constraint: Constraint, poses: list[np.ndarray]) -> bool:
    """Plane-cylinder / plane-sphere tangent: aligned when the curved body sits on the normal side of the plane."""
    assert constraint.ea is not None and constraint.eb is not None
    ea, eb = constraint.ea, constraint.eb
    pa = np.eye(4) if constraint.a < 0 else poses[constraint.a]
    pb = np.eye(4) if constraint.b < 0 else poses[constraint.b]
    if ea.kind != "plane":
        ea, eb, pa, pb = eb, ea, pb, pa
    assert ea.direction is not None
    normal = pa[:3, :3] @ ea.direction
    delta = pb[:3, :3] @ eb.point + pb[:3, 3] - (pa[:3, :3] @ ea.point + pa[:3, 3])
    return float(normal @ delta) >= 0.0


def reference_axis_for(constraint: Constraint, poses: list[np.ndarray]) -> list[float]:
    """Axis (in the frame of body ``a``) an angle mate is signed about, from the current positions.

    It is the normalised cross product of the two directions, so the current angle reads positive and the
    mate keeps turning the same way; parallel directions get a fixed perpendicular instead.
    """
    ea, eb = constraint.ea, constraint.eb
    pose_a = np.eye(4) if constraint.a < 0 else poses[constraint.a]
    pose_b = np.eye(4) if constraint.b < 0 else poses[constraint.b]
    d1 = pose_a[:3, :3] @ ea.direction if ea is not None and ea.direction is not None else np.array([0.0, 0, 1])
    d2 = pose_b[:3, :3] @ eb.direction if eb is not None and eb.direction is not None else np.array([1.0, 0, 0])
    u = d2 if constraint.aligned else -d2
    axis = np.cross(d1, u)
    if float(np.linalg.norm(axis)) < 1e-6:
        helper = np.array([1.0, 0.0, 0.0]) if abs(d1[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        axis = np.cross(d1, helper)
    axis = axis / float(np.linalg.norm(axis))
    local = axis if constraint.a < 0 else pose_a[:3, :3].T @ axis
    return [float(v) for v in local]


def settle_mate(assembly: Assembly, mate: Mate, alignment: str = "auto") -> str | None:
    """Fix what a new mate leaves open, in place: "auto" alignment from the current positions and a
    lock's relative pose. ``mate`` must already be in ``assembly.mates``. Returns an error text or None."""
    mate.aligned = alignment != "anti_aligned"
    problem = build_problem(assembly)
    if mate.id in problem.mate_errors:
        return problem.mate_errors[mate.id]
    constraint = problem.constraint_of(mate.id)
    if constraint is None:
        return None
    if alignment == "auto":
        mate.aligned = auto_alignment(constraint, [b.pose for b in problem.bodies])
    if mate.type == "lock":
        assert constraint.relative is not None
        mate.relative = P.to_list(constraint.relative)
    if mate.type == "angle" and mate.ref_dir is None:
        mate.ref_dir = reference_axis_for(constraint, [b.pose for b in problem.bodies])
    return None


@dataclass
class TrialResult:
    ok: bool
    message: str = ""
    poses: dict[str, np.ndarray] = field(default_factory=dict)
    aligned: bool = True
    dof: int = 0


def try_mate(assembly: Assembly, mate: Mate, alignment: str = "auto") -> TrialResult:
    """Solve ``assembly`` with ``mate`` added, without touching ``assembly`` (the PropertyManager preview)."""
    trial = Assembly.from_dict(assembly.to_dict())
    candidate = Mate.from_dict(mate.to_dict())
    trial.mates.append(candidate)
    error = settle_mate(trial, candidate, alignment)
    if error is not None:
        return TrialResult(False, error)
    problem = build_problem(trial)
    result = solve(problem.bodies, problem.constraints)
    if not result.converged:
        diagnosis = diagnose(problem.bodies, problem.constraints)
        if diagnosis.conflict is not None:
            return TrialResult(False, _conflict_message(trial, diagnosis.conflict, diagnosis.related))
        return TrialResult(False, "結合無法求解")
    for body, pose in zip(problem.bodies, result.poses):
        body.pose = pose
    report = analyze(problem.bodies, problem.constraints)
    poses = {cid: result.poses[i].copy() for cid, i in problem.index.items()}
    return TrialResult(True, "", poses, candidate.aligned, report.total)


# ---------------------------------------------------------------------------
# rebuild hook


def get_status(document: Any) -> AssemblyStatus:
    status = document.runtime.get("assembly")
    return status if isinstance(status, AssemblyStatus) else AssemblyStatus()


def _conflict_message(assembly: Assembly, mate_id: str, related: list[str]) -> str:
    mate = assembly.mate(mate_id)
    others = "、".join(f"「{assembly.mate(r).name}」" for r in related)
    if others:
        return f"結合「{_mate_name(mate)}」與先前的結合 {others} 衝突，無法同時滿足（過度定義）"
    return f"結合「{_mate_name(mate)}」無法滿足（它的幾何條件本身不可能成立）"


def refresh(document: Any, shape_of: ShapeOf = library_shape) -> AssemblyStatus | None:
    """Solve the document's assembly and record its status; poses are written back when they moved."""
    if document.assembly_data is None:
        document.runtime.pop("assembly", None)
        document.runtime.pop("warnings", None)
        return None
    status = AssemblyStatus()
    try:
        assembly = Assembly.from_dict(document.assembly_data)
    except ValueError as exc:
        status.messages.append(f"組合件資料損毀：{exc}")
        status.solved = False
        document.runtime["assembly"] = status
        document.runtime["warnings"] = list(status.messages)
        return status
    problem = build_problem(assembly, shape_of)
    for component in assembly.components:
        if component.suppressed:
            status.components[component.id] = ComponentStatus("suppressed")
        elif component.id in problem.component_errors:
            message = problem.component_errors[component.id]
            status.components[component.id] = ComponentStatus("error", message)
            status.messages.append(f"零組件「{component.name}」：{message}")
    for mate in assembly.mates:
        if mate.suppressed:
            status.mates[mate.id] = ("suppressed", "")
        elif mate.id in problem.mate_errors:
            status.mates[mate.id] = ("error", problem.mate_errors[mate.id])
            status.messages.append(f"結合「{mate.name}」：{problem.mate_errors[mate.id]}")
        else:
            status.mates[mate.id] = ("ok", "")
    result = solve(problem.bodies, problem.constraints)
    bodies = problem.bodies
    if result.converged:
        for body, pose in zip(bodies, result.poses):
            body.pose = pose
        _write_back(document, assembly, problem)
        report = analyze(bodies, problem.constraints)
        status.total_dof = report.total
        for cid, i in problem.index.items():
            if cid in status.components:
                continue
            dof = report.bodies[bodies[i].id]
            status.components[cid] = ComponentStatus(
                dof.status, "", dof.dof, dof.rotational, dof.translational
            )
    else:
        status.solved = False
        diagnosis = diagnose(bodies, problem.constraints)
        if diagnosis.conflict is not None:
            status.conflict = diagnosis.conflict
            message = _conflict_message(assembly, diagnosis.conflict, diagnosis.related)
            status.mates[diagnosis.conflict] = ("error", message)
            status.messages.append(message)
        else:
            status.messages.append("結合無法求解")
        for cid in problem.index:
            status.components.setdefault(cid, ComponentStatus("under_defined"))
    document.runtime["assembly"] = status
    document.runtime["warnings"] = list(status.messages)
    return status


def _write_back(document: Any, assembly: Assembly, problem: Problem) -> None:
    changed = False
    for component in assembly.components:
        i = problem.index.get(component.id)
        if i is None:
            continue
        old = P.from_list(component.transform)
        new = problem.bodies[i].pose
        if float(np.max(np.abs(old - new))) > 1e-9:
            component.transform = P.to_list(new)
            changed = True
    if changed:
        document.assembly_data = assembly.to_dict()


def install_hook() -> None:
    """Register ``refresh`` as a rebuild hook of every ``Document`` (idempotent)."""
    from shincad.core.document import Document

    if _rebuild_hook not in Document.rebuild_hooks:
        Document.rebuild_hooks.append(_rebuild_hook)


def _rebuild_hook(document: Any) -> None:
    if document.assembly_data is not None or "assembly" in document.runtime:
        refresh(document)


install_hook()
