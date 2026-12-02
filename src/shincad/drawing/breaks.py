"""Broken views (斷裂視圖): a strip of a long view is removed and the two halves are drawn a small gap apart.

Break entries live in ``view["breaks"]`` as ``{"id", "axis": "x" | "y", "from", "to", "gap", "style"}`` in the
view's model coordinates (``gap`` is paper mm). Dimensions keep their true model points, so a dimension across a break
still reads the full length; only where the points are *drawn* moves (``BreakMap``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from shincad.drawing import prims as P
from shincad.drawing.prims import Prim, Vec2

__all__ = ["BREAK_STYLES", "DEFAULT_GAP", "BreakMap", "break_line_prims", "break_map", "validate_break"]

BREAK_STYLES = ("zigzag", "straight", "curve")
BREAK_STYLE_LABELS = {"zigzag": "鋸齒線", "straight": "直線", "curve": "曲線"}
DEFAULT_GAP = 6.0


@dataclass
class _Band:
    lo: float
    hi: float
    gap: float  # model units (the paper gap divided by the view scale), never wider than the band
    style: str = "zigzag"


@dataclass
class BreakMap:
    """Maps true view coordinates to the coordinates a broken view is drawn in (and back)."""

    bands: dict[int, list[_Band]] = field(default_factory=lambda: {0: [], 1: []})

    @property
    def active(self) -> bool:
        return any(self.bands.values())

    def _reduction(self, axis: int) -> float:
        return sum(b.hi - b.lo - b.gap for b in self.bands[axis])

    def map_value(self, axis: int, v: float) -> float:
        bands = self.bands[axis]
        if not bands:
            return v
        out = v + self._reduction(axis) / 2.0
        for band in bands:
            if v >= band.hi:
                out -= band.hi - band.lo - band.gap
            elif v > band.lo:  # inside a removed strip: the near edge of the gap
                out -= v - band.lo
        return out

    def unmap_value(self, axis: int, w: float) -> float:
        bands = self.bands[axis]
        if not bands:
            return w
        half = self._reduction(axis) / 2.0
        removed = 0.0
        for band in bands:
            left = band.lo + half - removed
            right = left + band.gap
            if w < left:
                break
            if w <= right:  # inside the gap: the nearer edge of the strip
                return band.lo if w <= left + band.gap / 2 else band.hi
            removed += band.hi - band.lo - band.gap
        return w - half + removed

    def map_point(self, p: Vec2) -> Vec2:
        return (self.map_value(0, p[0]), self.map_value(1, p[1]))

    def unmap_point(self, p: Vec2) -> Vec2:
        return (self.unmap_value(0, p[0]), self.unmap_value(1, p[1]))

    def shift_of(self, p: Vec2) -> Vec2:
        """The translation that moves a point of a kept piece to where it is drawn."""
        m = self.map_point(p)
        return (m[0] - p[0], m[1] - p[1])

    def gap_edges(self, axis: int) -> list[tuple[float, float, str]]:
        """``(left, right, style)`` of every gap in drawn coordinates along ``axis``."""
        half = self._reduction(axis) / 2.0
        removed = 0.0
        out = []
        for band in self.bands[axis]:
            left = band.lo + half - removed
            out.append((left, left + band.gap, band.style))
            removed += band.hi - band.lo - band.gap
        return out


def break_map(view: dict[str, Any], scale: float) -> BreakMap:
    """The break map of ``view`` at ``scale`` (inactive when it has no breaks)."""
    result = BreakMap()
    if not view.get("breaks"):
        return result
    for entry in view["breaks"]:
        axis = 0 if entry.get("axis") == "x" else 1
        lo, hi = sorted((float(entry["from"]), float(entry["to"])))
        gap = min(float(entry.get("gap", DEFAULT_GAP)) / max(scale, 1e-9), hi - lo)
        result.bands[axis].append(_Band(lo, hi, gap, entry.get("style", "zigzag")))
    for bands in result.bands.values():
        bands.sort(key=lambda b: b.lo)
    return result


def validate_break(view: dict[str, Any], entry: dict[str, Any], ignore_id: str = "") -> str:
    """A zh-TW problem with ``entry`` (empty when fine): zero width, unknown axis / style, or an overlap with another break."""
    if entry.get("axis") not in ("x", "y"):
        return "斷裂方向 axis 必須是 x 或 y"
    if entry.get("style", "zigzag") not in BREAK_STYLES:
        return f"斷裂線樣式必須是 {'、'.join(BREAK_STYLES)}"
    lo, hi = sorted((float(entry["from"]), float(entry["to"])))
    if hi - lo < 1e-6:
        return "斷裂的起點與終點不可相同"
    for other in view.get("breaks", []):
        if other.get("id") == ignore_id or other.get("axis") != entry["axis"]:
            continue
        olo, ohi = sorted((float(other["from"]), float(other["to"])))
        if lo < ohi and olo < hi:
            return "斷裂範圍不可與另一個斷裂重疊"
    return ""


def break_line_prims(
    view: dict[str, Any], bmap: BreakMap, to_linear, scale: float, extent: tuple[float, float, float, float], owner: str
) -> list[Prim]:  # type: ignore[no-untyped-def]
    """The two break lines of every gap, spanning the (true) view extent ``(x0, y0, x1, y1)`` plus a little overshoot.

    ``to_linear`` maps drawn view coordinates to paper (no break mapping).
    """
    out: list[Prim] = []
    x0, y0, x1, y1 = extent
    over = 2.0 / max(scale, 1e-9)
    for axis in (0, 1):
        lo_perp, hi_perp = ((y0, y1) if axis == 0 else (x0, x1))
        lo_perp, hi_perp = bmap.map_value(1 - axis, lo_perp) - over, bmap.map_value(1 - axis, hi_perp) + over
        for left, right, style in bmap.gap_edges(axis):
            for pos in (left, right):
                if axis == 0:
                    a, b = to_linear((pos, lo_perp)), to_linear((pos, hi_perp))
                else:
                    a, b = to_linear((lo_perp, pos)), to_linear((hi_perp, pos))
                out.extend(_break_line(a, b, style, owner))
    return out


def _break_line(a: Vec2, b: Vec2, style: str, owner: str) -> list[Prim]:
    """One break line from ``a`` to ``b`` (paper mm): straight, with a zigzag in the middle, or a sine curve."""
    length = math.dist(a, b)
    if length < 1e-6:
        return []
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    nx, ny = -uy, ux

    def at(s: float, o: float) -> Vec2:
        return (a[0] + ux * s + nx * o, a[1] + uy * s + ny * o)

    if style == "straight" or length < 12.0:
        return [P.line("VISIBLE", a, b, width=0.35, owner=owner)]
    mid = length / 2.0
    if style == "curve":
        count = 24
        pts = [at(length * k / count, 1.6 * math.sin(2 * math.pi * 1.5 * k / count)) for k in range(count + 1)]
        return [P.poly("VISIBLE", pts, width=0.35, owner=owner)]
    pts = [a, at(mid - 4.0, 0.0), at(mid - 2.0, 2.2), at(mid + 2.0, -2.2), at(mid + 4.0, 0.0), b]
    return [P.poly("VISIBLE", pts, width=0.35, owner=owner)]
