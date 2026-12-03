"""Surface bodies (SolidWorks 「曲面實體」): create, trim, knit, thicken, cut with a surface.

A part's shape is one solid or a compound of solids (see :mod:`shincad.kernel.bodies`). Surface bodies are the faces of
that compound that belong to no solid; faces that share edges form one surface body. They are kept *after* the solids
in the compound, so the face indices of the solids do not change when a surface is added.

Surface bodies are referenced persistently by ``{"kind": "surface", "center": [x, y, z], "area": a}`` (nearest
centre / area wins, like the body references), never by index.

The side of a surface is its normal: ``trim`` and ``cut_with_surface`` decide which pieces stay by the sign of the
signed distance to the tool surface (positive = the side its normal points to).

Pure geometry on ``cadquery`` shapes; failures raise :class:`KernelError` with a zh-TW message.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cadquery
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFill import BRepFill_Filling
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.BRepOffset import BRepOffset_MakeOffset, BRepOffset_Skin
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape, BRepOffsetAPI_MakePipeShell, BRepOffsetAPI_ThruSections
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism, BRepPrimAPI_MakeRevol
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_C0, GeomAbs_G1, GeomAbs_Intersection
from OCP.GProp import GProp_GProps
from OCP.ShapeFix import ShapeFix_Solid
from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Face, TopoDS_Shell
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Vec

from shincad.kernel.bodies import make_body_shape, solids_of
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError

__all__ = [
    "SideTool",
    "SurfaceInfo",
    "cut_with_surface",
    "delete_faces_to_surface",
    "extend_surface",
    "extrude_surface",
    "faces_tool",
    "fill_surface",
    "free_faces",
    "group_faces",
    "has_surface_bodies",
    "join_bodies",
    "knit",
    "list_surface_bodies",
    "loft_surface",
    "offset_surface",
    "plane_tool",
    "resolve_surface_reference",
    "resolve_surfaces",
    "revolve_surface",
    "sketch_tool",
    "split_surface_bodies",
    "surface_bodies",
    "surface_face_owners",
    "surface_reference",
    "sweep_surface",
    "thicken",
    "trim_mutual",
    "trim_standard",
]

Vec3 = tuple[float, float, float]

_MIN_AREA = 1e-9
_SEW_TOL = 1e-4
_SIDE_EPS = 1e-9


# ---------------------------------------------------------------------------
# which faces are surface bodies
# ---------------------------------------------------------------------------


def _dedup(faces: list[cadquery.Face]) -> list[cadquery.Face]:
    seen: dict[int, list] = {}
    kept: list[cadquery.Face] = []
    for face in faces:
        bucket = seen.setdefault(hash(face.wrapped), [])
        if any(other.IsSame(face.wrapped) for other in bucket):
            continue
        bucket.append(face.wrapped)
        kept.append(face)
    return kept


def free_faces(shape: cadquery.Shape | None) -> list[cadquery.Face]:
    """The faces of ``shape`` that belong to no solid, in the order of ``shape.Faces()``."""
    if shape is None:
        return []
    explorer = TopExp_Explorer(shape.wrapped, TopAbs_FACE, TopAbs_SOLID)
    found: list[cadquery.Face] = []
    while explorer.More():
        found.append(cadquery.Face(TopoDS.Face_s(explorer.Current())))
        explorer.Next()
    return _dedup(found)


def has_surface_bodies(shape: cadquery.Shape | None) -> bool:
    """True when ``shape`` has a face that belongs to no solid (cheap: solids are not entered)."""
    if shape is None:
        return False
    explorer = TopExp_Explorer(shape.wrapped, TopAbs_FACE, TopAbs_SOLID)
    return bool(explorer.More())


def group_faces(faces: Sequence[cadquery.Face]) -> list[list[cadquery.Face]]:
    """Faces that share an edge, as groups (input order kept inside and between groups)."""
    faces = list(faces)
    parent = list(range(len(faces)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    buckets: dict[int, list[tuple[object, int]]] = {}
    for i, face in enumerate(faces):
        for edge in face.Edges():
            wrapped = edge.wrapped
            bucket = buckets.setdefault(hash(wrapped), [])
            for other, j in bucket:
                if other.IsSame(wrapped):  # type: ignore[attr-defined]
                    a, b = find(i), find(j)
                    if a != b:
                        parent[max(a, b)] = min(a, b)
            bucket.append((wrapped, i))
    groups: dict[int, list[cadquery.Face]] = {}
    for i, face in enumerate(faces):
        groups.setdefault(find(i), []).append(face)
    return list(groups.values())


def _make_shell(faces: Sequence[cadquery.Face], *, always: bool = False) -> cadquery.Shape:
    """A shell holding ``faces`` as they are (no re-sewing); a single face stays a face unless ``always``."""
    if len(faces) == 1 and not always:
        return faces[0]
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    for face in faces:
        builder.Add(shell, face.wrapped)
    return cadquery.Shell(shell)


def surface_bodies(shape: cadquery.Shape | None) -> list[cadquery.Shape]:
    """Every surface body of ``shape``: a shell (or a single face) per group of connected free faces."""
    return [_make_shell(group) for group in group_faces(free_faces(shape))]


def _is_closed(faces: Sequence[cadquery.Face]) -> bool:
    """True when every edge of the faces is used twice (by two faces, or as the seam of one): no free boundary."""
    uses: dict[int, list[list]] = {}
    for face in faces:
        for edge in face.Edges():
            wrapped = edge.wrapped
            if BRep_Tool.Degenerated_s(wrapped):
                continue
            n = 2 if BRep_Tool.IsClosed_s(wrapped, face.wrapped) else 1
            bucket = uses.setdefault(hash(wrapped), [])
            for entry in bucket:
                if entry[0].IsSame(wrapped):
                    entry[1] += n
                    break
            else:
                bucket.append([wrapped, n])
    return all(entry[1] >= 2 for bucket in uses.values() for entry in bucket)


@dataclass(frozen=True)
class SurfaceInfo:
    """One surface body of the part."""

    index: int
    area: float
    center: Vec3
    bbox_min: Vec3
    bbox_max: Vec3
    face_count: int
    closed: bool
    kind: str = "surface"


def _area_center(shape: cadquery.Shape) -> tuple[float, Vec3]:
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape.wrapped, props)
    center = props.CentreOfMass()
    return float(props.Mass()), (center.X(), center.Y(), center.Z())


def list_surface_bodies(shape: cadquery.Shape | None) -> list[SurfaceInfo]:
    infos: list[SurfaceInfo] = []
    for index, group in enumerate(group_faces(free_faces(shape))):
        body = _make_shell(group)
        area, center = _area_center(body)
        box = body.BoundingBox()
        infos.append(
            SurfaceInfo(
                index,
                area,
                center,
                (box.xmin, box.ymin, box.zmin),
                (box.xmax, box.ymax, box.zmax),
                len(group),
                _is_closed(group),
            )
        )
    return infos


def surface_face_owners(shape: cadquery.Shape | None) -> list[int]:
    """For every face of ``shape`` (``shape.Faces()`` order): the index of its surface body, or -1 for a solid's face."""
    if shape is None:
        return []
    faces = shape.Faces()
    owner = [-1] * len(faces)
    by_hash: dict[int, list[int]] = {}
    for position, face in enumerate(faces):
        by_hash.setdefault(hash(face.wrapped), []).append(position)
    for body, group in enumerate(group_faces(free_faces(shape))):
        for face in group:
            for position in by_hash.get(hash(face.wrapped), ()):
                if owner[position] < 0 and faces[position].wrapped.IsSame(face.wrapped):
                    owner[position] = body
    return owner


