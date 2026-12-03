"""Mold tools (模具工具, Wave AJ): shrink, draft classification, parting line, shut-off and parting surfaces, tooling split.

The pull direction is the direction in which the *core* is withdrawn. A face whose outward normal has a positive
component along it (``n . pull > 0``, the faces the core forms: inner walls of a cup, its inner floor, a rim facing
the pull) is a *positive* face; one facing away is a *negative* face (formed by the cavity). The parting line is the
set of edges between a positive and a negative face. Everything is plain geometry on cadquery shapes; failures
raise :class:`KernelError` (zh-TW message).
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

import cadquery as cq
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
from OCP.TopTools import TopTools_ListOfShape

from shincad.kernel import deform
from shincad.kernel.booleans import cut
from shincad.kernel.errors import KernelError
from shincad.kernel.sheetmetal import _box, _unit, _vec
from shincad.kernel.surfaces import fill_surface
from shincad.kernel.topology import edge_index_of, get_edge, get_face, list_edges, list_faces

__all__ = [
    "DraftClass",
    "ToolingResult",
    "classify_faces",
    "oriented_box",
    "parting_edges",
    "parting_surface",
    "scale_shape",
    "shut_off_surfaces",
    "tooling_split",
]

Vec3 = tuple[float, float, float]
_SAMPLES = 4


# ---------------------------------------------------------------------------
# shrink
# ---------------------------------------------------------------------------


def scale_shape(shape: cq.Shape, factor: float, center: Vec3 = (0.0, 0.0, 0.0)) -> cq.Shape:
    """``shape`` scaled uniformly by ``factor`` about ``center``: the same routine as the ``scale`` feature's."""
    if not (math.isfinite(factor) and factor > 0):
        raise KernelError(f"縮放比例必須是有限的正數，目前為 {factor!r}")
    return deform.scale_shape(shape, (float(factor),) * 3, tuple(float(c) for c in center))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# draft classification
# ---------------------------------------------------------------------------


@dataclass
class DraftClass:
    """Draft class of every face for one pull direction."""

    pull: Vec3
    classes: list[str] = field(default_factory=list)  # per face: positive / negative / neutral / straddle
    angles: list[float] = field(default_factory=list)  # per face: draft angle of its mean normal (degrees, signed)

    def faces(self, kind: str) -> list[int]:
        return [i for i, c in enumerate(self.classes) if c == kind]


def _face_normals(face: cq.Face, kind: str, normal: Vec3 | None) -> list[np.ndarray]:
    if kind == "plane" and normal is not None:
        return [_unit(_vec(normal))]
    out: list[np.ndarray] = []
    try:
        u0, u1, v0, v1 = face._uvBounds()  # noqa: SLF001
    except Exception:  # noqa: BLE001
        u0 = u1 = v0 = v1 = 0.0
    for i in range(_SAMPLES + 1):
        for j in range(_SAMPLES + 1):
            u = u0 + (u1 - u0) * (i + 0.5) / (_SAMPLES + 1)
            v = v0 + (v1 - v0) * (j + 0.5) / (_SAMPLES + 1)
            try:
                point = face.positionAt(u, v)
                n = face.normalAt(point)
                out.append(_unit(np.array([n.x, n.y, n.z])))
            except Exception:  # noqa: BLE001
                continue
    if not out:
        n = face.normalAt()
        out.append(_unit(np.array([n.x, n.y, n.z])))
    return out


def classify_faces(shape: cq.Shape, pull: Vec3, *, min_draft: float = 0.5) -> DraftClass:
    """Classify the faces by draft against ``pull``: positive, negative, neutral (|draft| < ``min_draft``°) or straddle.

    The draft angle of a point is the angle between its surface and the pull direction's perpendicular: the angle
    ``asin(n . pull)``. Faces that have positive and negative points are *straddle* faces (parting-line candidates
    that need splitting), faces within ``min_draft`` of vertical (draft 0) are *neutral* (they need draft).
    """
    if shape is None or not shape.Faces():
        raise KernelError("沒有可分析的形狀")
    pull_v = _unit(np.array(pull, dtype=float))
    if float(np.linalg.norm(pull_v)) < 0.5:
        raise KernelError("拔模方向不可為零向量")
    limit = math.sin(math.radians(min_draft))
    result = DraftClass(tuple(float(c) for c in pull_v))  # type: ignore[arg-type]
    for index, info in enumerate(list_faces(shape)):
        face = get_face(shape, index)
        values = [float(n @ pull_v) for n in _face_normals(face, info.surface_type, info.normal)]
        mean = sum(values) / len(values)
        result.angles.append(math.degrees(math.asin(max(-1.0, min(1.0, mean)))))
        pos = any(v > limit for v in values)
        neg = any(v < -limit for v in values)
        if pos and neg:
            kind = "straddle"
        elif pos:
            kind = "positive"
        elif neg:
            kind = "negative"
        else:
            kind = "neutral"
        result.classes.append(kind)
    return result


