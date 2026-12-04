"""Checks about drawing (工程圖) documents for the drawing lessons: they read the drawing dict, no window needed."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from shincad.tutorials.checks import register_check
from shincad.tutorials.host import TutorialHost
from shincad.tutorials.model import compare_count

_DRAWING = ("drawing",)


def _drawing(host: TutorialHost) -> dict:
    from shincad.drawing.model import get_drawing

    return get_drawing(host.document)


@register_check(
    "drawing_sheet", "工程圖第一張圖頁的紙張大小、方向或圖頁格式符合（format 只要名稱含有這段文字，例如 CNS）。",
    {"size?": "str 紙張大小，例如 A4", "orientation?": "str landscape 或 portrait", "format?": "str 圖頁格式名稱含有的文字"},
    kinds=_DRAWING,
)
def _drawing_sheet(host: TutorialHost, size: str | None = None, orientation: str | None = None, format: str | None = None) -> bool:  # noqa: A002
    sheet = _drawing(host)["sheets"][0]
    if size is not None and sheet.get("size") != size:
        return False
    if orientation is not None and sheet.get("orientation") != orientation:
        return False
    if format is not None and format not in str((sheet.get("format") or {}).get("name", "")):
        return False
    return True


@register_check(
    "drawing_title", "標題欄的欄位有填：fields 是用逗號分開的欄位（number、author、company…）要全部非空白；或指定 field 含有 contains 這段文字。",
    {"fields?": "str 逗號分開的欄位，全部要有內容", "field?": "str 單一欄位", "contains?": "str 該欄位含有的文字"}, kinds=_DRAWING,
)
def _drawing_title(host: TutorialHost, fields: str | None = None, field: str | None = None, contains: str | None = None) -> bool:
    title = _drawing(host).get("title", {})
    if fields is not None and not all(str(title.get(name.strip(), "")).strip() for name in fields.split(",")):
        return False
    if field is not None:
        text = str(title.get(field, ""))
        if not (contains in text if contains is not None else text.strip()):
            return False
    return True


@register_check(
    "drawing_views",
    "工程圖有幾個符合條件的視圖：kind（model、projected、section、detail、auxiliary…）、orientation（front、iso…）、scale（有效比例）、"
    "exploded（以爆炸狀態顯示）、cropped（有裁剪）、broken（有斷裂）、hatch_spacing（剖面線間距，預設 3）。",
    {
        "kind?": "str 視圖種類", "orientation?": "str 模型視角的方向", "count?": "count 數量，預設 >=1", "scale?": "num 比例（2＝2:1，0.5＝1:2）",
        "exploded?": "bool 以爆炸狀態顯示", "cropped?": "bool 有裁剪", "broken?": "bool 有斷裂",
        "hatch_spacing?": "num 剖面線間距 mm",
    },
    kinds=_DRAWING,
)
def _drawing_views(
    host: TutorialHost, kind: str | None = None, orientation: str | None = None, count: Any = ">=1", scale: float | None = None,
    exploded: bool | None = None, cropped: bool | None = None, broken: bool | None = None, hatch_spacing: float | None = None,
) -> bool:
    from shincad.drawing.model import view_scale

    drawing = _drawing(host)
    found = 0
    for view in drawing["views"]:
        if kind is not None and view.get("kind") != kind:
            continue
        if orientation is not None and view.get("orientation") != orientation:
            continue
        if scale is not None and abs(view_scale(drawing, view) - float(scale)) > 1e-6 * max(1.0, abs(scale)):
            continue
        if exploded is not None and bool(view.get("exploded")) != exploded:
            continue
        if cropped is not None and bool(view.get("crop")) != cropped:
            continue
        if broken is not None and bool(view.get("breaks")) != broken:
            continue
        if hatch_spacing is not None and abs(float((view.get("hatch") or {}).get("spacing", 3.0)) - float(hatch_spacing)) > 1e-6:
            continue
        found += 1
    return compare_count(found, count)


@register_check(
    "drawing_dimensions", "工程圖有幾個符合條件的尺寸：source 是 model（模型項目匯入的）或 manual（自己標註的）；type 是尺寸種類。",
    {"source?": "str model 或 manual", "type?": "str horizontal、vertical、aligned、diameter、radius、angle、callout", "count?": "count 數量，預設 >=1"},
    kinds=_DRAWING,
)
def _drawing_dimensions(host: TutorialHost, source: str | None = None, type: str | None = None, count: Any = ">=1") -> bool:  # noqa: A002
    found = 0
    for dim in _drawing(host)["dimensions"]:
        if source is not None and (dim.get("source") == "model") != (source == "model"):
            continue
        if type is not None and dim.get("type") != type:
            continue
        found += 1
    return compare_count(found, count)


@register_check(
    "drawing_annotations",
    "工程圖有幾個符號標註（kind：surface_finish 表面粗糙度、gdt 幾何公差、datum 基準特徵符號、weld 熔接符號）；可再要求某個欄位等於指定的值（例如 ra＝1.6）。",
    {"kind": "str 符號種類", "count?": "count 數量，預設 >=1", "field?": "str 欄位名稱，例如 ra、tolerance、label", "value?": "str 該欄位的值"},
    kinds=_DRAWING,
)
def _drawing_annotations(host: TutorialHost, kind: str, count: Any = ">=1", field: str | None = None, value: str | None = None) -> bool:
    found = 0
    for anno in _drawing(host)["annotations"]:
        if anno.get("kind") != kind:
            continue
        if field is not None and str(anno.get(field, "")).strip() != str(value if value is not None else "").strip():
            continue
        found += 1
    return compare_count(found, count)


@register_check(
    "drawing_view_at", "某個視圖的中心落在圖紙的指定範圍（圖紙座標 mm，原點在左下角）：用方向（orientation）或種類（kind）找視圖。",
    {
        "orientation?": "str 模型視角的方向，例如 iso", "kind?": "str 視圖種類", "min_x?": "num 最小 X", "max_x?": "num 最大 X",
        "min_y?": "num 最小 Y", "max_y?": "num 最大 Y",
    },
    kinds=_DRAWING,
)
def _drawing_view_at(
    host: TutorialHost, orientation: str | None = None, kind: str | None = None, min_x: float | None = None, max_x: float | None = None,
    min_y: float | None = None, max_y: float | None = None,
) -> bool:
    for view in _drawing(host)["views"]:
        if orientation is not None and view.get("orientation") != orientation:
            continue
        if kind is not None and view.get("kind") != kind:
            continue
        x, y = view["position"]
        return (
            (min_x is None or x >= min_x) and (max_x is None or x <= max_x) and (min_y is None or y >= min_y) and (max_y is None or y <= max_y)
        )
    return False


@register_check(
    "drawing_exported", "已經匯出 PDF 或 DXF 檔：工程圖檔案所在的資料夾（或課程工作資料夾）裡有一個該副檔名的檔案。",
    {"kind": "str pdf 或 dxf"}, kinds=_DRAWING,
)
def _drawing_exported(host: TutorialHost, kind: str) -> bool:
    folders: list[Path] = []
    saved = host.saved_path()
    if saved:
        folders.append(Path(saved).parent)
    workdir = getattr(host, "workdir", None)
    if workdir is not None:
        folders.append(Path(workdir))
    suffix = f".{kind.lower()}"
    for folder in folders:
        try:
            if any(item.is_file() and item.suffix.lower() == suffix and item.stat().st_size > 0 for item in folder.iterdir()):
                return True
        except OSError:
            continue
    return False


@register_check(
    "drawing_table", "工程圖有幾個表格（kind：bom 材料明細表、revision 修訂表、hole 孔表、general 一般表格）；可要求材料明細表的方式（mode）、含有的欄位（column）或修訂表的列數（rows）。",
    {
        "kind": "str 表格種類", "count?": "count 數量，預設 >=1", "mode?": "str 材料明細表方式 top、parts、indented",
        "column?": "str 材料明細表要含有的欄位（material、description…）", "rows?": "count 修訂表（一般表格）的資料列數",
    },
    kinds=_DRAWING,
)
def _drawing_table(
    host: TutorialHost, kind: str, count: Any = ">=1", mode: str | None = None, column: str | None = None, rows: Any = None
) -> bool:
    found = 0
    for table in _drawing(host)["tables"]:
        if table.get("kind", "bom") != kind:
            continue
        options = table.get("bom") if isinstance(table.get("bom"), dict) else {}
        if mode is not None and (options or {}).get("mode", "top") != mode:
            continue
        if column is not None and column not in [c.get("key") if isinstance(c, dict) else c for c in (options or {}).get("columns", [])]:
            continue
        if rows is not None and not compare_count(len(table.get("rows", [])), rows):
            continue
        found += 1
    return compare_count(found, count)


@register_check(
    "drawing_layers", "工程圖有自己建立的圖層，而且有項目（尺寸、註解、號球…）被指定到圖層。",
    {"count?": "count 圖層數量，預設 >=1", "assigned?": "count 被指定到圖層的項目數量，預設 >=1"}, kinds=_DRAWING,
)
def _drawing_layers(host: TutorialHost, count: Any = ">=1", assigned: Any = ">=1") -> bool:
    drawing = _drawing(host)
    names = {layer["name"] for layer in drawing.get("layers", [])}
    used = sum(
        1 for key in ("dimensions", "marks", "notes", "balloons", "tables", "annotations")
        for item in drawing.get(key, []) if item.get("layer") in names
    )
    return compare_count(len(names), count) and compare_count(used, assigned)
