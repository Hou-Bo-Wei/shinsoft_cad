"""Feature tree integration for sketches: register the ``sketch`` and
``extrude`` feature types.

The ``sketch`` type only stores validated sketch data (no geometry). The
``extrude`` type pulls an upstream ``sketch`` feature, extracts its closed
profiles with :func:`sketch_to_faces` and builds an additive or cutting
extrusion via :func:`shincad.kernel.extrude.extrude_faces` against the
current shape.
"""

from __future__ import annotations

import dataclasses
import math

import cadquery

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.params import ParameterError
from shincad.core.schema import SchemaError, apply_defaults, validate
from shincad.kernel.errors import KernelError
from shincad.kernel.extrude import extrude_faces, intersection_volume
from shincad.sketch.model import Sketch
from shincad.sketch.profiles import sketch_to_faces

__all__ = ["register_sketch_features"]

_SKETCH_FEATURE_TYPE = "sketch"

_CUT_THROUGH_CLEARANCE = 5.0
_MISSED_CUT_VOLUME = 1e-9
# a cut that leaves the body untouched still re-measures it within this fraction
_VOLUME_NOISE_REL = 1e-12

_END_CHOICES: tuple[str, ...] = (
    "blind",
    "symmetric",
    "two_sided",
    "through_all",
    "through_all_both",
)

_THROUGH_ENDS = ("through_all", "through_all_both")

_NEEDED_KEYS: dict[str, tuple[str, ...]] = {
    "blind": ("depth",),
    "symmetric": ("depth",),
    "two_sided": ("depth", "depth2"),
    "through_all": (),
    "through_all_both": (),
}

_SKETCH_SCHEMA = {
    "type": "object",
    "properties": {"sketch": {"type": "object"}},
    "required": ["sketch"],
    "additionalProperties": False,
}

_EXTRUDE_SCHEMA = {
    "type": "object",
    "properties": {
        "sketch": {"type": "string"},
        "mode": {"type": "string", "enum": ["add", "cut"], "default": "add"},
        "end": {"type": "string", "enum": list(_END_CHOICES), "default": "blind"},
        # depth/depth2 are unconstrained at schema level because unused
        # params must not fail here; the build validates values by end type.
        "depth": {},
        "depth2": {},
        "reverse": {"type": "boolean", "default": False},
    },
    "required": ["sketch"],
    "additionalProperties": False,
}


def _apply_schema(ctx: BuildContext, schema: dict) -> BuildContext:
    """Return a context with schema defaults applied; the input is not mutated."""
    try:
        applied = apply_defaults(dict(ctx.feature.params), schema)
        validate(applied, schema)
    except SchemaError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數不符合規格：{exc}") from None
    replaced = dataclasses.replace(ctx.feature, params=applied)
    return BuildContext(
        ctx.table, replaced, ctx.shape, ctx.upstream, ctx.unavailable_reason
    )


def _build_sketch(ctx: BuildContext) -> None:
    """Validate sketch data only; constraints are not re-solved here."""
    ctx = _apply_schema(ctx, _SKETCH_SCHEMA)
    try:
        Sketch.from_dict(ctx.feature.params["sketch"])
    except Exception as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的草圖資料無法解析：{exc}") from None
    return None


def _upstream_sketch(ctx: BuildContext):
    """Fetch and validate the upstream sketch record named by the ``sketch`` param."""
    sketch_id = ctx.feature.params["sketch"]
    record = ctx.upstream_feature(sketch_id)
    if record.type != _SKETCH_FEATURE_TYPE:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 的參數 'sketch'（值 {sketch_id!r}）"
            f"指向特徵 {record.name!r}（型別 {record.type}），不是草圖特徵"
        )
    return record


def _profile_faces(ctx: BuildContext, record) -> list[cadquery.Face]:
    """Extract closed faces from the upstream sketch record."""
    try:
        sketch = Sketch.from_dict(record.params["sketch"])
    except Exception as exc:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 的上游草圖 {record.name!r} 資料無法解析：{exc}"
        ) from None
    try:
        faces = sketch_to_faces(sketch)
    except Exception as exc:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 的上游草圖 {record.name!r} 沒有可用的封閉輪廓：{exc}"
        ) from None
    if not faces:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 的上游草圖 {record.name!r} 沒有封閉輪廓"
        )
    return faces


def _evaluate_depths(name: str, params: dict, table, needed: tuple[str, ...]) -> dict[str, float]:
    """Type-check and evaluate only the depth keys the chosen end consumes.

    Unused keys (``depth``/``depth2`` not in ``needed``) are ignored entirely:
    not type-checked and not evaluated, so leftover values from a previous end
    condition never break the build. Required-but-missing keys are reported by
    the caller after evaluation.
    """
    values: dict[str, float] = {}
    for key in needed:
        if key not in params:
            continue
        raw = params[key]
        if raw is None or isinstance(raw, (bool, dict, list, tuple)):
            raise FeatureError(
                f"特徵 {name!r} 的參數 {key!r} 必須是數值或參數運算式，目前為 {raw!r}"
            )
        try:
            values[key] = float(table.evaluate(raw))
        except ParameterError as exc:
            raise FeatureError(f"特徵 {name!r} 的參數 {key!r} 無效：{exc}") from None
        except (TypeError, ValueError, OverflowError) as exc:
            raise FeatureError(
                f"特徵 {name!r} 的參數 {key!r} 必須是數值或參數運算式，目前為 {raw!r}"
            ) from None
    return values


