"""Solid operations of the 圓頂 (dome) and 肋 (rib) features. Pure kernel code (CadQuery / OpenCASCADE)."""

from __future__ import annotations

import math

import cadquery
from OCP.BRepExtrema import BRepExtrema_DistShapeShape

from shincad.kernel import solid_ops
from shincad.kernel.errors import KernelError

__all__ = ["dome_tool", "rib_walls"]

Vec3 = tuple[float, float, float]

_EPS = 1e-6


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(sum(c * c for c in v))
    if n < 1e-12:
        raise KernelError("方向向量不可是零向量")
    return (v[0] / n, v[1] / n, v[2] / n)


def _vec(v: Vec3) -> cadquery.Vector:
    return cadquery.Vector(*v)


# ---------------------------------------------------------------------------
# dome
# ---------------------------------------------------------------------------


def _face_frame(face: cadquery.Face) -> tuple[cadquery.Plane, float, float, bool]:
    """Plane at the middle of the face's bounding rectangle, its half sizes and whether the outline is a circle or ellipse."""
    normal = face.normalAt()
    outer_edges = face.outerWire().Edges()
    x_dir = None
    for edge in outer_edges:
        if edge.geomType() == "LINE":
            x_dir = edge.tangentAt(0.5)
            break
    if x_dir is None:
        probe = cadquery.Vector(1, 0, 0) if abs(normal.x) < 0.9 else cadquery.Vector(0, 1, 0)
        x_dir = probe.cross(normal)
    plane = cadquery.Plane(origin=face.Center(), xDir=x_dir, normal=normal)
    local = face.transformShape(plane.fG).BoundingBox()
    cx, cy = (local.xmin + local.xmax) / 2.0, (local.ymin + local.ymax) / 2.0
    centred = cadquery.Plane(origin=plane.toWorldCoords((cx, cy, 0.0)), xDir=plane.xDir, normal=plane.zDir)
    round_outline = len(outer_edges) == 1 and outer_edges[0].geomType() in ("CIRCLE", "ELLIPSE")
    return centred, local.xlen / 2.0, local.ylen / 2.0, round_outline


def _unit_dome(radius_a: float, height: float, elliptical: bool) -> cadquery.Solid:
    """Dome over a circle of radius ``radius_a`` around the origin, apex at z = height (exact surfaces)."""
    if elliptical:
        arc = cadquery.Edge.makeEllipse(
            radius_a, height, cadquery.Vector(0, 0, 0), cadquery.Vector(0, -1, 0), cadquery.Vector(1, 0, 0), 0.0, 90.0
        )
    else:
        # spherical cap: the circle through (a, 0) and (0, h) whose centre is on the axis; mid is half way round to the apex
        rho = (radius_a**2 + height**2) / (2.0 * height)
        centre_z = height - rho
        theta = math.atan2(radius_a, -centre_z) / 2.0
        mid = cadquery.Vector(rho * math.sin(theta), 0.0, centre_z + rho * math.cos(theta))
        arc = cadquery.Edge.makeThreePointArc(
            cadquery.Vector(radius_a, 0, 0), mid, cadquery.Vector(0, 0, height)
        )
    base = cadquery.Edge.makeLine(cadquery.Vector(0, 0, 0), cadquery.Vector(radius_a, 0, 0))
    axis = cadquery.Edge.makeLine(cadquery.Vector(0, 0, height), cadquery.Vector(0, 0, 0))
    profile = cadquery.Face.makeFromWires(cadquery.Wire.assembleEdges([base, arc, axis]))
    return cadquery.Solid.revolve(profile, 360.0, cadquery.Vector(0, 0, 0), cadquery.Vector(0, 0, 1))


def dome_tool(face: cadquery.Face, height: float, elliptical: bool, reverse: bool) -> cadquery.Shape:
    """The solid a dome adds (or, ``reverse``, removes) on the planar ``face``.

    The dome stands on the face with its apex ``height`` above (below, ``reverse``) the middle of the face's
    bounding rectangle. Over a circular or elliptical face it is a spherical cap (``elliptical`` = false) or half an
    ellipsoid; over any other face it is the same shape on the ellipse around the bounding rectangle, trimmed to the
    face outline.
    """
    if face.geomType() != "PLANE":
        raise KernelError("圓頂只能做在平面上")
    if not (math.isfinite(height) and height > 0.0):
        raise KernelError(f"圓頂高度必須是有限的正數，目前為 {height!r}")
    plane, half_x, half_y, round_outline = _face_frame(face)
    factor = 1.0 if round_outline else math.sqrt(2.0)
    a, b = half_x * factor, half_y * factor
    if min(a, b) <= _EPS:
        raise KernelError("面太小，無法做圓頂")
    dome = _unit_dome(a, height, elliptical)
    if abs(b - a) > _EPS:
        dome = dome.transformGeometry(cadquery.Matrix([[1, 0, 0, 0], [0, b / a, 0, 0], [0, 0, 1, 0]]))
    sign = -1.0 if reverse else 1.0
    if reverse:
        dome = dome.mirror("XY")
    dome = dome.transformShape(plane.rG)
    reach = (height + 1.0) * sign
    normal = plane.zDir
    prism = cadquery.Solid.extrudeLinear(face, cadquery.Vector(normal.x * reach, normal.y * reach, normal.z * reach))
    try:
        trimmed = dome.intersect(prism)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"圓頂與面的輪廓相交失敗：{exc}") from None
    if not trimmed.Solids() or trimmed.Volume() <= _EPS:
        raise KernelError("圓頂沒有產生任何體積")
    return trimmed


