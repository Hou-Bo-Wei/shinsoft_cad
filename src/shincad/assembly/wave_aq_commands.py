"""Wave AQ commands: mate diagnostics (MateXpert), clearance verification, hole alignment, SpeedPak.

(The face references of ``ext_ref_add_face`` live in ``ext_refs``.) Registered from ``wave_am_commands``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from shincad.assembly import clearance, filesnap, matexpert, nested, speedpak
from shincad.assembly.commands import _assembly, _commit, _component, _solved
from shincad.assembly.library import SPEEDPAK, library
from shincad.assembly.model import Assembly, get_assembly, set_assembly
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_wave_aq_commands"]

_STATE_TEXT = {
    "interference": "干涉", "contact": "接觸", "too_close": "間隙過小", "ok": "正常",
    "aligned": "已對正", "misaligned": "未對正", "tilted": "軸線歪斜",
}


def _name_of(assembly: Assembly, component_id: str) -> str:
    try:
        record = nested.component_record(assembly, component_id)
    except KeyError:
        return component_id
    if nested.is_nested(component_id):
        return f"{assembly.component(nested.top_id(component_id)).name}/{record.name}"
    return record.name


# -- MateXpert ------------------------------------------------------------------------------------------


def _cmd_mate_diagnose(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    report = matexpert.diagnose_assembly(assembly)
    return {
        "solved": report.solved,
        "issues": [
            {
                "kind": issue.kind,
                "mates": [{"id": m, "text": matexpert.mate_text(assembly, m)} for m in issue.mates],
                "components": [{"id": c, "name": _name_of(assembly, c)} for c in issue.components],
                "explanation": issue.explanation,
                "suggestions": [{"mate_id": s.mate_id, "text": s.text} for s in issue.suggestions],
            }
            for issue in report.issues
        ],
        "count": len(report.issues),
    }


# -- clearance and holes ---------------------------------------------------------------------------------


def _ids(assembly: Assembly, ids: list[str] | None) -> list[str] | None:
    if not ids:
        return None
    for cid in ids:
        _component(assembly, nested.top_id(cid))
    return list(ids)


def _cmd_clearance_check(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    components = _ids(assembly, params.get("components"))
    against = _ids(assembly, params.get("against"))
    if components is not None and len(components) < 2 and not against:
        raise CommandError("間隙驗證至少要選兩個零組件（或再用 against 指定要比對的零組件）")
    pairs = clearance.check_clearance(assembly, components, float(params["minimum"]), against, tolerance=float(params["tolerance"]))
    rows = [
        {
            "first": p.first, "second": p.second, "names": [_name_of(assembly, p.first), _name_of(assembly, p.second)],
            "distance": round(p.distance, 6), "state": p.state, "state_text": _STATE_TEXT[p.state], "volume": round(p.volume, 6),
            "point_first": [round(c, 4) for c in p.point_first], "point_second": [round(c, 4) for c in p.point_second],
        }
        for p in pairs
    ]
    violations = [r for r in rows if r["state"] in ("interference", "too_close")]
    return {
        "minimum": float(params["minimum"]), "pairs": rows, "violations": len(violations),
        "smallest": rows[0]["distance"] if rows else None, "passed": not violations,
    }


def _cmd_hole_alignment_check(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    components = _ids(assembly, params.get("components"))
    found = clearance.find_hole_alignment(
        assembly, components, float(params["tolerance"]), float(params["angle_tolerance"]), include_aligned=bool(params["include_aligned"]),
    )
    rows = [
        {
            "first": {"component": p.first.component, "name": _name_of(assembly, p.first.component), "face": p.first.face, "radius": round(p.first.radius, 4)},
            "second": {"component": p.second.component, "name": _name_of(assembly, p.second.component), "face": p.second.face, "radius": round(p.second.radius, 4)},
            "state": p.state, "state_text": _STATE_TEXT[p.state], "offset": round(p.offset, 6), "angle": round(p.angle, 4),
            "radius_difference": round(p.radius_difference, 4),
            "point_first": [round(c, 4) for c in p.point_first], "point_second": [round(c, 4) for c in p.point_second],
        }
        for p in found
    ]
    return {"pairs": rows, "count": len(rows), "misaligned": sum(1 for r in rows if r["state"] != "aligned")}


# -- SpeedPak --------------------------------------------------------------------------------------------


def _sub_component(assembly: Assembly, component_id: str):  # type: ignore[no-untyped-def]
    record = _component(assembly, component_id)
    if not nested.is_subassembly(record.part_path):
        raise CommandError(f"零組件「{record.name}」不是子組合件，沒有 SpeedPak")
    return record


def _cmd_speedpak_info(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    record = _sub_component(assembly, params["component_id"])
    sub = nested.load_sub(record.part_path)
    info = speedpak.summary(sub) if sub is not None else {"built": False, "mode": "", "kept": 0, "total": 0}
    return {**info, "component_id": record.id, "using": record.config == SPEEDPAK}


def _cmd_speedpak_build(document: "Document", params: dict) -> dict:
    from shincad.assembly.fileio import load_assembly, save_assembly

    assembly = _assembly(document)
    record = _sub_component(assembly, params["component_id"])
    path = Path(record.part_path)
    if record.flexible:
        raise CommandError("彈性子組合件的零件各自移動，不能用 SpeedPak（請先取消彈性）")
    try:
        picks = {p["part"]: list(p["faces"]) for p in params.get("parts", [])}
        data = speedpak.build_data(str(path), library.load, params["mode"], picks)
    except speedpak.SpeedPakError as exc:
        raise CommandError(str(exc)) from None
    sub_document = load_assembly(path, lightweight=False)
    sub = get_assembly(sub_document)
    sub.speedpak = data
    set_assembly(sub_document, sub)
    filesnap.write_file(document, assembly, path, lambda target: save_assembly(sub_document, target))
    if params["use"]:
        record.config = SPEEDPAK
    _commit(document, assembly)
    _solved(document)
    kept = sum(len(v) for v in data["faces"].values())
    return {"component_id": record.id, "kept": kept, "total": data["total"], "using": record.config == SPEEDPAK}


def _cmd_speedpak_use(document: "Document", params: dict) -> dict:
    assembly = _assembly(document)
    record = _sub_component(assembly, params["component_id"])
    if params["enabled"]:
        sub = nested.load_sub(record.part_path)
        if sub is None or not speedpak.has_speedpak(sub):
            raise CommandError(f"子組合件「{record.name}」還沒有 SpeedPak（先用 speedpak_build 建立）")
        record.config = SPEEDPAK
        _commit(document, assembly)
        bad = speedpak.unkept_mates(Assembly.from_dict(document.assembly_data), record.id)
        if bad:
            raise CommandError(
                "有結合參考到 SpeedPak 沒有保留的面，所以不能改用 SpeedPak：" + "；".join(f"「{n}」" for n, _ in bad[:5])
                + "。請先重新建立 SpeedPak（保留這些面），或改選結合。"
            )
    else:
        record.config = ""
        _commit(document, assembly)
    _solved(document)
    return {"component_id": record.id, "using": record.config == SPEEDPAK}


def _spec(name: str, description: str, label: str, props: dict, required: list[str], handler: Any, **kw: Any) -> CommandSpec:
    return CommandSpec(
        name=name, description=description, label=label,
        schema={"type": "object", "properties": props, "required": required},
        handler=handler, assembly_only=True, **kw,
    )


_IDS = {"type": "array", "items": {"type": "string"}, "description": "零組件 id 清單"}


def register_wave_aq_commands(registry: CommandRegistry) -> None:
    specs = [
        _spec(
            "mate_diagnose",
            "結合診斷（MateXpert）：結合互相衝突時，列出衝突的那一組結合、說明為什麼衝突，並建議抑制哪一個；"
            "結合都成立但有重複（過度定義）時，列出重複的結合。回傳 issues（kind＝conflict／redundant、mates、components、explanation、suggestions）。"
            "依建議用 mate_suppress 抑制結合即可。只讀。",
            "結合診斷", {}, [], _cmd_mate_diagnose, view_only=True,
        ),
        _spec(
            "clearance_check",
            "間隙驗證：量測選定零組件之間的最小距離，並與要求的最小間隙 minimum (mm) 比較。components 省略＝全部；"
            "against＝改成與另一組零組件比對。state：interference（干涉）、contact（接觸）、too_close（小於 minimum）、ok。"
            "回傳 pairs（由最近的一對開始）、violations 與 passed。只讀。",
            "間隙驗證",
            {
                "minimum": {"type": "number", "minimum": 0, "description": "要求的最小間隙 (mm)"},
                "components": _IDS,
                "against": {**_IDS, "description": "要比對的另一組零組件 id（省略＝選定的零組件彼此比對）"},
                "tolerance": {"type": "number", "default": 0.001, "description": "共用體積小於這個值（mm³）算接觸不算干涉"},
            },
            ["minimum"], _cmd_clearance_check, view_only=True,
        ),
        _spec(
            "hole_alignment_check",
            "孔對正：找出不同零組件上軸線幾乎重合但沒有真正對正的圓孔（軸線偏移不超過 tolerance mm、夾角不超過 angle_tolerance 度、深度相接）。"
            "state：misaligned（偏移）、tilted（歪斜）、aligned（對正，include_aligned=true 才列出）。回傳每一對孔的偏移量、半徑差與位置。只讀。",
            "孔對正檢查",
            {
                "components": _IDS,
                "tolerance": {"type": "number", "default": 1.0, "description": "軸線偏移超過這個值 (mm) 就不算同一組孔"},
                "angle_tolerance": {"type": "number", "default": 3.0, "description": "軸線夾角上限（度）"},
                "include_aligned": {"type": "boolean", "default": False, "description": "也列出已經對正的孔"},
            },
            [], _cmd_hole_alignment_check, view_only=True,
        ),
        _spec(
            "speedpak_info", "查看子組合件零組件的 SpeedPak：是否已建立、保留了幾個面、目前是否使用。只讀。", "SpeedPak 資訊",
            {"component_id": {"type": "string", "description": "子組合件零組件的 id"}}, ["component_id"], _cmd_speedpak_info, view_only=True,
        ),
        _spec(
            "speedpak_build",
            "建立子組合件的 SpeedPak（簡化表示法）：只保留外表面（mode=outer，自動找出看得到的面）或指定的面（mode=faces，parts＝[{part: 子組合件內的零件 id, faces: [面編號]}]），"
            "其餘面不顯示。use=true 時這個零組件改用 SpeedPak：顯示只有保留的面（沒有體積），結合只能選保留的面。"
            "SpeedPak 存在子組合件檔裡，所以會改寫子組合件檔（可用組合件的復原還原）。零組件質量與干涉檢查仍用完整的零件。",
            "建立 SpeedPak",
            {
                "component_id": {"type": "string", "description": "子組合件零組件的 id"},
                "mode": {"type": "string", "enum": ["outer", "faces"], "default": "outer", "description": "outer＝自動保留外表面；faces＝只保留 parts 指定的面"},
                "parts": {"type": "array", "items": {"type": "object"}, "description": "mode=faces：[{part: 零件 id, faces: [面編號]}]"},
                "use": {"type": "boolean", "default": True, "description": "建立後這個零組件改用 SpeedPak"},
            },
            ["component_id"], _cmd_speedpak_build,
        ),
        _spec(
            "speedpak_use", "切換子組合件零組件使用 SpeedPak（enabled=true）或完整模型（false）。使用 SpeedPak 時，已有的結合必須都在保留的面上。",
            "切換 SpeedPak",
            {"component_id": {"type": "string", "description": "子組合件零組件的 id"}, "enabled": {"type": "boolean", "description": "true＝用 SpeedPak"}},
            ["component_id", "enabled"], _cmd_speedpak_use,
        ),
    ]
    for spec in specs:
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