def _build_extrude(ctx: BuildContext) -> cadquery.Shape:
    ctx = _apply_schema(ctx, _EXTRUDE_SCHEMA)
    params = ctx.feature.params
    name = ctx.feature.name
    mode = ctx.choice("mode", ("add", "cut"), "add")
    end = ctx.choice("end", _END_CHOICES, "blind")

    needed = _NEEDED_KEYS[end]
    values = _evaluate_depths(name, params, ctx.table, needed)

    missing = [key for key in needed if key not in values]
    if missing:
        missing_text = " 與 ".join(missing)
        raise FeatureError(f"特徵 {name!r} 的 end 為 {end} 時必須提供 {missing_text}")
    for key in needed:
        value = values[key]
        if not (math.isfinite(value) and value > 0.0):
            raise FeatureError(
                f"特徵 {name!r} 的參數 {key!r} 必須是有限的正數，目前為 {value!r}"
            )

    trimmed = {key: params[key] for key in ("sketch", "mode", "end", "reverse") if key in params}
    trimmed.update({key: params[key] for key in needed})
    ctx = BuildContext(
        ctx.table,
        dataclasses.replace(ctx.feature, params=trimmed),
        ctx.shape,
        ctx.upstream,
        ctx.unavailable_reason,
    )

    if end in _THROUGH_ENDS and (ctx.shape is None or not ctx.shape.Solids()):
        raise FeatureError(f"特徵 {name!r} 的 end 為 {end} 需要先有實體")

    sketch_record = _upstream_sketch(ctx)
    faces = _profile_faces(ctx, sketch_record)

    try:
        direction = Sketch.from_dict(sketch_record.params["sketch"]).plane.normal
    except FeatureError:
        raise
    except Exception as exc:
        raise FeatureError(
            f"特徵 {name!r} 的上游草圖 {sketch_record.name!r} 資料無法解析：{exc}"
        ) from None

    try:
        piece = extrude_faces(
            faces,
            direction,
            end=end,
            depth=values.get("depth"),
            depth2=values.get("depth2"),
            reverse=params["reverse"],
            target=ctx.shape if (mode == "cut" or end in _THROUGH_ENDS) else None,
            through_clearance=_CUT_THROUGH_CLEARANCE if mode == "cut" else 0.0,
        )
    except (KernelError, ValueError) as exc:
        raise FeatureError(f"特徵 {name!r} 拉伸失敗：{exc}") from None

    if mode == "add":
        if ctx.shape is None:
            return piece
        from shincad.kernel.booleans import fuse

        try:
            return fuse(ctx.shape, piece, keep_small_solids=True)
        except KernelError as exc:
            raise FeatureError(f"特徵 {name!r} 合併失敗：{exc}") from None

    if ctx.shape is None:
        raise FeatureError(f"特徵 {name!r}：切除（cut）需要已存在的實體")
    return _cut_checked(name, ctx.shape, piece)


def _cut_checked(
    name: str, body: cadquery.Shape, tool: cadquery.Shape
) -> cadquery.Shape:
    """Cut ``tool`` out of ``body``; FeatureError when no material is removed."""
    from shincad.kernel.booleans import cut

    try:
        claimed = intersection_volume(body, tool)
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r} 切除檢查失敗：{exc}") from None
    if claimed <= _MISSED_CUT_VOLUME:
        raise FeatureError(
            f"特徵 {name!r} 切除沒有移除任何材料（刀具沒有碰到實體）"
        )
    before = body.Volume()
    try:
        result = cut(body, tool, keep_small_solids=True)
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r} 切除失敗：{exc}") from None
    after = result.Volume()
    if not math.isfinite(after) or after <= _MISSED_CUT_VOLUME:
        raise FeatureError(f"特徵 {name!r} 切除後沒有剩餘實體")
    # The kernel can report a whole tangent tool as shared material although
    # the cut removes nothing. Only an unchanged volume is conclusive: on curved
    # faces the integration error can exceed the amount really removed, so the
    # drop is not compared with ``claimed``. A smaller claim cannot be checked.
    noise = max(_MISSED_CUT_VOLUME, _VOLUME_NOISE_REL * before)
    if claimed > 2.0 * noise and abs(before - after) <= noise:
        raise FeatureError(
            f"特徵 {name!r} 切除沒有移除任何材料（切除前後的實體體積沒有改變）"
        )
    return result


_SKETCH = FeatureType(
    name="sketch",
    label="草圖",
    schema=_SKETCH_SCHEMA,
    build=_build_sketch,
    produces_geometry=False,
)

_EXTRUDE = FeatureType(
    name="extrude",
    label="拉伸",
    schema=_EXTRUDE_SCHEMA,
    build=_build_extrude,
)


def register_sketch_features() -> None:
    """Register the sketch feature types; idempotent (safe to call again)."""
    register_feature_type(_SKETCH, replace=True)
    register_feature_type(_EXTRUDE, replace=True)
