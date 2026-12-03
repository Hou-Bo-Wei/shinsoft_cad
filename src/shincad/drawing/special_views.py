"""Geometry of the special views: aligned sections (對齊剖面) and broken-out sections (局部剖視), plus crop and break post-processing.

``views.py`` calls into here; nothing in this module is cached (the caller caches the finished view geometry).
"""

from __future__ import annotations

import math
from typing import Any

import cadquery

from shincad.drawing import clip2d
from shincad.drawing.breaks import break_map
from shincad.drawing.model import section_arrow, section_path
from shincad.kernel.errors import KernelError
from shincad.kernel.hlr import Frame

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]

__all__ = ["aligned_section_shape", "broken_out_shape", "crop_polygon_of", "post_signature", "apply_post"]


def _sector_polygon(centre: Vec2, start_deg: float, sweep_deg: float, reach: float) -> list[Vec2]:
    """A big polygon approximating the sector at ``centre`` from ``start_deg`` sweeping ``sweep_deg`` (counter-clockwise if positive)."""
    steps = max(2, int(math.ceil(abs(sweep_deg) / 15.0)))
    outer = reach / math.cos(math.radians(min(abs(sweep_deg) / steps, 60.0) / 2.0))
    pts = [centre]
    for k in range(steps + 1):
        a = math.radians(start_deg + sweep_deg * k / steps)
        pts.append((centre[0] + outer * math.cos(a), centre[1] + outer * math.sin(a)))
    return pts


def _prism(polygon: list[Vec2], parent: Frame, origin: Vec3, half_height: float) -> cadquery.Shape:
    """The polygon (view coordinates of ``parent``) extruded half_height along and against the view direction."""
    plane = cadquery.Plane(origin=cadquery.Vector(*origin), xDir=cadquery.Vector(*parent.right), normal=cadquery.Vector(*parent.eye))
    return cadquery.Workplane(plane).polyline([(float(x), float(y)) for x, y in polygon]).close().extrude(half_height, both=True).val()


def _solids_of(shape: cadquery.Shape | None) -> bool:
    return shape is not None and not shape.isNull() and bool(shape.Solids())


def _clip_halfplane(poly: list[Vec2], point: Vec2, normal: Vec2) -> list[Vec2]:
    """``poly`` (convex) cut to ``{x : (x - point) . normal >= 0}`` (Sutherland-Hodgman)."""
    out: list[Vec2] = []
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        da = (a[0] - point[0]) * normal[0] + (a[1] - point[1]) * normal[1]
        db = (b[0] - point[0]) * normal[0] + (b[1] - point[1]) * normal[1]
        if da >= 0:
            out.append(a)
        if (da > 0 > db) or (da < 0 < db):
            t = da / (da - db)
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def aligned_zones(path: list[Vec2], flip: bool, reach: float) -> list[list[Vec2]]:
    """The convex zone polygon of every cutting segment of an aligned section line (parent view coordinates).

    Segment ``i`` keeps the part of the arrow side that is closer to it than to its neighbours: the zones are
    divided by the bisectors (into the retained region) of the vertices, which are the rotation centres.
    """
    n = len(path)
    dirs: list[Vec2] = []
    for i in range(n - 1):
        dx, dy = path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1]
        length = math.hypot(dx, dy)
        if length < 1e-9:
            raise KernelError("對齊剖面的剖面線不可有長度為 0 的線段")
        dirs.append((dx / length, dy / length))
    side = -1.0 if flip else 1.0
    bisectors: list[Vec2] = []  # at vertex k = 1 .. n - 2 (index k - 1)
    for k in range(1, n - 1):
        d_in, d_out = dirs[k - 1], dirs[k]
        if abs(d_in[0] * d_out[1] - d_in[1] * d_out[0]) < 1e-6 and d_in[0] * d_out[0] + d_in[1] * d_out[1] > 0:
            raise KernelError("對齊剖面的兩段剖面線不可共線（共線請用一般剖面視圖）")
        a_ang = math.degrees(math.atan2(-d_in[1], -d_in[0]))  # back along the previous segment
        b_ang = math.degrees(math.atan2(d_out[1], d_out[0]))  # forward along the next one
        if side > 0:  # the retained side is the left of the path: from the forward ray counter-clockwise to the back ray
            sweep = (a_ang - b_ang) % 360.0
            mid = b_ang + sweep / 2.0
        else:
            sweep = (b_ang - a_ang) % 360.0
            mid = a_ang + sweep / 2.0
        bisectors.append((math.cos(math.radians(mid)), math.sin(math.radians(mid))))
    cx = sum(p[0] for p in path) / n
    cy = sum(p[1] for p in path) / n
    zones: list[list[Vec2]] = []
    for i in range(n - 1):
        poly = [(cx - reach, cy - reach), (cx + reach, cy - reach), (cx + reach, cy + reach), (cx - reach, cy + reach)]
        arrow = (-dirs[i][1] * side, dirs[i][0] * side)
        poly = _clip_halfplane(poly, path[i], arrow)
        for k, vertex_index in ((i, i), (i + 1, i + 1)):
            if not 1 <= vertex_index <= n - 2:
                continue
            b = bisectors[vertex_index - 1]
            v = path[vertex_index]
            forward = dirs[vertex_index]
            sign = 1.0 if (b[0] * forward[1] - b[1] * forward[0]) > 0 else -1.0  # side of the bisector the next segment is on
            # segment i is on the forward side at its start vertex, on the other side at its end vertex
            wanted = sign if vertex_index == i else -sign
            normal = (-b[1] * wanted, b[0] * wanted)
            poly = _clip_halfplane(poly, v, normal)
        if len(poly) < 3:
            raise KernelError("對齊剖面的剖面線形狀不合理（保留區域是空的）")
        zones.append(poly)
    return zones