def parting_edges(shape: cq.Shape, pull: Vec3, *, min_draft: float = 0.5, neutral: str = "ignore") -> list[int]:
    """Indices of the edges between a positive and a negative face.

    ``neutral`` says how faces without draft count: ``"ignore"`` (default), ``"positive"`` or ``"negative"``.
    """
    if neutral not in ("ignore", "positive", "negative"):
        raise KernelError(f"neutral 必須是 ignore、positive 或 negative，目前為 {neutral!r}")
    drafts = classify_faces(shape, pull, min_draft=min_draft)
    classes = [neutral if c == "neutral" and neutral != "ignore" else c for c in drafts.classes]
    found = []
    for edge in list_edges(shape):
        if len(edge.face_indices) != 2:
            continue
        a, b = (classes[i] for i in edge.face_indices)
        if {a, b} == {"positive", "negative"}:
            found.append(edge.index)
    return found


# ---------------------------------------------------------------------------
# loops of edges
# ---------------------------------------------------------------------------


def _key(p: cq.Vector) -> tuple[int, int, int]:
    return (round(p.x * 1e4), round(p.y * 1e4), round(p.z * 1e4))


def edge_loops(edges: list[cq.Edge]) -> list[list[cq.Edge]]:
    """Group ``edges`` into connected chains (closed loops or open chains), each in order."""
    by_vertex: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    for i, e in enumerate(edges):
        by_vertex[_key(e.startPoint())].append(i)
        by_vertex[_key(e.endPoint())].append(i)
    seen: set[int] = set()
    chains: list[list[cq.Edge]] = []
    for start in range(len(edges)):
        if start in seen:
            continue
        component = [start]
        seen.add(start)
        stack = [start]
        while stack:
            cur = stack.pop()
            for p in (edges[cur].startPoint(), edges[cur].endPoint()):
                for other in by_vertex[_key(p)]:
                    if other not in seen:
                        seen.add(other)
                        component.append(other)
                        stack.append(other)
        chains.append([edges[i] for i in sorted(component)])
    return chains


def _fresh_edge(edge: cq.Edge) -> cq.Edge:
    """The edge rebuilt from plain geometry (offsetting an edge that sits on a located shape misplaces the result)."""
    kind = edge.geomType()
    try:
        if kind == "LINE":
            return cq.Edge.makeLine(edge.startPoint(), edge.endPoint())
        if kind == "CIRCLE":
            if edge.IsClosed():
                return cq.Edge.makeCircle(edge.radius(), edge.arcCenter(), edge.normal())
            return cq.Edge.makeThreePointArc(edge.startPoint(), edge.positionAt(0.5), edge.endPoint())
        points = [edge.positionAt(i / 24.0) for i in range(25)]
        return cq.Edge.makeSpline(points)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"無法重建邊的幾何：{exc}") from exc


def _wire_of(chain: list[cq.Edge], *, fresh: bool = True) -> cq.Wire:
    try:
        return cq.Wire.assembleEdges([_fresh_edge(e) if fresh else e for e in chain])
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"無法把邊接成一條線：{exc}") from exc


def _closed(wire: cq.Wire) -> bool:
    return bool(wire.IsClosed())


# ---------------------------------------------------------------------------
# shut-off surfaces
# ---------------------------------------------------------------------------


