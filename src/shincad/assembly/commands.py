"""Assembly commands (undoable, schema-validated, shared by the GUI and the AI assistant).

All of them work on a document that holds an assembly (``Document.assembly_data``); the Session
re-solves the mates after every command (``problem.refresh``), so a handler only edits the data
and, where the user's intent is a position (``component_move``), asks the solver for the closest
position the mates allow.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from shincad.assembly import poses as P
from shincad.assembly.entities import MateReferenceError, describe_ref, make_ref
from shincad.assembly.bom import BOM_MODES, build_bom, write_bom_csv
from shincad.assembly.interference import DEFAULT_TOLERANCE, check_interference
from shincad.assembly import nested
from shincad.assembly.explode_commands import register_explode_commands
from shincad.assembly.wave_af_commands import register_wave_af_commands
from shincad.assembly.wave_y_commands import register_wave_y_commands
from shincad.assembly.library import library
from shincad.assembly.keyframes import PROFILES
from shincad.assembly.model import (
    LIMIT_TYPES,
    MATE_LABELS,
    MATE_TYPES,
    Assembly,
    Component,
    Mate,
    MateRef,
    Motor,
    get_assembly,
    ref_count_range,
    set_assembly,
)
from shincad.assembly.problem import (
    build_problem,
    component_shapes,
    get_status,
    install_hook,
    refresh,
    settle_mate,
    world_shape,
)
from shincad.assembly.routing_commands import drop_component, register_routing_commands
from shincad.assembly.solver import drag_pose
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]

PART_SUFFIX = ".shcad"
ASSEMBLY_SUFFIX = ".shasm"
#: Mates whose ``value`` is a ratio / travel per turn / pitch and whose data (axes, phase) is captured on creation.
COUPLING_TYPES = ("gear", "rack_pinion", "screw")
_PLACE_GAP = 20.0  # mm between a newly inserted component and the ones already there

_REF_SCHEMA = {
    "type": "object",
    "description": (
        "結合的一個參考。kind：face（面）、edge（邊）、vertex（頂點）、plane（零組件的前／上／右基準面，需 name）、"
        "origin（零組件原點）、ref_plane（零件裡自建的基準面特徵）、ref_axis（零件裡的基準軸特徵）、"
        "component（整個零組件，用於鎖定）、curve（組合件的 3D 曲線，只用於路徑結合，以 name 指定曲線 id）。component：零組件 id，"
        "子組合件裡的零組件用 id 路徑（例如 comp3/comp1）；"
        "省略表示組合件本身的原點與基準面（kind 只能是 plane 或 origin）。"
        "face／edge／vertex 以零件目前的編號 index 指定（可用 component_geometry 查詢）；"
        "ref_plane／ref_axis 以 feature（特徵 id 或名稱，component_geometry 的 datums 列出）指定。"
        "name：top／front／right。"
    ),
    "properties": {
        "kind": {
            "type": "string",
            "enum": ["face", "edge", "vertex", "plane", "origin", "component", "ref_plane", "ref_axis", "curve"],
        },
        "component": {"type": "string", "description": "零組件 id（省略＝組合件本身）"},
        "index": {"type": "integer", "description": "面／邊／頂點在零件上的編號"},
        "name": {"type": "string", "description": "基準面名稱 top／front／right；kind 是 curve 時為組合件曲線的 id（或名稱）"},
        "feature": {"type": "string", "description": "基準面／基準軸特徵的 id 或名稱（kind 為 ref_plane／ref_axis 時）"},
    },
    "required": ["kind"],
}


# ---------------------------------------------------------------------------
# helpers


def _assembly(document: "Document") -> Assembly:
    try:
        return get_assembly(document)
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _component(assembly: Assembly, component_id: str) -> Component:
    """A component of the assembly; ``"comp3/comp1"`` (a part inside a subassembly) gives a synthetic record."""
    try:
        return nested.component_record(assembly, component_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None


def _pose_from(params: dict, base: np.ndarray | None = None) -> np.ndarray | None:
    """Pose from ``transform`` or ``position`` (mm) and ``rotation`` (degrees about X, Y, Z)."""
    if params.get("transform") is not None:
        try:
            return P.from_list(params["transform"])
        except ValueError as exc:
            raise CommandError(str(exc)) from None
    position, rotation = params.get("position"), params.get("rotation")
    if position is None and rotation is None:
        return None
    pose = P.identity() if base is None else base.copy()
    if rotation is not None:
        rx, ry, rz = (math.radians(v) for v in rotation)
        rot = P.rotation_exp(np.array([0.0, 0.0, rz])) @ P.rotation_exp(np.array([0.0, ry, 0.0]))
        rot = rot @ P.rotation_exp(np.array([rx, 0.0, 0.0]))
        pose[:3, :3] = rot
    if position is not None:
        pose[:3, 3] = position
    return pose


def _commit(document: "Document", assembly: Assembly) -> None:
    set_assembly(document, assembly)


def _solved(document: "Document"):  # noqa: ANN202
    status = refresh(document)
    assert status is not None
    return status


def _next_name(existing: list[str], stem: str) -> str:
    used = {name for name in existing}
    n = 1
    while f"{stem}{n}" in used:
        n += 1
    return f"{stem}{n}"


def _shape_of(assembly: Assembly, component_id: str | None, shapes: dict) -> Any:
    return shapes.get(component_id) if component_id else None


def _make_ref(assembly: Assembly, shapes: dict, spec: dict) -> MateRef:
    component_id = spec.get("component")
    if component_id is not None:
        _component(assembly, component_id)
    elif spec.get("kind") not in ("plane", "origin", "curve"):
        raise CommandError("面、邊、頂點與整個零組件的參考需要指定零組件 (component)")
    record = _component(assembly, component_id) if component_id else None
    datums = library.datums(record.part_path, record.config) if record is not None else ()
    shape = _shape_of(assembly, component_id, shapes)
    if shape is None and record is not None and nested.is_nested(component_id):
        shape = library.load(record.part_path, record.config)[0]
    if record is not None and component_id in nested.flexible_ids(assembly) and spec.get("kind") in ("face", "edge", "vertex"):
        raise CommandError("彈性子組合件本身沒有幾何，請改選它裡面的零組件（例如 comp3/comp1）的面、邊或頂點")
    try:
        ref = make_ref(shape, component_id, spec, datums)
    except MateReferenceError as exc:
        raise CommandError(str(exc)) from None
    from shincad.assembly import speedpak

    reason = speedpak.check_ref(assembly, ref)  # a SpeedPak subassembly mates to the faces it keeps only
    if reason:
        raise CommandError(reason)
    return ref


def _placement_offset(assembly: Assembly, shape: Any, shapes: dict) -> float:
    """X shift that puts a new component's box beside the existing ones."""
    right = None
    for component in assembly.components:
        existing = shapes.get(component.id)
        if component.suppressed or existing is None:
            continue
        moved = world_shape(existing, P.from_list(component.transform)).BoundingBox().xmax
        right = moved if right is None else max(right, moved)
    if right is None:
        return 0.0
    return right + _PLACE_GAP - shape.BoundingBox().xmin


