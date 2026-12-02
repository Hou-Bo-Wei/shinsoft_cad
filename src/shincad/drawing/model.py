"""Drawing data model: sheets, views and annotations as plain JSON in ``Document.drawing_data``.

Keeping it a dict makes the snapshot undo and the file format need nothing special (as for assemblies).
Coordinates: sheet positions are paper millimetres with the origin at the lower-left corner of the sheet;
everything attached to a view (dimension points, marks, balloons) is in the view's *model coordinates*
(model mm, x right, y up, origin at the projected centre of the model's bounding box) and follows the view.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from shincad.kernel.hlr import Frame, frame_for

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = [
    "DIM_TYPES",
    "DISPLAY_MODES",
    "ORIENTATIONS",
    "ORIENTATION_LABELS",
    "SHEET_SIZES",
    "STANDARD_SCALES",
    "collection",
    "empty_drawing_data",
    "format_scale",
    "get_drawing",
    "item_by_id",
    "next_letter",
    "parse_scale",
    "projected_frame",
    "resolve_frame",
    "sheet_dimensions",
    "view_scale",
]

SHEET_SIZES = {"A0": (841.0, 1189.0), "A1": (594.0, 841.0), "A2": (420.0, 594.0), "A3": (297.0, 420.0), "A4": (210.0, 297.0)}
ORIENTATIONS = ("front", "back", "left", "right", "top", "bottom", "iso")
ORIENTATION_LABELS = {
    "front": "前視", "back": "後視", "left": "左視", "right": "右視", "top": "上視", "bottom": "下視", "iso": "等角視",
}
#: Eye (towards the viewer) and screen-up of the named views: Z up, 前視 looks along +Y.
_ORIENTATION_FRAMES = {
    "front": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    "back": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "left": ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "right": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "top": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
    "bottom": ((0.0, 0.0, -1.0), (0.0, -1.0, 0.0)),
    "iso": ((1.0, -1.0, 1.0), (0.0, 0.0, 1.0)),
}
DISPLAY_MODES = ("hidden_removed", "hidden_dashed", "wireframe")
DISPLAY_LABELS = {"hidden_removed": "移除隱藏線", "hidden_dashed": "隱藏線可見", "wireframe": "線架構"}
DIM_TYPES = ("horizontal", "vertical", "aligned", "diameter", "radius", "angle")
DIM_LABELS = {
    "horizontal": "水平", "vertical": "垂直", "aligned": "對齊", "diameter": "直徑", "radius": "半徑", "angle": "角度",
    "callout": "標註",
}
STANDARD_SCALES = (
    10.0, 5.0, 4.0, 2.5, 2.0, 1.0, 1 / 2, 1 / 2.5, 1 / 4, 1 / 5, 1 / 10, 1 / 20, 1 / 25, 1 / 50, 1 / 100, 1 / 200, 1 / 500,
)
PROJECTIONS = {"first": "第一角法（CNS／ISO）", "third": "第三角法"}

#: Flat lists in ``drawing_data`` holding items with ids, and the id prefix of each.
COLLECTIONS = {
    "sheets": "sheet", "views": "view", "dimensions": "dim", "marks": "mark", "notes": "note",
    "balloons": "balloon", "tables": "table",
}

TITLE_FIELDS = ("company", "name", "number", "material", "scale", "date", "author")
TITLE_LABELS = {
    "company": "公司", "name": "名稱", "number": "圖號", "material": "材質", "scale": "比例", "date": "日期", "author": "繪圖者",
}


def empty_drawing_data(
    model_path: str = "", kind: str = "part", sheet_size: str = "A3", orientation: str = "landscape", projection: str = "first"
) -> dict[str, Any]:
    """A drawing with one empty sheet; ``kind`` is ``part``, ``assembly`` or ``none`` (a drawing without a model)."""
    return {
        "version": 1,
        "model": {"path": model_path, "kind": kind},
        "projection": projection,
        "title": {key: "" for key in TITLE_FIELDS},
        "sheets": [{"id": "sheet1", "name": "圖頁1", "size": sheet_size, "orientation": orientation, "scale": 1.0}],
        "views": [],
        "dimensions": [],
        "marks": [],
        "notes": [],
        "balloons": [],
        "tables": [],
    }


def get_drawing(document: "Document") -> dict[str, Any]:
    """The drawing dict of ``document``; ValueError (zh-TW) when it is not a drawing document."""
    data = getattr(document, "drawing_data", None)
    if data is None:
        raise ValueError("這份文件不是工程圖")
    return data


def collection(drawing: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return drawing.setdefault(name, [])


def item_by_id(drawing: dict[str, Any], name: str, item_id: str) -> dict[str, Any]:
    for item in drawing.get(name, []):
        if item.get("id") == item_id:
            return item
    label = {"sheets": "圖頁", "views": "視圖", "dimensions": "尺寸", "marks": "符號線", "notes": "註解", "balloons": "零件號球", "tables": "表格"}
    raise KeyError(f"找不到{label.get(name, name)} {item_id!r}")


def sheet_dimensions(sheet: dict[str, Any]) -> tuple[float, float]:
    """(width, height) of the sheet in mm for its size and orientation."""
    short, long = SHEET_SIZES.get(sheet.get("size", "A3"), SHEET_SIZES["A3"])
    return (long, short) if sheet.get("orientation", "landscape") == "landscape" else (short, long)


def view_scale(drawing: dict[str, Any], view: dict[str, Any]) -> float:
    """Scale of a view (its own, else the sheet's)."""
    own = view.get("scale")
    if isinstance(own, (int, float)) and own > 0:
        return float(own)
    for sheet in drawing.get("sheets", []):
        if sheet["id"] == view.get("sheet"):
            return float(sheet.get("scale", 1.0))
    return 1.0


def format_scale(scale: float) -> str:
    """``0.5`` -> ``"1:2"``, ``2`` -> ``"2:1"``."""
    if scale >= 1.0 - 1e-9:
        return f"{scale:g}:1"
    return f"1:{1.0 / scale:.4g}"


def parse_scale(text: str | float | int) -> float:
    """``"1:2"`` / ``"2:1"`` / ``"0.5"`` / ``0.5`` to a number; ValueError when it is not a positive scale."""
    if isinstance(text, bool):
        raise ValueError("比例必須是數字或 1:2 這種寫法")
    if isinstance(text, (int, float)):
        value = float(text)
    else:
        raw = str(text).strip().replace("：", ":").replace(" ", "")
        try:
            if ":" in raw:
                left, right = raw.split(":", 1)
                value = float(left) / float(right)
            else:
                value = float(raw)
        except (ValueError, ZeroDivisionError):
            raise ValueError(f"比例 {text!r} 不正確，請用 1:2、2:1 或 0.5 的寫法") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"比例必須大於 0，收到 {text!r}")
    return value


