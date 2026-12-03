"""圖頁格式 (sheet format): the title block and everything else printed on the empty sheet, editable like SolidWorks 編輯圖頁格式.

A sheet without ``sheet["format"]`` keeps the original fixed title block. A format is a plain dict::

    {"name": "CNS A3", "size": "A3", "lines": [{"id", "a", "b", "width"}], "texts": [{"id", "pos", "text", "height",
     "anchor", "rotation"}], "images": [{"id", "name", "data" (base64), "pos", "width", "height"}], "projection": [x, y] | None}

Positions are millimetres *relative to the lower-right corner of the sheet border* (x to the left is negative), so one
format fits every paper size. Text may hold linked properties ``$PRP:"材質"`` that show the drawing's value (see
:data:`PROPERTY_NAMES`); ``.shdrt`` files are the JSON of one format.
"""

from __future__ import annotations

import base64
import json
import re
import struct
from pathlib import Path
from typing import TYPE_CHECKING, Any

from shincad.core.commands import CommandError, CommandSpec
from shincad.drawing import commands as C
from shincad.drawing import prims as P
from shincad.drawing.layers import next_item_id
from shincad.drawing.model import SHEET_SIZES, TITLE_LABELS, format_scale, sheet_dimensions
from shincad.drawing.prims import Prim

if TYPE_CHECKING:
    from shincad.core.document import Document
    from shincad.drawing.source import ModelSource

__all__ = [
    "FORMAT_EXTENSION", "PROPERTY_NAMES", "border_corner", "builtin_format", "builtin_format_names", "format_prims", "load_format_file",
    "property_value", "resolve_text", "save_format_file", "specs", "to_relative", "to_sheet",
]

FORMAT_EXTENSION = ".shdrt"
FORMAT_NAME = "shincad-sheet-format"
FORMAT_VERSION = 1
MARGIN_LEFT, MARGIN_OTHER = 20.0, 10.0  # the sheet border (kept equal to ``render.border_rect``)
MAX_IMAGE_BYTES = 3_000_000
_TOKEN = re.compile(r'\$PRP:"([^"]*)"')
#: The linked properties a ``$PRP:"…"`` can name (aliases in :data:`_ALIASES`); anything else looks up 自訂屬性.
PROPERTY_NAMES = ("公司", "名稱", "圖號", "材質", "比例", "日期", "繪圖者", "圖頁名稱", "圖頁編號", "圖頁數", "檔案名稱", "投影法")
_ALIASES = {
    "company": "公司", "title": "名稱", "name": "名稱", "圖名": "名稱", "說明": "名稱", "description": "名稱",
    "number": "圖號", "零件編號": "圖號", "編號": "圖號", "part number": "圖號", "partnumber": "圖號", "drawing no.": "圖號", "drawing no": "圖號",
    "material": "材質", "scale": "比例", "date": "日期", "author": "繪圖者", "drawn by": "繪圖者", "繪圖": "繪圖者",
    "sheet name": "圖頁名稱", "sheet": "圖頁編號", "sheet no": "圖頁編號", "sheets": "圖頁數", "file name": "檔案名稱", "filename": "檔案名稱",
    "projection": "投影法",
}
_TITLE_KEY = {"公司": "company", "名稱": "name", "圖號": "number", "材質": "material", "日期": "date", "繪圖者": "author"}
_STANDARDS = {
    "CNS": {"company": "公司", "number": "圖號", "name": "名稱", "material": "材質", "scale": "比例", "sheet": "圖頁", "author": "繪圖者", "date": "日期"},
    "ISO": {
        "company": "Company", "number": "Drawing No.", "name": "Title", "material": "Material", "scale": "Scale", "sheet": "Sheet",
        "author": "Drawn by", "date": "Date",
    },
}
_VALUE_PROPERTY = {
    "company": "公司", "number": "圖號", "name": "名稱", "material": "材質", "scale": "比例", "sheet": "圖頁編號", "author": "繪圖者", "date": "日期",
}
_TEXT_HEIGHT = {"A0": 5.0, "A1": 5.0, "A2": 4.0, "A3": 4.0, "A4": 3.5}
_ANCHORS = ("bl", "bc", "br", "ml", "mc", "mr", "tl", "tc", "tr")