def surface_reference(shape: cadquery.Shape, index: int) -> dict:
    infos = list_surface_bodies(shape)
    if not 0 <= index < len(infos):
        raise StaleReferenceError(f"曲面實體編號 {index} 超出範圍 [0, {len(infos) - 1}]")
    info = infos[index]
    return {"kind": "surface", "center": [float(c) for c in info.center], "area": float(info.area)}


def resolve_surface_reference(shape: cadquery.Shape | None, ref: object) -> int:
    """Index of the surface body ``ref`` stands for; :class:`StaleReferenceError` when there is none."""
    infos = list_surface_bodies(shape)
    if not infos:
        raise StaleReferenceError("沒有可供參照的曲面實體（請先建立曲面）")
    if not isinstance(ref, dict) or ref.get("kind") != "surface":
        raise StaleReferenceError(f"曲面參照格式不正確：{ref!r}")
    center = ref.get("center")
    if not (isinstance(center, (list, tuple)) and len(center) == 3):
        raise StaleReferenceError("曲面參照缺少 center（[x, y, z]）")
    try:
        target = tuple(float(c) for c in center)
        area = float(ref.get("area", 0.0))
    except (TypeError, ValueError):
        raise StaleReferenceError("曲面參照的 center／area 必須是數值") from None
    best = min(infos, key=lambda b: math.dist(b.center, target) + 0.1 * abs(b.area - area) ** 0.5)
    return best.index


def resolve_surfaces(shape: cadquery.Shape | None, refs: Sequence[object]) -> list[int]:
    found: list[int] = []
    for ref in refs:
        index = resolve_surface_reference(shape, ref)
        if index not in found:
            found.append(index)
    return found


# ---------------------------------------------------------------------------
# solids and surfaces in one part shape
# ---------------------------------------------------------------------------


def split_surface_bodies(shape: cadquery.Shape | None) -> tuple[cadquery.Shape | None, list[cadquery.Shape]]:
    """``(solids as a body shape or None, surface bodies)``."""
    if shape is None:
        return None, []
    solids = solids_of(shape)
    return (make_body_shape(solids) if solids else None), surface_bodies(shape)


def join_bodies(solids: cadquery.Shape | None, surfaces: Sequence[cadquery.Shape]) -> cadquery.Shape | None:
    """The part shape of some solids and some surface bodies (solids first, so their face indices stay)."""
    pieces = [s for s in surfaces if s is not None]
    if not pieces:
        return solids
    children: list[cadquery.Shape] = list(solids_of(solids)) if solids is not None else []
    children.extend(pieces)
    if len(children) == 1:
        return children[0]
    return cadquery.Compound.makeCompound(children)


# ---------------------------------------------------------------------------
# geometry helpers
# ---------------------------------------------------------------------------


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if n < 1e-12:
        raise KernelError("方向向量長度為零")
    return (v[0] / n, v[1] / n, v[2] / n)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _vec(v: cadquery.Vector) -> Vec3:
    return (v.x, v.y, v.z)


