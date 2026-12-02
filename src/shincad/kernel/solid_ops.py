"""Dress-up and revolve operations on solids: fillet, chamfer, shell, draft, hole tools.

Pure geometry on ``cadquery`` shapes; no document logic. Every function takes
the faces and edges as objects of the *given* shape (take them with
``topology.get_face`` / ``get_edge``) and raises ``KernelError`` with a zh-TW
message when the kernel cannot do the operation.
"""

from __future__ import annotations

import math

import cadquery
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
from OCP.BRepGProp import BRepGProp_Face
from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle, BRepOffsetAPI_MakeOffset, BRepOffsetAPI_MakeThickSolid
from OCP.GeomAbs import GeomAbs_JoinType
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.TopAbs import TopAbs_IN, TopAbs_ON
from OCP.TopTools import TopTools_ListOfShape
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Pnt2d, gp_Vec

from shincad.kernel.errors import KernelError
from shincad.kernel.volume import measure_volume

__all__ = [
    "chamfer_edges",
    "draft_faces",
    "face_edges_between",
    "fillet_edges",
    "fillet_full_round",
    "fillet_variable",
    "order_edge_chain",
    "project_to_face",
    "thin_open_face",
    "halfspace",
    "hole_tool",
    "point_in_face",
    "revolve_faces",
    "shell_solid",
    "thin_faces",
    "trim_to_plane",
]

Vec3 = tuple[float, float, float]

_VOLUME_REL_SLACK = 1e-6


def _unit(v: Vec3) -> Vec3:
    n = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    if n < 1e-12:
        raise KernelError("方向向量不可為零向量")
    return (v[0] / n, v[1] / n, v[2] / n)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _single_solid(shape: cadquery.Shape, what: str) -> cadquery.Shape:
    solids = shape.Solids()
    if not solids:
        raise KernelError(f"{what}沒有產生實體")
    if not shape.isValid():
        raise KernelError(f"{what}的結果無效")
    return shape


def _check_result(before: cadquery.Shape, after: cadquery.Shape, what: str) -> cadquery.Shape:
    """Reject results that are invalid, lost solids or are empty."""
    after = _single_solid(after, what)
    if len(after.Solids()) < len(before.Solids()):
        raise KernelError(f"{what}的結果少了實體（原本 {len(before.Solids())} 個，現在 {len(after.Solids())} 個）")
    if measure_volume(after).value <= 0.0:
        raise KernelError(f"{what}的結果沒有體積")
    return after


# ---------------------------------------------------------------------------
# fillet / chamfer
# ---------------------------------------------------------------------------


def _run_fillet(shape: cadquery.Shape, edges: list[cadquery.Edge], radius: float) -> cadquery.Shape | None:
    builder = BRepFilletAPI_MakeFillet(shape.wrapped)
    for edge in edges:
        builder.Add(radius, edge.wrapped)
    try:
        builder.Build()
    except Exception:  # noqa: BLE001  (OCC raises Standard_Failure for impossible fillets)
        return None
    if not builder.IsDone():
        return None
    result = cadquery.Shape.cast(builder.Shape())
    return result if result.isValid() and result.Solids() else None


def fillet_edges(shape: cadquery.Shape, edges: list[cadquery.Edge], radius: float) -> cadquery.Shape:
    """Constant-radius fillet on ``edges`` (tangent chains are followed by the kernel).

    On failure the message names the reason: when a smaller radius works, the
    radius is too large and the largest one that works is reported.
    """
    if not edges:
        raise KernelError("沒有選取任何邊")
    if not (math.isfinite(radius) and radius > 0.0):
        raise KernelError(f"圓角半徑必須是有限的正數，目前為 {radius!r}")
    result = _run_fillet(shape, edges, radius)
    if result is None:
        working = None
        trial = radius
        for _ in range(7):
            trial /= 2.0
            if _run_fillet(shape, edges, trial) is not None:
                working = trial
                break
        if working is not None:
            low, high = working, working * 2.0
            for _ in range(6):
                mid = (low + high) / 2.0
                if _run_fillet(shape, edges, mid) is not None:
                    low = mid
                else:
                    high = mid
            raise KernelError(
                f"圓角半徑 {radius:g} mm 過大，所選的邊最大約可做到 {low:.3g} mm；請縮小半徑"
            )
        raise KernelError(
            f"所選的邊無法做 {radius:g} mm 的圓角（即使縮小半徑也失敗）：邊太短、相鄰面不相容，或與其他圓角衝突"
        )
    return _check_result(shape, result, "圓角")


