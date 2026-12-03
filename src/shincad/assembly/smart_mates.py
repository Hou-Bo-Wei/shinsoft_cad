"""智慧結合 (SmartMates) and 結合參考 (mate references).

``smart_mate`` picks the obvious mate for two entities (what SolidWorks does when you Alt-drag one onto the other)
and says which other types fit, so the small popup toolbar can offer them; ``mate_retype`` changes the type of an
existing mate. A part can carry 結合參考 (the ``mate_reference`` feature, see ``mate_ref_features``): when two parts
have references of the same name they mate by themselves when one is inserted (``auto_mate_component``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shincad.assembly import nested
from shincad.assembly.commands import _assembly, _check_solved, _cmd_mate_add, _commit, _component, _get_mate, _make_ref, _solved
from shincad.assembly.entities import MateReferenceError, entity_from_ref
from shincad.assembly.library import library
from shincad.assembly.model import MATE_LABELS, Assembly, Mate, MateRef, ref_count_range
from shincad.assembly.problem import component_shapes, get_status, mate_involved, settle_mate
from shincad.assembly.solver import Entity, mate_is_valid
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["alternatives_for", "auto_mate_component", "choose_mate", "register_commands"]

#: The order the popup toolbar lists the types in (SolidWorks: 重合、平行、垂直、相切、同軸心、距離、角度、鎖定).
_ORDER = ("coincident", "parallel", "perpendicular", "tangent", "concentric", "distance", "angle", "lock")


def _is_axis(e: Entity) -> bool:
    return e.kind == "line" and e.radius is not None


def choose_mate(ea: Entity, eb: Entity) -> str:
    """The obvious mate type for two entities (``coincident`` unless both are cylinders / circles, or one is a cylinder
    against a plane)."""
    if _is_axis(ea) and _is_axis(eb):
        return "concentric"
    if {ea.kind, eb.kind} == {"plane", "line"}:
        line = ea if ea.kind == "line" else eb
        if _is_axis(line) and not line.circle:  # a circular edge against a plane is 重合 (the circle lies in it)
            return "tangent"
    return "coincident"


def alternatives_for(ea: Entity, eb: Entity) -> list[str]:
    """Every mate type that fits the two entities, the obvious one first."""
    primary = choose_mate(ea, eb)
    fits = [t for t in _ORDER if t == "lock" or mate_is_valid(t, ea.kind, eb.kind)]
    if not (_is_axis(ea) and _is_axis(eb)) and "concentric" in fits:
        fits.remove("concentric")
    if primary in fits:
        fits.remove(primary)
    return [primary, *fits]


def _entities(assembly: Assembly, refs: list[MateRef]) -> tuple[Entity | None, Entity | None]:
    shapes: dict[str, Any] = {}
    out = []
    for ref in refs[:2]:
        record = _component(assembly, ref.component) if ref.component else None
        shape = None
        if record is not None:
            shape = shapes.setdefault(record.id, library.load(record.part_path, record.config)[0])
        datums = library.datums(record.part_path, record.config) if record is not None else ()
        try:
            out.append(entity_from_ref(ref, shape, datums))
        except MateReferenceError as exc:
            raise CommandError(str(exc)) from None
    return out[0], out[1]


def _cmd_smart_mate(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    refs_spec = params["refs"]
    shapes, _ = component_shapes(assembly, only={nested.top_id(s["component"]) for s in refs_spec if s.get("component")})
    refs = [_make_ref(assembly, shapes, spec) for spec in refs_spec]
    ea, eb = _entities(assembly, refs)
    if ea is None or eb is None:
        raise CommandError("智慧結合需要面、邊、頂點或基準面（不能選整個零組件）")
    wanted = params.get("type")
    choices = alternatives_for(ea, eb)
    mate_type = wanted or choices[0]
    if mate_type not in choices:
        raise CommandError(f"這兩個實體不能用「{MATE_LABELS.get(mate_type, mate_type)}」結合（可用：{'、'.join(MATE_LABELS[t] for t in choices)}）")
    data = _cmd_mate_add(document, {
        "type": mate_type, "refs": refs_spec, "alignment": params.get("alignment", "auto"), "flip": bool(params.get("flip", False)),
        "value": float(params.get("value", 0.0)),
    })
    return {**data, "type": mate_type, "label": MATE_LABELS[mate_type], "alternatives": choices}


def _cmd_mate_alternatives(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    mate = _get_mate(assembly, params["mate_id"])
    if len(mate.refs) != 2 or mate.type in ("gear", "rack_pinion", "screw", "path"):
        return {"mate_id": mate.id, "type": mate.type, "alternatives": [mate.type]}
    ea, eb = _entities(assembly, mate.refs)
    if ea is None or eb is None:
        return {"mate_id": mate.id, "type": mate.type, "alternatives": [mate.type]}
    return {"mate_id": mate.id, "type": mate.type, "aligned": mate.aligned, "alternatives": alternatives_for(ea, eb)}


def _cmd_mate_retype(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    mate = _get_mate(assembly, params["mate_id"])
    new = params["type"]
    low, high = ref_count_range(new)
    if not low <= len(mate.refs) <= high:
        raise CommandError(f"「{MATE_LABELS[new]}」結合需要 {low} 個參考，這個結合有 {len(mate.refs)} 個")
    if new != "lock" and len(mate.refs) == 2:
        ea, eb = _entities(assembly, mate.refs)
        if ea is not None and eb is not None and new not in alternatives_for(ea, eb):
            raise CommandError(f"這兩個實體不能用「{MATE_LABELS[new]}」結合")
    mate.type = new
    mate.relative = mate.ref_dir = mate.data = None
    mate.limit_min = mate.limit_max = None
    mate.value = float(params.get("value", 0.0)) if new in ("distance", "angle") else 0.0
    if new == "lock":
        mate.refs = [MateRef("component", r.component) for r in mate.refs]
    alignment = params.get("alignment", "auto")
    error = settle_mate(assembly, mate, alignment)
    if error is not None:
        raise CommandError(error)
    if "flip" in params:
        mate.flip = bool(params["flip"])
    _commit(document, assembly)
    _check_solved(document, assembly, mate)
    return {"mate_id": mate.id, "type": mate.type, "aligned": mate.aligned, "degrees_of_freedom": get_status(document).total_dof}


# -- 結合參考 ------------------------------------------------------------------------------------------------


def auto_mate_component(document: "Document", component_id: str) -> list[dict]:
    """Mate ``component_id`` to the other components that have a 結合參考 of the same name. Returns what was made:
    ``[{"mate_id", "name", "type", "other"}]`` (a pair that cannot be mated is skipped)."""
    assembly = _assembly(document)
    record = _component(assembly, component_id)
    mine = library.mate_references(record.part_path, record.config)
    if not mine:
        return []
    made: list[dict] = []
    for ref in mine:
        for other in assembly.components:
            if other.id == record.id or other.suppressed or other.derived:
                continue
            match = next((r for r in library.mate_references(other.part_path, other.config) if r.name == ref.name and r.kind == ref.kind), None)
            if match is None:
                continue
            refs = [MateRef(ref.kind, record.id, ref.selector), MateRef(match.kind, other.id, match.selector)]
            shapes = {record.id: library.load(record.part_path, record.config)[0], other.id: library.load(other.part_path, other.config)[0]}
            try:
                ea = entity_from_ref(refs[0], shapes[record.id])
                eb = entity_from_ref(refs[1], shapes[other.id])
            except MateReferenceError:
                continue
            assert ea is not None and eb is not None
            fits = alternatives_for(ea, eb)
            mate_type = ref.mate_type if ref.mate_type in fits else fits[0]
            mate = Mate(
                id=document.new_id("mate"), type=mate_type, name=f"{MATE_LABELS[mate_type]}（{ref.name}）", refs=refs,
            )
            assembly.mates.append(mate)
            alignment = {"closest": "auto", "aligned": "aligned", "anti_aligned": "anti_aligned"}[ref.alignment]
            error = settle_mate(assembly, mate, alignment)
            if error is not None:
                assembly.mates.remove(mate)
                continue
            _commit(document, assembly)
            status = _solved(document)
            if not status.solved or status.mates.get(mate.id, ("ok", ""))[0] == "error":
                assembly = _assembly(document)
                assembly.mates = [m for m in assembly.mates if m.id != mate.id]
                _commit(document, assembly)
                _solved(document)
                assembly = _assembly(document)
                continue
            assembly = _assembly(document)
            made.append({"mate_id": mate.id, "name": mate.name, "type": mate_type, "other": other.id})
            break  # one partner per reference
    return made


def _cmd_mate_references_apply(document: "Document", params: dict) -> dict:
    made = auto_mate_component(document, params["component_id"])
    return {"component_id": params["component_id"], "mates": made}


def _cmd_mate_reference_add(document: "Document", params: dict) -> dict:
    """Part command: a 結合參考 feature on a face / edge / vertex of the part (by index, as ``component_geometry`` lists)."""
    from shincad.core.builtin_commands import _cmd_feature_add, _get_part
    from shincad.kernel import references as refs
    from shincad.kernel.references import StaleReferenceError

    part = _get_part(document, params["part_id"])
    if part.shape is None:
        raise CommandError("零件還沒有實體，不能加結合參考")
    kind, index = params["kind"], params["index"]
    maker = {"face": refs.face_reference, "edge": refs.edge_reference, "vertex": refs.vertex_reference}[kind]
    try:
        selector = maker(part.shape, index)
    except StaleReferenceError as exc:
        raise CommandError(str(exc)) from None
    return _cmd_feature_add(document, {
        "part_id": part.id, "type": "mate_reference", "name": params["name"],
        "params": {"entity": {"kind": kind, "selector": selector}, "mate_type": params.get("mate_type", "auto"), "alignment": params.get("alignment", "closest")},
    })


def _cmd_component_mate_references(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    record = _component(assembly, params["component_id"])
    return {"component_id": record.id, "references": [
        {"name": r.name, "kind": r.kind, "mate_type": r.mate_type, "alignment": r.alignment}
        for r in library.mate_references(record.part_path, record.config)
    ]}


_REF_SPEC = {
    "type": "object",
    "description": "一個結合參考：kind 是 face／edge／vertex／plane／ref_plane…，component 零組件 id，index 是面／邊／頂點編號（同 mate_add 的 refs）",
}


def register_commands(registry: CommandRegistry) -> None:
    types = list(MATE_LABELS)
    specs = [
        CommandSpec(
            name="smart_mate",
            description=(
                "智慧結合：給兩個實體（refs，同 mate_add），自動挑最明顯的結合——平面對平面＝重合、圓柱面／圓形邊對圓柱面／圓形邊＝同軸心、"
                "圓柱面對平面＝相切、其他＝重合。回傳 alternatives（這兩個實體還能用的類型，可用 mate_retype 改）。type 可強制指定類型。"
            ),
            label="智慧結合",
            schema={
                "type": "object",
                "properties": {
                    "refs": {"type": "array", "items": _REF_SPEC, "minItems": 2, "maxItems": 2, "description": "兩個參考（同 mate_add）"},
                    "type": {"type": "string", "enum": types, "description": "強制指定結合類型（省略＝自動）"},
                    "alignment": {"type": "string", "enum": ["auto", "aligned", "anti_aligned"], "default": "auto"},
                    "flip": {"type": "boolean", "default": False},
                    "value": {"type": "number", "default": 0, "description": "距離／角度結合的數值"},
                },
                "required": ["refs"],
            },
            handler=_cmd_smart_mate, assembly_only=True,
        ),
        CommandSpec(
            name="mate_alternatives",
            description="某個結合的兩個實體還能用哪些結合類型（智慧結合彈出工具列用）。參數 mate_id。只讀。",
            label="結合的替代類型",
            schema={"type": "object", "properties": {"mate_id": {"type": "string"}}, "required": ["mate_id"]},
            handler=_cmd_mate_alternatives, assembly_only=True,
        ),
        CommandSpec(
            name="mate_retype",
            description="改變既有結合的類型（例如把重合改成距離）。type：新類型；alignment：auto／aligned／anti_aligned；value：距離（mm）或角度（度）；flip：反向。",
            label="改變結合類型",
            schema={
                "type": "object",
                "properties": {
                    "mate_id": {"type": "string"}, "type": {"type": "string", "enum": types},
                    "alignment": {"type": "string", "enum": ["auto", "aligned", "anti_aligned"], "default": "auto"},
                    "value": {"type": "number", "default": 0}, "flip": {"type": "boolean"},
                },
                "required": ["mate_id", "type"],
            },
            handler=_cmd_mate_retype, assembly_only=True,
        ),
        CommandSpec(
            name="mate_references_apply",
            description="結合參考：把零組件跟其他零組件裡同名的結合參考自動結合（零件上用 mate_reference_add 標記）。component_insert 的 auto_mate=true 會自動做這件事。",
            label="依結合參考自動結合",
            schema={"type": "object", "properties": {"component_id": {"type": "string"}}, "required": ["component_id"]},
            handler=_cmd_mate_references_apply, assembly_only=True,
        ),
        CommandSpec(
            name="component_mate_references",
            description="列出零組件的零件上有哪些結合參考（名稱、種類、結合類型）。只讀。",
            label="零組件的結合參考",
            schema={"type": "object", "properties": {"component_id": {"type": "string"}}, "required": ["component_id"]},
            handler=_cmd_component_mate_references, assembly_only=True,
        ),
        CommandSpec(
            name="mate_reference_add",
            description=(
                "（零件）在零件的面、邊或頂點上加「結合參考」：name 是比對用的名稱（兩個零件有同名的結合參考，放進組合件就會自動結合）；"
                "kind＝face／edge／vertex，index 是它的編號；mate_type：auto 或 coincident／concentric／parallel／perpendicular／tangent；"
                "alignment：closest／aligned／anti_aligned。"
            ),
            label="加入結合參考",
            schema={
                "type": "object",
                "properties": {
                    "part_id": {"type": "string"}, "name": {"type": "string", "minLength": 1, "description": "比對用的名稱"},
                    "kind": {"type": "string", "enum": ["face", "edge", "vertex"]}, "index": {"type": "integer", "minimum": 0},
                    "mate_type": {"type": "string", "enum": ["auto", "coincident", "concentric", "parallel", "perpendicular", "tangent"], "default": "auto"},
                    "alignment": {"type": "string", "enum": ["closest", "aligned", "anti_aligned"], "default": "closest"},
                },
                "required": ["part_id", "name", "kind", "index"],
            },
            handler=_cmd_mate_reference_add,
        ),
    ]
    for spec in specs:
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
