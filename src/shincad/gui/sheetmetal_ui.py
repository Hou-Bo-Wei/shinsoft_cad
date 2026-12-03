"""PropertyManager tables of wave AJ for the sheet-metal features: forming tools, convert to sheet metal, unfold / fold
and the custom-profile edge flange (``property_panel`` merges them into its own at import time)."""

from __future__ import annotations

__all__ = [
    "AUTO_ACTIVATE",
    "CONDITIONAL_FIELDS",
    "FEATURE_ICONS",
    "FORMING_ACTIONS",
    "KEY_LABELS",
    "LABEL_OVERRIDES",
    "TYPE_VALUE_LABELS",
    "VALUE_LABELS",
    "VECTOR3_FIELDS",
    "custom_tool_summary",
    "reference_fields",
]

FEATURE_ICONS = {
    "forming_tool": "forming_tool",
    "convert_to_sheet_metal": "convert_sheet",
    "unfold": "unfold",
    "fold": "fold",
    "edge_flange_profile": "flange_profile",
}
AUTO_ACTIVATE = ("forming_tool", "convert_to_sheet_metal", "unfold", "edge_flange_profile")

#: ``(tool, menu text, icon, tooltip, initial parameters)`` of the 成形工具 library (each tool has sensible sizes).
FORMING_ACTIONS = (
    ("louver", "百葉窗", "forming_louver", "在鈑金平面切一道槽並把板厚的片翹起（長度、寬度、角度）",
     {"length": 14, "width": 6, "angle": 30}),
    ("dimple", "凸點", "forming_dimple", "在鈑金平面壓出球冠形的凸點（底圓直徑、高度）", {"diameter": 8, "height": 3}),
    ("rib", "壓筋", "forming_rib", "在鈑金平面壓出一條長圓形的凸筋，兩端封閉（長度、寬度、高度）",
     {"length": 24, "width": 8, "height": 2.5, "wall_angle": 20}),
    ("extruded_hole", "抽牙孔", "forming_extruded_hole", "在鈑金平面打孔並把孔邊拉出一圈管壁（孔徑、壁高）",
     {"diameter": 5, "height": 3}),
    ("lance", "卡榫", "forming_lance", "在鈑金平面壓出拱橋形的卡榫帶，兩端切開（橋長、橋寬、高度）",
     {"length": 14, "width": 6, "height": 2.5, "wall_angle": 20}),
)

#: ``(feature type, key)`` pairs whose value is typed as ``x, y, z``.
VECTOR3_FIELDS = {("forming_tool", "position")}

KEY_LABELS = {
    "tool": "成形工具",
    "tool_name": "工具零件",
    "tool_data": "工具本體",
    "tool_faces": "移除面",
    "tool_frame": "定位草圖座標系",
    "rotation": "旋轉角度 (°)",
    "wall_angle": "壁面斜度 (°)",
    "fixed_face": "固定面",
    "bend_edges": "彎折邊（省略＝自動）",
    "rip_edges": "撕裂邊（省略＝自動）",
    "rip_gap": "撕裂間隙 (mm)",
    "bends": "要展開的彎折（省略＝全部）",
    "unfold": "要摺回的展開特徵",
    "corner_relief_ratio": "角落釋放槽比例（對板厚）",
}

LABEL_OVERRIDES = {
    ("forming_tool", "face"): "要壓成形的鈑金表面",
    ("forming_tool", "position"): "位置 x, y, z（省略＝面中心）",
    ("forming_tool", "flip"): "往另一側壓",
    ("forming_tool", "length"): "長度 (mm)",
    ("forming_tool", "width"): "寬度 (mm)",
    ("forming_tool", "height"): "高度 (mm)",
    ("forming_tool", "angle"): "翹起角度 (°)",
    ("forming_tool", "diameter"): "直徑 (mm)",
    ("convert_to_sheet_metal", "bend_radius"): "彎折半徑 (mm，省略＝鈑金參數)",
    ("edge_flange_profile", "edge"): "鈑金邊",
    ("edge_flange_profile", "sketch"): "凸緣輪廓草圖",
    ("edge_flange_profile", "angle"): "凸緣角度 (°)",
    ("edge_flange_profile", "relief_type"): "釋放槽類型 (選填)",
    ("edge_flange_profile", "position"): "凸緣位置",
    ("edge_flange_profile", "bend_radius"): "彎折半徑 (mm，選填)",
}