def _run_chamfer(shape: cadquery.Shape, items: list, d1: float, d2: float | None, angle: float | None):
    builder = BRepFilletAPI_MakeChamfer(shape.wrapped)
    try:
        for edge, face in items:
            if angle is not None:
                # angle-distance: the chamfer face is ``d1`` long on ``face`` and leans ``angle`` from it,
                # which makes the other leg d1 * tan(angle)
                other = d1 * math.tan(math.radians(angle))
                builder.Add(d1, other, edge.wrapped, face.wrapped)
            elif d2 is None or face is None:
                builder.Add(d1, edge.wrapped)
            else:
                builder.Add(d1, d2, edge.wrapped, face.wrapped)
        builder.Build()
    except Exception:  # noqa: BLE001
        return None
    if not builder.IsDone():
        return None
    result = cadquery.Shape.cast(builder.Shape())
    return result if result.isValid() and result.Solids() else None


def chamfer_edges(
    shape: cadquery.Shape,
    items: list[tuple[cadquery.Edge, cadquery.Face | None]],
    distance: float,
    distance2: float | None = None,
    angle: float | None = None,
) -> cadquery.Shape:
    """Chamfer ``(edge, face)`` pairs.

    ``face`` is the adjacent face on which ``distance`` is measured (only used
    for unequal distances and for angle-distance chamfers). With neither
    ``distance2`` nor ``angle`` the chamfer is symmetric.
    """
    if not items:
        raise KernelError("沒有選取任何邊")
    for name, value in (("距離", distance), ("距離 2", distance2)):
        if value is not None and not (math.isfinite(value) and value > 0.0):
            raise KernelError(f"倒角{name}必須是有限的正數，目前為 {value!r}")
    if angle is not None and not (math.isfinite(angle) and 0.0 < angle < 90.0):
        raise KernelError(f"倒角角度必須介於 0 與 90 度之間（不含），目前為 {angle!r}")
    result = _run_chamfer(shape, items, distance, distance2, angle)
    if result is None:
        scaled = distance
        for _ in range(7):
            scaled /= 2.0
            smaller = None if distance2 is None else distance2 * scaled / distance
            if _run_chamfer(shape, items, scaled, smaller, angle) is not None:
                raise KernelError(f"倒角距離 {distance:g} mm 過大，縮小到約 {scaled:.3g} mm 以下才做得出來")
        raise KernelError("所選的邊無法倒角（邊太短、相鄰面不相容，或與其他倒角衝突）")
    return _check_result(shape, result, "倒角")


# ---------------------------------------------------------------------------
# shell
# ---------------------------------------------------------------------------


def shell_solid(
    shape: cadquery.Shape, faces: list[cadquery.Face], thickness: float, outward: bool = False
) -> cadquery.Shape:
    """Hollow ``shape``, opening the ``faces`` (walls ``thickness`` thick, inward by default)."""
    if not faces:
        raise KernelError("薄殼至少要選一個要移除的面")
    if not (math.isfinite(thickness) and thickness > 0.0):
        raise KernelError(f"薄殼厚度必須是有限的正數，目前為 {thickness!r}")
    closing = TopTools_ListOfShape()
    for face in faces:
        closing.Append(face.wrapped)
    builder = BRepOffsetAPI_MakeThickSolid()
    offset = thickness if outward else -thickness
    try:
        builder.MakeThickSolidByJoin(shape.wrapped, closing, offset, 1e-4)
        builder.Build()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"薄殼失敗：厚度 {thickness:g} mm 可能太大，或所選的面不適合開口（{type(exc).__name__}）") from None
    if not builder.IsDone():
        raise KernelError(f"薄殼失敗：厚度 {thickness:g} mm 可能太大（超過最薄處的一半），或所選的面不適合開口")
    result = cadquery.Shape.cast(builder.Shape())
    if not result.isValid() or not result.Solids():
        raise KernelError(f"薄殼失敗：厚度 {thickness:g} mm 產生了無效的實體，請縮小厚度")
    before = measure_volume(shape).value
    after = measure_volume(result).value
    if not outward and after >= before:
        raise KernelError("薄殼失敗：結果體積沒有變小，請檢查厚度與選取的面")
    return result


