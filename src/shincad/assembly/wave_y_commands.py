"""Wave Y commands: flexible subassemblies, assembly 3D curves, assembly mass properties and the standard parts library.

All undoable (except the read-only ones) and shared by the GUI and the AI assistant (``assembly_only``).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from shincad.assembly import nested
from shincad.assembly import poses as P
from shincad.assembly.library import library
from shincad.assembly.massprops import DEFAULT_DENSITY, assembly_mass_properties, mass_report
from shincad.assembly.model import Assembly, Curve, get_assembly, set_assembly
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_wave_y_commands"]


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


# ---------------------------------------------------------------------------
# flexible subassemblies


def _cmd_component_flexible(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    try:
        component = assembly.component(params["component_id"])
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None
    flexible = bool(params.get("flexible", True))
    if not nested.is_subassembly(component.part_path):
        raise CommandError(f"零組件「{component.name}」不是子組合件（.shasm），只有子組合件可以設為彈性")
    if flexible and nested.load_sub(component.part_path) is None:
        raise CommandError(f"無法讀取子組合件 '{component.part_path}'")
    if component.flexible != flexible:
        component.flexible = flexible
        component.sub_poses = {}  # the parts start from where the subassembly file has them (or rigid again)
    set_assembly(document, assembly)
    status = _solve(document)
    if flexible and not status.solved:
        raise CommandError(status.messages[-1] if status.messages else "彈性子組合件無法求解")
    parts = [c.id for c in nested.virtual_components(get_assembly(document)) if nested.top_id(c.id) == component.id]
    return {"component_id": component.id, "flexible": flexible, "parts": parts, "degrees_of_freedom": status.total_dof}


# ---------------------------------------------------------------------------
# assembly 3D curves (paths for 路徑 mates)


def _points_of(raw: Any) -> list[list[float]]:
    if not isinstance(raw, list) or len(raw) < 2:
        raise CommandError("曲線至少需要兩個點 points（[[x, y, z], ...]，單位 mm、組合件座標）")
    try:
        return [[float(v) for v in p] for p in raw if len(p) == 3]
    except (TypeError, ValueError):
        raise CommandError("曲線的每個點必須是三個數字 [x, y, z]") from None


def _cmd_curve_add(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    points = _points_of(params.get("points"))
    names = {c.name for c in assembly.curves}
    name = (params.get("name") or "").strip()
    if not name:
        n = len(assembly.curves) + 1
        while f"曲線{n}" in names:
            n += 1
        name = f"曲線{n}"
    curve = Curve(document.new_id("curve"), name, points, bool(params.get("closed", False)))
    assembly.curves.append(curve)
    set_assembly(document, assembly)
    return {"curve_id": curve.id, "name": curve.name, "points": len(points)}


def _cmd_curve_from_edges(document: "Document", params: dict) -> dict:
    """The edges (at their current positions) joined into one assembly curve."""
    from shincad.assembly.commands import _make_ref
    from shincad.assembly.couplings import chain_curve
    from shincad.assembly.entities import MateReferenceError, edge_polyline
    from shincad.assembly.problem import component_shapes
    from shincad.kernel import references as kernel_refs
    from shincad.kernel.errors import KernelError

    assembly = _assembly(document)
    specs = params.get("edges") or []
    if not specs:
        raise CommandError("需要至少一條邊 edges（每項 {component, index}）")
    shapes, _ = component_shapes(assembly)
    pieces = []
    for spec in specs:
        ref = _make_ref(assembly, shapes, {"kind": "edge", **spec})
        record = nested.component_record(assembly, ref.component)  # type: ignore[arg-type]
        shape = shapes.get(ref.component) or library.load(record.part_path, record.config)[0]  # type: ignore[arg-type]
        try:
            piece = edge_polyline(shape, kernel_refs.resolve_edge_reference(shape, ref.selector))
        except (KernelError, IndexError, MateReferenceError) as exc:
            raise CommandError(str(exc)) from None
        pose = nested.world_pose(assembly, ref.component)  # type: ignore[arg-type]
        if pose is None:
            raise CommandError(f"找不到零組件 {ref.component} 的位置")
        world = piece @ pose[:3, :3].T + pose[:3, 3]
        pieces.append(world)
    try:
        points = chain_curve(pieces)
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    return _cmd_curve_add(document, {"name": params.get("name"), "points": points.tolist(), "closed": False})


def _cmd_curve_delete(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    try:
        curve = assembly.curve(params["curve_id"])
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None
    assembly.curves.remove(curve)
    gone = [m for m in assembly.mates if any(r.kind == "curve" and r.name == curve.id for r in m.refs)]
    assembly.mates = [m for m in assembly.mates if m not in gone]
    set_assembly(document, assembly)
    _solve(document)
    return {"removed_mates": [m.id for m in gone]}


# ---------------------------------------------------------------------------
# mass properties


def _vector(value: np.ndarray) -> list[float]:
    return [round(float(v), 6) for v in value]


def _cmd_mass_properties(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    result = assembly_mass_properties(assembly)
    if not result.parts:
        raise CommandError("組合件沒有可以計算質量屬性的零件")
    return {
        "mass_g": round(result.mass, 6),
        "mass_kg": round(result.mass / 1000.0, 9),
        "volume_mm3": round(result.volume, 6),
        "center_of_mass_mm": _vector(result.center),
        "inertia_about_center_g_mm2": [_vector(row) for row in result.inertia_center],
        "inertia_about_origin_g_mm2": [_vector(row) for row in result.inertia_origin],
        "principal_moments_g_mm2": [round(v, 6) for v in result.principal_moments],
        "principal_axes": [_vector(row) for row in result.principal_axes],
        "parts": [
            {
                "id": p.id, "name": p.name, "material": p.material or None, "mass_g": round(p.mass, 6),
                "center_mm": _vector(p.center),
            }
            for p in result.parts
        ],
        "parts_without_material": result.unassigned,
        "default_density_kg_m3": DEFAULT_DENSITY,
        "report": mass_report(result, document.name),
    }


# ---------------------------------------------------------------------------
# standard parts library


def _cmd_stdpart_list(document: "Document", params: dict) -> dict:
    from shincad import stdparts

    out = []
    for kind in stdparts.all_standards():
        if params.get("standard") and kind.key != stdparts.get_standard(params["standard"]).key:
            continue
        entry: dict[str, Any] = {
            "standard": kind.standard, "name": kind.label, "group": kind.group, "sizes": list(kind.sizes),
        }
        if kind.has_length:
            entry["lengths_mm"] = {size: [float(v) for v in kind.lengths(size)] for size in kind.sizes}
        out.append(entry)
    return {"standards": out}


def _unit(vector: np.ndarray) -> np.ndarray:
    return vector / float(np.linalg.norm(vector))


def _pose_with_axis(origin: np.ndarray, axis: np.ndarray) -> np.ndarray:
    """Pose whose Z axis is ``axis`` and whose origin is ``origin`` (rotation about the axis is arbitrary)."""
    z = _unit(axis)
    helper = np.array([1.0, 0.0, 0.0]) if abs(z[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    x = _unit(np.cross(helper, z))
    y = np.cross(z, x)
    pose = np.eye(4)
    pose[:3, 0], pose[:3, 1], pose[:3, 2], pose[:3, 3] = x, y, z, origin
    return pose


def _face_world(assembly: Assembly, shapes: dict, spec: dict) -> tuple[Any, np.ndarray, np.ndarray | None, np.ndarray | None]:
    """(face info, world centre, world axis or None, world normal or None) of the face ``spec`` = {component, index}."""
    from shincad.kernel.topology import list_faces

    component_id = spec.get("component")
    if not component_id:
        raise CommandError("孔／止擋面需要指定 component（零組件 id）與 index（面的編號）")
    try:
        record = nested.component_record(assembly, component_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None
    shape = shapes.get(component_id) or library.load(record.part_path, record.config)[0]
    if shape is None:
        raise CommandError(f"零組件 {component_id} 沒有可用的實體")
    faces = list_faces(shape)
    index = spec.get("index")
    if not isinstance(index, int) or not 0 <= index < len(faces):
        raise CommandError(f"零組件 {component_id} 沒有編號 {index} 的面")
    face = faces[index]
    pose = nested.world_pose(assembly, component_id)
    if pose is None:
        raise CommandError(f"找不到零組件 {component_id} 的位置")
    rot, shift = pose[:3, :3], pose[:3, 3]
    local_center, local_axis = np.array(face.center), (np.array(face.axis) if face.axis is not None else None)
    if face.surface_type in ("cylinder", "cone"):
        from shincad.kernel import references as kernel_refs

        point, direction = kernel_refs.face_axis_line(shape, index)  # a point ON the axis, not the face's centroid
        local_center, local_axis = np.array(point, dtype=float), np.array(direction, dtype=float)
    center = rot @ local_center + shift
    axis = rot @ local_axis if local_axis is not None else None
    normal = rot @ np.array(face.normal) if face.normal is not None else None
    return face, center, axis, normal


def _cmd_stdpart_insert(document: "Document", params: dict) -> dict:
    """Insert a standard part; with ``hole`` (a cylindrical face) it is placed and mated like a Smart Fastener."""
    from shincad import stdparts
    from shincad.assembly import commands as base
    from shincad.assembly.problem import component_shapes

    try:
        kind, spec = stdparts.spec_of(params["standard"], params["size"], params.get("length"))
        path = stdparts.ensure_part(params["standard"], params["size"], params.get("length"))
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    except Exception as exc:  # noqa: BLE001  (generator failure)
        raise CommandError(f"無法產生標準件：{exc}") from None
    assembly = _assembly(document)
    shape, error = library.load(path)
    if shape is None:
        raise CommandError(error)
    faces = stdparts.mate_faces(shape)
    insert: dict[str, Any] = {"path": str(path), "name": params.get("name") or _next_name(assembly, spec.designation)}
    hole = params.get("hole")
    stop = params.get("stop")
    if hole and not stop and params.get("auto_stop"):  # 拖放到孔上: the end of the hole facing the viewer is the stop face
        from shincad.assembly import fasteners

        stop = fasteners.entrance_stop(assembly, hole, params.get("toward"), bool(params.get("flip")))
    mating: tuple[int, dict, dict | None] | None = None
    note = ""
    if hole:
        shapes, _ = component_shapes(assembly)
        face, center, axis, _normal = _face_world(assembly, shapes, hole)
        if face.surface_type != "cylinder" or axis is None or not face.radius:
            raise CommandError("hole 必須是圓柱面（孔的內壁或軸的外面）")
        axis = _unit(axis)
        match = faces.cylinder_near(face.radius)
        wanted = kind.mating_radii(spec)
        if match is None or not any(abs(face.radius - r) <= 0.35 * r + 0.6 for r in wanted):
            sizes = "、".join(f"{2 * r:g}" for r in wanted)
            raise CommandError(
                f"孔的直徑 {2 * face.radius:g} mm 與 {spec.designation} 不相符（需要約 {sizes} mm）"
            )
        stop_info = None
        if stop:
            stop_face, stop_center, _stop_axis, stop_normal = _face_world(assembly, shapes, stop)
            if stop_face.surface_type != "plane" or stop_normal is None:
                raise CommandError("stop（止擋面）必須是平面")
            direction = _unit(stop_normal)
            # the point of the hole axis that lies in the plane of the stop face
            along = float(direction @ axis)
            t = float(direction @ (stop_center - center)) / along if abs(along) > 1e-9 else 0.0
            origin = center + axis * t
            stop_info = stop
        else:
            direction = axis if axis[2] >= -1e-9 else -axis
            if params.get("flip"):
                direction = -direction
            origin = _hole_end(assembly, shapes, hole, center, axis, direction)
            note = "沒有指定止擋面，放在孔的端點；結合只做同軸心"
        insert["transform"] = P.to_list(_pose_with_axis(origin, direction))
        mating = (match[1], hole, stop_info if faces.stop is not None else None)
    else:
        for key in ("position", "rotation", "transform"):
            if params.get(key) is not None:
                insert[key] = params[key]
    result = base._cmd_component_insert(document, {**insert, "fixed": False})
    out = {"component_id": result["component_id"], "name": result["name"], "designation": spec.designation, "path": str(path)}
    if mating is not None:
        cylinder_index, hole_spec, stop_spec = mating
        new_id = result["component_id"]
        mates = []
        concentric = base._cmd_mate_add(
            document,
            {
                "type": "concentric",
                "refs": [{"kind": "face", "component": new_id, "index": cylinder_index}, {"kind": "face", **hole_spec}],
                "name": f"{spec.designation} 同軸心",
            },
        )
        mates.append(concentric["mate_id"])
        if stop_spec is not None and faces.stop is not None:
            coincident = base._cmd_mate_add(
                document,
                {
                    "type": "coincident",
                    "refs": [{"kind": "face", "component": new_id, "index": faces.stop}, {"kind": "face", **stop_spec}],
                    "name": f"{spec.designation} 重合",
                },
            )
            mates.append(coincident["mate_id"])
        out["mates"] = mates
        out["degrees_of_freedom"] = get_status_total(document)
    if note:
        out["note"] = note
    return out


def get_status_total(document: "Document") -> int:
    from shincad.assembly.problem import get_status

    return get_status(document).total_dof


def _next_name(assembly: Assembly, designation: str) -> str:
    n = sum(1 for c in assembly.components if c.name.startswith(designation)) + 1
    return f"{designation}-{n}"


def _hole_end(assembly: Assembly, shapes: dict, hole: dict, center: np.ndarray, axis: np.ndarray, direction: np.ndarray) -> np.ndarray:
    """The end of the hole's cylinder on the side ``direction`` points to (centre of the face along the axis)."""
    from shincad.kernel.topology import list_faces

    component_id = hole["component"]
    record = nested.component_record(assembly, component_id)
    shape = shapes.get(component_id) or library.load(record.part_path, record.config)[0]
    pose = nested.world_pose(assembly, component_id)
    assert pose is not None
    best = None
    for face in list_faces(shape):
        if face.surface_type != "plane" or face.normal is None:
            continue
        normal = pose[:3, :3] @ np.array(face.normal)
        if abs(float(normal @ axis)) < 0.999:
            continue
        where = pose[:3, :3] @ np.array(face.center) + pose[:3, 3]
        along = float((where - center) @ direction)
        if float(normal @ direction) > 0.0 and (best is None or along > best[0]):
            best = (along, where)
    if best is None:
        return center
    return center + axis * float((best[1] - center) @ axis)


