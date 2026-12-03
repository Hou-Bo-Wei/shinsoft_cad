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
from shincad.core.reference_features import (
    LINE_REF_TEXT,
    PLANE_REF_TEXT,
    resolve_line_ref,
    resolve_plane_ref,
)
from shincad.core.schema import SchemaError, apply_defaults, validate
from shincad.kernel.errors import KernelError
from shincad.kernel import solid_ops
from shincad.kernel.references import PlaneFrame
from shincad.sketch.errors import SketchError
from shincad.kernel.extrude import extrude_faces, intersection_volume
from shincad.kernel.volume import measure_volume
from shincad.sketch.external import (
    SOURCE_TYPES,
    ExternalEnv,
    ExternalReferenceError,
    ModelListing,
    refresh_externals,
)
from shincad.sketch.model import CONSTRAINT_SPECS, Sketch
from shincad.sketch.plane import SketchPlane
from shincad.sketch.profiles import sketch_to_faces, sketch_to_wire
from shincad.sketch.solver import solve_sketch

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
    "up_to",
)

_THROUGH_ENDS = ("through_all", "through_all_both")

_NEEDED_KEYS: dict[str, tuple[str, ...]] = {
    "blind": ("depth",),
    "symmetric": ("depth",),
    "two_sided": ("depth", "depth2"),
    "through_all": (),
    "through_all_both": (),
    "up_to": (),
}

_VEC3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
_ID = {"type": "string", "minLength": 1}
_PLANE_NAMES = ("top", "front", "right")


def _closed_object(properties: dict, optional: dict | None = None) -> dict:
    """An object holding ``properties`` (all required) and maybe the ``optional`` ones."""
    return {
        "type": "object",
        "properties": {**properties, **(optional or {})},
        "required": list(properties),
        "additionalProperties": False,
    }


_ENTITY_PROPERTIES: dict[str, dict] = {
    "x": {"type": "number"},
    "y": {"type": "number"},
    "p1": _ID,
    "p2": _ID,
    "center": _ID,
    "radius": {"type": "number", "exclusiveMinimum": 0},
    "start": _ID,
    "end": _ID,
    "construction": {"type": "boolean"},
    "points": {"type": "array", "items": _ID, "minItems": 2},
    "closed": {"type": "boolean"},
    "tangents": {"type": "array", "items": {"type": "string"}},
    "major": _ID,
    "minor": _ID,
    "major_axis": {"type": "string"},
    "minor_axis": {"type": "string"},
    "anchor": _ID,
    "text": {"type": "string", "minLength": 1},
    "font": {"type": "string"},
    "angle": {"type": "number"},
    "bold": {"type": "boolean"},
    "italic": {"type": "boolean"},
    "width_factor": {"type": "number", "exclusiveMinimum": 0},
    "spacing": {"type": "number", "exclusiveMinimum": 0},
    "halign": {"type": "string", "enum": ["left", "center", "right"]},
    "curve": {"type": "string"},
    "flip": {"type": "boolean"},
}
# The keys of each kind: Sketch.from_dict requires all of them (except the optional ones below) and no others.
_ENTITY_KEYS: dict[str, tuple[str, ...]] = {
    "point": ("x", "y"),
    "line": ("p1", "p2", "construction"),
    "circle": ("center", "radius", "construction"),
    "arc": ("center", "start", "end", "construction"),
    "spline": ("points",),
    "ellipse": ("center", "major", "minor"),
    "text": ("anchor", "text"),
}
#: Keys a spline / ellipse record may add (older records and the AI can leave them out).
_ENTITY_OPTIONAL_KEYS: dict[str, dict[str, dict]] = {
    "spline": {"closed": _ENTITY_PROPERTIES["closed"], "tangents": _ENTITY_PROPERTIES["tangents"], "construction": _ENTITY_PROPERTIES["construction"]},
    "ellipse": {
        "major_axis": _ENTITY_PROPERTIES["major_axis"], "minor_axis": _ENTITY_PROPERTIES["minor_axis"],
        "start": {"type": "string"}, "end": {"type": "string"}, "construction": _ENTITY_PROPERTIES["construction"],
    },
    "text": {
        **{key: _ENTITY_PROPERTIES[key] for key in ("font", "angle", "bold", "italic", "width_factor", "spacing", "halign", "curve", "flip")},
        "height": {"type": "number", "exclusiveMinimum": 0},
        "construction": _ENTITY_PROPERTIES["construction"],
    },
}


def _entity_schema() -> dict:
    branches = [
        _closed_object(
            {
                "kind": {"type": "string", "enum": [kind]},
                "id": _ID,
                **{key: _ENTITY_PROPERTIES[key] for key in keys},
            },
            _ENTITY_OPTIONAL_KEYS.get(kind),
        )
        for kind, keys in _ENTITY_KEYS.items()
    ]
    return {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": list(_ENTITY_KEYS)},
            "id": _ID,
            **_ENTITY_PROPERTIES,
            "start": {"type": "string"},
            "end": {"type": "string"},
            "height": {"type": "number", "exclusiveMinimum": 0},
        },
        "required": ["kind", "id"],
        "additionalProperties": False,
        "anyOf": branches,
    }


def _plane_schema() -> dict:
    name = {"type": "string", "enum": list(_PLANE_NAMES)}
    trio = {"origin": _VEC3, "x_dir": _VEC3, "y_dir": _VEC3}
    branches = [_closed_object({"name": name}), _closed_object(dict(trio))]
    # A stored standard plane carries the name and its exact vectors together.
    for plane_name in _PLANE_NAMES:
        stored = SketchPlane.named(plane_name).to_dict()
        branches.append(_closed_object({key: {"enum": [value]} for key, value in stored.items()}))
    return {
        "type": "object",
        "description": (
            "草圖平面，二選一：(1) 標準平面只給 {\"name\": \"top\"|\"front\"|\"right\"}；"
            "(2) 偏移或傾斜的平面給 origin、x_dir、y_dir 三個 3D 向量（三個都要給，不要給 name）。"
            "top＝XY 平面（草圖 x→世界 X、草圖 y→世界 Y，法向 +Z）；"
            "front＝XZ 平面（草圖 x→世界 X、草圖 y→世界 Z，法向 −Y）；"
            "right＝YZ 平面（草圖 x→世界 Y、草圖 y→世界 Z，法向 +X）。"
            "x_dir 與 y_dir 不可為零向量且須正交（誤差 1e-9 內），法向＝x_dir × y_dir。"
            "例如高度 40 的水平面：{\"origin\": [0, 0, 40], \"x_dir\": [1, 0, 0], \"y_dir\": [0, 1, 0]}。"
            "讀回的標準平面同時帶 name 與三向量（兩者必須完全一致），可原樣寫回。"
        ),
        "properties": {"name": name, **trio},
        "additionalProperties": False,
        "anyOf": branches,
    }