def _through_hole_loops(shape: cq.Shape, pull: Vec3) -> list[list[cq.Edge]]:
    """Rim loops of the through holes along ``pull``: each is one loop of edges on the pull-facing side."""
    pull_v = _unit(np.array(pull, dtype=float))
    faces = list_faces(shape)
    edges = list_edges(shape)
    edge_objs = shape.Edges()
    loops: list[list[cq.Edge]] = []
    for fi, info in enumerate(faces):
        if info.surface_type != "plane" or info.normal is None:
            continue
        if float(_unit(_vec(info.normal)) @ pull_v) < 0.99:
            continue
        face = get_face(shape, fi)
        for wire in face.innerWires():
            rim = [edge_objs[_edge_index(shape, e)] for e in wire.Edges()]
            rim_idx = {_edge_index(shape, e) for e in wire.Edges()}
            walls = {i for e in rim_idx for i in edges[e].face_indices if i != fi}
            if not walls:
                continue
            # the walls must end on a loop of an opposite-facing planar face: a through hole
            far: set[int] = set()
            for e in edges:
                if e.index in rim_idx or not set(e.face_indices) & walls:
                    continue
                other = [i for i in e.face_indices if i not in walls]
                if other:
                    far.add(other[0])
                elif not set(e.face_indices) <= walls:
                    far.add(-1)
            opposite = [i for i in far if i >= 0 and faces[i].surface_type == "plane" and faces[i].normal is not None
                        and float(_unit(_vec(faces[i].normal)) @ pull_v) < -0.99]
            if opposite and len(opposite) == len(far):
                loops.append(rim)
    return loops


def _edge_index(shape: cq.Shape, edge: cq.Edge) -> int:
    return edge_index_of(shape, edge)


def _face_wires(shape: cq.Shape, face_index: int) -> list[tuple[bool, list[int]]]:
    """``(is_inner, edge indices)`` of every wire of the face."""
    face = get_face(shape, face_index)
    outer = face.outerWire()
    return [(not w.isSame(outer), [_edge_index(shape, e) for e in w.Edges()]) for w in face.Wires()]


def complete_loops(shape: cq.Shape, edge_indices: list[int]) -> list[list[int]]:
    """Group picked edges into closed loops; a chain that is only part of a face boundary is completed to that boundary.

    This lets a user click a single edge of a hole's rim: the whole rim becomes the loop. Chains that cannot be
    completed are returned as they are (the caller reports them as open).
    """
    edges = list_edges(shape)
    objs = [get_edge(shape, i) for i in edge_indices]
    loops: list[list[int]] = []
    for chain in edge_loops(objs):
        chain_idx = [_edge_index(shape, e) for e in chain]
        if _closed(_wire_of(chain, fresh=False)) if _assemblable(chain) else False:
            loops.append(chain_idx)
            continue
        found: list[int] | None = None
        faces = set.intersection(*[set(edges[i].face_indices) for i in chain_idx]) if chain_idx else set()
        candidates = sorted(faces)
        for want_inner in (True, False):
            for fi in candidates:
                for inner, wire_idx in _face_wires(shape, fi):
                    if inner == want_inner and set(chain_idx) <= set(wire_idx):
                        found = wire_idx
                        break
                if found:
                    break
            if found:
                break
        loops.append(found if found else chain_idx)
    return loops


def _assemblable(chain: list[cq.Edge]) -> bool:
    try:
        cq.Wire.assembleEdges(chain)
        return True
    except Exception:  # noqa: BLE001
        return False


def _hole_face(shape: cq.Shape, loop_idx: list[int]) -> cq.Face | None:
    """The face in which ``loop_idx`` is an inner wire (the surface a hole is cut in), if any."""
    edges = list_edges(shape)
    candidates = set.intersection(*[set(edges[i].face_indices) for i in loop_idx]) if loop_idx else set()
    for fi in sorted(candidates):
        for inner, wire_idx in _face_wires(shape, fi):
            if inner and set(wire_idx) == set(loop_idx):
                return get_face(shape, fi)
    return None


