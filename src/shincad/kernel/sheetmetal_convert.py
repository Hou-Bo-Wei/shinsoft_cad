"""Convert a solid with a constant wall into sheet metal (轉換為鈑金) and unfold / fold bends locally (Wave AJ).

``convert_to_sheet_metal`` takes a shelled, box-like solid: the picked *bend edges* (each is one of the two edges of
a bend: the inner one on the concave side, the outer one on the convex side - the other one is found a sheet
thickness away) get the sheet's bend radius (inner ``R``, outer ``R + T``, so the bend is concentric), and the
picked *rip edges* (corner edges where two walls meet) are cut open with a gap along the bisector plane. The result
can be unfolded by :func:`shincad.kernel.sheetmetal.flat_pattern`; the converter checks that it can.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery as cq
import numpy as np
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

from shincad.kernel.booleans import cut
from shincad.kernel.errors import KernelError
from shincad.kernel.sheetmetal import _box, _cq, _face_normal_at, _unit, _vec, flat_pattern
from shincad.kernel.topology import get_edge, get_face, list_edges, list_faces

__all__ = [
    "EdgePair",
    "auto_bend_edges",
    "auto_rip_edges",
    "convert_to_sheet_metal",
    "pair_edge",
]

_TOL = 1e-4


@dataclass
class EdgePair:
    """The two edges of one bend (or corner) of a sheet: the convex (outer) one and the concave (inner) one."""

    convex: int
    concave: int
    direction: np.ndarray  # along the edges
    outer_point: np.ndarray  # a point of the convex edge
    bisector: np.ndarray  # from the convex edge into the material toward the concave edge
    angle: float  # material wedge angle between the two sheet surfaces, radians (pi/2 for a box corner)


def _edge_faces(shape: cq.Shape, index: int):  # type: ignore[no-untyped-def]
    infos = list_edges(shape)
    if not 0 <= index < len(infos):
        raise KernelError(f"邊編號 {index} 超出範圍")
    info = infos[index]
    if info.curve_type != "line" or len(info.face_indices) != 2:
        raise KernelError("彎折邊／撕裂邊必須是連接兩個平面的直線邊")
    faces = [get_face(shape, i) for i in info.face_indices]
    if any(f.geomType() != "PLANE" for f in faces):
        raise KernelError("彎折邊／撕裂邊必須是連接兩個平面的直線邊（已經是圓弧彎折的邊不能再選）")
    return info, faces


def pair_edge(shape: cq.Shape, edge_index: int, thickness: float) -> EdgePair:
    """Find the partner of ``edge_index`` on the other surface of the sheet (a thickness away)."""
    info, faces = _edge_faces(shape, edge_index)
    p0, p1 = _vec(info.start), _vec(info.end)
    d = _unit(p1 - p0)
    mid = _vec(info.center)
    n1, n2 = (_face_normal_at(f, mid) for f in faces)
    c = float(n1 @ n2)
    if c > 1.0 - 1e-6 or c < -1.0 + 1e-6:
        raise KernelError("所選的邊兩側的面互相平行，不是彎折或轉角")
    probe = mid + (n1 + n2) * thickness * 0.05
    convex = not shape.isInside(_cq(probe))
    delta = -(n1 + n2) * thickness / (1.0 + c)  # n1.delta = n2.delta = -T
    target = mid + delta
    infos = list_edges(shape)
    found = None
    best = None
    for other in infos:
        if other.index == edge_index or other.curve_type != "line" or other.direction is None:
            continue
        if float(np.linalg.norm(np.cross(_vec(other.direction), d))) > 1e-6:
            continue
        rel = _vec(other.center) - target
        off = float(np.linalg.norm(rel - d * float(rel @ d)))
        if off > _TOL * max(1.0, thickness):
            continue
        if len(other.face_indices) != 2:
            continue
        m_other = _vec(other.center)
        m1, m2 = (_face_normal_at(get_face(shape, i), m_other) for i in other.face_indices)
        pairs = {tuple(np.round(n, 4)) for n in (m1, m2)}
        expected = {tuple(np.round(-n1, 4)), tuple(np.round(-n2, 4))}
        if pairs != expected:
            continue
        if best is None or off < best:
            best, found = off, other
    if found is None:
        raise KernelError(
            f"找不到所選的邊在鈑金另一側的對應邊（板厚 {thickness:g} mm）：請確認零件是等厚度的薄殼，且板厚與鈑金參數相同"
        )
    bis = _unit(-(n1 + n2)) if convex else _unit(n1 + n2)
    angle = math.pi - math.acos(max(-1.0, min(1.0, c)))  # wedge angle of the material
    if convex:
        return EdgePair(edge_index, found.index, d, p0.copy(), bis, angle)
    return EdgePair(found.index, edge_index, d, _vec(infos[found.index].start), bis, angle)


def _dedupe(pairs: list[EdgePair]) -> list[EdgePair]:
    seen: set[int] = set()
    out = []
    for pair in pairs:
        if pair.convex in seen:
            continue
        seen.add(pair.convex)
        out.append(pair)
    return out


def auto_bend_edges(shape: cq.Shape, fixed_face: int, thickness: float) -> list[int]:
    """The straight edges of the fixed face that border a planar face (the bends of a box-like sheet)."""
    infos = list_edges(shape)
    faces = list_faces(shape)
    if not 0 <= fixed_face < len(faces) or faces[fixed_face].surface_type != "plane":
        raise KernelError("固定面必須是平面")
    found = []
    for info in infos:
        if fixed_face in info.face_indices and info.curve_type == "line" and len(info.face_indices) == 2:
            other = [i for i in info.face_indices if i != fixed_face][0]
            if faces[other].surface_type == "plane":
                found.append(info.index)
    return found


def auto_rip_edges(shape: cq.Shape, fixed_face: int) -> list[int]:
    """Corner edges where two walls (planes standing on the fixed face) meet."""
    infos = list_edges(shape)
    faces = list_faces(shape)
    nf = _unit(_vec(faces[fixed_face].normal))  # type: ignore[arg-type]
    found = []
    for info in infos:
        if info.curve_type != "line" or len(info.face_indices) != 2 or fixed_face in info.face_indices:
            continue
        pair = [faces[i] for i in info.face_indices]
        if any(f.surface_type != "plane" or f.normal is None for f in pair):
            continue
        if any(abs(float(_unit(_vec(f.normal)) @ nf)) > 0.05 for f in pair):
            continue
        d = _unit(_vec(info.end) - _vec(info.start))
        if abs(float(d @ nf)) < 0.99:
            continue
        found.append(info.index)
    return found


def _fillet(shape: cq.Shape, items: list[tuple[int, float]]) -> cq.Shape:
    maker = BRepFilletAPI_MakeFillet(shape.wrapped)
    for index, radius in items:
        maker.Add(radius, get_edge(shape, index).wrapped)
    try:
        maker.Build()
        ok = maker.IsDone()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"彎折圓角失敗：{exc}") from exc
    if not ok:
        raise KernelError("彎折圓角失敗：OpenCASCADE 無法在所選的邊做出這個半徑的圓角（半徑太大或邊的相接關係太複雜）")
    result = cq.Shape.cast(maker.Shape())
    if not result.isValid() or not result.Solids():
        raise KernelError("彎折圓角的結果無效")
    return result


def convert_to_sheet_metal(  # noqa: PLR0913
    shape: cq.Shape,
    *,
    thickness: float,
    bend_radius: float,
    k_factor: float,
    fixed_face: int,
    bend_edges: list[int] | None = None,
    rip_edges: list[int] | None = None,
    rip_gap: float = 0.1,
    check_flat: bool = True,
) -> cq.Shape:
    """Turn the thin-walled solid ``shape`` into sheet metal.

    ``bend_edges`` / ``rip_edges`` default to :func:`auto_bend_edges` / :func:`auto_rip_edges` of the fixed face.
    ``rip_gap`` is the width of the cut that opens a corner. With ``check_flat`` the result must unfold.
    """
    if shape is None or not shape.Solids():
        raise KernelError("沒有實體可以轉換成鈑金")
    for value, what in ((thickness, "板厚"), (bend_radius, "彎折半徑"), (rip_gap, "撕裂間隙")):
        if not (math.isfinite(value) and value > 0):
            raise KernelError(f"{what}必須是有限的正數，目前為 {value!r}")
    if bend_radius <= 0:
        raise KernelError("轉換成鈑金需要彎折半徑大於 0")
    bends = list(bend_edges) if bend_edges else auto_bend_edges(shape, fixed_face, thickness)
    rips = list(rip_edges) if rip_edges else auto_rip_edges(shape, fixed_face)
    if not bends:
        raise KernelError("沒有彎折邊：請選取要做成彎折的邊（固定面周圍與牆壁相接的邊）")
    bend_pairs = _dedupe([pair_edge(shape, i, thickness) for i in bends])
    rip_pairs = _dedupe([pair_edge(shape, i, thickness) for i in rips])

    items: list[tuple[int, float]] = []
    for pair in bend_pairs:
        items.append((pair.convex, bend_radius + thickness))
        items.append((pair.concave, bend_radius))
    result = _fillet(shape, items)

    big = float(shape.BoundingBox().DiagonalLength) * 2.0 + 10.0
    for pair in rip_pairs:
        half_angle = pair.angle / 2.0
        s_max = (thickness + bend_radius) / max(math.sin(half_angle), 1e-3) + rip_gap
        t = np.cross(pair.direction, pair.bisector)
        t = _unit(t)
        slab = _box(
            pair.outer_point, pair.bisector, t, pair.direction,
            -thickness * 0.1, s_max, -rip_gap / 2.0, rip_gap / 2.0, -big, big,
        )
        try:
            result = cut(result, slab, keep_small_solids=True)
        except KernelError as exc:
            raise KernelError(f"撕裂轉角失敗：{exc}") from exc
    if not result.isValid() or not result.Solids():
        raise KernelError("轉換成鈑金的結果無效")
    if check_flat:
        try:
            flat_pattern(result, thickness, k_factor)
        except KernelError as exc:
            raise KernelError(f"轉換後的零件無法展開：{exc}；請確認每個轉角都有撕裂（rip）並且所有彎折都已選取") from exc
    return result
