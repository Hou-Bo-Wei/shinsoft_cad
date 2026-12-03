"""外部參考 to another component of an assembly (in-context editing).

While a part is edited in an assembly, a sketch can reference an edge, a vertex or a circle centre of *another*
component. Such a source (``{"type": "asm_ref", ...}``, see ``assembly.ext_refs``) carries the geometry as it is in
the coordinates of this part (``geom``), so the part rebuilds without the assembly; the assembly rewrites ``geom``
whenever the referenced component moves or changes. ``locked`` stops the updates, ``broken`` marks a reference whose
source can no longer be found (the last known geometry stays).

``geom``: ``{"t": "point", "p": [x, y, z]}``, ``{"t": "line", "a": [..], "b": [..]}``,
``{"t": "circle", "c": [..], "n": [..], "r": r}`` or ``{"t": "arc", "s": [..], "m": [..], "e": [..]}``.
"""

from __future__ import annotations

from typing import Any

import cadquery

from shincad.sketch.external import ExternalReferenceError, Geometry, _edge_geometry
from shincad.sketch.plane import SketchPlane

__all__ = ["GEOM_TYPES", "describe", "edge_of", "resolve_asm_ref"]

GEOM_TYPES = ("point", "line", "circle", "arc")


def _v(p: Any) -> cadquery.Vector:
    return cadquery.Vector(float(p[0]), float(p[1]), float(p[2]))


def edge_of(geom: dict) -> cadquery.Edge:
    """The model edge a ``line`` / ``circle`` / ``arc`` geometry describes."""
    kind = geom.get("t")
    try:
        if kind == "line":
            return cadquery.Edge.makeLine(_v(geom["a"]), _v(geom["b"]))
        if kind == "circle":
            return cadquery.Edge.makeCircle(float(geom["r"]), _v(geom["c"]), _v(geom["n"]))
        if kind == "arc":
            return cadquery.Edge.makeThreePointArc(_v(geom["s"]), _v(geom["m"]), _v(geom["e"]))
    except Exception as exc:  # noqa: BLE001  (a malformed record is a dangling reference, not a crash)
        raise ExternalReferenceError(f"其他零組件的外部參考幾何無效：{exc}") from None
    raise ExternalReferenceError(f"外部參考的幾何類型 {kind!r} 不正確")


def resolve_asm_ref(source: dict, plane: SketchPlane) -> Geometry:
    """The cached geometry of an ``asm_ref`` source projected onto the sketch plane."""
    geom = source.get("geom")
    if not isinstance(geom, dict):
        raise ExternalReferenceError("其他零組件的外部參考沒有幾何")
    if geom.get("t") == "point":
        return ("point", plane.to_2d(tuple(float(c) for c in geom["p"])))  # type: ignore[arg-type]
    return _edge_geometry(plane, edge_of(geom))


def describe(source: dict) -> str:
    what = {"edge": "邊線", "vertex": "頂點", "edge_center": "圓心"}.get(str(source.get("local")), "幾何")
    state = "（已鎖定）" if source.get("locked") else "（已中斷：來源找不到）" if source.get("broken") else ""
    return f"零組件「{source.get('component_name') or source.get('component')}」的{what}{state}"
