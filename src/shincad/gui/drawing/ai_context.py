"""The drawing window's state as text for the assistant (current sheet, active tool and the selected sheet items)."""

from __future__ import annotations

import json
from typing import Any

from shincad.drawing.annotate import dim_text
from shincad.drawing.model import item_by_id

_KINDS = {"view": "views", "dim": "dimensions", "mark": "marks", "note": "notes", "balloon": "balloons", "table": "tables", "anno": "annotations"}


def selection_text(controller: Any, sheet_id: str, selected: set[str], tool_title: str = "") -> str | None:
    """JSON about what the user is looking at: the current sheet, the active tool and the selected items; None if nothing."""
    drawing = controller.drawing
    entries: list[dict[str, Any]] = []
    for owner in sorted(selected):
        kind, _, item_id = owner.partition(":")
        entry: dict[str, Any] = {"kind": kind, "id": item_id}
        try:
            item = item_by_id(drawing, _KINDS[kind], item_id)
        except (KeyError, ValueError):
            entries.append(entry)
            continue
        if kind == "view":
            entry.update({"name": item.get("name"), "view_kind": item.get("kind"), "orientation": item.get("orientation"), "position": item.get("position"), "scale": item.get("scale")})
        elif kind == "dim":
            entry.update({"dim_type": item.get("type"), "view": item.get("view"), "text": dim_text(item) if item.get("pts") is not None else ""})
        elif kind in ("mark", "balloon", "anno"):
            entry["view"] = item.get("view")
            if kind == "anno":
                entry["anno_kind"] = item.get("kind")
        entries.append(entry)
    if not entries:
        return None
    info: dict[str, Any] = {"sheet_id": sheet_id, "selected": entries[:30]}
    if tool_title:
        info["tool"] = tool_title
    return json.dumps(info, ensure_ascii=False)
