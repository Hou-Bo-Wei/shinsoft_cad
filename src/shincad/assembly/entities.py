"""Turn a persistent mate reference into solver geometry (in the component's own coordinates)."""

from __future__ import annotations

from collections.abc import Sequence

import cadquery

from shincad.assembly.library import PartDatum
from shincad.assembly.model import FEATURE_KINDS, MateRef
from shincad.assembly.solver import Entity
from shincad.kernel import references as refs
from shincad.kernel.errors import KernelError
from shincad.kernel.topology import list_edges, list_faces

__all__ = ["MateReferenceError", "describe_ref", "edge_polyline", "entity_from_ref", "make_ref"]

_KIND_TEXT = {"face": "面", "edge": "邊", "vertex": "頂點"}


class MateReferenceError(Exception):
    """A mate reference cannot be turned into geometry; the message is user-facing (zh-TW)."""


def entity_from_ref(
    ref: MateRef, shape: cadquery.Shape | None, datums: Sequence[PartDatum] | None = None
) -> Entity | None:
    """Geometry of ``ref`` (``None`` for a whole-component reference, which carries none).

    ``datums`` are the reference planes/axes of the component's part (needed for ``ref_plane``/``ref_axis``).
    """
    if ref.kind == "component":
        return None
    if ref.kind in FEATURE_KINDS:
        return _datum_entity(ref, datums)
    if ref.kind == "origin":
        return Entity("point", (0.0, 0.0, 0.0))
    if ref.kind == "plane":
        frame = refs.standard_plane_frame(ref.name)
        return Entity("plane", frame.origin, frame.normal)
    if shape is None:
        raise MateReferenceError("零組件沒有可用的實體（零件檔遺失或尚未建構）")
    try:
        if ref.kind == "face":
            return _face_entity(shape, refs.resolve_face_reference(shape, ref.selector))
        if ref.kind == "edge":
            return _edge_entity(shape, refs.resolve_edge_reference(shape, ref.selector))
        index = refs.resolve_vertex_reference(shape, ref.selector)
        vertex = shape.Vertices()[index]
        return Entity("point", (vertex.X, vertex.Y, vertex.Z))
    except (KernelError, IndexError) as exc:
        raise MateReferenceError(str(exc)) from None


def _datum_entity(ref: MateRef, datums: Sequence[PartDatum] | None) -> Entity:
    wanted = "plane" if ref.kind == "ref_plane" else "axis"
    label = "基準面" if wanted == "plane" else "基準軸"
    datum = next((d for d in datums or () if d.id == ref.feature and d.kind == wanted), None)
    if datum is None:
        shown = f"「{ref.name}」" if ref.name else ""
        raise MateReferenceError(f"零件裡找不到{label}{shown}（可能已被刪除、抑制或改了類型）")
    if wanted == "plane":
        return Entity("plane", datum.origin, datum.normal)
    return Entity("line", datum.origin, datum.x_dir)


def _face_entity(shape: cadquery.Shape, index: int) -> Entity:
    info = list_faces(shape)[index]
    if info.surface_type == "plane" and info.normal is not None:
        return Entity("plane", info.center, info.normal)
    if info.surface_type in ("cylinder", "cone"):
        point, direction = refs.face_axis_line(shape, index)
        return Entity("line", point, direction, info.radius)
    if info.surface_type == "sphere":
        from OCP.BRepAdaptor import BRepAdaptor_Surface

        center = BRepAdaptor_Surface(shape.Faces()[index].wrapped, True).Sphere().Location()
        return Entity("point", (center.X(), center.Y(), center.Z()), None, info.radius)
    raise MateReferenceError(f"不支援的面類型「{info.surface_type}」（結合只能選平面、圓柱面、圓錐面或球面）")


def _edge_entity(shape: cadquery.Shape, index: int) -> Entity:
    info = list_edges(shape)[index]
    if info.curve_type == "line" and info.direction is not None:
        return Entity("line", info.start, info.direction)
    if info.curve_type == "circle":
        edge = shape.Edges()[index]
        center, normal = edge.arcCenter(), edge.normal()
        return Entity("line", (center.x, center.y, center.z), (normal.x, normal.y, normal.z), info.radius, circle=True)
    raise MateReferenceError(f"不支援的邊類型「{info.curve_type}」（結合只能選直線或圓形的邊）")