VALUE_LABELS = {
    "corner_relief": {"obround": "長圓形", "tear": "撕裂"},
}

TYPE_VALUE_LABELS = {
    ("edge_flange_profile", "position"): {
        "material_inside": "材料在內", "material_outside": "材料在外", "bend_outside": "彎折在外",
    },
    ("forming_tool", "tool"): {
        "louver": "百葉窗", "dimple": "凸點", "rib": "壓筋", "extruded_hole": "抽牙孔", "lance": "卡榫",
        "custom": "自訂（由零件做成）",
    },
}

CONDITIONAL_FIELDS = {
    "forming_tool": [
        ("tool", {
            "louver": {"length", "width", "angle"},
            "dimple": {"diameter", "height"},
            "rib": {"length", "width", "height", "wall_angle"},
            "extruded_hole": {"diameter", "height"},
            "lance": {"length", "width", "height", "wall_angle"},
            "custom": {"tool_name", "tool_data", "tool_faces", "tool_frame"},
        }),
    ],
}


def reference_fields(ref_spec, plane_kinds: tuple[str, ...]) -> dict:  # type: ignore[no-untyped-def]
    """Selection boxes of the wave AJ sheet-metal features, built with the panel's ``RefSpec``."""
    return {
        ("forming_tool", "face"): ref_spec(("face",), hint="點選要放成形工具的鈑金表面（平面）"),
        ("convert_to_sheet_metal", "fixed_face"): ref_spec(("face",), hint="點選固定面（展平時留在原位的平面，例如盒子的底面）"),
        ("convert_to_sheet_metal", "bend_edges"): ref_spec(
            ("edge",), multi=True, hint="選填：點選要做成彎折的邊（可連續點選多條）；不選＝固定面周圍所有的邊"
        ),
        ("convert_to_sheet_metal", "rip_edges"): ref_spec(
            ("edge",), multi=True, hint="選填：點選要撕開的轉角邊（兩片牆相接）；不選＝自動找轉角"
        ),
        ("unfold", "fixed_face"): ref_spec(("face",), hint="點選固定面（展開後留在原位的鈑金平面）"),
        ("unfold", "bends"): ref_spec(("face",), multi=True, hint="選填：點選要展開的彎折（圓柱面）；不選＝全部彎折"),
        ("fold", "unfold"): ref_spec(("feature",), id_kind="feature", hint="在特徵樹點選要摺回的「展開」特徵"),
        ("edge_flange_profile", "edge"): ref_spec(("edge",), hint="點選鈑金端面的長直線邊（板厚那一側的窄面）"),
        ("edge_flange_profile", "sketch"): ref_spec(("sketch",), id_kind="sketch", hint="選取凸緣輪廓草圖（封閉輪廓，畫在凸緣所在的平面）"),
    }


def custom_tool_summary(key: str, value) -> str:  # type: ignore[no-untyped-def]
    """Read-only text for the fields of a custom forming tool (its body is never shown as text)."""
    if key == "tool_data":
        size = len(value) if isinstance(value, str) else 0
        return f"{size / 1024:.0f} KB（內嵌在專案檔中）" if size else "（沒有資料）"
    if key == "tool_faces":
        count = len(value) if isinstance(value, list) else 0
        return f"{count} 個移除面" if count else "沒有（只有停止面開口）"
    if key == "tool_frame":
        return "依定位草圖" if value else "來源零件的上視基準面"
    return str(value) if value else "—"
