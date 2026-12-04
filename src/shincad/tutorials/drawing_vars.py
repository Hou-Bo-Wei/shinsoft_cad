"""Demo variables of a drawing document (no Qt): ids of the views and tables a learner may have made by hand or by demo.

A demo can say ``"${view_top}"`` whether the learner pressed 標準三視圖 or the demo did. A name is left out when there is no such
view yet, and the runner then reports 「示範用到還沒有的變數」.
"""

from __future__ import annotations

from typing import Any

__all__ = ["drawing_variables"]


def _first(items: list[dict[str, Any]], match) -> str | None:  # type: ignore[no-untyped-def]
    return next((item["id"] for item in items if match(item)), None)


def drawing_variables(drawing: dict[str, Any]) -> dict[str, str]:
    """``view_front``, ``view_top``, ``view_right``, ``view_iso``, ``view_section``, ``view_detail``, ``view_aux`` and
    ``table_bom`` / ``table_revision`` (the first of each that exists), ``balloon_owner`` (``"balloon:<id>"`` of the first balloon)
    and ``layer_first`` (the name of the first layer)."""
    views = drawing.get("views", [])
    found: dict[str, str | None] = {}
    front = _first(views, lambda v: v.get("kind") == "model" and v.get("orientation") == "front")
    found["view_front"] = front
    first_angle = drawing.get("projection", "first") == "first"
    found["view_top"] = _first(views, lambda v: v.get("kind") == "projected" and v.get("parent") == front
                               and v.get("direction") == ("down" if first_angle else "up"))
    found["view_right"] = _first(views, lambda v: v.get("kind") == "projected" and v.get("parent") == front
                                 and v.get("direction") == ("left" if first_angle else "right"))
    found["view_iso"] = _first(views, lambda v: v.get("kind") == "model" and v.get("orientation") == "iso")
    found["view_section"] = _first(views, lambda v: v.get("kind") == "section")
    found["view_detail"] = _first(views, lambda v: v.get("kind") == "detail")
    found["view_aux"] = _first(views, lambda v: v.get("kind") == "auxiliary")
    tables = drawing.get("tables", [])
    found["table_bom"] = _first(tables, lambda t: t.get("kind", "bom") == "bom")
    found["table_revision"] = _first(tables, lambda t: t.get("kind") == "revision")
    balloon = _first(drawing.get("balloons", []), lambda b: True)
    found["balloon_owner"] = f"balloon:{balloon}" if balloon else None
    layers = drawing.get("layers", [])
    found["layer_first"] = layers[0]["name"] if layers else None
    return {name: value for name, value in found.items() if value}