def shut_off_surfaces(
    shape: cq.Shape,
    pull: Vec3,
    *,
    edges: list[int] | None = None,
    mode: str = "planar",
) -> list[cq.Face]:
    """Faces that close the holes: ``planar`` (flat patch of a planar loop), ``filled`` (a fill surface that
    continues the surrounding face where the loop is a hole in a face) or ``auto`` (planar when the loop is flat).

    ``edges`` (edge indices; one edge of a loop is enough, the loop is completed along its face) picks the loops by
    hand; without them every through hole along ``pull`` is closed on its pull-facing side.
    """
    if mode not in ("planar", "filled", "auto"):
        raise KernelError(f"關閉曲面的方式必須是 planar、filled 或 auto，目前為 {mode!r}")
    if edges:
        loops_idx = complete_loops(shape, edges)
    else:
        loops = _through_hole_loops(shape, pull)
        if not loops:
            raise KernelError("沒有找到沿拔模方向的貫穿孔：請改用「邊」選取要關閉的封閉邊線")
        loops_idx = [[_edge_index(shape, e) for e in loop] for loop in loops]
    faces: list[cq.Face] = []
    for loop_idx in loops_idx:
        loop = [get_edge(shape, i) for i in loop_idx]
        try:
            wire = _wire_of(loop, fresh=False)
        except KernelError:
            raise KernelError("所選的邊沒有形成封閉的迴路，無法做關閉曲面") from None
        if not _closed(wire):
            raise KernelError("所選的邊沒有形成封閉的迴路，無法做關閉曲面")
        flat = None
        if mode in ("planar", "auto"):
            try:
                flat = cq.Face.makeFromWires(wire)
                if not flat.isValid() or flat.Area() < 1e-9:
                    flat = None
            except Exception:  # noqa: BLE001
                flat = None
            if flat is None and mode == "planar":
                raise KernelError("這個迴路不在同一個平面上，請改用 filled（填補）或 auto")
        if flat is not None:
            faces.append(flat)
            continue
        host = _hole_face(shape, loop_idx)
        patch = None
        if host is not None:
            try:
                patch = fill_surface(loop, [host] * len(loop))
            except KernelError:
                patch = None
        if patch is None:
            patch = fill_surface(loop)
        faces.extend(patch.Faces())
    return faces


# ---------------------------------------------------------------------------
# parting surface
# ---------------------------------------------------------------------------


def _loop_plane(wire: cq.Wire, pull_v: np.ndarray) -> bool:
    """True when ``wire`` is planar and its plane is perpendicular to the pull direction."""
    pts = [wire.positionAt(i / 24.0) for i in range(24)]
    base = np.array([pts[0].x, pts[0].y, pts[0].z])
    return all(abs(float((np.array([p.x, p.y, p.z]) - base) @ pull_v)) < 1e-6 * max(1.0, 1.0) + 1e-5 for p in pts)


def parting_surface(shape: cq.Shape, edge_indices: list[int], pull: Vec3, distance: float) -> list[cq.Face]:
    """The parting surface: from every loop of the parting line outward by ``distance`` (mm), ⟂ to the pull direction.

    Planar loops perpendicular to the pull direction give a flat ring from the loop to its offset; other chains
    are swept outward (away from the loop's centroid) as a ruled surface.
    """
    if not (math.isfinite(distance) and distance > 0):
        raise KernelError(f"分模面的延伸距離必須是有限的正數，目前為 {distance!r}")
    if not edge_indices:
        raise KernelError("沒有分模線的邊")
    pull_v = _unit(np.array(pull, dtype=float))
    objs = [get_edge(shape, i) for i in edge_indices]
    faces: list[cq.Face] = []
    for chain in edge_loops(objs):
        wire = _wire_of(chain)
        pts = [wire.positionAt(i / 48.0) for i in range(48)]
        arr = np.array([[p.x, p.y, p.z] for p in pts])
        centroid = arr.mean(axis=0)
        if _closed(wire) and _loop_plane(wire, pull_v):
            ring = _flat_ring(wire, distance)
            if ring is not None:
                faces.append(ring)
                continue
        for edge in chain:
            mid = edge.positionAt(0.5)
            rel = np.array([mid.x, mid.y, mid.z]) - centroid
            rel = rel - pull_v * float(rel @ pull_v)
            if float(np.linalg.norm(rel)) < 1e-9:
                raise KernelError("分模線太貼近中心，無法決定往外的方向")
            out = _unit(rel) * distance
            moved = edge.moved(cq.Location(cq.Vector(*out)))
            try:
                faces.append(cq.Face.makeRuledSurface(edge, moved))
            except Exception as exc:  # noqa: BLE001
                raise KernelError(f"分模面做不出來：{exc}") from exc
    if not faces:
        raise KernelError("分模面沒有產生任何面")
    return faces


