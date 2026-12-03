"""Direct editing of faces (SolidWorks 「刪除面」「偏移面」「移動面」), useful on imported bodies without history.

- :func:`delete_faces` removes faces and heals the hole by extending the neighbouring faces
  (OCC ``BOPAlgo_RemoveFeatures``): a fillet disappears into the sharp edge, a hole is filled, a boss is shaved off.
- :func:`offset_faces` moves faces along their normals by a distance, the neighbours extend or trim to follow
  (OCC ``BRepOffset_MakeOffset`` with a per-face offset). Positive = away from the material (the body grows there).
- :func:`move_faces` translates / rotates faces: parallel planar faces without rotation are an offset along the normal;
  anything else (a hole wall, a boss, a pocket) is removed and its volume re-added at the moved place.
- :func:`fill_faces` (刪除並填補) removes faces and closes the opening with a surface fitted to its boundary
  (OCC ``BRepFill_Filling``) instead of extending the neighbours; :func:`replace_faces` (取代面) swaps faces for a
  plane or another face: material is added or cut away between the old face and the new surface.

All of them work on the one body that owns the faces and leave the other bodies of the part alone.
Failures raise :class:`KernelError` with a zh-TW message.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import cadquery
from OCP.BOPAlgo import BOPAlgo_RemoveFeatures
from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
from OCP.BRepFill import BRepFill_Filling
from OCP.BRepOffset import BRepOffset_MakeOffset, BRepOffset_Skin
from OCP.GeomAbs import GeomAbs_C0, GeomAbs_Intersection
from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
from OCP.ShapeFix import ShapeFix_Solid
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from shincad.kernel.booleans import common, cut, fuse
from shincad.kernel.bodies import body_index_of_face, replace_body, solids_of
from shincad.kernel.errors import KernelError
from shincad.kernel.topology import list_faces
from shincad.kernel.volume import measure_volume

__all__ = ["delete_faces", "fill_faces", "move_faces", "offset_faces", "replace_faces"]

Vec3 = tuple[float, float, float]

_MIN_VOLUME = 1e-6
_TOLERANCE = 1e-4


def _owner(shape: cadquery.Shape, face_indices: Sequence[int]) -> tuple[int, cadquery.Solid, list[cadquery.Face]]:
    if not face_indices:
        raise KernelError("請至少選一個面")
    faces = shape.Faces()
    for i in face_indices:
        if not 0 <= i < len(faces):
            raise KernelError(f"面編號 {i} 超出範圍 [0, {len(faces) - 1}]")
    owners = {body_index_of_face(shape, i) for i in face_indices}
    if len(owners) != 1:
        raise KernelError("所選的面屬於不同的本體，一次只能編輯同一個本體的面")
    index = owners.pop()
    return index, solids_of(shape)[index], [faces[i] for i in face_indices]


def _as_solid(result: cadquery.Shape, what: str) -> cadquery.Shape:
    """The solid(s) of an OCC result; a bare shell is closed into a solid."""
    solids = [s for s in result.Solids() if s.Volume() > _MIN_VOLUME]
    if not solids:
        shells = result.Shells()
        if not shells:
            raise KernelError(f"{what}沒有產生實體")
        fixer = ShapeFix_Solid()
        solid = fixer.SolidFromShell(shells[0].wrapped)
        solids = [cadquery.Solid(solid)]
        if solids[0].Volume() < 0:
            raise KernelError(f"{what}的結果方向相反，已中止")
    for solid in solids:
        if not solid.isValid():
            raise KernelError(f"{what}的結果無效")
    return solids[0] if len(solids) == 1 else cadquery.Compound.makeCompound(solids)


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------


def _remove_features(solid: cadquery.Solid, faces: Sequence[cadquery.Face]) -> cadquery.Shape:
    remover = BOPAlgo_RemoveFeatures()
    remover.SetShape(solid.wrapped)
    for face in faces:
        remover.AddFaceToRemove(face.wrapped)
    try:
        remover.Perform()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"幾何核心刪除面時發生錯誤：{exc}") from None
    if remover.HasErrors():
        raise KernelError("無法刪除所選的面並修補：周圍的面延伸後無法相接（試著連同它周圍的圓角或相鄰面一起選）")
    try:
        result = cadquery.Shape.cast(remover.Shape())
    except Exception:  # noqa: BLE001
        raise KernelError("無法刪除所選的面並修補：幾何核心沒有產生結果") from None
    return _as_solid(result, "刪除面")


def delete_faces(shape: cadquery.Shape, face_indices: Sequence[int]) -> cadquery.Shape:
    """刪除並修補: remove the faces, the neighbours extend until they meet."""
    index, solid, faces = _owner(shape, face_indices)
    before = measure_volume(solid).value
    result = _remove_features(solid, faces)
    after = measure_volume(result).value
    if abs(after - before) < 1e-9 * max(before, 1.0):
        raise KernelError("無法刪除所選的面並修補：刪除後實體沒有改變（這些面是實體的主要面，周圍的面無法延伸補上）")
    return replace_body(shape, index, [result])


# ---------------------------------------------------------------------------
# delete and fill
# ---------------------------------------------------------------------------


def fill_faces(shape: cadquery.Shape, face_indices: Sequence[int]) -> cadquery.Shape:
    """刪除並填補: remove the faces and close each opening with a surface fitted to its boundary edges."""
    index, solid, faces = _owner(shape, face_indices)
    before = measure_volume(solid).value
    doomed = [f.wrapped for f in faces]
    remaining = [f for f in solid.Faces() if not any(f.wrapped.IsSame(d) for d in doomed)]
    if not remaining:
        raise KernelError("不能刪除實體的所有面")
    sewing = BRepBuilderAPI_Sewing(1e-5)
    for face in remaining:
        sewing.Add(face.wrapped)
    sewing.Perform()
    bounds = ShapeAnalysis_FreeBounds(sewing.SewedShape(), 1e-5, False, False)
    wires = cadquery.Compound(bounds.GetClosedWires()).Wires()
    if not wires:
        raise KernelError("刪除面後找不到封閉的開口，無法填補")
    patches: list[cadquery.Face] = []
    for wire in wires:
        filling = BRepFill_Filling(3, 15, 2, False, 1e-4, 1e-4, 0.01, 0.1, 8, 9)
        explorer = TopExp_Explorer(wire.wrapped, TopAbs_EDGE)
        while explorer.More():
            filling.Add(TopoDS.Edge_s(explorer.Current()), GeomAbs_C0, True)
            explorer.Next()
        try:
            filling.Build()
        except Exception as exc:  # noqa: BLE001
            raise KernelError(f"幾何核心填補開口時發生錯誤：{exc}") from None
        if not filling.IsDone():
            raise KernelError("無法填補所選面留下的開口（邊界太複雜）")
        patches.append(cadquery.Face(filling.Face()))
    final = BRepBuilderAPI_Sewing(1e-4)
    for face in [*remaining, *patches]:
        final.Add(face.wrapped)
    final.Perform()
    shells = cadquery.Shape.cast(final.SewedShape()).Shells()
    if not shells:
        raise KernelError("填補後的面無法縫合成封閉的實體")
    fixer = ShapeFix_Solid()
    try:
        result = _as_solid(cadquery.Solid(fixer.SolidFromShell(shells[0].wrapped)), "刪除並填補")
    except KernelError:
        raise
    except Exception:  # noqa: BLE001
        raise KernelError("填補後的面無法縫合成封閉的實體") from None
    if abs(measure_volume(result).value - before) < 1e-9 * max(before, 1.0):
        raise KernelError("刪除並填補後實體沒有改變")
    return replace_body(shape, index, [result])


# ---------------------------------------------------------------------------
# replace
# ---------------------------------------------------------------------------


def _outward_normal(face: cadquery.Face) -> Vec3:
    n = face.normalAt(face.Center())
    return (n.x, n.y, n.z)


def _extruded(face: cadquery.Face, direction: Vec3, length: float) -> cadquery.Shape:
    return cadquery.Solid.extrudeLinear(face, cadquery.Vector(*(c * length for c in direction)))


def replace_faces(shape: cadquery.Shape, face_indices: Sequence[int], tool: cadquery.Face) -> cadquery.Shape:
    """取代面: move ``face_indices`` onto the surface of ``tool`` (a plane or another face).

    The material between a face and the tool surface, seen along the face's normal inside the face's outline,
    is added (tool outside the body) or cut away (tool inside it). The outline keeps its sides: they extend or
    shorten straight along the normal.
    """
    index, solid, faces = _owner(shape, face_indices)
    before = measure_volume(solid).value
    box = solid.BoundingBox()
    tool_box = tool.BoundingBox()
    size = max(box.xlen, box.ylen, box.zlen, tool_box.xlen, tool_box.ylen, tool_box.zlen) * 3.0 + 10.0
    added: list[cadquery.Shape] = []
    removed: list[cadquery.Shape] = []
    for face in faces:
        normal = _outward_normal(face)
        back = (-normal[0], -normal[1], -normal[2])
        for footprint_dir, tool_dir, bucket in ((normal, back, added), (back, normal, removed)):
            try:
                region = common(_extruded(face, footprint_dir, size), _extruded(tool, tool_dir, size))
            except KernelError:
                continue  # the tool lies on the other side: nothing to add (or to cut) here
            if measure_volume(region).value > _MIN_VOLUME:
                bucket.append(region)
    if not added and not removed:
        raise KernelError("取代後實體沒有改變：目標面已經在刀具面上，或刀具面沒有涵蓋目標面的範圍")
    result: cadquery.Shape = solid
    try:
        for piece in added:
            result = fuse(result, piece, keep_small_solids=True)
        for piece in removed:
            result = cut(result, piece, keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"取代面的布林運算失敗：{exc}") from None
    result = _as_solid(result, "取代面")
    if len(result.Solids()) > 1:
        raise KernelError("取代後的實體分成了多個部分（刀具面可能把目標面削穿了），已中止")
    if abs(measure_volume(result).value - before) < 1e-9 * max(before, 1.0):
        raise KernelError("取代後實體沒有改變")
    return replace_body(shape, index, [result])


# ---------------------------------------------------------------------------
# offset
# ---------------------------------------------------------------------------


def offset_faces(shape: cadquery.Shape, face_indices: Sequence[int], distance: float) -> cadquery.Shape:
    """Move the faces ``distance`` mm along their outward normals (negative: into the material)."""
    if not math.isfinite(distance) or abs(distance) < 1e-9:
        raise KernelError("偏移距離不可為 0")
    index, solid, faces = _owner(shape, face_indices)
    before = measure_volume(solid).value
    offsetter = BRepOffset_MakeOffset()
    try:
        offsetter.Initialize(solid.wrapped, 0.0, _TOLERANCE, BRepOffset_Skin, True, False, GeomAbs_Intersection, False)
        for face in faces:
            offsetter.SetOffsetOnFace(face.wrapped, float(distance))
        offsetter.MakeOffsetShape()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"幾何核心偏移面時發生錯誤：{exc}") from None
    if not offsetter.IsDone():
        raise KernelError("無法偏移所選的面：周圍的面延伸或修剪後無法相接（偏移量太大或形狀太複雜）")
    try:
        offset_shape = cadquery.Shape.cast(offsetter.Shape())
    except Exception:  # noqa: BLE001  (OCC hands back a null shape when the neighbours cannot meet)
        raise KernelError("無法偏移所選的面：周圍的面延伸或修剪後無法相接（偏移量太大或形狀太複雜）") from None
    result = _as_solid(offset_shape, "偏移面")
    after = measure_volume(result).value
    if after <= _MIN_VOLUME:
        raise KernelError("偏移後沒有剩餘材料")
    if (distance > 0) != (after > before):
        raise KernelError("偏移的結果不合理（體積變化與偏移方向不符），已中止")
    return replace_body(shape, index, [result])


# ---------------------------------------------------------------------------
# move
# ---------------------------------------------------------------------------


def _same_plane_direction(shape: cadquery.Shape, face_indices: Sequence[int]) -> Vec3 | None:
    """The common outward normal when every face is planar and they are all parallel, else ``None``."""
    infos = list_faces(shape)
    normal: Vec3 | None = None
    for i in face_indices:
        n = infos[i].normal
        if infos[i].surface_type != "plane" or n is None:
            return None
        if normal is None:
            normal = n
        elif abs(sum(a * b for a, b in zip(normal, n))) < 1.0 - 1e-6:
            return None
    return normal


def move_faces(
    shape: cadquery.Shape,
    face_indices: Sequence[int],
    *,
    translate: Vec3 = (0.0, 0.0, 0.0),
    rotate: tuple[Vec3, Vec3, float] | None = None,
) -> cadquery.Shape:
    """Translate the faces by ``translate`` and/or turn them ``rotate`` = (point, axis direction, degrees)."""
    turning = rotate is not None and abs(rotate[2]) > 1e-9
    sliding = any(abs(c) > 1e-9 for c in translate)
    if not turning and not sliding:
        raise KernelError("移動距離與旋轉角度都是 0，面不會改變")
    index, solid, faces = _owner(shape, face_indices)
    if not turning:
        normal = _same_plane_direction(shape, face_indices)
        if normal is not None:
            along = sum(a * b for a, b in zip(normal, translate))
            if abs(along) < 1e-9:
                raise KernelError("平面只在自己的平面內滑動，形狀不會改變（要移動平面請沿它的法向移動）")
            return offset_faces(shape, face_indices, along)
    before = measure_volume(solid).value
    base = _remove_features(solid, faces)  # the body without the feature the faces belong to
    base_volume = measure_volume(base).value
    if abs(base_volume - before) < 1e-9 * max(before, 1.0):
        raise KernelError("所選的面移除後實體沒有改變，無法移動（盲孔、凸台、凹槽要連同底面或頂面一起選）")
    try:
        if base_volume > before:  # a hole / pocket: its void moves
            void = _delta(base, solid)
            result = cut(base, _moved(void, translate, rotate), keep_small_solids=True)
        else:  # a boss / rib: its material moves
            material = _delta(solid, base)
            result = fuse(base, _moved(material, translate, rotate), keep_small_solids=True)
    except KernelError as exc:
        raise KernelError(f"移動後與周圍的材料無法結合：{exc}") from None
    if len(result.Solids()) > len(base.Solids()):
        raise KernelError("移動後的部分與本體分離了，已中止")
    return replace_body(shape, index, [result])


def _delta(big: cadquery.Shape, small: cadquery.Shape) -> cadquery.Shape:
    """The material ``big`` has more than ``small``."""
    try:
        diff = big.cut(small)
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"找不到面所屬的特徵體積：{exc}") from None
    solids = [s for s in diff.Solids() if s.Volume() > _MIN_VOLUME]
    if not solids:
        raise KernelError("找不到面所屬的特徵體積")
    return solids[0] if len(solids) == 1 else cadquery.Compound.makeCompound(solids)


def _moved(shape: cadquery.Shape, translate: Vec3, rotate: tuple[Vec3, Vec3, float] | None) -> cadquery.Shape:
    piece = shape
    if rotate is not None and abs(rotate[2]) > 1e-9:
        point, direction, angle = rotate
        start = cadquery.Vector(*point)
        piece = piece.rotate(start, start + cadquery.Vector(*direction), angle)
    if any(abs(c) > 1e-9 for c in translate):
        piece = piece.translate(cadquery.Vector(*translate))
    return piece