def aligned_section_shape(
    shape: cadquery.Shape, parent: Frame, section: dict[str, Any], origin: Vec3, size: float
) -> tuple[cadquery.Shape, list[tuple[Vec3, Vec3]], list[tuple[Vec3, Vec3]]]:
    """The model cut along an aligned section line of three or more points, every later cut rotated into the first.

    The section line ``P0 - P1 - ... - Pn`` is a chain of cutting segments; its interior vertices are the rotation
    centres (axes parallel to the parent's view direction). The retained region is split into one zone per segment
    (see :func:`aligned_zones`); zone ``k`` is turned about ``P_k``, then ``P_k-1`` ... down to ``P_1`` until its cutting plane
    continues the first one, so everything the section shows lies in one plane. Returns the shape, the cutting plane
    ``(point, normal)`` of the first cut and the rotation axes as "jog" lines (zones touch along them, which must not
    show as an edge).
    """
    path = [tuple(map(float, p)) for p in section_path(section)]
    if len(path) < 3:
        raise ValueError("對齊剖面的剖面線至少要有三個點：起點、旋轉中心（可以多個）、終點")
    for p, q in zip(path, path[1:]):
        if math.hypot(p[0] - q[0], p[1] - q[1]) < 1e-9:
            raise KernelError("對齊剖面的剖面線不可有長度為 0 的線段")
    flip = bool(section.get("flip"))
    zones = aligned_zones(path, flip, size)
    dirs_deg = [math.degrees(math.atan2(path[i + 1][1] - path[i][1], path[i + 1][0] - path[i][0])) for i in range(len(path) - 1)]
    half = size * 2.0
    eye = parent.eye

    def turn(piece: cadquery.Shape, index: int) -> cadquery.Shape:
        """Rotate ``piece`` (a zone of segment ``index``) into the plane of the first cut."""
        for j in range(index, 0, -1):
            centre_w = parent.to_world(path[j], origin)
            axis_end = (centre_w[0] + eye[0], centre_w[1] + eye[1], centre_w[2] + eye[2])
            piece = piece.rotate(cadquery.Vector(*centre_w), cadquery.Vector(*axis_end), dirs_deg[j - 1] - dirs_deg[j])
        return piece

    pieces = []
    for index, polygon in enumerate(zones):
        part = shape.intersect(_prism(polygon, parent, origin, half))
        if _solids_of(part):
            pieces.append(turn(part, index) if index else part)
    if not pieces:
        raise KernelError("剖面線沒有穿過模型，請把剖面線拉到模型上")
    combined = pieces[0] if len(pieces) == 1 else cadquery.Compound.makeCompound(pieces)
    ax, ay = section_arrow(section)
    normal = parent.direction_to_world((ax, ay))
    first_w = parent.to_world(path[1], origin)
    jogs: list[tuple[Vec3, Vec3]] = []
    for j in range(1, len(path) - 1):
        point = parent.to_world(path[j], origin)
        probe = cadquery.Vertex.makeVertex(*point)
        probe = turn(probe, j - 1) if j > 1 else probe
        jogs.append(((probe.X, probe.Y, probe.Z), eye))
    return combined, [(first_w, normal)], jogs