def _constraint_value_schema(spec) -> dict:
    if not spec.value_required:
        return {"type": "null"}
    schema: dict = {"type": "number"}
    if spec.value_min is not None:
        schema["exclusiveMinimum" if spec.min_exclusive else "minimum"] = spec.value_min
    if spec.value_max is not None:
        schema["exclusiveMaximum" if spec.max_exclusive else "maximum"] = spec.value_max
    return schema


def _constraint_rule(name: str, spec) -> str:
    """One line of the description: reference forms and value of a constraint type."""
    refs = " 或 ".join(
        "[" + ", ".join("|".join(sorted(kinds)) for kinds in signature) + "]"
        for signature in spec.signatures
    )
    if not spec.value_required:
        value = "value 給 null"
    else:
        bounds = []
        if spec.value_min is not None:
            bounds.append(f"{'>' if spec.min_exclusive else '≥'} {spec.value_min:g}")
        if spec.value_max is not None:
            bounds.append(f"{'<' if spec.max_exclusive else '≤'} {spec.value_max:g}")
        unit = "度" if name == "angle" else "mm"
        value = f"value 是數值 {' 且 '.join(bounds)}（{unit}）"
    return f"{name}（{spec.label}）：refs {refs}；{value}"


def _constraints_schema() -> dict:
    # Types that share a reference count and a value range share one branch.
    groups: list[tuple[dict, dict, list[str]]] = []
    for name, spec in CONSTRAINT_SPECS.items():
        counts = [len(signature) for signature in spec.signatures]
        refs = {"type": "array", "minItems": min(counts), "maxItems": max(counts)}
        value = _constraint_value_schema(spec)
        for group_refs, group_value, names in groups:
            if group_refs == refs and group_value == value:
                names.append(name)
                break
        else:
            groups.append((refs, value, [name]))
    item = _closed_object(
        {
            "id": _ID,
            "type": {"type": "string", "enum": list(CONSTRAINT_SPECS)},
            "refs": {"type": "array", "items": _ID},
            "value": {"type": ["number", "null"]},
        },
        optional={
            "placement": {
                "type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
                "description": "尺寸文字在草圖上的位置 [x, y]（mm），只影響顯示；不需要時省略",
            },
            "reference": {
                "type": "boolean",
                "description": "true＝從動尺寸（只顯示量測值，不參與求解）；一般省略",
            },
            "conditions": {
                "type": "array",
                "items": {"type": "string", "enum": ["", "center", "min", "max"]},
                "description": (
                    "只有 edge_distance 需要（與 refs 等長）：圓／圓弧量測的位置——center 圓心、min 最近的邊、max 最遠的邊；"
                    "點與直線給 \"\"。至少一個圓／圓弧要是 min 或 max（兩邊都是中心請用 distance）；省略時每個圓／圓弧都用 min。其他約束型別省略"
                ),
            },
        },
    )
    item["anyOf"] = [
        {"properties": {"type": {"enum": names}, "refs": refs, "value": value}}
        for refs, value, names in groups
    ]
    description = (
        "幾何約束清單，每筆 {id, type, refs, value} 四個鍵都必填（尺寸可另加選填的 placement、reference）；不需要約束時整個清單給 []。"
        "建構特徵時不會重新求解約束，所以點座標本身就必須正確。"
        "refs 是圖元 id（依下列順序與圖元種類；同一筆內不可重複，不能指向另一個約束），"
        "同一組圖元不可重複加同一種約束。長度與距離單位 mm，角度單位為度。各型別：\n"
        + "\n".join(_constraint_rule(name, spec) for name, spec in CONSTRAINT_SPECS.items())
    )
    return {"type": "array", "description": description, "items": item}


_EXTERNALS_TEXT = (
    "選填（沒有外部參考時省略）。外部參考＝連動的模型幾何：草圖圖元可以標尺寸或加限制條件到模型的邊線、頂點、"
    "圓形邊線的圓心、原點、基準面／基準軸、更早草圖的圖元，而且每次重建都會重新找出它的位置，上游特徵改變時尺寸會跟著動；"
    "找不到時重建失敗並指出是哪一個參考（懸置）。每筆 {id, source}：id 是 entities 裡的一個圖元（point／line／circle／arc，"
    "投影到本草圖平面後的位置，建構線，求解時固定不動），source 描述來源，type 為："
    "origin（原點）；datum_plane {name: top|front|right}（標準基準面，從側面看成一條線）；ref_plane {feature: 基準面特徵 id}；"
    "datum_axis {name: x|y|z}；ref_axis {feature: 基準軸特徵 id}；edge {ref: 邊的選取器規格}（直線、圓或圓弧邊，圓只限與草圖平行）；"
    "vertex {edge: 邊的選取器規格, near: [x,y,z]}（該邊上最靠近 near 的端點）；edge_center {ref: 圓形邊的選取器規格}（圓心）；"
    "sketch_entity {feature: 草圖特徵 id, entity: 該草圖的圖元 id}；"
    "equation（方程式曲線，一定要 convert=true，圖元是 spline）：explicit {kind:\"explicit\", expr:\"y(x) 運算式\", start, end} 或 "
    "parametric {kind:\"parametric\", x:\"x(t) 運算式\", y:\"y(t) 運算式\", start, end}，另有 samples（取樣點數 8～400，省略時系統代填；"
    "變數是 x 或 t，三角函數用「度」，可用 pi、e、sin、cos、sqrt、abs 等；圖元的 spline 點座標寫目前取樣結果，重建會重算）；"
    "section（交叉曲線，一定要 convert=true）{near: [x,y,z], face?: 面選取器}：草圖平面與模型（或指定的面）的交線中最靠近 near 的那一段。"
    "每筆可另加 convert=true：「轉換圖元」——該圖元是一般（非建構）幾何，輪廓可以用它，但位置仍連動、重建時跟著來源更新"
    "（來源只能是 edge 或 sketch_entity 的直線、圓、圓弧）；省略或 false 才是建構用的外部參考。"
    "選取器規格與 face_ref 內的 selector 相同格式。外部圖元本身要照一般圖元寫進 entities（座標寫目前投影位置即可，重建會重算），"
    "尺寸與限制條件照常引用它的 id。"
)

