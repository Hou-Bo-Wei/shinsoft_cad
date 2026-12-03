"""Edge flange with a custom outline (邊線凸緣的自訂輪廓, Wave AJ).

The flange is the normal edge flange over the width of the profile's lowest points (the bend), and the flat part
of the flange is then trimmed to the profile polygon: everything of the flange outside the polygon (seen face-on,
``s`` along the edge and ``h`` along the flange from the outer virtual sharp) is cut away. ``position`` places the
flange like the plain edge flange does: ``material_inside`` (the outer virtual sharp is on the end face),
``material_outside`` (the flange sits outside the sheet's edge, its inner face on the end face's extension) or
``bend_outside`` (the bend starts right at the edge); the outline always is measured from the outer virtual sharp.
"""

from __future__ import annotations

import math

import cadquery as cq
import numpy as np
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.TopAbs import TopAbs_REVERSED

from shincad.kernel.booleans import cut
from shincad.kernel.errors import KernelError
from shincad.kernel.sheetmetal import FLANGE_POSITIONS, _check_angle, _check_sheet, _cq, _start_offset, _unit, _vec, tangent_length
from shincad.kernel.sheetmetal_ext import _chain, _frames, flange_chain

__all__ = ["face_polygon", "profile_flange"]

_TOL = 1e-6


def face_polygon(face: cq.Face, curve_samples: int = 12) -> list[tuple[float, float, float]]:
    """The outer wire of ``face`` as an ordered polygon of 3D points (arcs and curves are sampled)."""
    explorer = BRepTools_WireExplorer(face.outerWire().wrapped)
    points: list[tuple[float, float, float]] = []
    while explorer.More():
        edge = cq.Edge(explorer.Current())
        if edge.geomType() == "LINE":
            samples = [edge.positionAt(0.0), edge.positionAt(1.0)]
        else:
            samples = [edge.positionAt(i / curve_samples) for i in range(curve_samples + 1)]
        if explorer.Orientation() == TopAbs_REVERSED:
            samples.reverse()
        for p in samples[:-1]:
            points.append((p.x, p.y, p.z))
        explorer.Next()
    if len(points) < 3:
        raise KernelError("輪廓至少需要三個點")
    return points


def profile_flange(  # noqa: PLR0913
    shape: cq.Shape,
    edge_index: int,
    polygon: list[tuple[float, float, float]],
    *,
    thickness: float,
    bend_radius: float,
    angle: float = 90.0,
    flip: bool = False,
    relief_type: str = "rectangular",
    relief_width: float = 0.0,
    position: str = "material_inside",
) -> cq.Shape:
    """Edge flange along ``edge_index`` whose flat part is trimmed to the 3D ``polygon`` (a closed outline)."""
    _check_sheet(thickness, bend_radius)
    _check_angle(angle)
    if position not in FLANGE_POSITIONS:
        raise KernelError(f"未知的凸緣位置 {position!r}（可用：{'、'.join(FLANGE_POSITIONS)}）")
    seg = _chain(_frames(shape, [edge_index], thickness, flip))[0]
    # the outer virtual sharp: on the end face for material_inside, further out for the other two positions
    origin = seg.outer(0.0) + seg.d * (_start_offset(position, thickness, bend_radius, angle) + tangent_length(bend_radius + thickness, angle))
    a = math.radians(angle)
    w = _unit(seg.d * math.cos(a) + seg.u * math.sin(a))
    s_vals, h_vals = [], []
    for p in polygon:
        rel = _vec(p) - origin
        s_vals.append(float(rel @ seg.e))
        h_vals.append(float(rel @ w))
    length_edge = seg.length
    if min(s_vals) < -1e-3 or max(s_vals) > length_edge + 1e-3:
        raise KernelError(f"輪廓超出了鈑金邊的範圍（沿邊 0～{length_edge:g} mm，輪廓 {min(s_vals):.4g}～{max(s_vals):.4g} mm）")
    h_min, h_max = min(h_vals), max(h_vals)
    base = [s for s, h in zip(s_vals, h_vals) if h <= h_min + 1e-6 + 1e-9 * abs(h_min)]
    s0, s1 = max(min(base), 0.0), min(max(base), length_edge)
    if s1 - s0 < _TOL:
        raise KernelError("輪廓的底邊（最靠近鈑金的一邊）沒有寬度，無法決定彎折的寬度")
    t_len = tangent_length(bend_radius + thickness, angle)
    if h_max <= t_len + 1e-3:
        raise KernelError(f"輪廓不夠高：它必須超過彎折（從虛擬交點起 {t_len:.4g} mm）才有平的凸緣")
    flange = flange_chain(
        shape, [edge_index], thickness=thickness, bend_radius=bend_radius, angle=angle, length=h_max,
        length_from="outer_virtual", position=position, flip=flip,
        start_offset=s0, end_offset=max(length_edge - s1, 0.0), relief_type=relief_type, relief_width=relief_width,
    )
    # the trimming tool: the rectangle that covers the flat flange minus the profile, thick enough in the flange normal
    nrm = _unit(np.cross(seg.e, w))
    ext = thickness + bend_radius + 2.0
    margin = 1.0

    def prism(points_sh: list[tuple[float, float]]) -> cq.Shape:
        pts = [origin + seg.e * s + w * h - nrm * ext for s, h in points_sh]
        wire = cq.Wire.makePolygon([_cq(p) for p in pts], close=True)
        return cq.Solid.extrudeLinear(cq.Face.makeFromWires(wire), _cq(nrm * (2.0 * ext)))

    outside = prism(
        [(-margin, t_len + 1e-3), (length_edge + margin, t_len + 1e-3), (length_edge + margin, h_max + margin),
         (-margin, h_max + margin)]
    )
    inside = prism(list(zip(s_vals, h_vals)))
    try:
        tool = outside.cut(inside)
        result = cut(flange, tool, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"依輪廓裁切凸緣失敗：{exc}") from exc
    if len(result.Solids()) != len(shape.Solids()):
        raise KernelError("輪廓把凸緣切成了好幾塊（或和鈑金分開了），請檢查輪廓")
    if not result.isValid():
        raise KernelError("自訂輪廓凸緣的結果無效")
    return result