def broken_out_shape(
    shape: cadquery.Shape, frame: Frame, origin: Vec3, entry: dict[str, Any], bbox: tuple[Vec3, Vec3]
) -> tuple[cadquery.Shape, list[tuple[Vec3, Vec3]]]:
    """The model with the region of ``entry["profile"]`` removed down to ``entry["depth"]`` below the front-most surface.

    Returns the shape and the floor plane ``(point, normal)`` of the cut (the hatched face).
    """
    depth = float(entry["depth"])
    if depth <= 0:
        raise KernelError("局部剖視的深度必須大於 0")
    lo, hi = bbox
    zmax = max(
        (cx - origin[0]) * frame.eye[0] + (cy - origin[1]) * frame.eye[1] + (cz - origin[2]) * frame.eye[2]
        for cx in (lo[0], hi[0]) for cy in (lo[1], hi[1]) for cz in (lo[2], hi[2])
    )
    z0 = zmax - depth
    polygon = clip2d.profile_polygon(entry["profile"])
    if len(polygon) < 3:
        raise KernelError("局部剖視的封閉範圍至少要有三個點")
    reach = math.dist(lo, hi) + 20.0
    floor_origin = (origin[0] + frame.eye[0] * z0, origin[1] + frame.eye[1] * z0, origin[2] + frame.eye[2] * z0)
    plane = cadquery.Plane(origin=cadquery.Vector(*floor_origin), xDir=cadquery.Vector(*frame.right), normal=cadquery.Vector(*frame.eye))
    cutter = cadquery.Workplane(plane).polyline([(float(x), float(y)) for x, y in polygon]).close().extrude(reach).val()
    result = shape.cut(cutter)
    if not _solids_of(result):
        raise KernelError("局部剖視把整個模型都切掉了，請減少深度或縮小範圍")
    return result, [(floor_origin, frame.eye)]


# -- crop and break (applied to the finished view geometry) ----------------------------------------------------------------


def crop_polygon_of(view: dict[str, Any]) -> list[Vec2] | None:
    crop = view.get("crop")
    if not crop:
        return None
    return clip2d.profile_polygon(crop["profile"])


def post_signature(view: dict[str, Any]) -> tuple | None:
    """Something hashable that changes when the crop or the breaks of a view change (None: neither is used)."""
    crop, breaks = view.get("crop"), view.get("breaks")
    if not crop and not breaks:
        return None
    parts: list[Any] = []
    if crop:
        profile = crop["profile"]
        parts.append(("crop", profile.get("kind"), tuple(map(float, profile.get("center", ()))), float(profile.get("radius", 0.0)),
                      tuple(tuple(map(float, p)) for p in profile.get("pts", ()))))
    for entry in breaks or []:
        parts.append(("break", entry.get("axis"), round(float(entry["from"]), 6), round(float(entry["to"]), 6)))
    return tuple(parts)


def apply_post(geometry, view: dict[str, Any]):  # type: ignore[no-untyped-def]
    """The geometry with the crop (curves outside the profile dropped) and the broken strips (curves inside them dropped)."""
    from dataclasses import replace

    names = ("visible", "hidden", "tangent_visible", "tangent_hidden", "threads", "threads_hidden")
    fields = {name: list(getattr(geometry, name)) for name in names}
    clip = geometry.clip
    polygon: list[Vec2] | None = None
    crop = view.get("crop")
    if crop:
        profile = crop["profile"]
        if profile.get("kind") == "circle":
            from shincad.drawing import geom2d

            centre = (float(profile["center"][0]), float(profile["center"][1]))
            radius = float(profile["radius"])
            for name in names:
                fields[name] = geom2d.clip_curves_to_circle(fields[name], centre, radius)
            clip = (centre, radius)
        else:
            polygon = clip2d.profile_polygon(profile)
            for name in names:
                fields[name] = clip2d.clip_curves_to_polygon(fields[name], polygon)
    bmap = break_map(view, 1.0)  # only the bands matter here (the gap width is a paper size)
    for axis in (0, 1):
        for band in bmap.bands[axis]:
            for name in names:
                fields[name] = clip2d.clip_curves_outside_band(fields[name], axis, band.lo, band.hi)
    return replace(geometry, clip=clip, crop_polygon=polygon, **fields)
