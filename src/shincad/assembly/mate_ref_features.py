"""結合參考 (mate reference) feature of a part: an entity that mates by itself when two parts match.

The feature builds no geometry; like the datum features it records data the assembly reads from ``Part.resolved``:
``{"kind": "mate_reference", "entity": {"kind": "face"|"edge"|"vertex", "selector": <spec>}, "mate_type", "alignment"}``.
The feature's *name* is what two parts must share to match (SolidWorks matches the names and types of mate references).
"""

from __future__ import annotations

import dataclasses

from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.core.schema import SchemaError, apply_defaults, validate
from shincad.kernel import references as refs
from shincad.kernel.references import StaleReferenceError

__all__ = ["MATE_REFERENCE", "register_mate_reference_features"]

MATE_REFERENCE = "mate_reference"
MATE_REF_TYPES = ("auto", "coincident", "concentric", "parallel", "perpendicular", "tangent")

_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "entity": {
            "type": "object",
            "description": "結合參考的實體：{\"kind\": \"face\"|\"edge\"|\"vertex\", \"selector\": <選取器>}",
        },
        "mate_type": {
            "type": "string", "enum": list(MATE_REF_TYPES), "default": "auto",
            "description": "自動結合的類型；auto＝依兩個實體挑最明顯的（平面對平面重合、圓柱／圓邊同軸心…）",
        },
        "alignment": {
            "type": "string", "enum": ["closest", "aligned", "anti_aligned"], "default": "closest",
            "description": "方向：closest＝依目前位置、aligned＝同向、anti_aligned＝反向",
        },
    },
    "required": ["entity"],
    "additionalProperties": False,
}


def _build(ctx: BuildContext) -> dict:
    try:
        applied = apply_defaults(dict(ctx.feature.params), _SCHEMA)
        validate(applied, _SCHEMA)
    except SchemaError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的參數不符合規格：{exc}") from None
    ctx = ctx.with_feature(dataclasses.replace(ctx.feature, params=applied))
    entity = applied["entity"]
    kind, selector = entity.get("kind"), entity.get("selector")
    resolver = {"face": refs.resolve_face_reference, "edge": refs.resolve_edge_reference, "vertex": refs.resolve_vertex_reference}.get(kind)
    if resolver is None or not isinstance(selector, dict):
        raise FeatureError(f"特徵 {ctx.feature.name!r}：entity 必須是 {{kind: face|edge|vertex, selector}}")
    try:
        resolver(ctx.shape, selector)
    except StaleReferenceError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r}：結合參考的{ {'face': '面', 'edge': '邊', 'vertex': '頂點'}[kind] }失效：{exc}") from None
    return {
        "kind": MATE_REFERENCE, "entity": {"kind": kind, "selector": dict(selector)},
        "mate_type": applied["mate_type"], "alignment": applied["alignment"],
    }


_TYPE = FeatureType(
    name=MATE_REFERENCE,
    label="結合參考",
    schema=_SCHEMA,
    build=_build,
    produces_geometry=False,
    description=(
        "結合參考：在零件上標記一個面、邊或頂點，並指定自動結合的類型與方向。把兩個有同名結合參考的零件放進組合件，"
        "它們會自動結合（例如螺栓的圓柱面與孔的圓柱面都叫「軸」＝同軸心）。特徵名稱就是比對用的名稱。不產生實體。"
    ),
)


def register_mate_reference_features() -> None:
    register_feature_type(_TYPE, replace=True)


register_mate_reference_features()
