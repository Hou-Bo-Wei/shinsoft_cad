"""Checks of the part lessons about features and the open sketch that the basic set (``checks.py``) does not cover (no Qt)."""

from __future__ import annotations

from typing import Any

from shincad.sketch.model import Arc, Circle, Line
from shincad.tutorials.checks import register_check
from shincad.tutorials.host import TutorialHost
from shincad.tutorials.model import compare_count


@register_check(
    "sketch_construction", "開啟的草圖有建構線（含中心線）。", {"count?": "count 數量，預設 >=1"}, kinds=("part",), needs_ui=True
)
def _sketch_construction(host: TutorialHost, count: Any = ">=1") -> bool:
    sketch = host.sketch()
    return sketch is not None and compare_count(len([line for line in sketch.lines if line.construction]), count)


@register_check(
    "sketch_over_defined",
    "開啟的草圖過度定義（限制條件互相衝突，圖元變紅）；over=false 時是草圖開著而且沒有過度定義。",
    {"over?": "bool 預設 true"}, kinds=("part",), needs_ui=True,
)
def _sketch_over_defined(host: TutorialHost, over: bool = True) -> bool:
    from shincad.sketch.errors import SketchError
    from shincad.sketch.solver import solve_sketch

    sketch = host.sketch()
    if sketch is None:
        return False
    try:
        status = solve_sketch(sketch, apply=False).status
    except SketchError:
        status = "failed"
    return (status in ("inconsistent", "over_constrained")) == over


def _extent(sketch) -> tuple[float, float] | None:  # type: ignore[no-untyped-def]
    """Width and height of the sketch's real (non-construction) geometry."""
    xs: list[float] = []
    ys: list[float] = []

    def include(point_id: str) -> None:
        point = sketch.get(point_id)
        xs.append(point.x)
        ys.append(point.y)

    for entity in sketch.entities.values():
        if isinstance(entity, Line) and not entity.construction:
            include(entity.p1)
            include(entity.p2)
        elif isinstance(entity, Circle) and not entity.construction:
            center = sketch.get(entity.center)
            xs += [center.x - entity.radius, center.x + entity.radius]
            ys += [center.y - entity.radius, center.y + entity.radius]
        elif isinstance(entity, Arc) and not entity.construction:
            for point_id in (entity.center, entity.start, entity.end):
                include(point_id)
    if not xs:
        return None
    return max(xs) - min(xs), max(ys) - min(ys)


@register_check(
    "sketch_extent", "開啟的草圖（不含建構線）的外框寬高在範圍內，用來確認多餘的線頭被修剪掉。",
    {"max_width?": "num 最大寬度 mm", "min_width?": "num 最小寬度 mm", "max_height?": "num 最大高度 mm", "min_height?": "num 最小高度 mm"},
    kinds=("part",), needs_ui=True,
)
def _sketch_extent(
    host: TutorialHost, max_width: float | None = None, min_width: float | None = None,
    max_height: float | None = None, min_height: float | None = None,
) -> bool:
    sketch = host.sketch()
    size = _extent(sketch) if sketch is not None else None
    if size is None:
        return False
    width, height = size
    tolerance = 1e-6
    return (
        (max_width is None or width <= max_width + tolerance) and (min_width is None or width >= min_width - tolerance)
        and (max_height is None or height <= max_height + tolerance) and (min_height is None or height >= min_height - tolerance)
    )


@register_check(
    "form_field_set", "開著的表單的欄位已經有值（選了面、邊、草圖、特徵或軸之類的參照）。",
    {"key": "str 欄位名稱"}, kinds=("part",), needs_ui=True,
)
def _form_field_set(host: TutorialHost, key: str) -> bool:
    if host.form() is None:
        return False
    value = host.form_value(key)
    return value is not None and value != [] and value != {} and value != ""


@register_check("part_has_appearance", "零件有指定外觀（顏色或光澤）。", kinds=("part",))
def _part_has_appearance(host: TutorialHost) -> bool:
    return bool(host.document.parts) and bool(host.document.parts[0].appearances)