# ---------------------------------------------------------------------------
# rib
# ---------------------------------------------------------------------------

SIDES = ("both", "one", "other")


def _reach(body: cadquery.Shape, extra: float) -> float:
    box = body.BoundingBox()
    return 1.5 * math.sqrt(box.xlen**2 + box.ylen**2 + box.zlen**2) + extra + 10.0


def _touching(piece: cadquery.Shape, base: cadquery.Shape) -> bool:
    distance = BRepExtrema_DistShapeShape(piece.wrapped, base.wrapped)
    return bool(distance.IsDone() and distance.Value() < 1e-5)


def _span(piece: cadquery.Shape, origin: Vec3, direction: Vec3) -> float:
    """Largest distance of the piece from ``origin`` along ``direction``."""
    return max(
        (v.X - origin[0]) * direction[0] + (v.Y - origin[1]) * direction[1] + (v.Z - origin[2]) * direction[2]
        for v in piece.Vertices()
    )


def _clip_to_box(piece: cadquery.Shape, body: cadquery.Shape, curve: cadquery.Shape) -> cadquery.Shape:
    """Keep the part of ``piece`` inside the box around the solid and the sketch curve (the wall never sticks out)."""
    box = cadquery.Compound.makeCompound([body, curve]).BoundingBox()
    pad = 1e-3
    clip = cadquery.Solid.makeBox(
        box.xlen + 2 * pad, box.ylen + 2 * pad, box.zlen + 2 * pad,
        cadquery.Vector(box.xmin - pad, box.ymin - pad, box.zmin - pad),
    )
    return piece.intersect(clip)


def _extension(edge: cadquery.Edge, at_end: bool, length: float) -> cadquery.Edge:
    if at_end:
        p, t = edge.endPoint(), edge.tangentAt(1.0)
        return cadquery.Edge.makeLine(p, p + t * length)
    p, t = edge.startPoint(), edge.tangentAt(0.0)
    return cadquery.Edge.makeLine(p + t * (-length), p)


def _wall_of_edge(edge: cadquery.Edge, grow: cadquery.Vector, reach: float, normal: cadquery.Vector, thickness: float, side: str) -> cadquery.Shape:
    """The wall standing on ``edge``: it grows ``reach`` along ``grow`` (in the sketch plane) and is ``thickness`` thick along ``normal``."""
    far = grow * reach
    start, end = edge.startPoint(), edge.endPoint()
    moved = cadquery.Edge(edge.wrapped.Moved(cadquery.Location(far).wrapped))
    outline = cadquery.Wire.assembleEdges(
        [edge, cadquery.Edge.makeLine(end, end + far), cadquery.Edge(moved.wrapped.Reversed()), cadquery.Edge.makeLine(start + far, start)]
    )
    face = cadquery.Face.makeFromWires(outline)
    shift = {"both": -thickness / 2.0, "one": 0.0, "other": -thickness}[side]
    face = face.translate(normal * shift)
    return cadquery.Solid.extrudeLinear(face, normal * thickness)


def _draft(solid: cadquery.Shape, normal: cadquery.Vector, origin: Vec3, pull: Vec3, angle: float) -> cadquery.Shape:
    """Taper the two thickness faces of a parallel-mode rib (wall thickens along ``pull`` for a positive angle)."""
    faces = [f for f in solid.Faces() if f.geomType() == "PLANE" and abs(f.normalAt().dot(normal)) > 1 - 1e-6]
    if not faces:
        return solid
    return solid_ops.draft_faces(solid, faces, origin, pull, angle)


