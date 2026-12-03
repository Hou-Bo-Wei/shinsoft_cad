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

Vec2 = tuple[float, float]

__all__ = [
    "DIM_TYPES",
    "DISPLAY_MODES",
    "aligned_frame",
    "aligned_section_points",
    "aux_directions",
    "auxiliary_frame",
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
DISPLAY_MODES = ("hidden_removed", "hidden_dashed", "wireframe", "shaded")
DISPLAY_LABELS = {"hidden_removed": "移除隱藏線", "hidden_dashed": "隱藏線可見", "wireframe": "線架構", "shaded": "帶邊線塗彩"}
TANGENT_STYLES = ("visible", "dashed", "removed")
TANGENT_LABELS = {"visible": "實線顯示", "dashed": "虛線顯示", "removed": "移除"}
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
    "balloons": "balloon", "tables": "table", "annotations": "anno",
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
        "annotations": [],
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
    label = {
        "sheets": "圖頁", "views": "視圖", "dimensions": "尺寸", "marks": "符號線", "notes": "註解", "balloons": "零件號球",
        "tables": "表格", "annotations": "符號標註",
    }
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


def section_path(section: dict[str, Any]) -> list[tuple[float, float]]:
    """The section line as a polyline in the parent view: ``path`` (an 偏移剖面 with jogs) or just ``p1`` - ``p2``."""
    path = section.get("path")
    if isinstance(path, list) and len(path) >= 2:
        return [(float(p[0]), float(p[1])) for p in path]
    return [(float(section["p1"][0]), float(section["p1"][1])), (float(section["p2"][0]), float(section["p2"][1]))]


def section_arrow(section: dict[str, Any]) -> tuple[float, float]:
    """Unit vector (in the parent view) the section arrows point to: the side that stays."""
    path = section_path(section)
    (x1, y1), (x2, y2) = path[0], path[1]
    length = math.hypot(x2 - x1, y2 - y1) or 1.0
    dx, dy = (x2 - x1) / length, (y2 - y1) / length
    ax, ay = -dy, dx
    return (-ax, -ay) if section.get("flip") else (ax, ay)


def section_steps(path: list[tuple[float, float]], flip: bool = False) -> list[tuple[float, float, float]]:
    """The cutting planes of an offset section as ``(s_from, s_to, offset)`` along / across the section line.

    ``s`` runs along the first segment (the first and last ``s_from`` / ``s_to`` are unbounded: +-inf); ``offset`` is the
    distance of the cutting plane from the first segment in the arrow direction. Every segment of ``path`` must be
    parallel (a cutting segment) or perpendicular (a jog) to the first, the first and the last one must cut, and the
    cutting segments must follow each other along the line. ValueError (zh-TW) otherwise.
    """
    if len(path) < 2:
        raise ValueError("剖面線至少要有兩個點")
    (x0, y0), (x1, y1) = path[0], path[1]
    length = math.hypot(x1 - x0, y1 - y0)
    if length < 1e-9:
        raise ValueError("剖面線的第一段長度不可為 0")
    d = ((x1 - x0) / length, (y1 - y0) / length)
    a = (-d[1], d[0])
    if flip:
        a = (-a[0], -a[1])
    cuts: list[tuple[float, float, float]] = []
    jogs = 0
    for (px, py), (qx, qy) in zip(path, path[1:]):
        vx, vy = qx - px, qy - py
        seg = math.hypot(vx, vy)
        if seg < 1e-9:
            raise ValueError("剖面線有長度為 0 的線段")
        along = abs(vx * d[0] + vy * d[1]) / seg
        across = abs(vx * a[0] + vy * a[1]) / seg
        if along > 1 - 1e-3:
            s0, s1 = (px - x0) * d[0] + (py - y0) * d[1], (qx - x0) * d[0] + (qy - y0) * d[1]
            offset = ((px + qx) / 2 - x0) * a[0] + ((py + qy) / 2 - y0) * a[1]
            cuts.append((s0, s1, offset))
            jogs = 0
        elif across > 1 - 1e-3:
            jogs += 1
            if jogs > 1:
                raise ValueError("剖面線的轉折不可連續兩段")
        else:
            raise ValueError("偏移剖面線的每一段都必須與第一段平行（切割）或垂直（轉折）")
    if jogs:
        raise ValueError("剖面線的最後一段必須是切割線段，不能是轉折")
    for before, after in zip(cuts, cuts[1:]):
        if after[0] < before[1] - 1e-6 or after[1] < after[0] or before[1] < before[0]:
            raise ValueError("偏移剖面線必須沿著第一段的方向依序前進，不可回頭")
    if cuts and cuts[0][1] < cuts[0][0]:
        raise ValueError("偏移剖面線必須沿著第一段的方向依序前進，不可回頭")
    big = float("inf")
    steps: list[tuple[float, float, float]] = []
    for i, (s0, s1, offset) in enumerate(cuts):
        steps.append((-big if i == 0 else s0, big if i == len(cuts) - 1 else s1, offset))
    return steps


def aux_directions(aux: dict[str, Any]) -> tuple[Vec2, Vec2]:
    """``(d, p)`` of an auxiliary view: the unit direction of the picked edge and the unit direction (in the parent view)
    towards the side the new view is placed on, perpendicular to the edge."""
    (x1, y1), (x2, y2) = aux["p1"], aux["p2"]
    length = math.hypot(x2 - x1, y2 - y1) or 1.0
    d = ((x2 - x1) / length, (y2 - y1) / length)
    p = (-d[1], d[0])
    return (d, (-p[0], -p[1])) if aux.get("flip") else (d, p)


def auxiliary_frame(parent: Frame, aux: dict[str, Any], projection: str) -> Frame:
    """The frame of a 輔助視圖: looks perpendicular to the picked edge (inside the parent's view plane). The view is seen
    from the side it is placed on (third angle) or from the opposite side (first angle).

    By default the view is drawn *tilted*: its picture is the true-shape view turned about its centre by the angle of the
    reference edge in the parent view, so the edge keeps its slant and the parent arrow runs along the picture's vertical axis
    (projection lines are perpendicular to the edge). With ``aux["horizontal"]`` (旋轉到水平) the picture is turned back so
    that the edge is horizontal; drawings saved before the option existed have no key and stay horizontal."""
    d, p = aux_directions(aux)
    eye2 = p if projection == "third" else (-p[0], -p[1])
    sign = 1.0 if (eye2[0] * -d[1] + eye2[1] * d[0]) > 0 else -1.0  # eye relative to the left normal of the edge
    eye = parent.direction_to_world(eye2)
    if aux.get("horizontal", True):
        up = tuple(-sign * c for c in parent.eye)
        return frame_for(eye, up)  # type: ignore[arg-type]
    theta = math.atan2(d[1], d[0])
    side = 1.0 if (p[0] * -d[1] + p[1] * d[0]) > 0 else -1.0  # is the view placed on the left of the edge?
    sigma = -side if projection == "third" else side  # the parent's depth axis runs towards (first) or away from (third) the new view
    d_world = parent.direction_to_world(d)
    up = tuple(math.sin(theta) * d_world[k] + sigma * math.cos(theta) * parent.eye[k] for k in range(3))
    return frame_for(eye, up)  # type: ignore[arg-type]


def aligned_section_points(section: dict[str, Any]) -> tuple[Vec2, Vec2, Vec2]:
    """``(p1, center, p2)`` of a three-point aligned section: the first cut runs ``p1`` to the centre, the second from there to ``p2``."""
    path = section_path(section)
    if len(path) != 3:
        raise ValueError("這個函式只處理三個點的對齊剖面；多個點請用 section_path")
    return path[0], path[1], path[2]


def aligned_frame(parent: Frame, section: dict[str, Any]) -> Frame:
    """The frame of an aligned section: looks along the first cut's arrow, the rotation axis (the parent's eye) is up."""
    ax, ay = section_arrow(section)
    arrow = parent.direction_to_world((ax, ay))
    return frame_for((-arrow[0], -arrow[1], -arrow[2]), parent.eye)


def section_frame(parent: Frame, section: dict[str, Any]) -> Frame:
    if section.get("aligned"):
        return aligned_frame(parent, section)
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
    if kind in ("model", "harness", "flat"):
        return orientation_frame(view.get("orientation", "front"))
    parent = item_by_id(drawing, "views", view["parent"])
    parent_frame = resolve_frame(drawing, parent)
    if kind == "projected":
        return projected_frame(parent_frame, view["direction"], drawing.get("projection", "first"))
    if kind == "section":
        return section_frame(parent_frame, view["section"])
    if kind == "auxiliary":
        return auxiliary_frame(parent_frame, view["aux"], drawing.get("projection", "first"))
    return parent_frame  # detail