# ---------------------------------------------------------------------------
# component commands


def _cmd_component_insert(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    path = Path(params["path"])
    if path.suffix.lower() not in (PART_SUFFIX, ASSEMBLY_SUFFIX):
        raise CommandError(f"零件檔必須是 {PART_SUFFIX} 檔（子組合件是 {ASSEMBLY_SUFFIX} 檔）：'{path}'")
    path = path.resolve()
    shape, error = library.load(path)
    if shape is None:
        raise CommandError(error)
    first = not assembly.components
    pose = _pose_from(params)
    if pose is None:
        pose = P.identity()
        if not first:
            shapes, _ = component_shapes(assembly)
            pose[0, 3] = _placement_offset(assembly, shape, shapes)
    same = sum(1 for c in assembly.components if Path(c.part_path) == path)
    name = (params.get("name") or "").strip() or f"{path.stem}-{same + 1}"
    fixed = params.get("fixed")
    component = Component(
        id=document.new_id("comp"),
        name=name,
        part_path=str(path),
        transform=P.to_list(pose),
        fixed=first if fixed is None else bool(fixed),
    )
    assembly.components.append(component)
    _commit(document, assembly)
    _solved(document)
    data = {"component_id": component.id, "name": component.name, "fixed": component.fixed}
    if params.get("auto_mate"):
        from shincad.assembly.smart_mates import auto_mate_component

        data["auto_mates"] = auto_mate_component(document, component.id)
    return data


def _cmd_component_move(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    component = _component(assembly, params["component_id"])
    current = P.from_list(component.transform)
    if nested.is_nested(component.id):
        virtual = nested.stored_poses(assembly)
        if component.id not in virtual:
            raise CommandError("只有彈性子組合件裡的零組件可以個別移動（請先用 component_flexible 把子組合件設為彈性）")
        current = virtual[component.id]
    if component.fixed:
        raise CommandError(f"零組件「{component.name}」是固定的，請先設為浮動再移動")
    if component.derived:
        raise CommandError(f"零組件「{component.name}」是零組件排列產生的複製品，請移動它的種子零組件")
    if component.suppressed:
        raise CommandError(f"零組件「{component.name}」已被抑制")
    target = _pose_from(params, current)
    if target is None:
        raise CommandError("需要 position、rotation 或 transform")
    problem = build_problem(assembly)
    index = problem.index[component.id]
    result = drag_pose(problem.bodies, problem.constraints, index, target)
    if not result.converged:
        raise CommandError("移動後結合無法滿足")
    nested.write_poses(assembly, {body.id: pose for body, pose in zip(problem.bodies, result.poses)})
    _commit(document, assembly)
    _solved(document)
    pose = result.poses[index]
    return {
        "component_id": component.id,
        "position": [float(v) for v in pose[:3, 3]],
        "reached_target": bool(np.max(np.abs(pose - target)) < 1e-3),
    }


def _cmd_component_delete(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    component = _component(assembly, params["component_id"])
    removed = [component.id, *_drop_from_patterns(assembly, component)]
    gone_mates = [m for m in assembly.mates if {nested.top_id(c) for c in m.components()} & set(removed)]
    assembly.mates = [m for m in assembly.mates if m not in gone_mates]
    assembly.motors = [m for m in assembly.motors if m.component not in removed]
    for key in assembly.timeline.keys:  # a deleted component leaves the 動作研究 keyframes too
        for gone in removed:
            key.poses.pop(gone, None)
    for gone in removed:
        _forget_component(assembly, gone)
    drop_component(assembly)
    for step in assembly.explode.steps:
        step.components = [c for c in step.components if c not in removed]
    assembly.explode.steps = [
        st for st in assembly.explode.steps
        if st.components and not (st.direction.get("ref", {}).get("component") in removed)
    ]
    _commit(document, assembly)
    return {"removed_mates": [m.id for m in gone_mates], "removed_components": removed[1:]}


def _drop_from_patterns(assembly: Assembly, component: Component) -> list[str]:
    """A deleted seed takes its pattern and instances with it; a deleted instance just leaves its pattern."""
    gone: list[str] = []
    for pattern in list(assembly.patterns):
        if pattern.seed == component.id:
            gone.extend(pattern.instances)
            assembly.patterns.remove(pattern)
        elif component.id in pattern.instances:
            pattern.instances.remove(component.id)
            if not pattern.instances:
                assembly.patterns.remove(pattern)
    return gone


def _forget_component(assembly: Assembly, component_id: str) -> None:
    """Remove ``component_id`` from the lists of the assembly features and the explode steps."""
    assembly.components = [c for c in assembly.components if c.id != component_id]
    for feature in assembly.features:
        feature.components = [c for c in feature.components if c != component_id]
        feature.propagated = [c for c in feature.propagated if c != component_id]
    assembly.mates = [m for m in assembly.mates if component_id not in {nested.top_id(c) for c in m.components()}]
    for step in assembly.explode.steps:
        step.components = [c for c in step.components if c != component_id]
    assembly.explode.steps = [st for st in assembly.explode.steps if st.components]


def _cmd_component_fix(document: "Document", params: dict) -> dict:
    return _set_fixed(document, params["component_id"], True)


def _cmd_component_float(document: "Document", params: dict) -> dict:
    return _set_fixed(document, params["component_id"], False)


def _set_fixed(document: "Document", component_id: str, fixed: bool) -> dict:
    assembly = _assembly(document)
    _component(assembly, component_id).fixed = fixed
    _commit(document, assembly)
    return {"component_id": component_id, "fixed": fixed}


def _cmd_component_suppress(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    _component(assembly, params["component_id"]).suppressed = params["suppressed"]
    _commit(document, assembly)
    return {"component_id": params["component_id"], "suppressed": params["suppressed"]}


def _cmd_component_rename(document: "Document", params: dict) -> None:
    assembly = _assembly(document)
    name = params["name"].strip()
    if not name:
        raise CommandError("零組件名稱不可只有空白")
    _component(assembly, params["component_id"]).name = name
    _commit(document, assembly)


# ---------------------------------------------------------------------------
# mate commands


def _mate_stem(mate_type: str) -> str:
    return MATE_LABELS[mate_type]


def _check_solved(document: "Document", assembly: Assembly, mate: Mate | None = None) -> None:
    status = _solved(document)
    if mate is not None:
        state, message = status.mates.get(mate.id, ("ok", ""))
        if state == "error":
            raise CommandError(message)
    if not status.solved:
        raise CommandError(status.messages[-1] if status.messages else "結合無法求解")


def _cmd_mate_add(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    mate_type = params["type"]
    low, high = ref_count_range(mate_type)
    if not low <= len(params["refs"]) <= high:
        raise CommandError(
            f"「{MATE_LABELS[mate_type]}」結合需要 {low}{'' if low == high else f'～{high}'} 個參考 (refs)"
            f"（{_REF_ROLES.get(mate_type, '兩個參考')}）"
        )
    shapes, _ = component_shapes(assembly, only={nested.top_id(spec["component"]) for spec in params["refs"] if spec.get("component")})
    for spec in params["refs"]:
        owner = next((c for c in assembly.components if c.id == nested.top_id(spec.get("component") or "")), None)
        if owner is not None and owner.derived:
            raise CommandError(f"零組件「{owner.name}」是零組件排列產生的複製品，不能結合；請改對種子零組件結合")
    refs = [_make_ref(assembly, shapes, spec) for spec in params["refs"]]
    if mate_type == "lock" and any(r.kind != "component" for r in refs):
        refs = [MateRef("component", r.component) for r in refs]
    mate = Mate(
        id=document.new_id("mate"),
        type=mate_type,
        name=(params.get("name") or "").strip()
        or _next_name([m.name for m in assembly.mates], _mate_stem(mate_type)),
        refs=refs,
        value=float(params.get("value", 0.0)),
        flip=bool(params.get("flip", False)),
    )
    _apply_limits(mate, params)
    assembly.mates.append(mate)
    error = settle_mate(assembly, mate, params.get("alignment", "auto"))
    if error is not None:
        raise CommandError(error)
    if params.get("reverse_ref") and mate.type == "angle" and mate.ref_dir is not None:
        mate.ref_dir = [-float(v) for v in mate.ref_dir]
    _commit(document, assembly)
    _check_solved(document, assembly, mate)
    status = get_status(document)
    return {
        "mate_id": mate.id,
        "name": mate.name,
        "aligned": mate.aligned,
        "degrees_of_freedom": status.total_dof,
    }


_REF_ROLES = {
    "width": "依序：寬度的兩個面、凸耳的兩個面",
    "symmetric": "依序：兩個要對稱的實體、對稱平面",
    "path": "依序：點（頂點／原點）、路徑的一條或多條邊（同一個零組件）或一條組合件曲線（kind=curve）",
    "gear": "依序：兩個齒輪的圓柱面或圓形邊",
    "rack_pinion": "依序：小齒輪的圓柱面或圓形邊、齒條的直線邊或軸線",
    "screw": "依序：旋轉的螺桿軸、沿軸移動的螺帽軸",
}


def _apply_limits(mate: Mate, params: dict) -> None:
    """``min`` / ``max`` (距離／角度範圍) of a distance or angle mate; ``clear_limits`` removes them."""
    if params.get("clear_limits"):
        mate.limit_min = mate.limit_max = None
    wants = "min" in params or "max" in params
    if wants and mate.type not in LIMIT_TYPES:
        raise CommandError("只有距離與角度結合可以設定範圍（min／max）")
    if "min" in params:
        mate.limit_min = None if params["min"] is None else float(params["min"])
    if "max" in params:
        mate.limit_max = None if params["max"] is None else float(params["max"])
    if mate.limit_min is not None and mate.limit_max is not None and mate.limit_min > mate.limit_max:
        raise CommandError("範圍的最小值不可大於最大值")
    if mate.type == "angle" and any(v is not None and not -180.0 <= v <= 180.0 for v in (mate.limit_min, mate.limit_max)):
        raise CommandError("角度範圍必須在 -180～180 度之間")


def _apply_reference_direction(assembly: Assembly, mate: Mate, params: dict) -> None:
    """``reverse_ref`` / ``ref_dir`` of an angle mate: which way the angle is counted (the small arrow in the GUI)."""
    if "ref_dir" not in params and not params.get("reverse_ref"):
        return
    if mate.type != "angle":
        raise CommandError("只有角度結合有參考方向（ref_dir／reverse_ref）")
    if params.get("ref_dir") is not None:
        vector = np.array([float(v) for v in params["ref_dir"]], dtype=float)
        if float(np.linalg.norm(vector)) < 1e-9:
            raise CommandError("ref_dir 不可為零向量")
        mate.ref_dir = [float(v) for v in vector / float(np.linalg.norm(vector))]
    if params.get("reverse_ref"):
        if mate.ref_dir is None:
            error = settle_mate(assembly, mate, "aligned" if mate.aligned else "anti_aligned")
            if error is not None:
                raise CommandError(error)
        assert mate.ref_dir is not None
        mate.ref_dir = [-float(v) for v in mate.ref_dir]


def _get_mate(assembly: Assembly, mate_id: str) -> Mate:
    try:
        return assembly.mate(mate_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None


def _cmd_mate_edit(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    mate = _get_mate(assembly, params["mate_id"])
    if "value" in params:
        mate.value = float(params["value"])
    if "flip" in params:
        mate.flip = bool(params["flip"])
    if "alignment" in params and params["alignment"] != "auto":
        mate.aligned = params["alignment"] == "aligned"
    _apply_reference_direction(assembly, mate, params)
    _apply_limits(mate, params)
    if mate.type in COUPLING_TYPES and ("value" in params or "flip" in params):
        mate.data = None  # the relation is captured again at the pose the new ratio / direction is applied in
        error = settle_mate(assembly, mate, "aligned" if mate.aligned else "anti_aligned")
        if error is not None:
            raise CommandError(error)
    if mate.type == "angle" and mate.ref_dir is None and (mate.value < 0 or mate.flip):
        # a legacy (unsigned) angle mate becomes signed as soon as the user asks for a direction
        error = settle_mate(assembly, mate, "aligned" if mate.aligned else "anti_aligned")
        if error is not None:
            raise CommandError(error)
    if "name" in params:
        name = params["name"].strip()
        if not name:
            raise CommandError("結合名稱不可只有空白")
        mate.name = name
    _commit(document, assembly)
    _check_solved(document, assembly, mate)
    return {"mate_id": mate.id, "degrees_of_freedom": get_status(document).total_dof}


def _cmd_mate_delete(document: "Document", params: dict) -> None:
    assembly = _assembly(document)
    assembly.mates.remove(_get_mate(assembly, params["mate_id"]))
    _commit(document, assembly)


def _cmd_mate_suppress(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    mate = _get_mate(assembly, params["mate_id"])
    mate.suppressed = params["suppressed"]
    _commit(document, assembly)
    if not mate.suppressed:
        _check_solved(document, assembly, mate)
    return {"mate_id": mate.id, "suppressed": mate.suppressed}


# ---------------------------------------------------------------------------
# motors, checks, information


def _cmd_motor_add(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    component = _component(assembly, params["component_id"])
    shapes, _ = component_shapes(assembly)
    spec = {**params["axis"], "component": component.id}
    ref = _make_ref(assembly, shapes, spec)
    kind = params.get("kind", "rotary")
    linear = kind == "linear"
    if ref.kind not in ("face", "edge"):
        raise CommandError("線性馬達的方向必須是圓柱面或直線邊" if linear else "馬達的旋轉軸必須是圓柱面或圓形邊")
    from shincad.assembly.entities import entity_from_ref

    try:
        entity = entity_from_ref(ref, shapes.get(component.id))
    except MateReferenceError as exc:
        raise CommandError(str(exc)) from None
    if entity is None or entity.kind != "line" or (not linear and entity.radius is None):
        raise CommandError("線性馬達的方向必須是圓柱面或直線邊" if linear else "馬達的旋轉軸必須是圓柱面或圓形邊")
    profile = params.get("profile", "constant")
    if profile not in PROFILES:
        raise CommandError(f"速度曲線必須是 {'、'.join(PROFILES)} 之一")
    motor = Motor(
        id=document.new_id("motor"),
        name=(params.get("name") or "").strip() or _next_name([m.name for m in assembly.motors], "線性馬達" if linear else "旋轉馬達"),
        axis=ref,
        speed=float(params["speed"]),
        start=float(params["start"]),
        end=float(params["end"]),
        kind="linear" if linear else "rotary",
        profile=profile,
    )
    assembly.motors.append(motor)
    _commit(document, assembly)
    return {"motor_id": motor.id, "name": motor.name}


def _cmd_motor_edit(document: "Document", params: dict) -> None:
    assembly = _assembly(document)
    try:
        motor = assembly.motor(params["motor_id"])
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None
    for key in ("speed", "start", "end"):
        if key in params:
            setattr(motor, key, float(params[key]))
    if "profile" in params:
        if params["profile"] not in PROFILES:
            raise CommandError(f"速度曲線必須是 {'、'.join(PROFILES)} 之一")
        motor.profile = params["profile"]
    if "name" in params and params["name"].strip():
        motor.name = params["name"].strip()
    _commit(document, assembly)


def _cmd_motor_delete(document: "Document", params: dict) -> None:
    assembly = _assembly(document)
    try:
        assembly.motors.remove(assembly.motor(params["motor_id"]))
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None
    _commit(document, assembly)


def _cmd_assembly_rebuild(document: "Document", params: dict) -> dict:
    """Reload the part files and solve again."""
    assembly = _assembly(document)
    library.invalidate()
    _commit(document, assembly)
    status = _solved(document)
    return {"solved": status.solved, "messages": list(status.messages), "degrees_of_freedom": status.total_dof}


def _cmd_assembly_info(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    status = get_status(document)
    return {
        "components": [
            {
                "id": c.id,
                "name": c.name,
                "part": c.part_path,
                "fixed": c.fixed,
                "suppressed": c.suppressed,
                "position": [round(v, 4) for v in P.from_list(c.transform)[:3, 3]],
                "state": status.components[c.id].state if c.id in status.components else "unknown",
                "degrees_of_freedom": status.components[c.id].dof if c.id in status.components else None,
            }
            for c in assembly.components
        ],
        "mates": [
            {
                "id": m.id,
                "name": m.name,
                "type": m.type,
                "suppressed": m.suppressed,
                "state": status.mates.get(m.id, ("ok", ""))[0],
                "detail": status.mates.get(m.id, ("ok", ""))[1],
                "refs": [
                    describe_ref(r, assembly.component(r.component).name if r.component else None) for r in m.refs
                ],
            }
            for m in assembly.mates
        ],
        "motors": [{"id": m.id, "name": m.name, "component": m.component, "kind": m.kind, "profile": m.profile} for m in assembly.motors],
        "features": [
            {"id": f.id, "name": f.name, "type": f.type, "suppressed": f.suppressed, "components": list(f.components)}
            for f in assembly.features
        ],
        "patterns": [
            {"id": p.id, "name": p.name, "kind": p.kind, "seed": p.seed, "instances": list(p.instances)}
            for p in assembly.patterns
        ],
        "total_degrees_of_freedom": status.total_dof,
        "messages": list(status.messages),
    }


def _cmd_interference_check(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    found = check_interference(assembly, params["tolerance"])

    def name_of(component_id: str) -> str:
        try:
            record = nested.component_record(assembly, component_id)
        except KeyError:
            return component_id
        return record.name if not nested.is_nested(component_id) else f"{assembly.component(nested.top_id(component_id)).name}/{record.name}"

    return {
        "interferences": [
            {"first": f.first, "second": f.second, "volume": round(f.volume, 6),
             "names": [name_of(f.first), name_of(f.second)]}
            for f in found
        ],
        "count": len(found),
    }


def _cmd_bom_info(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    try:
        rows = build_bom(assembly, params.get("mode", "top"))
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    return {
        "mode": params.get("mode", "top"),
        "rows": [
            {"item": r.item, "name": r.name, "qty": r.qty, "description": r.description, "material": r.material,
             "file": r.file, "level": r.level, "subassembly": r.is_assembly}
            for r in rows
        ],
        "count": len(rows),
    }


def _cmd_bom_export(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    path = Path(params["path"])
    if path.suffix.lower() != ".csv":
        path = path.with_suffix(".csv")
    try:
        rows = build_bom(assembly, params.get("mode", "top"))
        target = write_bom_csv(rows, path)
    except (ValueError, OSError) as exc:
        raise CommandError(f"無法匯出材料明細表：{exc}") from None
    return {"path": str(target), "rows": len(rows)}


def _cmd_component_geometry(document: "Document", params: dict) -> dict:
    """Faces and edges of a component's part with their indices (for choosing mate references)."""
    from shincad.kernel.topology import list_edges, list_faces

    assembly = _assembly(document)
    component = _component(assembly, params["component_id"])
    shape, error = library.load(component.part_path)
    if shape is None:
        raise CommandError(error)

    def r(v: tuple[float, ...]) -> list[float]:
        return [round(x, 3) for x in v]

    return {
        "faces": [
            {"index": f.index, "type": f.surface_type, "center": r(f.center),
             "normal": r(f.normal) if f.normal else None, "radius": f.radius,
             "axis": r(f.axis) if f.axis else None}
            for f in list_faces(shape)
        ],
        "edges": [
            {"index": e.index, "type": e.curve_type, "center": r(e.center), "length": round(e.length, 3),
             "radius": e.radius}
            for e in list_edges(shape)
        ],
        "datums": [
            {
                "id": d.id,
                "name": d.name,
                "type": "ref_plane" if d.kind == "plane" else "ref_axis",
                "origin": r(d.origin),
                "normal_or_direction": r(d.normal) if d.kind == "plane" else r(d.x_dir),
            }
            for d in library.datums(component.part_path)
        ],
        "note": "座標是零件自己的座標（尚未套用零組件的位置）；datums 是零件裡的基準面／基準軸特徵，可用 kind=ref_plane／ref_axis 當結合參考",
    }


# ---------------------------------------------------------------------------
# specs

_COMPONENT_ID = {
    "type": "string",
    "description": "零組件 id（例如 comp1）；子組合件裡的零組件用 id 路徑（例如 comp3/comp1）",
}
_MATE_ID = {"type": "string", "description": "結合 id（例如 mate1）"}
_VECTOR3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}


def _schema(*required: str, **properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(required)}


_POSE_PROPERTIES = {
    "position": {**_VECTOR3, "description": "零組件原點在組合件座標的位置 [x, y, z]（mm）"},
    "rotation": {**_VECTOR3, "description": "繞 X、Y、Z 軸的旋轉角 [rx, ry, rz]（度）"},
    "transform": {
        "type": "array",
        "items": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
        "minItems": 4,
        "maxItems": 4,
        "description": "4×4 變換矩陣（4 列、每列 4 個數字；進階；給了就忽略 position／rotation）",
    },
}


def _specs() -> list[CommandSpec]:
    def spec(name: str, description: str, label: str, schema: dict, handler: Any, **flags: bool) -> CommandSpec:
        return CommandSpec(
            name=name, description=description, label=label, schema=schema, handler=handler,
            assembly_only=True, **flags,
        )

    return [
        spec(
            "component_insert",
            "把一個零件檔（.shcad）插入組合件成為零組件。第一個零組件自動「固定」在原點；之後的預設放在既有零組件旁邊。"
            "參數 path：零件檔的完整路徑；position／rotation／transform：位置（可省略）；name：名稱（可省略）；"
            "fixed：是否固定（可省略）。回傳 data.component_id。",
            "插入零組件",
            _schema(
                "path",
                path={"type": "string", "minLength": 1, "description": "零件檔 (.shcad) 的完整路徑"},
                name={"type": "string", "description": "零組件名稱（可省略，預設「檔名-1」）"},
                fixed={"type": "boolean", "description": "是否固定（第一個零組件預設固定，其餘預設浮動）"},
                auto_mate={"type": "boolean", "description": "插入後依「結合參考」自動結合（跟其他零組件同名的結合參考；預設 false）"},
                **_POSE_PROPERTIES,
            ),
            _cmd_component_insert,
        ),
        spec(
            "component_move",
            "移動／旋轉浮動的零組件。結合會被遵守：零組件只會移到結合允許的位置中最接近目標的那個。"
            "參數 component_id；position／rotation／transform：目標位姿。回傳實際位置 data.position 與是否達到目標。",
            "移動零組件",
            _schema("component_id", component_id=_COMPONENT_ID, **_POSE_PROPERTIES),
            _cmd_component_move,
        ),
        spec(
            "component_delete",
            "從組合件刪除零組件（同時刪除用到它的結合與馬達）。參數 component_id。",
            "刪除零組件",
            _schema("component_id", component_id=_COMPONENT_ID),
            _cmd_component_delete,
        ),
        spec(
            "component_fix",
            "把零組件設為「固定」：它不會再被結合推動，其他零組件相對它求解。參數 component_id。",
            "固定零組件",
            _schema("component_id", component_id=_COMPONENT_ID),
            _cmd_component_fix,
        ),
        spec(
            "component_float",
            "把固定的零組件改成「浮動」，它可以被移動或被結合推動。參數 component_id。",
            "浮動零組件",
            _schema("component_id", component_id=_COMPONENT_ID),
            _cmd_component_float,
        ),
        spec(
            "component_suppress",
            "抑制或解除抑制零組件（抑制時不顯示、不參與結合與干涉檢查）。參數 component_id；suppressed（預設 true）。",
            "抑制零組件",
            _schema(
                "component_id",
                component_id=_COMPONENT_ID,
                suppressed={"type": "boolean", "default": True, "description": "true 抑制、false 解除"},
            ),
            _cmd_component_suppress,
        ),
        spec(
            "component_rename",
            "重新命名零組件。參數 component_id；name。",
            "重新命名零組件",
            _schema("component_id", "name", component_id=_COMPONENT_ID, name={"type": "string", "minLength": 1}),
            _cmd_component_rename,
        ),
        spec(
            "mate_add",
            "在兩個參考之間加入結合並立即求解。type：coincident 重合（面–面、基準面–基準面、點–面、邊–邊…）、"
            "parallel 平行、perpendicular 垂直、tangent 相切（平面–圓柱面、平面–球面、圓柱面–圓柱面外切或內切、圓柱面–球面、球面–球面）、"
            "concentric 同軸心（圓柱面或圓形邊的軸線）、"
            "distance 距離（value：mm）、angle 角度（value：度，-180～180，有正負號：+30 與 -30 是不同姿態，"
            "從目前姿態的方向算起為正；可用 flip 反向尺寸）、lock 鎖定（兩個 kind=component 的參考）。"
            "refs：兩個參考（見 schema）。alignment：aligned 同向、anti_aligned 反向、auto（預設，依目前位置判斷）。"
            "flip：距離方向反轉；角度結合為「反向尺寸」（角度取負號）；圓柱面–圓柱面／圓柱面–球面／球面–球面相切時為內切。"
            "進階結合：width 寬度（refs 四個平面：寬度的兩個面＋凸耳的兩個面，凸耳置中於兩面之間）、"
            "symmetric 對稱（refs 三個：兩個同類實體＋對稱平面）、"
            "path 路徑（refs：一個點＋同一零組件上的一條或多條邊，點沿著這條邊鏈走）。"
            "機械結合：gear 齒輪（兩個圓柱面／圓形邊；value＝比率＝第二個轉幾圈／第一個轉一圈，省略則用兩個半徑的比；flip＝同向轉，如內齒輪）、"
            "rack_pinion 齒條與小齒輪（第一個＝小齒輪的圓柱面／圓形邊，第二個＝齒條的直線邊或軸線；value＝小齒輪每轉一圈齒條移動的 mm，省略則用 2π×半徑；flip＝反向）、"
            "screw 螺旋（第一個＝旋轉的螺桿軸，第二個＝沿軸移動的螺帽軸；value＝螺距 mm／圈，必填；flip＝左旋）。"
            "這些耦合結合在拖曳與動作研究中都有效：馬達轉第一個零組件，第二個跟著轉或移動。"
            "距離／角度結合可再給 min／max 成為範圍結合（零組件可在範圍內自由移動，超出時被擋住）。"
            "若與既有結合衝突會失敗並指出是哪一個結合。回傳 data.mate_id 與剩餘自由度。",
            "新增結合",
            _schema(
                "type",
                "refs",
                type={"type": "string", "enum": list(MATE_TYPES), "description": "結合類型"},
                refs={
                    "type": "array", "items": _REF_SCHEMA, "minItems": 2, "maxItems": 12,
                    "description": "兩個參考；寬度 4 個、對稱 3 個、路徑 2 個以上（點＋邊）",
                },
                alignment={
                    "type": "string",
                    "enum": ["auto", "aligned", "anti_aligned"],
                    "default": "auto",
                    "description": "對齊方式：aligned 同向、anti_aligned 反向、auto 依目前位置",
                },
                value={
                    "type": "number", "default": 0,
                    "description": "距離（mm）或角度（度，-180～180，有正負號）；齒輪＝比率、齒條＝每轉移動 mm、螺旋＝螺距 mm／圈",
                },
                min={"type": "number", "description": "距離／角度範圍的最小值（只給 min 或 max 其一也可以）"},
                max={"type": "number", "description": "距離／角度範圍的最大值"},
                flip={
                    "type": "boolean",
                    "default": False,
                    "description": "反轉距離方向；角度結合＝反向尺寸；曲面與曲面相切＝內切",
                },
                reverse_ref={"type": "boolean", "description": "角度結合：一開始就把參考旋轉方向（小箭頭）反向"},
                name={"type": "string", "description": "結合名稱（可省略）"},
            ),
            _cmd_mate_add,
        ),
        spec(
            "mate_edit",
            "修改結合的距離／角度值、反轉、對齊方式或名稱，並重新求解（衝突時會失敗並還原）。參數 mate_id。",
            "編輯結合",
            _schema(
                "mate_id",
                mate_id=_MATE_ID,
                value={"type": "number", "description": "新的距離（mm）或角度（度，-180～180，有正負號）；齒輪比率／每轉距離／螺距"},
                min={"type": ["number", "null"], "description": "距離／角度範圍的最小值（null 移除）"},
                max={"type": ["number", "null"], "description": "距離／角度範圍的最大值（null 移除）"},
                clear_limits={"type": "boolean", "description": "true：移除範圍，改回固定值"},
                flip={"type": "boolean", "description": "距離方向反轉／角度反向尺寸／曲面相切改內切／齒輪同向／螺旋左旋"},
                reverse_ref={"type": "boolean", "description": "角度結合：把角度的參考旋轉方向（小箭頭）反向，同一個角度值會轉到另一側"},
                ref_dir={**_VECTOR3, "description": "角度結合：直接指定參考旋轉軸 [x, y, z]（第一個參考零組件的座標；沒有零組件時為組合件座標）"},
                alignment={"type": "string", "enum": ["aligned", "anti_aligned", "auto"]},
                name={"type": "string", "minLength": 1},
            ),
            _cmd_mate_edit,
        ),
        spec(
            "mate_delete", "刪除結合。參數 mate_id。", "刪除結合",
            _schema("mate_id", mate_id=_MATE_ID), _cmd_mate_delete,
        ),
        spec(
            "mate_suppress",
            "抑制或解除抑制結合。參數 mate_id；suppressed（預設 true）。",
            "抑制結合",
            _schema(
                "mate_id",
                mate_id=_MATE_ID,
                suppressed={"type": "boolean", "default": True, "description": "true 抑制、false 解除"},
            ),
            _cmd_mate_suppress,
        ),
        spec(
            "motor_add",
            "為零組件加入旋轉馬達（動作研究用）。axis：旋轉軸，零組件上的圓柱面或圓形邊（kind=face／edge，index）。"
            "speed：度／秒；start、end：角度範圍（度）。回傳 data.motor_id。",
            "新增旋轉馬達",
            _schema(
                "component_id",
                "axis",
                component_id=_COMPONENT_ID,
                axis={
                    "type": "object",
                    "description": "旋轉軸：{kind: face 或 edge, index: 編號}",
                    "properties": {
                        "kind": {"type": "string", "enum": ["face", "edge"]},
                        "index": {"type": "integer"},
                    },
                    "required": ["kind", "index"],
                },
                speed={"type": "number", "default": 60, "description": "轉速（度／秒）；線性馬達是速度（mm／秒）"},
                start={"type": "number", "default": 0, "description": "起始角度（度）；線性馬達是起始位移（mm）"},
                end={"type": "number", "default": 360, "description": "結束角度（度）；線性馬達是結束位移（mm）"},
                kind={"type": "string", "enum": ["rotary", "linear"], "default": "rotary", "description": "rotary 旋轉馬達（軸＝圓柱面或圓形邊）；linear 線性馬達（方向＝圓柱面軸線或直線邊，沿它平移）"},
                profile={"type": "string", "enum": list(PROFILES), "default": "constant", "description": "速度曲線：constant 等速、ease_in 漸快、ease_out 漸慢、ease_in_out 漸入漸出（總時間 = 距離／速度）"},
                name={"type": "string"},
            ),
            _cmd_motor_add,
        ),
        spec(
            "motor_edit", "修改馬達的轉速（度／秒；線性馬達 mm／秒）、起始與結束角度（或位移）、速度曲線 profile 或名稱。參數 motor_id。", "編輯馬達",
            _schema(
                "motor_id",
                motor_id={"type": "string"},
                speed={"type": "number", "minimum": 0.001},
                start={"type": "number"},
                end={"type": "number"},
                profile={"type": "string", "enum": list(PROFILES)},
                name={"type": "string"},
            ),
            _cmd_motor_edit,
        ),
        spec(
            "motor_delete", "刪除旋轉馬達。參數 motor_id。", "刪除馬達",
            _schema("motor_id", motor_id={"type": "string"}), _cmd_motor_delete,
        ),
        spec(
            "assembly_rebuild",
            "重新計算組合件：重新讀取零件檔（零件改過時會更新）並重新求解所有結合。",
            "重新計算組合件",
            _schema(), _cmd_assembly_rebuild,
        ),
        spec(
            "assembly_info",
            "回報組合件目前的狀態：零組件（位置、固定、自由度）、結合（狀態與錯誤）、總自由度與訊息。不會修改文件。",
            "組合件資訊",
            _schema(), _cmd_assembly_info,
        ),
        spec(
            "interference_check",
            "干涉檢查：找出體積互相重疊的零組件對。參數 tolerance：小於此體積（mm³）視為接觸、不算干涉。",
            "干涉檢查",
            _schema(
                tolerance={"type": "number", "minimum": 0, "default": DEFAULT_TOLERANCE, "description": "體積門檻 (mm³)"}
            ),
            _cmd_interference_check,
        ),
        spec(
            "bom_info",
            "組合件的材料明細表（項次、零件名稱、數量、說明、材質、檔案）。mode：top 頂層（子組合件算一列，預設）、"
            "indented 縮排（子組合件底下接它的零組件，項次 2.1、2.2…）、parts 僅零件（子組合件展開，數量相乘）。不會修改文件。",
            "材料明細表",
            _schema(mode={"type": "string", "enum": list(BOM_MODES), "default": "top", "description": "明細表方式"}),
            _cmd_bom_info,
        ),
        spec(
            "bom_export",
            "把材料明細表匯出成 CSV 檔（UTF-8，Excel 可直接開啟）。參數 path：檔案路徑；mode 同 bom_info。",
            "匯出材料明細表",
            _schema(
                "path",
                path={"type": "string", "minLength": 1, "description": "CSV 檔的完整路徑"},
                mode={"type": "string", "enum": list(BOM_MODES), "default": "top", "description": "明細表方式"},
            ),
            _cmd_bom_export,
            touches_files=True,
        ),
        spec(
            "component_geometry",
            "列出零組件所用零件的面與邊（含編號、類型、中心、法線、半徑）以及自建的基準面／基準軸特徵，用來選結合的參考。參數 component_id。",
            "查詢零組件幾何",
            _schema("component_id", component_id=_COMPONENT_ID),
            _cmd_component_geometry,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    """Register the assembly commands and hook the solver into document rebuilds (idempotent)."""
    install_hook()
    for command in _specs():
        try:
            registry.register(command)
        except DuplicateCommandError:
            pass
    register_routing_commands(registry)
    register_explode_commands(registry)
    register_wave_y_commands(registry)
    register_wave_af_commands(registry)
    from shincad.assembly.wave_am_commands import register_wave_am_commands  # imports this module: loaded late

    register_wave_am_commands(registry)