def rib_walls(
    body: cadquery.Shape,
    edges: list[cadquery.Edge],
    wire: cadquery.Wire,
    plane_origin: Vec3,
    plane_normal: Vec3,
    thickness: float,
    side: str,
    mode: str,
    flip: bool,
    draft: float = 0.0,
) -> list[cadquery.Shape]:
    """The wall pieces of a rib: material between the sketch curve and ``body`` (to be fused into the body).

    ``mode`` ``parallel``: the wall lies in the sketch plane, grows from the curve towards the solid at its side
    (the left of the curve's start-to-end direction, ``flip`` = the right) and is ``thickness`` thick across the
    plane; the curve's ends are extended along their tangents until they meet the solid. ``normal``: the wall's
    cross-section is the curve thickened in the sketch plane and it grows along the sketch normal (``flip`` = against
    it) until it meets the solid. ``draft`` (degrees) thickens the wall towards the solid.
    """
    if side not in SIDES:
        raise KernelError(f"肋的厚度側必須是 {'、'.join(SIDES)} 之一，目前為 {side!r}")
    if not (math.isfinite(thickness) and thickness > 0.0):
        raise KernelError(f"肋的厚度必須是有限的正數，目前為 {thickness!r}")
    if not (math.isfinite(draft) and 0.0 <= draft < 45.0):
        raise KernelError(f"肋的拔模角度必須介於 0 與 45 度之間，目前為 {draft!r}")
    n = _vec(_unit(plane_normal))
    reach = _reach(body, wire.Length())
    start_point = edges[0].startPoint()
    anchor: Vec3 = (start_point.x, start_point.y, start_point.z)  # a point of the curve: where the wall starts
    if mode == "parallel":
        chord = edges[-1].endPoint() - edges[0].startPoint()
        if chord.Length < 1e-9:
            chord = edges[0].tangentAt(0.0)
        grow = n.cross(chord.normalized()).normalized()
        if flip:
            grow = grow * -1.0
        last_error: KernelError | None = None
        for extend in (True, False):
            segments = list(edges)
            if extend:
                segments = [_extension(edges[0], False, reach), *edges, _extension(edges[-1], True, reach)]
            tool = None
            for seg in segments:
                wall = _wall_of_edge(seg, grow, reach, n, thickness, side)
                tool = wall if tool is None else tool.fuse(wall)
            if extend and len(segments) > 1:
                tool = tool.clean()
            if draft > 0.0:
                tool = _draft(tool, n, anchor, (grow.x, grow.y, grow.z), draft)
            try:
                pieces = _pieces(body, tool, wire, (grow.x, grow.y, grow.z), anchor, reach)
                if extend:
                    start, end = edges[0].startPoint(), edges[-1].endPoint()
                    t0 = edges[0].tangentAt(0.0)
                    t1 = edges[-1].tangentAt(1.0)
                    for piece in pieces:
                        if _span(piece, (end.x, end.y, end.z), (t1.x, t1.y, t1.z)) > 0.999 * reach or _span(
                            piece, (start.x, start.y, start.z), (-t0.x, -t0.y, -t0.z)
                        ) > 0.999 * reach:
                            raise KernelError("肋的兩端延伸後沒有碰到實體")
                return pieces
            except KernelError as exc:
                last_error = exc
        assert last_error is not None
        raise last_error
    if mode != "normal":
        raise KernelError(f"肋的拉伸方向必須是 parallel 或 normal，目前為 {mode!r}")
    sketch_side = {"both": "mid", "one": "inside", "other": "outside"}[side]
    if wire.IsClosed():
        strip_faces = solid_ops.thin_faces([cadquery.Face.makeFromWires(wire)], thickness, sketch_side)
    else:
        strip_faces = [solid_ops.thin_open_face(wire, thickness, sketch_side, plane_origin, plane_normal)]
    grow_dir = n * (-1.0 if flip else 1.0)
    tool = None
    for strip in strip_faces:
        prism = cadquery.Solid.extrudeLinear(strip, grow_dir * reach, -draft)
        tool = prism if tool is None else tool.fuse(prism)
    base = cadquery.Compound.makeCompound(strip_faces)
    return _pieces(body, tool, base, (grow_dir.x, grow_dir.y, grow_dir.z), anchor, reach)


def _pieces(
    body: cadquery.Shape, tool: cadquery.Shape, base: cadquery.Shape, grow: Vec3, origin: Vec3, reach: float
) -> list[cadquery.Shape]:
    try:
        left = tool.cut(body)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"肋與實體相減失敗：{exc}") from None
    pieces = [s for s in left.Solids() if _touching(s, base)]
    if not pieces:
        raise KernelError("肋沒有碰到實體：草圖線與實體之間沒有可長出肋的空間（檢查拉伸方向與草圖位置）")
    result = []
    for piece in pieces:
        if _span(piece, origin, grow) > 0.999 * reach:
            raise KernelError("肋沒有碰到實體：長出去之後沒有遇到任何面（試試反向）")
        clipped = _clip_to_box(piece, body, base)
        if clipped.Solids() and clipped.Volume() > _EPS:
            result.append(clipped)
    if not result:
        raise KernelError("肋沒有產生任何體積")
    return result
