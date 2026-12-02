"""Patterns and mirrors by copying what a feature changed.

A feature's effect on the solid is captured as a :class:`Delta`: the material it
added (``after - before``) and the material it removed (``before - after``).
Copies of those bodies are then fused into, or cut out of, the current solid.
That one rule covers every kind of feature (boss, cut, hole wizard, revolve,
sweep ...) without the pattern needing to know how the feature was made.

Pure geometry on ``cadquery`` shapes; no document logic. Failures raise
``KernelError`` with a zh-TW message.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import cadquery

from shincad.kernel.booleans import cut, fuse
from shincad.kernel.errors import KernelError

__all__ = [
    "Delta",
    "Placement",
    "apply_copies",
    "circular_placements",
    "copy_bodies",
    "curve_placements",
    "point_placements",
    "face_owner",
    "feature_delta",
    "linear_placements",
    "mirrored",
    "rotated",
    "translated",
]

Vec3 = tuple[float, float, float]

_MIN_VOLUME = 1e-6  # mm^3, below this a boolean leftover is a sliver, not material
MAX_INSTANCES = 500


@dataclass(frozen=True)
class Delta:
    """What one feature did to the solid: material it added and material it removed."""

    added: cadquery.Shape | None
    removed: cadquery.Shape | None

    @property
    def empty(self) -> bool:
        return self.added is None and self.removed is None


@dataclass(frozen=True)
class Placement:
    """One copy of a pattern: its zh-TW label and the function that moves a shape into place."""

    label: str
    move: Callable[[cadquery.Shape], cadquery.Shape]


# ---------------------------------------------------------------------------
# what a feature changed
# ---------------------------------------------------------------------------


def _material(shape: cadquery.Shape) -> cadquery.Shape | None:
    solids = [s for s in shape.Solids() if s.Volume() > _MIN_VOLUME]
    if not solids:
        return None
    return solids[0] if len(solids) == 1 else cadquery.Compound.makeCompound(solids)


def feature_delta(before: cadquery.Shape | None, after: cadquery.Shape) -> Delta:
    """The material ``after`` has more (``added``) and less (``removed``) than ``before``."""
    if before is None or not before.Solids():
        return Delta(_material(after), None)
    try:
        added = _material(after.cut(before))
        removed = _material(before.cut(after))
    except Exception as exc:  # noqa: BLE001
        raise KernelError(f"無法找出特徵改變的部分：{exc}") from None
    for body in (added, removed):
        if body is not None and not body.isValid():
            raise KernelError("特徵改變的部分無效（幾何核心的布林運算結果不可用）")
    return Delta(added, removed)


# ---------------------------------------------------------------------------
# moving shapes
# ---------------------------------------------------------------------------


def translated(shape: cadquery.Shape, offset: Vec3) -> cadquery.Shape:
    return shape.translate(cadquery.Vector(*offset))


def rotated(shape: cadquery.Shape, point: Vec3, direction: Vec3, angle: float) -> cadquery.Shape:
    """Copy of ``shape`` turned ``angle`` degrees about the line through ``point`` along ``direction``."""
    start = cadquery.Vector(*point)
    return shape.rotate(start, start + cadquery.Vector(*direction), angle)


def mirrored(shape: cadquery.Shape, point: Vec3, normal: Vec3) -> cadquery.Shape:
    """Mirror image of ``shape`` about the plane through ``point`` with the given ``normal``."""
    result = shape.mirror(tuple(normal), cadquery.Vector(*point))
    if not result.isValid():
        raise KernelError("鏡射的結果無效")
    return result


# ---------------------------------------------------------------------------
# placements
# ---------------------------------------------------------------------------


def _unit(v: Vec3, what: str) -> Vec3:
    n = math.sqrt(sum(c * c for c in v))
    if n < 1e-12:
        raise KernelError(f"{what}不可為零向量")
    return (v[0] / n, v[1] / n, v[2] / n)


def _check_skip(skip: Sequence[Sequence[int]], counts: tuple[int, int]) -> set[tuple[int, int]]:
    skipped: set[tuple[int, int]] = set()
    for item in skip:
        i, j = (item[0], item[1] if len(item) > 1 else 0)
        if (i, j) == (0, 0):
            raise KernelError("原件不能跳過（序號 0,0 是原件本身）")
        if not (0 <= i < counts[0] and 0 <= j < counts[1]):
            raise KernelError(f"要跳過的副本序號 {i},{j} 超出範圍（方向 1：0～{counts[0] - 1}，方向 2：0～{counts[1] - 1}）")
        skipped.add((i, j))
    return skipped


def linear_placements(
    direction1: Vec3,
    spacing1: float,
    count1: int,
    direction2: Vec3 | None = None,
    spacing2: float = 0.0,
    count2: int = 1,
    skip: Sequence[Sequence[int]] = (),
) -> list[Placement]:
    """Copies on a grid (the original, instance 0,0, is not included); ``skip`` lists ``(i, j)`` to leave out."""
    u1 = _unit(direction1, "方向 1")
    u2 = None
    if direction2 is not None:
        u2 = _unit(direction2, "方向 2")
        cross = (
            u1[1] * u2[2] - u1[2] * u2[1],
            u1[2] * u2[0] - u1[0] * u2[2],
            u1[0] * u2[1] - u1[1] * u2[0],
        )
        if sum(c * c for c in cross) < 1e-12:
            raise KernelError("方向 1 與方向 2 平行，請選不同的方向")
    else:
        count2 = 1
    if count1 * count2 > MAX_INSTANCES:
        raise KernelError(f"副本總數 {count1 * count2} 超過上限 {MAX_INSTANCES}")
    skipped = _check_skip(skip, (count1, count2))
    placements: list[Placement] = []
    for i in range(count1):
        for j in range(count2):
            if (i, j) == (0, 0) or (i, j) in skipped:
                continue
            offset = tuple(u1[k] * spacing1 * i + (u2[k] * spacing2 * j if u2 else 0.0) for k in range(3))
            label = f"副本（方向 1 第 {i} 個，方向 2 第 {j} 個）" if u2 else f"第 {i} 個副本"
            placements.append(Placement(label, lambda s, o=offset: translated(s, o)))  # type: ignore[arg-type]
    return placements


def circular_placements(
    point: Vec3,
    axis: Vec3,
    count: int,
    angle: float = 360.0,
    equal_spacing: bool = True,
    reverse: bool = False,
    skip: Sequence[int] = (),
) -> list[Placement]:
    """Copies around an axis. ``equal_spacing``: ``angle`` is the total, spread evenly (a full turn
    gives ``angle / count`` apart, a partial one ``angle / (count - 1)``); otherwise ``angle`` is the step."""
    unit = _unit(axis, "旋轉軸")
    if count > MAX_INSTANCES:
        raise KernelError(f"副本總數 {count} 超過上限 {MAX_INSTANCES}")
    if equal_spacing:
        step = angle / count if angle >= 360.0 - 1e-9 else angle / (count - 1)
    else:
        step = angle
    if reverse:
        step = -step
    skipped = set()
    for i in skip:
        if isinstance(i, (list, tuple)):
            i = i[0]
        if i == 0:
            raise KernelError("原件不能跳過（序號 0 是原件本身）")
        if not 0 < i < count:
            raise KernelError(f"要跳過的副本序號 {i} 超出範圍（1～{count - 1}）")
        skipped.add(i)
    placements = []
    for i in range(1, count):
        if i in skipped:
            continue
        placements.append(
            Placement(f"第 {i} 個副本", lambda s, a=step * i: rotated(s, point, unit, a))  # type: ignore[arg-type]
        )
    return placements


def _turn_between(a: Vec3, b: Vec3) -> tuple[Vec3, float] | None:
    """(axis, degrees) of the smallest rotation taking unit ``a`` onto unit ``b``; None when they agree."""
    axis = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    sine = math.sqrt(sum(c * c for c in axis))
    cosine = sum(x * y for x, y in zip(a, b))
    if sine < 1e-9:
        if cosine > 0.0:
            return None
        helper = (1.0, 0.0, 0.0) if abs(a[0]) < 0.9 else (0.0, 1.0, 0.0)
        axis = (a[1] * helper[2] - a[2] * helper[1], a[2] * helper[0] - a[0] * helper[2], a[0] * helper[1] - a[1] * helper[0])
        return _unit(axis, "旋轉軸"), 180.0
    return (axis[0] / sine, axis[1] / sine, axis[2] / sine), math.degrees(math.atan2(sine, cosine))


def curve_placements(
    curve: cadquery.Wire,
    count: int,
    *,
    equal_spacing: bool = True,
    spacing: float = 0.0,
    follow_curve: bool = False,
    reverse: bool = False,
    skip: Sequence[int] = (),
) -> list[Placement]:
    """Copies along a curve; the original counts as sitting at the curve's start.

    ``equal_spacing``: ``count`` instances spread over the whole length (both ends of an open curve
    included, a closed curve evenly all round); otherwise ``spacing`` mm of curve length apart.
    ``follow_curve`` turns each copy with the curve's tangent, otherwise copies keep the original's
    orientation (aligned to the source). ``reverse`` runs the curve the other way.
    """
    from shincad.kernel.sweep import _Curve  # the sampler of wires used by the sweeps

    if count < 2:
        raise KernelError("實例總數至少要 2 個（原件加至少一個副本）")
    if count > MAX_INSTANCES:
        raise KernelError(f"副本總數 {count} 超過上限 {MAX_INSTANCES}")
    wire = cadquery.Wire(curve.wrapped.Reversed()) if reverse else curve
    sampler = _Curve(wire)
    length = sampler.length
    if length < 1e-9:
        raise KernelError("曲線長度為零，無法沿它複製排列")
    closed = wire.IsClosed()
    if equal_spacing:
        fractions = [i / count if closed else i / (count - 1) for i in range(count)]
    else:
        if not spacing > 0.0:
            raise KernelError("間距必須是正數")
        fractions = [i * spacing / length for i in range(count)]
        limit = 1.0 - 1e-9 if closed else 1.0 + 1e-9
        if fractions[-1] > limit:
            fit = int(math.floor(length / spacing + 1e-9)) + (0 if closed else 1)
            raise KernelError(f"曲線長 {length:.4g} mm，間距 {spacing:g} mm 最多只放得下 {fit} 個實例（含原件），請減少實例數或間距")
    skipped = set()
    for i in skip:
        if isinstance(i, (list, tuple)):
            i = i[0]
        if i == 0:
            raise KernelError("原件不能跳過（序號 0 是原件本身）")
        if not 0 < i < count:
            raise KernelError(f"要跳過的副本序號 {i} 超出範圍（1～{count - 1}）")
        skipped.add(i)
    start, start_tangent = sampler.at(0.0)
    placements: list[Placement] = []
    for i in range(1, count):
        if i in skipped:
            continue
        position, tangent = sampler.at(min(fractions[i], 1.0))
        turn = _turn_between(start_tangent, tangent) if follow_curve else None

        def move(shape: cadquery.Shape, p=position, t=turn) -> cadquery.Shape:  # type: ignore[no-untyped-def]
            moved = shape.translate(cadquery.Vector(-start[0], -start[1], -start[2]))
            if t is not None:
                moved = rotated(moved, (0.0, 0.0, 0.0), t[0], t[1])
            return moved.translate(cadquery.Vector(*p))

        placements.append(Placement(f"第 {i} 個副本", move))
    return placements


def point_placements(points: Sequence[Vec3], reference: Vec3, tolerance: float = 1e-6) -> list[Placement]:
    """One copy per point: the shape moves so that ``reference`` lands on the point.

    A point on top of ``reference`` is where the original already is and is left out.
    """
    placements: list[Placement] = []
    for index, point in enumerate(points, start=1):
        offset = (point[0] - reference[0], point[1] - reference[1], point[2] - reference[2])
        if math.sqrt(sum(c * c for c in offset)) <= tolerance:
            continue
        placements.append(Placement(f"第 {index} 個點的副本", lambda s, o=offset: translated(s, o)))  # type: ignore[arg-type]
    if len(placements) > MAX_INSTANCES:
        raise KernelError(f"副本總數 {len(placements)} 超過上限 {MAX_INSTANCES}")
    return placements


# ---------------------------------------------------------------------------
# applying copies
# ---------------------------------------------------------------------------


def _solid_count(shape: cadquery.Shape) -> int:
    return len(shape.Solids())


def _combine_all(
    base: cadquery.Shape,
    copies: list[tuple[str, cadquery.Shape]],
    operation: Callable[..., cadquery.Shape],
    *,
    require_connected: bool,
    verb: str,
) -> cadquery.Shape:
    """Fuse or cut every copy: cuts go in as one boolean when that works, else one by one to name the failing copy.

    Fuses are always one by one: copies that touch each other would stay separate solids
    inside a single compound operand.
    """
    if not copies:
        return base
    solids = _solid_count(base)
    if len(copies) > 1 and operation is cut:
        try:
            merged = operation(base, cadquery.Compound.makeCompound([c for _, c in copies]), keep_small_solids=True)
        except KernelError:
            merged = None
        if merged is not None:
            return merged
    result = base
    for label, body in copies:
        try:
            result = operation(result, body, keep_small_solids=True)
        except KernelError as exc:
            raise KernelError(f"{label}{verb}失敗：{exc}") from None
        if require_connected and _solid_count(result) > solids:
            raise KernelError(f"{label}與實體不相連（超出實體範圍或離得太遠），無法合併")
    return result


def apply_copies(
    base: cadquery.Shape, deltas: Sequence[Delta], placements: Sequence[Placement]
) -> cadquery.Shape:
    """Repeat what each feature in ``deltas`` did at every placement.

    Features are replayed in the order given (a hole in a boss needs the boss
    copy first); all copies of one feature go in as a single boolean when possible.
    """
    if not placements:
        raise KernelError("沒有任何副本（副本數量太少，或全部都被跳過）")
    result = base
    for delta in deltas:
        if delta.added is not None:
            copies = [(p.label, p.move(delta.added)) for p in placements]
            result = _combine_all(result, copies, fuse, require_connected=True, verb="合併")
        if delta.removed is not None:
            copies = [(p.label, p.move(delta.removed)) for p in placements]
            result = _combine_all(result, copies, cut, require_connected=False, verb="切除")
    return result


def copy_bodies(
    base: cadquery.Shape, placements: Sequence[Placement], merge: bool = True
) -> cadquery.Shape:
    """Copies of the whole solid(s); fused with the original when ``merge`` (touching bodies become one)."""
    if not placements:
        raise KernelError("沒有任何副本（副本數量太少，或全部都被跳過）")
    copies = [(p.label, p.move(base)) for p in placements]
    if merge:
        return _combine_all(base, copies, fuse, require_connected=False, verb="合併")
    solids = list(base.Solids())
    for _, body in copies:
        solids.extend(body.Solids())
    return cadquery.Compound.makeCompound(solids)


# ---------------------------------------------------------------------------
# which feature made a face
# ---------------------------------------------------------------------------

_SAMPLE_COUNT = 5
_SAMPLE_TOLERANCE = 1e-4


def _face_samples(face: cadquery.Face) -> list[Vec3]:
    """Points spread over the face (centres of its triangles; they never sit on its outline)."""
    vertices, triangles = face.tessellate(0.05, 0.3)
    if not triangles:
        return []
    centres = [
        tuple(sum(c) / 3.0 for c in zip(*((vertices[i].x, vertices[i].y, vertices[i].z) for i in tri)))
        for tri in triangles
    ]
    step = max(1, len(centres) // _SAMPLE_COUNT)
    return [centres[i] for i in range(0, len(centres), step)][:_SAMPLE_COUNT]  # type: ignore[misc]


def face_owner(face: cadquery.Face, deltas: Sequence[Delta]) -> int | None:
    """Index of the last delta whose material (added or removed) the face lies on, or None.

    A face made by a feature is part of the boundary of what the feature added or
    removed; a later feature that only touches it does not own it.
    """
    samples = _face_samples(face)
    if not samples:
        return None
    needed = (len(samples) + 1) // 2
    for index in range(len(deltas) - 1, -1, -1):
        bodies = [b for b in (deltas[index].added, deltas[index].removed) if b is not None]
        for body in bodies:
            hits = 0
            for point in samples:
                try:
                    if body.isInside(cadquery.Vector(*point), _SAMPLE_TOLERANCE):
                        hits += 1
                except Exception:  # noqa: BLE001
                    continue
            if hits >= needed:
                return index
    return None
