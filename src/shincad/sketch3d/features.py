"""Feature type ``sketch3d`` (3D 草圖): a sketch in model space, usable as a sweep path or a weldment skeleton."""

from __future__ import annotations

import dataclasses

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.schema import SchemaError, apply_defaults, validate
from shincad.sketch3d.model import CONSTRAINT3_SPECS, Sketch3D, Sketch3DError

__all__ = ["SKETCH3D", "register_sketch3d_features", "sketch3d_record_model"]

SKETCH3D = "sketch3d"
_ID = {"type": "string", "minLength": 1}
_NUM = {"type": "number"}


def _item(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


_SKETCH_DATA_SCHEMA = {
    "type": "object",
    "description": (
        "3D 草圖資料（世界座標，單位 mm，Z 朝上）。points 是點（id 如 p1），lines 用兩個點 id 連成直線，"
        "arcs 是通過 start、mid（圓弧上任一點）、end 的三點圓弧，splines 是依序通過 points 的雲形線；"
        "constraints 是限制條件，type 與參照："
        + "；".join(
            f"{name}（{spec.label}）：{'或'.join({'p': '一個點', 'pp': '兩個點', 'l': '一條線', 'll': '兩條線'}[p] for p in spec.patterns)}"
            + ("，value＝數值 mm" if spec.value == "number" else "，value＝[x,y,z]" if spec.value == "point" else "")
            for name, spec in CONSTRAINT3_SPECS.items()
        )
        + "。草圖的座標可以先照設計值給，系統會依限制條件求解。"
    ),
    "properties": {
        "points": {
            "type": "array",
            "items": _item(
                {"id": _ID, "x": _NUM, "y": _NUM, "z": _NUM, "construction": {"type": "boolean", "default": False}},
                ["id", "x", "y", "z"],
            ),
            "description": "點：{id, x, y, z}",
        },
        "lines": {
            "type": "array",
            "items": _item(
                {"id": _ID, "p1": _ID, "p2": _ID, "construction": {"type": "boolean", "default": False}},
                ["id", "p1", "p2"],
            ),
            "description": "直線：{id, p1, p2}（點 id）；construction=true 為建構線（不當路徑或構件）",
        },
        "arcs": {
            "type": "array",
            "items": _item(
                {"id": _ID, "start": _ID, "mid": _ID, "end": _ID, "construction": {"type": "boolean", "default": False}},
                ["id", "start", "mid", "end"],
            ),
            "description": "三點圓弧：{id, start, mid, end}（點 id，mid 在圓弧上）",
        },
        "splines": {
            "type": "array",
            "items": _item(
                {
                    "id": _ID,
                    "points": {"type": "array", "items": _ID, "minItems": 2},
                    "closed": {"type": "boolean", "default": False},
                    "construction": {"type": "boolean", "default": False},
                },
                ["id", "points"],
            ),
            "description": "雲形線：{id, points（依序通過的點 id）, closed}",
        },
        "constraints": {
            "type": "array",
            "items": _item(
                {
                    "id": _ID,
                    "type": {"type": "string", "enum": list(CONSTRAINT3_SPECS)},
                    "refs": {"type": "array", "items": _ID},
                    "value": {"type": ["number", "array"]},
                },
                ["id", "type", "refs"],
            ),
            "description": "限制條件：{id, type, refs（點或線 id）, value}",
        },
    },
    "additionalProperties": True,
}

_SCHEMA = {
    "type": "object",
    "properties": {"sketch": _SKETCH_DATA_SCHEMA},
    "required": ["sketch"],
    "additionalProperties": False,
}


def _apply(ctx: BuildContext) -> BuildContext:
    try:
        applied = apply_defaults(dict(ctx.feature.params), _SCHEMA)
        validate(applied, _SCHEMA)
    except SchemaError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數不符合規格：{exc}") from None
    return ctx.with_feature(dataclasses.replace(ctx.feature, params=applied))


def _build(ctx: BuildContext) -> dict | None:
    """Validate the stored data (the editor solves the relations before it saves)."""
    ctx = _apply(ctx)
    try:
        Sketch3D.from_dict(ctx.feature.params["sketch"])
    except Sketch3DError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的 3D 草圖資料無法使用：{exc}") from None
    return None


def sketch3d_record_model(record) -> Sketch3D:  # type: ignore[no-untyped-def]
    """The :class:`Sketch3D` stored in a feature record of type ``sketch3d``."""
    return Sketch3D.from_dict(record.params["sketch"])


_TYPE = FeatureType(
    name=SKETCH3D,
    label="3D 草圖",
    schema=_SCHEMA,
    build=_build,
    produces_geometry=False,
    description=(
        "3D 草圖：在模型空間（世界座標）畫點、直線、三點圓弧與雲形線，並加沿 X／沿 Y／沿 Z、平行、垂直、重合、固定、相等、"
        "距離／長度尺寸、座標等限制條件。可當掃出的路徑，或當熔接件結構構件的骨架線。"
        "資料放在 params.sketch（點用 id 互相參照；系統會依限制條件求解座標）。"
    ),
)


def register_sketch3d_features() -> None:
    register_feature_type(_TYPE, replace=True)