# -- geometry of the corner-relative coordinates ---------------------------------------------------------------------------------------


def border_corner(sheet: dict[str, Any]) -> tuple[float, float]:
    """The lower-right corner of the border of ``sheet`` in sheet coordinates (the origin of format coordinates)."""
    w, _h = sheet_dimensions(sheet)
    return (w - MARGIN_OTHER, MARGIN_OTHER)


def to_sheet(sheet: dict[str, Any], rel: Any) -> tuple[float, float]:
    cx, cy = border_corner(sheet)
    return (cx + float(rel[0]), cy + float(rel[1]))


def to_relative(sheet: dict[str, Any], point: Any) -> list[float]:
    cx, cy = border_corner(sheet)
    return [round(float(point[0]) - cx, 4), round(float(point[1]) - cy, 4)]


# -- built-in formats ----------------------------------------------------------------------------------------------------------------------


def builtin_format_names() -> list[str]:
    """``CNS`` / ``ISO`` (the sheet's own paper size) and ``CNS A4`` … ``ISO A0`` (these also set the paper size)."""
    names = list(_STANDARDS)
    return names + [f"{std} {size}" for std in _STANDARDS for size in sorted(SHEET_SIZES, reverse=True)]


def _split_builtin(name: str) -> tuple[str, str] | None:
    parts = str(name).strip().split()
    if not parts or parts[0].upper() not in _STANDARDS:
        return None
    size = parts[1].upper() if len(parts) > 1 else ""
    if len(parts) > 2 or (size and size not in SHEET_SIZES):
        return None
    return parts[0].upper(), size


def builtin_format(name: str, size: str = "A3") -> dict[str, Any]:
    """The built-in format ``name`` (``CNS``, ``ISO``, ``CNS A3`` ...): the 180 x 36 mm title block at the lower right."""
    split = _split_builtin(name)
    if split is None:
        raise CommandError(f"未知的內建圖頁格式 {name!r}（可用：{'、'.join(builtin_format_names())}）")
    standard, own_size = split
    paper = own_size or size
    labels = _STANDARDS[standard]
    big = _TEXT_HEIGHT.get(paper, 4.0)
    row, left, mid_right, c1 = 12.0, -180.0, -60.0, -110.0
    lines: list[dict[str, Any]] = []

    def line(a, b, width) -> None:  # type: ignore[no-untyped-def]
        lines.append({"id": f"fline{len(lines) + 1}", "a": list(a), "b": list(b), "width": width})

    for a, b in (((left, 0), (0, 0)), ((0, 0), (0, 36)), ((0, 36), (left, 36)), ((left, 36), (left, 0))):
        line(a, b, 0.7)
    line((left, row), (0, row), 0.35)
    line((left, 2 * row), (0, 2 * row), 0.35)
    line((mid_right, 2 * row), (mid_right, 36), 0.35)
    line((c1, 0), (c1, 2 * row), 0.35)
    line((mid_right, 0), (mid_right, 2 * row), 0.35)
    line((-30.0, row), (-30.0, 2 * row), 0.35)
    texts: list[dict[str, Any]] = []
    cells = (("company", left, 2 * row), ("number", mid_right, 2 * row), ("name", left, row), ("material", c1, row), ("scale", mid_right, row),
             ("sheet", -30.0, row), ("author", left, 0.0), ("date", c1, 0.0))
    for key, cx, cy in cells:
        texts.append({"id": f"ftext{len(texts) + 1}", "pos": [cx + 1.2, cy + row - 1.0], "text": labels[key], "height": 2.2, "anchor": "tl", "rotation": 0.0})
        texts.append({
            "id": f"ftext{len(texts) + 1}", "pos": [cx + 2.0, cy + 1.8], "text": f'$PRP:"{_VALUE_PROPERTY[key]}"', "height": big, "anchor": "bl", "rotation": 0.0,
        })
    return {
        "name": f"{standard} {paper}", "size": paper, "lines": lines, "texts": texts, "images": [], "projection": [mid_right + 8.0, row / 2],
    }