# ---------------------------------------------------------------------------
# draft
# ---------------------------------------------------------------------------


def draft_faces(
    shape: cadquery.Shape,
    faces: list[cadquery.Face],
    neutral_origin: Vec3,
    pull: Vec3,
    angle_deg: float,
) -> cadquery.Shape:
    """Taper ``faces`` by ``angle_deg`` about the neutral plane through ``neutral_origin``.

    ``pull`` is the direction the part is pulled out of its mould; a positive
    angle makes the section grow along it (wider towards where the part leaves).
    """
    if not faces:
        raise KernelError("拔模至少要選一個要拔模的面")
    if not (math.isfinite(angle_deg) and 0.0 < abs(angle_deg) < 90.0):
        raise KernelError(f"拔模角度必須介於 0 與 90 度之間（不含 0），目前為 {angle_deg!r}")
    direction = _unit(pull)
    plane = gp_Pln(gp_Pnt(*neutral_origin), gp_Dir(*direction))
    builder = BRepOffsetAPI_DraftAngle(shape.wrapped)
    # OCC removes matter on the side ``direction`` points to for positive angles
    angle = -math.radians(angle_deg)
    for index, face in enumerate(faces):
        try:
            builder.Add(face.wrapped, gp_Dir(*direction), angle, plane)
            ok = builder.AddDone()
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            raise KernelError(
                f"第 {index + 1} 個面無法拔模：只有平面、圓柱面與圓錐面可以拔模，"
                "且面不可平行於拔模方向的垂直面（與中立面平行的面不能拔模）"
            )
    try:
        builder.Build()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"拔模失敗（{type(exc).__name__}）：角度 {angle_deg:g}° 可能太大") from None
    if not builder.IsDone():
        raise KernelError(f"拔模失敗：角度 {angle_deg:g}° 可能太大，或所選的面與其他面衝突")
    result = cadquery.Shape.cast(builder.Shape())
    if not result.isValid() or not result.Solids():
        raise KernelError(f"拔模失敗：角度 {angle_deg:g}° 產生了無效的實體")
    return result


# ---------------------------------------------------------------------------
# revolve
# ---------------------------------------------------------------------------


def revolve_faces(
    faces: list[cadquery.Face],
    axis_point: Vec3,
    axis_dir: Vec3,
    angle: float,
    angle_back: float = 0.0,
) -> cadquery.Shape:
    """Revolve planar ``faces`` about the axis: ``angle`` forward and ``angle_back`` backward (degrees).

    Forward is the right-handed sense about ``axis_dir``. A total of 360 or more makes a full turn.
    """
    if not faces:
        raise KernelError("沒有可旋轉的輪廓")
    unit = _unit(axis_dir)
    total = angle + angle_back
    if not (math.isfinite(total) and total > 0.0):
        raise KernelError(f"旋轉角度必須是有限的正數，目前為 {total!r}")
    if total > 360.0 + 1e-9:
        raise KernelError(f"旋轉角度不可超過 360°，目前為 {total:g}°")
    start = cadquery.Vector(*axis_point)
    end = cadquery.Vector(axis_point[0] + unit[0], axis_point[1] + unit[1], axis_point[2] + unit[2])
    pieces: list[cadquery.Shape] = []
    for face in faces:
        source = face
        if angle_back > 0.0 and total < 360.0 - 1e-9:
            source = face.rotate(start, end, -angle_back)
        try:
            solid = cadquery.Solid.revolve(source.outerWire(), source.innerWires(), min(total, 360.0), start, end)
        except Exception as exc:  # noqa: BLE001
            raise KernelError(f"旋轉失敗：{exc}") from None
        if not solid.isValid():
            raise KernelError("旋轉的結果無效（輪廓可能跨過旋轉軸或自我相交）")
        pieces.append(solid)
    result = pieces[0] if len(pieces) == 1 else pieces[0].fuse(*pieces[1:]).clean()
    if not result.isValid() or not result.Solids():
        raise KernelError("旋轉的結果無效")
    return result