def _flat_ring(wire: cq.Wire, distance: float) -> cq.Face | None:
    inner_area = None
    try:
        inner_area = cq.Face.makeFromWires(wire).Area()
    except Exception:  # noqa: BLE001
        return None
    for sign in (1.0, -1.0):
        try:
            outers = wire.offset2D(sign * distance, "intersection")
            outer = outers[0]
            area = cq.Face.makeFromWires(outer).Area()
        except Exception:  # noqa: BLE001
            continue
        if area > inner_area:
            face = cq.Face.makeFromWires(outer, [wire])
            if face.isValid():
                return face
    return None


# ---------------------------------------------------------------------------
# tooling split
# ---------------------------------------------------------------------------


def _split_by(shape: cq.Shape, tools: list[cq.Face]) -> list[cq.Shape]:
    """The solids that ``shape`` falls apart into when cut by the faces ``tools``."""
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
        raise KernelError("用分模面切開模塊失敗")
    return list(cq.Shape.cast(splitter.Shape()).Solids())


@dataclass
class ToolingResult:
    core: cq.Shape
    cavity: cq.Shape
    block: cq.Shape


def oriented_box(part: cq.Shape, pull_v: np.ndarray, margin: float, below: float | None = None, above: float | None = None):  # type: ignore[no-untyped-def]
    """An auto block around ``part`` with ``margin`` on every side, its frame ``(u, v, pull)``; returns ``(solid, (w0, w1))``."""
    ref = np.array([1.0, 0.0, 0.0]) if abs(pull_v[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = _unit(ref - pull_v * float(ref @ pull_v))
    v = np.cross(pull_v, u)
    pts = np.array([[p.X, p.Y, p.Z] for p in part.Vertices()])
    bb = part.BoundingBox()
    corners = np.array([[x, y, z] for x in (bb.xmin, bb.xmax) for y in (bb.ymin, bb.ymax) for z in (bb.zmin, bb.zmax)])
    pts = np.vstack([pts, corners]) if len(pts) else corners
    cu, cv, cw = pts @ u, pts @ v, pts @ pull_v
    lo_w = float(cw.min()) - (margin if below is None else below)
    hi_w = float(cw.max()) + (margin if above is None else above)
    x0, x1, y0, y1 = float(cu.min()) - margin, float(cu.max()) + margin, float(cv.min()) - margin, float(cv.max()) + margin
    solid = _box(np.zeros(3), u, v, pull_v, x0, x1, y0, y1, lo_w, hi_w)
    return solid, (lo_w, hi_w)


def tooling_split(
    part: cq.Shape,
    parting_faces: list[cq.Face],
    pull: Vec3,
    *,
    margin: float = 10.0,
    block: cq.Shape | None = None,
    separation: float = 0.0,
) -> ToolingResult:
    """Split a block around ``part`` into core and cavity along ``parting_faces``.

    ``block`` is the tooling block (default: an oriented box around the part with ``margin`` on every side). The
    parting faces must reach the block's sides (extend them with the parting surface distance). ``separation``
    moves the core ``+pull`` and the cavity ``-pull`` by that much (the mold shown opened). The two pieces plus
    the part fill the block exactly.
    """
    pull_v = _unit(np.array(pull, dtype=float))
    if part is None or not part.Solids():
        raise KernelError("模具分割需要先有零件實體")
    if block is None:
        block, _lv = oriented_box(part, pull_v, margin, None, None)
    try:
        rest = cut(block, part, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"從模塊扣掉零件失敗（零件是否完全在模塊內？）：{exc}") from exc
    volume_check = float(block.Volume()) - float(part.Volume())
    pieces = _split_by(rest, parting_faces)
    if len(pieces) != 2:
        raise KernelError(
            f"分模面沒有把模塊切成兩半（得到 {len(pieces)} 塊）：分模面必須沿分模線一圈完整延伸到模塊的邊"
            "（加大分模面的延伸距離）"
        )
    levels = [
        float(np.array([p.Center().x, p.Center().y, p.Center().z]) @ pull_v) for p in pieces
    ]
    core, cavity = (pieces[0], pieces[1]) if levels[0] >= levels[1] else (pieces[1], pieces[0])
    total = float(core.Volume()) + float(cavity.Volume())
    if abs(total - volume_check) > 1e-6 * max(1.0, volume_check):
        raise KernelError("核心與母模體積和模塊扣掉零件的體積不符，分割失敗")
    if separation:
        core = core.translate(cq.Vector(*(pull_v * separation)))
        cavity = cavity.translate(cq.Vector(*(-pull_v * separation)))
    return ToolingResult(core, cavity, block)
