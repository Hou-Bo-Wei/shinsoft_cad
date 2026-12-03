"""Local unfold and fold of sheet-metal bends (展開 / 摺疊, Wave AJ).

``unfold`` flattens the chosen bends of a sheet-metal solid in 3D: the part on the fixed face's side stays, every
chosen bend becomes a flat strip of the bend allowance ``pi * (R + K*T) * angle`` and the flanges behind it move
rigidly (the rest of the part keeps its bends). Normal features (a cut sketch across the flat strip) can then be
added; ``fold`` brings the part back: the rigid pieces move back with the inverse transform and the bend zone is the
original bend with the material that was cut out of the strip removed again, mapped onto the arc (a cut is mapped
by its extent along the strip and the axis, so cuts with straight sides parallel / perpendicular to the bend are
exact and oblique ones are approximated by their bounding rectangle).

Both directions are driven by :class:`Plan`, an analysis of the *folded* part (``analyze``). The bends must span the
whole width of the sheet (no relief beside them) so that two radial cutting faces separate the pieces.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cadquery as cq
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
from OCP.TopTools import TopTools_ListOfShape

from shincad.kernel.booleans import common, cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.sheetmetal import (
    _box,
    _cylinder_of,
    _face_normal_at,
    _polygon_face,
    _rotation_matrix,
    _transform,
    _translation_matrix,
    _unit,
    _vec,
    bend_allowance,
)
from shincad.kernel.surfaces import interior_point
from shincad.kernel.topology import get_face, list_edges, list_faces

__all__ = ["Plan", "analyze", "bend_faces", "fold", "unfold"]

_TOL = 1e-4
_PAD = 0.05  # how far the cutting faces stick out of the sheet section (mm)


@dataclass
class _Side:
    comp: int
    face: int
    point: np.ndarray  # middle of the tangent line (folded part)
    normal: np.ndarray  # outward normal of the flat face
    centre: np.ndarray  # a point inside the flat face


@dataclass
class _Bend:
    face: int
    sides: tuple[_Side, _Side]
    axis_point: np.ndarray
    axis_dir: np.ndarray
    r_in: float
    r_out: float
    theta: float
    allowance: float
    a0: float  # axial extent relative to the axis point
    a1: float
    mid: np.ndarray | None = None  # a point on the bend's cylinder face
    piece: cq.Shape | None = None
    # filled while the matrices are propagated
    parent: int = -1  # index into sides
    sign: float = 1.0
    shift: np.ndarray | None = None
    frame: tuple | None = None  # flat strip frame (origin, axial, along, depth)


@dataclass
class Plan:
    """Analysis of a folded sheet-metal solid with the bends to unfold."""

    thickness: float
    k_factor: float
    comps: list[cq.Shape]
    comp_points: list[np.ndarray]
    bends: list[_Bend]
    matrices: list[np.ndarray] = field(default_factory=list)

    # -- flat state ----------------------------------------------------------------------------------

    def strip_box(self, bend: _Bend) -> cq.Shape:
        origin, axial, along, depth = bend.frame  # type: ignore[misc]
        return _box(origin, axial, along, depth, 0.0, bend.a1 - bend.a0, 0.0, bend.allowance, 0.0, self.thickness)

    def _quad(self, bend: _Bend, offset: float) -> cq.Face:
        origin, axial, along, depth = bend.frame  # type: ignore[misc]
        base = origin + along * offset
        pad = _PAD * max(self.thickness, 1.0)
        x0, x1 = -pad, bend.a1 - bend.a0 + pad
        z0, z1 = -pad, self.thickness + pad
        pts = [base + axial * x + depth * z for x, z in ((x0, z0), (x1, z0), (x1, z1), (x0, z1))]
        return _polygon_face(pts)

    def flat_cutters(self) -> list[cq.Face]:
        out = []
        for bend in self.bends:
            out.append(self._quad(bend, 0.0))
            out.append(self._quad(bend, bend.allowance))
        return out


# ---------------------------------------------------------------------------
# analysis
# ---------------------------------------------------------------------------


def _split(shape: cq.Shape, tools: list[cq.Face]) -> list[cq.Shape]:
    args = TopTools_ListOfShape()
    args.Append(shape.wrapped)
    tool_list = TopTools_ListOfShape()
    for tool in tools:
        tool_list.Append(tool.wrapped)
    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(args)
    splitter.SetTools(tool_list)
    splitter.Build()
    if not splitter.IsDone():
        raise KernelError("用切割面分開鈑金失敗")
    return list(cq.Shape.cast(splitter.Shape()).Solids())


def _distance(shape: cq.Shape, point: np.ndarray) -> float:
    return float(shape.distance(cq.Vertex.makeVertex(float(point[0]), float(point[1]), float(point[2]))))


def _surface_graph(shape: cq.Shape):  # type: ignore[no-untyped-def]
    faces = shape.Faces()
    infos = list_faces(shape)
    edge_infos = list_edges(shape)
    edges = shape.Edges()
    kinds = [i.surface_type for i in infos]
    adjacency: dict[int, list[tuple[int, int]]] = {}
    for edge in edge_infos:
        if len(edge.face_indices) != 2:
            continue
        a, b = edge.face_indices
        if kinds[a] not in ("plane", "cylinder") or kinds[b] not in ("plane", "cylinder"):
            continue
        mid = _vec(edges[edge.index].positionAt(0.5))
        if float(_face_normal_at(faces[a], mid) @ _face_normal_at(faces[b], mid)) > math.cos(math.radians(2.0)):
            adjacency.setdefault(a, []).append((b, edge.index))
            adjacency.setdefault(b, []).append((a, edge.index))
    return faces, infos, edge_infos, kinds, adjacency


def _component(start: int, adjacency: dict[int, list[tuple[int, int]]], blocked: set[int] = frozenset()) -> set[int]:  # type: ignore[assignment]
    seen = {start}
    stack = [start]
    while stack:
        cur = stack.pop()
        for other, _e in adjacency.get(cur, []):
            if other not in seen and other not in blocked:
                seen.add(other)
                stack.append(other)
    return seen


def bend_faces(shape: cq.Shape, fixed_face: int) -> list[int]:
    """Every bend cylinder (on the fixed face's side of the sheet) reachable from the fixed face."""
    _faces, infos, _e, kinds, adjacency = _surface_graph(shape)
    if kinds[fixed_face] != "plane":
        raise KernelError("固定面必須是鈑金的平面")
    members = _component(fixed_face, adjacency)
    return sorted(i for i in members if kinds[i] == "cylinder")


def analyze(
    shape: cq.Shape, *, thickness: float, k_factor: float, fixed_face: int, bends: list[int] | None = None
) -> Plan:
    """Analyse ``shape`` for unfolding ``bends`` (cylinder face indices; default: every bend) from ``fixed_face``."""
    if shape is None or not shape.Solids():
        raise KernelError("沒有鈑金實體可以展開")
    if not (math.isfinite(thickness) and thickness > 0):
        raise KernelError(f"板厚必須是有限的正數，目前為 {thickness!r}")
    faces, infos, edge_infos, kinds, adjacency = _surface_graph(shape)
    if not 0 <= fixed_face < len(faces) or kinds[fixed_face] != "plane":
        raise KernelError("固定面必須是鈑金的平面")
    members = _component(fixed_face, adjacency)
    all_bends = sorted(i for i in members if kinds[i] == "cylinder")
    chosen: list[int] = []
    for index in bends if bends else all_bends:
        if not 0 <= index < len(faces) or kinds[index] != "cylinder":
            raise KernelError("所選的不是彎折（圓柱面）")
        if index in members:
            chosen.append(index)
            continue
        # the other surface of the same bend: same axis, radius differs by one thickness
        p0, d0, r0 = _cylinder_of(faces[index])
        match = None
        for other in all_bends:
            p1, d1, r1 = _cylinder_of(faces[other])
            if float(np.linalg.norm(np.cross(_unit(d0), _unit(d1)))) > 1e-6:
                continue
            rel = p1 - p0
            if float(np.linalg.norm(rel - _unit(d0) * float(rel @ _unit(d0)))) > 1e-4:
                continue
            if abs(abs(r0 - r1) - thickness) < 1e-3 * max(1.0, thickness):
                match = other
                break
        if match is None:
            raise KernelError("所選的彎折和固定面不在鈑金的同一側，也找不到它在這一側的對應彎折")
        chosen.append(match)
    chosen = list(dict.fromkeys(chosen))
    if not chosen:
        raise KernelError("沒有可以展開的彎折")

    # rigid components: the surface graph without the chosen bends
    comp_of: dict[int, int] = {}
    comp_faces: list[set[int]] = []
    for face in sorted(members):
        if face in chosen or face in comp_of:
            continue
        cid = len(comp_faces)
        group = _component(face, adjacency, blocked=set(chosen))
        group -= set(chosen)
        comp_faces.append(group)
        for g in group:
            comp_of[g] = cid

    bend_list: list[_Bend] = []
    for face_index in chosen:
        cyl = faces[face_index]
        axis_point, axis_dir, radius = _cylinder_of(cyl)
        axis_dir = _unit(axis_dir)
        lines = []
        for other, edge_index in adjacency.get(face_index, []):
            info = edge_infos[edge_index]
            if info.curve_type != "line" or info.direction is None:
                continue
            if float(np.linalg.norm(np.cross(_vec(info.direction), axis_dir))) > 1e-4:
                continue
            lines.append((other, edge_index))
        if len(lines) != 2 or any(kinds[o] != "plane" for o, _e in lines):
            raise KernelError("這個彎折沒有被兩個平面夾住（可能是捲邊或轉角彎折），不能局部展開")
        sides = []
        for other, edge_index in lines:
            info = edge_infos[edge_index]
            mid = (_vec(info.start) + _vec(info.end)) / 2.0
            n = _unit(_vec(infos[other].normal))  # type: ignore[arg-type]
            sides.append(_Side(comp_of[other], other, mid, n, np.array(interior_point(faces[other]))))
        if sides[0].comp == sides[1].comp:
            raise KernelError("彎折兩側的平面屬於同一個剛體（鈑金有封閉迴路），不能展開")
        surface = BRepAdaptor_Surface(cyl.wrapped)
        mid_pt = surface.Value(
            (surface.FirstUParameter() + surface.LastUParameter()) / 2.0,
            (surface.FirstVParameter() + surface.LastVParameter()) / 2.0,
        )
        arc_mid = np.array([mid_pt.X(), mid_pt.Y(), mid_pt.Z()])
        inner = float(_face_normal_at(cyl, arc_mid) @ (axis_point - arc_mid)) > 0
        r_in, r_out = (radius, radius + thickness) if inner else (radius - thickness, radius)
        if r_in < -1e-6:
            raise KernelError("彎折半徑比板厚小，這不是可展開的鈑金彎折")
        r_in = max(r_in, 0.0)

        def radial(p: np.ndarray) -> np.ndarray:
            rel = p - axis_point
            return _unit(rel - axis_dir * float(rel @ axis_dir))

        r1, r2 = radial(sides[0].point), radial(sides[1].point)
        theta = math.acos(max(-1.0, min(1.0, float(r1 @ r2))))
        sweep = abs(float(surface.LastUParameter()) - float(surface.FirstUParameter()))
        if theta > math.pi - 0.05 or abs(sweep - (2.0 * math.pi - theta)) < 1e-3:
            theta = sweep
        if theta < 1e-6:
            raise KernelError("彎折角度太小，無法展開")
        spans = [float(axis_dir @ (_vec((v.X, v.Y, v.Z)) - axis_point)) for v in cyl.Vertices()]
        bend_list.append(
            _Bend(
                face_index, (sides[0], sides[1]), axis_point, axis_dir, r_in, r_out, theta,
                bend_allowance(r_in, thickness, k_factor, math.degrees(theta)), min(spans), max(spans), arc_mid,
            )
        )

    # cut the solid at the tangent lines of the chosen bends
    cutters: list[cq.Face] = []
    pad = _PAD * max(thickness, 1.0)
    for bend in bend_list:
        for side in bend.sides:
            rel = side.point - bend.axis_point
            rdir = _unit(rel - bend.axis_dir * float(rel @ bend.axis_dir))
            pts = []
            for x, rho in (
                (bend.a0 - pad, bend.r_in - pad), (bend.a1 + pad, bend.r_in - pad),
                (bend.a1 + pad, bend.r_out + pad), (bend.a0 - pad, bend.r_out + pad),
            ):
                pts.append(bend.axis_point + bend.axis_dir * x + rdir * rho)
            cutters.append(_polygon_face(pts))
    pieces = _split(shape, cutters)
    if len(pieces) != len(comp_faces) + len(bend_list):
        raise KernelError(
            f"沿彎折的切線把鈑金分開後得到 {len(pieces)} 塊，預期 {len(comp_faces) + len(bend_list)} 塊；"
            "彎折兩側的鈑金寬度必須和彎折一樣寬（旁邊有釋放槽或凸耳的彎折不支援局部展開）"
        )
    used: set[int] = set()
    for bend in bend_list:
        probe = bend.mid
        hit = [i for i, p in enumerate(pieces) if i not in used and _distance(p, probe) < _TOL]
        if not hit:
            raise KernelError("找不到彎折的實體")
        bend.piece = pieces[hit[0]]
        used.add(hit[0])
    comps: list[cq.Shape | None] = [None] * len(comp_faces)
    comp_points: list[np.ndarray] = []
    for cid, group in enumerate(comp_faces):
        planar = [f for f in sorted(group) if kinds[f] == "plane"]
        probe = np.array(interior_point(faces[planar[0]]))
        comp_points.append(probe)
        hit = [i for i, p in enumerate(pieces) if i not in used and _distance(p, probe) < _TOL]
        if not hit:
            raise KernelError("切開後找不到一塊平板對應的實體")
        comps[cid] = pieces[hit[0]]
        used.add(hit[0])
    plan = Plan(thickness, k_factor, [c for c in comps if c is not None], comp_points, bend_list)
    _propagate(plan, fixed_face, comp_of)
    return plan


def _propagate(plan: Plan, fixed_face: int, comp_of: dict[int, int]) -> None:
    """Matrices of the rigid components (identity for the fixed face's one) and the flat strip of every bend."""
    t = plan.thickness
    root = comp_of[fixed_face]
    matrices: dict[int, np.ndarray] = {root: np.eye(4)}
    remaining = list(plan.bends)
    progressed = True
    while remaining and progressed:
        progressed = False
        for bend in list(remaining):
            known = [s for s in range(2) if bend.sides[s].comp in matrices]
            if not known:
                continue
            if len(known) == 2:
                raise KernelError("鈑金有封閉的迴路（彎折接回已展開的面），無法展開")
            ps = known[0]
            parent, child = bend.sides[ps], bend.sides[1 - ps]
            mp = matrices[parent.comp]
            rot = mp[:3, :3]
            ax_pt = rot @ bend.axis_point + mp[:3, 3]
            ax_dir = _unit(rot @ bend.axis_dir)
            pa = rot @ parent.point + mp[:3, 3]
            n_p = _unit(rot @ parent.normal)
            chosen = None
            for sign in (1.0, -1.0):
                unbend = _rotation_matrix(ax_pt, ax_dir, sign * bend.theta) @ mp
                n_c = unbend[:3, :3] @ child.normal
                meet = unbend[:3, :3] @ child.point + unbend[:3, 3]
                off = meet - pa
                off = off - ax_dir * float(off @ ax_dir)
                if float(n_c @ n_p) > 0.99 and float(np.linalg.norm(off)) < max(1e-5, t * 1e-3):
                    chosen = (sign, unbend)
                    break
            if chosen is None:
                raise KernelError("無法把彎折另一側的平面轉到與固定側共面，鈑金可能不是等厚的彎折結構")
            sign, rotated = chosen
            centre = rotated[:3, :3] @ child.centre + rotated[:3, 3]
            away = centre - pa
            away = away - ax_dir * float(away @ ax_dir)
            away = away - n_p * float(away @ n_p)
            shift = _unit(away)
            matrices[child.comp] = _translation_matrix(shift * bend.allowance) @ rotated
            t_pa = float((parent.point - bend.axis_point) @ bend.axis_dir)
            origin = pa + ax_dir * (bend.a0 - t_pa)
            bend.parent, bend.sign, bend.shift = ps, sign, shift
            bend.frame = (origin, ax_dir, shift, -n_p)
            remaining.remove(bend)
            progressed = True
    if remaining or len(matrices) != len(plan.comps):
        raise KernelError("有些彎折或平板和固定面不相連，無法展開")
    plan.matrices = [matrices[i] for i in range(len(plan.comps))]


# ---------------------------------------------------------------------------
# unfold / fold
# ---------------------------------------------------------------------------


def unfold(plan: Plan) -> cq.Shape:
    """The solid with the plan's bends flattened (rigid pieces moved, strips of the bend allowance in between)."""
    parts: list[cq.Shape] = []
    for comp, matrix in zip(plan.comps, plan.matrices):
        parts.append(_transform(comp, matrix))
    for bend in plan.bends:
        parts.append(plan.strip_box(bend))
    result = parts[0]
    for part in parts[1:]:
        try:
            result = fuse(result, part, keep_small_solids=True)
        except KernelError as exc:
            raise KernelError(f"展開後的零件合併失敗：{exc}") from exc
    if not result.isValid():
        raise KernelError("展開結果無效")
    return result


def _local_bbox(solid: cq.Shape, origin: np.ndarray, axes: tuple[np.ndarray, ...]) -> tuple[tuple[float, float], ...]:
    lows = [math.inf] * 3
    highs = [-math.inf] * 3
    for v in solid.Vertices():
        rel = np.array([v.X, v.Y, v.Z]) - origin
        for i, axis in enumerate(axes):
            c = float(rel @ axis)
            lows[i], highs[i] = min(lows[i], c), max(highs[i], c)
    return tuple((lows[i], highs[i]) for i in range(3))


def _sector(bend: _Bend, rho0: float, rho1: float, c0: float, c1: float, ang0: float, ang1: float) -> cq.Shape:
    """Annular sector of the bend: radius ``rho0..rho1``, axis ``c0..c1``, angle ``ang0..ang1`` (from the first tangent)."""
    first = bend.sides[0]
    rel = first.point - bend.axis_point
    r_dir = _unit(rel - bend.axis_dir * float(rel @ bend.axis_dir))
    # direction of increasing angle: from the first tangent toward the second
    rel2 = bend.sides[1].point - bend.axis_point
    r2 = _unit(rel2 - bend.axis_dir * float(rel2 @ bend.axis_dir))
    sgn = 1.0 if float(np.cross(r_dir, r2) @ bend.axis_dir) >= 0 else -1.0
    start = _rotation_matrix(np.zeros(3), bend.axis_dir, sgn * ang0)[:3, :3] @ r_dir
    pts = [
        bend.axis_point + bend.axis_dir * c + start * rho
        for c, rho in ((c0, rho0), (c1, rho0), (c1, rho1), (c0, rho1))
    ]
    return _revolve_face(_polygon_face(pts), bend, sgn * (ang1 - ang0))


def _revolve_face(face: cq.Face, bend: _Bend, angle: float) -> cq.Shape:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt

    ax = gp_Ax1(gp_Pnt(*[float(v) for v in bend.axis_point]), gp_Dir(*[float(v) for v in bend.axis_dir]))
    maker = BRepPrimAPI_MakeRevol(face.wrapped, ax, float(angle))
    maker.Build()
    return cq.Shape.cast(maker.Shape())


def fold(plan: Plan, current: cq.Shape) -> cq.Shape:
    """Fold the unfolded (and since modified) solid ``current`` back along the plan's bends."""
    t = plan.thickness
    cutters = plan.flat_cutters()
    pieces = _split(current, cutters)
    comp_regions = [_transform(c, m) for c, m in zip(plan.comps, plan.matrices)]
    strips = [plan.strip_box(b) for b in plan.bends]
    strip_pieces: list[list[cq.Shape]] = [[] for _ in strips]
    comp_pieces: list[list[cq.Shape]] = [[] for _ in plan.comps]
    for piece in pieces:
        vol = float(piece.Volume())
        placed = False
        for i, strip in enumerate(strips):
            try:
                inside = float(common(piece, strip).Volume())
            except KernelError:
                inside = 0.0
            if inside > vol * 0.999:
                strip_pieces[i].append(piece)
                placed = True
                break
        if placed:
            continue
        best, which = math.inf, -1
        for i, region in enumerate(comp_regions):
            d = float(piece.distance(region))
            if d < best:
                best, which = d, i
        if best > 1e-3 * max(1.0, t):
            raise KernelError("展開後的零件有一塊不屬於任何平板或彎折，無法摺疊")
        comp_pieces[which].append(piece)

    parts: list[cq.Shape] = []
    for i, group in enumerate(comp_pieces):
        inverse = np.linalg.inv(plan.matrices[i])
        for piece in group:
            parts.append(_transform(piece, inverse))
    for i, bend in enumerate(plan.bends):
        new_piece = bend.piece
        assert new_piece is not None
        if not strip_pieces[i]:
            continue  # the whole strip was cut away: nothing of the bend is left
        removed: cq.Shape = strips[i]
        for piece in strip_pieces[i]:
            removed = removed.cut(piece)
        origin, axial, along, depth = bend.frame  # type: ignore[misc]
        parent_inner = _parent_on_inner(bend)
        for solid in removed.Solids():
            if float(solid.Volume()) < 1e-9:
                continue
            (u0, u1), (a0, a1), (z0, z1) = _local_bbox(solid, origin, (along, axial, depth))
            u0, u1 = max(u0, 0.0), min(u1, bend.allowance)
            if u1 - u0 < 1e-9:
                continue
            if not parent_inner:  # depth 0 is the outer surface of the bend
                rho0, rho1 = bend.r_out - z1, bend.r_out - z0
            else:
                rho0, rho1 = bend.r_in + z0, bend.r_in + z1
            rho0, rho1 = max(rho0, bend.r_in), min(rho1, bend.r_out)
            # a cut that reaches a surface sticks out of it a little so that no sliver is left
            if rho0 <= bend.r_in + 1e-6 * t:
                rho0 = bend.r_in - 0.05 * t
            if rho1 >= bend.r_out - 1e-6 * t:
                rho1 = bend.r_out + 0.05 * t
            ang0, ang1 = bend.theta * u0 / bend.allowance, bend.theta * u1 / bend.allowance
            wedge = _sector(bend, rho0, rho1, bend.a0 + a0, bend.a0 + a1, ang0, ang1)
            try:
                new_piece = cut(new_piece, wedge, keep_small_solids=True)
            except KernelError as exc:
                raise KernelError(f"把切口映射回彎折失敗：{exc}") from exc
        if new_piece.Solids():
            parts.append(new_piece)
    if not parts:
        raise KernelError("摺疊後沒有剩下任何材料")
    result = parts[0]
    for part in parts[1:]:
        try:
            result = fuse(result, part, keep_small_solids=True)
        except KernelError as exc:
            raise KernelError(f"摺疊後的零件合併失敗：{exc}") from exc
    return result


def _parent_on_inner(bend: _Bend) -> bool:
    """True when the flat face on the parent side is the inner surface of the bend (the strip's depth 0 side)."""
    side = bend.sides[bend.parent]
    rel = side.point - bend.axis_point
    rel = rel - bend.axis_dir * float(rel @ bend.axis_dir)
    # the tangent point lies at the surface radius; the normal points away from (outer) or toward (inner) the axis
    return float(side.normal @ rel) < 0