def _check_result(shape: cadquery.Shape, what: str) -> cadquery.Shape:
    if shape is None or not shape.Faces():
        raise KernelError(f"{what}沒有產生任何曲面")
    if not shape.isValid():
        raise KernelError(f"{what}的結果無效")
    if shape.Area() < _MIN_AREA:
        raise KernelError(f"{what}的結果面積為零")
    return shape


def _pieces_of(shape: cadquery.Shape) -> list[cadquery.Shape]:
    """The connected pieces (shell / face) of a built shape."""
    return [_make_shell(group) for group in group_faces(_dedup(shape.Faces()))]


def interior_point(face: cadquery.Face) -> Vec3:
    """A point strictly inside ``face`` (the centroid of its biggest tessellation triangle)."""
    try:
        vertices, triangles = face.tessellate(0.05, 0.3)
        best, best_area = None, -1.0
        for i, j, k in triangles:
            a, b, c = vertices[i], vertices[j], vertices[k]
            area = (b - a).cross(c - a).Length
            if area > best_area:
                best, best_area = (a + b + c) * (1.0 / 3.0), area
        if best is not None and best_area > 1e-14:
            return _vec(best)
    except Exception:  # noqa: BLE001
        pass
    return _vec(face.Center())


def _face_distance(point: Vec3, face: cadquery.Face) -> tuple[float, Vec3]:
    """Distance from ``point`` to ``face`` and the closest point on it."""
    vertex = cadquery.Vertex.makeVertex(*point)
    dss = BRepExtrema_DistShapeShape()
    dss.LoadS1(vertex.wrapped)
    dss.LoadS2(face.wrapped)
    dss.Perform()
    if not dss.IsDone() or dss.NbSolution() < 1:
        raise KernelError("無法計算到曲面的距離")
    q = dss.PointOnShape2(1)
    return float(dss.Value()), (q.X(), q.Y(), q.Z())


class SideTool:
    """Signed side of points relative to a tool surface (plane or faces): +1 on the normal side, -1 on the other."""

    def __init__(self, faces: Sequence[cadquery.Face] | None = None, plane: tuple[Vec3, Vec3] | None = None) -> None:
        self.faces = list(faces or [])
        self.plane = (plane[0], _unit(plane[1])) if plane is not None else None

    def distance(self, point: Vec3) -> float:
        """Signed distance (mm); positive on the normal side."""
        if self.plane is not None:
            return _dot(_sub(point, self.plane[0]), self.plane[1])
        best: tuple[float, Vec3, cadquery.Face] | None = None
        for face in self.faces:
            d, q = _face_distance(point, face)
            if best is None or d < best[0] - 1e-12:
                best = (d, q, face)
        if best is None:
            raise KernelError("沒有可用來判斷側邊的曲面")
        d, q, face = best
        if d < _SIDE_EPS:
            return 0.0
        normal = _vec(face.normalAt(cadquery.Vector(*q)))
        return d if _dot(_sub(point, q), normal) >= 0.0 else -d

    def sign(self, point: Vec3) -> int:
        d = self.distance(point)
        return 0 if abs(d) < 1e-7 else (1 if d > 0 else -1)


@dataclass
class Tool:
    """Geometry that splits surfaces / solids (``shape``) and tells the side of a point (``side``)."""

    shape: cadquery.Shape
    side: SideTool


def _bbox_of(shapes: Sequence[cadquery.Shape]) -> tuple[Vec3, float]:
    lows = [math.inf] * 3
    highs = [-math.inf] * 3
    for shape in shapes:
        box = shape.BoundingBox()
        for axis, (lo, hi) in enumerate(((box.xmin, box.xmax), (box.ymin, box.ymax), (box.zmin, box.zmax))):
            lows[axis] = min(lows[axis], lo)
            highs[axis] = max(highs[axis], hi)
    center = tuple((a + b) / 2.0 for a, b in zip(lows, highs))
    diag = math.dist(lows, highs)
    return center, max(diag, 1.0)  # type: ignore[return-value]


def plane_tool(origin: Vec3, normal: Vec3, around: Sequence[cadquery.Shape]) -> Tool:
    """A big planar face on the plane that covers ``around``; positive side = the plane normal."""
    normal = _unit(normal)
    center, diag = _bbox_of(around)
    off = _dot(_sub(center, origin), normal)
    foot = tuple(c - off * n for c, n in zip(center, normal))
    size = 2.0 * (diag + abs(off)) + 10.0
    ref = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _unit(_cross(normal, ref))
    v = _cross(normal, u)
    corners = [
        cadquery.Vector(*(foot[i] + size * (su * u[i] + sv * v[i]) for i in range(3)))
        for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))
    ]
    face = cadquery.Face.makeFromWires(cadquery.Wire.makePolygon(corners, close=True))
    return Tool(face, SideTool(plane=(origin, normal)))


def faces_tool(faces: Sequence[cadquery.Face]) -> Tool:
    """A surface body used as a tool; positive side = its normal."""
    shape = _make_shell(list(faces))
    return Tool(shape, SideTool(faces=list(faces)))


