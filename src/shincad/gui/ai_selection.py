"""The 3D / tree selection as text for the modeling assistant.

Each pick becomes a short description plus the same persistent ``reference`` a feature form would
store, so the model can paste it into a feature's reference parameter (e.g. the edges of a fillet).
Runs on the GUI thread (the assistant calls it through its executor when a request starts).
"""

from __future__ import annotations

import json
from typing import Any

from shincad.gui.selection import Pick, SelectionModel, reference_from_pick
from shincad.kernel import topology

MAX_PICKS = 12
_SURFACES = {"plane": "平面", "cylinder": "圓柱面", "cone": "圓錐面", "sphere": "球面", "torus": "環面", "bspline": "曲面"}
_CURVES = {"line": "直線邊", "circle": "圓形邊", "ellipse": "橢圓邊", "bspline": "曲線邊"}
_DECIMALS = 3


def _round(value: Any) -> Any:
    if isinstance(value, float):
        rounded = round(value, _DECIMALS)
        return 0.0 if rounded == 0 else rounded
    if isinstance(value, (list, tuple)):
        return [_round(item) for item in value]
    if isinstance(value, dict):
        return {key: _round(item) for key, item in value.items()}
    return value


def _describe_topology(pick: Pick, shape: Any) -> str:
    try:
        if pick.kind == "face":
            info = topology.list_faces(shape)[pick.index]
            text = f"{_SURFACES.get(info.surface_type, info.surface_type)}，面積 {info.area:.1f} mm²，中心 {_round(list(info.center))}"
            if info.normal is not None:
                text += f"，法向 {_round(list(info.normal))}"
            if info.radius is not None:
                text += f"，半徑 {info.radius:.3f}"
            return text
        if pick.kind == "edge":
            info = topology.list_edges(shape)[pick.index]
            text = f"{_CURVES.get(info.curve_type, info.curve_type)}，長度 {info.length:.3f} mm，中點 {_round(list(info.center))}"
            if info.radius is not None:
                text += f"，半徑 {info.radius:.3f}"
            return text
    except (IndexError, ValueError):
        pass
    return "頂點" if pick.kind == "vertex" else pick.kind


def _feature_entry(controller: Any, pick: Pick) -> dict[str, Any]:
    entry: dict[str, Any] = {"kind": pick.kind, "feature_id": pick.key}
    part = controller.part
    feature = next((f for f in part.features if f.id == pick.key), None) if part is not None else None
    if feature is not None:
        entry["name"] = feature.name
        entry["type"] = feature.type
    return entry


def selection_entries(controller: Any, selection: SelectionModel) -> list[dict[str, Any]]:
    shape = controller.display_shape
    entries: list[dict[str, Any]] = []
    for pick in selection.items()[:MAX_PICKS]:
        if pick.is_topology:
            entry: dict[str, Any] = {"kind": pick.kind, "description": _describe_topology(pick, shape)}
            reference = reference_from_pick(pick, shape)
            if reference is not None:
                entry["reference"] = _round(reference)
        elif pick.kind == "origin":
            entry = {"kind": "origin", "description": "原點"}
        elif pick.kind == "datum_plane":
            entry = {"kind": pick.kind, "name": pick.key, "reference": reference_from_pick(pick, shape)}
        else:
            entry = _feature_entry(controller, pick)
            reference = reference_from_pick(pick, shape)
            if reference is not None:
                entry["reference"] = reference
        entries.append(entry)
    return entries


def selection_text(controller: Any, selection: SelectionModel) -> str | None:
    """Compact JSON of the current selection, or None when nothing is selected."""
    entries = selection_entries(controller, selection)
    if not entries:
        return None
    extra = len(selection) - len(entries)
    payload: dict[str, Any] = {"selected": entries}
    if extra > 0:
        payload["more_not_shown"] = extra
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
