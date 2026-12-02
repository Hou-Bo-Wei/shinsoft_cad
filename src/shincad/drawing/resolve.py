"""Bring dimensions and centre marks up to date with the model (重新吸附) when a sheet is rendered.

Nothing here writes to the document: the stored coordinates stay as the *baseline* of the last attachment, and the
effective dimension is derived from the current model each time. A dimension follows its geometry by the displacement
of its points since the baseline (so its dimension line keeps the same distance from the geometry); when the geometry
cannot be found any more the dimension is returned as it was stored, flagged 懸置 (dangling) with a message.
"""

from __future__ import annotations

from typing import Any

from shincad.drawing.anchors import Dangling, resolve_attach
from shincad.drawing.model import resolve_frame
from shincad.drawing.model_items import fresh_items, ref_key
from shincad.drawing.source import ModelSource
from shincad.drawing.views import view_source

__all__ = ["DANGLING_MODEL", "resolve_dimension", "resolve_mark"]

DANGLING_MODEL = "對應的模型特徵或草圖尺寸已不存在（被刪除、抑制或重建失敗）；請刪除這個尺寸，或重新匯入模型項目"


def _shifted(placement: list[float], old: list[list[float]], new: list[list[float]]) -> list[float]:
    count = min(len(old), len(new))
    if count == 0:
        return list(placement)
    dx = sum(new[i][0] - old[i][0] for i in range(count)) / count
    dy = sum(new[i][1] - old[i][1] for i in range(count)) / count
    return [placement[0] + dx, placement[1] + dy]


def resolve_dimension(
    drawing: dict[str, Any], dim: dict[str, Any], view: dict[str, Any], source: ModelSource
) -> tuple[dict[str, Any], str]:
    """``(dimension to draw, dangling message)``; the message is empty when the dimension is live (or never attached)."""
    ref = dim.get("ref")
    if dim.get("source") == "model" and isinstance(ref, dict) and "feature" in ref:
        if source.part is None:
            return dim, ""
        item = fresh_items(drawing, view, source).get(ref_key(ref))
        if item is None:
            return dim, DANGLING_MODEL
        eff = {**dim, "type": item["type"], "pts": item["pts"]}
        for key in ("radius", "lines"):
            if item.get(key) is None:
                eff.pop(key, None)
            else:
                eff[key] = item[key]
        eff["placement"] = _shifted(dim["placement"], dim["pts"], item["pts"])
        return eff, ""
    attach = dim.get("attach")
    if not attach:
        return dim, ""
    try:
        pts, radius = resolve_attach(view_source(drawing, view, source), resolve_frame(drawing, view), attach)
    except Dangling as exc:
        return dim, str(exc)
    eff = {**dim, "pts": [list(p) for p in pts]}
    if radius is not None:
        eff["radius"] = radius
    eff["placement"] = _shifted(dim["placement"], dim["pts"], eff["pts"])
    return eff, ""


def resolve_mark(drawing: dict[str, Any], mark: dict[str, Any], view: dict[str, Any], source: ModelSource) -> tuple[dict[str, Any], str]:
    attach = mark.get("attach")
    if not attach or mark.get("kind") != "center_mark":
        return mark, ""
    try:
        pts, radius = resolve_attach(view_source(drawing, view, source), resolve_frame(drawing, view), attach)
    except Dangling as exc:
        return mark, str(exc)
    eff = {**mark, "center": list(pts[0])}
    if radius is not None:
        eff["radius"] = radius
    return eff, ""