def sketch_tool(wires: Sequence[cadquery.Wire], direction: Vec3, around: Sequence[cadquery.Shape]) -> Tool:
    """Sketch curves extruded through everything along ``direction``.

    For a closed sketch the positive side is outside the profile; for an open one it is the side of the swept
    sheet's normal.
    """
    direction = _unit(direction)
    _, diag = _bbox_of(list(around) + [w for w in wires])
    length = 2.0 * diag + 10.0
    faces: list[cadquery.Face] = []
    for wire in wires:
        moved = wire.translate(cadquery.Vector(*(-length * c for c in direction)))
        prism = BRepPrimAPI_MakePrism(moved.wrapped, gp_Vec(*(2.0 * length * c for c in direction)))
        prism.Build()
        faces.extend(cadquery.Shape.cast(prism.Shape()).Faces())
    if not faces:
        raise KernelError("草圖沒有可當成修剪工具的曲線")
    if all(w.IsClosed() for w in wires):
        faces = _outward_faces(faces, wires, direction)
    return Tool(_make_shell(faces), SideTool(faces=faces))


def _outward_faces(faces: list[cadquery.Face], wires: Sequence[cadquery.Wire], direction: Vec3) -> list[cadquery.Face]:
    """Make the normals of the sheet around closed profile(s) point out of the profile."""
    import numpy as np

    wires = list(wires)
    profile = cadquery.Face.makeFromWires(wires[0], wires[1:]) if len(wires) > 1 else cadquery.Face.makeFromWires(wires[0])
    probe = faces[0]
    q = interior_point(probe)
    normal = _vec(probe.normalAt(cadquery.Vector(*q)))
    delta = max(1e-3, probe.BoundingBox().DiagonalLength * 1e-3)
    p = tuple(np.array(q) + delta * np.array(normal))
    # project the probe point onto the profile plane (along the extrusion direction)
    plane_origin = _vec(profile.Center())
    off = _dot(_sub(p, plane_origin), direction)
    p = tuple(c - off * d for c, d in zip(p, direction))
    from OCP.BRepClass import BRepClass_FaceClassifier

    classifier = BRepClass_FaceClassifier(profile.wrapped, gp_Pnt(*p), 1e-7)
    if classifier.State() == TopAbs_IN:
        return [cadquery.Face(f.wrapped.Reversed()) for f in faces]
    return faces


# ---------------------------------------------------------------------------
# creating surfaces
# ---------------------------------------------------------------------------


def extrude_surface(wires: Sequence[cadquery.Wire], direction: Vec3, forward: float, back: float = 0.0) -> list[cadquery.Shape]:
    """Sweep each curve straight along ``direction`` (``forward`` mm, and ``back`` mm the other way)."""
    direction = _unit(direction)
    if forward + back <= 0.0 or forward < 0.0 or back < 0.0:
        raise KernelError("伸長曲面的深度必須是正數")
    out: list[cadquery.Shape] = []
    for wire in wires:
        start = wire.translate(cadquery.Vector(*(-back * c for c in direction))) if back else wire
        prism = BRepPrimAPI_MakePrism(start.wrapped, gp_Vec(*((forward + back) * c for c in direction)))
        prism.Build()
        if not prism.IsDone():
            raise KernelError("伸長曲面失敗：幾何核心無法沿這個方向拉伸輪廓")
        out.extend(_pieces_of(_check_result(cadquery.Shape.cast(prism.Shape()), "伸長曲面")))
    return out


def revolve_surface(
    wires: Sequence[cadquery.Wire], origin: Vec3, axis: Vec3, forward: float, back: float = 0.0
) -> list[cadquery.Shape]:
    """Revolve each curve about the axis (``forward`` degrees, and ``back`` degrees the other way)."""
    axis = _unit(axis)
    total = forward + back
    if not 0.0 < total <= 360.0 + 1e-9:
        raise KernelError("旋轉曲面的角度必須大於 0 且不超過 360 度")
    out: list[cadquery.Shape] = []
    ax = gp_Ax1(gp_Pnt(*origin), gp_Dir(*axis))
    for wire in wires:
        start = wire
        if back:
            start = wire.rotate(cadquery.Vector(*origin), cadquery.Vector(*(o + a for o, a in zip(origin, axis))), -back)
        builder = BRepPrimAPI_MakeRevol(start.wrapped, ax, math.radians(min(total, 360.0)))
        builder.Build()
        if not builder.IsDone():
            raise KernelError("旋轉曲面失敗：幾何核心無法旋轉這個輪廓")
        out.extend(_pieces_of(_check_result(cadquery.Shape.cast(builder.Shape()), "旋轉曲面")))
    return out


_TRANSITIONS = {"right": 1, "round": 2, "transformed": 0}


