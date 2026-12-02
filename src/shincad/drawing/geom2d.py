"""Small 2D helpers for drawing curves (see ``shincad.kernel.hlr`` for the curve tuples)."""

from __future__ import annotations

import math
from collections.abc import Iterable

Vec2 = tuple[float, float]
Curve = tuple

__all__ = [
    "bbox_of",
    "clip_curves_to_circle",
    "curve_bbox",
    "curve_points",
    "dist_point_curve",
    "hatch_lines",
    "line_intersection",
    "snap_points",
    "subtract_overlaps",
    "transform_curve",
]

_EPS = 1e-9


def curve_points(curve: Curve, step_deg: float = 6.0) -> list[Vec2]:
    """The curve as a polyline (lines: two points, circles and arcs: one point per ``step_deg`` degrees)."""
    kind = curve[0]
    if kind == "line":
        return [curve[1], curve[2]]
    if kind == "poly":
        return list(curve[1])
    centre, radius = curve[1], curve[2]
    if kind == "circle":
        a0, sweep = 0.0, 360.0
    else:
        a0 = curve[3]
        sweep = (curve[4] - curve[3]) % 360.0
        if sweep < 1e-9:
            sweep = 360.0
    count = max(4, int(math.ceil(sweep / step_deg)))
    return [
        (
            centre[0] + radius * math.cos(math.radians(a0 + sweep * k / count)),
            centre[1] + radius * math.sin(math.radians(a0 + sweep * k / count)),
        )
        for k in range(count + 1)
    ]


def curve_bbox(curve: Curve) -> tuple[float, float, float, float]:
    pts = curve_points(curve, 3.0)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def bbox_of(curves: Iterable[Curve]) -> tuple[float, float, float, float] | None:
    box = None
    for curve in curves:
        b = curve_bbox(curve)
        box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
    return box


def transform_curve(curve: Curve, scale: float, dx: float, dy: float) -> Curve:
    """``p -> p * scale + (dx, dy)`` applied to a curve."""

    def pt(p: Vec2) -> Vec2:
        return (p[0] * scale + dx, p[1] * scale + dy)

    kind = curve[0]
    if kind == "line":
        return ("line", pt(curve[1]), pt(curve[2]))
    if kind == "poly":
        return ("poly", tuple(pt(p) for p in curve[1]))
    if kind == "circle":
        return ("circle", pt(curve[1]), curve[2] * scale)
    return ("arc", pt(curve[1]), curve[2] * scale, curve[3], curve[4])


def dist_point_segment(p: Vec2, a: Vec2, b: Vec2) -> float:
    abx, aby = b[0] - a[0], b[1] - a[1]
    length2 = abx * abx + aby * aby
    if length2 < _EPS:
        return math.dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - a[0]) * abx + (p[1] - a[1]) * aby) / length2))
    return math.dist(p, (a[0] + t * abx, a[1] + t * aby))


def dist_point_curve(p: Vec2, curve: Curve) -> float:
    """Distance from ``p`` to the curve (a full circle is its rim, not its disc)."""
    kind = curve[0]
    if kind == "circle":
        return abs(math.dist(p, curve[1]) - curve[2])
    pts = curve_points(curve, 2.0)
    return min(dist_point_segment(p, a, b) for a, b in zip(pts, pts[1:]))


def line_intersection(a: Vec2, b: Vec2, c: Vec2, d: Vec2) -> Vec2 | None:
    """Intersection of the infinite lines a-b and c-d (None when parallel)."""
    r = (b[0] - a[0], b[1] - a[1])
    s = (d[0] - c[0], d[1] - c[1])
    denom = r[0] * s[1] - r[1] * s[0]
    if abs(denom) < _EPS:
        return None
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / denom
    return (a[0] + t * r[0], a[1] + t * r[1])


def snap_points(curves: Iterable[Curve]) -> list[tuple[str, Vec2]]:
    """Points a dimension can attach to: ``("end", p)`` line/arc ends, ``("centre", p)`` circle centres."""
    out: list[tuple[str, Vec2]] = []
    for curve in curves:
        kind = curve[0]
        if kind == "line":
            out.extend([("end", curve[1]), ("end", curve[2])])
        elif kind == "poly":
            out.extend([("end", curve[1][0]), ("end", curve[1][-1])])
        elif kind == "circle":
            out.append(("centre", curve[1]))
        else:
            c, r = curve[1], curve[2]
            for ang in (curve[3], curve[4]):
                out.append(("end", (c[0] + r * math.cos(math.radians(ang)), c[1] + r * math.sin(math.radians(ang)))))
            out.append(("centre", c))
    return out


# -- overlaps ----------------------------------------------------------------------------------------------------


def subtract_overlaps(hidden: list[Curve], visible: list[Curve], tol: float = 1e-4) -> list[Curve]:
    """Remove hidden line pieces that lie on a visible line and hidden circles that are visible circles."""
    v_lines = [c for c in visible if c[0] == "line"]
    v_circles = [c for c in visible if c[0] in ("circle", "arc")]
    out: list[Curve] = []
    for curve in hidden:
        if curve[0] == "line":
            out.extend(_subtract_line(curve, v_lines, tol))
        elif curve[0] in ("circle", "arc"):
            duplicate = any(
                math.dist(curve[1], v[1]) < tol
                and abs(curve[2] - v[2]) < tol
                and (v[0] == "circle" or (curve[0] == "arc" and _same_arc(curve, v)))
                for v in v_circles
            )
            if not duplicate:
                out.append(curve)
        else:
            out.append(curve)
    return out