# ---------------------------------------------------------------------------
# holes and half-space trimming
# ---------------------------------------------------------------------------


def point_in_face(face: cadquery.Face, point: Vec3, tol: float = 1e-6) -> bool:
    """True when ``point`` (assumed on the face's plane) lies inside the face or on its boundary."""
    classifier = BRepClass_FaceClassifier()
    try:
        classifier.Perform(face.wrapped, gp_Pnt(*point), tol)
    except Exception:  # noqa: BLE001
        return False
    return classifier.State() in (TopAbs_IN, TopAbs_ON)


def hole_tool(
    origin: Vec3,
    direction: Vec3,
    *,
    diameter: float,
    depth: float,
    cbore_diameter: float | None = None,
    cbore_depth: float | None = None,
    csk_diameter: float | None = None,
    csk_angle: float = 90.0,
    lead: float = 1.0,
) -> cadquery.Shape:
    """Solid to cut for one hole starting at ``origin`` and going along ``direction`` (into the material).

    A cylinder of ``diameter`` and ``depth``; optionally a counterbore
    (``cbore_diameter`` x ``cbore_depth``) or a countersink (``csk_diameter``
    with the included ``csk_angle``) at the entrance. The tool starts ``lead``
    above the face so the cut never leaves a coplanar skin.
    """
    unit = _unit(direction)
    start = (origin[0] - unit[0] * lead, origin[1] - unit[1] * lead, origin[2] - unit[2] * lead)
    pnt = cadquery.Vector(*start)
    axis = cadquery.Vector(*unit)
    tool = cadquery.Solid.makeCylinder(diameter / 2.0, depth + lead, pnt, axis)
    if cbore_diameter is not None and cbore_depth is not None:
        bore = cadquery.Solid.makeCylinder(cbore_diameter / 2.0, cbore_depth + lead, pnt, axis)
        tool = tool.fuse(bore).clean()
    elif csk_diameter is not None:
        half = math.radians(csk_angle) / 2.0
        cone_depth = (csk_diameter - diameter) / 2.0 / math.tan(half)
        r_top = csk_diameter / 2.0 + lead * math.tan(half)
        cone = cadquery.Solid.makeCone(r_top, diameter / 2.0, cone_depth + lead, pnt, axis)
        tool = tool.fuse(cone).clean()
    return tool


def halfspace(origin: Vec3, keep_dir: Vec3, size: float = 1e5) -> cadquery.Shape:
    """A huge box occupying the side of the plane through ``origin`` that ``keep_dir`` points to."""
    unit = _unit(keep_dir)
    helper = (1.0, 0.0, 0.0) if abs(unit[0]) < 0.9 else (0.0, 1.0, 0.0)
    x_dir = _unit(
        (
            helper[1] * unit[2] - helper[2] * unit[1],
            helper[2] * unit[0] - helper[0] * unit[2],
            helper[0] * unit[1] - helper[1] * unit[0],
        )
    )
    plane = cadquery.Plane(origin=origin, xDir=x_dir, normal=unit)
    box = cadquery.Solid.makeBox(size, size, size, cadquery.Vector(-size / 2.0, -size / 2.0, 0.0))
    return box.transformShape(plane.rG)


def trim_to_plane(shape: cadquery.Shape, origin: Vec3, keep_dir: Vec3) -> cadquery.Shape:
    """Keep the part of ``shape`` on the ``keep_dir`` side of the plane through ``origin``."""
    result = shape.intersect(halfspace(origin, keep_dir))
    if not result.Solids():
        raise KernelError("修剪到平面後沒有剩餘實體")
    return result


