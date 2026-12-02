"""Extrusion of planar faces into solids; pure geometry, no document logic."""

from __future__ import annotations

import math

import cadquery
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf
from OCP.TopLoc import TopLoc_Location

from shincad.kernel.errors import KernelError

__all__ = ["extrude_faces", "intersection_volume"]

_MAX_DEPTH = 1e6
_MIN_PRISM_DEPTH = 1e-7
_M1_TOL = 1e-6
_TOL = 1e-9

_ENDS = ("blind", "symmetric", "two_sided", "through_all", "through_all_both")
_THROUGH_ENDS = ("through_all", "through_all_both")


def _show(value: object) -> str:
    """Short repr for error messages; huge ints exceed Python's int-to-str limit."""
    try:
        text = repr(value)
    except Exception:
        return f"<無法顯示的 {type(value).__name__}>"
    return text if len(text) <= 60 else f"{text[:57]}..."


def _check_depth(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise KernelError(f"{name} 必須是有限數值，目前為 {_show(value)}")
    try:
        number = float(value)
    except OverflowError:
        raise KernelError(
            f"{name} 必須在 (0, {_MAX_DEPTH:g}] mm 範圍內，目前為 {_show(value)}"
        ) from None
    if not math.isfinite(number):
        raise KernelError(f"{name} 必須是有限數值，目前為 {_show(value)}")
    if number <= 0.0:
        raise KernelError(f"{name} 必須是正數，目前為 {_show(value)}")
    if number > _MAX_DEPTH:
        raise KernelError(
            f"{name} 必須在 (0, {_MAX_DEPTH:g}] mm 範圍內，目前為 {_show(value)}"
        )
    return number


def _check_through_clearance(value: object) -> float:
    message = f"through_clearance 必須是有限的非負數值，目前為 {_show(value)}"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise KernelError(message)
    try:
        number = float(value)
    except OverflowError:
        raise KernelError(message) from None
    if not math.isfinite(number) or number < 0.0:
        raise KernelError(message)
    return number


def _check_direction(direction: object) -> tuple[float, float, float]:
    if not isinstance(direction, (tuple, list)) or len(direction) != 3:
        raise KernelError(
            f"拉伸方向必須是 (x, y, z) 三個數值，目前為 {_show(direction)}"
        )
    components: list[float] = []
    for index, value in enumerate(direction):
        message = (
            f"拉伸方向第 {index + 1} 個分量必須是有限數值，目前為 {_show(value)}"
        )
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise KernelError(message)
        try:
            number = float(value)
        except OverflowError:
            raise KernelError(message) from None
        if not math.isfinite(number):
            raise KernelError(message)
        components.append(number)
    largest = max(abs(c) for c in components)
    # scaled first: squaring or summing enormous components would overflow
    scaled = [c / largest for c in components] if largest > 0.0 else components
    length = math.hypot(*scaled)
    if largest * length <= _TOL:
        raise KernelError(f"拉伸方向不可為零向量，目前為 {_show(direction)}")
    return (scaled[0] / length, scaled[1] / length, scaled[2] / length)


def _check_faces(faces: object) -> list[cadquery.Face]:
    if not isinstance(faces, (list, tuple)):
        raise KernelError(f"faces 必須是面的清單，目前為 {type(faces).__name__}")
    if not faces:
        raise KernelError("faces 不可為空清單：拉伸至少需要一個封閉輪廓")
    checked: list[cadquery.Face] = []
    for index, face in enumerate(faces):
        if not isinstance(face, cadquery.Face):
            raise KernelError(
                f"faces[{index}] 必須是 cadquery.Face，目前為 {type(face).__name__}"
            )
        checked.append(face)
    return checked


def _check_faces_coplanar(
    faces: list[cadquery.Face], unit: tuple[float, float, float]
) -> None:
    """through_all sizes every prism from one plane (normal ``unit``).

    Each profile must lie wholly on that plane (through the first face's
    centre): a tilted face centred on it would still stop short of the target.
    """
    anchor = faces[0].Center()
    for index, face in enumerate(faces):
        lo, hi = _target_range(face, anchor, unit)
        offset = max(hi, -lo)
        if offset > _M1_TOL:
            raise KernelError(
                f"through_all 的第 {index + 1} 個輪廓不在同一個平面上"
                f"（沿平面法向偏移 {offset:.3g} mm）：所有輪廓必須與第一個輪廓共面，請拆成多個特徵"
            )


def _profile_normal(face: cadquery.Face, unit: tuple[float, float, float]) -> tuple[float, float, float]:
    """Unit normal of the profile plane, turned to the side ``unit`` points to."""
    n = face.normalAt()
    normal = (n.x, n.y, n.z)
    if sum(a * b for a, b in zip(normal, unit)) < 0.0:
        normal = (-normal[0], -normal[1], -normal[2])
    return normal


def _extrude_face(
    face: cadquery.Face,
    direction: tuple[float, float, float],
    depth: float,
) -> cadquery.Solid:
    if depth <= _MIN_PRISM_DEPTH:
        raise KernelError(
            "拉伸深度太小：幾何核心無法建立零長度稜柱"
        )
    vector = cadquery.Vector(
        (direction[0] * depth, direction[1] * depth, direction[2] * depth)
    )
    try:
        solid = cadquery.Solid.extrudeLinear(
            face.outerWire(), face.innerWires(), vector
        )
    except Exception as exc:
        raise KernelError(f"拉伸面時幾何核心失敗：{exc}") from exc
    if not solid.isValid():
        raise KernelError("拉伸面失敗：結果無效")
    return solid


def _merge_pieces(pieces: list[cadquery.Shape]) -> cadquery.Shape:
    """Validate fused pieces.

    A single piece is returned without ``clean`` so sub-tolerance prisms
    (micro depths) survive clean's gap-based simplification.
    """
    from shincad.kernel.booleans import _filter_degenerate_solids, _unwrap_single_solid

    if len(pieces) == 1:
        result = pieces[0]
    else:
        result = pieces[0].fuse(*pieces[1:])
        try:
            result = result.clean()
        except Exception as exc:
            raise KernelError(f"拉伸聯集結果清理失敗：{exc}") from exc
    if not result.isValid():
        raise KernelError("拉伸結果無效")
    if not result.Solids() or result.Volume() <= _TOL:
        raise KernelError("拉伸結果為空（沒有剩餘實體）")
    if len(pieces) > 1:
        _check_union_bounds(pieces, result)
    # every piece is a profile the user drew, however small next to the others
    filtered = _filter_degenerate_solids(result, keep_small_solids=True)
    if filtered is None:
        raise KernelError("拉伸結果為空（沒有剩餘實體）")
    return _unwrap_single_solid(filtered)


def _check_union_bounds(pieces: list[cadquery.Shape], result: cadquery.Shape) -> None:
    """A union is at least its largest piece and at most the sum of all pieces.

    The n-ary fuse of overlapping profiles has no single partner boolean to
    check against (see ``booleans``), so only these bounds are enforced.
    """
    from shincad.kernel.volume import measure_volume

    estimates = [measure_volume(piece) for piece in pieces]
    total = measure_volume(result)
    slack = 10.0 * (total.error + sum(e.error for e in estimates)) + 1e-9 * sum(
        abs(e.value) for e in estimates
    )
    largest = max(e.value for e in estimates)
    summed = sum(e.value for e in estimates)
    if not (largest - slack <= total.value <= summed + slack):
        raise KernelError(
            "拉伸聯集結果檢查失敗：幾何核心產生的實體體積不合理"
            f"（{total.value:.6g} mm³，應介於 {largest:.6g} 與 {summed:.6g} mm³ 之間）"
        )


def _target_range(
    target: cadquery.Shape,
    origin: cadquery.Vector,
    direction: tuple[float, float, float],
) -> tuple[float, float]:
    """Exact min/max projection of ``target`` along ``direction`` from ``origin``.

    The default ``BoundingBox`` inflates ranges by a small gap; for an exact
    through_all extent the shape is first moved into a frame whose z axis is
    ``direction`` and measured with an optimal bbox and zero gap. Any stored
    triangulation is ignored because its deflection inflates the box.
    """
    world_ax = gp_Ax3(gp_Pnt(origin.x, origin.y, origin.z), gp_Dir(*direction))
    local_ax = gp_Ax3(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    trsf = gp_Trsf()
    # SetTransformation(local, world) maps world points into the anchor
    # frame (z axis = direction, origin = sketch plane); the reversed
    # argument order yields the inverse and shifts the shape the wrong way.
    trsf.SetTransformation(local_ax, world_ax)
    moved = target.wrapped.Moved(TopLoc_Location(trsf))
    box = Bnd_Box()
    # useTriangulation=False, useShapeTolerance=False
    BRepBndLib.AddOptimal_s(moved, box, False, False)
    box.SetGap(0.0)
    x0, y0, z0, x1, y1, z1 = box.Get()
    if not (math.isfinite(z0) and math.isfinite(z1)):
        raise KernelError("目標實體範圍量測失敗：無法取得有限的投影範圍")
    return (min(z0, z1), max(z0, z1))


def _validate_input_shape(target: cadquery.Shape | None) -> cadquery.Shape | None:
    if target is None:
        return None
    if not isinstance(target, cadquery.Shape):
        raise KernelError(f"target 必須是實體或 None，目前為 {type(target).__name__}")
    return target


def _extrude_span(
    faces: list[cadquery.Face],
    unit: tuple[float, float, float],
    forward: float,
    backward: float,
) -> cadquery.Shape:
    """Extrude every face from ``-backward`` to ``+forward`` along ``unit``.

    One total prism per face (``forward + backward``) is built and shifted
    back, which keeps a two-sided micro extrusion as a single prism instead
    of two prisms below the kernel tolerance.
    """
    if backward <= 0.0:
        pieces = [_extrude_face(face, unit, forward) for face in faces]
        return _merge_pieces(pieces)
    negative = (-unit[0], -unit[1], -unit[2])
    pieces: list[cadquery.Shape] = []
    for face in faces:
        solid = _extrude_face(face, unit, forward + backward)
        offset = cadquery.Vector(
            (-unit[0] * backward, -unit[1] * backward, -unit[2] * backward)
        )
        pieces.append(solid.translate(offset))
    return _merge_pieces(pieces)


def extrude_faces(
    faces: object,
    direction: object,
    *,
    end: str,
    depth: float | None = None,
    depth2: float | None = None,
    reverse: bool = False,
    target: cadquery.Shape | None = None,
    through_clearance: float = 0.0,
    inclined: bool = False,
) -> cadquery.Shape:
    """Extrude closed planar faces into a shape along ``direction``.

    ``end`` picks the depth profile:

    - ``blind``: extrude ``depth`` along ``direction``.
    - ``symmetric``: extrude total ``depth``, split evenly both ways.
    - ``two_sided``: ``depth`` forward and ``depth2`` backward.
    - ``through_all``: span the whole ``target`` in one direction, extended
      by ``through_clearance`` past it; requires ``target`` and raises when
      the target lies only on the opposite side of the direction.
    - ``through_all_both``: span ``target`` in both directions.

    ``reverse`` flips the extrusion sense. Multiple faces may overlap; the
    result is always a single fused shape.

    The through-all ends normally need ``direction`` perpendicular to the
    profile plane; with ``inclined=True`` any direction that is not parallel
    to the plane is accepted and the length is measured along it.
    """
    if not isinstance(end, str) or end not in _ENDS:
        shown = end if isinstance(end, str) else _show(end)
        raise KernelError(f"未知的 end 條件「{shown}」，可用：{'、'.join(_ENDS)}")
    if not isinstance(reverse, bool):
        raise KernelError(f"reverse 必須是 bool，目前為 {_show(reverse)}")
    target_checked = _validate_input_shape(target)
    checked_faces = _check_faces(faces)
    unit = _check_direction(direction)
    if reverse:
        unit = (-unit[0], -unit[1], -unit[2])

    if end == "blind":
        if depth is None:
            raise KernelError("end 為 blind 時必須提供 depth")
        return _extrude_span(checked_faces, unit, _check_depth("depth", depth), 0.0)
    if end == "symmetric":
        if depth is None:
            raise KernelError("end 為 symmetric 時必須提供 depth")
        half = _check_depth("depth", depth) / 2.0
        return _extrude_span(checked_faces, unit, half, half)
    if end == "two_sided":
        if depth is None or depth2 is None:
            raise KernelError("end 為 two_sided 時必須提供 depth 與 depth2")
        depth_f = _check_depth("depth", depth)
        depth2_f = _check_depth("depth2", depth2)
        return _extrude_span(checked_faces, unit, depth_f, depth2_f)

    # through_all / through_all_both need a target to size the extrusion.
    if target_checked is None:
        raise KernelError(f"end 為 {end} 時必須提供目標實體 target")
    if not target_checked.Solids():
        raise KernelError("end 為 through_all 時的目標必須是實體")
    clearance = _check_through_clearance(through_clearance)
    # An inclined direction reaches a point at height h above the profile plane after h / slope along it.
    normal = _profile_normal(checked_faces[0], unit) if inclined else unit
    slope = sum(a * b for a, b in zip(normal, unit))
    if slope < 1e-6:
        raise KernelError(f"end 為 {end} 時，拉伸方向與輪廓所在的平面平行，拉伸不會碰到目標")
    _check_faces_coplanar(checked_faces, normal)
    anchor = checked_faces[0].Center()
    lo, hi = _target_range(target_checked, anchor, normal)
    lo, hi = lo / slope, hi / slope

    if end == "through_all":
        if hi <= _M1_TOL:
            raise KernelError(
                "through_all 的目標在拉伸反方向那側：請改用 reverse 或另一個方向"
            )
        return _extrude_span(checked_faces, unit, hi + clearance, 0.0)

    if hi <= _M1_TOL and lo >= -_M1_TOL:
        raise KernelError(
            "through_all_both 的目標沒有跨越拉伸平面：請改用 through_all 或調整方向"
        )
    forward = hi + clearance if hi > _M1_TOL else 0.0
    backward = -lo + clearance if lo < -_M1_TOL else 0.0
    return _extrude_span(checked_faces, unit, forward, backward)


def intersection_volume(a: cadquery.Shape, b: cadquery.Shape) -> float:
    """Shared material volume of ``a`` and ``b``; 0.0 when disjoint or touching.

    Raises KernelError when the kernel cannot determine it, so that a failed
    check is never mistaken for "nothing in common". The volume comes from
    :func:`shincad.kernel.volume.measure_volume` (``Shape.Volume()`` is off by
    up to 1e-3 of the solid on B-spline trimmed faces), and the common is
    cached so that a following ``booleans.cut(a, b)`` reuses it for its check.
    """
    from shincad.kernel.booleans import common_volume

    try:
        total = common_volume(a, b).value
    except Exception as exc:
        raise KernelError(f"交集體積計算失敗：{exc}") from exc
    if not math.isfinite(total):
        raise KernelError(f"交集體積計算失敗：體積不是有限數值（{total!r}）")
    return total if total > _TOL else 0.0