def get_format(sheet: dict[str, Any]) -> dict[str, Any] | None:
    fmt = sheet.get("format")
    return fmt if isinstance(fmt, dict) else None


def ensure_format(sheet: dict[str, Any]) -> dict[str, Any]:
    """The sheet's format; a sheet that still has the fixed title block gets the CNS format that looks the same."""
    fmt = get_format(sheet)
    if fmt is None:
        fmt = builtin_format("CNS", sheet.get("size", "A3"))
        sheet["format"] = fmt
    for key in ("lines", "texts", "images"):
        fmt.setdefault(key, [])
    return fmt


# -- files ---------------------------------------------------------------------------------------------------------------------------------


def save_format_file(fmt: dict[str, Any], path: str | Path) -> Path:
    target = Path(path)
    if not target.suffix:
        target = target.with_suffix(FORMAT_EXTENSION)
    target.parent.mkdir(parents=True, exist_ok=True)
    record = {"format": FORMAT_NAME, "version": FORMAT_VERSION, "sheet_format": fmt}
    target.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    return target


def load_format_file(path: str | Path) -> dict[str, Any]:
    """Read a ``.shdrt`` file; CommandError (zh-TW) when it is missing or not a sheet format."""
    source = Path(path)
    if not source.is_file():
        raise CommandError(f"找不到圖頁格式檔 '{source}'")
    try:
        record = json.loads(source.read_text(encoding="utf-8"))
        fmt = record["sheet_format"]
        if record.get("format") != FORMAT_NAME or not isinstance(fmt, dict):
            raise ValueError
        version = record.get("version")
        if isinstance(version, bool) or not isinstance(version, int) or version > FORMAT_VERSION:
            raise CommandError(f"圖頁格式檔 '{source.name}' 的版本 {version!r} 不支援，請更新軟體")
        for key in ("lines", "texts", "images"):
            if not isinstance(fmt.get(key, []), list):
                raise ValueError
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise CommandError(f"'{source.name}' 不是有效的圖頁格式檔（.shdrt）") from None
    fmt.setdefault("lines", [])
    fmt.setdefault("texts", [])
    fmt.setdefault("images", [])
    return fmt


# -- linked properties --------------------------------------------------------------------------------------------------------------------


def _part_material(source: "ModelSource | None") -> str:
    material = getattr(getattr(source, "part", None), "material", None)
    return str(material.get("name", "")) if isinstance(material, dict) else ""


def property_value(name: str, drawing: dict[str, Any], sheet: dict[str, Any], source: "ModelSource | None" = None) -> str:
    """The text a ``$PRP:"name"`` link shows (empty when the property is unknown or not filled in)."""
    key = _ALIASES.get(name.strip().lower(), name.strip())
    title = drawing.get("title", {})
    if key in _TITLE_KEY:
        value = str(title.get(_TITLE_KEY[key], ""))
        return value or (_part_material(source) if key == "材質" else "")
    if key == "比例":
        return str(title.get("scale") or format_scale(float(sheet.get("scale", 1.0))))
    sheets = drawing.get("sheets", [])
    if key == "圖頁名稱":
        return str(sheet.get("name", ""))
    if key == "圖頁編號":
        index = next((i for i, s in enumerate(sheets) if s.get("id") == sheet.get("id")), 0)
        return f"{index + 1}/{len(sheets)}"
    if key == "圖頁數":
        return str(len(sheets))
    if key == "檔案名稱":
        path = (drawing.get("model") or {}).get("path", "")
        return Path(path).stem if path else ""
    if key == "投影法":
        return "第一角法" if drawing.get("projection", "first") == "first" else "第三角法"
    custom = drawing.get("properties") or {}
    return str(custom.get(name.strip(), ""))