# ---------------------------------------------------------------------------
# thin feature profiles
# ---------------------------------------------------------------------------

THIN_SIDES = ("inside", "outside", "mid")


def _offset_face(face: cadquery.Face, distance: float) -> cadquery.Face | None:
    """``face`` grown (or, negative, shrunk) by ``distance``; None when nothing is left."""
    try:
        outer = face.outerWire().offset2D(distance, "intersection")
        if not outer:
            return None
        inners: list[cadquery.Wire] = []
        for wire in face.innerWires():
            inners.extend(wire.offset2D(distance, "intersection"))
        return cadquery.Face.makeFromWires(outer[0], inners)
    except Exception:  # noqa: BLE001  (offsetting a collapsed outline raises Standard_Failure)
        return None


def thin_faces(faces: list[cadquery.Face], thickness: float, side: str) -> list[cadquery.Face]:
    """Turn closed profiles into wall rings ``thickness`` wide (``side``: inside, outside or mid).

    ``inside`` keeps the outline as the outer boundary of the wall, ``outside``
    as the inner boundary, ``mid`` centres the wall on the outline.
    """
    if side not in THIN_SIDES:
        raise KernelError(f"薄件方向必須是 {'、'.join(THIN_SIDES)} 之一，目前為 {side!r}")
    if not (math.isfinite(thickness) and thickness > 0.0):
        raise KernelError(f"薄件厚度必須是有限的正數，目前為 {thickness!r}")
    rings: list[cadquery.Face] = []
    for face in faces:
        if side == "inside":
            outer_face, inner_face = face, _offset_face(face, -thickness)
        elif side == "outside":
            outer_face, inner_face = _offset_face(face, thickness), face
        else:
            outer_face, inner_face = _offset_face(face, thickness / 2.0), _offset_face(face, -thickness / 2.0)
        if outer_face is None or inner_face is None:
            raise KernelError(f"薄件厚度 {thickness:g} mm 太大，輪廓向內偏移後已經沒有空間")
        try:
            ring = outer_face.cut(inner_face)
        except Exception as exc:  # noqa: BLE001
            raise KernelError(f"薄件輪廓計算失敗：{exc}") from None
        pieces = [f for f in ring.Faces() if f.Area() > 1e-9]
        if not pieces:
            raise KernelError("薄件輪廓計算後沒有面積")
        rings.extend(pieces)
    return rings


# ---------------------------------------------------------------------------
# open thin profiles
# ---------------------------------------------------------------------------


def _side_of(wire: cadquery.Wire, other: cadquery.Wire, normal: Vec3) -> float:
    """Positive when ``other`` lies to the right of the travel direction of ``wire`` (seen from the tip of ``normal``)."""
    mid = other.positionAt(0.5)
    best = None
    for k in range(65):
        p = wire.positionAt(k / 64.0)
        gap = (mid - p).Length
        if best is None or gap < best[0]:
            best = (gap, p, wire.tangentAt(k / 64.0))
    _, nearest, tangent = best
    right = tangent.cross(cadquery.Vector(*normal))
    return (mid - nearest).dot(right)