# Documentation only (FeatureType.tool_schema): validation stays with
# Sketch.from_dict, whose messages the build reports.
_SKETCH_DATA_SCHEMA = {
    "type": "object",
    "description": (
        "草圖資料（6 個鍵都必填，另有選填的 externals、pictures、blocks、instances，不可有其他鍵）。範例（上視面 100×60 矩形）："
        '{"version": 1, "name": "草圖", "plane": {"name": "top"}, "entities": ['
        '{"kind": "point", "id": "p1", "x": 0, "y": 0}, {"kind": "point", "id": "p2", "x": 100, "y": 0}, '
        '{"kind": "point", "id": "p3", "x": 100, "y": 60}, {"kind": "point", "id": "p4", "x": 0, "y": 60}, '
        '{"kind": "line", "id": "l1", "p1": "p1", "p2": "p2", "construction": false}, '
        '{"kind": "line", "id": "l2", "p1": "p2", "p2": "p3", "construction": false}, '
        '{"kind": "line", "id": "l3", "p1": "p3", "p2": "p4", "construction": false}, '
        '{"kind": "line", "id": "l4", "p1": "p4", "p2": "p1", "construction": false}], '
        '"constraints": [], "counters": {}}。'
        "圓：先放圓心點，再放 "
        '{"kind": "circle", "id": "c1", "center": "p5", "radius": 10, "construction": false}。'
        "封閉的線段迴圈、圓或線＋弧迴圈才會成為輪廓；輪廓內的封閉迴圈成為孔。"
    ),
    "properties": {
        "version": {"type": "integer", "enum": [1], "description": "固定為 1"},
        "name": {"type": "string", "minLength": 1, "description": "草圖名稱"},
        "plane": _plane_schema(),
        "entities": {
            "type": "array",
            "description": (
                "圖元清單（草圖 2D 座標，mm）。每種 kind 的鍵全部必填，且不可有其他鍵："
                "point {kind, id, x, y}（點沒有 construction）；line {kind, id, p1, p2, construction}；"
                "circle {kind, id, center, radius, construction}；"
                "arc {kind, id, center, start, end, construction}（由 start 逆時針到 end，"
                "start 與 end 到 center 的距離須相等，容差 1e-6 mm，座標請給足夠的小數位）。"
                "spline {kind, id, points, closed?, tangents?, construction?}（雲形線：曲線通過 points 依序列出的點 id，至少 2 個，"
                "closed=true 時最後一點接回第一點、至少 3 個；tangents 選填，與 points 等長，給某點的「切線控制點」id（切線方向與力度＝控制點 − 該點），"
                "沒有的位置給空字串；曲線由這些點自動算出，不需要給曲線座標）；"
                "ellipse {kind, id, center, major, minor, major_axis?, minor_axis?, start?, end?, construction?}（橢圓：center 是中心點，"
                "major 是長軸半徑的端點，minor 是短軸半徑的端點，兩條半徑必須垂直；major_axis／minor_axis 選填，是中心到 major／minor 的建構線 id"
                "（要另外放兩條 construction=true 的 line，這樣才能標長短軸尺寸）；start 與 end 同時給＝部分橢圓，兩個點必須落在橢圓上，從 start 逆時針到 end）。"
                "text {kind, id, anchor, text, height?, font?, angle?, bold?, italic?, width_factor?, spacing?, halign?, curve?, flip?, construction?}"
                "（文字：anchor 是放文字起點的 point id（第一行基線的左端，halign=center／right 時是中間／右端）；text 是內容（\\n 換行，支援中文）；"
                "height 是字高 mm（預設 10）；font 是字型名稱（空字串＝微軟正黑體，沒有的字會自動換成別的字型）；angle 是基線角度（度，從 +X 逆時針）；"
                "width_factor、spacing 是字寬與字距的百分比（預設 100）；curve 給草圖中某條線／圓／弧／雲形線／橢圓的 id＝文字沿該曲線排列，"
                "從 anchor 在曲線上最近的點開始，flip=true 反向。文字在伸長／旋轉等特徵中會變成封閉輪廓，所以可以直接雕刻或浮凸）。"
                "p1/p2/center/start/end 是 point 的 id，同一圖元的兩端點不可是同一個點；"
                "圖元與約束的 id 在草圖內不可重複。"
                "construction 一般給 false；true 的圖元是輔助線，不構成輪廓。"
            ),
            "items": _entity_schema(),
        },
        "constraints": _constraints_schema(),
        "counters": {"type": "object", "description": "id 計數器：新草圖給 {}，讀回的值原樣寫回"},
        "pictures": {
            "type": "array",
            "description": (
                "選填：草圖圖片（描圖用，半透明背景，不參與輪廓）。每筆 {id, name, format: png|jpg, data: base64 影像, x, y（圖片中心，mm）, "
                "width, height（mm）, angle（度）, opacity（0～1）, visible}；圖片只能由使用者在 GUI 插入，AI 讀回後原樣寫回即可"
            ),
            "items": {"type": "object"},
        },
        "blocks": {
            "type": "array",
            "description": (
                "選填：草圖區塊的定義 {id, name, entities}；entities 是區塊座標（相對於區塊原點）的點、線、圓、圓弧、雲形線、橢圓圖元，"
                "格式同草圖的 entities。改區塊定義，所有實例一起更新"
            ),
            "items": {"type": "object"},
        },
        "instances": {
            "type": "array",
            "description": (
                "選填：區塊實例 {id, block, anchor, angle, scale}：anchor 是草圖 entities 裡的一個 point id（實例的定位點，可用尺寸與限制條件定位），"
                "angle 度、scale 倍率；實例的幾何由區塊定義算出，會成為輪廓（伸長可直接用）"
            ),
            "items": {"type": "object"},
        },
        "externals": {
            "type": "array",
            "description": _EXTERNALS_TEXT,
            "items": {
                "type": "object",
                "properties": {
                    "id": _ID,
                    "source": {"type": "object", "properties": {"type": {"type": "string", "enum": list(SOURCE_TYPES)}}, "required": ["type"]},
                    "convert": {"type": "boolean"},
                },
                "required": ["id", "source"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["version", "name", "plane", "entities", "constraints", "counters"],
    "additionalProperties": False,
}

_FACE_REF_TEXT = (
    "選填。把草圖建立在實體的面或基準面上，並讓它隨上游尺寸變動：給一個平面參照，"
    "重建時會重新找出該平面，草圖的 plane 以找到的平面為準（所以 sketch.plane 只需寫目前的位置）。"
    "草圖的 x_dir／y_dir 依平面決定，面的法向朝實體外側；在面上拉伸時填料用預設方向，"
    "除料要設 reverse=true（朝實體內切）。" + PLANE_REF_TEXT
)

_SKETCH_SCHEMA = {
    "type": "object",
    "properties": {"sketch": {"type": "object"}, "face_ref": {"type": "object"}},
    "required": ["sketch"],
    "additionalProperties": False,
}

_SKETCH_TOOL_SCHEMA = {
    **_SKETCH_SCHEMA,
    "properties": {
        "sketch": _SKETCH_DATA_SCHEMA,
        "face_ref": {"type": "object", "description": _FACE_REF_TEXT},
    },
}

_DEPTH_TEXT = "數值（mm）或引用零件參數的運算式字串，必須為正"

_THIN_SIDES = solid_ops.THIN_SIDES
_THIN_PROPERTIES: dict = {
    "thin": {
        "type": "boolean",
        "default": False,
        "description": (
            "薄件特徵：把封閉輪廓變成壁厚 thin_thickness 的環（只長出牆，不填滿）；"
            "草圖只有開放的線／弧串（沒有封閉輪廓）時，沿著它長出壁厚 thin_thickness 的薄板"
        ),
    },
    "thin_thickness": {"description": "thin=true 時的壁厚（mm）；" + _DEPTH_TEXT},
    "thin_side": {
        "type": "string",
        "enum": list(_THIN_SIDES),
        "default": "inside",
        "description": (
            "壁相對輪廓的位置：inside＝向內（輪廓是外緣）、outside＝向外（輪廓是內緣）、mid＝以輪廓為中線；"
            "開放輪廓時 inside＝壁在畫線前進方向的左側（從草圖法向的正側往下看）、outside＝右側"
        ),
    },
}

#: Wave AB: multibody options shared by 伸長 and 旋轉 (SolidWorks 「合併結果」 and 「特徵範圍」).
_BODY_PROPERTIES = {
    "merge": {
        "type": "boolean",
        "default": True,
        "description": (
            "mode=add 且零件已有實體時：true（預設）＝與既有實體聯集成一個本體；"
            "false＝當成獨立的新本體（SolidWorks「合併結果」取消勾選，之後可用組合再合併）"
        ),
    },
    "scope": {
        "type": "string",
        "enum": ["all", "selected"],
        "default": "all",
        "description": "mode=cut 的特徵範圍：all＝切所有本體（預設）；selected＝只切 scope_bodies 指定的本體",
    },
    "scope_bodies": {
        "type": "array",
        "items": {"type": "object"},
        "description": (
            "scope=selected 時要切除的本體，每筆 {\"kind\": \"body\", \"center\": [x, y, z], \"volume\": 體積}"
            "（本體目前的質心與體積，重建時靠它們認出同一個本體）"
        ),
    },
}

_EXTRUDE_SCHEMA = {
    "type": "object",
    "properties": {
        "sketch": {"type": "string", "description": "要拉伸的草圖特徵 id（必須排在本特徵之前）"},
        "mode": {
            "type": "string",
            "enum": ["add", "cut"],
            "default": "add",
            "description": "add：長出材料並與既有實體聯集；cut：從既有實體切除（需要先有實體）",
        },
        "end": {
            "type": "string",
            "enum": list(_END_CHOICES),
            "default": "blind",
            "description": (
                "終止條件：blind＝從草圖平面沿法向拉 depth；symmetric＝總長 depth、平面兩側各一半；"
                "two_sided＝法向 depth、反向 depth2；through_all＝沿法向貫穿整個既有實體；"
                "through_all_both＝往兩側都貫穿（打通孔最穩）；up_to＝成形至 up_to 指定的面或基準面（尾端會被該平面修剪）。"
                "through_all* 需要先有實體；方向可以不垂直於草圖平面（例如 direction_ref 指定斜向），長度沿該方向量測。"
            ),
        },
        # depth/depth2 are unconstrained at schema level because unused
        # params must not fail here; the build validates values by end type.
        "depth": {"description": "blind/symmetric/two_sided 的深度；" + _DEPTH_TEXT},
        "depth2": {"description": "two_sided 反方向的深度；" + _DEPTH_TEXT},
        "up_to": {
            "type": "object",
            "description": "end=up_to 的終止面：" + PLANE_REF_TEXT + "。必須在拉伸方向的前方，且不可與拉伸方向平行",
        },
        "reverse": {"type": "boolean", "default": False, "description": "true 時拉伸方向反轉（沿 −法向）"},
        "direction_ref": {
            "type": "object",
            "description": (
                "選填：拉伸方向參照，預設為草圖平面的法向。可以是直線（沿其方向）或平面（沿其法向）。"
                + LINE_REF_TEXT.replace("直線參照", "直線")
                + "；或" + PLANE_REF_TEXT
            ),
        },
        **_THIN_PROPERTIES,
        **_BODY_PROPERTIES,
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
    return ctx.with_feature(replaced)


def _build_sketch(ctx: BuildContext) -> dict | None:
    """Validate sketch data only; constraints are not re-solved here.

    A sketch with a ``face_ref`` resolves its plane against the solid built so
    far and returns it as resolved data (``{"plane": {...}}``); later features
    use that plane instead of the stored one.
    """
    ctx = _apply_schema(ctx, _SKETCH_SCHEMA)
    try:
        sketch = Sketch.from_dict(ctx.feature.params["sketch"])
    except Exception as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的草圖資料無法解析：{exc}") from None
    face_ref = ctx.feature.params.get("face_ref")
    resolved: dict = {}
    if face_ref is not None:
        frame = resolve_plane_ref(ctx, face_ref, "草圖的 face_ref")
        resolved["plane"] = {
            "origin": list(frame.origin),
            "x_dir": list(frame.x_dir),
            "y_dir": list(frame.y_dir),
        }
    if sketch.externals:
        resolved["sketch"] = _follow_externals(ctx, sketch, resolved.get("plane"))
    return resolved or None


def _follow_externals(ctx: BuildContext, sketch: Sketch, plane: dict | None) -> dict:
    """Re-resolve the external references, solve the dimensions against them, return the sketch data.

    The stored sketch keeps the positions it was saved with; the result (kept as the feature's
    resolved data) is what later features and the editor use.
    """
    name = ctx.feature.name
    data = sketch.to_dict()
    if plane is not None:
        data = {**data, "plane": plane}
    sketch = Sketch.from_dict(data)
    try:
        refresh_externals(sketch, _env_from_context(ctx))
    except ExternalReferenceError as exc:
        raise FeatureError(f"草圖 {name!r}：{exc}") from None
    result = solve_sketch(sketch, apply=True)
    if result.status != "ok":
        detail = f"（衝突的限制條件：{'、'.join(result.conflicting)}）" if result.conflicting else ""
        raise FeatureError(f"草圖 {name!r} 的外部參考移動後，尺寸與限制條件無法求解（{result.status}）{detail}")
    return sketch.to_dict()


def effective_sketch_data(record_params: dict, resolved: dict | None) -> dict:
    """Stored sketch dict with the plane replaced by the resolved one, when there is one."""
    if resolved and isinstance(resolved.get("sketch"), dict):
        return resolved["sketch"]  # solved against its external references (the plane is in it)
    data = record_params["sketch"]
    if resolved and isinstance(resolved.get("plane"), dict):
        data = {**data, "plane": resolved["plane"]}
    return data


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


def _upstream_sketch_model(ctx: BuildContext, record) -> Sketch:
    """The upstream sketch on its current (resolved) plane."""
    try:
        resolved = ctx.upstream_resolved(record.id)
    except FeatureError:  # a plain sketch resolves nothing
        resolved = None
    return Sketch.from_dict(effective_sketch_data(record.params, resolved))


def _profile_faces(ctx: BuildContext, record) -> list[cadquery.Face]:
    """Extract closed faces from the upstream sketch record."""
    try:
        sketch = _upstream_sketch_model(ctx, record)
    except FeatureError:
        raise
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


def _thin_params(ctx: BuildContext) -> tuple[float, str] | None:
    """(thickness, side) when the feature is a thin feature, else None."""
    if not ctx.feature.params.get("thin"):
        return None
    name = ctx.feature.name
    if "thin_thickness" not in ctx.feature.params:
        raise FeatureError(f"特徵 {name!r} 的 thin 為 true 時必須提供 thin_thickness")
    values = _evaluate_depths(name, ctx.feature.params, ctx.table, ("thin_thickness",))
    thickness = values["thin_thickness"]
    if not (math.isfinite(thickness) and thickness > 0.0):
        raise FeatureError(f"特徵 {name!r} 的參數 'thin_thickness' 必須是有限的正數，目前為 {thickness!r}")
    return thickness, ctx.choice("thin_side", _THIN_SIDES, "inside")


def _thin_profile(ctx: BuildContext, faces: list[cadquery.Face]) -> list[cadquery.Face]:
    thin = _thin_params(ctx)
    if thin is None:
        return faces
    try:
        return solid_ops.thin_faces(faces, *thin)
    except KernelError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r}：{exc}") from None


def _open_thin_faces(ctx: BuildContext, record, closed_error: FeatureError) -> list[cadquery.Face]:
    """The strip along the open chain of a sketch that has no closed profile (thin features only)."""
    thickness, side = _thin_params(ctx) or (0.0, "inside")
    try:
        sketch = _upstream_sketch_model(ctx, record)
        wire = sketch_to_wire(sketch)
    except Exception:  # noqa: BLE001  (no usable chain either: the closed-profile message is the useful one)
        raise closed_error from None
    if wire.IsClosed():
        raise closed_error
    try:
        return [solid_ops.thin_open_face(wire, thickness, side, sketch.plane.origin, sketch.plane.normal)]
    except KernelError as exc:
        raise FeatureError(f"特徵 {ctx.feature.name!r}：{exc}") from None


def _thin_profile_faces(ctx: BuildContext, record) -> list[cadquery.Face]:
    """Profile faces of the sketch, as wall rings when the feature is thin.

    A thin feature also accepts a sketch with only an open chain of lines and arcs: the profile is
    then the strip of width ``thin_thickness`` along it (``thin_side`` picks the side).
    """
    if _thin_params(ctx) is None:
        return _profile_faces(ctx, record)
    try:
        faces = _profile_faces(ctx, record)
    except FeatureError as exc:
        return _open_thin_faces(ctx, record, exc)
    return _thin_profile(ctx, faces)


_PLANE_REF_KINDS = ("datum", "face", "plane_feature")


def _extrude_direction(ctx: BuildContext, normal: tuple[float, float, float]) -> tuple[float, float, float]:
    """The sketch normal, or the direction of the ``direction_ref`` line or plane."""
    ref = ctx.feature.params.get("direction_ref")
    if ref is None:
        return normal
    kind = ref.get("kind") if isinstance(ref, dict) else None
    if kind in _PLANE_REF_KINDS:
        return resolve_plane_ref(ctx, ref, "參數 direction_ref").normal
    return resolve_line_ref(ctx, ref, "參數 direction_ref")[1]


def _combine_piece(ctx: BuildContext, mode: str, piece: cadquery.Shape) -> cadquery.Shape:
    """Fuse the new ``piece`` into the current shape, or cut it out."""
    name = ctx.feature.name
    if mode == "add":
        if ctx.shape is None:
            return piece
        if ctx.feature.params.get("merge", True) is False and ctx.shape.Solids():
            from shincad.kernel.bodies import make_body_shape

            return make_body_shape([*ctx.shape.Solids(), *piece.Solids()])  # a separate body, not fused
        from shincad.kernel.booleans import fuse

        try:
            return fuse(ctx.shape, piece, keep_small_solids=True)
        except KernelError as exc:
            raise FeatureError(f"特徵 {name!r} 合併失敗：{exc}") from None
    if ctx.shape is None:
        raise FeatureError(f"特徵 {name!r}：切除（cut）需要已存在的實體")
    solids = ctx.shape.Solids()
    if ctx.feature.params.get("scope") == "selected":
        return _cut_bodies(ctx, piece, _selected_bodies(ctx))
    if len(solids) > 1:  # a multibody part: every body is cut on its own (bodies may overlap)
        return _cut_bodies(ctx, piece, list(range(len(solids))))
    return _cut_checked(name, ctx.shape, piece)


def _selected_bodies(ctx: BuildContext) -> list[int]:
    """特徵範圍「所選本體」: indices of ``scope_bodies``."""
    from shincad.core.body_features import resolve_body_refs

    return resolve_body_refs(ctx, "scope_bodies")


def _cut_bodies(ctx: BuildContext, piece: cadquery.Shape, chosen: list[int]) -> cadquery.Shape:
    """Cut ``piece`` out of the bodies ``chosen``, one by one; the other bodies stay as they are."""
    from shincad.kernel.bodies import make_body_shape

    name = ctx.feature.name
    out: list[cadquery.Shape] = []
    touched = False
    for index, solid in enumerate(ctx.shape.Solids()):
        if index not in chosen:
            out.append(solid)
            continue
        try:
            claimed = intersection_volume(solid, piece)
        except KernelError as exc:
            raise FeatureError(f"特徵 {name!r} 切除檢查失敗：{exc}") from None
        if claimed <= _MISSED_CUT_VOLUME:
            out.append(solid)  # the tool does not reach this body
            continue
        touched = True
        try:
            result = _cut_checked(name, solid, piece)
        except FeatureError:
            if claimed >= 0.999 * measure_volume(solid).value:
                continue  # the tool swallows the whole body
            raise
        out.extend(result.Solids())
    if not touched:
        raise FeatureError(f"特徵 {name!r} 切除沒有移除任何材料（刀具沒有碰到所選的本體）")
    if not out:
        raise FeatureError(f"特徵 {name!r} 切除後沒有剩餘實體")
    return make_body_shape(out)


def _plane_distance_range(
    faces: list[cadquery.Face], frame, direction: tuple[float, float, float]
) -> tuple[float, float]:
    """Smallest and largest distance along ``direction`` from the profiles to the plane of ``frame``."""
    normal = frame.normal
    slope = sum(n * d for n, d in zip(normal, direction))
    values: list[float] = []
    for face in faces:
        for edge in face.Edges():
            for k in range(17):
                p = edge.positionAt(k / 16.0, mode="parameter")
                gap = sum(n * (o - c) for n, o, c in zip(normal, frame.origin, (p.x, p.y, p.z)))
                values.append(gap / slope)
    return min(values), max(values)


def _extrude_up_to(
    ctx: BuildContext, faces: list[cadquery.Face], direction: tuple[float, float, float], reverse: bool
) -> cadquery.Shape:
    """Prism from the profiles up to the plane given by ``up_to`` (trimmed when it is tilted)."""
    name = ctx.feature.name
    if "up_to" not in ctx.feature.params:
        raise FeatureError(f"特徵 {name!r} 的 end 為 up_to 時必須提供 up_to（終止面）")
    frame = resolve_plane_ref(ctx, ctx.feature.params["up_to"], "參數 up_to")
    unit = tuple(-c for c in direction) if reverse else direction
    slope = sum(n * d for n, d in zip(frame.normal, unit))
    if abs(slope) < 1e-6:
        raise FeatureError(f"特徵 {name!r}：終止面與拉伸方向平行，拉伸不會碰到它")
    near, far = _plane_distance_range(faces, frame, unit)
    if near <= 1e-9:
        raise FeatureError(f"特徵 {name!r}：終止面不在拉伸方向的前方（草圖有一部分已在終止面後面）")
    try:
        piece = extrude_faces(faces, direction, end="blind", depth=far, reverse=reverse)
        if far - near > 1e-9:
            keep = tuple(-c if slope > 0 else c for c in frame.normal)
            piece = solid_ops.trim_to_plane(piece, frame.origin, keep)
    except (KernelError, ValueError) as exc:
        raise FeatureError(f"特徵 {name!r} 拉伸失敗：{exc}") from None
    return piece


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

    kept = (
        "sketch", "mode", "end", "reverse", "up_to", "direction_ref", "thin", "thin_thickness", "thin_side",
        "merge", "scope", "scope_bodies",
    )
    trimmed = {key: params[key] for key in kept if key in params}
    trimmed.update({key: params[key] for key in needed})
    ctx = ctx.with_feature(dataclasses.replace(ctx.feature, params=trimmed))

    if end in _THROUGH_ENDS and (ctx.shape is None or not ctx.shape.Solids()):
        raise FeatureError(f"特徵 {name!r} 的 end 為 {end} 需要先有實體")

    sketch_record = _upstream_sketch(ctx)
    faces = _thin_profile_faces(ctx, sketch_record)

    try:
        normal = _upstream_sketch_model(ctx, sketch_record).plane.normal
    except FeatureError:
        raise
    except Exception as exc:
        raise FeatureError(
            f"特徵 {name!r} 的上游草圖 {sketch_record.name!r} 資料無法解析：{exc}"
        ) from None
    direction = _extrude_direction(ctx, normal)
    alignment = abs(sum(a * b for a, b in zip(direction, normal)))
    if alignment < 1e-6:
        raise FeatureError(f"特徵 {name!r} 的拉伸方向與草圖平面平行，無法拉伸")

    if end == "up_to":
        piece = _extrude_up_to(ctx, faces, direction, params["reverse"])
    else:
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
                inclined=alignment < 1.0 - 1e-6,
            )
        except (KernelError, ValueError) as exc:
            raise FeatureError(f"特徵 {name!r} 拉伸失敗：{exc}") from None
    return _combine_piece(ctx, mode, piece)


# ---------------------------------------------------------------------------
# revolve
# ---------------------------------------------------------------------------

_DIRECTIONS = ("one_way", "mid_plane", "two_way")
_AXIS_TOL = 1e-5

_REVOLVE_SCHEMA = {
    "type": "object",
    "properties": {
        "sketch": {"type": "string", "description": "要旋轉的草圖特徵 id（必須排在本特徵之前）"},
        "mode": {
            "type": "string",
            "enum": ["add", "cut"],
            "default": "add",
            "description": "add：旋轉填料（與既有實體聯集）；cut：旋轉除料（需要先有實體）",
        },
        "axis": {
            "type": "object",
            "description": (
                "選填：旋轉軸。{\"kind\": \"sketch_line\", \"line\": <草圖內的線圖元 id>}（草圖中的中心線／建構線），"
                "或 " + LINE_REF_TEXT + "。省略時使用草圖中唯一的一條建構線。輪廓不可跨過旋轉軸"
            ),
        },
        "angle": {
            "type": ["number", "string"],
            "default": 360,
            "description": "旋轉角度（度，0～360），預設 360；數值或引用零件參數的運算式字串",
        },
        "direction": {
            "type": "string",
            "enum": list(_DIRECTIONS),
            "default": "one_way",
            "description": "one_way＝單向（依右手定則繞軸方向）；mid_plane＝以草圖平面為中間對稱各轉一半；two_way＝正向 angle、反向 angle2",
        },
        "angle2": {"description": "direction=two_way 的反向角度（度）；" + _DEPTH_TEXT},
        "reverse": {"type": "boolean", "default": False, "description": "true 時旋轉方向反轉"},
        **_THIN_PROPERTIES,
        **_BODY_PROPERTIES,
    },
    "required": ["sketch"],
    "additionalProperties": False,
}


def _sketch_axis(ctx: BuildContext, sketch: Sketch) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """(point, unit direction) of the revolve axis."""
    name = ctx.feature.name
    ref = ctx.feature.params.get("axis")
    line = None
    if isinstance(ref, dict) and ref.get("kind") == "sketch_line":
        entity_id = ref.get("line")
        entity = sketch.entities.get(entity_id) if isinstance(entity_id, str) else None
        if entity is None or type(entity).__name__ != "Line":
            raise FeatureError(f"特徵 {name!r} 的旋轉軸指向草圖內不存在的線 {entity_id!r}")
        line = entity
    elif ref is None:
        candidates = [item for item in sketch.lines if item.construction and not sketch.is_external(item.id)]
        if len(candidates) != 1:
            found = "沒有建構線" if not candidates else f"有 {len(candidates)} 條建構線"
            raise FeatureError(
                f"特徵 {name!r} 沒有指定旋轉軸，而且草圖{found}：請在草圖畫一條建構線（中心線）當旋轉軸，或用 axis 指定"
            )
        line = candidates[0]
    if line is not None:
        a = sketch.get(line.p1)
        b = sketch.get(line.p2)
        start = sketch.plane.to_3d(a.x, a.y)
        end = sketch.plane.to_3d(b.x, b.y)
        delta = tuple(e - s for s, e in zip(start, end))
        length = math.sqrt(sum(c * c for c in delta))
        if length < 1e-9:
            raise FeatureError(f"特徵 {name!r} 的旋轉軸線長度為零")
        return start, tuple(c / length for c in delta)  # type: ignore[return-value]
    point, direction = resolve_line_ref(ctx, ref, "參數 axis")
    return point, direction


def _check_not_crossing(
    ctx: BuildContext,
    faces: list[cadquery.Face],
    plane_normal: tuple[float, float, float],
    point: tuple[float, float, float],
    direction: tuple[float, float, float],
) -> None:
    """The profile may touch the axis but must stay on one side of it."""
    side = (
        plane_normal[1] * direction[2] - plane_normal[2] * direction[1],
        plane_normal[2] * direction[0] - plane_normal[0] * direction[2],
        plane_normal[0] * direction[1] - plane_normal[1] * direction[0],
    )
    if sum(c * c for c in side) < 1e-12:
        raise FeatureError(f"特徵 {ctx.feature.name!r} 的旋轉軸垂直於草圖平面，輪廓無法繞它旋轉成實體")
    low = math.inf
    high = -math.inf
    for face in faces:
        for edge in face.Edges():
            for k in range(33):
                p = edge.positionAt(k / 32.0, mode="parameter")
                value = sum(s * (c - o) for s, c, o in zip(side, (p.x, p.y, p.z), point))
                low, high = min(low, value), max(high, value)
    if low < -_AXIS_TOL and high > _AXIS_TOL:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r} 的輪廓跨過旋轉軸（兩側都有輪廓），請讓輪廓只在軸的一側（可以貼著軸）"
        )


def _build_revolve(ctx: BuildContext) -> cadquery.Shape:
    ctx = _apply_schema(ctx, _REVOLVE_SCHEMA)
    params = ctx.feature.params
    name = ctx.feature.name
    mode = ctx.choice("mode", ("add", "cut"), "add")
    direction = ctx.choice("direction", _DIRECTIONS, "one_way")
    angle = ctx.num("angle", 360.0)
    if not 0.0 < angle <= 360.0:
        raise FeatureError(f"特徵 {name!r} 的旋轉角度必須在 0 到 360 度之間（不含 0），目前為 {angle:g}")
    back = 0.0
    forward = angle
    if direction == "mid_plane":
        forward = back = angle / 2.0
    elif direction == "two_way":
        if "angle2" not in params:
            raise FeatureError(f"特徵 {name!r} 的 direction 為 two_way 時必須提供 angle2")
        back = _evaluate_depths(name, params, ctx.table, ("angle2",))["angle2"]
        if not (math.isfinite(back) and back > 0.0):
            raise FeatureError(f"特徵 {name!r} 的參數 'angle2' 必須是有限的正數，目前為 {back!r}")
        if angle + back > 360.0 + 1e-9:
            raise FeatureError(f"特徵 {name!r} 兩個方向的角度合計不可超過 360 度（目前 {angle + back:g}）")

    sketch_record = _upstream_sketch(ctx)
    try:
        sketch = _upstream_sketch_model(ctx, sketch_record)
    except FeatureError:
        raise
    except Exception as exc:
        raise FeatureError(
            f"特徵 {name!r} 的上游草圖 {sketch_record.name!r} 資料無法解析：{exc}"
        ) from None
    point, axis_dir = _sketch_axis(ctx, sketch)
    if params["reverse"]:
        axis_dir = tuple(-c for c in axis_dir)  # type: ignore[assignment]
    faces = _thin_profile_faces(ctx, sketch_record)
    _check_not_crossing(ctx, faces, sketch.plane.normal, point, axis_dir)
    try:
        piece = solid_ops.revolve_faces(faces, point, axis_dir, forward, back)
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r} 旋轉失敗：{exc}") from None
    return _combine_piece(ctx, mode, piece)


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
    try:
        result = cut(body, tool, keep_small_solids=True)
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r} 切除失敗：{exc}") from None
    try:
        before = measure_volume(body)
        after = measure_volume(result)
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r} 切除檢查失敗：{exc}") from None
    if after.value <= _MISSED_CUT_VOLUME:
        raise FeatureError(f"特徵 {name!r} 切除後沒有剩餘實體")
    # Shape.Volume() is off by up to 1e-3 on curved trimmed faces, so the
    # volumes come from measure_volume together with their error estimates.
    slack = max(_MISSED_CUT_VOLUME, _VOLUME_NOISE_REL * before.value) + 10.0 * (
        before.error + after.error
    )
    if after.value > before.value + slack:
        raise FeatureError(
            f"特徵 {name!r} 切除後體積反而變大"
            f"（{before.value:.6g} → {after.value:.6g} mm³），為避免產生錯誤的實體已中止"
        )
    # The kernel can report a whole tangent tool as shared material although
    # the cut removes nothing. Only an unchanged volume is conclusive; a
    # smaller claim cannot be checked against the measured drop.
    if claimed > 2.0 * slack and abs(before.value - after.value) <= slack:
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
    tool_schema=_SKETCH_TOOL_SCHEMA,
    description=(
        "在平面上畫 2D 草圖（只存資料，不產生實體）；之後用 extrude 引用它的特徵 id 拉伸或切除。"
    ),
)

