"""Exploded view commands (爆炸視圖): steps, 爆炸／解除爆炸 and the animation request.

All undoable and shared by the GUI and the AI assistant (``assembly_only``). A step only changes where the
components are *shown*; the mates, the stored poses and the solver never see it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shincad.assembly.entities import MateReferenceError, make_ref
from shincad.assembly.explode import ExplodeError, direction_of, explode_offsets, step_offsets
from shincad.assembly.library import library
from shincad.assembly.model import (
    EXPLODE_AXES,
    FEATURE_KINDS,
    Assembly,
    ExplodeStep,
    get_assembly,
    set_assembly,
)
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["ANIMATION_FRAMES", "register_explode_commands"]

#: Frames of the explode / collapse animation (the GUI plays them with a timer).
ANIMATION_FRAMES = 24

_STEP_ID = {"type": "string", "description": "爆炸步驟 id（例如 xstep1，explode_info 可查）"}
_DIRECTION = {
    "type": "object",
    "description": (
        "爆炸方向（三選一）：{\"axis\": \"x\"|\"y\"|\"z\"}（組合件座標軸）；{\"vector\": [x, y, z]}（任意方向）；"
        "{\"ref\": {\"kind\": \"face\"|\"edge\"|\"plane\"|\"ref_plane\"|\"ref_axis\", \"component\": 零組件 id, "
        "\"index\" 或 \"name\" 或 \"feature\": …}}（平面取法線，直線邊／圓柱面／基準軸取軸線方向；"
        "格式同結合的參考，component 省略＝組合件本身的基準面）"
    ),
}


def _assembly(document: "Document") -> Assembly:
    try:
        return get_assembly(document)
    except ValueError as exc:
        raise CommandError(str(exc)) from None


def _step(assembly: Assembly, step_id: str) -> ExplodeStep:
    try:
        return assembly.explode.step(step_id)
    except KeyError as exc:
        raise CommandError(exc.args[0]) from None


def _parse_direction(assembly: Assembly, spec: Any) -> dict[str, Any]:
    if not isinstance(spec, dict):
        raise CommandError("direction 必須是物件，例如 {\"axis\": \"z\"}")
    if "axis" in spec:
        axis = str(spec["axis"]).lower()
        if axis not in EXPLODE_AXES:
            raise CommandError("direction.axis 必須是 x、y 或 z")
        return {"axis": axis}
    if "vector" in spec:
        vector = spec["vector"]
        if not isinstance(vector, (list, tuple)) or len(vector) != 3:
            raise CommandError("direction.vector 必須是 [x, y, z]")
        if sum(float(v) ** 2 for v in vector) < 1e-18:
            raise CommandError("direction.vector 不可為零向量")
        return {"vector": [float(v) for v in vector]}
    if "ref" in spec:
        ref_spec = spec["ref"]
        if not isinstance(ref_spec, dict):
            raise CommandError("direction.ref 必須是物件")
        component_id = ref_spec.get("component")
        shape, datums = None, ()
        if component_id is not None:
            try:
                component = assembly.component(component_id)
            except KeyError as exc:
                raise CommandError(exc.args[0]) from None
            shape, _ = library.load(component.part_path)
            datums = library.datums(component.part_path) if ref_spec.get("kind") in FEATURE_KINDS else ()
        elif ref_spec.get("kind") != "plane":
            raise CommandError("省略 component 時，direction.ref 只能是組合件的基準面（kind=plane）")
        try:
            ref = make_ref(shape, component_id, ref_spec, datums)
        except MateReferenceError as exc:
            raise CommandError(str(exc)) from None
        return {"ref": ref.to_dict()}
    raise CommandError("direction 需要 axis、vector 或 ref 其中之一")


def _check_components(assembly: Assembly, ids: Any) -> list[str]:
    if not isinstance(ids, list) or not ids:
        raise CommandError("components 需要至少一個零組件 id")
    out: list[str] = []
    for cid in ids:
        try:
            assembly.component(cid)
        except (KeyError, TypeError):
            raise CommandError(f"找不到零組件 '{cid}'") from None
        if cid not in out:
            out.append(cid)
    return out


def _next_step_name(assembly: Assembly) -> str:
    used = {s.name for s in assembly.explode.steps}
    n = len(assembly.explode.steps) + 1
    while f"步驟{n}" in used:
        n += 1
    return f"步驟{n}"


def _validate(assembly: Assembly, step: ExplodeStep) -> None:
    try:
        step_offsets(assembly, step)
    except ExplodeError as exc:
        raise CommandError(str(exc)) from None


def _offsets_report(assembly: Assembly, step: ExplodeStep) -> dict[str, list[float]]:
    return {cid: [round(float(v), 4) for v in off] for cid, off in step_offsets(assembly, step).items()}


def _cmd_step_add(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    step = ExplodeStep(
        id=document.new_id("xstep"),
        name=(params.get("name") or "").strip() or _next_step_name(assembly),
        components=_check_components(assembly, params.get("components")),
        direction=_parse_direction(assembly, params.get("direction")),
        distance=float(params.get("distance", 50.0)),
        reverse=bool(params.get("reverse", False)),
        auto_space=bool(params.get("auto_space", False)),
        spacing=float(params.get("spacing", 20.0)),
    )
    _validate(assembly, step)
    index = params.get("index")
    steps = assembly.explode.steps
    steps.insert(len(steps) if index is None else max(0, min(int(index), len(steps))), step)
    assembly.explode.active = True
    set_assembly(document, assembly)
    return {"step_id": step.id, "name": step.name, "offsets": _offsets_report(assembly, step)}


def _cmd_step_edit(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    step = _step(assembly, params["step_id"])
    if "components" in params:
        step.components = _check_components(assembly, params["components"])
    if "direction" in params:
        step.direction = _parse_direction(assembly, params["direction"])
    for key in ("distance", "spacing"):
        if key in params:
            setattr(step, key, float(params[key]))
    for key in ("reverse", "auto_space"):
        if key in params:
            setattr(step, key, bool(params[key]))
    if "name" in params:
        name = params["name"].strip()
        if not name:
            raise CommandError("步驟名稱不可只有空白")
        step.name = name
    _validate(assembly, step)
    assembly.explode.active = True
    set_assembly(document, assembly)
    return {"step_id": step.id, "name": step.name, "offsets": _offsets_report(assembly, step)}


def _cmd_step_delete(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    step = _step(assembly, params["step_id"])
    assembly.explode.steps.remove(step)
    set_assembly(document, assembly)
    return {"remaining": len(assembly.explode.steps)}


def _cmd_step_reorder(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    step = _step(assembly, params["step_id"])
    steps = assembly.explode.steps
    steps.remove(step)
    steps.insert(max(0, min(int(params["index"]), len(steps))), step)
    set_assembly(document, assembly)
    return {"order": [s.name for s in steps]}


def _set_active(document: "Document", wanted: bool | None) -> dict:
    assembly = _assembly(document)
    if assembly.explode.is_empty():
        raise CommandError("這個組合件還沒有爆炸步驟，請先用 explode_step_add 加入")
    assembly.explode.active = (not assembly.explode.active) if wanted is None else wanted
    set_assembly(document, assembly)
    return {"exploded": assembly.explode.active}


def _cmd_toggle(document: "Document", params: dict) -> dict:
    return _set_active(document, params.get("exploded"))


def _cmd_animate(document: "Document", params: dict) -> dict:
    """The end state is what is stored; the GUI plays ``frames`` interpolated frames toward it."""
    data = _set_active(document, bool(params["exploded"]))
    data["frames"] = ANIMATION_FRAMES
    return data


def _cmd_clear(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    removed = len(assembly.explode.steps)
    assembly.explode.steps.clear()
    set_assembly(document, assembly)
    return {"removed_steps": removed}


def _cmd_info(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    names = {c.id: c.name for c in assembly.components}
    steps = []
    for step in assembly.explode.steps:
        try:
            vector = [round(float(v), 4) for v in direction_of(assembly, step.direction, step.reverse)]
            error = ""
        except ExplodeError as exc:
            vector, error = [], str(exc)
        steps.append(
            {
                "id": step.id,
                "name": step.name,
                "components": [{"id": c, "name": names.get(c, "?")} for c in step.components],
                "direction": vector,
                "distance": step.distance,
                "auto_space": step.auto_space,
                "spacing": step.spacing,
                "error": error,
            }
        )
    return {
        "exploded": assembly.explode.active and not assembly.explode.is_empty(),
        "steps": steps,
        "offsets": {
            names.get(cid, cid): [round(float(v), 4) for v in off] for cid, off in explode_offsets(assembly).items()
        },
    }


def _specs() -> list[CommandSpec]:
    def spec(name: str, description: str, label: str, schema: dict, handler: Any, **flags: bool) -> CommandSpec:
        return CommandSpec(
            name=name, description=description, label=label, schema=schema, handler=handler, assembly_only=True, **flags
        )

    def schema(*required: str, **properties: dict) -> dict:
        return {"type": "object", "properties": properties, "required": list(required)}

    step_props = {
        "components": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
            "description": "這一步要移動的零組件 id 清單",
        },
        "direction": _DIRECTION,
        "distance": {"type": "number", "default": 50, "description": "爆炸距離（mm），沿方向移動"},
        "reverse": {"type": "boolean", "default": False, "description": "反向（方向取反）"},
        "auto_space": {
            "type": "boolean",
            "default": False,
            "description": "自動間隔：多個零組件沿方向依序再各多隔 spacing（mm），均勻散開",
        },
        "spacing": {"type": "number", "default": 20, "description": "自動間隔的間距（mm）"},
        "name": {"type": "string", "description": "步驟名稱（可省略，預設「步驟N」）"},
    }
    return [
        spec(
            "explode_step_add",
            "新增一個爆炸步驟（爆炸視圖）：把選定的零組件沿方向移動一段距離，只改變顯示位置，不改動結合與零組件位姿。"
            "會自動進入爆炸狀態。可選 auto_space 讓多個零組件均勻間隔散開。參數 components、direction、distance；"
            "index：插入位置（可省略＝放最後）。回傳 data.step_id。",
            "新增爆炸步驟",
            schema(
                "components", "direction",
                index={"type": "integer", "minimum": 0, "description": "插入位置（0 起算，可省略＝最後）"},
                **step_props,
            ),
            _cmd_step_add,
        ),
        spec(
            "explode_step_edit",
            "修改爆炸步驟的零組件、方向、距離、反向、自動間隔或名稱。參數 step_id。",
            "編輯爆炸步驟",
            schema("step_id", step_id=_STEP_ID, **step_props),
            _cmd_step_edit,
        ),
        spec(
            "explode_step_delete", "刪除爆炸步驟。參數 step_id。", "刪除爆炸步驟",
            schema("step_id", step_id=_STEP_ID), _cmd_step_delete,
        ),
        spec(
            "explode_step_reorder",
            "調整爆炸步驟的順序（步驟依序累加位移）。參數 step_id；index：新的位置（0 起算）。",
            "調整爆炸步驟順序",
            schema("step_id", "index", step_id=_STEP_ID, index={"type": "integer", "minimum": 0}),
            _cmd_step_reorder,
        ),
        spec(
            "explode_toggle",
            "爆炸／解除爆炸：切換組合件是否以爆炸狀態顯示（需已有爆炸步驟）。參數 exploded：true 爆炸、false 解除，省略＝切換。",
            "爆炸／解除爆炸",
            schema(exploded={"type": "boolean", "description": "true 爆炸、false 解除爆炸，省略＝切換"}),
            _cmd_toggle,
        ),
        spec(
            "explode_animate",
            "動畫爆炸／動畫解除爆炸：在視窗以約 1 秒的動畫過渡到爆炸（exploded=true）或收合（false）狀態，結果與 explode_toggle 相同。",
            "動畫爆炸",
            schema("exploded", exploded={"type": "boolean", "description": "true 動畫爆炸、false 動畫解除爆炸"}),
            _cmd_animate,
        ),
        spec(
            "explode_clear", "刪除整個爆炸視圖（所有爆炸步驟）。", "刪除爆炸視圖", schema(), _cmd_clear,
        ),
        spec(
            "explode_info",
            "回報爆炸視圖：是否爆炸中、每個步驟（零組件、方向、距離）與每個零組件的總位移。不會修改文件。",
            "爆炸視圖資訊", schema(), _cmd_info, view_only=True,
        ),
    ]


def register_explode_commands(registry: CommandRegistry) -> None:
    for command in _specs():
        try:
            registry.register(command)
        except DuplicateCommandError:
            pass
