"""Commands of the special drawing views: 輔助視圖, 對齊剖面, 局部剖視, 斷裂視圖 and 裁剪視圖 (Wave W).

They share the helpers of ``shincad.drawing.commands`` and are registered by its ``register_commands``.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandError, CommandSpec
from shincad.drawing import commands as C
from shincad.drawing.breaks import BREAK_STYLES, DEFAULT_GAP, validate_break
from shincad.drawing.model import aux_directions, next_letter, section_arrow, view_scale
from shincad.drawing.views import compute_view

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["specs"]

_PROFILE_KINDS = ("circle", "spline", "polygon")
_VEC2 = C._VEC2
_PROFILE_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(_PROFILE_KINDS), "description": "circle 圓、spline 通過各點的封閉雲形線、polygon 封閉多邊形"},
        "center": {**_VEC2, "description": "kind=circle 的圓心（視圖模型座標 mm）"},
        "radius": {"type": "number", "exclusiveMinimum": 0, "description": "kind=circle 的半徑 mm"},
        "pts": {"type": "array", "items": _VEC2, "minItems": 3, "description": "kind=spline／polygon 的點（視圖模型座標 mm，至少三點，自動封閉）"},
    },
    "required": ["kind"],
    "additionalProperties": False,
}


def _profile(value: Any) -> dict[str, Any]:
    """A normalised closed profile record (circle / spline / polygon) from the command parameters."""
    if not isinstance(value, dict) or value.get("kind") not in _PROFILE_KINDS:
        raise CommandError(f"範圍 profile 的 kind 必須是 {'、'.join(_PROFILE_KINDS)}")
    if value["kind"] == "circle":
        if value.get("center") is None or value.get("radius") is None or float(value["radius"]) <= 0:
            raise CommandError("圓形範圍需要 center 與大於 0 的 radius")
        return {"kind": "circle", "center": C._point(value["center"], "center"), "radius": float(value["radius"])}
    pts = [C._point(p, "pts 的每個點") for p in value.get("pts") or []]
    if len(pts) < 3:
        raise CommandError("封閉範圍至少要有三個點")
    return {"kind": value["kind"], "pts": pts}


def _kinds(view: dict[str, Any], allowed: tuple[str, ...], what: str) -> None:
    if view["kind"] not in allowed:
        raise CommandError(f"{what}只能用在{'、'.join({'model': '模型視角', 'projected': '投影視圖', 'section': '剖面視圖', 'auxiliary': '輔助視圖'}[k] for k in allowed)}")


def _check_view(drawing: dict[str, Any], view: dict[str, Any], revert) -> None:  # type: ignore[no-untyped-def]
    """Compute the view; on a failure call ``revert`` and raise the (zh-TW) problem."""
    geometry = compute_view(drawing, view, C._source(drawing))
    if geometry.error:
        revert()
        raise CommandError(geometry.error)


def _next_id(entries: list[dict[str, Any]], prefix: str) -> str:
    used = {e.get("id") for e in entries}
    n = 1
    while f"{prefix}{n}" in used:
        n += 1
    return f"{prefix}{n}"


# ---------------------------------------------------------------------------
# auxiliary and aligned section


def _cmd_view_auxiliary_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    parent = C._lookup(drawing, "views", params["parent_id"])
    if parent["kind"] in ("detail", "harness", "flat"):
        raise CommandError("細部放大圖、攤平佈線與平板型式不能當輔助視圖的來源")
    source = C._source(drawing)
    p1, p2 = C._point(params["p1"], "p1"), C._point(params["p2"], "p2")
    if math.dist(p1, p2) < 1e-6:
        raise CommandError("參考邊的兩個端點不可相同")
    aux: dict[str, Any] = {"p1": p1, "p2": p2, "flip": bool(params.get("flip", False)), "horizontal": bool(params.get("horizontal", False))}
    if params.get("position") is not None:
        # the new view goes on the side of the edge the position is on
        pos = C._point(params["position"], "position")
        d = (p2[0] - p1[0], p2[1] - p1[1])
        n = (-d[1], d[0])
        px, py = parent["position"]
        aux["flip"] = (pos[0] - px) * n[0] + (pos[1] - py) * n[1] < 0
    sheet = C._lookup(drawing, "sheets", parent["sheet"])
    letter = next_letter(drawing)
    fields: dict[str, Any] = {}
    if parent.get("scale"):
        fields["scale"] = parent["scale"]
    view = C._new_view(
        document, drawing, sheet, "auxiliary", parent=parent["id"], aux=aux, label=letter,
        name=params.get("name") or f"輔助視圖 {letter}", **fields,
    )
    view["display"] = parent.get("display", "hidden_removed")
    view["tangent"] = parent.get("tangent", False)
    if params.get("scale") is not None:
        view["scale"] = C._scale_value(params["scale"])
    _check_view(drawing, view, lambda: C._remove_views(drawing, view["id"]))
    p = aux_directions(aux)[1]
    pw, ph = C._extent_paper(drawing, parent, source)
    aw, ah = C._extent_paper(drawing, view, source)
    reach = abs(p[0]) * (pw / 2 + aw / 2) + abs(p[1]) * (ph / 2 + ah / 2) + C.GAP
    px, py = parent["position"]
    view["position"] = C._point(params["position"], "position") if params.get("position") is not None else [px + p[0] * reach, py + p[1] * reach]
    C._enforce_alignment(drawing, view)
    return {"view_id": view["id"], "label": letter}


def _cmd_view_aligned_section_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    parent = C._lookup(drawing, "views", params["parent_id"])
    if parent["kind"] in ("detail", "section", "harness", "flat"):
        raise CommandError("只能在模型視角、投影視圖或輔助視圖上做對齊剖面")
    source = C._source(drawing)
    flip = bool(params.get("flip", False))
    if params.get("path") is not None:
        raw = list(params["path"])
    elif all(params.get(k) is not None for k in ("p1", "center", "p2")):
        raw = [params["p1"], params["center"], params["p2"]]
    else:
        raise CommandError("請給 p1、center、p2 三個點，或給至少三個點的 path")
    section = C._section_from({"path": raw}, flip, aligned=True)
    sheet = C._lookup(drawing, "sheets", parent["sheet"])
    letter = next_letter(drawing)
    fields: dict[str, Any] = {}
    hatch = C._hatch_from(params)
    if hatch:
        fields["hatch"] = hatch
    view = C._new_view(
        document, drawing, sheet, "section", parent=parent["id"], section=section, label=letter,
        name=params.get("name") or f"對齊剖面 {letter}-{letter}", display="hidden_removed", **fields,
    )
    _check_view(drawing, view, lambda: C._remove_views(drawing, view["id"]))
    pw, ph = C._extent_paper(drawing, parent, source)
    sw, sh = C._extent_paper(drawing, view, source)
    a = section_arrow(section)
    reach = abs(a[0]) * (pw / 2 + sw / 2) + abs(a[1]) * (ph / 2 + sh / 2) + C.GAP
    px, py = parent["position"]
    view["position"] = C._point(params["position"], "position") if params.get("position") is not None else [px + a[0] * reach, py + a[1] * reach]
    C._enforce_alignment(drawing, view)
    return {"view_id": view["id"], "label": letter}


# ---------------------------------------------------------------------------
# broken-out section


def _cmd_view_broken_out_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    _kinds(view, ("model", "projected", "auxiliary"), "局部剖視")
    C._source(drawing)
    depth = float(params["depth"])
    if depth <= 0:
        raise CommandError("局部剖視的深度必須大於 0")
    entries = view.setdefault("broken_out", [])
    entry = {"id": _next_id(entries, "bo"), "profile": _profile(params["profile"]), "depth": depth}
    entries.append(entry)
    hatch_before = view.get("hatch")
    hatch = C._hatch_from(params)
    if hatch:
        view["hatch"] = {**(hatch_before or {}), **hatch}

    def revert() -> None:
        entries.remove(entry)
        if not entries:
            view.pop("broken_out", None)
        if hatch_before is None:
            view.pop("hatch", None)
        else:
            view["hatch"] = hatch_before

    _check_view(drawing, view, revert)
    return {"view_id": view["id"], "broken_out_id": entry["id"]}


def _cmd_view_broken_out_edit(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    entry = next((e for e in view.get("broken_out", []) if e["id"] == params["broken_out_id"]), None)
    if entry is None:
        raise CommandError(f"視圖沒有局部剖視 {params['broken_out_id']!r}")
    before = dict(entry)
    if params.get("depth") is not None:
        if float(params["depth"]) <= 0:
            raise CommandError("局部剖視的深度必須大於 0")
        entry["depth"] = float(params["depth"])
    if params.get("profile") is not None:
        entry["profile"] = _profile(params["profile"])

    def revert() -> None:
        entry.clear()
        entry.update(before)

    _check_view(drawing, view, revert)
    return {"view_id": view["id"], "broken_out_id": entry["id"]}


def _cmd_view_broken_out_delete(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    entries = view.get("broken_out", [])
    entry = next((e for e in entries if e["id"] == params["broken_out_id"]), None)
    if entry is None:
        raise CommandError(f"視圖沒有局部剖視 {params['broken_out_id']!r}")
    entries.remove(entry)
    if not entries:
        view.pop("broken_out", None)
    return {}


# ---------------------------------------------------------------------------
# broken view and crop view


def _cmd_view_break_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    _kinds(view, ("model", "projected", "section", "auxiliary"), "斷裂視圖")
    entries = view.setdefault("breaks", [])
    entry = {
        "id": _next_id(entries, "brk"), "axis": params["axis"], "from": float(params["start"]), "to": float(params["end"]),
        "gap": float(params.get("gap", DEFAULT_GAP)), "style": params.get("style", "zigzag"),
    }
    problem = validate_break(view, entry)
    if entry["gap"] < 0:
        problem = problem or "斷裂間隙不可為負"
    if problem:
        if not entries:
            view.pop("breaks", None)
        raise CommandError(problem)
    entries.append(entry)
    return {"view_id": view["id"], "break_id": entry["id"]}


def _cmd_view_break_edit(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    entry = next((e for e in view.get("breaks", []) if e["id"] == params["break_id"]), None)
    if entry is None:
        raise CommandError(f"視圖沒有斷裂 {params['break_id']!r}")
    probe = dict(entry)
    for key, field in (("start", "from"), ("end", "to"), ("gap", "gap")):
        if params.get(key) is not None:
            probe[field] = float(params[key])
    for key in ("axis", "style"):
        if params.get(key) is not None:
            probe[key] = params[key]
    problem = validate_break(view, probe, ignore_id=entry["id"])
    if problem:
        raise CommandError(problem)
    entry.update(probe)
    return {"view_id": view["id"], "break_id": entry["id"]}


def _cmd_view_break_delete(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    entries = view.get("breaks", [])
    entry = next((e for e in entries if e["id"] == params["break_id"]), None)
    if entry is None:
        raise CommandError(f"視圖沒有斷裂 {params['break_id']!r}")
    entries.remove(entry)
    if not entries:
        view.pop("breaks", None)
    return {}


def _cmd_view_crop_set(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    _kinds(view, ("model", "projected", "section", "auxiliary"), "裁剪視圖")
    before = view.get("crop")
    view["crop"] = {"profile": _profile(params["profile"])}

    def revert() -> None:
        if before is None:
            view.pop("crop", None)
        else:
            view["crop"] = before

    _check_view(drawing, view, revert)
    return {"view_id": view["id"]}


def _cmd_view_crop_clear(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    if not view.pop("crop", None):
        raise CommandError("這個視圖沒有裁剪")
    return {"view_id": view["id"]}


# ---------------------------------------------------------------------------
# specs


def specs() -> list[CommandSpec]:
    def spec(name: str, description: str, label: str, schema: dict, handler: Any, **flags: bool) -> CommandSpec:
        return CommandSpec(name=name, description=description, label=label, schema=schema, handler=handler, drawing_only=True, **flags)

    schema = C._schema
    view_id = C._VIEW_ID
    return [
        spec(
            "view_auxiliary_add",
            "輔助視圖：垂直於父視圖上一條參考邊（p1→p2，父視圖模型座標 mm）的視圖——沿著與該邊垂直、且在父視圖平面內的方向看過去，"
            "參考邊在新視圖中保持與父視圖相同的傾斜（箭頭方向＝視圖的垂直軸），horizontal=true（旋轉到水平）則把視圖轉到參考邊呈水平，常用來看斜面的真實形狀。"
            "新視圖放在參考邊的一側（position 所在的一側，或 flip 反向），永遠與父視圖對齊；"
            "在父視圖上標出箭頭與字母。回傳 data.view_id 與 label。",
            "輔助視圖",
            schema(
                "parent_id", "p1", "p2", parent_id=view_id, p1={**_VEC2, "description": "參考邊的起點（父視圖模型座標 mm）"},
                p2={**_VEC2, "description": "參考邊的終點"}, flip={"type": "boolean", "description": "放在參考邊的另一側（省略 position 時用）"},
                horizontal={"type": "boolean", "description": "旋轉到水平：true＝把視圖轉到參考邊呈水平；false（預設）＝跟著參考邊傾斜，箭頭方向就是圖形的垂直軸"},
                position=C._POSITION, scale=C._SCALE, name={"type": "string"},
            ),
            _cmd_view_auxiliary_add,
        ),
        spec(
            "view_aligned_section_add",
            "對齊剖面：剖面線是一串至少三個點的折線（座標為父視圖模型座標 mm）——第一段是主切面，之後每一段都是斜切面，"
            "折線上的每個內部頂點都是旋轉中心。最簡單的兩段用 p1→center→p2；三段以上用 path（點的清單，至少三個）。"
            "每個斜切面連同它後方的材料依序繞著各自頂點（通過該點、垂直於父視圖的軸）旋轉，轉到與第一段切面成同一平面再投影，"
            "常用於法蘭、輪輻上的孔。箭頭指向保留的一側（flip 反向），可調 hatch_angle／hatch_spacing。回傳 data.view_id 與 label。",
            "對齊剖面",
            schema(
                "parent_id", parent_id=view_id, p1={**_VEC2, "description": "第一段剖面線的起點（兩段時使用）"},
                center={**_VEC2, "description": "旋轉中心（兩段剖面線的交點，兩段時使用）"}, p2={**_VEC2, "description": "最後一段（斜切面）的終點（兩段時使用）"},
                path={"type": "array", "minItems": 3, "items": _VEC2, "description": "剖面線的所有點（至少三個，相鄰兩點不可重合）；有給時取代 p1／center／p2"},
                flip={"type": "boolean", "description": "反向（保留另一側）"}, position=C._POSITION, name={"type": "string"},
                hatch_angle={"type": "number", "description": "剖面線角度（度，預設 45）"},
                hatch_spacing={"type": "number", "minimum": 0.5, "description": "剖面線間距（圖紙 mm，預設 3）"},
            ),
            _cmd_view_aligned_section_add,
        ),
        spec(
            "view_broken_out_add",
            "局部剖視：在視圖上畫一個封閉範圍（profile：圓、通過各點的封閉雲形線或多邊形，視圖模型座標 mm），把範圍內的材料從最前面往內切除 depth mm，"
            "露出內部並在切底面畫剖面線；範圍外維持原樣。一個視圖可有多個局部剖視。回傳 data.broken_out_id。",
            "局部剖視",
            schema(
                "view_id", "profile", "depth", view_id=view_id, profile=_PROFILE_SCHEMA,
                depth={"type": "number", "exclusiveMinimum": 0, "description": "從視圖看過去最前面的表面往內的切除深度 mm"},
                hatch_angle={"type": "number", "description": "剖面線角度（度）"}, hatch_spacing={"type": "number", "minimum": 0.5, "description": "剖面線間距（圖紙 mm）"},
            ),
            _cmd_view_broken_out_add,
        ),
        spec(
            "view_broken_out_edit", "修改局部剖視的深度或範圍。", "編輯局部剖視",
            schema("view_id", "broken_out_id", view_id=view_id, broken_out_id={"type": "string"}, depth={"type": "number", "exclusiveMinimum": 0}, profile=_PROFILE_SCHEMA),
            _cmd_view_broken_out_edit,
        ),
        spec(
            "view_broken_out_delete", "刪除視圖上的一個局部剖視。", "刪除局部剖視",
            schema("view_id", "broken_out_id", view_id=view_id, broken_out_id={"type": "string"}), _cmd_view_broken_out_delete,
        ),
        spec(
            "view_break_add",
            "斷裂視圖：把視圖上一段長條範圍拿掉，兩半以小間隙靠攏並畫斷裂線（zigzag 鋸齒、straight 直線、curve 曲線）。"
            "axis=x 拿掉 start～end 的 x 範圍（斷裂線是垂直的），axis=y 拿掉 y 範圍（座標為視圖模型座標 mm）。"
            "尺寸點仍存真實的模型座標，所以跨過斷裂的尺寸顯示真實長度。gap 是兩條斷裂線的圖紙間距 mm（預設 6）。回傳 data.break_id。",
            "斷裂視圖",
            schema(
                "view_id", "axis", "start", "end", view_id=view_id, axis={"type": "string", "enum": ["x", "y"]},
                start={"type": "number", "description": "拿掉範圍的起點（視圖模型座標 mm）"}, end={"type": "number", "description": "拿掉範圍的終點"},
                gap={"type": "number", "minimum": 0, "description": "斷裂線的圖紙間距 mm（預設 6）"},
                style={"type": "string", "enum": list(BREAK_STYLES), "description": "斷裂線樣式（預設 zigzag）"},
            ),
            _cmd_view_break_add,
        ),
        spec(
            "view_break_edit", "修改斷裂的範圍、間隙或樣式。", "編輯斷裂",
            schema(
                "view_id", "break_id", view_id=view_id, break_id={"type": "string"}, axis={"type": "string", "enum": ["x", "y"]},
                start={"type": "number"}, end={"type": "number"}, gap={"type": "number", "minimum": 0}, style={"type": "string", "enum": list(BREAK_STYLES)},
            ),
            _cmd_view_break_edit,
        ),
        spec("view_break_delete", "刪除視圖上的一個斷裂（還原整個視圖）。", "刪除斷裂", schema("view_id", "break_id", view_id=view_id, break_id={"type": "string"}), _cmd_view_break_delete),
        spec(
            "view_crop_set",
            "裁剪視圖：只顯示視圖中封閉範圍（profile：圓、封閉雲形線或多邊形，視圖模型座標 mm）內的線條，範圍的輪廓以細線畫出；已有裁剪會被取代。",
            "裁剪視圖", schema("view_id", "profile", view_id=view_id, profile=_PROFILE_SCHEMA), _cmd_view_crop_set,
        ),
        spec("view_crop_clear", "取消視圖的裁剪。", "取消裁剪", schema("view_id", view_id=view_id), _cmd_view_crop_clear),
    ]