def _offset_open_wire(wire: cadquery.Wire, plane_origin: Vec3, plane_normal: Vec3, distance: float) -> cadquery.Wire:
    """One-sided offset of an open ``wire`` lying in the plane: positive goes to the right of the travel
    direction when seen from the tip of ``plane_normal``, negative to the left."""
    unit = _unit(plane_normal)
    edges = wire.Edges()
    if len(edges) == 1 and edges[0].geomType() == "LINE":  # a lone straight line has no plane for the kernel to find
        tangent = wire.tangentAt(0.0)
        shift = tangent.cross(cadquery.Vector(*unit)).normalized() * distance
        return cadquery.Wire.assembleEdges([cadquery.Edge.makeLine(edges[0].startPoint() + shift, edges[0].endPoint() + shift)])
    result = None
    for attempt in (distance, -distance):
        try:
            maker = BRepOffsetAPI_MakeOffset()
            maker.Init(GeomAbs_JoinType.GeomAbs_Intersection, True)
            maker.AddWire(wire.wrapped)
            maker.Perform(attempt)
            shape = cadquery.Shape.cast(maker.Shape())
        except Exception as exc:  # noqa: BLE001
            raise KernelError(f"開放輪廓無法偏移成薄件（{type(exc).__name__}）：壁厚可能太大或輪廓太短") from None
        wires = shape.Wires()
        if len(wires) != 1:
            raise KernelError("開放輪廓偏移後沒有得到一條連續的線，請縮小壁厚")
        # the kernel decides which side a positive distance means from its own plane normal; check it
        if (_side_of(wire, wires[0], unit) > 0.0) == (distance > 0.0):
            return wires[0]
        result = wires[0]
        if attempt == -distance:
            break
    assert result is not None
    return result


def thin_open_face(
    wire: cadquery.Wire, thickness: float, side: str, plane_origin: Vec3, plane_normal: Vec3
) -> cadquery.Face:
    """The strip of width ``thickness`` along an open ``wire`` (a closed face with flat ends).

    ``side`` ``inside`` puts the strip on the left of the travel direction (seen from the tip of the
    plane normal), ``outside`` on the right, ``mid`` centres it on the wire.
    """
    if side not in THIN_SIDES:
        raise KernelError(f"薄件方向必須是 {'、'.join(THIN_SIDES)} 之一，目前為 {side!r}")
    if not (math.isfinite(thickness) and thickness > 0.0):
        raise KernelError(f"薄件厚度必須是有限的正數，目前為 {thickness!r}")
    if side == "mid":
        first = _offset_open_wire(wire, plane_origin, plane_normal, thickness / 2.0)
        second = _offset_open_wire(wire, plane_origin, plane_normal, -thickness / 2.0)
    elif side == "outside":
        first, second = wire, _offset_open_wire(wire, plane_origin, plane_normal, thickness)
    else:
        first, second = wire, _offset_open_wire(wire, plane_origin, plane_normal, -thickness)
    try:
        a0, a1 = first.startPoint(), first.endPoint()
        if (second.startPoint() - a0).Length > (second.endPoint() - a0).Length:
            second = cadquery.Wire(second.wrapped.Reversed())
        b0, b1 = second.startPoint(), second.endPoint()
        edges = list(first.Edges())
        edges.append(cadquery.Edge.makeLine(a1, b1))
        edges.extend(cadquery.Wire(second.wrapped.Reversed()).Edges())
        edges.append(cadquery.Edge.makeLine(b0, a0))
        outline = cadquery.Wire.assembleEdges(edges)
        face = cadquery.Face.makeFromWires(outline)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"薄件輪廓計算失敗：{exc}") from None
    if not face.isValid() or face.Area() <= 1e-9:
        raise KernelError(f"薄件厚度 {thickness:g} mm 讓輪廓自我相交或沒有面積，請縮小厚度")
    return face


# ---------------------------------------------------------------------------
# faces: projection of a point
# ---------------------------------------------------------------------------


def project_to_face(face: cadquery.Face, point: Vec3, tol: float = 1e-6) -> tuple[Vec3, Vec3, bool]:
    """Closest point of the face's surface to ``point``: ``(point, outward normal, inside the face)``."""
    surface = BRep_Tool.Surface_s(face.wrapped)
    try:
        projector = GeomAPI_ProjectPointOnSurf(gp_Pnt(*point), surface)
        if projector.NbPoints() < 1:
            raise KernelError("點無法投影到所選的面上")
        u, v = projector.LowerDistanceParameters()
    except KernelError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"點無法投影到所選的面上（{type(exc).__name__}）") from None
    position, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face.wrapped).Normal(u, v, position, normal)
    if normal.Magnitude() < 1e-12:
        raise KernelError("所選的面在這個位置沒有法向（奇異點）")
    normal.Normalize()
    classifier = BRepClass_FaceClassifier()
    try:
        classifier.Perform(face.wrapped, gp_Pnt2d(u, v), max(tol, 1e-7))
        inside = classifier.State() in (TopAbs_IN, TopAbs_ON)
    except Exception:  # noqa: BLE001
        inside = False
    return (position.X(), position.Y(), position.Z()), (normal.X(), normal.Y(), normal.Z()), inside