def _same_arc(a: Curve, b: Curve) -> bool:
    if b[0] != "arc":
        return False
    return abs((a[3] - b[3] + 180.0) % 360.0 - 180.0) < 1e-3 and abs((a[4] - b[4] + 180.0) % 360.0 - 180.0) < 1e-3


def _subtract_line(line: Curve, visible: list[Curve], tol: float) -> list[Curve]:
    a, b = line[1], line[2]
    length = math.dist(a, b)
    if length < tol:
        return []
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    cuts: list[tuple[float, float]] = []
    for v in visible:
        va, vb = v[1], v[2]
        # collinear: both ends of v within tol of the infinite line through a-b
        d1 = abs((va[0] - a[0]) * uy - (va[1] - a[1]) * ux)
        d2 = abs((vb[0] - a[0]) * uy - (vb[1] - a[1]) * ux)
        if d1 > tol or d2 > tol:
            continue
        t1 = (va[0] - a[0]) * ux + (va[1] - a[1]) * uy
        t2 = (vb[0] - a[0]) * ux + (vb[1] - a[1]) * uy
        lo, hi = max(0.0, min(t1, t2)), min(length, max(t1, t2))
        if hi - lo > tol:
            cuts.append((lo, hi))
    if not cuts:
        return [line]
    cuts.sort()
    pieces: list[Curve] = []
    cursor = 0.0
    for lo, hi in cuts:
        if lo - cursor > tol:
            pieces.append(("line", (a[0] + ux * cursor, a[1] + uy * cursor), (a[0] + ux * lo, a[1] + uy * lo)))
        cursor = max(cursor, hi)
    if length - cursor > tol:
        pieces.append(("line", (a[0] + ux * cursor, a[1] + uy * cursor), b))
    return pieces


# -- clipping and hatching ---------------------------------------------------------------------------------------


def _clip_segment_to_circle(a: Vec2, b: Vec2, centre: Vec2, radius: float) -> tuple[Vec2, Vec2] | None:
    dx, dy = b[0] - a[0], b[1] - a[1]
    fx, fy = a[0] - centre[0], a[1] - centre[1]
    qa = dx * dx + dy * dy
    if qa < _EPS:
        return None
    qb = 2 * (fx * dx + fy * dy)
    qc = fx * fx + fy * fy - radius * radius
    disc = qb * qb - 4 * qa * qc
    if disc < 0:
        return None
    root = math.sqrt(disc)
    t0, t1 = (-qb - root) / (2 * qa), (-qb + root) / (2 * qa)
    lo, hi = max(0.0, t0), min(1.0, t1)
    if hi - lo < 1e-9:
        return None
    return ((a[0] + lo * dx, a[1] + lo * dy), (a[0] + hi * dx, a[1] + hi * dy))


def clip_curves_to_circle(curves: Iterable[Curve], centre: Vec2, radius: float) -> list[Curve]:
    """The parts of the curves inside the circle (curves other than lines become polylines)."""
    out: list[Curve] = []
    for curve in curves:
        if curve[0] == "line":
            piece = _clip_segment_to_circle(curve[1], curve[2], centre, radius)
            if piece is not None:
                out.append(("line", piece[0], piece[1]))
            continue
        pts = curve_points(curve, 2.0)
        run: list[Vec2] = []
        for a, b in zip(pts, pts[1:]):
            piece = _clip_segment_to_circle(a, b, centre, radius)
            if piece is None:
                if len(run) >= 2:
                    out.append(("poly", tuple(run)))
                run = []
                continue
            if run and math.dist(run[-1], piece[0]) < 1e-7:
                run.append(piece[1])
            else:
                if len(run) >= 2:
                    out.append(("poly", tuple(run)))
                run = [piece[0], piece[1]]
        if len(run) >= 2:
            out.append(("poly", tuple(run)))
    return out


def hatch_lines(loops: list[list[Vec2]], spacing: float, angle_deg: float = 45.0) -> list[tuple[Vec2, Vec2]]:
    """Parallel hatch lines clipped to the area enclosed by the boundary chains in ``loops``.

    Each chain is a polyline (not closed implicitly; together they must form closed boundaries); the
    even-odd rule keeps holes empty, so chain order and direction do not matter.
    """
    if not loops or spacing <= 0:
        return []
    ang = math.radians(angle_deg)
    ux, uy = math.cos(ang), math.sin(ang)  # along the hatch line
    nx, ny = -uy, ux  # across
    def to_local(p: Vec2) -> Vec2:
        return (p[0] * ux + p[1] * uy, p[0] * nx + p[1] * ny)

    local = [[to_local(p) for p in loop] for loop in loops if len(loop) >= 2]
    if not local:
        return []
    lo = min(p[1] for loop in local for p in loop)
    hi = max(p[1] for loop in local for p in loop)
    first = math.ceil(lo / spacing) * spacing
    lines: list[tuple[Vec2, Vec2]] = []
    y = first + spacing * 1e-3
    while y < hi:
        xs: list[float] = []
        for loop in local:
            for a, b in zip(loop, loop[1:]):
                if (a[1] <= y < b[1]) or (b[1] <= y < a[1]):
                    t = (y - a[1]) / (b[1] - a[1])
                    xs.append(a[0] + t * (b[0] - a[0]))
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            if xs[i + 1] - xs[i] > 1e-6:
                p = (xs[i] * ux + y * nx, xs[i] * uy + y * ny)
                q = (xs[i + 1] * ux + y * nx, xs[i + 1] * uy + y * ny)
                lines.append((p, q))
        y += spacing
    return lines
