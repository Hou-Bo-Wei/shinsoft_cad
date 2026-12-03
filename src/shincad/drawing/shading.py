"""帶邊線塗彩 (shaded with edges): flat-shaded fills behind the lines of a drawing view.

The shape is tessellated, the triangles that face the viewer are projected and grouped per face and shade level, and the groups
are painted far to near (painter's algorithm: right for convex parts, a good approximation otherwise; the edges are drawn on top).
One ``fill`` primitive holds all triangles of one face at one level, so a plate is a handful of primitives.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from typing import TYPE_CHECKING, Any

from shincad.drawing.views import view_key, view_source
from shincad.kernel.hlr import Frame

if TYPE_CHECKING:
    from shincad.drawing.source import ModelSource

__all__ = ["SHADED_KINDS", "ShadeGroup", "shade_color", "view_fills"]

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]
#: View kinds that can be shaded (derived views of other kinds keep plain lines).
SHADED_KINDS = ("model", "projected", "auxiliary")
LEVELS = 12
BASE = (212, 220, 232)  # colour of a face that looks straight into the light
FLOOR = 0.42  # brightness of a face the light does not reach
ShadeGroup = tuple[str, list[tuple[Vec2, Vec2, Vec2]]]

_cache: "OrderedDict[tuple, list[ShadeGroup]]" = OrderedDict()
_CACHE_LIMIT = 12


def shade_color(level: int) -> str:
    k = FLOOR + (1.0 - FLOOR) * level / LEVELS
    return "#%02x%02x%02x" % tuple(int(c * k) for c in BASE)


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)


def _fills(shape: Any, frame: Frame, origin: Vec3, tolerance: float) -> list[ShadeGroup]:
    eye = frame.eye
    light = _unit(tuple(0.8 * e + 0.5 * u - 0.35 * r for e, u, r in zip(eye, frame.up, frame.right)))  # type: ignore[arg-type]
    faces: list[tuple[float, dict[int, list[tuple[Vec2, Vec2, Vec2]]]]] = []
    for face in shape.Faces():
        vertices, triangles = face.tessellate(tolerance, 0.5)
        pts = [(v.x, v.y, v.z) for v in vertices]
        projected = [frame.to_view(p, origin) for p in pts]
        levels: dict[int, list[tuple[Vec2, Vec2, Vec2]]] = {}
        depth, count = 0.0, 0
        for i, j, k in triangles:
            a, b, c = pts[i], pts[j], pts[k]
            u = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
            w = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
            n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
            length = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
            if length < 1e-12:
                continue
            n = (n[0] / length, n[1] / length, n[2] / length)
            if n[0] * eye[0] + n[1] * eye[1] + n[2] * eye[2] <= 1e-6:  # back face
                continue
            pa, pb, pc = projected[i], projected[j], projected[k]
            area = abs((pb[0] - pa[0]) * (pc[1] - pa[1]) - (pb[1] - pa[1]) * (pc[0] - pa[0]))
            if area < 1e-9:  # seen edge-on
                continue
            lit = max(0.0, n[0] * light[0] + n[1] * light[1] + n[2] * light[2])
            levels.setdefault(round(lit * LEVELS), []).append((pa, pb, pc))
            depth += (a[0] + b[0] + c[0]) * eye[0] / 3 + (a[1] + b[1] + c[1]) * eye[1] / 3 + (a[2] + b[2] + c[2]) * eye[2] / 3
            count += 1
        if levels:
            faces.append((depth / count, levels))
    faces.sort(key=lambda f: f[0])  # far (small distance along the eye direction) first
    return [(shade_color(level), tris) for _depth, levels in faces for level, tris in sorted(levels.items())]


def _tolerance(source: "ModelSource") -> float:
    lo, hi = source.bbox
    return min(0.5, max(0.01, math.dist(lo, hi) * 0.004))


def view_fills(drawing: dict[str, Any], view: dict[str, Any], source: "ModelSource", frame: Frame) -> list[ShadeGroup]:
    """The shaded fills of ``view`` in view coordinates, far to near; empty when it cannot be shaded."""
    if view.get("kind", "model") not in SHADED_KINDS or view.get("broken_out"):
        return []
    shown = view_source(drawing, view, source)
    if shown.shape is None:
        return []
    key = (source.key, view_key(drawing, view))
    hit = _cache.get(key)
    if hit is not None:
        _cache.move_to_end(key)
        return hit
    try:
        fills = _fills(shown.shape, frame, shown.center, _tolerance(shown))
    except Exception:  # noqa: BLE001  (a failed tessellation leaves the view with plain lines)
        fills = []
    _cache[key] = fills
    while len(_cache) > _CACHE_LIMIT:
        _cache.popitem(last=False)
    return fills


def clear_cache() -> None:
    _cache.clear()