def _boss_or_cut(boss: str, cut: str):
    def label(params: dict) -> str:
        return cut if params.get("mode") == "cut" else boss

    return label


_EXTRUDE = FeatureType(
    name="extrude",
    label="拉伸",
    schema=_EXTRUDE_SCHEMA,
    build=_build_extrude,
    description=(
        "把先前草圖特徵的所有封閉輪廓沿草圖平面法向拉伸（top +Z、front −Y、right +X）；"
        "mode=cut 用來挖孔或切槽。end 可為指定深度、對稱、兩側不同深度、完全貫穿或成形至某一面（up_to）；"
        "direction_ref 可改用其他方向；thin=true 做薄件（只長出壁厚 thin_thickness 的牆）。"
    ),
    label_for=_boss_or_cut("伸長填料", "伸長除料"),
)


_REVOLVE = FeatureType(
    name="revolve",
    label="旋轉",
    schema=_REVOLVE_SCHEMA,
    build=_build_revolve,
    description=(
        "把先前草圖特徵的封閉輪廓繞一條軸旋轉（mode=add 旋轉填料、mode=cut 旋轉除料）。"
        "軸預設是草圖中唯一的建構線（中心線），也可用 axis 指定草圖線、模型直線邊或基準軸；"
        "輪廓不可跨過旋轉軸。angle 預設 360，direction 可單向、中間面對稱或雙向。"
    ),
    label_for=_boss_or_cut("旋轉填料", "旋轉除料"),
)


