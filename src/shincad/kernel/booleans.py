"""Boolean operations (fuse / cut / common) for kernel shapes.

The raw OCC result is cleaned and re-merged before validation: ``clean``
removes internal splitter faces so an overlapping fuse yields one merged
solid, degenerate sliver solids (far below modeling tolerance) are dropped,
and only then is the remaining result validated. Callers whose operands are
bodies the user modelled pass ``keep_small_solids=True`` so that a real solid
is never dropped just because a neighbour is many orders of magnitude larger.

Every result is then checked against independent booleans of the same
operands: with the overlap O = vol(a & b) taken from ``common(a, b)`` (or,
when that disagrees, from ``b - a``), ``cut`` must measure a - O, ``fuse``
a + b - O and ``common`` O (volumes from
:func:`shincad.kernel.volume.measure_volume`, which unlike ``Shape.Volume()``
stays accurate on B-spline trimmed faces). OCC can return a valid-looking but
wrong solid (``Build`` errors are not reported by cadquery, and ``clean`` can
break a correct result); when the check fails the uncleaned result and a
fuzzy retry are tried, and if none passes a KernelError is raised instead of
returning a wrong solid.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass

import cadquery
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from shincad.kernel.errors import KernelError
from shincad.kernel.volume import VolumeEstimate, measure_volume

# Degenerate solid threshold: absolute floor in mm^3 and relative floor against
# the largest solid in the result (the larger of the two is used unless the
# caller keeps small solids, which leaves only the absolute floor).
_ABS_MIN_VOLUME = 1e-9
_REL_MIN_VOLUME = 1e-9

# Volume identity check: slack = _ERROR_FACTOR x the integration error
# estimates + _TOL_FACTOR x shape tolerance x surface area (the material the
# kernel's tolerance band may legitimately move) + a relative floor.
_ERROR_FACTOR = 10.0
_TOL_FACTOR = 4.0
_REL_SLACK = 1e-9
# fuzzy value of the retry, relative to the operands' bounding diagonal
_FUZZY_REL = 1e-7

_OP_LABELS = {
    "fuse": "聯集",
    "cut": "切除",
    "common": "交集",
}
_OCC_METHODS = {"fuse": "fuse", "cut": "cut", "common": "intersect"}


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
    return _validate_uncleaned(op_name, result, keep_small_solids)


def _validate_uncleaned(
    op_name: str, result: cadquery.Shape, keep_small_solids: bool = False
) -> cadquery.Shape:
    label = _OP_LABELS.get(op_name, op_name)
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


@dataclass(frozen=True)
class _Check:
    ok: bool
    expected: float
    got: float
    slack: float


@dataclass(frozen=True)
class _Overlap:
    """One estimate of vol(a & b), derived from one partner boolean."""

    value: float
    error: float
    partner: cadquery.Shape


def _max_tolerance(shape: cadquery.Shape) -> float:
    worst = 0.0
    for kind, getter in (
        (TopAbs_FACE, lambda s: BRep_Tool.Tolerance_s(TopoDS.Face_s(s))),
        (TopAbs_EDGE, lambda s: BRep_Tool.Tolerance_s(TopoDS.Edge_s(s))),
        (TopAbs_VERTEX, lambda s: BRep_Tool.Tolerance_s(TopoDS.Vertex_s(s))),
    ):
        explorer = TopExp_Explorer(shape.wrapped, kind)
        while explorer.More():
            worst = max(worst, float(getter(explorer.Current())))
            explorer.Next()
    return worst


def _slack(shapes: list[cadquery.Shape], errors: list[float]) -> float:
    tolerance = max(_max_tolerance(s) for s in shapes)
    area = sum(abs(float(s.Area())) for s in shapes)
    return _ERROR_FACTOR * sum(errors) + _TOL_FACTOR * tolerance * area


def _identity_check(
    op_name: str,
    a: cadquery.Shape,
    b: cadquery.Shape,
    result: cadquery.Shape,
    va: VolumeEstimate,
    vb: VolumeEstimate,
    overlap: _Overlap,
) -> _Check:
    """Check vol(result) against one overlap estimate O = vol(a & b).

    cut = a - O, fuse = a + b - O, common = O; O and the result must also lie
    within the bounds every boolean obeys.
    """
    vr = measure_volume(result)
    expected = {
        "cut": va.value - overlap.value,
        "fuse": va.value + vb.value - overlap.value,
        "common": overlap.value,
    }[op_name]
    slack = _slack(
        [a, b, result, overlap.partner], [va.error, vb.error, vr.error, overlap.error]
    ) + _REL_SLACK * (abs(va.value) + abs(vb.value))
    smaller = min(va.value, vb.value)
    low, high = {
        "cut": (va.value - vb.value, va.value),
        "fuse": (max(va.value, vb.value), va.value + vb.value),
        "common": (0.0, smaller),
    }[op_name]
    within = (
        -slack <= overlap.value <= smaller + slack
        and low - slack <= vr.value <= high + slack
    )
    ok = within and abs(vr.value - expected) <= slack
    return _Check(ok, expected, vr.value, slack)


_partner_cache = threading.local()


def _cached_boolean(
    kind: str, a: cadquery.Shape, b: cadquery.Shape
) -> tuple[cadquery.Shape, VolumeEstimate]:
    """``a & b`` or ``a - b`` straight from OCC, with its volume.

    The last one of a thread is cached because callers often measure the
    overlap (``intersection_volume``) right before cutting the same operands.
    """
    cached = getattr(_partner_cache, "entry", None)
    if (
        cached is not None
        and cached[0] == kind
        and cached[1].IsEqual(a.wrapped)
        and cached[2].IsEqual(b.wrapped)
    ):
        return cached[3], cached[4]
    shape = a.cut(b) if kind == "cut" else a.intersect(b)
    estimate = measure_volume(shape)
    _partner_cache.entry = (kind, a.wrapped, b.wrapped, shape, estimate)
    return shape, estimate


def _overlap_estimates(
    op_name: str,
    a: cadquery.Shape,
    b: cadquery.Shape,
    va: VolumeEstimate,
    vb: VolumeEstimate,
):
    """Independent estimates of vol(a & b), computed lazily.

    The first comes from ``common`` (from ``a - b`` when checking a common),
    the second from ``b - a``. The second is needed when OCC gets the first
    one wrong while the checked result is right: for a pin tangent inside a
    bore ``common`` returns the whole pin although nothing overlaps.
    """
    if op_name == "common":
        shape, estimate = _cached_boolean("cut", a, b)
        yield _Overlap(va.value - estimate.value, va.error + estimate.error, shape)
    else:
        shape, estimate = _cached_boolean("common", a, b)
        yield _Overlap(estimate.value, estimate.error, shape)
    shape = b.cut(a)
    estimate = measure_volume(shape)
    yield _Overlap(vb.value - estimate.value, vb.error + estimate.error, shape)


def common_volume(a: cadquery.Shape, b: cadquery.Shape) -> VolumeEstimate:
    """Volume shared by ``a`` and ``b`` (cached for a following boolean check)."""
    return _cached_boolean("common", a, b)[1]


def _fuzzy_value(a: cadquery.Shape, b: cadquery.Shape) -> float:
    diagonal = max(a.BoundingBox().DiagonalLength, b.BoundingBox().DiagonalLength)
    return max(1e-7, _FUZZY_REL * diagonal)


class _References:
    """Operand volumes and overlap estimates, computed only when needed."""

    def __init__(self, op_name: str, label: str, a: cadquery.Shape, b: cadquery.Shape):
        self._message = f"{label}運算（{op_name}）結果檢查失敗：無法計算對照體積"
        try:
            self.va, self.vb = measure_volume(a), measure_volume(b)
        except Exception as exc:
            raise KernelError(f"{self._message}：{exc}") from exc
        self._pending = _overlap_estimates(op_name, a, b, self.va, self.vb)
        self._overlaps: list[_Overlap] = []

    def overlap(self, index: int) -> _Overlap | None:
        while len(self._overlaps) <= index:
            try:
                self._overlaps.append(next(self._pending))
            except StopIteration:
                return None
            except Exception as exc:
                if not self._overlaps:
                    raise KernelError(f"{self._message}：{exc}") from exc
                # the second estimate is only a tie-breaker
                return None
        return self._overlaps[index]


def _run(
    op_name: str,
    a: cadquery.Shape,
    b: cadquery.Shape,
    keep_small_solids: bool,
) -> cadquery.Shape:
    label = _OP_LABELS[op_name]
    method = getattr(a, _OCC_METHODS[op_name])
    raw = _call_occ(op_name, label, method, b)

    def candidates():
        yield lambda: _validate_result(op_name, raw, keep_small_solids)
        # clean() merges faces and can turn a correct result into an invalid
        # or wrong one; the uncleaned result only keeps extra splitter faces
        yield lambda: _validate_uncleaned(op_name, raw, keep_small_solids)
        yield lambda: _validate_result(
            op_name, method(b, tol=_fuzzy_value(a, b)), keep_small_solids
        )

    first_error: Exception | None = None
    references: _References | None = None
    report: _Check | None = None
    for make in candidates():
        try:
            candidate = make()
        except Exception as exc:
            if first_error is None:
                first_error = exc
            continue
        if references is None:
            references = _References(op_name, label, a, b)
        index = 0
        while (overlap := references.overlap(index)) is not None:
            try:
                check = _identity_check(
                    op_name, a, b, candidate, references.va, references.vb, overlap
                )
            except KernelError:
                break
            if check.ok:
                return candidate
            if report is None:
                report = check
            index += 1
    if report is None:
        if isinstance(first_error, KernelError):
            raise first_error
        if first_error is not None:
            raise KernelError(f"{label}運算（{op_name}）失敗：{first_error}") from first_error
        raise KernelError(f"{label}運算（{op_name}）結果檢查失敗：無法計算結果體積")
    raise KernelError(
        f"{label}運算（{op_name}）結果檢查失敗：幾何核心產生的實體體積不一致"
        f"（預期 {report.expected:.6g} mm³，得到 {report.got:.6g} mm³，"
        f"容許誤差 {report.slack:.3g} mm³），為避免產生錯誤的實體已中止"
    )


def fuse(
    a: cadquery.Shape, b: cadquery.Shape, *, keep_small_solids: bool = False
) -> cadquery.Shape:
    """Fuse ``b`` into ``a``; raises KernelError on invalid/empty/wrong result."""
    return _run("fuse", a, b, keep_small_solids)


def cut(
    a: cadquery.Shape, b: cadquery.Shape, *, keep_small_solids: bool = False
) -> cadquery.Shape:
    """Cut ``b`` out of ``a``; raises KernelError on invalid/empty/wrong result."""
    return _run("cut", a, b, keep_small_solids)


def common(a: cadquery.Shape, b: cadquery.Shape) -> cadquery.Shape:
    """Intersect ``a`` with ``b``; raises KernelError on invalid/empty/wrong result."""
    return _run("common", a, b, False)


def _call_occ(op_name: str, label: str, method, b: cadquery.Shape) -> cadquery.Shape:
    try:
        return method(b)
    except Exception as exc:
        raise KernelError(f"{label}運算（{op_name}）在幾何核心執行失敗：{exc}") from exc