# ---------------------------------------------------------------------------
# variable-radius, face and full-round fillets
# ---------------------------------------------------------------------------

_CHAIN_TOL = 1e-5


def _endpoints(edge: cadquery.Edge) -> tuple[Vec3, Vec3]:
    a, b = edge.startPoint(), edge.endPoint()
    return (a.x, a.y, a.z), (b.x, b.y, b.z)


def _key(point: Vec3) -> tuple[int, int, int]:
    return (round(point[0] / _CHAIN_TOL), round(point[1] / _CHAIN_TOL), round(point[2] / _CHAIN_TOL))


def order_edge_chain(
    edges: list[cadquery.Edge], reverse: bool = False
) -> tuple[list[cadquery.Edge], list[Vec3], bool]:
    """Put connected ``edges`` in travel order: ``(edges, vertex positions, closed)``.

    An open chain starts at the end whose position is smaller (x, then y, then z), a closed one at its
    smallest vertex and goes towards the smaller neighbour; ``reverse`` travels the other way. The
    positions list has one more entry than there are edges for an open chain, and as many for a closed one.
    """
    if not edges:
        raise KernelError("沒有選取任何邊")
    ends = [_endpoints(e) for e in edges]
    at: dict[tuple[int, int, int], list[tuple[int, int]]] = {}
    for index, pair in enumerate(ends):
        for slot, point in enumerate(pair):
            at.setdefault(_key(point), []).append((index, slot))
    if any(len(v) > 2 for v in at.values()):
        raise KernelError("所選的邊在某個頂點分岔，可變半徑圓角需要一條不分岔的邊鏈")
    singles = [k for k, v in at.items() if len(v) == 1]
    if len(singles) not in (0, 2):
        raise KernelError("所選的邊沒有連成一條連續的鏈（有缺口或分成多段）")
    closed = not singles
    position_of = {_key(p): p for pair in ends for p in pair}
    start_key = min(singles if singles else list(at), key=lambda k: position_of[k])
    ordered: list[cadquery.Edge] = []
    points: list[Vec3] = [position_of[start_key]]
    used: set[int] = set()
    here = start_key
    while len(used) < len(edges):
        options = [(i, s) for i, s in at[here] if i not in used]
        if not options:
            raise KernelError("所選的邊沒有連成一條連續的鏈（有缺口或分成多段）")
        if len(options) > 1:  # closed chain start: both neighbours are open, go towards the smaller one
            options.sort(key=lambda o: position_of[_key(ends[o[0]][1 - o[1]])], reverse=reverse)
        index, slot = options[0]
        used.add(index)
        ordered.append(edges[index])
        here = _key(ends[index][1 - slot])
        points.append(position_of[here])
    if closed:
        points.pop()
    if reverse and not closed:
        ordered.reverse()
        points.reverse()
    return ordered, points, closed


def _run_variable(shape: cadquery.Shape, ordered: list[cadquery.Edge], radius_at: dict, scale: float):
    builder = BRepFilletAPI_MakeFillet(shape.wrapped)
    try:
        for edge in ordered:
            if builder.Contour(edge.wrapped) == 0:
                builder.Add(edge.wrapped)
        for contour in range(1, builder.NbContours() + 1):
            for position in range(1, builder.NbEdges(contour) + 1):
                edge = cadquery.Edge(builder.Edge(contour, position))
                for vertex in edge.Vertices():
                    radius = radius_at.get(_key((vertex.X, vertex.Y, vertex.Z)))
                    if radius is None:
                        raise KernelError(
                            "所選的邊與相切的鄰邊連成更長的邊鏈，圓角會延伸到沒選的邊；請把整條相切的鏈都選起來"
                        )
                    builder.SetRadius(radius * scale, contour, vertex.wrapped)
        builder.Build()
    except KernelError:
        raise
    except Exception:  # noqa: BLE001
        return None
    if not builder.IsDone():
        return None
    result = cadquery.Shape.cast(builder.Shape())
    return result if result.isValid() and result.Solids() else None


