"""Wave AF commands: 組合件特徵 (assembly cut / hole), 零組件複製排列 (linear, circular, 特徵驅動, 鏡射) and 智慧扣件.

All undoable (except the read-only one), shared by the GUI and the AI assistant (``assembly_only``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from shincad.assembly import asm_features, nested, patterns
from shincad.assembly import poses as P
from shincad.assembly.library import library
from shincad.assembly.model import Assembly, AsmFeature, Component, ComponentPattern, get_assembly, set_assembly
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_wave_af_commands"]


def _assembly(document: "Document") -> Assembly:
    try:
        return get_assembly(document)
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _solve(document: "Document") -> Any:
    from shincad.assembly.problem import refresh

    status = refresh(document)
    assert status is not None
    return status


def _name_of(assembly: Assembly, component_id: str) -> str:
    try:
        record = nested.component_record(assembly, component_id)
    except KeyError:
        return component_id
    if nested.is_nested(component_id):
        return f"{assembly.component(nested.top_id(component_id)).name}/{record.name}"
    return record.name


def _local_shape(assembly: Assembly, component_id: str):  # type: ignore[no-untyped-def]
    try:
        record = nested.component_record(assembly, component_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None
    shape, error = library.load(record.part_path, record.config)
    if shape is None:
        raise CommandError(error or f"零組件 {component_id} 沒有實體")
    return shape


def _vector(value: Any, what: str) -> list[float]:
    try:
        vector = [float(v) for v in value]
    except (TypeError, ValueError):
        raise CommandError(f"{what} 必須是三個數字 [x, y, z]") from None
    if len(vector) != 3:
        raise CommandError(f"{what} 必須是三個數字 [x, y, z]")
    return vector


# ---------------------------------------------------------------------------
# 組合件特徵


def _plane_params(assembly: Assembly, spec: dict, point: list[float] | None) -> tuple[dict, list[float]]:
    """The ``plane`` and ``center`` parameters of a feature from a command's plane description.

    ``spec`` is ``{"name": top|front|right, "offset": mm}`` or a planar face ``{"component", "index"}``; ``point`` is a
    world point the profile is centred on (default: the face centre / the origin)."""
    from shincad.kernel import references as refs
    from shincad.kernel.errors import KernelError

    if not isinstance(spec, dict):
        raise CommandError("plane 必須是物件：{name, offset}（基準面）或 {component, index}（零組件的平面）")
    if spec.get("component"):
        component_id = spec["component"]
        shape = _local_shape(assembly, component_id)
        pose = nested.world_pose(assembly, component_id)
        if pose is None:
            raise CommandError(f"找不到零組件 {component_id} 的位置")
        index = spec.get("index")
        if isinstance(index, bool) or not isinstance(index, int):
            raise CommandError("零組件的平面需要整數的 index（面的編號）")
        try:
            frame = refs.face_plane_frame(shape, index)
            selector = refs.face_reference(shape, index)
        except (KernelError, IndexError) as exc:
            raise CommandError(str(exc)) from None
        if point is None:
            from shincad.kernel.topology import list_faces

            local = np.array(list_faces(shape)[index].center, dtype=float)
        else:
            local = P.inverse(pose)[:3, :3] @ np.array(point) + P.inverse(pose)[:3, 3]
        del frame
        return {"component": component_id, "selector": selector}, [float(v) for v in local]
    name = spec.get("name")
    if name not in ("top", "front", "right"):
        raise CommandError("plane 的 name 必須是 top（上視）、front（前視）或 right（右視）")
    return {"name": name, "offset": float(spec.get("offset", 0.0))}, list(point) if point is not None else [0.0, 0.0, 0.0]


def _profile_of(params: dict, default_hole: bool = False) -> dict:
    profile = params.get("profile")
    if profile is None:
        raise CommandError("需要 profile（輪廓）：{type: circle, diameter}、{type: rectangle, width, height, angle?} 或 {type: polygon, points}")
    return dict(profile)


def _next_name(assembly: Assembly, stem: str) -> str:
    used = {f.name for f in assembly.features}
    n = 1
    while f"{stem}{n}" in used:
        n += 1
    return f"{stem}{n}"


def _check_components(assembly: Assembly, ids: list[str]) -> list[str]:
    out: list[str] = []
    for cid in ids:
        try:
            record = nested.component_record(assembly, cid)
        except KeyError as exc:
            raise CommandError(exc.args[0]) from None
        if nested.is_subassembly(record.part_path):
            raise CommandError(f"「{_name_of(assembly, cid)}」是子組合件，請選它裡面的零件（把子組合件設為彈性後可個別選取）")
        if cid not in out:
            out.append(cid)
    return out


def _create_feature(document: "Document", assembly: Assembly, kind: str, stem: str, params: dict, command: dict) -> dict:
    from shincad.assembly.problem import component_shapes

    problem = asm_features.validate_params(params)
    if problem is not None:
        raise CommandError(problem)
    feature = AsmFeature(
        document.new_id("asmf"), kind, (command.get("name") or "").strip() or _next_name(assembly, stem), [], params,
    )
    shapes, _ = component_shapes(assembly)
    try:
        if command.get("components"):
            feature.components = _check_components(assembly, list(command["components"]))
        else:
            feature.components = asm_features.affected_components(assembly, feature, shapes)
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    if not feature.components:
        raise CommandError("這個特徵沒有穿過任何零組件（確認位置、方向與深度，或用 components 指定）")
    assembly.features.append(feature)
    notes: list[str] = []
    if command.get("propagate"):
        done_paths: set[str] = set()
        for cid in feature.components:
            path = nested.component_record(assembly, cid).part_path
            if path in done_paths:
                feature.propagated.append(cid)  # the file already has the cut
                continue
            error = asm_features.propagate_feature(document, assembly, feature, cid)
            if error is not None:
                raise CommandError(error)
            done_paths.add(path)
            feature.propagated.append(cid)
        notes.append("已傳播到零件檔（零件檔已被修改，所有使用該零件的零組件都會看到這個除料）")
    set_assembly(document, assembly)
    _solve(document)
    out = {
        "feature_id": feature.id, "name": feature.name,
        "components": feature.components, "component_names": [_name_of(assembly, c) for c in feature.components],
    }
    if notes:
        out["note"] = "；".join(notes)
    return out


def _cmd_cut_add(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    point = None if params.get("point") is None else _vector(params["point"], "point")
    plane, center = _plane_params(assembly, params.get("plane"), point)
    feature_params: dict[str, Any] = {
        "plane": plane, "center": center, "profile": _profile_of(params),
        "depth": None if params.get("depth") is None else float(params["depth"]),
        "reverse": bool(params.get("reverse", False)), "both": bool(params.get("both", False)),
    }
    return _create_feature(document, assembly, "cut", "組合件除料", feature_params, params)


def _cmd_hole_add(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    face = params.get("face")
    if not isinstance(face, dict) or not face.get("component"):
        raise CommandError("需要 face（孔要開在哪個平面上：{component, index}）")
    diameter = float(params.get("diameter", 0))
    if not diameter > 0:
        raise CommandError("需要大於 0 的 diameter（孔徑 mm）")
    point = None if params.get("point") is None else _vector(params["point"], "point")
    plane, center = _plane_params(assembly, face, point)
    feature_params = {
        "plane": plane, "center": center, "profile": {"type": "circle", "diameter": diameter},
        "depth": None if params.get("depth") is None else float(params["depth"]),
        "reverse": bool(params.get("reverse", False)), "both": False,
    }
    return _create_feature(document, assembly, "hole", "組合件孔", feature_params, params)


def _get_feature(assembly: Assembly, feature_id: str) -> AsmFeature:
    try:
        return assembly.feature(feature_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None


def _cmd_feature_edit(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    feature = _get_feature(assembly, params["feature_id"])
    geometry_keys = ("depth", "diameter", "profile", "reverse", "both", "point")
    if feature.propagated and any(k in params for k in geometry_keys):
        raise CommandError("這個特徵已傳播到零件檔，請到零件裡修改（或刪除它的零件特徵）")
    new = dict(feature.params)
    if "depth" in params:
        new["depth"] = None if params["depth"] is None else float(params["depth"])
    if "diameter" in params:
        if feature.type != "hole" and new["profile"].get("type") != "circle":
            raise CommandError("只有孔或圓形輪廓可以改 diameter")
        new["profile"] = {**new["profile"], "type": "circle", "diameter": float(params["diameter"])}
    if params.get("profile") is not None:
        new["profile"] = dict(params["profile"])
    for key in ("reverse", "both"):
        if key in params:
            new[key] = bool(params[key])
    if params.get("point") is not None:
        plane = new["plane"]
        point = _vector(params["point"], "point")
        if plane.get("component"):
            pose = nested.world_pose(assembly, plane["component"])
            if pose is None:
                raise CommandError("特徵所依附的零組件已不存在")
            point = [float(v) for v in P.inverse(pose)[:3, :3] @ np.array(point) + P.inverse(pose)[:3, 3]]
        new["center"] = point
    problem = asm_features.validate_params(new)
    if problem is not None:
        raise CommandError(problem)
    feature.params = new
    if params.get("components") is not None:
        feature.components = _check_components(assembly, list(params["components"]))
    elif any(k in params for k in geometry_keys):
        from shincad.assembly.problem import component_shapes

        shapes, _ = component_shapes(assembly)
        feature.components = asm_features.affected_components(assembly, feature, shapes)
        if not feature.components:
            raise CommandError("修改後這個特徵沒有穿過任何零組件")
    if params.get("name"):
        feature.name = params["name"].strip()
    set_assembly(document, assembly)
    _solve(document)
    return {"feature_id": feature.id, "components": feature.components}


def _cmd_feature_delete(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    feature = _get_feature(assembly, params["feature_id"])
    assembly.features.remove(feature)
    set_assembly(document, assembly)
    _solve(document)
    return {"removed": feature.id}


def _cmd_feature_suppress(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    feature = _get_feature(assembly, params["feature_id"])
    feature.suppressed = bool(params.get("suppressed", True))
    set_assembly(document, assembly)
    _solve(document)
    return {"feature_id": feature.id, "suppressed": feature.suppressed}


def _cmd_feature_info(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    rows = []
    for feature in assembly.features:
        error = asm_features.feature_error(assembly, feature)
        rows.append({
            "id": feature.id, "name": feature.name, "type": feature.type, "suppressed": feature.suppressed,
            "components": [{"id": c, "name": _name_of(assembly, c)} for c in feature.components],
            "propagated_to": feature.propagated, "profile": feature.params.get("profile"),
            "depth": feature.params.get("depth"), "error": error,
        })
    return {"features": rows, "count": len(rows)}


# ---------------------------------------------------------------------------
# 零組件複製排列


def _seed(assembly: Assembly, component_id: str) -> Component:
    try:
        seed = assembly.component(component_id)
    except KeyError as exc:
        raise CommandError(f"種子零組件必須是組合件的頂層零組件：{exc.args[0]}") from None
    if seed.suppressed:
        raise CommandError(f"零組件「{seed.name}」已被抑制")
    if seed.derived:
        raise CommandError(f"零組件「{seed.name}」本身是排列產生的複製品，請用它的種子零組件")
    if any(p.seed == seed.id for p in assembly.patterns):
        raise CommandError(f"零組件「{seed.name}」已經是另一個排列的種子（一個零組件只能有一個排列）")
    return seed


def _needed_instances(assembly: Assembly, pattern: ComponentPattern) -> int:
    if pattern.kind == "linear":
        return len(patterns.linear_offsets(pattern.params))
    if pattern.kind == "circular":
        return len(patterns.circular_angles(pattern.params))
    if pattern.kind == "mirror":
        return 1
    shape = _local_shape(assembly, pattern.params["plate"])
    try:
        index = patterns._selector_index(shape, pattern.params["selector"])
        return len(patterns.hole_frames(shape, index)) - 1
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _grow(document: "Document", assembly: Assembly, pattern: ComponentPattern, needed: int) -> None:
    """Make ``pattern.instances`` ``needed`` components long (new copies of the seed, old extra ones deleted)."""
    seed = assembly.component(pattern.seed)
    pattern.instances = [c for c in pattern.instances if any(x.id == c for x in assembly.components)]
    while len(pattern.instances) > needed:
        gone = pattern.instances.pop()
        assembly.components = [c for c in assembly.components if c.id != gone]
    start = len(pattern.instances)
    for k in range(start, needed):
        copy = Component(
            id=document.new_id("comp"), name=f"{seed.name}<{k + 2}>", part_path=seed.part_path,
            transform=[list(row) for row in seed.transform], rel_path=seed.rel_path, config=seed.config,
            derived=pattern.id,
        )
        assembly.components.append(copy)
        pattern.instances.append(copy.id)


def _pattern_name(assembly: Assembly, stem: str) -> str:
    used = {p.name for p in assembly.patterns}
    n = 1
    while f"{stem}{n}" in used:
        n += 1
    return f"{stem}{n}"


def _make_pattern(document: "Document", assembly: Assembly, kind: str, stem: str, seed: Component, params: dict, name: str | None) -> dict:
    pattern = ComponentPattern(document.new_id("pat"), kind, (name or "").strip() or _pattern_name(assembly, stem), seed.id, [], params)
    needed = _needed_instances(assembly, pattern)
    if needed < 1:
        raise CommandError("排列至少要產生一個複製品（請檢查數量、間距或角度）")
    assembly.patterns.append(pattern)
    _grow(document, assembly, pattern, needed)
    set_assembly(document, assembly)
    _solve(document)
    after = get_assembly(document)
    bad = patterns.pattern_error(after, after.pattern(pattern.id))
    if bad is not None:
        raise CommandError(f"排列無法建立：{bad}")
    return {
        "pattern_id": pattern.id, "name": pattern.name, "instances": list(pattern.instances),
        "instance_names": [after.component(c).name for c in pattern.instances],
    }


def _cmd_pattern_linear(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    seed = _seed(assembly, params["component_id"])
    direction = _vector(params.get("direction"), "direction")
    if np.linalg.norm(direction) < 1e-9:
        raise CommandError("direction 不可為零向量")
    spec: dict[str, Any] = {
        "direction": direction, "spacing": float(params["spacing"]), "count": int(params.get("count", 2)),
    }
    if abs(spec["spacing"]) < 1e-9 or spec["count"] < 1:
        raise CommandError("間距不可為 0、數量至少 1")
    if params.get("direction2") is not None:
        spec.update(
            direction2=_vector(params["direction2"], "direction2"), spacing2=float(params.get("spacing2", 0.0)),
            count2=int(params.get("count2", 2)),
        )
    return _make_pattern(document, assembly, "linear", "線性排列", seed, spec, params.get("name"))


def _face_axis_world(assembly: Assembly, ref: dict) -> tuple[list[float], list[float]]:
    from shincad.assembly.fasteners import describe_hole

    info = describe_hole(assembly, ref["component"], int(ref["index"]))
    return [float(v) for v in info.point], [float(v) for v in info.axis]


def _cmd_pattern_circular(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    seed = _seed(assembly, params["component_id"])
    if params.get("axis_face"):
        point, direction = _face_axis_world(assembly, params["axis_face"])
    else:
        direction = _vector(params.get("axis_dir"), "axis_dir")
        point = _vector(params.get("axis_point", [0, 0, 0]), "axis_point")
    if np.linalg.norm(direction) < 1e-9:
        raise CommandError("旋轉軸方向不可為零向量")
    spec = {
        "axis_point": point, "axis_dir": direction, "count": int(params.get("count", 2)),
        "angle": float(params.get("angle", 360.0)), "equal": bool(params.get("equal", True)),
    }
    if spec["count"] < 2:
        raise CommandError("環狀排列的數量至少 2（含種子）")
    return _make_pattern(document, assembly, "circular", "環狀排列", seed, spec, params.get("name"))


def _cmd_pattern_feature(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    seed = _seed(assembly, params["component_id"])
    driver = params.get("driver")
    if not isinstance(driver, dict) or not driver.get("component"):
        raise CommandError("需要 driver（種子所在的孔：{component, index}，index 是孔的圓柱面編號）")
    from shincad.kernel import references as refs
    from shincad.kernel.errors import KernelError

    shape = _local_shape(assembly, driver["component"])
    try:
        selector = refs.face_reference(shape, int(driver["index"]))
        patterns.hole_frames(shape, int(driver["index"]))
    except (KernelError, ValueError, IndexError) as exc:
        raise CommandError(str(exc)) from None
    return _make_pattern(
        document, assembly, "feature", "特徵驅動排列", seed, {"plate": driver["component"], "selector": selector}, params.get("name")
    )


def _cmd_mirror(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    ids = list(params.get("components") or ([params["component_id"]] if params.get("component_id") else []))
    if not ids:
        raise CommandError("需要 components（要鏡射的零組件 id 清單）")
    plane_spec = params.get("plane")
    if not isinstance(plane_spec, dict):
        raise CommandError("需要 plane：{name: top|front|right, offset} 或 {component, index}（鏡射面）")
    plane, _center = _plane_params(assembly, plane_spec, None)
    spec = {"plane": plane if plane.get("component") else {"name": plane["name"], "offset": plane["offset"]}}
    out: list[dict] = []
    for cid in ids:
        seed = _seed(get_assembly(document), cid)
        out.append(_make_pattern(document, get_assembly(document), "mirror", "鏡射", seed, dict(spec), params.get("name")))
    return {"mirrors": out, "instances": [i for o in out for i in o["instances"]], "pattern_ids": [o["pattern_id"] for o in out]}


def _get_pattern(assembly: Assembly, pattern_id: str) -> ComponentPattern:
    try:
        return assembly.pattern(pattern_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None


def _cmd_pattern_edit(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    pattern = _get_pattern(assembly, params["pattern_id"])
    new = dict(pattern.params)
    for key, caster in (
        ("count", int), ("spacing", float), ("count2", int), ("spacing2", float), ("angle", float), ("equal", bool),
    ):
        if key in params and params[key] is not None:
            new[key] = caster(params[key])
    for key in ("direction", "direction2", "axis_dir", "axis_point"):
        if params.get(key) is not None:
            new[key] = _vector(params[key], key)
    pattern.params = new
    needed = _needed_instances(assembly, pattern)
    if needed < 1:
        raise CommandError("排列至少要產生一個複製品")
    _grow(document, assembly, pattern, needed)
    if params.get("name"):
        pattern.name = params["name"].strip()
    set_assembly(document, assembly)
    _solve(document)
    return {"pattern_id": pattern.id, "instances": list(get_assembly(document).pattern(pattern.id).instances)}


def _cmd_pattern_delete(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    pattern = _get_pattern(assembly, params["pattern_id"])
    gone = set(pattern.instances)
    assembly.patterns.remove(pattern)
    assembly.components = [c for c in assembly.components if c.id not in gone]
    for feature in assembly.features:
        feature.components = [c for c in feature.components if c not in gone]
    for step in assembly.explode.steps:
        step.components = [c for c in step.components if c not in gone]
    assembly.explode.steps = [s for s in assembly.explode.steps if s.components]
    set_assembly(document, assembly)
    _solve(document)
    return {"removed_components": sorted(gone)}


def _cmd_pattern_info(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    return {
        "patterns": [
            {
                "id": p.id, "name": p.name, "kind": p.kind, "seed": p.seed, "seed_name": _name_of(assembly, p.seed),
                "instances": p.instances, "params": p.params, "error": patterns.pattern_error(assembly, p),
            }
            for p in assembly.patterns
        ],
        "count": len(assembly.patterns),
    }


# ---------------------------------------------------------------------------
# 智慧扣件


def _cmd_smart_fasteners(document: "Document", params: dict) -> dict:
    from shincad.assembly import fasteners

    _assembly(document)
    try:
        return fasteners.fill_holes(document, params)
    except ValueError as exc:
        raise CommandError(str(exc)) from None


# ---------------------------------------------------------------------------
# registration

_COMPONENT_ID = {"type": "string", "description": "零組件 id（例如 comp1）"}
_VEC3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
_FACE_REF = {
    "type": "object",
    "properties": {
        "component": {"type": "string", "description": "零組件 id"},
        "index": {"type": "integer", "description": "面在零件上的編號（component_geometry 可查）"},
    },
    "required": ["component", "index"],
}
_PLANE_DESC = (
    "輪廓所在的平面：{name: top／front／right, offset: 沿法向偏移 mm}（組合件的基準面）或 {component, index}（零組件的平面，"
    "特徵會跟著該零組件移動）。"
)
_PROFILE = {
    "type": "object",
    "description": (
        "輪廓（以 point 為中心；單位 mm）：{type: circle, diameter}、{type: rectangle, width, height, angle（度，可省略）}、"
        "{type: polygon, points: [[u, v], ...]}（u、v 是相對 point、在平面上的座標）"
    ),
    "properties": {"type": {"type": "string", "enum": ["circle", "rectangle", "polygon"]}},
    "required": ["type"],
}
_FEATURE_ID = {"type": "string", "description": "組合件特徵 id（assembly_feature_info 可查）"}
_PATTERN_ID = {"type": "string", "description": "零組件排列 id（component_pattern_info 可查）"}


def _specs() -> list[CommandSpec]:
    def spec(name: str, description: str, label: str, schema: dict, handler: Any) -> CommandSpec:
        return CommandSpec(name=name, description=description, label=label, schema=schema, handler=handler, assembly_only=True)

    def schema(*required: str, **properties: dict) -> dict:
        return {"type": "object", "properties": properties, "required": list(required)}

    return [
        spec(
            "assembly_cut_add",
            "組合件除料（SolidWorks「組合件特徵 → 除料」）：在組合件裡用一個輪廓往深度方向切除，穿過的零組件會被切（只存在組合件，不改零件檔）。"
            + _PLANE_DESC + "depth 省略＝貫穿全部；reverse 反向（面上的除料預設朝實體內，基準面預設朝法向）；both 兩側對稱。"
            "components 指定受影響的零組件（省略＝自動找出被穿過的零組件，列在回傳的 components）；propagate＝true 時把除料也寫進零件檔"
            "（預設 false，會修改零件檔！）。除料會影響干涉檢查、質量屬性與工程圖。回傳 data.feature_id。",
            "組合件除料",
            schema(
                "plane", "profile",
                plane={"type": "object", "description": _PLANE_DESC},
                point={**_VEC3, "description": "輪廓中心的組合件座標 [x, y, z]（省略：面的中心／原點）"},
                profile=_PROFILE,
                depth={"type": "number", "exclusiveMinimum": 0, "description": "切除深度 mm；省略＝貫穿"},
                reverse={"type": "boolean"}, both={"type": "boolean"},
                components={"type": "array", "items": _COMPONENT_ID, "description": "受影響的零組件 id（省略＝自動）"},
                propagate={"type": "boolean", "default": False, "description": "傳播到零件（修改零件檔）"},
                name={"type": "string"},
            ),
            _cmd_cut_add,
        ),
        spec(
            "assembly_hole_add",
            "組合件孔（簡單孔）：在零組件的平面 face 上、世界座標 point 的位置打一個直徑 diameter 的孔，朝實體內，穿過幾個零組件就切幾個。"
            "depth 省略＝貫穿全部；components 省略＝自動；propagate 預設 false。回傳 data.feature_id 與受影響的零組件。",
            "組合件孔",
            schema(
                "face", "diameter",
                face={**_FACE_REF, "description": "孔所在的平面 {component, index}"},
                point={**_VEC3, "description": "孔中心的組合件座標 [x, y, z]（省略：面的中心）"},
                diameter={"type": "number", "exclusiveMinimum": 0, "description": "孔徑 mm"},
                depth={"type": "number", "exclusiveMinimum": 0, "description": "深度 mm；省略＝貫穿"},
                reverse={"type": "boolean"},
                components={"type": "array", "items": _COMPONENT_ID},
                propagate={"type": "boolean", "default": False},
                name={"type": "string"},
            ),
            _cmd_hole_add,
        ),
        spec(
            "assembly_feature_edit",
            "修改組合件特徵：深度（null＝貫穿）、孔徑 diameter、輪廓 profile、位置 point、反向、受影響的零組件 components、名稱。參數 feature_id。",
            "編輯組合件特徵",
            schema(
                "feature_id",
                feature_id=_FEATURE_ID,
                depth={"type": ["number", "null"], "description": "深度 mm；null＝貫穿"},
                diameter={"type": "number", "exclusiveMinimum": 0}, profile=_PROFILE, point=_VEC3,
                reverse={"type": "boolean"}, both={"type": "boolean"},
                components={"type": "array", "items": _COMPONENT_ID}, name={"type": "string"},
            ),
            _cmd_feature_edit,
        ),
        spec(
            "assembly_feature_delete", "刪除組合件特徵（已傳播到零件檔的除料不會從零件檔移除）。參數 feature_id。", "刪除組合件特徵",
            schema("feature_id", feature_id=_FEATURE_ID), _cmd_feature_delete,
        ),
        spec(
            "assembly_feature_suppress", "抑制或解除抑制組合件特徵。參數 feature_id；suppressed（預設 true）。", "抑制組合件特徵",
            schema("feature_id", feature_id=_FEATURE_ID, suppressed={"type": "boolean", "default": True}), _cmd_feature_suppress,
        ),
        spec(
            "assembly_feature_info", "列出組合件特徵（除料、孔）：受影響的零組件、輪廓、深度與錯誤。不會修改文件。", "組合件特徵清單",
            schema(), _cmd_feature_info,
        ),
        spec(
            "component_pattern_linear",
            "線性零組件複製排列：把種子零組件沿 direction（世界座標方向向量）每隔 spacing mm 複製出 count 個（含種子）；"
            "可再給 direction2、spacing2、count2 做第二方向。複製品跟著種子（移動種子，複製品一起動），不能個別結合。回傳 data.instances。",
            "線性零組件排列",
            schema(
                "component_id", "direction", "spacing",
                component_id=_COMPONENT_ID, direction={**_VEC3, "description": "方向向量（世界座標）"},
                spacing={"type": "number", "description": "間距 mm"}, count={"type": "integer", "minimum": 1, "default": 2, "description": "總數（含種子）"},
                direction2=_VEC3, spacing2={"type": "number"}, count2={"type": "integer", "minimum": 1}, name={"type": "string"},
            ),
            _cmd_pattern_linear,
        ),
        spec(
            "component_pattern_circular",
            "環狀零組件複製排列：把種子零組件繞旋轉軸複製出 count 個（含種子）。軸用 axis_face（圓柱面 {component, index}）或 axis_point＋axis_dir（世界座標）；"
            "angle 總角度（預設 360，平均分布）；equal=false 時 angle 是相鄰兩個之間的角度。",
            "環狀零組件排列",
            schema(
                "component_id",
                component_id=_COMPONENT_ID, axis_face=_FACE_REF, axis_point=_VEC3, axis_dir=_VEC3,
                count={"type": "integer", "minimum": 2, "default": 2}, angle={"type": "number", "default": 360},
                equal={"type": "boolean", "default": True}, name={"type": "string"},
            ),
            _cmd_pattern_circular,
        ),
        spec(
            "component_pattern_feature",
            "特徵驅動零組件排列（例如螺釘跟著孔排列）：種子零組件放在 driver 孔裡；零件上其他半徑相同、軸平行的孔都各得一個複製品，"
            "孔的位置改變（零件移動或修改）時複製品跟著。driver：{component: 有孔的零組件, index: 種子所在孔的圓柱面編號}。",
            "特徵驅動零組件排列",
            schema(
                "component_id", "driver",
                component_id=_COMPONENT_ID, driver={**_FACE_REF, "description": "種子所在的孔 {component, index}"}, name={"type": "string"},
            ),
            _cmd_pattern_feature,
        ),
        spec(
            "component_mirror",
            "鏡射零組件：把 components 各自鏡射到 plane 的另一側，成為跟著種子的複製品。plane：{name: top／front／right, offset} 或 {component, index}。"
            "同一個零件檔無法產生左右手相反的零件，所以複製品是「對稱放置」：只有對鏡射面對稱的零件才是真正的鏡像。",
            "鏡射零組件",
            schema(
                "components", "plane",
                components={"type": "array", "items": _COMPONENT_ID, "minItems": 1}, plane={"type": "object", "description": "鏡射面"},
                name={"type": "string"},
            ),
            _cmd_mirror,
        ),
        spec(
            "component_pattern_edit",
            "修改零組件排列的數量、間距、角度、方向（複製品的數量會自動增減）。參數 pattern_id。",
            "編輯零組件排列",
            schema(
                "pattern_id",
                pattern_id=_PATTERN_ID, count={"type": "integer"}, spacing={"type": "number"}, count2={"type": "integer"},
                spacing2={"type": "number"}, angle={"type": "number"}, equal={"type": "boolean"}, direction=_VEC3,
                direction2=_VEC3, axis_point=_VEC3, axis_dir=_VEC3, name={"type": "string"},
            ),
            _cmd_pattern_edit,
        ),
        spec(
            "component_pattern_delete", "刪除零組件排列（種子保留，複製品一併刪除）。參數 pattern_id。", "刪除零組件排列",
            schema("pattern_id", pattern_id=_PATTERN_ID), _cmd_pattern_delete,
        ),
        spec(
            "component_pattern_info", "列出零組件排列（種子、複製品、參數、錯誤）。不會修改文件。", "零組件排列清單",
            schema(), _cmd_pattern_info,
        ),
        spec(
            "stdpart_smart_fasteners",
            "智慧扣件：在一組孔裡一次放入螺釘（可加墊圈、彈簧墊圈與螺帽），自動加同軸心與重合結合。holes：孔的圓柱面清單 [{component, index}]；"
            "similar（預設 true）＝同一個零件上半徑相同、軸平行的孔（孔陣列）也全部填滿。standard 螺釘標準（預設 ISO 4762）、size（省略：依孔徑選）、"
            "length（省略：依孔深與墊圈、螺帽自動選最短夠長的長度）。washer＝螺釘頭下放平墊圈；nut＝另一側放螺帽（nut_standard 預設 ISO 4032，可改 ISO 4035 薄螺帽）；"
            "nut_washer＝螺帽下放平墊圈；spring_washer＝螺帽下放彈簧墊圈（DIN 127）。toward＝朝向觀看者的方向 [x, y, z]，決定螺釘頭放在孔的哪一端（預設從上方）；"
            "flip 反向。一次復原即可全部還原。回傳 data.fasteners（每個孔放了哪些零組件）。",
            "智慧扣件",
            schema(
                "holes",
                holes={"type": "array", "minItems": 1, "items": _FACE_REF, "description": "孔的圓柱面"},
                similar={"type": "boolean", "default": True, "description": "把同一零件上相同的孔也填滿（孔陣列）"},
                standard={"type": "string", "default": "ISO 4762"}, size={"type": "string"}, length={"type": "number"},
                washer={"type": "boolean"}, nut={"type": "boolean"}, nut_washer={"type": "boolean"},
                spring_washer={"type": "boolean"}, nut_standard={"type": "string", "default": "ISO 4032"},
                toward=_VEC3, flip={"type": "boolean"},
            ),
            _cmd_smart_fasteners,
        ),
    ]


def register_wave_af_commands(registry: CommandRegistry) -> None:
    for command in _specs():
        try:
            registry.register(command)
        except DuplicateCommandError:
            pass