def _env_from_context(ctx: BuildContext) -> ExternalEnv:
    """What the external references of the sketch being built resolve against."""

    def ref_plane(feature_id: str):  # type: ignore[no-untyped-def]
        try:
            record = ctx.upstream_feature(feature_id)
            data = ctx.upstream_resolved(feature_id)
        except FeatureError as exc:
            raise ExternalReferenceError(str(exc)) from None
        if record.type != "ref_plane":
            raise ExternalReferenceError(f"特徵 {record.name!r} 不是基準面")
        return record.name, PlaneFrame(tuple(data["origin"]), tuple(data["x_dir"]), tuple(data["y_dir"]))  # type: ignore[arg-type]

    def ref_axis(feature_id: str):  # type: ignore[no-untyped-def]
        try:
            record = ctx.upstream_feature(feature_id)
            data = ctx.upstream_resolved(feature_id)
        except FeatureError as exc:
            raise ExternalReferenceError(str(exc)) from None
        if record.type != "ref_axis":
            raise ExternalReferenceError(f"特徵 {record.name!r} 不是基準軸")
        return record.name, tuple(data["origin"]), tuple(data["direction"])

    def sketch_of(feature_id: str):  # type: ignore[no-untyped-def]
        try:
            record = ctx.upstream_feature(feature_id)
            if record.type != _SKETCH_FEATURE_TYPE:
                raise ExternalReferenceError(f"特徵 {record.name!r} 不是草圖")
            return record.name, _upstream_sketch_model(ctx, record)
        except FeatureError as exc:
            raise ExternalReferenceError(str(exc)) from None
        except SketchError as exc:
            raise ExternalReferenceError(str(exc)) from None

    return ExternalEnv(ctx.shape, ref_plane, ref_axis, sketch_of)


