"""Sheet-metal flanges along edge chains, hems, closed corners and relief shapes (Wave AA).

Builds on the helpers of :mod:`shincad.kernel.sheetmetal`. The central routine :func:`flange_chain` adds a
flange (plain angle/length, or any bent profile) along one edge or a chain of edges of the sheet's end
face. It supports partial width (offsets from the chain ends), mitered corners with a gap, the three
relief shapes (rectangular, obround, tear) beside the flange ends and corner reliefs (circular/square)
where the bends of two chain edges meet. :func:`hem` folds an edge back over the sheet
(closed, open, teardrop, rolled) and :func:`closed_corner` closes the corner between two adjacent
flange walls.

Everything is expressed in the same local frame as the edge flange: ``x`` along ``d`` (the end face
normal, pointing away from the material), ``z`` along ``u`` (toward the bend side) and ``e`` along the edge.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery as cq
import numpy as np

from shincad.kernel.booleans import common, cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.sheetmetal import (
    FLANGE_POSITIONS,
    LENGTH_FROM,
    _box,
    _check_angle,
    _check_sheet,
    _cq,
    _end_and_surface,
    _extrude,
    _section,
    _section_face,
    _start_offset,
    _unit,
    _vec,
    _volume,
    bent_section_face,
    tangent_length,
)
from shincad.kernel.topology import get_face, list_edges

__all__ = [
    "CORNER_RELIEF_TYPES",
    "CORNER_TYPES",
    "HEM_TYPES",
    "RELIEF_TYPES",
    "closed_corner",
    "edge_length",
    "flange_chain",
    "hem",
    "profile_to_local",
]

RELIEF_TYPES = ("rectangular", "obround", "tear", "none")
CORNER_RELIEF_TYPES = ("none", "circular", "square", "obround", "tear")
HEM_TYPES = ("closed", "open", "teardrop", "rolled")
CORNER_TYPES = ("overlap", "underlap", "butt")
#: A "closed" hem keeps this much air between the folded leg and the sheet so that both stay separate faces.
CLOSED_HEM_GAP = 0.02
_TOL = 1e-6


# ---------------------------------------------------------------------------
# segments
# ---------------------------------------------------------------------------


@dataclass
class _Seg:
    """One oriented edge of the chain with its flange frame."""

    index: int
    start: np.ndarray  # on the edge line, oriented along the chain
    end: np.ndarray
    e: np.ndarray
    length: float
    d: np.ndarray  # end-face normal (away from the material)
    u: np.ndarray  # bend direction
    shift: np.ndarray  # from the edge to the outer sheet surface line (0 or -u*T)

    def outer(self, s: float) -> np.ndarray:
        """Point at distance ``s`` along the segment on the outer sheet surface."""
        return self.start + self.e * s + self.shift


def _frames(shape: cq.Shape, indices: list[int], thickness: float, flip: bool) -> list[_Seg]:
    infos = list_edges(shape)
    segs: list[_Seg] = []
    for index in indices:
        if not 0 <= index < len(infos):
            raise KernelError(f"邊編號 {index} 超出範圍")
        info = infos[index]
        if info.curve_type != "line":
            raise KernelError("凸緣需要選取直線邊")
        if len(info.face_indices) != 2:
            raise KernelError("所選的邊必須剛好連接兩個面")
        faces = [get_face(shape, i) for i in info.face_indices]
        if any(f.geomType() != "PLANE" for f in faces):
            raise KernelError("所選的邊必須位於鈑金端面與平面之間（不能是彎折處）")
        p0, p1 = _vec(info.start), _vec(info.end)
        pair = _end_and_surface(shape, faces, _vec(info.center), thickness)
        if pair is None:
            raise KernelError(f"所選的邊不在鈑金端面上（端面應寬 {thickness:g} mm）：請選取鈑金端面的長邊")
        end_face, surface = pair
        n_end, n_surf = end_face.normalAt(), surface.normalAt()
        d = _unit(_vec((n_end.x, n_end.y, n_end.z)))
        n_s = _unit(_vec((n_surf.x, n_surf.y, n_surf.z)))
        e = _unit(p1 - p0)
        if abs(float(d @ e)) > 1e-6 or abs(float(n_s @ e)) > 1e-6:
            raise KernelError("所選的邊與鈑金端面不垂直，無法建立凸緣")
        if abs(float(d @ n_s)) > 1e-3:
            raise KernelError("所選的邊兩側的面不互相垂直，不是鈑金的端面")
        u = -n_s if flip else n_s
        shift = np.zeros(3) if float(u @ n_s) < 0 else -u * thickness
        segs.append(_Seg(index, p0, p1, e, float(np.linalg.norm(p1 - p0)), d, u, shift))
    return segs


def _chain(segs: list[_Seg]) -> list[_Seg]:
    """Order and orient ``segs`` into one continuous chain (the first edge keeps its direction)."""
    if len(segs) == 1:
        return segs
    ordered = [segs[0]]
    rest = segs[1:]

    def same(a: np.ndarray, b: np.ndarray) -> bool:
        return float(np.linalg.norm(a - b)) < 1e-5

    def flipped(s: _Seg) -> _Seg:
        return _Seg(s.index, s.end, s.start, -s.e, s.length, s.d, s.u, s.shift)

    progress = True
    while rest and progress:
        progress = False
        for s in list(rest):
            if same(ordered[-1].end, s.start):
                ordered.append(s)
            elif same(ordered[-1].end, s.end):
                ordered.append(flipped(s))
            elif same(ordered[0].start, s.end):
                ordered.insert(0, s)
            elif same(ordered[0].start, s.start):
                ordered.insert(0, flipped(s))
            else:
                continue
            rest.remove(s)
            progress = True
    if rest:
        raise KernelError("所選的邊沒有連成一條連續的鏈（相鄰的邊必須共用端點）")
    return ordered


# ---------------------------------------------------------------------------
# cutting helpers
# ---------------------------------------------------------------------------


def _perp_frame(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ref = np.array([1.0, 0.0, 0.0]) if abs(n[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    a = _unit(np.cross(n, ref))
    return a, np.cross(n, a)


def _half_space(point: np.ndarray, normal: np.ndarray, half: float, big: float) -> cq.Solid:
    """The box ``{x : (x - point) . normal in [0, big]}`` (wide ``half`` on both sides)."""
    a, b = _perp_frame(normal)
    return _box(point, a, b, normal, -half, half, -half, half, 0.0, big)


def _safe_cut(shape: cq.Shape, tool: cq.Shape) -> cq.Shape:
    try:
        return cut(shape, tool, keep_small_solids=True)
    except KernelError:
        return shape


def _miter_cut(solid: cq.Shape, point: np.ndarray, normal: np.ndarray, big: float) -> cq.Shape:
    """Remove everything of ``solid`` on the positive side of the plane through ``point``."""
    tool = _half_space(point, normal, big, big)
    try:
        return cut(solid, tool, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"斜接角落切割失敗：{exc}") from exc


def _corner_vectors(segs: list[_Seg], k: int) -> tuple[np.ndarray, np.ndarray]:
    """Vertex and miter-plane normal between segment ``k`` and ``k + 1``."""
    a, b = segs[k], segs[k + 1]
    t = a.e + b.e
    if float(np.linalg.norm(t)) < 1e-6:
        raise KernelError("相鄰的兩條邊折回成 180°，無法做斜接")
    return a.end, _unit(t)


def _segment_solid(
    seg: _Seg, face_fn, s0: float, s1: float, *, before: tuple | None, after: tuple | None, gap: float, big: float
) -> cq.Shape:
    """Extrude ``face_fn`` along the segment from ``s0`` to ``s1`` and miter the ends that meet another edge."""
    face = face_fn(seg, seg.outer(s0))
    solid = _extrude(face, seg.e * (s1 - s0))
    if after is not None:
        vertex, t = after
        solid = _miter_cut(solid, vertex + seg.shift * 0 - t * (gap / 2.0), t, big)
    if before is not None:
        vertex, t = before
        solid = _miter_cut(solid, vertex + t * (gap / 2.0), -t, big)
    return solid


# ---------------------------------------------------------------------------
# reliefs
# ---------------------------------------------------------------------------


def _relief_tool(
    seg: _Seg, kind: str, width: float, s_from: float, s_to: float, x_t: float, margin: float, thickness: float
) -> tuple[cq.Shape, list[cq.Shape]] | None:
    """Relief tool in the strip region beside a flange end (``s_from < s_to`` is the notch interval).

    Returns the tool and the pieces of it that must lie completely in material for the notch to be cut.
    """
    origin = seg.outer(0.0)
    if kind == "none" or width <= _TOL:
        return None
    box = _box(origin, seg.d, seg.u, seg.e, x_t, margin, 0.0, thickness, s_from, s_to)
    must = [_box(origin, seg.d, seg.u, seg.e, x_t, 0.0, 0.0, thickness, s_from, s_to)]
    if kind == "obround":
        centre = origin + seg.e * ((s_from + s_to) / 2.0) + seg.d * x_t
        cyl = cq.Solid.makeCylinder(width / 2.0, thickness, _cq(centre), _cq(seg.u))
        must.append(cyl)
        return fuse(box, cyl, keep_small_solids=True), must
    return box, must


def _relieve(shape: cq.Shape, notch: tuple[cq.Shape, list[cq.Shape]] | None) -> cq.Shape:
    """Cut the notch only where it lies completely in material (a notch that would run into a bend stays)."""
    if notch is None:
        return shape
    tool, must = notch
    for piece in must:
        try:
            inside = common(shape, piece)
        except KernelError:
            return shape
        if _volume(inside) < _volume(piece) * (1.0 - 1e-6):
            return shape
    return _safe_cut(shape, tool)


def _tear_width(thickness: float) -> float:
    return max(0.01, 0.02 * thickness)


def _relief_width(kind: str, width: float, thickness: float) -> float:
    if kind == "tear":
        return _tear_width(thickness)
    return width


# ---------------------------------------------------------------------------
# generic application
# ---------------------------------------------------------------------------


def _apply_chain(  # noqa: PLR0913, PLR0912, PLR0915
    shape: cq.Shape,
    segs: list[_Seg],
    face_fn,
    *,
    thickness: float,
    x_t: float,
    gap: float = 0.0,
    start_offset: float = 0.0,
    end_offset: float = 0.0,
    relief_type: str = "none",
    relief_width: float = 0.0,
    corner_relief: str = "none",
    corner_size: float = 0.0,
    reach: float = 0.0,
) -> cq.Shape:
    """Trim the strips for the bends, add one flange per segment (mitered) and cut reliefs."""
    if start_offset < 0 or end_offset < 0:
        raise KernelError("起點／終點偏移不可為負數")
    if gap < 0:
        raise KernelError("斜接間隙不可為負數")
    first, last = segs[0], segs[-1]
    if start_offset + (end_offset if len(segs) == 1 else 0.0) >= first.length - _TOL and len(segs) == 1:
        raise KernelError("起點／終點偏移加起來超過邊長，沒有留下凸緣寬度")
    if len(segs) > 1 and (start_offset >= first.length - _TOL or end_offset >= last.length - _TOL):
        raise KernelError("起點／終點偏移超過首尾邊的長度")
    margin = thickness * 0.05
    big = float(max(shape.BoundingBox().DiagonalLength, 1.0)) * 2.0 + 10.0 * (abs(x_t) + reach + thickness) + 50.0
    ext = 2.0 * (abs(x_t) + reach + thickness) + 5.0 * thickness + gap
    n = len(segs)
    corners: list[tuple | None] = [None] * (n + 1)  # corners[k] = corner before segment k (k = 1..n-1)
    for k in range(n - 1):
        corners[k + 1] = _corner_vectors(segs, k)

    ranges: list[tuple[float, float, float, float]] = []  # flange s0, s1, strip s0, s1
    for k, seg in enumerate(segs):
        s0 = start_offset if k == 0 else -ext
        s1 = seg.length - end_offset if k == n - 1 else seg.length + ext
        ranges.append((s0, s1, s0, s1))

    # 1. probe that the plate is deep enough for every strip
    if x_t < -_TOL:
        for seg in segs:
            probe = seg.outer(seg.length / 2.0) + seg.u * (thickness / 2.0) + seg.d * (x_t - 0.02 * thickness)
            if not shape.isInside(_cq(probe)):
                raise KernelError(f"鈑金平面太短，放不下彎折（需要從端面往內縮 {-x_t:.4g} mm）")

    result = shape
    # 2. corner reliefs go into the plate first, so that the flange bends fill their part again
    if corner_relief != "none" and corner_size > _TOL and x_t < -_TOL:
        for k in range(1, n):
            a, b = segs[k - 1], segs[k]
            if float(abs(a.d @ b.d)) > 0.99:
                continue
            apex = a.outer(a.length) - a.d * (-x_t) - b.d * (-x_t)
            if corner_relief == "circular":
                height = thickness + 2.0 * margin
                cyl = cq.Solid.makeCylinder(corner_size / 2.0, height, _cq(apex - a.u * margin), _cq(a.u))
                result = _safe_cut(result, cyl)
            elif corner_relief in ("obround", "tear"):
                # both run from the corner apex into the plate along the bisector of the two flange edges
                bis = -(a.d + b.d)
                bis = bis / float(np.linalg.norm(bis))
                if corner_relief == "obround":
                    # a slot of width ``corner_size`` and length twice that, one round end centred on the apex
                    plane = cq.Plane(origin=_cq(apex - a.u * margin), xDir=_cq(bis), normal=_cq(a.u))
                    slot = cq.Workplane(plane).center(corner_size / 2.0, 0.0).slot2D(2.0 * corner_size, corner_size).extrude(
                        thickness + 2.0 * margin
                    ).val()
                    result = _safe_cut(result, slot)
                else:
                    tw = _tear_width(thickness)
                    perp = np.cross(a.u, bis)
                    slit = _box(
                        apex - a.u * margin, bis, perp, a.u, -tw, corner_size, -tw / 2.0, tw / 2.0, 0.0,
                        thickness + 2.0 * margin,
                    )
                    result = _safe_cut(result, slit)
            else:
                half = corner_size / 2.0
                corner_tool = _box(
                    apex - a.d * half - b.d * half - a.u * margin, a.d, b.d, a.u, 0.0, corner_size, 0.0, corner_size,
                    0.0, thickness + 2.0 * margin,
                )
                result = _safe_cut(result, corner_tool)

    # 3. strips
    if x_t < -_TOL:
        for k, seg in enumerate(segs):
            _f0, _f1, s0, s1 = ranges[k]
            strip = _box(seg.outer(0.0), seg.d, seg.u, seg.e, x_t, margin, 0.0, thickness, s0, s1)
            before = corners[k] if k > 0 else None
            after = corners[k + 1] if k < n - 1 else None
            if after is not None:
                vertex, t = after
                strip = _miter_cut(strip, vertex, t, big)
            if before is not None:
                vertex, t = before
                strip = _miter_cut(strip, vertex, -t, big)
            try:
                result = cut(result, strip, keep_small_solids=True)
            except KernelError as exc:
                raise KernelError(f"鈑金平面太短，放不下彎折：{exc}") from exc

    # 4. reliefs beside flange ends that do not end on a chain corner
    kind = relief_type
    width = _relief_width(kind, relief_width, thickness)
    if x_t < -_TOL and kind != "none" and width > _TOL:
        ends: list[tuple[_Seg, float, float]] = [
            (first, first.length * 0 + start_offset - width, start_offset),
            (last, last.length - end_offset, last.length - end_offset + width),
        ]
        for seg, a, b in ends:
            tool = _relief_tool(seg, kind, width, a, b, x_t, margin, thickness)
            result = _relieve(result, tool)

    # 5. flanges
    for k, seg in enumerate(segs):
        s0, s1, _a, _b = ranges[k]
        solid = _segment_solid(
            seg, face_fn, s0, s1, before=corners[k] if k > 0 else None,
            after=corners[k + 1] if k < n - 1 else None, gap=gap, big=big,
        )
        if not solid.Solids():
            raise KernelError("斜接後凸緣沒有剩下材料（間隙太大？）")
        try:
            result = fuse(result, solid, keep_small_solids=True)
        except KernelError as exc:
            raise KernelError(f"凸緣與鈑金合併失敗：{exc}") from exc
    return result


# ---------------------------------------------------------------------------
# flange along an edge chain
# ---------------------------------------------------------------------------


def _profile_points(profile: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = [(float(x), float(z)) for x, z in profile]
    cleaned = [pts[0]]
    for p in pts[1:]:
        if math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) > _TOL:
            cleaned.append(p)
    if len(cleaned) < 2:
        raise KernelError("凸緣輪廓至少需要兩個不同的點")
    return cleaned


def flange_chain(  # noqa: PLR0913
    shape: cq.Shape,
    edge_indices: list[int],
    *,
    thickness: float,
    bend_radius: float,
    angle: float = 90.0,
    length: float | None = None,
    length_from: str = "outer_virtual",
    position: str = "material_inside",
    flip: bool = False,
    profile: list[tuple[float, float]] | None = None,
    gap: float = 0.0,
    start_offset: float = 0.0,
    end_offset: float = 0.0,
    relief_type: str = "rectangular",
    relief_width: float = 0.0,
    corner_relief: str = "none",
    corner_size: float = 0.0,
) -> cq.Shape:
    """Flange along the straight sheet edges ``edge_indices`` (a continuous chain), mitered at the corners.

    Without ``profile`` the flange is the plain ``angle``/``length`` flange of the edge flange (same
    ``length_from`` and ``position`` meaning). ``profile`` is a polyline in the flange frame ``(x along the end
    face normal, z toward the bend side)`` starting at ``(0, 0)`` = the outer virtual sharp: its first
    segment must lean toward the bend side; every later vertex becomes a bend of ``bend_radius``.
    ``start_offset``/``end_offset`` shorten the flange from the ends of the chain; ``gap`` is the air between
    two mitered flanges.
    """
    _check_sheet(thickness, bend_radius)
    if position not in FLANGE_POSITIONS:
        raise KernelError(f"未知的凸緣位置 {position!r}（可用：{'、'.join(FLANGE_POSITIONS)}）")
    if relief_type not in RELIEF_TYPES:
        raise KernelError(f"未知的釋放槽類型 {relief_type!r}（可用：{'、'.join(RELIEF_TYPES)}）")
    if corner_relief not in CORNER_RELIEF_TYPES:
        raise KernelError(f"未知的角落釋放槽 {corner_relief!r}（可用：{'、'.join(CORNER_RELIEF_TYPES)}）")
    if not edge_indices:
        raise KernelError("沒有選取任何邊")
    segs = _chain(_frames(shape, list(edge_indices), thickness, flip))

    if profile is None:
        _check_angle(angle)
        if length is None or not (math.isfinite(length) and length > 0):
            raise KernelError(f"凸緣長度必須是有限的正數，目前為 {length!r}")
        if length_from not in LENGTH_FROM:
            raise KernelError(f"未知的凸緣長度基準 {length_from!r}（可用：{'、'.join(LENGTH_FROM)}）")
        x_t = _start_offset(position, thickness, bend_radius, angle)
        if length_from == "outer_virtual":
            straight = length - tangent_length(bend_radius + thickness, angle)
        elif length_from == "inner_virtual":
            straight = length - tangent_length(bend_radius, angle)
        else:
            straight = length
        if straight <= _TOL:
            raise KernelError(
                f"凸緣長度 {length:g} mm 太短：扣掉彎折後直段不足（至少要大於 {length - straight:g} mm）"
            )
        path = _section(x_t, thickness, bend_radius, angle, straight)

        def face_fn(seg: _Seg, origin: np.ndarray) -> cq.Face:
            return _section_face(path, origin, seg.d, seg.u)

        reach = straight + bend_radius + thickness
    else:
        pts = _profile_points(profile)
        first = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        a1 = math.degrees(math.atan2(first[1], first[0]))
        if not (0.0 < a1 <= 179.0):
            raise KernelError(
                f"凸緣輪廓的第一段必須往彎折側（{a1:.3g}° 不在 0～179° 之內）；輪廓第一段從端面外側虛擬交點出發，"
                "請改畫方向或使用「反向」"
            )
        x_t = _start_offset(position, thickness, bend_radius, a1)
        vx = x_t + tangent_length(bend_radius + thickness, a1)
        local = [(vx - tangent_length(bend_radius + thickness, a1), 0.0)]
        local += [(vx + x - pts[0][0], z - pts[0][1]) for x, z in pts]
        reach = float(max(math.hypot(p[0], p[1]) for p in local)) + bend_radius + thickness

        def face_fn(seg: _Seg, origin: np.ndarray) -> cq.Face:
            nrm = np.cross(seg.d, seg.u)
            pts3 = [origin + seg.d * x + seg.u * z for x, z in local]
            return bent_section_face(
                [(float(p[0]), float(p[1]), float(p[2])) for p in pts3],
                (float(nrm[0]), float(nrm[1]), float(nrm[2])),
                thickness=thickness, bend_radius=bend_radius, side=1,
            )

    return _apply_chain(
        shape, segs, face_fn, thickness=thickness, x_t=x_t, gap=gap, start_offset=start_offset,
        end_offset=end_offset, relief_type=relief_type, relief_width=relief_width, corner_relief=corner_relief,
        corner_size=corner_size, reach=reach,
    )


def edge_length(shape: cq.Shape, edge_index: int) -> float:
    """Length of the straight edge ``edge_index``."""
    infos = list_edges(shape)
    if not 0 <= edge_index < len(infos):
        raise KernelError(f"邊編號 {edge_index} 超出範圍")
    return float(infos[edge_index].length)


def profile_to_local(
    shape: cq.Shape,
    edge_indices: list[int],
    points: list[tuple[float, float, float]],
    *,
    thickness: float,
    flip: bool = False,
) -> list[tuple[float, float]]:
    """Express a 3D profile polyline in the flange frame of the first edge of the chain.

    The end of ``points`` nearer to that edge's line becomes the origin ``(0, 0)`` (the outer virtual sharp of the
    flange); ``x`` runs along the end face normal (away from the material), ``z`` toward the bend side.
    """
    segs = _chain(_frames(shape, list(edge_indices), thickness, flip))
    first = segs[0]
    pts = [_vec(p) for p in points]
    if len(pts) < 2:
        raise KernelError("凸緣輪廓至少需要兩個點")

    def distance(p: np.ndarray) -> float:
        rel = p - first.start
        return float(np.linalg.norm(rel - first.e * float(rel @ first.e)))

    if distance(pts[-1]) < distance(pts[0]) - 1e-9:
        pts.reverse()
    return [(float((p - pts[0]) @ first.d), float((p - pts[0]) @ first.u)) for p in pts]


# ---------------------------------------------------------------------------
# hems
# ---------------------------------------------------------------------------


def hem(  # noqa: PLR0913
    shape: cq.Shape,
    edge_indices: list[int],
    *,
    thickness: float,
    kind: str = "closed",
    length: float = 10.0,
    gap: float = 2.0,
    radius: float = 1.0,
    angle: float | None = None,
    position: str = "material_inside",
    flip: bool = False,
    start_offset: float = 0.0,
    end_offset: float = 0.0,
    relief_type: str = "rectangular",
    relief_width: float = 0.0,
) -> cq.Shape:
    """Fold the sheet edge(s) back over the sheet: 摺邊.

    ``closed`` keeps :data:`CLOSED_HEM_GAP` of air, ``open`` leaves ``gap`` (the bend's inner diameter),
    ``teardrop`` bends ``angle`` (default 215 degrees) around ``radius`` and ``rolled`` bends ``angle`` (default
    270) around ``radius`` without a straight leg. ``length`` of a closed/open hem is the extent of the folded leg from the
    outside of the fold (the original edge); for a teardrop it is the straight leg after the bend.
    """
    _check_sheet(thickness, 0.0)
    if kind not in HEM_TYPES:
        raise KernelError(f"未知的摺邊類型 {kind!r}（可用：{'、'.join(HEM_TYPES)}）")
    if position not in ("material_inside", "bend_outside"):
        raise KernelError("摺邊的位置只能是 material_inside（材料在內）或 bend_outside（彎折在外）")
    if not edge_indices:
        raise KernelError("沒有選取任何邊")
    if kind in ("closed", "open"):
        theta = 180.0
        r_in = (CLOSED_HEM_GAP if kind == "closed" else float(gap)) / 2.0
        if kind == "open" and not (math.isfinite(gap) and gap > 0):
            raise KernelError(f"開放摺邊的間隙必須是正數，目前為 {gap!r}")
    else:
        theta = float(angle) if angle is not None else (215.0 if kind == "teardrop" else 270.0)
        r_in = float(radius)
        if not (math.isfinite(r_in) and r_in > 0):
            raise KernelError(f"摺邊半徑必須是正數，目前為 {radius!r}")
        if not 180.0 <= theta < 359.0 if kind == "teardrop" else not 90.0 < theta < 359.0:
            raise KernelError("淚滴形摺邊的角度需在 180～359° 之間，捲邊需在 90～359° 之間")
    r_out = r_in + thickness
    if kind in ("closed", "open"):
        if not (math.isfinite(length) and length > 0):
            raise KernelError(f"摺邊長度必須是有限的正數，目前為 {length!r}")
        straight = length - r_out
        if straight <= _TOL:
            raise KernelError(f"摺邊長度 {length:g} mm 太短：至少要大於彎折外半徑 {r_out:.4g} mm")
    elif kind == "teardrop":
        if not (math.isfinite(length) and length > 0):
            raise KernelError(f"摺邊長度必須是有限的正數，目前為 {length!r}")
        straight = length
    else:
        straight = 0.0
    x_t = -r_out if position == "material_inside" else 0.0
    path = _section(x_t, thickness, r_in, theta, straight)
    segs = _chain(_frames(shape, list(edge_indices), thickness, flip))

    def face_fn(seg: _Seg, origin: np.ndarray) -> cq.Face:
        return _section_face(path, origin, seg.d, seg.u)

    before = _volume(shape)
    result = _apply_chain(
        shape, segs, face_fn, thickness=thickness, x_t=x_t, start_offset=start_offset, end_offset=end_offset,
        relief_type=relief_type, relief_width=relief_width, reach=straight + 2.0 * r_out,
    )
    # the hem must not run into the sheet: the volume added must equal the folded material
    expected = _hem_area(thickness, r_in, theta, straight) * sum(
        s.length for s in segs
    ) - (thickness * (-x_t) * sum(s.length for s in segs) if x_t < 0 else 0.0)
    ends = start_offset + end_offset
    if ends == 0.0 and abs((_volume(result) - before) - expected) > max(1e-3, 1e-4 * abs(expected)) + 1e-6 * before:
        raise KernelError("摺邊與鈑金互相干涉（摺回的部分碰到鈑金，請加大間隙或半徑，或縮短摺邊長度）")
    if not result.isValid():
        raise KernelError("摺邊結果無效")
    return result


def _hem_area(thickness: float, r_in: float, theta_deg: float, straight: float) -> float:
    """Cross-section area of the bend sector plus the straight leg."""
    return math.radians(theta_deg) * thickness * (r_in + thickness / 2.0) + straight * thickness


# ---------------------------------------------------------------------------
# closed corner
# ---------------------------------------------------------------------------


def _outward_normal(shape: cq.Shape, face: cq.Face, thickness: float) -> tuple[np.ndarray, np.ndarray]:
    """``(normal pointing out of the material, a point on the face)`` of a planar face."""
    n = face.normalAt()
    normal = _unit(_vec((n.x, n.y, n.z)))
    centre = _vec(face.Center())
    if shape.isInside(_cq(centre + normal * 0.02 * thickness)):
        normal = -normal
    return normal, centre


def closed_corner(
    shape: cq.Shape,
    cap_face: int,
    wall_face: int,
    *,
    thickness: float,
    gap: float = 0.1,
    corner_type: str = "butt",
) -> cq.Shape:
    """Close the corner between two adjacent flanges by extending the end of one of them.

    ``cap_face`` is the free planar end face of the flange to extend (its section at the corner, facing the
    other flange); ``wall_face`` is a planar face of the neighbouring flange's wall that faces it. The cap is
    extruded along its outward normal until ``gap`` short of the wall's near face (``butt``, 對接) or until it
    reaches the wall's far face (``overlap``, 重疊: the extension runs through the wall's thickness).
    """
    _check_sheet(thickness, 0.0)
    if corner_type not in CORNER_TYPES:
        raise KernelError(f"未知的閉合角落類型 {corner_type!r}（可用：{'、'.join(CORNER_TYPES)}）")
    if not (math.isfinite(gap) and gap >= 0):
        raise KernelError(f"閉合角落的間隙不可為負數，目前為 {gap!r}")
    if cap_face == wall_face:
        raise KernelError("閉合角落需要兩個不同的面（要延伸的凸緣端面、相鄰凸緣的壁面）")
    cap = get_face(shape, cap_face)
    wall = get_face(shape, wall_face)
    if cap.geomType() != "PLANE" or wall.geomType() != "PLANE":
        raise KernelError("閉合角落需要選取平面（不能是彎折處的曲面）")
    n_cap, c_cap = _outward_normal(shape, cap, thickness)
    n_wall, c_wall = _outward_normal(shape, wall, thickness)
    if abs(abs(float(n_cap @ n_wall)) - 1.0) > 1e-3:
        raise KernelError("兩個面必須互相平行（端面要朝向相鄰凸緣的壁面）")
    near_plane = float((c_wall - c_cap) @ n_cap)
    far_plane = near_plane - thickness * float(n_wall @ n_cap)
    near, far = min(near_plane, far_plane), max(near_plane, far_plane)
    if near <= _TOL:
        raise KernelError("相鄰凸緣的壁面不在端面的前方，無法延伸（請確認選取順序：先端面、後壁面）")
    reach = near - gap if corner_type == "butt" else far
    if reach <= _TOL:
        raise KernelError(f"間隙 {gap:g} mm 太大：端面與壁面只相距 {near:.4g} mm")
    try:
        solid = cq.Solid.extrudeLinear(cap.outerWire(), cap.innerWires(), _cq(n_cap * reach))
        result = fuse(shape, solid, keep_small_solids=True)
    except KernelError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"閉合角落延伸失敗：{exc}") from exc
    if not result.isValid():
        raise KernelError("閉合角落結果無效")
    if _volume(result) <= _volume(shape) + 1e-9:
        raise KernelError("閉合角落沒有增加任何材料（端面與壁面之間沒有空隙？）")
    return result
