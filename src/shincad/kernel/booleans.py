"""Boolean operations (fuse / cut / common) for kernel shapes.

The raw OCC result is cleaned and re-merged before validation: ``clean``
removes internal splitter faces so an overlapping fuse yields one merged
solid, degenerate sliver solids (far below modeling tolerance) are dropped,
and only then is the remaining result validated. Callers whose operands are
bodies the user modelled pass ``keep_small_solids=True`` so that a real solid
is never dropped just because a neighbour is many orders of magnitude larger.
"""

from __future__ import annotations

import math

import cadquery

from shincad.kernel.errors import KernelError

# Degenerate solid threshold: absolute floor in mm^3 and relative floor against
# the largest solid in the result (the larger of the two is used unless the
# caller keeps small solids, which leaves only the absolute floor).
_ABS_MIN_VOLUME = 1e-9
_REL_MIN_VOLUME = 1e-9

_OP_LABELS = {
    "fuse": "聯集",
    "cut": "切除",
    "common": "交集",
}


def _has_volume(shape: cadquery.Shape) -> bool:
    """True only for a finite volume strictly greater than the absolute floor.

    A negative or vanishing volume means the shape cannot be used as a body.
    """
    volume = float(shape.Volume())
    return math.isfinite(volume) and volume > _ABS_MIN_VOLUME


def _volume_threshold(solids: list, keep_small_solids: bool = False) -> float:
    """Drop threshold: max(absolute floor 1e-9, 1e-9 x largest solid volume).

    With ``keep_small_solids`` only the absolute floor applies.
    """
    if keep_small_solids:
        return _ABS_MIN_VOLUME
    largest = max((abs(float(s.Volume())) for s in solids), default=0.0)
    return max(_ABS_MIN_VOLUME, _REL_MIN_VOLUME * largest)


def _filter_degenerate_solids(
    shape: cadquery.Shape, keep_small_solids: bool = False
) -> cadquery.Shape | None:
    """Return the shape without negligible solids; None when all are dropped."""
    if not isinstance(shape, cadquery.Compound):
        return shape
    solids = shape.Solids()
    if len(solids) <= 1:
        return shape
    threshold = _volume_threshold(solids, keep_small_solids)
    kept = [s for s in solids if abs(float(s.Volume())) >= threshold]
    if len(kept) == len(solids):
        return shape
    if not kept:
        return None
    if len(kept) == 1:
        return kept[0]
    replaced = cadquery.Compound.makeCompound(kept)
    if not replaced.isValid():
        raise KernelError("碎片濾除後的結果無效")
    return replaced


def _unwrap_single_solid(shape: cadquery.Shape) -> cadquery.Shape:
    if isinstance(shape, cadquery.Compound):
        solids = shape.Solids()
        if len(solids) == 1:
            return solids[0]
    return shape


def _validate_result(
    op_name: str, result: cadquery.Shape, keep_small_solids: bool = False
) -> cadquery.Shape:
    label = _OP_LABELS.get(op_name, op_name)
    try:
        result = result.clean()
    except Exception as exc:
        raise KernelError(f"{label}運算（{op_name}）結果清理失敗：{exc}") from exc
    if not result.isValid():
        raise KernelError(f"{label}運算（{op_name}）失敗：結果無效")
    solids = result.Solids()
    if not solids or not _has_volume(result):
        raise KernelError(f"{label}運算（{op_name}）結果為空（沒有剩餘實體）")
    filtered = _filter_degenerate_solids(result, keep_small_solids)
    if filtered is None:
        raise KernelError(f"{label}運算（{op_name}）結果為空（沒有剩餘實體）")
    result = filtered
    return _unwrap_single_solid(result)


def fuse(
    a: cadquery.Shape, b: cadquery.Shape, *, keep_small_solids: bool = False
) -> cadquery.Shape:
    """Fuse ``b`` into ``a``; raises KernelError on invalid/empty result."""
    result = _call_occ("fuse", "聯集", a.fuse, b)
    return _validate_result("fuse", result, keep_small_solids)


def cut(
    a: cadquery.Shape, b: cadquery.Shape, *, keep_small_solids: bool = False
) -> cadquery.Shape:
    """Cut ``b`` out of ``a``; raises KernelError on invalid/empty result."""
    result = _call_occ("cut", "切除", a.cut, b)
    return _validate_result("cut", result, keep_small_solids)


def common(a: cadquery.Shape, b: cadquery.Shape) -> cadquery.Shape:
    """Intersect ``a`` with ``b``; raises KernelError on invalid/empty result."""
    return _validate_result("common", _call_occ("common", "交集", a.intersect, b))


def _call_occ(op_name: str, label: str, method, b: cadquery.Shape) -> cadquery.Shape:
    try:
        return method(b)
    except Exception as exc:
        raise KernelError(f"{label}運算（{op_name}）在幾何核心執行失敗：{exc}") from exc
