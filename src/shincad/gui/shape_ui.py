"""PropertyManager tables of wave AI: wrap (包覆), scale (比例縮放), flex (彎曲) and split line (分割線).

``property_panel`` merges these tables into its own at import time (``RefSpec`` is passed in because this module
must not import the panel).
"""

from __future__ import annotations

__all__ = [
    "AUTO_ACTIVATE",
    "CONDITIONAL_FIELDS",
    "FEATURE_ICONS",
    "KEY_LABELS",
    "LABEL_OVERRIDES",
    "TYPE_VALUE_LABELS",
    "VECTOR3_FIELDS",
    "reference_fields",
]

FEATURE_ICONS = {"wrap": "wrap", "scale": "scale_body", "flex": "flex", "split_line": "split_line"}
AUTO_ACTIVATE = ("wrap", "split_line")
VECTOR3_FIELDS = {("scale", "point")}

KEY_LABELS = {
    "bend_axis": "彎曲方向",
    "neutral": "中性層位置 (mm)",
    "factor_x": "X 比例",
    "factor_y": "Y 比例",
    "factor_z": "Z 比例",
}

LABEL_OVERRIDES = {
    ("wrap", "sketch"): "包覆的草圖",
    ("wrap", "face"): "包覆的面（圓柱/圓錐/平面）",
    ("wrap", "mode"): "包覆方式",
    ("wrap", "depth"): "高度／深度 (mm)",
    ("wrap", "flip"): "反向（包到另一側）",
    ("scale", "mode"): "縮放方式",
    ("scale", "factor"): "比例",
    ("scale", "center"): "縮放基準點",
    ("scale", "point"): "基準點座標 (x, y, z)",
    ("scale", "csys"): "座標系統（基準面）",
    ("flex", "axis"): "長度方向軸",
    ("flex", "start"): "修剪平面 1 座標 (mm)",
    ("flex", "end"): "修剪平面 2 座標 (mm)",
    ("flex", "angle"): "彎曲角度 (°)",
    ("split_line", "sketch"): "分割線草圖",
    ("split_line", "faces"): "要分割的面（省略＝全部）",
    ("split_line", "direction"): "投影方向",
}

_AXES = {"x": "X 軸", "y": "Y 軸", "z": "Z 軸"}
TYPE_VALUE_LABELS = {
    ("wrap", "mode"): {"emboss": "浮凸", "deboss": "蝕雕", "scribe": "刻畫"},
    ("scale", "mode"): {"uniform": "均勻", "per_axis": "各軸獨立"},
    ("scale", "center"): {"centroid": "重心", "origin": "原點", "point": "指定座標", "csys": "座標系統"},
    ("flex", "axis"): _AXES,
    ("flex", "bend_axis"): _AXES,
    ("split_line", "direction"): {"one": "單向（沿草圖法向）", "reverse": "反向", "both": "兩個方向"},
}

CONDITIONAL_FIELDS = {
    "wrap": [("mode", {"emboss": {"depth"}, "deboss": {"depth"}, "scribe": set()})],
    "scale": [
        ("mode", {"uniform": {"factor"}, "per_axis": {"factor_x", "factor_y", "factor_z"}}),
        ("center", {"centroid": set(), "origin": set(), "point": {"point"}, "csys": {"csys"}}),
    ],
}


def reference_fields(ref_spec, plane_kinds: tuple[str, ...]) -> dict:  # type: ignore[no-untyped-def]
    """Selection boxes of the wave AI feature types, built with the panel's ``RefSpec``."""
    return {
        ("scale", "csys"): ref_spec(plane_kinds, hint="選取座標系統：基準面或實體的平面（原點與 X 軸方向；Z＝法向）"),
        ("wrap", "sketch"): ref_spec(("sketch",), id_kind="sketch", hint="選取要包覆的草圖（封閉輪廓或文字）"),
        ("wrap", "face"): ref_spec(("face",), hint="點選要包覆的圓柱面、圓錐面或平面（平面＝正投影）"),
        ("split_line", "sketch"): ref_spec(("sketch",), id_kind="sketch", hint="選取要投影的草圖（線或封閉輪廓）"),
        ("split_line", "faces"): ref_spec(("face",), multi=True, hint="選填：只分割這些面（省略＝投影碰到的所有面）"),
    }
