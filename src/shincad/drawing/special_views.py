"""Geometry of the special views: aligned sections (對齊剖面) and broken-out sections (局部剖視), plus crop and break post-processing.

``views.py`` calls into here; nothing in this module is cached (the caller caches the finished view geometry).
"""

from __future__ import annotations

import math
from typing import Any

import cadquery

from shincad.drawing import clip2d
from shincad.drawing.breaks import break_map
from shincad.drawing.model import aligned_section_points, section_arrow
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


def aligned_section_shape(
    shape: cadquery.Shape, parent: Frame, section: dict[str, Any], origin: Vec3, size: float
) -> tuple[cadquery.Shape, list[tuple[Vec3, Vec3]], list[tuple[Vec3, Vec3]]]:
    """The model cut along an aligned section line, the second cut rotated into the plane of the first.

    The retained region is the sector between the two cutting half-planes on the arrow side. It is split in two along
    its bisector; the half next to the second cutting plane is turned about the axis through the centre (parallel to the
    parent's view direction) until that plane continues the first, so everything the section shows lies in one plane.
    Returns the shape, the cutting plane ``(point, normal)`` of the first cut and the rotation axis as a "jog" line
    (the two halves touch along it, which must not show as an edge).
    """
    p1, centre, p2 = aligned_section_points(section)
    r1 = (p1[0] - centre[0], p1[1] - centre[1])
    r2 = (p2[0] - centre[0], p2[1] - centre[1])
    if math.hypot(*r1) < 1e-9 or math.hypot(*r2) < 1e-9:
        raise KernelError("對齊剖面的三個點不可重合")
    a1 = math.degrees(math.atan2(r1[1], r1[0]))
    a2 = math.degrees(math.atan2(r2[1], r2[0]))
    cross = (centre[0] - p1[0]) * (p2[1] - centre[1]) - (centre[1] - p1[1]) * (p2[0] - centre[0])
    if abs(cross) < 1e-6 * math.hypot(*r1) * math.hypot(*r2):
        raise KernelError("對齊剖面的兩段剖面線不可共線（共線請用一般剖面視圖）")
    flip = bool(section.get("flip"))
    # the side to the left of the path p1 -> centre -> p2 is the sector swept clockwise from r1 to r2
    left_sweep = -((a1 - a2) % 360.0)
    sweep = (360.0 + left_sweep) if flip else left_sweep  # clockwise from r1 to r2 (negative) or the rest, counter-clockwise
    bisector_start = a1
    first = _sector_polygon(centre, bisector_start, sweep / 2.0, size)
    second = _sector_polygon(centre, bisector_start + sweep / 2.0, sweep / 2.0, size)
    half = size * 2.0
    near = shape.intersect(_prism(first, parent, origin, half))
    far = shape.intersect(_prism(second, parent, origin, half))
    # turn the far half so that the second cutting plane continues the first one beyond the centre
    angle = (a1 + 180.0) - a2
    centre_w = parent.to_world(centre, origin)
    axis_end = (centre_w[0] + parent.eye[0], centre_w[1] + parent.eye[1], centre_w[2] + parent.eye[2])
    pieces = []
    if _solids_of(near):
        pieces.append(near)
    if _solids_of(far):
        pieces.append(far.rotate(cadquery.Vector(*centre_w), cadquery.Vector(*axis_end), angle))
    if not pieces:
        raise KernelError("剖面線沒有穿過模型，請把剖面線拉到模型上")
    combined = pieces[0] if len(pieces) == 1 else cadquery.Compound.makeCompound(pieces)
    ax, ay = section_arrow(section)
    normal = parent.direction_to_world((ax, ay))
    return combined, [(centre_w, normal)], [(centre_w, parent.eye)]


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

    names = ("visible", "hidden", "tangent_visible", "tangent_hidden")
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