def sweep_surface(
    profiles: Sequence[cadquery.Wire],
    path: cadquery.Wire,
    keep_normal: bool = False,
    frame: tuple[Vec3, Vec3] | None = None,
    round_corners: bool = False,
) -> list[cadquery.Shape]:
    """Sweep each profile curve along ``path`` into a surface (the path must start on the profile's plane)."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_RightCorner, BRepBuilderAPI_RoundCorner

    out: list[cadquery.Shape] = []
    for wire in profiles:
        builder = BRepOffsetAPI_MakePipeShell(path.wrapped)
        if keep_normal and frame is not None:
            from OCP.gp import gp_Ax2

            builder.SetMode(gp_Ax2(gp_Pnt(*frame[0]), gp_Dir(*frame[1])))
        else:
            builder.SetMode(False)
        builder.SetTransitionMode(BRepBuilderAPI_RoundCorner if round_corners else BRepBuilderAPI_RightCorner)
        try:
            builder.Add(wire.wrapped, False, False)
            builder.Build()
            shape = cadquery.Shape.cast(builder.Shape()) if builder.IsDone() else None
        except Exception:  # noqa: BLE001  (OCC raises assorted exceptions with empty messages)
            shape = None
        if shape is None:
            raise KernelError("掃出曲面失敗：幾何核心無法沿這條路徑掃出輪廓（路徑可能太尖、自己折返或太短）")
        out.extend(_pieces_of(_check_result(shape, "掃出曲面")))
    return out


def loft_surface(wires: Sequence[cadquery.Wire], ruled: bool = False) -> list[cadquery.Shape]:
    """A surface through the curves in the order given (all open or all closed)."""
    wires = list(wires)
    if len(wires) < 2:
        raise KernelError("疊層拉伸曲面至少需要兩條輪廓曲線")
    closed = {w.IsClosed() for w in wires}
    if len(closed) != 1:
        raise KernelError("疊層拉伸曲面的輪廓必須全部封閉或全部開放，不能混用")
    builder = BRepOffsetAPI_ThruSections(False, bool(ruled), 1e-6)
    for wire in wires:
        builder.AddWire(wire.wrapped)
    try:
        builder.Build()
        shape = cadquery.Shape.cast(builder.Shape()) if builder.IsDone() else None
    except Exception:  # noqa: BLE001
        shape = None
    if shape is None:
        raise KernelError("疊層拉伸曲面失敗：輪廓的順序、位置或形狀讓幾何核心無法連接")
    return _pieces_of(_check_result(shape, "疊層拉伸曲面"))


def offset_surface(shapes: Sequence[cadquery.Shape], distance: float) -> list[cadquery.Shape]:
    """Copies of the surfaces moved along their normals by ``distance`` (0 = plain copy)."""
    out: list[cadquery.Shape] = []
    for shape in shapes:
        if abs(distance) < 1e-12:
            out.append(shape.copy())
            continue
        result = None
        for join in (GeomAbs_Intersection, None):
            maker = BRepOffsetAPI_MakeOffsetShape()
            try:
                if join is None:
                    maker.PerformByJoin(shape.wrapped, distance, 1e-6)
                else:
                    maker.PerformByJoin(shape.wrapped, distance, 1e-6, BRepOffset_Skin, False, False, join)
                if maker.IsDone():
                    result = cadquery.Shape.cast(maker.Shape())
                    if result.Faces() and result.isValid():
                        break
                    result = None
            except Exception:  # noqa: BLE001
                result = None
        if result is None:
            raise KernelError("偏移曲面失敗：距離太大、曲面曲率半徑太小，或相鄰面無法銜接")
        out.extend(_pieces_of(result))
    return out


def fill_surface(
    edges: Sequence[cadquery.Edge], tangent_faces: Sequence[cadquery.Face | None] | None = None
) -> cadquery.Shape:
    """A patch that fills the closed boundary of ``edges`` (G1 against a face where one is given for the edge)."""
    edges = list(edges)
    if len(edges) < 2 and not (len(edges) == 1 and edges[0].IsClosed()):
        raise KernelError("填補曲面需要一個封閉的邊界（至少兩條相連的邊，或一條封閉的邊）")
    tangent_faces = list(tangent_faces) if tangent_faces else [None] * len(edges)
    filling = BRepFill_Filling(3, 15, 2, False, 1e-5, 1e-4, 1e-2, 0.1, 8, 9)
    for edge, face in zip(edges, tangent_faces):
        if face is not None:
            filling.Add(edge.wrapped, face.wrapped, GeomAbs_G1, True)
        else:
            filling.Add(edge.wrapped, GeomAbs_C0, True)
    try:
        filling.Build()
        done = filling.IsDone()
    except Exception:  # noqa: BLE001
        done = False
    if not done:
        raise KernelError("填補曲面失敗：邊界沒有形成封閉的迴圈，或形狀太扭曲")
    face = cadquery.Face(filling.Face())
    return _check_result(face, "填補曲面")


def _edge_direction_away(edge: cadquery.Edge, face: cadquery.Face) -> Vec3:
    """Unit vector tangent to ``face``, perpendicular to ``edge`` and pointing away from the face."""
    mid = edge.positionAt(0.5)
    tangent = _unit(_vec(edge.tangentAt(0.5)))
    normal = _unit(_vec(face.normalAt(mid)))
    d = _unit(_cross(normal, tangent))
    inside = _sub(interior_point(face), _vec(mid))
    return d if _dot(d, inside) < 0.0 else (-d[0], -d[1], -d[2])


def extend_surface(
    body: cadquery.Shape, edges: Sequence[cadquery.Edge], distance: float, linear: bool = True
) -> cadquery.Shape:
    """The surface body with its free ``edges`` pushed out by ``distance`` mm.

    ``linear`` adds a straight strip tangent to the surface at each edge. Otherwise a single-face body is extended
    along its own surface (the kernel's face extension); anything it cannot do falls back to the strips.
    """
    if distance <= 0.0:
        raise KernelError("延伸距離必須是正數")
    faces = body.Faces()
    owners: list[cadquery.Face] = []
    for edge in edges:
        owner = next((f for f in faces if any(e.wrapped.IsSame(edge.wrapped) for e in f.Edges())), None)
        if owner is None:
            raise KernelError("所選的邊不屬於這個曲面")
        owners.append(owner)
    if not linear and len(faces) == 1:
        face: cadquery.Face | None = faces[0]
        for edge in edges:
            face = _extend_natural(face, _vec(edge.positionAt(0.5)), distance) if face is not None else None
        if face is not None:
            return _check_result(face, "延伸曲面")
    strips: list[cadquery.Face] = []
    for edge, owner in zip(edges, owners):
        direction = _edge_direction_away(edge, owner)
        prism = BRepPrimAPI_MakePrism(edge.wrapped, gp_Vec(*(distance * c for c in direction)))
        prism.Build()
        strips.append(cadquery.Shape.cast(prism.Shape()).Faces()[0])
    merged = faces + strips
    pieces = [p for p in _sew(merged, 1e-3) if len(p.Faces()) >= len(faces)]
    return _check_result(pieces[0] if pieces else _make_shell(merged), "延伸曲面")


def _extend_natural(face: cadquery.Face, near: Vec3, distance: float) -> cadquery.Face | None:
    """``face`` extended along its own surface past the boundary nearest ``near`` (None when the kernel cannot)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.ShapeAnalysis import ShapeAnalysis_Surface

    try:
        u0, u1, v0, v1 = BRepTools.UVBounds_s(face.wrapped)
        surface = BRep_Tool.Surface_s(face.wrapped)
        uv = ShapeAnalysis_Surface(surface).ValueOfUV(gp_Pnt(*near), 1e-6)
        u, v = uv.X(), uv.Y()
        sides = {
            "umin": abs(u - u0) / max(u1 - u0, 1e-12),
            "umax": abs(u - u1) / max(u1 - u0, 1e-12),
            "vmin": abs(v - v0) / max(v1 - v0, 1e-12),
            "vmax": abs(v - v1) / max(v1 - v0, 1e-12),
        }
        side = min(sides, key=sides.get)  # type: ignore[arg-type]
        adaptor = BRepAdaptor_Surface(face.wrapped)
        from OCP.gp import gp_Vec as _V

        p, du, dv = gp_Pnt(), _V(), _V()
        adaptor.D1(u, v, p, du, dv)
        scale = (du if side.startswith("u") else dv).Magnitude()
        if scale < 1e-12:
            return None
        flags = (side == "umin", side == "umax", side == "vmin", side == "vmax")
        out = TopoDS_Face()
        BRepLib.ExtendFace_s(face.wrapped, distance / scale, *flags, out)
        extended = cadquery.Face(out)
        if not extended.isValid() or extended.Area() <= face.Area():
            return None
        return extended
    except Exception:  # noqa: BLE001
        return None


def _sew(faces: Sequence[cadquery.Face], tolerance: float) -> list[cadquery.Shape]:
    sewing = BRepBuilderAPI_Sewing(tolerance, True, True, True, False)
    for face in faces:
        sewing.Add(face.wrapped)
    sewing.Perform()
    sewn = cadquery.Shape.cast(sewing.SewedShape())
    return _pieces_of(sewn)


# ---------------------------------------------------------------------------
# knit
# ---------------------------------------------------------------------------


def _solid_from_closed(faces: Sequence[cadquery.Face]) -> cadquery.Solid | None:
    shell = _make_shell(faces, always=True)
    fixer = ShapeFix_Solid()
    try:
        solid = cadquery.Shape.cast(fixer.SolidFromShell(shell.wrapped))
    except Exception:  # noqa: BLE001
        return None
    solids = solid.Solids()
    if not solids:
        return None
    result = solids[0]
    if result.Volume() < 0.0:
        result = cadquery.Solid(result.wrapped.Reversed())
    if not result.isValid() or result.Volume() <= 1e-9:
        return None
    return result


def knit(
    bodies: Sequence[cadquery.Shape], tolerance: float = _SEW_TOL, try_solid: bool = True
) -> tuple[list[cadquery.Solid], list[cadquery.Shape]]:
    """Sew the faces of ``bodies`` together; returns ``(new solids, remaining surface bodies)``.

    With ``try_solid`` every closed result becomes a solid.
    """
    faces: list[cadquery.Face] = []
    for body in bodies:
        faces.extend(body.Faces())
    if not faces:
        raise KernelError("縫織曲面沒有選到任何曲面")
    sewing = BRepBuilderAPI_Sewing(tolerance, True, True, True, False)
    for face in faces:
        sewing.Add(face.wrapped)
    sewing.Perform()
    sewn = cadquery.Shape.cast(sewing.SewedShape())
    solids: list[cadquery.Solid] = []
    shells: list[cadquery.Shape] = []
    for group in group_faces(_dedup(sewn.Faces())):
        if try_solid and _is_closed(group):
            solid = _solid_from_closed(group)
            if solid is not None:
                solids.append(solid)
                continue
        shells.append(_make_shell(group))
    return solids, shells


# ---------------------------------------------------------------------------
# thicken
# ---------------------------------------------------------------------------


def _thick_one(body: cadquery.Shape, offset: float) -> cadquery.Solid:
    """The solid between ``body`` and ``body`` offset by ``offset`` along its normals."""
    faces = body.Faces()
    if _is_closed(faces):
        outer = offset_surface([body], offset)
        if len(outer) != 1:
            raise KernelError("加厚失敗：封閉曲面的偏移結果不是單一曲面")
        solid = _closed_shell_wall(body, outer[0])
        if solid is not None:
            return solid
        raise KernelError("加厚失敗：封閉曲面的偏移結果無法組成實體")
    maker = BRepOffset_MakeOffset()
    try:
        maker.Initialize(body.wrapped, offset, 1e-6, BRepOffset_Skin, False, False, GeomAbs_Intersection, True)
        maker.MakeThickSolid()
        done = maker.IsDone()
    except Exception:  # noqa: BLE001
        done = False
    if not done:
        raise KernelError("加厚失敗：厚度太大、曲面曲率半徑小於厚度，或相鄰面無法銜接")
    result = cadquery.Shape.cast(maker.Shape())
    solids = result.Solids()
    if not solids:
        raise KernelError("加厚沒有產生實體")
    solid = solids[0]
    if solid.Volume() < 0.0:
        solid = cadquery.Solid(solid.wrapped.Reversed())
    if not solid.isValid() or solid.Volume() <= 1e-9:
        raise KernelError("加厚的結果無效（厚度太大或曲面自己相交）")
    return solid


def _closed_shell_wall(body: cadquery.Shape, other: cadquery.Shape) -> cadquery.Solid | None:
    """A hollow solid whose walls are the two closed shells ``body`` and ``other`` (the larger one is the outside)."""

    shells = [s for s in (body, other) if s.Faces()]
    solids = []
    for shell in shells:
        solid = _solid_from_closed(shell.Faces())
        if solid is None:
            return None
        solids.append(solid)
    outer, inner = sorted(solids, key=lambda s: s.Volume(), reverse=True)
    from shincad.kernel.booleans import cut

    try:
        return cut(outer, inner, keep_small_solids=True).Solids()[0]
    except Exception:  # noqa: BLE001
        return None


def thicken(bodies: Sequence[cadquery.Shape], thickness: float, side: str = "side1") -> list[cadquery.Solid]:
    """Solids from surface bodies: ``side1`` along the normal, ``side2`` against it, ``both`` half each way."""
    if not thickness > 0.0:
        raise KernelError("加厚的厚度必須是正數")
    if side not in ("side1", "side2", "both"):
        raise KernelError(f"不認得的加厚方向 {side!r}")
    out: list[cadquery.Solid] = []
    for body in bodies:
        start = body
        t = thickness if side == "side1" else -thickness
        if side == "both":
            start = offset_surface([body], -thickness / 2.0)[0]
            t = thickness
        out.append(_thick_one(start, t))
    return out


# ---------------------------------------------------------------------------
# trim
# ---------------------------------------------------------------------------


def _split(arguments: Sequence[cadquery.Shape], tools: Sequence[cadquery.Shape]) -> cadquery.Shape:
    from OCP.TopTools import TopTools_ListOfShape

    args = TopTools_ListOfShape()
    for shape in arguments:
        args.Append(shape.wrapped)
    tool_list = TopTools_ListOfShape()
    for shape in tools:
        tool_list.Append(shape.wrapped)
    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(args)
    splitter.SetTools(tool_list)
    splitter.Build()
    if not splitter.IsDone():
        raise KernelError("曲面與修剪工具相交失敗")
    return cadquery.Shape.cast(splitter.Shape())


def _signature(point: Vec3, tools: Sequence[Tool]) -> tuple[int, ...]:
    return tuple(tool.side.sign(point) for tool in tools)


def _pick_signatures(
    faces: Sequence[cadquery.Face], tools: Sequence[Tool], points: Sequence[Vec3]
) -> set[tuple[int, ...]]:
    """Signatures of the pieces the user picked with ``points`` (only points that lie on these faces count)."""
    found: set[tuple[int, ...]] = set()
    for point in points:
        best: tuple[float, cadquery.Face] | None = None
        for face in faces:
            d, _ = _face_distance(point, face)
            if best is None or d < best[0]:
                best = (d, face)
        if best is not None and best[0] < 1e-3 * max(1.0, best[1].BoundingBox().DiagonalLength):
            found.add(_signature(interior_point(best[1]), tools))
    return found


def _trim_one(
    target: cadquery.Shape,
    tools: Sequence[Tool],
    keep: int,
    points: Sequence[Vec3] | None,
    points_mode: str,
) -> list[cadquery.Face]:
    result = _split([target], [t.shape for t in tools])
    faces = _dedup(result.Faces())
    chosen: set[tuple[int, ...]] | None = None
    if points:
        chosen = _pick_signatures(faces, tools, points) or None
    kept: list[cadquery.Face] = []
    for face in faces:
        sig = _signature(interior_point(face), tools)
        if chosen is not None:
            ok = (sig in chosen) if points_mode == "keep" else (sig not in chosen)
        else:
            ok = all(s == keep or s == 0 for s in sig)
        if ok:
            kept.append(face)
    return kept


def trim_standard(
    targets: Sequence[cadquery.Shape],
    tool: Tool,
    keep: str = "positive",
    points: Sequence[Vec3] | None = None,
    points_mode: str = "keep",
) -> list[cadquery.Shape]:
    """Trim each target surface body with ``tool``; returns the surface bodies that are left.

    ``keep`` is the side of the tool that stays (``positive`` = along its normal). ``points`` (optional) pick pieces by
    a point on them: ``points_mode`` ``keep`` keeps only the picked pieces, ``remove`` drops them.
    """
    if keep not in ("positive", "negative"):
        raise KernelError(f"不認得的保留側 {keep!r}")
    sign = 1 if keep == "positive" else -1
    left: list[cadquery.Face] = []
    for target in targets:
        left.extend(_trim_one(target, [tool], sign, points, points_mode))
    if not left:
        raise KernelError("修剪後沒有留下任何曲面（保留側沒有曲面，請改選另一側或檢查工具是否穿過曲面）")
    return [_make_shell(group) for group in group_faces(left)]


def trim_mutual(
    targets: Sequence[cadquery.Shape],
    keep: str = "positive",
    points: Sequence[Vec3] | None = None,
    points_mode: str = "keep",
) -> list[cadquery.Shape]:
    """Trim the surface bodies against each other: each is cut by all the others and the pieces on ``keep`` stay."""
    if len(targets) < 2:
        raise KernelError("相互修剪需要至少兩個曲面實體")
    if keep not in ("positive", "negative"):
        raise KernelError(f"不認得的保留側 {keep!r}")
    sign = 1 if keep == "positive" else -1
    tools = [faces_tool(t.Faces()) for t in targets]
    left: list[cadquery.Face] = []
    for i, target in enumerate(targets):
        others = [t for j, t in enumerate(tools) if j != i]
        left.extend(_trim_one(target, others, sign, points, points_mode))
    if not left:
        raise KernelError("相互修剪後沒有留下任何曲面（請改選另一側）")
    return [_make_shell(group) for group in group_faces(left)]


# ---------------------------------------------------------------------------
# cut a solid with a surface
# ---------------------------------------------------------------------------


def _inside_point(solid: cadquery.Solid) -> Vec3:
    """A point inside ``solid`` (its centre when that is inside, else a step in from the biggest face)."""
    center = _vec(solid.Center())

    def inside(p: Vec3) -> bool:
        classifier = BRepClass3d_SolidClassifier(solid.wrapped, gp_Pnt(*p), 1e-7)
        return classifier.State() == TopAbs_IN

    if inside(center):
        return center
    box = solid.BoundingBox()
    step = max(box.DiagonalLength * 1e-3, 1e-4)
    for face in sorted(solid.Faces(), key=lambda f: -f.Area()):
        q = interior_point(face)
        normal = _vec(face.normalAt(cadquery.Vector(*q)))
        for sign in (-1.0, 1.0):
            p = tuple(c + sign * step * n for c, n in zip(q, normal))
            if inside(p):  # type: ignore[arg-type]
                return p  # type: ignore[return-value]
    raise KernelError("無法判斷切開後各塊實體的位置")


def cut_with_surface(
    solids: Sequence[cadquery.Solid], tool: Tool, remove: str = "positive"
) -> list[cadquery.Shape]:
    """Cut each solid with the surface and drop the pieces on the ``remove`` side; the rest is returned.

    A solid the surface does not separate is an error (the surface has to pass all the way through).
    """
    if remove not in ("positive", "negative"):
        raise KernelError(f"不認得的除料側 {remove!r}")
    drop = 1 if remove == "positive" else -1
    kept: list[cadquery.Shape] = []
    for solid in solids:
        result = _split([solid], [tool.shape])
        pieces = [s for s in result.Solids() if s.Volume() > 1e-9]
        if len(pieces) < 2:
            raise KernelError("曲面沒有把實體完全分開（曲面必須貫穿整個實體，邊界要超出實體）")
        for piece in pieces:
            if tool.side.sign(_inside_point(piece)) != drop:
                kept.append(piece)
    if not kept:
        raise KernelError("以曲面除料後沒有留下任何實體（請改選另一側）")
    return kept


# ---------------------------------------------------------------------------
# delete faces, keeping the rest as a surface
# ---------------------------------------------------------------------------


def delete_faces_to_surface(
    shape: cadquery.Shape, face_indices: Sequence[int]
) -> cadquery.Shape:
    """``shape`` without the faces; a solid that lost a face becomes a surface body, a surface just loses the face."""
    faces = shape.Faces()
    for i in face_indices:
        if not 0 <= i < len(faces):
            raise KernelError(f"面編號 {i} 超出範圍 [0, {len(faces) - 1}]")
    doomed = [faces[i].wrapped for i in face_indices]

    def is_doomed(face: cadquery.Face) -> bool:
        return any(face.wrapped.IsSame(d) for d in doomed)

    if not doomed:
        raise KernelError("請至少選一個面")
    solids_kept: list[cadquery.Shape] = []
    surface_faces: list[cadquery.Face] = []
    for solid in solids_of(shape):
        solid_faces = solid.Faces()
        if any(is_doomed(f) for f in solid_faces):
            surface_faces.extend(f for f in solid_faces if not is_doomed(f))
        else:
            solids_kept.append(solid)
    surface_faces.extend(f for f in free_faces(shape) if not is_doomed(f))
    if not surface_faces and not solids_kept:
        raise KernelError("刪除面之後沒有留下任何東西")
    bodies = [_make_shell(group) for group in group_faces(_dedup(surface_faces))]
    solid_shape = make_body_shape(solids_kept) if solids_kept else None
    joined = join_bodies(solid_shape, bodies)
    assert joined is not None
    return joined
