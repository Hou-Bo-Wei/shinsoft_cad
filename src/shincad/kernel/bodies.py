"""Bodies of a multibody part (SolidWorks 「實體」): list, reference, combine, split, move, delete.

A part's shape is one solid or a compound of several solids; every solid is a *body*. Bodies are referenced
persistently by ``{"kind": "body", "center": [x, y, z], "volume": v}`` (the solid whose centre of mass is nearest to
``center`` wins, the volume breaks ties), never by index, because indices change when a body is split or combined.

Pure geometry on ``cadquery`` shapes. Failures raise :class:`KernelError` with a zh-TW message.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cadquery
from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
from OCP.TopTools import TopTools_ListOfShape

from shincad.kernel.booleans import common, cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.volume import measure_volume

__all__ = [
    "BodyInfo",
    "body_index_of_face",
    "body_reference",
    "combine_bodies",
    "copy_move_bodies",
    "delete_bodies",
    "face_body_indices",
    "list_bodies",
    "make_body_shape",
    "replace_body",
    "resolve_bodies",
    "resolve_body_reference",
    "scoped_cut",
    "solids_of",
    "split_bodies",
]

Vec3 = tuple[float, float, float]

_MIN_VOLUME = 1e-6  # mm^3: smaller leftovers of a boolean are slivers, not bodies


@dataclass(frozen=True)
class BodyInfo:
    """One solid of the part."""

    index: int
    volume: float
    center: Vec3
    bbox_min: Vec3
    bbox_max: Vec3
    kind: str = "solid"  # surface bodies (曲面) are listed by ``kernel.surfaces`` with kind "surface"

    @property
    def size(self) -> float:
        return math.dist(self.bbox_min, self.bbox_max)


def solids_of(shape: cadquery.Shape | None) -> list[cadquery.Solid]:
    """The solids of ``shape`` in a stable order (empty for ``None``)."""
    return [] if shape is None else list(shape.Solids())


def make_body_shape(solids: Sequence[cadquery.Shape]) -> cadquery.Shape:
    """One solid, or a compound of several; :class:`KernelError` when there is none."""
    kept = [s for s in solids if s is not None]
    if not kept:
        raise KernelError("結果沒有任何本體")
    return kept[0] if len(kept) == 1 else cadquery.Compound.makeCompound(kept)


def list_bodies(shape: cadquery.Shape | None) -> list[BodyInfo]:
    infos: list[BodyInfo] = []
    for index, solid in enumerate(solids_of(shape)):
        box = solid.BoundingBox()
        center = solid.Center()
        infos.append(
            BodyInfo(
                index,
                float(solid.Volume()),
                (center.x, center.y, center.z),
                (box.xmin, box.ymin, box.zmin),
                (box.xmax, box.ymax, box.zmax),
            )
        )
    return infos


# ---------------------------------------------------------------------------
# references
# ---------------------------------------------------------------------------


def body_reference(shape: cadquery.Shape, index: int) -> dict:
    """A reference that resolves back to body ``index`` of ``shape``."""
    bodies = list_bodies(shape)
    if not 0 <= index < len(bodies):
        raise StaleReferenceError(f"本體編號 {index} 超出範圍 [0, {len(bodies) - 1}]")
    info = bodies[index]
    return {"kind": "body", "center": [float(c) for c in info.center], "volume": float(info.volume)}


def resolve_body_reference(shape: cadquery.Shape | None, ref: object) -> int:
    """Index of the body ``ref`` stands for; :class:`StaleReferenceError` when the part has no body."""
    bodies = list_bodies(shape)
    if not bodies:
        raise StaleReferenceError("沒有可供參照的本體（本體參照需要先有實體特徵）")
    if not isinstance(ref, dict) or ref.get("kind") != "body":
        raise StaleReferenceError(f"本體參照格式不正確：{ref!r}")
    center = ref.get("center")
    if not (isinstance(center, (list, tuple)) and len(center) == 3):
        raise StaleReferenceError("本體參照缺少 center（[x, y, z]）")
    try:
        target = tuple(float(c) for c in center)
        volume = float(ref.get("volume", 0.0))
    except (TypeError, ValueError):
        raise StaleReferenceError("本體參照的 center／volume 必須是數值") from None
    best = min(
        bodies,
        key=lambda b: math.dist(b.center, target) + 0.1 * abs(b.volume - volume) ** (1.0 / 3.0),
    )
    return best.index


def resolve_bodies(shape: cadquery.Shape | None, refs: Sequence[object]) -> list[int]:
    """Indices of the referenced bodies, without duplicates, in the order given."""
    found: list[int] = []
    for ref in refs:
        index = resolve_body_reference(shape, ref)
        if index not in found:
            found.append(index)
    return found


def face_body_indices(shape: cadquery.Shape | None) -> list[int]:
    """For every face of ``shape`` (``shape.Faces()`` order) the index of the first body that contains it.

    A face two bodies share (the cut face of a split) is listed under the first of them.
    """
    if shape is None:
        return []
    faces = shape.Faces()
    by_hash: dict[int, list[int]] = {}
    for position, face in enumerate(faces):
        by_hash.setdefault(hash(face.wrapped), []).append(position)
    owner = [-1] * len(faces)
    for body, solid in enumerate(solids_of(shape)):
        for face in solid.Faces():
            for position in by_hash.get(hash(face.wrapped), ()):
                if owner[position] < 0 and faces[position].wrapped.IsSame(face.wrapped):
                    owner[position] = body
    return owner


def body_index_of_face(shape: cadquery.Shape, face_index: int) -> int:
    """Index of the body that owns face ``face_index`` (index in ``shape.Faces()``)."""
    owners = face_body_indices(shape)
    if not 0 <= face_index < len(owners):
        raise StaleReferenceError(f"面編號 {face_index} 超出範圍")
    if owners[face_index] < 0:
        raise StaleReferenceError("這個面不屬於任何本體")
    return owners[face_index]


# ---------------------------------------------------------------------------
# building the new shape
# ---------------------------------------------------------------------------


def replace_body(shape: cadquery.Shape, index: int, pieces: Sequence[cadquery.Shape]) -> cadquery.Shape:
    """``shape`` with body ``index`` replaced by ``pieces`` (their solids, in place)."""
    solids = solids_of(shape)
    out: list[cadquery.Shape] = []
    for i, solid in enumerate(solids):
        if i == index:
            for piece in pieces:
                out.extend(s for s in piece.Solids() if s.Volume() > _MIN_VOLUME)
        else:
            out.append(solid)
    return make_body_shape(out)


def _check_indices(shape: cadquery.Shape, indices: Sequence[int]) -> list[cadquery.Solid]:
    solids = solids_of(shape)
    for i in indices:
        if not 0 <= i < len(solids):
            raise KernelError(f"本體編號 {i} 超出範圍 [0, {len(solids) - 1}]")
    return solids


def combine_bodies(
    shape: cadquery.Shape,
    mode: str,
    indices: Sequence[int],
    *,
    main: int | None = None,
    keep_tools: bool = False,
) -> cadquery.Shape:
    """組合: ``add`` fuses ``indices`` into one body, ``common`` keeps their intersection,
    ``subtract`` removes the bodies in ``indices`` from the ``main`` body.

    The result takes the place of the first body involved; the other bodies of the part stay.
    """
    solids = _check_indices(shape, [*indices, *([main] if main is not None else [])])
    if mode == "add":
        if len(indices) < 2:
            raise KernelError("組合（加入）至少要選兩個本體")
        merged: cadquery.Shape = solids[indices[0]]
        for i in indices[1:]:
            merged = fuse(merged, solids[i], keep_small_solids=True)
        if len(merged.Solids()) != 1:
            raise KernelError("所選的本體沒有互相接觸或重疊，無法合併成一個本體")
        involved, result = list(indices), [merged]
    elif mode == "common":
        if len(indices) < 2:
            raise KernelError("組合（共同）至少要選兩個本體")
        shared: cadquery.Shape = solids[indices[0]]
        for i in indices[1:]:
            try:
                shared = common(shared, solids[i])
            except KernelError:
                raise KernelError("所選的本體沒有共同的部分") from None
        involved, result = list(indices), [shared]
    elif mode == "subtract":
        if main is None:
            raise KernelError("組合（切除）需要指定主要本體")
        tools = [i for i in indices if i != main]
        if not tools:
            raise KernelError("組合（切除）需要至少一個要扣除的本體")
        left: cadquery.Shape = solids[main]
        for i in tools:
            try:
                left = cut(left, solids[i], keep_small_solids=True)
            except KernelError as exc:
                raise KernelError(f"扣除本體後沒有剩餘材料或運算失敗：{exc}") from None
        return _rebuild(solids, replace={main: [left]}, drop=set() if keep_tools else set(tools))
    else:
        raise KernelError(f"未知的組合方式 {mode!r}")
    first = involved[0]
    return _rebuild(solids, replace={first: result}, drop=set(involved[1:]))


def _rebuild(
    solids: Sequence[cadquery.Solid], *, replace: dict[int, Sequence[cadquery.Shape]], drop: set[int]
) -> cadquery.Shape:
    out: list[cadquery.Shape] = []
    for i, solid in enumerate(solids):
        if i in drop:
            continue
        if i in replace:
            for piece in replace[i]:
                out.extend(s for s in piece.Solids() if s.Volume() > _MIN_VOLUME)
        else:
            out.append(solid)
    return make_body_shape(out)


def split_bodies(shape: cadquery.Shape, indices: Sequence[int], tool: cadquery.Shape) -> cadquery.Shape:
    """分割: cut the bodies ``indices`` into pieces with ``tool`` (a big planar face, or a closed solid).

    Pieces replace the body they came from. A body the tool does not cross stays as it is; when the tool crosses
    none of the bodies the operation fails.
    """
    solids = _check_indices(shape, indices)
    out: list[cadquery.Shape] = []
    crossed = 0
    for i, solid in enumerate(solids):
        if i not in indices:
            out.append(solid)
            continue
        pieces = _split_one(solid, tool)
        if len(pieces) > 1:
            crossed += 1
        out.extend(pieces)
    if crossed == 0:
        raise KernelError("分割工具沒有把任何所選本體分成兩塊（它可能沒有穿過本體）")
    return make_body_shape(out)


def _split_one(solid: cadquery.Solid, tool: cadquery.Shape) -> list[cadquery.Shape]:
    splitter = BRepAlgoAPI_Splitter()
    arguments, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    arguments.Append(solid.wrapped)
    tools.Append(tool.wrapped)
    splitter.SetArguments(arguments)
    splitter.SetTools(tools)
    try:
        splitter.Build()
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"分割在幾何核心執行失敗：{exc}") from None
    if not splitter.IsDone():
        raise KernelError("分割在幾何核心執行失敗")
    pieces = [s for s in cadquery.Shape.cast(splitter.Shape()).Solids() if s.Volume() > _MIN_VOLUME]
    if not pieces:
        raise KernelError("分割沒有產生任何本體")
    if not all(p.isValid() for p in pieces):
        raise KernelError("分割的結果無效")
    return list(pieces)


def copy_move_bodies(
    shape: cadquery.Shape,
    indices: Sequence[int],
    *,
    translate: Vec3 = (0.0, 0.0, 0.0),
    rotate: tuple[Vec3, Vec3, float] | None = None,
    copy: bool = False,
    count: int = 1,
) -> cadquery.Shape:
    """移動／複製本體: ``translate`` plus an optional ``rotate`` = (point, axis direction, degrees).

    Without ``copy`` the bodies are moved. With it they stay and ``count`` copies are added, copy *k* moved by
    k times the translation and k times the rotation.
    """
    solids = _check_indices(shape, indices)
    if count < 1:
        raise KernelError("複製份數至少是 1")
    moving = [i for i in indices]
    if not moving:
        raise KernelError("請至少選一個本體")
    if all(abs(c) < 1e-12 for c in translate) and (rotate is None or abs(rotate[2]) < 1e-12):
        raise KernelError("移動距離與旋轉角度都是 0，本體不會改變")

    def moved(solid: cadquery.Shape, k: int) -> cadquery.Shape:
        piece = solid
        if rotate is not None and abs(rotate[2]) > 1e-12:
            point, direction, angle = rotate
            start = cadquery.Vector(*point)
            piece = piece.rotate(start, start + cadquery.Vector(*direction), angle * k)
        if any(abs(c) > 1e-12 for c in translate):
            piece = piece.translate(cadquery.Vector(*(c * k for c in translate)))
        return piece

    out: list[cadquery.Shape] = []
    extra: list[cadquery.Shape] = []
    for i, solid in enumerate(solids):
        if i not in moving:
            out.append(solid)
        elif copy:
            out.append(solid)
            extra.extend(moved(solid, k) for k in range(1, count + 1))
        else:
            out.append(moved(solid, 1))
    result = make_body_shape([*out, *extra])
    if not result.isValid():
        raise KernelError("移動後的本體無效")
    return result


def delete_bodies(shape: cadquery.Shape, indices: Sequence[int], *, keep: bool = False) -> cadquery.Shape:
    """刪除本體（預設）或 ``keep``＝只保留所選本體、刪掉其他的。"""
    solids = _check_indices(shape, indices)
    if not indices:
        raise KernelError("請至少選一個本體")
    chosen = set(indices)
    remaining = [s for i, s in enumerate(solids) if (i in chosen) == keep]
    if not remaining:
        raise KernelError("不能刪除所有本體；零件至少要留下一個")
    if len(remaining) == len(solids):
        raise KernelError("沒有本體被刪除")
    return make_body_shape(remaining)


def scoped_cut(shape: cadquery.Shape, tool: cadquery.Shape, indices: Sequence[int]) -> cadquery.Shape:
    """Cut ``tool`` out of the bodies ``indices`` only; the other bodies stay untouched (特徵範圍：所選本體)."""
    solids = _check_indices(shape, indices)
    chosen = set(indices)
    out: list[cadquery.Shape] = []
    removed_any = False
    for i, solid in enumerate(solids):
        if i not in chosen:
            out.append(solid)
            continue
        before = measure_volume(solid).value
        try:
            left = cut(solid, tool, keep_small_solids=True)
        except KernelError:
            removed_any = True  # the tool consumed the whole body
            continue
        if abs(measure_volume(left).value - before) > 1e-6 * max(before, 1.0):
            removed_any = True
        out.extend(left.Solids())
    if not out:
        raise KernelError("切除後沒有剩餘本體")
    if not removed_any:
        raise KernelError("切除沒有移除所選本體的任何材料（刀具沒有碰到它們）")
    return make_body_shape(out)