def next_letter(drawing: dict[str, Any]) -> str:
    """The next unused section / detail letter (A, B, C ...; the letters I, O, Q are skipped as in ISO 128)."""
    used = {v.get("label") for v in drawing.get("views", [])}
    for code in range(ord("A"), ord("Z") + 1):
        letter = chr(code)
        if letter not in "IOQ" and letter not in used:
            return letter
    return "Z"


# -- frames --------------------------------------------------------------------------------------------------


def orientation_frame(name: str) -> Frame:
    if name not in _ORIENTATION_FRAMES:
        raise ValueError(f"未知的視角 {name!r}（可用：{'、'.join(ORIENTATIONS)}）")
    eye, up = _ORIENTATION_FRAMES[name]
    return frame_for(eye, up)


def projected_frame(parent: Frame, direction: str, projection: str) -> Frame:
    """The frame of the view placed ``direction`` (up/down/left/right) of a parent view on the sheet."""
    if projection == "first":  # first angle: the view above is seen from below, the one at the right from the left
        direction = {"up": "down", "down": "up", "left": "right", "right": "left"}[direction]
    e, r, u = parent.eye, parent.right, parent.up
    neg = lambda v: (-v[0], -v[1], -v[2])  # noqa: E731
    if direction == "up":
        return frame_for(u, neg(e))
    if direction == "down":
        return frame_for(neg(u), e)
    if direction == "right":
        return frame_for(r, u)
    if direction == "left":
        return frame_for(neg(r), u)
    raise ValueError(f"未知的投影方向 {direction!r}（可用：up、down、left、right）")


def section_arrow(section: dict[str, Any]) -> tuple[float, float]:
    """Unit vector (in the parent view) the section arrows point to: the side that stays."""
    (x1, y1), (x2, y2) = section["p1"], section["p2"]
    length = math.hypot(x2 - x1, y2 - y1) or 1.0
    dx, dy = (x2 - x1) / length, (y2 - y1) / length
    ax, ay = -dy, dx
    return (-ax, -ay) if section.get("flip") else (ax, ay)


def section_frame(parent: Frame, section: dict[str, Any]) -> Frame:
    ax, ay = section_arrow(section)
    arrow = parent.direction_to_world((ax, ay))
    eye = (-arrow[0], -arrow[1], -arrow[2])
    along = eye[0] * parent.up[0] + eye[1] * parent.up[1] + eye[2] * parent.up[2]
    if abs(along) > 1.0 - 1e-6:
        sign = -1.0 if along > 0 else 1.0
        up = (sign * parent.eye[0], sign * parent.eye[1], sign * parent.eye[2])
    else:
        up = parent.up
    return frame_for(eye, up)


def resolve_frame(drawing: dict[str, Any], view: dict[str, Any]) -> Frame:
    """The viewing frame of a view (parents are resolved recursively)."""
    kind = view.get("kind", "model")
    if kind in ("model", "harness"):
        return orientation_frame(view.get("orientation", "front"))
    parent = item_by_id(drawing, "views", view["parent"])
    parent_frame = resolve_frame(drawing, parent)
    if kind == "projected":
        return projected_frame(parent_frame, view["direction"], drawing.get("projection", "first"))
    if kind == "section":
        return section_frame(parent_frame, view["section"])
    return parent_frame  # detail
