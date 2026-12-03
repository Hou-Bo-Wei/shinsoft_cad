"""Drawing primitives: what the sheet renderer produces and the Qt scene, the DXF writer and the tests consume.

All coordinates are paper millimetres (origin at the sheet's lower-left corner, y up).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

Vec2 = tuple[float, float]

__all__ = ["DimEntity", "LAYERS", "Prim", "SheetRender", "arrow_head", "arc", "circle", "line", "poly", "solid", "text", "text_width"]

#: Layer name -> (zh-TW label, AutoCAD colour index). The DXF writer and the Qt scene both use these.
LAYERS = {
    "BORDER": ("圖框", 7),
    "VISIBLE": ("可見線", 7),
    "HIDDEN": ("隱藏線", 8),
    "CENTER": ("中心線", 1),
    "DIMENSIONS": ("尺寸", 3),
    "HATCH": ("剖面線", 5),
    "TEXT": ("文字", 2),
    "TABLE": ("表格", 7),
    "DANGLING": ("懸置尺寸", 52),  # 懸置: the geometry a dimension was attached to is gone (olive)
}


@dataclass(frozen=True)
class Prim:
    layer: str
    #: line | poly | circle | arc | text | solid | fill (``pts`` = triangles, ``text`` = "#rrggbb") | image (``pts`` = two corners, ``text`` = key in ``SheetRender.images``)
    kind: str
    pts: tuple[Vec2, ...] = ()
    r: float = 0.0
    a0: float = 0.0
    a1: float = 0.0
    text: str = ""
    height: float = 3.5
    rotation: float = 0.0
    anchor: str = "bl"  # vertical (b, m, t) + horizontal (l, c, r)
    style: str = "continuous"  # continuous | dashed | center
    width: float = 0.25
    owner: str = ""
    closed: bool = False
    #: The view this primitive belongs to (it moves with it), "" for sheet-level items.
    group: str = ""


@dataclass(frozen=True)
class DimEntity:
    """A dimension as its definition (paper mm), for the DXF writer: ``DIMENSION`` entities instead of loose lines.

    ``kind``: ``linear`` (``angle`` 0 or 90 degrees, ``pts`` the two measured points, ``base`` a point of the dimension
    line), ``aligned`` (``offset`` of the dimension line, left of the pts direction), ``radius`` / ``diameter``
    (``pts[0]`` centre, ``radius``, ``angle`` towards the text), ``angular`` (``pts`` vertex and the two arm points in
    counter-clockwise order, ``base`` a point on the arc) or ``callout`` (``pts`` tip, shoulder start and shoulder end,
    ``lines`` the text). ``text`` replaces the measured text (``<>`` = the measurement); ``scale`` is the view scale
    (paper = model x scale), so the CAD tool shows the model value.
    """

    kind: str
    owner: str
    layer: str = "DIMENSIONS"
    pts: tuple[Vec2, ...] = ()
    base: Vec2 = (0.0, 0.0)
    angle: float = 0.0
    offset: float = 0.0
    radius: float = 0.0
    text: str = ""
    lines: tuple[str, ...] = ()
    scale: float = 1.0


def line(layer: str, a: Vec2, b: Vec2, *, style: str = "continuous", width: float = 0.25, owner: str = "") -> Prim:
    return Prim(layer, "line", (a, b), style=style, width=width, owner=owner)


def poly(layer: str, pts, *, closed: bool = False, style: str = "continuous", width: float = 0.25, owner: str = "") -> Prim:  # type: ignore[no-untyped-def]
    return Prim(layer, "poly", tuple(pts), style=style, width=width, owner=owner, closed=closed)


def circle(layer: str, c: Vec2, r: float, *, style: str = "continuous", width: float = 0.25, owner: str = "") -> Prim:
    return Prim(layer, "circle", (c,), r=r, style=style, width=width, owner=owner)


def arc(layer: str, c: Vec2, r: float, a0: float, a1: float, *, style: str = "continuous", width: float = 0.25, owner: str = "") -> Prim:
    return Prim(layer, "arc", (c,), r=r, a0=a0, a1=a1, style=style, width=width, owner=owner)


def solid(layer: str, pts, *, owner: str = "") -> Prim:  # type: ignore[no-untyped-def]
    return Prim(layer, "solid", tuple(pts), owner=owner)


def text(
    layer: str, pos: Vec2, content: str, *, height: float = 3.5, rotation: float = 0.0, anchor: str = "bl", owner: str = ""
) -> Prim:
    return Prim(layer, "text", (pos,), text=content, height=height, rotation=rotation, anchor=anchor, owner=owner)


def text_width(content: str, height: float) -> float:
    """Approximate width of ``content`` (Latin about 0.6 of the height per character, CJK a full height)."""
    return sum(height * (1.0 if ord(ch) > 0x2E80 else 0.62) for ch in content)


def arrow_head(tip: Vec2, direction: Vec2, length: float = 3.0, half_width: float = 0.6, *, layer: str = "DIMENSIONS", owner: str = "") -> Prim:
    """Filled arrow head whose point is at ``tip`` and that points along ``direction`` (towards the tip)."""
    n = math.hypot(*direction) or 1.0
    ux, uy = direction[0] / n, direction[1] / n
    bx, by = tip[0] - ux * length, tip[1] - uy * length
    return solid(layer, [tip, (bx - uy * half_width, by + ux * half_width), (bx + uy * half_width, by - ux * half_width)], owner=owner)


@dataclass
class SheetRender:
    sheet: dict
    width: float
    height: float
    prims: list[Prim] = field(default_factory=list)
    #: view id -> paper bounding box (x0, y0, x1, y1) of what the view draws.
    view_boxes: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)
    #: Zh-TW problems met while rendering (a view that failed, a missing model ...).
    problems: list[str] = field(default_factory=list)
    #: owner ("dim:dim3") -> zh-TW reason, for dimensions / marks whose model geometry can no longer be found.
    dangling: dict[str, str] = field(default_factory=dict)
    #: The dimensions of the sheet as definitions (the DXF export writes them as DIMENSION entities).
    dim_entities: list[DimEntity] = field(default_factory=list)
    #: The user layers (圖層) of the drawing by name: ``{"color": "#rrggbb", "linetype": ..., "visible": bool, "print": bool}``.
    layers: dict[str, dict] = field(default_factory=dict)
    #: Pictures of the sheet format (logos): key -> (file bytes, display name); ``image`` prims refer to them by key.
    images: dict[str, tuple[bytes, str]] = field(default_factory=dict)

    def by_layer(self) -> dict[str, list[Prim]]:
        out: dict[str, list[Prim]] = {}
        for prim in self.prims:
            out.setdefault(prim.layer, []).append(prim)
        return out