# ---------------------------------------------------------------------------
# registration

_COMPONENT_ID = {"type": "string", "description": "零組件 id（例如 comp1）；子組合件裡的零組件用 id 路徑（例如 comp3/comp1）"}
_REF_FACE = {
    "type": "object",
    "properties": {
        "component": {"type": "string", "description": "零組件 id（子組合件裡的零組件用 comp3/comp1）"},
        "index": {"type": "integer", "description": "面在零件上的編號（component_geometry 可查）"},
    },
    "required": ["component", "index"],
}


def _specs() -> list[CommandSpec]:
    def spec(name: str, description: str, label: str, schema: dict, handler: Any) -> CommandSpec:
        return CommandSpec(name=name, description=description, label=label, schema=schema, handler=handler, assembly_only=True)

    return [
        spec(
            "component_flexible",
            "把子組合件（.shasm 零組件）設為「彈性」或改回剛性。彈性：子組合件內部的結合在這個組合件裡一起求解，"
            "裡面的零組件可以個別移動（component_move／拖曳）與結合（零組件 id 用 comp3/comp1 路徑）；剛性：整個子組合件是一個剛體。"
            "每個子組合件零組件各自設定。參數 component_id；flexible（預設 true）。",
            "彈性子組合件",
            {
                "type": "object",
                "properties": {
                    "component_id": _COMPONENT_ID,
                    "flexible": {"type": "boolean", "default": True, "description": "true 彈性、false 剛性"},
                },
                "required": ["component_id"],
            },
            _cmd_component_flexible,
        ),
        spec(
            "assembly_curve_add",
            "在組合件加入一條 3D 曲線（折線，組合件座標、mm），用來當路徑結合的路徑（結合參考 kind=curve、name＝曲線 id）。"
            "參數 points：[[x, y, z], ...]（至少 2 點）；name、closed 可省略。回傳 data.curve_id。",
            "加入組合件曲線",
            {
                "type": "object",
                "properties": {
                    "points": {
                        "type": "array", "minItems": 2,
                        "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                        "description": "曲線通過的點 [[x, y, z], ...]（mm）",
                    },
                    "name": {"type": "string", "description": "曲線名稱（可省略）"},
                    "closed": {"type": "boolean", "description": "是否封閉（最後一點接回第一點）"},
                },
                "required": ["points"],
            },
            _cmd_curve_add,
        ),
        spec(
            "assembly_curve_from_edges",
            "把零組件上的邊（目前位置）串成一條組合件曲線，之後可當路徑結合的路徑。"
            "參數 edges：[{component, index}, ...]（index 是邊在零件上的編號）；name 可省略。回傳 data.curve_id。",
            "由邊建立組合件曲線",
            {
                "type": "object",
                "properties": {
                    "edges": {"type": "array", "minItems": 1, "items": _REF_FACE, "description": "邊的清單，每項 {component, index}"},
                    "name": {"type": "string"},
                },
                "required": ["edges"],
            },
            _cmd_curve_from_edges,
        ),
        spec(
            "assembly_curve_delete",
            "刪除組合件曲線（同時刪除用到它的路徑結合）。參數 curve_id。",
            "刪除組合件曲線",
            {"type": "object", "properties": {"curve_id": {"type": "string"}}, "required": ["curve_id"]},
            _cmd_curve_delete,
        ),
        spec(
            "assembly_mass_properties",
            "組合件的質量屬性：總質量（g）、質心、慣性矩，依每個零件自己的材質（part_material_set）的密度計算，包含子組合件裡的零件；"
            "沒有材質的零件以 1000 kg/m³ 計並列在 parts_without_material。不會修改文件。",
            "組合件質量屬性",
            {"type": "object", "properties": {}},
            _cmd_mass_properties,
        ),
        spec(
            "stdpart_list",
            "列出標準件庫：ISO 4762 內六角螺釘、ISO 4017 六角螺栓、ISO 4032 六角螺帽、ISO 7089 平墊圈、ISO 15 深溝球軸承（6000 系列）、"
            "ISO 2338 圓柱銷，及各自的尺寸與可用長度。參數 standard 可只列一種。不會修改文件。",
            "標準件庫清單",
            {"type": "object", "properties": {"standard": {"type": "string", "description": "例如 ISO 4762"}}},
            _cmd_stdpart_list,
        ),
        spec(
            "stdpart_insert",
            "插入標準件（需要時才產生零件並快取）。standard 例如 \"ISO 4762\"；size 例如 \"M6\"（軸承 \"6005\"）；螺釘、螺栓、銷要 length（mm）。"
            "給 hole（孔的圓柱面或軸的圓柱面 {component, index}）時像 SolidWorks 智慧扣件：標準件放進孔裡並加同軸心結合；"
            "再給 stop（止擋面，平面 {component, index}，例如板子的表面、墊圈的上面）時再加重合結合，標準件的承面貼住它。"
            "疊墊圈與螺帽時，hole 選螺釘的桿部圓柱面、stop 選板子或前一個墊圈的面。flip：反向（從孔的另一端裝入）。"
            "沒給 hole 時放在既有零組件旁（可用 position／rotation）。BOM 說明會顯示如 ISO 4762 M6x20。回傳 data.component_id 與 data.mates。",
            "插入標準件",
            {
                "type": "object",
                "properties": {
                    "standard": {"type": "string", "description": "標準，例如 ISO 4762、ISO 4017、ISO 4026、ISO 4032、ISO 4035、ISO 7089、DIN 127、ISO 15、ISO 2338"},
                    "size": {"type": "string", "description": "尺寸，例如 M6；軸承為型號，例如 6005"},
                    "length": {"type": "number", "description": "長度 mm（螺釘、螺栓、銷必填）"},
                    "hole": {**_REF_FACE, "description": "孔或軸的圓柱面 {component, index}（智慧扣件）"},
                    "stop": {**_REF_FACE, "description": "止擋面（平面）{component, index}；標準件的承面會重合到它"},
                    "flip": {"type": "boolean", "description": "反向（從另一端裝入）"},
                    "auto_stop": {"type": "boolean", "description": "給 hole 但沒給 stop 時，自動用孔面向觀看者那一端的平面當止擋面（拖放用）"},
                    "toward": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3, "description": "auto_stop 用：朝向觀看者的方向"},
                    "name": {"type": "string"},
                    "position": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "rotation": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                },
                "required": ["standard", "size"],
            },
            _cmd_stdpart_insert,
        ),
    ]


def register_wave_y_commands(registry: CommandRegistry) -> None:
    for command in _specs():
        try:
            registry.register(command)
        except DuplicateCommandError:
            pass
