"""熔接符號 (weld symbols, ISO 2553) as annotation records of kind ``weld``.

Drawn with plain primitives like the other symbols: an arrow line from the joint (``target``) to the reference line (a
continuous line with a dashed identification line above it), the basic weld symbols, the all-around circle and the
field-weld flag at the junction, size and length figures and the tail text. Convention used here: the symbol of the
*arrow side* sits under the continuous line, the symbol of the *other side* above the dashed line, so a two-sided weld has
a symbol on each outer side. ``pos`` (reference line start, view coordinates) and ``target`` follow the view; the symbols
themselves have a fixed paper size.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandError, CommandSpec
from shincad.drawing import commands as C
from shincad.drawing import prims as P
from shincad.drawing.prims import Prim, Vec2, text_width

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["WELD_LABELS", "WELD_SYMBOLS", "specs", "weld_prims", "weld_summary"]

WELD_LABELS = {
    "fillet": "填角焊", "square": "I 型對接", "v": "V 型對接", "bevel": "單斜對接", "u": "U 型對接", "plug": "塞焊／槽焊",
}
WELD_SYMBOLS = tuple(WELD_LABELS)
DIM = "DIMENSIONS"
GAP = 1.6  # between the continuous reference line and the dashed identification line
SYMBOL_H = 4.0
TEXT_H = 2.8


def _glyph(kind: str, cx: float, base: float, s: float, owner: str) -> list[Prim]:
    """One weld symbol centred on x = ``cx`` that touches the line at y = ``base`` and grows towards ``s`` (+1 up, -1 down)."""
    h = SYMBOL_H * s
    if kind == "fillet":
        return [P.poly(DIM, [(cx - 2.0, base), (cx - 2.0, base + h), (cx + 2.0, base)], closed=True, owner=owner)]
    if kind == "square":
        return [P.line(DIM, (cx - 0.7, base), (cx - 0.7, base + h), owner=owner), P.line(DIM, (cx + 0.7, base), (cx + 0.7, base + h), owner=owner)]
    if kind == "v":
        return [P.poly(DIM, [(cx - 2.5, base + h), (cx, base), (cx + 2.5, base + h)], owner=owner)]
    if kind == "bevel":
        return [P.poly(DIM, [(cx - 1.5, base + h), (cx - 1.5, base), (cx + 2.0, base + h)], owner=owner)]
    if kind == "u":
        pts: list[Vec2] = [(cx - 2.0, base + h), (cx - 2.0, base + 2.0 * s)]
        for i in range(1, 12):
            a = math.pi + math.pi * i / 12
            pts.append((cx + 2.0 * math.cos(a), base + s * (2.0 + 2.0 * math.sin(a))))
        pts += [(cx + 2.0, base + 2.0 * s), (cx + 2.0, base + h)]
        return [P.poly(DIM, pts, owner=owner)]
    if kind == "plug":
        return [P.poly(DIM, [(cx - 2.5, base), (cx + 2.5, base), (cx + 2.5, base + 3.0 * s), (cx - 2.5, base + 3.0 * s)], closed=True, owner=owner)]
    return []


def weld_prims(anno: dict[str, Any], to_paper: Callable[[Vec2], Vec2], scale: float = 1.0) -> list[Prim]:
    owner = f"anno:{anno['id']}"
    x0, y0 = to_paper(tuple(anno["pos"]))  # type: ignore[arg-type]
    arrow_side = anno.get("arrow_side", "") if anno.get("arrow_side", "") in WELD_SYMBOLS else ""
    other_side = anno.get("other_side", "") if anno.get("other_side", "") in WELD_SYMBOLS else ""
    sizes = (str(anno.get("arrow_size", "")).strip(), str(anno.get("other_size", "")).strip())
    lengths = (str(anno.get("arrow_length", "")).strip(), str(anno.get("other_length", "")).strip())
    tail = str(anno.get("tail", "")).strip()
    size_w = max((text_width(t, TEXT_H) for t in sizes), default=0.0)
    length_w = max((text_width(t, TEXT_H) for t in lengths), default=0.0)
    left = 7.0 if (anno.get("all_around") or anno.get("field")) else 4.0
    cx = x0 + left + (size_w + 1.5 if size_w else 0.0) + 3.0
    right = cx + 3.5 + (length_w + 1.5 if length_w else 0.0)
    tail_w = text_width(tail, TEXT_H) + 4.5 if tail else 0.0
    end = max(right, x0 + 22.0) + 2.0 + tail_w
    out: list[Prim] = [
        P.line(DIM, (x0, y0), (end, y0), owner=owner),
        P.line(DIM, (x0, y0 + GAP), (end, y0 + GAP), style="dashed", width=0.18, owner=owner),
    ]
    target = anno.get("target")
    if target:
        tx, ty = to_paper(tuple(target))  # type: ignore[arg-type]
        d = (x0 - tx, y0 - ty)
        n = math.hypot(*d)
        if n > 1e-6:
            u = (d[0] / n, d[1] / n)
            out.append(P.line(DIM, (tx, ty), (x0, y0), owner=owner))
            out.append(P.arrow_head((tx, ty), (-u[0], -u[1]), 3.0, 0.8, owner=owner))
    if anno.get("all_around"):
        out.append(P.circle(DIM, (x0, y0 + GAP / 2), 1.9, owner=owner))
    if anno.get("field"):
        out.append(P.line(DIM, (x0, y0 + GAP), (x0, y0 + GAP + 6.0), owner=owner))
        out.append(P.solid(DIM, [(x0, y0 + GAP + 6.0), (x0 + 3.6, y0 + GAP + 4.7), (x0, y0 + GAP + 3.4)], owner=owner))
    sides = ((arrow_side, y0, -1.0, 0), (other_side, y0 + GAP, 1.0, 1))
    for kind, base, s, idx in sides:
        if not kind:
            continue
        out += _glyph(kind, cx, base, s, owner)
        mid = base + s * SYMBOL_H / 2
        if sizes[idx]:
            out.append(P.text("TEXT", (cx - 3.2, mid), sizes[idx], height=TEXT_H, anchor="mr", owner=owner))
        if lengths[idx]:
            out.append(P.text("TEXT", (cx + 3.2, mid), lengths[idx], height=TEXT_H, anchor="ml", owner=owner))
    if tail:
        fx = end - tail_w + 1.0
        out.append(P.line(DIM, (fx + 2.2, y0 + 3.2), (fx, y0 + GAP / 2), owner=owner))
        out.append(P.line(DIM, (fx, y0 + GAP / 2), (fx + 2.2, y0 - 3.2 + GAP), owner=owner))
        out.append(P.text("TEXT", (fx + 3.2, y0 + GAP / 2), tail, height=TEXT_H, anchor="ml", owner=owner))
    return out


def weld_summary(anno: dict[str, Any]) -> str:
    names = [WELD_LABELS[k] for k in (anno.get("arrow_side"), anno.get("other_side")) if k in WELD_LABELS]
    both = "（雙面）" if len(names) == 2 else ""
    extras = ("全周" if anno.get("all_around") else "") + ("現場" if anno.get("field") else "")
    return "熔接符號 " + ("／".join(names) if names else "（無符號）") + both + (f" {extras}" if extras else "")


# -- commands ----------------------------------------------------------------------------------------------------------------------


def _check_side(value: Any, what: str) -> str:
    value = "" if value is None else str(value)
    if value and value not in WELD_SYMBOLS:
        raise CommandError(f"{what}必須是 {'、'.join(WELD_SYMBOLS)}（空字串＝這一側沒有焊道）")
    return value


_TEXT_KEYS = ("arrow_size", "other_size", "arrow_length", "other_length", "tail")


def _cmd_weld_add(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    view = C._lookup(drawing, "views", params["view_id"])
    arrow_side = _check_side(params.get("arrow_side"), "arrow_side")
    other_side = _check_side(params.get("other_side"), "other_side")
    if not (arrow_side or other_side):
        arrow_side = "fillet"
    if params.get("both_sides"):  # 兩側都焊: the same symbol on both sides
        other_side = other_side or arrow_side
        arrow_side = arrow_side or other_side
    fields: dict[str, Any] = {
        "pos": C._point(params["position"], "position"), "arrow_side": arrow_side, "other_side": other_side,
        "all_around": bool(params.get("all_around", False)), "field": bool(params.get("field", False)),
        **{key: str(params.get(key, "")) for key in _TEXT_KEYS},
    }
    if params.get("target") is not None:
        fields["target"] = C._point(params["target"], "target")
    record = {"id": document.new_id("anno"), "view": view["id"], "kind": "weld", **fields}
    drawing.setdefault("annotations", []).append(record)
    return {"annotation_id": record["id"]}


def _cmd_weld_edit(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    record = C._lookup(drawing, "annotations", params["annotation_id"])
    if record.get("kind") != "weld":
        raise CommandError("這個符號標註不是熔接符號")
    if params.get("position") is not None:
        record["pos"] = C._point(params["position"], "position")
    if params.get("target") is not None:
        record["target"] = C._point(params["target"], "target")
    if params.get("clear_target"):
        record.pop("target", None)
    for key in ("arrow_side", "other_side"):
        if params.get(key) is not None:
            record[key] = _check_side(params[key], key)
    if params.get("both_sides"):
        side = record.get("arrow_side") or record.get("other_side")
        if side:
            record["arrow_side"] = record["other_side"] = side
    for key in ("all_around", "field"):
        if params.get(key) is not None:
            record[key] = bool(params[key])
    for key in _TEXT_KEYS:
        if params.get(key) is not None:
            record[key] = str(params[key])
    if not (record.get("arrow_side") or record.get("other_side")):
        raise CommandError("熔接符號至少要有一側的焊接類型")
    return {"annotation_id": record["id"]}


def specs() -> list[CommandSpec]:
    pos = {**C._VEC2, "description": "視圖模型座標 [x, y]（mm，符號隨視圖移動）"}
    side = {"type": "string", "enum": ["", *WELD_SYMBOLS], "description": "焊接類型：" + "、".join(f"{k} {v}" for k, v in WELD_LABELS.items()) + "；空字串＝這一側沒有"}
    fields = dict(
        arrow_side=side, other_side=side, both_sides={"type": "boolean", "description": "兩側都焊：另一側用同一個符號"},
        all_around={"type": "boolean", "description": "全周焊接（接頭處加圓圈）"}, field={"type": "boolean", "description": "現場焊接（接頭處加旗標）"},
        arrow_size={"type": "string", "description": "箭頭側的尺寸，例如 a5、z6（寫在符號左邊）"}, other_size={"type": "string", "description": "另一側的尺寸"},
        arrow_length={"type": "string", "description": "箭頭側的焊道長度，例如 50（寫在符號右邊）"}, other_length={"type": "string", "description": "另一側的焊道長度"},
        tail={"type": "string", "description": "尾端的製程或規範文字，例如 111"},
    )

    def spec(name: str, description: str, label: str, schema: dict, handler) -> CommandSpec:  # type: ignore[no-untyped-def]
        return CommandSpec(name=name, description=description, label=label, schema=schema, handler=handler, drawing_only=True)

    return [
        spec(
            "weld_symbol_add",
            "標註熔接符號（ISO 2553）：position＝基準線（連續線，上方有虛線辨識線）的起點，target＝箭頭指向的接頭位置（都用視圖模型座標 mm）。"
            "arrow_side 是箭頭側焊道（符號畫在連續線下方），other_side 是另一側（畫在虛線上方），both_sides＝true 表示兩側都焊；"
            "all_around 全周焊、field 現場焊；arrow_size／arrow_length 等是符號旁的尺寸與長度文字，tail 是尾端說明。arrow_side 與 other_side 都省略時預設箭頭側填角焊。回傳 data.annotation_id。",
            "熔接符號",
            C._schema("view_id", "position", view_id=C._VIEW_ID, position=pos, target={**C._VEC2, "description": "箭頭指向的點（視圖模型座標 mm）"}, **fields),
            _cmd_weld_add,
        ),
        spec(
            "weld_symbol_edit", "修改熔接符號（欄位同 weld_symbol_add；clear_target 取消箭頭）。", "編輯熔接符號",
            C._schema("annotation_id", annotation_id={"type": "string", "description": "符號標註 id"}, position=pos, target=pos, clear_target={"type": "boolean"}, **fields),
            _cmd_weld_edit,
        ),
    ]
