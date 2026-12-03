"""Checks about assemblies (組合件) and drawings (工程圖): they read only the document, so they run without a window."""

from __future__ import annotations

from typing import Any

from shincad.tutorials.checks import register_check
from shincad.tutorials.host import TutorialHost
from shincad.tutorials.model import compare_count


def _assembly(host: TutorialHost):  # type: ignore[no-untyped-def]
    from shincad.assembly.model import get_assembly

    return get_assembly(host.document)


@register_check(
    "component_count", "組合件的零組件數量（不含被抑制的）。", {"count": "count 數量，例如 '>=2'"}, kinds=("assembly",)
)
def _component_count(host: TutorialHost, count: Any) -> bool:
    return compare_count(len([c for c in _assembly(host).components if not c.suppressed]), count)


@register_check(
    "component_fixed", "組合件裡有固定（不能移動）的零組件。", {"count?": "count 數量，預設 >=1"}, kinds=("assembly",)
)
def _component_fixed(host: TutorialHost, count: Any = ">=1") -> bool:
    return compare_count(len([c for c in _assembly(host).components if c.fixed and not c.suppressed]), count)


@register_check(
    "mate_exists", "組合件有這種配合（type: coincident、concentric、parallel、distance、angle ...；省略＝任何配合）。",
    {"type?": "str 配合種類", "count?": "count 數量，預設 >=1"}, kinds=("assembly",),
)
def _mate_exists(host: TutorialHost, type: str | None = None, count: Any = ">=1") -> bool:  # noqa: A002
    mates = [m for m in _assembly(host).mates if not m.suppressed and (type is None or m.type == type)]
    return compare_count(len(mates), count)


def _drawing(host: TutorialHost) -> dict:
    from shincad.drawing.model import get_drawing

    return get_drawing(host.document)


@register_check(
    "drawing_view_count", "工程圖的視圖數量（所有圖頁）。", {"count": "count 數量，例如 '>=3'"}, kinds=("drawing",)
)
def _drawing_view_count(host: TutorialHost, count: Any) -> bool:
    return compare_count(len(_drawing(host)["views"]), count)


@register_check(
    "drawing_dimension_count", "工程圖的尺寸數量。", {"count": "count 數量，例如 '>=3'"}, kinds=("drawing",)
)
def _drawing_dimension_count(host: TutorialHost, count: Any) -> bool:
    return compare_count(len(_drawing(host)["dimensions"]), count)


@register_check(
    "drawing_item_count",
    "工程圖某一類項目的數量：collection 是 sheets、views、dimensions、marks（中心符號／中心線）、notes、balloons、tables、annotations。",
    {"collection": "str 項目類別", "count": "count 數量"}, kinds=("drawing",),
)
def _drawing_item_count(host: TutorialHost, collection: str, count: Any) -> bool:
    drawing = _drawing(host)
    if collection not in drawing or not isinstance(drawing[collection], list):
        raise ValueError(f"unknown drawing collection {collection!r}")
    return compare_count(len(drawing[collection]), count)
