"""The assembly window's selection as text for the assistant (components and picked faces/edges/vertices)."""

from __future__ import annotations

import json
from typing import Any

from shincad.assembly.library import library
from shincad.gui.ai_selection import MAX_PICKS, _describe_topology
from shincad.gui.assembly.controller import AssemblyController
from shincad.gui.selection import SelectionModel


def selection_text(controller: AssemblyController, selection: SelectionModel) -> str | None:
    """JSON list of the selected items, or None when nothing is selected."""
    picks = selection.items()
    if not picks:
        return None
    assembly = controller.assembly
    names = {c.id: c for c in assembly.components}
    entries: list[dict[str, Any]] = []
    for pick in picks[:MAX_PICKS]:
        component = names.get(pick.key)
        if component is None:
            entries.append({"kind": pick.kind, "key": pick.key})
            continue
        entry: dict[str, Any] = {"kind": pick.kind, "component_id": component.id, "component": component.name}
        if pick.is_topology:
            entry["index"] = pick.index
            shape, _ = library.load(component.part_path)
            if shape is not None:
                entry["description"] = _describe_topology(pick, shape)
        entries.append(entry)
    text = json.dumps(entries, ensure_ascii=False)
    if len(picks) > MAX_PICKS:
        text += f"\n（另外還有 {len(picks) - MAX_PICKS} 個選取項目未列出）"
    return text