def make_ref(
    shape: cadquery.Shape | None, component: str | None, spec: dict, datums: Sequence[PartDatum] | None = None
) -> MateRef:
    """Build a persistent reference from an AI/GUI description.

    ``spec``: ``{"kind": "face", "index": 3}`` (index into the part's current faces),
    ``{"kind": "edge", "index": 5}``, ``{"kind": "vertex", "index": 0}``, ``{"kind": "plane",
    "name": "top"}``, ``{"kind": "origin"}`` or ``{"kind": "component"}``; a ready-made
    ``"selector"`` instead of ``"index"`` is kept as is. ``{"kind": "ref_plane"|"ref_axis", "feature":
    <id or name>}`` names a reference plane / axis feature of the part (``datums`` lists them).
    """
    kind = spec.get("kind")
    if kind in FEATURE_KINDS:
        wanted = "plane" if kind == "ref_plane" else "axis"
        key = spec.get("feature", spec.get("name", ""))
        pool = [d for d in datums or () if d.kind == wanted]
        match = next((d for d in pool if d.id == key), None) or next((d for d in pool if d.name == key), None)
        if match is None:
            have = "、".join(f"{d.name}（{d.id}）" for d in pool) or "（沒有）"
            raise MateReferenceError(
                f"零件裡找不到{'基準面' if wanted == 'plane' else '基準軸'} {key!r}；可用：{have}"
            )
        return MateRef(kind, component, name=match.name, feature=match.id)
    if kind in ("origin", "component"):
        return MateRef(kind, component)
    if kind == "curve":
        name = spec.get("name") or spec.get("curve") or ""
        if not name:
            raise MateReferenceError("曲線參考需要 name（組合件曲線的 id 或名稱）")
        return MateRef("curve", None, name=str(name))
    if kind == "plane":
        name = spec.get("name", "")
        if name not in ("top", "front", "right"):
            raise MateReferenceError("基準面名稱必須是 top、front 或 right")
        return MateRef("plane", component, name=name)
    if kind not in _KIND_TEXT:
        raise MateReferenceError(f"結合參考的種類 {kind!r} 不正確")
    selector = spec.get("selector")
    if selector is None:
        if shape is None:
            raise MateReferenceError("零組件沒有可用的實體，無法選取面、邊或頂點")
        index = spec.get("index")
        if isinstance(index, bool) or not isinstance(index, int):
            raise MateReferenceError(f"{_KIND_TEXT[kind]}參考需要整數的 index（零件目前的{_KIND_TEXT[kind]}編號）")
        try:
            if kind == "face":
                selector = refs.face_reference(shape, index)
            elif kind == "edge":
                selector = refs.edge_reference(shape, index)
            else:
                selector = refs.vertex_reference(shape, index)
        except KernelError as exc:
            raise MateReferenceError(str(exc)) from None
    return MateRef(kind, component, selector=selector)


def describe_ref(ref: MateRef, component_name: str | None = None) -> str:
    """Short zh-TW label such as 「plate-1 的面」."""
    owner = f"{component_name} 的" if component_name else ""
    if ref.kind == "plane":
        names = {"top": "上視基準面", "front": "前視基準面", "right": "右視基準面"}
        return f"{owner}{names[ref.name]}"
    if ref.kind in FEATURE_KINDS:
        return f"{owner}{ref.name or ('基準面' if ref.kind == 'ref_plane' else '基準軸')}"
    if ref.kind == "curve":
        return f"組合件曲線 {ref.name}"
    labels = {"face": "面", "edge": "邊", "vertex": "頂點", "origin": "原點", "component": "零組件"}
    if component_name is None and ref.kind == "origin":
        return "組合件原點"
    return f"{owner}{labels[ref.kind]}"


def edge_polyline(shape: cadquery.Shape, index: int, step: float = 1.0) -> "np.ndarray":
    """The edge ``index`` of ``shape`` as a polyline (N, 3) in the part's own coordinates, for the 路徑 mate."""
    import numpy as np

    edge = shape.Edges()[index]
    if edge.geomType() == "LINE":
        ts = [0.0, 1.0]
    else:
        samples = min(max(int(edge.Length() / step) + 1, 24), 600)
        ts = [i / samples for i in range(samples + 1)]
    points = [edge.positionAt(t) for t in ts]
    return np.array([[p.x, p.y, p.z] for p in points], dtype=float)