def external_env_for_part(part, before_feature_id: str | None = None) -> tuple[ExternalEnv, ModelListing]:  # type: ignore[no-untyped-def]
    """The environment (and the list of referenceable features) of a sketch that sits before
    ``before_feature_id`` (None: after every feature). Used by the sketch editor to offer and
    resolve references the same way a rebuild does."""
    features = []
    for feature in part.features:
        if feature.id == before_feature_id:
            break
        status = part.statuses.get(feature.id)
        if feature.suppressed or (status is not None and status.state != "ok"):
            continue
        features.append(feature)
    by_id = {f.id: f for f in features}
    listing = ModelListing(
        ref_planes=[(f.id, f.name) for f in features if f.type == "ref_plane"],
        ref_axes=[(f.id, f.name) for f in features if f.type == "ref_axis"],
        sketches=[(f.id, f.name) for f in features if f.type == _SKETCH_FEATURE_TYPE],
    )

    def need(feature_id: str, kind: str):  # type: ignore[no-untyped-def]
        feature = by_id.get(feature_id)
        if feature is None or feature.type != kind:
            raise ExternalReferenceError("找不到該特徵（不存在、在這個草圖之後，或建構失敗）")
        return feature, part.resolved.get(feature_id) or {}

    def ref_plane(feature_id: str):  # type: ignore[no-untyped-def]
        feature, data = need(feature_id, "ref_plane")
        return feature.name, PlaneFrame(tuple(data["origin"]), tuple(data["x_dir"]), tuple(data["y_dir"]))  # type: ignore[arg-type]

    def ref_axis(feature_id: str):  # type: ignore[no-untyped-def]
        feature, data = need(feature_id, "ref_axis")
        return feature.name, tuple(data["origin"]), tuple(data["direction"])

    def sketch_of(feature_id: str):  # type: ignore[no-untyped-def]
        feature, data = need(feature_id, _SKETCH_FEATURE_TYPE)
        try:
            return feature.name, Sketch.from_dict(effective_sketch_data(feature.params, data))
        except Exception as exc:  # noqa: BLE001  (a broken sketch is just not offered)
            raise ExternalReferenceError(str(exc)) from None

    shape = part.shape_before(before_feature_id) if before_feature_id is not None else part.shape
    return ExternalEnv(shape, ref_plane, ref_axis, sketch_of, getattr(part, "asm_context", None)), listing


def register_sketch_features() -> None:
    """Register the sketch feature types; idempotent (safe to call again)."""
    register_feature_type(_SKETCH, replace=True)
    register_feature_type(_EXTRUDE, replace=True)
    register_feature_type(_REVOLVE, replace=True)
    from shincad.sketch.pattern_features import register_curve_pattern_features
    from shincad.sketch.rib_features import register_rib_features
    from shincad.sketch.sweep_features import register_sweep_features

    register_sweep_features()
    register_curve_pattern_features()
    register_rib_features()