def fillet_variable(
    shape: cadquery.Shape, edges: list[cadquery.Edge], radii: list[float], reverse: bool = False
) -> cadquery.Shape:
    """Fillet along a chain of ``edges`` with the radius ``radii[i]`` at the i-th vertex of the chain.

    The chain order is the one :func:`order_edge_chain` gives. Between vertices the radius changes smoothly.
    """
    ordered, points, closed = order_edge_chain(edges, reverse)
    if len(radii) != len(points):
        listing = "、".join("(" + ", ".join(f"{c:.4g}" for c in p) + ")" for p in points)
        raise KernelError(
            f"可變半徑圓角需要 {len(points)} 個半徑（邊鏈上每個頂點一個），目前給了 {len(radii)} 個；頂點順序：{listing}"
        )
    for value in radii:
        if not (math.isfinite(value) and value > 0.0):
            raise KernelError(f"圓角半徑必須是有限的正數，目前為 {value!r}")
    radius_at = {_key(p): r for p, r in zip(points, radii)}
    result = _run_variable(shape, ordered, radius_at, 1.0)
    if result is None:
        scale = 1.0
        for _ in range(7):
            scale /= 2.0
            if _run_variable(shape, ordered, radius_at, scale) is not None:
                raise KernelError(
                    f"可變半徑圓角失敗：半徑過大，全部縮小到 {scale:.3g} 倍（最大半徑約 {max(radii) * scale:.3g} mm）以下才做得出來"
                )
        raise KernelError("所選的邊鏈無法做可變半徑圓角：邊太短、相鄰面不相容，或與其他圓角衝突")
    return _check_result(shape, result, "可變半徑圓角")


def face_edges_between(
    shape: cadquery.Shape, faces_a: list[cadquery.Face], faces_b: list[cadquery.Face]
) -> list[cadquery.Edge]:
    """Edges of ``shape`` shared by a face of ``faces_a`` and a face of ``faces_b`` (no duplicates)."""
    found: list[cadquery.Edge] = []
    for edge in shape.Edges():
        in_a = any(edge.isSame(e) for f in faces_a for e in f.Edges())
        in_b = any(edge.isSame(e) for f in faces_b for e in f.Edges())
        if in_a and in_b and not any(edge.isSame(x) for x in found):
            found.append(edge)
    return found


def fillet_full_round(
    shape: cadquery.Shape, side_a: cadquery.Face, center: cadquery.Face, side_b: cadquery.Face
) -> cadquery.Shape:
    """Replace ``center`` by a half round that is tangent to ``side_a`` and ``side_b`` (parallel planes).

    The radius is half the distance between the two side faces; it is taken a millionth smaller because
    the kernel fails when the two fillets meet exactly, which leaves a sliver face a few nanometres wide.
    """
    for face in (side_a, side_b):
        if face.geomType() != "PLANE":
            raise KernelError("完全圓角的兩個側面目前必須是平面")
    na, nb = side_a.normalAt(), side_b.normalAt()
    if abs(na.dot(nb)) < 1.0 - 1e-6:
        raise KernelError("完全圓角的兩個側面必須互相平行（半徑才是固定的）")
    gap = abs((side_b.Center() - side_a.Center()).dot(na))
    if gap < 1e-6:
        raise KernelError("完全圓角的兩個側面在同一個平面上")
    edges_a = face_edges_between(shape, [side_a], [center])
    edges_b = face_edges_between(shape, [side_b], [center])
    if not edges_a or not edges_b:
        raise KernelError("中間面必須同時與兩個側面各共用一條邊（三個面要依序相鄰）")
    return fillet_edges(shape, edges_a + edges_b, gap / 2.0 * (1.0 - 1e-6))
