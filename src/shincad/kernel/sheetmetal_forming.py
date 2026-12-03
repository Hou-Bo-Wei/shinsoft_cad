"""Forming tools (成形工具) for sheet metal: louver, dimple, rib, extruded hole and lance (Wave AJ).

A forming tool is pressed into one face of the sheet at a point with a rotation. Every tool is built in a local
frame whose ``w`` axis is the outward normal of the picked face (the sheet occupies ``w`` in ``[-T, 0]``) and
whose ``u``/``v`` axes lie in the face; the finished shapes are then moved onto the face.

* shell tools (dimple, rib, extruded hole, lance) are an ``outer`` solid that raises the sheet and an ``inner``
  solid, the outer one offset by the sheet thickness: ``result = (sheet + outer) - inner``. The volume change is
  ``V(outer above the face) - V(inner)``;
* the louver cuts a slot and adds a tab of the sheet thickness tilted about one slot edge.

The forming never gets flattened: the flat pattern is made from the sheet without the forming tools and shows
each one as an outline with a centre mark (see ``core/sheetmetal_forming_features.py``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import cadquery as cq
import numpy as np

from shincad.kernel.booleans import cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.sheetmetal import _cq, _transform, _unit, _vec
from shincad.kernel.solid_ops import point_in_face, shell_solid
from shincad.kernel.topology import get_face, list_faces

__all__ = [
    "ALL_TOOLS",
    "CUSTOM_TOOL",
    "CustomTool",
    "FORMING_TOOLS",
    "FormingInfo",
    "apply_forming",
    "face_frame",
    "forming_outline",
]

FORMING_TOOLS = ("louver", "dimple", "rib", "extruded_hole", "lance")
#: A forming tool made from a part (body + removed faces + locating sketch).
CUSTOM_TOOL = "custom"
ALL_TOOLS = (*FORMING_TOOLS, CUSTOM_TOOL)

_TOL = 1e-6
#: The louver slot is this much wider than the tab so that the two stay separate faces.
_LOUVER_GAP = 0.02
_CIRCLE_POINTS = 36


@dataclass
class CustomTool:
    """A forming tool taken from a part: ``shape`` is the tool body in the part's own coordinates.

    ``frame`` = ``(origin, x_dir, normal)`` of the sheet plane in those coordinates (the locating sketch's plane;
    ``None`` = the part's own origin plane); the body must stand on that plane (its stopping face at ``z = 0``) and
    rise on the ``normal`` side. ``remove`` are the indices of the body's faces that are left open (移除面), like the
    stopping face itself, so the sheet wall follows the body without covering them.
    """

    shape: cq.Shape
    frame: tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]] | None = None
    remove: list[int] = field(default_factory=list)


@dataclass
class FormingInfo:
    """Where a forming tool ended up (world coordinates), for the flat pattern and the tree."""

    tool: str
    center: tuple[float, float, float]
    normal: tuple[float, float, float]
    u: tuple[float, float, float]
    v: tuple[float, float, float]
    outline: list[tuple[float, float, float]] = field(default_factory=list)  # closed loop of the footprint
    flip: bool = False


# ---------------------------------------------------------------------------
# footprints
# ---------------------------------------------------------------------------


def _circle_points(radius: float) -> list[tuple[float, float]]:
    return [
        (radius * math.cos(2.0 * math.pi * i / _CIRCLE_POINTS), radius * math.sin(2.0 * math.pi * i / _CIRCLE_POINTS))
        for i in range(_CIRCLE_POINTS)
    ]


def _stadium_points(length: float, width: float) -> list[tuple[float, float]]:
    r = width / 2.0
    half = length / 2.0 - r
    pts: list[tuple[float, float]] = []
    steps = _CIRCLE_POINTS // 2
    for i in range(steps + 1):  # right cap, from -90 to +90 degrees
        a = -math.pi / 2.0 + math.pi * i / steps
        pts.append((half + r * math.cos(a), r * math.sin(a)))
    for i in range(steps + 1):  # left cap, from 90 to 270 degrees
        a = math.pi / 2.0 + math.pi * i / steps
        pts.append((-half + r * math.cos(a), r * math.sin(a)))
    return pts


def _rect_points(length: float, width: float) -> list[tuple[float, float]]:
    return [(-length / 2.0, -width / 2.0), (length / 2.0, -width / 2.0), (length / 2.0, width / 2.0), (-length / 2.0, width / 2.0)]


def _louver_cut_width(width: float, angle: float) -> float:
    return width * math.cos(math.radians(angle))


# ---------------------------------------------------------------------------
# parameter checks
# ---------------------------------------------------------------------------


def _need(value: float | None, what: str) -> float:
    if value is None or not (math.isfinite(value) and value > 0):
        raise KernelError(f"{what}必須是有限的正數，目前為 {value!r}")
    return float(value)


def forming_outline(
    tool: str, *, length: float | None = None, width: float | None = None, diameter: float | None = None,
    angle: float | None = None,
) -> list[tuple[float, float]]:
    """Footprint of ``tool`` in its local (u, v) plane, centred on the origin, as a closed polygon."""
    if tool == "dimple":
        return _circle_points(_need(diameter, "凸點的直徑") / 2.0)
    if tool == "extruded_hole":
        return _circle_points(_need(diameter, "抽牙孔的直徑") / 2.0)
    if tool == "rib":
        return _stadium_points(_need(length, "壓筋的長度"), _need(width, "壓筋的寬度"))
    if tool == "lance":
        return _rect_points(_need(length, "卡榫的長度"), _need(width, "卡榫的寬度"))
    if tool == "louver":
        return _rect_points(_need(length, "百葉窗的長度") + 2 * _LOUVER_GAP, _louver_cut_width(_need(width, "百葉窗的寬度"), angle or 0.0))
    raise KernelError(f"未知的成形工具 {tool!r}（可用：{'、'.join(FORMING_TOOLS)}）")


# ---------------------------------------------------------------------------
# tool geometry in the local frame
# ---------------------------------------------------------------------------


def _prism(points: list[tuple[float, float, float]], vector: tuple[float, float, float]) -> cq.Solid:
    wire = cq.Wire.makePolygon([cq.Vector(*p) for p in points], close=True)
    return cq.Solid.extrudeLinear(cq.Face.makeFromWires(wire), cq.Vector(*vector))


def _dimple(t: float, diameter: float, height: float) -> tuple[cq.Shape, cq.Shape]:
    r = diameter / 2.0
    if height > r + _TOL:
        raise KernelError(f"凸點高度 {height:g} mm 不可超過半徑 {r:g} mm（最多做成半球）")
    rs = (r * r + height * height) / (2.0 * height)
    if rs <= t + _TOL:
        raise KernelError(f"凸點的球面半徑 {rs:.3g} mm 小於板厚 {t:g} mm，請加大直徑或降低高度")
    w0 = height - rs
    big = 2.0 * rs + 4.0 * t
    slab = cq.Solid.makeBox(2 * big, 2 * big, big, cq.Vector(-big, -big, -t))  # w >= -T
    outer = cq.Solid.makeSphere(rs, cq.Vector(0, 0, w0), cq.Vector(0, 0, 1), -90, 90, 360).intersect(slab)
    inner = cq.Solid.makeSphere(rs - t, cq.Vector(0, 0, w0), cq.Vector(0, 0, 1), -90, 90, 360).intersect(slab)
    return outer, inner


def _rib(t: float, length: float, width: float, height: float, taper: float) -> tuple[cq.Shape, cq.Shape]:
    if width <= 2.0 * t + _TOL:
        raise KernelError(f"壓筋寬度 {width:g} mm 必須大於 2 倍板厚（{2 * t:g} mm）")
    if length < width - _TOL:
        raise KernelError(f"壓筋長度 {length:g} mm 不可小於寬度 {width:g} mm")
    shrink = (height + t) * math.tan(math.radians(taper))
    if width / 2.0 - shrink <= t * 0.5:
        raise KernelError("壓筋的壁面斜度太大或高度太高，頂面沒有剩下寬度；請減小高度或斜度")
    plane = cq.Workplane("XY").workplane(offset=-t)
    outer = plane.slot2D(length, width).extrude(height + t, taper=taper).val()
    inner = (
        cq.Workplane("XY").workplane(offset=-t).slot2D(length - 2.0 * t, width - 2.0 * t).extrude(height, taper=taper).val()
    )
    return outer, inner


def _extruded_hole(t: float, diameter: float, height: float) -> tuple[cq.Shape, cq.Shape]:
    r = diameter / 2.0
    outer = cq.Solid.makeCylinder(r + t, height + t, cq.Vector(0, 0, -t), cq.Vector(0, 0, 1))
    inner = cq.Solid.makeCylinder(r, height + 2.0 * t, cq.Vector(0, 0, -2.0 * t), cq.Vector(0, 0, 1))
    return outer, inner


def _lance(t: float, length: float, width: float, height: float, taper: float) -> tuple[cq.Shape, cq.Shape]:
    """A bridge: a hat-shaped strip across ``length`` (u) pressed up by ``height``, open at both ends of ``width`` (v)."""
    slope = math.tan(math.radians(taper))
    a = length / 2.0
    top_half = a - (height + t) * slope
    if top_half <= t:
        raise KernelError("卡榫的長度太短或斜度太大，頂面沒有剩下寬度；請加長或減小高度／斜度")
    half_w = width / 2.0
    out_pts = [(-a, -half_w, -t), (a, -half_w, -t), (top_half, -half_w, height), (-top_half, -half_w, height)]
    ia = a - t
    itop = ia - height * slope
    in_pts = [(-ia, -half_w, -t), (ia, -half_w, -t), (itop, -half_w, height - t), (-itop, -half_w, height - t)]
    if itop <= 0:
        raise KernelError("卡榫的長度太短，內側沒有剩下寬度")
    outer = _prism(out_pts, (0.0, width, 0.0))
    # open at both ends: the inner cutter sticks out past the strip on both sides
    ext = 0.5 * t
    inner = _prism([(x, -half_w - ext, z) for x, _y, z in in_pts], (0.0, width + 2.0 * ext, 0.0))
    return outer, inner


def _louver(t: float, length: float, width: float, angle: float) -> tuple[cq.Shape, cq.Shape]:
    """``(slot, tab)``: the slot is cut out of the sheet and the tab (tilted by ``angle``) added."""
    if not 5.0 <= angle <= 80.0:
        raise KernelError(f"百葉窗角度必須在 5～80° 之內，目前為 {angle:g}°")
    wc = _louver_cut_width(width, angle)
    half = length / 2.0 + _LOUVER_GAP
    slot = cq.Solid.makeBox(2 * half, wc, t * 3.0, cq.Vector(-half, -wc / 2.0, -2.0 * t))
    slot = slot  # through the sheet (w from -2T to T)
    tab = cq.Solid.makeBox(length, width, t, cq.Vector(-length / 2.0, 0.0, -t))
    rotated = tab.rotate(cq.Vector(0, 0, -t), cq.Vector(1, 0, -t), angle)
    return slot, rotated.translate(cq.Vector(0.0, -wc / 2.0, 0.0))


def _frame_matrix(frame) -> np.ndarray:  # type: ignore[no-untyped-def]
    """4x4 matrix tool coordinates -> local frame (the sheet plane is ``z = 0``, outward is ``+z``)."""
    if frame is None:
        return np.eye(4)
    origin, x_dir, normal = (np.array(v, dtype=float) for v in frame)
    z = _unit(normal)
    x = _unit(x_dir - z * float(x_dir @ z))
    y = np.cross(z, x)
    return np.linalg.inv(_matrix(origin, x, y, z))


def _down_faces(shape: cq.Shape, z: float = 0.0, tol: float = 1e-4) -> list[cq.Face]:
    """Planar faces of ``shape`` lying at height ``z`` whose outward normal points down."""
    found = []
    for face in shape.Faces():
        if face.geomType() != "PLANE":
            continue
        n = face.normalAt()
        if n.z < -0.9999 and abs(face.Center().z - z) < tol:
            found.append(face)
    return found


def _custom_local(custom: CustomTool, thickness: float) -> tuple[cq.Shape, cq.Shape, list[tuple[float, float]]]:
    """``(wall, hollow, outline)`` of a custom tool in the local frame.

    ``wall`` is the sheet metal shell that follows the tool body (thickness ``thickness``, open at the stopping face
    and the removed faces), ``hollow`` the void inside it plus the sheet material below its opening (cut from the
    sheet), ``outline`` the footprint of the body on the sheet plane.
    """
    from shincad.kernel.sheetmetal_profile import face_polygon

    body = custom.shape
    if not body.Solids():
        raise KernelError("自訂成形工具的本體不是實體")
    if custom.remove and max(custom.remove) >= len(body.Faces()):
        raise KernelError("自訂成形工具的移除面超出本體的面數")
    local = _transform(body, _frame_matrix(custom.frame))
    remove_faces = [get_face(local, i) for i in custom.remove]
    box = local.BoundingBox()
    if abs(box.zmin) > 1e-3 * max(1.0, box.DiagonalLength):
        raise KernelError(
            f"自訂成形工具的停止面必須落在鈑金平面上：本體底部離定位平面 {box.zmin:g} mm；"
            "請用定位草圖把座標系放在停止面上（本體要朝草圖法向那一側長出去）"
        )
    if box.zmax <= 1e-6:
        raise KernelError("自訂成形工具的本體沒有高出鈑金平面（請檢查定位草圖的法向方向）")
    stop = _down_faces(local)
    if not stop:
        raise KernelError("自訂成形工具的本體沒有停止面（位在定位平面上、朝下的平面）")
    open_faces = [*stop, *remove_faces]
    try:
        wall = shell_solid(local, open_faces, thickness)
    except KernelError as exc:
        raise KernelError(f"自訂成形工具無法依板厚 {thickness:g} mm 做成薄殼（本體的最小特徵可能小於板厚）：{exc}") from exc
    void = cut(local, wall, keep_small_solids=True)
    pieces: list[cq.Shape] = list(void.Solids())
    if not pieces:
        raise KernelError("自訂成形工具太小，板厚的薄殼把內部填滿了")
    for face in _down_faces(void):
        pieces.append(cq.Solid.extrudeLinear(face, cq.Vector(0, 0, -1.5 * thickness)))
    hollow = pieces[0]
    for extra in pieces[1:]:
        hollow = fuse(hollow, extra, keep_small_solids=True)
    base = max(stop, key=lambda f: f.Area())
    outline = [(p[0], p[1]) for p in face_polygon(base, 16)]
    return wall, hollow, outline


# ---------------------------------------------------------------------------
# frame on a face
# ---------------------------------------------------------------------------


def face_frame(shape: cq.Shape, face_index: int, point: tuple[float, float, float] | None, rotation: float) -> tuple:
    """``(center, u, v, n, face)`` of the sheet face: ``n`` outward, ``u`` rotated by ``rotation`` degrees.

    ``point`` is projected onto the face plane; without it the face centre is used.
    """
    faces = list_faces(shape)
    if not 0 <= face_index < len(faces):
        raise KernelError(f"面編號 {face_index} 超出範圍")
    info = faces[face_index]
    if info.surface_type != "plane" or info.normal is None:
        raise KernelError("成形工具只能放在平面上（請選取鈑金的平面）")
    face = get_face(shape, face_index)
    n = _unit(_vec(info.normal))
    origin = _vec(info.center) if point is None else _vec(point)
    origin = origin - n * float((origin - _vec(info.center)) @ n)
    ref = np.array([1.0, 0.0, 0.0])
    u0 = ref - n * float(ref @ n)
    if np.linalg.norm(u0) < 1e-3:
        ref = np.array([0.0, 1.0, 0.0])
        u0 = ref - n * float(ref @ n)
    u0 = _unit(u0)
    v0 = np.cross(n, u0)
    a = math.radians(rotation)
    u = u0 * math.cos(a) + v0 * math.sin(a)
    v = np.cross(n, u)
    return origin, u, v, n, face


def _matrix(origin: np.ndarray, u: np.ndarray, v: np.ndarray, n: np.ndarray) -> np.ndarray:
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = u, v, n, origin
    return m


def _apply_custom(shape, face, origin, u, v, n, custom: CustomTool, thickness: float, flip: bool):  # type: ignore[no-untyped-def]
    wall, hollow, outline_local = _custom_local(custom, thickness)
    for px, py in outline_local:
        point = origin + u * px + v * py
        if not point_in_face(face, (float(point[0]), float(point[1]), float(point[2])), tol=1e-6):
            raise KernelError("成形工具超出了所選的面（請把位置移離邊緣，或縮小成形工具）")
    pair = (wall, hollow)
    if flip:
        pair = tuple(s.mirror("XY", (0.0, 0.0, -thickness / 2.0)) for s in pair)  # type: ignore[assignment]
    matrix = _matrix(origin, u, v, n)
    wall_w, hollow_w = (_transform(s, matrix) for s in pair)
    try:
        result = fuse(cut(shape, hollow_w, keep_small_solids=True), wall_w, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"成形工具（自訂）與鈑金做布林運算失敗：{exc}") from exc
    if not result.isValid() or not result.Solids():
        raise KernelError("成形工具（自訂）的結果無效")
    info = FormingInfo(
        tool=CUSTOM_TOOL,
        center=tuple(float(c) for c in origin),  # type: ignore[arg-type]
        normal=tuple(float(c) for c in n),  # type: ignore[arg-type]
        u=tuple(float(c) for c in u),  # type: ignore[arg-type]
        v=tuple(float(c) for c in v),  # type: ignore[arg-type]
        outline=[tuple(float(c) for c in (origin + u * px + v * py)) for px, py in outline_local],  # type: ignore[misc]
        flip=bool(flip),
    )
    return result, info


# ---------------------------------------------------------------------------
# main entry point
# ---------------------------------------------------------------------------


def apply_forming(  # noqa: PLR0913
    shape: cq.Shape,
    face_index: int,
    tool: str,
    *,
    thickness: float,
    position: tuple[float, float, float] | None = None,
    rotation: float = 0.0,
    flip: bool = False,
    length: float | None = None,
    width: float | None = None,
    height: float | None = None,
    angle: float | None = None,
    diameter: float | None = None,
    taper: float = 15.0,
    custom: CustomTool | None = None,
) -> tuple[cq.Shape, FormingInfo]:
    """Press ``tool`` into the sheet face ``face_index`` of ``shape`` at ``position`` (default: the face centre).

    Returns the new shape and where the tool ended up. ``flip`` presses it to the other side of the sheet
    (the picked face becomes the concave side). The tool must lie completely within the picked face.
    """
    if tool not in ALL_TOOLS:
        raise KernelError(f"未知的成形工具 {tool!r}（可用：{'、'.join(ALL_TOOLS)}）")
    if tool == CUSTOM_TOOL and custom is None:
        raise KernelError("自訂成形工具需要提供工具本體（來源零件）")
    if shape is None or not shape.Solids():
        raise KernelError("需要先有鈑金實體")
    if not (math.isfinite(thickness) and thickness > 0):
        raise KernelError(f"板厚必須是有限的正數，目前為 {thickness!r}")
    origin, u, v, n, face = face_frame(shape, face_index, position, rotation)
    # the picked face has to be a sheet surface: material right behind it, air in front of it
    if not shape.isInside(_cq(origin - n * thickness * 0.5)) and not shape.isInside(_cq(origin - n * thickness * 0.5 + u * 1e-3)):
        raise KernelError("所選的面不是鈑金表面（它後面沒有一個板厚的材料）；請在鈑金平面的面上放成形工具")
    if tool == CUSTOM_TOOL:
        return _apply_custom(shape, face, origin, u, v, n, custom, thickness, flip)  # type: ignore[arg-type]
    d = _need(diameter, "直徑") if tool in ("dimple", "extruded_hole") else None
    h = None
    if tool in ("dimple", "rib", "extruded_hole", "lance"):
        h = _need(height, f"{'凸點' if tool == 'dimple' else '成形'}高度")
    ln = _need(length, "長度") if tool in ("rib", "lance", "louver") else None
    wd = _need(width, "寬度") if tool in ("rib", "lance", "louver") else None

    # footprint on the face must stay inside it
    outline_local = forming_outline(tool, length=ln, width=wd, diameter=d, angle=angle if tool == "louver" else None)
    if tool == "louver":
        ang = float(angle if angle is not None else 30.0)
        outline_local = forming_outline(tool, length=ln, width=wd, diameter=None, angle=ang)
    reach = outline_local
    # the bottom of a tapered tool is wider than its footprint on the face
    margin = 0.0
    if tool == "dimple":
        r = d / 2.0  # type: ignore[operator]
        rs = (r * r + h * h) / (2.0 * h)  # type: ignore[operator]
        margin = math.sqrt(max(rs * rs - (thickness + h - rs) ** 2, 0.0)) - r  # type: ignore[operator]
    elif tool == "extruded_hole":
        margin = thickness
    elif tool in ("rib", "lance"):
        margin = thickness * math.tan(math.radians(taper))
    cx, cy = 0.0, 0.0
    probes: list[tuple[float, float]] = []
    for px, py in reach:
        norm = math.hypot(px, py)
        scale = (norm + max(margin, 0.0)) / norm if norm > _TOL else 1.0
        probes.append((px * scale + cx, py * scale + cy))
    if tool == "louver":
        probes = [(px, py - 0.0) for px, py in probes]
    for px, py in probes:
        point = origin + u * px + v * py
        if not point_in_face(face, (float(point[0]), float(point[1]), float(point[2])), tol=1e-6):
            raise KernelError("成形工具超出了所選的面（請把位置移離邊緣，或縮小成形工具）")

    # build, flip, move
    if tool == "louver":
        slot, tab = _louver(thickness, ln, wd, ang)  # type: ignore[arg-type]
        local = (slot, tab)
    else:
        if tool == "dimple":
            local = _dimple(thickness, d, h)  # type: ignore[arg-type]
        elif tool == "rib":
            local = _rib(thickness, ln, wd, h, taper)  # type: ignore[arg-type]
        elif tool == "extruded_hole":
            local = _extruded_hole(thickness, d, h)  # type: ignore[arg-type]
        else:
            local = _lance(thickness, ln, wd, h, taper)  # type: ignore[arg-type]
    if flip:
        local = tuple(s.mirror("XY", (0.0, 0.0, -thickness / 2.0)) for s in local)  # type: ignore[assignment]
    matrix = _matrix(origin, u, v, n)
    first, second = (_transform(s, matrix) for s in local)
    try:
        if tool == "louver":
            result = fuse(cut(shape, first, keep_small_solids=True), second, keep_small_solids=True)
        else:
            result = cut(fuse(shape, first, keep_small_solids=True), second, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"成形工具（{tool}）與鈑金做布林運算失敗：{exc}") from exc
    if not result.isValid() or not result.Solids():
        raise KernelError(f"成形工具（{tool}）的結果無效")
    outline3d = [
        tuple(float(c) for c in (origin + u * px + v * py)) for px, py in outline_local
    ]
    info = FormingInfo(
        tool=tool,
        center=tuple(float(c) for c in origin),  # type: ignore[arg-type]
        normal=tuple(float(c) for c in n),  # type: ignore[arg-type]
        u=tuple(float(c) for c in u),  # type: ignore[arg-type]
        v=tuple(float(c) for c in v),  # type: ignore[arg-type]
        outline=outline3d,  # type: ignore[arg-type]
        flip=bool(flip),
    )
    return result, info