def resolve_text(text: str, drawing: dict[str, Any], sheet: dict[str, Any], source: "ModelSource | None" = None) -> str:
    return _TOKEN.sub(lambda m: property_value(m.group(1), drawing, sheet, source), text)


# -- primitives ------------------------------------------------------------------------------------------------------------------------------


def format_prims(
    drawing: dict[str, Any], sheet: dict[str, Any], source: "ModelSource | None", edit: bool = False
) -> tuple[list[Prim], dict[str, tuple[bytes, str]]]:
    """The primitives of the sheet's format and its pictures. With ``edit`` every item is selectable (owner ``fline:`` /
    ``ftext:`` / ``fimg:``) and linked properties show as typed."""
    fmt = get_format(sheet)
    if fmt is None:
        return [], {}
    out: list[Prim] = []
    images: dict[str, tuple[bytes, str]] = {}
    for item in fmt.get("lines", []):
        out.append(P.line("BORDER", to_sheet(sheet, item["a"]), to_sheet(sheet, item["b"]), width=float(item.get("width", 0.35)), owner=f"fline:{item['id']}" if edit else ""))
    for item in fmt.get("texts", []):
        content = str(item.get("text", ""))
        shown = content if edit else resolve_text(content, drawing, sheet, source)
        if not shown:
            if edit:
                shown = "（空白）"
            else:
                continue
        out.append(
            P.text("TEXT", to_sheet(sheet, item["pos"]), shown, height=float(item.get("height", 3.5)), rotation=float(item.get("rotation", 0.0)),
                   anchor=item.get("anchor", "bl") if item.get("anchor") in _ANCHORS else "bl", owner=f"ftext:{item['id']}" if edit else "")
        )
    for item in fmt.get("images", []):
        try:
            data = base64.b64decode(item["data"])
        except (KeyError, ValueError):
            continue
        x0, y0 = to_sheet(sheet, item["pos"])
        x1, y1 = x0 + float(item["width"]), y0 + float(item["height"])
        key = f"{sheet.get('id', '')}:{item['id']}"
        images[key] = (data, str(item.get("name", "")))
        owner = f"fimg:{item['id']}" if edit else ""
        out.append(Prim("BORDER", "image", ((x0, y0), (x1, y1)), text=key, owner=owner))
        if edit:
            out.append(P.poly("BORDER", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], closed=True, width=0.18, owner=owner))
    return out, images


# -- images -------------------------------------------------------------------------------------------------------------------------------


def image_pixel_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) in pixels of PNG / GIF / BMP / JPEG data, None when it cannot be read."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:10])
        if data[:2] == b"BM":
            w, h = struct.unpack("<ii", data[18:26])
            return abs(w), abs(h)
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w, h
                i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    except (struct.error, IndexError):
        return None
    return None


# -- commands ----------------------------------------------------------------------------------------------------------------------------


def _sheet(document: "Document", params: dict) -> dict[str, Any]:
    drawing = C._drawing(document)
    return C._sheet(drawing, params.get("sheet_id"))


