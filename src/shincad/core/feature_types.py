"""Built-in feature types (box, cylinder) for the feature tree engine.

Build callables receive a ``BuildContext``; they apply schema defaults first,
read parameters through the context (which raises ``FeatureError`` for bad
input), check the position and size ranges, create the primitive in the
kernel layer, then add or cut it against the accumulated shape. Builds are
side-effect free: the caller's feature and shape are never mutated (defaults
are applied on a local copy of the feature).
"""

from __future__ import annotations

import dataclasses
from typing import Any

import cadquery

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.schema import SchemaError, apply_defaults, validate
from shincad.kernel.booleans import cut, fuse
from shincad.kernel.errors import KernelError
from shincad.kernel.primitives import make_box, make_cylinder

__all__ = ["register_builtin_features"]

_MAX_COORD_MM = 1e6


def _check_position(ctx: BuildContext, key: str, default: float) -> float:
    """Read position parameter ``key``; reject coordinates beyond ±1e6 mm."""
    value = ctx.num(key, default)
    if abs(value) > _MAX_COORD_MM:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 的位置參數 {key!r} 必須在 ±{_MAX_COORD_MM:g} mm 範圍內，目前為 {value!r}"
        )
    return value


def _build_context(ctx: BuildContext, schema: dict) -> BuildContext:
    """Return a context whose feature params have the schema defaults applied.

    The original ``ctx.feature`` is never mutated: a copy of the feature with
    defaults filled in is used for the build only. The upstream feature map
    carries over unchanged.
    """
    try:
        applied = apply_defaults(dict(ctx.feature.params), schema)
        validate(applied, schema)
    except SchemaError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數不符合規格：{exc}") from None
    replaced = dataclasses.replace(ctx.feature, params=applied)
    return BuildContext(
        ctx.table, replaced, ctx.shape, ctx.upstream, ctx.unavailable_reason
    )


def _mode(ctx: BuildContext) -> str:
    return ctx.choice("mode", ("add", "cut"), "add")


def _combine(ctx: BuildContext, primitive: cadquery.Shape, mode: str) -> cadquery.Shape:
    if mode == "add":
        if ctx.shape is None:
            return primitive
        try:
            return fuse(ctx.shape, primitive, keep_small_solids=True)
        except KernelError as exc:
            raise FeatureError(f"特徵 {ctx.feature.name!r} 合併失敗：{exc}") from None
    if ctx.shape is None:
        raise FeatureError(f"特徵 {ctx.feature.name!r}：切除（cut）需要已存在的實體")
    try:
        return cut(ctx.shape, primitive, keep_small_solids=True)
    except KernelError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 切除失敗：{exc}") from None


def _build_box(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _BOX_SCHEMA)
    mode = _mode(ctx)
    dx = ctx.positive("dx")
    dy = ctx.positive("dy")
    dz = ctx.positive("dz")
    x = _check_position(ctx, "x", 0.0)
    y = _check_position(ctx, "y", 0.0)
    z = _check_position(ctx, "z", 0.0)
    try:
        box = make_box(dx, dy, dz)
    except (ValueError, KernelError) as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 建構方塊失敗：{exc}") from None
    try:
        box = box.translate((x, y, z))
    except Exception as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 移動方塊失敗：{exc}") from None
    if not box.isValid():
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 移動後的方塊無效（x={x!r}, y={y!r}, z={z!r}）"
        )
    return _combine(ctx, box, mode)


def _build_cylinder(ctx: BuildContext) -> cadquery.Shape:
    ctx = _build_context(ctx, _CYLINDER_SCHEMA)
    mode = _mode(ctx)
    radius = ctx.positive("radius")
    height = ctx.positive("height")
    axis = ctx.choice("axis", ("x", "y", "z"), "z")
    x = _check_position(ctx, "x", 0.0)
    y = _check_position(ctx, "y", 0.0)
    z = _check_position(ctx, "z", 0.0)
    try:
        cylinder = make_cylinder(radius, height, center=(x, y, z), axis=axis)
    except (ValueError, KernelError) as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 建構圓柱失敗：{exc}") from None
    return _combine(ctx, cylinder, mode)


_BOX_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "dx": {"type": ["number", "string"]},
        "dy": {"type": ["number", "string"]},
        "dz": {"type": ["number", "string"]},
        "x": {"type": ["number", "string"], "default": 0},
        "y": {"type": ["number", "string"], "default": 0},
        "z": {"type": ["number", "string"], "default": 0},
        "mode": {"type": "string", "enum": ["add", "cut"], "default": "add"},
    },
    "required": ["dx", "dy", "dz"],
    "additionalProperties": False,
}

_CYLINDER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "radius": {"type": ["number", "string"]},
        "height": {"type": ["number", "string"]},
        "x": {"type": ["number", "string"], "default": 0},
        "y": {"type": ["number", "string"], "default": 0},
        "z": {"type": ["number", "string"], "default": 0},
        "axis": {"type": "string", "enum": ["x", "y", "z"], "default": "z"},
        "mode": {"type": "string", "enum": ["add", "cut"], "default": "add"},
    },
    "required": ["radius", "height"],
    "additionalProperties": False,
}

_BOX = FeatureType(name="box", label="方塊", schema=_BOX_SCHEMA, build=_build_box)
_CYLINDER = FeatureType(name="cylinder", label="圓柱", schema=_CYLINDER_SCHEMA, build=_build_cylinder)


def register_builtin_features() -> None:
    """Register built-in feature types; idempotent (safe to call repeatedly)."""
    register_feature_type(_BOX, replace=True)
    register_feature_type(_CYLINDER, replace=True)