def resolve_format_spec(spec_text: str, sheet: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """``(format, sets_size)`` for a built-in name (``CNS`` / ``CNS A3``) or a ``.shdrt`` path."""
    text = str(spec_text).strip()
    if text.lower().endswith(FORMAT_EXTENSION) or "/" in text or "\\" in text:
        fmt = load_format_file(text)
        return fmt, bool(fmt.get("size") in SHEET_SIZES)
    split = _split_builtin(text)
    if split is None:
        raise CommandError(f"找不到圖頁格式 {text!r}（內建：{'、'.join(builtin_format_names())}，或 .shdrt 檔案的完整路徑）")
    return builtin_format(text, sheet.get("size", "A3")), bool(split[1])


def _cmd_sheet_format_apply(document: "Document", params: dict) -> dict:
    import copy

    sheet = _sheet(document, params)
    fmt, sets_size = resolve_format_spec(params["format"], sheet)
    if sets_size and not params.get("keep_size") and fmt.get("size") in SHEET_SIZES:
        sheet["size"] = fmt["size"]
    sheet["format"] = copy.deepcopy(fmt)
    sheet["format"].pop("path", None)
    return {"sheet_id": sheet["id"], "name": fmt.get("name", ""), "size": sheet["size"]}


def _cmd_sheet_format_clear(document: "Document", params: dict) -> dict:
    sheet = _sheet(document, params)
    sheet.pop("format", None)
    return {"sheet_id": sheet["id"]}


def _cmd_sheet_format_save(document: "Document", params: dict) -> dict:
    sheet = _sheet(document, params)
    fmt = get_format(sheet) or builtin_format("CNS", sheet.get("size", "A3"))
    fmt = {**fmt, "size": sheet.get("size", "A3")}
    try:
        path = save_format_file(fmt, params["path"])
    except OSError as exc:
        raise CommandError(f"無法寫入圖頁格式檔：{exc}") from None
    return {"path": str(path)}


def _cmd_sheet_format_list(document: "Document", params: dict) -> dict:
    sheet = _sheet(document, params)
    fmt = get_format(sheet)
    return {"builtin": builtin_format_names(), "current": None if fmt is None else fmt.get("name", "自訂"), "properties": list(PROPERTY_NAMES)}


def _all_items(fmt: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [(key, item) for key in ("lines", "texts", "images") for item in fmt.get(key, [])]


def _new_id(fmt: dict[str, Any], prefix: str, key: str) -> str:
    return next_item_id(fmt.setdefault(key, []), prefix)


def _pt(sheet: dict[str, Any], value: Any, what: str) -> list[float]:
    return to_relative(sheet, C._point(value, what))


def _anchor(value: Any) -> str:
    if value not in _ANCHORS:
        raise CommandError(f"文字對齊必須是 {'、'.join(_ANCHORS)}（垂直 b/m/t＋水平 l/c/r）")
    return str(value)


def _cmd_format_line_add(document: "Document", params: dict) -> dict:
    sheet = _sheet(document, params)
    fmt = ensure_format(sheet)
    item = {"id": _new_id(fmt, "fline", "lines"), "a": _pt(sheet, params["p1"], "p1"), "b": _pt(sheet, params["p2"], "p2"), "width": float(params.get("width", 0.35))}
    fmt["lines"].append(item)
    return {"item_id": item["id"]}


def _cmd_format_text_add(document: "Document", params: dict) -> dict:
    sheet = _sheet(document, params)
    fmt = ensure_format(sheet)
    item = {
        "id": _new_id(fmt, "ftext", "texts"), "pos": _pt(sheet, params["position"], "position"), "text": str(params["text"]),
        "height": float(params.get("height", 3.5)), "anchor": _anchor(params.get("anchor", "bl")), "rotation": float(params.get("rotation", 0.0)),
    }
    fmt["texts"].append(item)
    return {"item_id": item["id"]}


def _cmd_format_image_add(document: "Document", params: dict) -> dict:
    sheet = _sheet(document, params)
    path = Path(params["path"])
    if not path.is_file():
        raise CommandError(f"找不到圖檔 '{path}'")
    data = path.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        raise CommandError("圖檔太大（上限 3 MB），請先縮小再放入圖頁格式")
    size = image_pixel_size(data)
    if size is None:
        raise CommandError("看不懂這個圖檔，請用 PNG、JPEG、BMP 或 GIF")
    width = float(params.get("width", 30.0))
    height = float(params["height"]) if params.get("height") is not None else width * size[1] / size[0]
    fmt = ensure_format(sheet)
    item = {
        "id": _new_id(fmt, "fimg", "images"), "name": path.name, "data": base64.b64encode(data).decode("ascii"),
        "pos": _pt(sheet, params["position"], "position"), "width": width, "height": height,
    }
    fmt["images"].append(item)
    return {"item_id": item["id"], "size_mm": [width, height]}


def _cmd_format_item_edit(document: "Document", params: dict) -> dict:
    sheet = _sheet(document, params)
    fmt = ensure_format(sheet)
    found = next(((key, item) for key, item in _all_items(fmt) if item["id"] == params["item_id"]), None)
    if found is None:
        raise CommandError(f"圖頁格式裡沒有項目 {params['item_id']!r}")
    key, item = found
    if key == "lines":
        if params.get("p1") is not None:
            item["a"] = _pt(sheet, params["p1"], "p1")
        if params.get("p2") is not None:
            item["b"] = _pt(sheet, params["p2"], "p2")
        if params.get("width") is not None:
            item["width"] = float(params["width"])
        if params.get("position") is not None:  # move the whole line so that its first end lands there
            new = _pt(sheet, params["position"], "position")
            dx, dy = new[0] - item["a"][0], new[1] - item["a"][1]
            item["a"], item["b"] = new, [item["b"][0] + dx, item["b"][1] + dy]
    else:
        if params.get("position") is not None:
            item["pos"] = _pt(sheet, params["position"], "position")
        if key == "texts":
            if params.get("text") is not None:
                item["text"] = str(params["text"])
            if params.get("height") is not None:
                item["height"] = float(params["height"])
            if params.get("anchor") is not None:
                item["anchor"] = _anchor(params["anchor"])
            if params.get("rotation") is not None:
                item["rotation"] = float(params["rotation"])
        else:
            for name in ("width", "height"):
                if params.get(name) is not None:
                    item[name] = float(params[name])
    return {"item_id": item["id"]}


def _cmd_format_item_delete(document: "Document", params: dict) -> dict:
    sheet = _sheet(document, params)
    fmt = ensure_format(sheet)
    for key, item in _all_items(fmt):
        if item["id"] == params["item_id"]:
            fmt[key].remove(item)
            return {}
    raise CommandError(f"圖頁格式裡沒有項目 {params['item_id']!r}")


def _cmd_property_set(document: "Document", params: dict) -> dict:
    drawing = C._drawing(document)
    name = str(params["name"]).strip()
    if not name or '"' in name:
        raise CommandError("屬性名稱不可為空，也不可含雙引號")
    if _ALIASES.get(name.lower(), name) in PROPERTY_NAMES:
        raise CommandError(f"「{name}」是內建屬性，請用 drawing_properties 修改（或換個自訂名稱）")
    custom = drawing.setdefault("properties", {})
    value = str(params.get("value", ""))
    if value:
        custom[name] = value
    else:
        custom.pop(name, None)
    return {"properties": dict(custom)}


def specs() -> list[CommandSpec]:
    sheet_id = C._SHEET_ID
    pos = {**C._VEC2, "description": "圖紙座標 [x, y]（mm，原點在圖紙左下角）"}
    item_id = {"type": "string", "description": "圖頁格式項目 id（sheet_format_list 之外，可用 sheet_format_item_edit 的回傳值或畫面上選取的項目）"}

    def spec(name: str, description: str, label: str, schema: dict, handler, **flags) -> CommandSpec:  # type: ignore[no-untyped-def]
        return CommandSpec(name=name, description=description, label=label, schema=schema, handler=handler, drawing_only=True, **flags)

    return [
        spec(
            "sheet_format_apply",
            "套用圖頁格式（圖框右下角的標題欄與其他印在空白圖紙上的線條、文字、圖片）。format：內建 CNS、ISO（沿用目前紙張大小）或 CNS A3、ISO A0…（同時改紙張大小，"
            "A4～A0），或 .shdrt 檔案的完整路徑。keep_size＝true 時不改紙張大小。標題欄文字可含連結屬性 $PRP:\"材質\"。",
            "套用圖頁格式",
            C._schema("format", sheet_id=sheet_id, format={"type": "string", "minLength": 1, "description": "CNS、ISO、CNS A3…或 .shdrt 檔案路徑"}, keep_size={"type": "boolean"}),
            _cmd_sheet_format_apply,
        ),
        spec("sheet_format_clear", "移除圖頁的自訂圖頁格式，回到固定的預設標題欄。", "還原預設標題欄", C._schema(sheet_id=sheet_id), _cmd_sheet_format_clear),
        spec(
            "sheet_format_save", "把圖頁格式存成 .shdrt 範本檔（其他工程圖可用 sheet_format_apply 套用）；圖頁還在用預設標題欄時存成等效的 CNS 格式。",
            "儲存圖頁格式", C._schema("path", sheet_id=sheet_id, path={"type": "string", "minLength": 1, "description": ".shdrt 檔案完整路徑"}), _cmd_sheet_format_save,
            touches_files=True,
        ),
        spec(
            "sheet_format_list", "列出內建圖頁格式名稱、目前圖頁用的格式，以及連結屬性 $PRP:\"…\" 可用的名稱（另可用 drawing_property_set 建立自訂屬性）。",
            "圖頁格式清單", C._schema(sheet_id=sheet_id), _cmd_sheet_format_list,
        ),
        spec(
            "sheet_format_line_add", "編輯圖頁格式：在圖紙座標 p1→p2 加一條線（width 線寬 mm，預設 0.35）。圖頁還在用預設標題欄時，先轉成等效的 CNS 格式再加。回傳 data.item_id。",
            "圖頁格式：加線", C._schema("p1", "p2", sheet_id=sheet_id, p1=pos, p2=pos, width={"type": "number", "minimum": 0.05, "maximum": 2.0}), _cmd_format_line_add,
        ),
        spec(
            "sheet_format_text_add",
            "編輯圖頁格式：加文字。text 可含連結屬性 $PRP:\"材質\"（可用：" + "、".join(PROPERTY_NAMES) + "，或自訂屬性名稱）；anchor 為垂直 b/m/t＋水平 l/c/r（預設 bl 左下）。回傳 data.item_id。",
            "圖頁格式：加文字",
            C._schema(
                "position", "text", sheet_id=sheet_id, position=pos, text={"type": "string", "minLength": 1}, height={"type": "number", "minimum": 0.5, "maximum": 50},
                anchor={"type": "string", "enum": list(_ANCHORS)}, rotation={"type": "number"},
            ),
            _cmd_format_text_add,
        ),
        spec(
            "sheet_format_image_add",
            "編輯圖頁格式：放圖片（公司標誌）。path 是 PNG／JPEG／BMP／GIF 檔（3 MB 以內，圖片存進工程圖檔內）；position 是圖片左下角，width 寬度 mm（預設 30），height 省略＝依原圖比例。回傳 data.item_id。",
            "圖頁格式：放標誌",
            C._schema(
                "path", "position", sheet_id=sheet_id, path={"type": "string", "minLength": 1}, position=pos, width={"type": "number", "minimum": 1, "maximum": 400},
                height={"type": "number", "minimum": 1, "maximum": 400},
            ),
            _cmd_format_image_add,
        ),
        spec(
            "sheet_format_item_edit",
            "編輯圖頁格式的項目：線可改 p1、p2、width（或 position 整條搬移）；文字可改 position、text、height、anchor、rotation；圖片可改 position、width、height。座標都是圖紙座標。",
            "圖頁格式：編輯項目",
            C._schema(
                "item_id", sheet_id=sheet_id, item_id=item_id, p1=pos, p2=pos, position=pos, width={"type": "number", "minimum": 0.05}, height={"type": "number", "minimum": 0.1},
                text={"type": "string"}, anchor={"type": "string", "enum": list(_ANCHORS)}, rotation={"type": "number"},
            ),
            _cmd_format_item_edit,
        ),
        spec("sheet_format_item_delete", "刪除圖頁格式的一個項目（線、文字或圖片）。", "圖頁格式：刪除項目", C._schema("item_id", sheet_id=sheet_id, item_id=item_id), _cmd_format_item_delete),
        spec(
            "drawing_property_set",
            "設定工程圖的自訂屬性（可在圖頁格式文字用 $PRP:\"名稱\" 連結）；value 空字串＝刪除。內建屬性（公司、圖號、材質…）請用 drawing_properties。",
            "自訂屬性",
            C._schema("name", name={"type": "string", "minLength": 1}, value={"type": "string"}),
            _cmd_property_set,
        ),
    ]
