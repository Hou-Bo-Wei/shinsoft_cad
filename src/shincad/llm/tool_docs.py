"""Chinese parameter descriptions the assistant adds to tools whose command schema leaves a parameter bare.

The command schemas of the assembly, drawing and motion packages are written by other waves; a
parameter that has no description there (typically ``name`` or an id) is described here, so the
model sees every top-level parameter explained. ``describe_parameters`` only fills a gap: a
description that is already in the schema is never replaced.

``tests/llm/test_tool_schema_coverage.py`` fails for a command with an undocumented parameter, so a
new command either documents its parameters in its own schema or adds a line here.
"""

from __future__ import annotations

import copy
import re
from typing import Any

__all__ = ["PARAMETER_DOCS", "describe_parameters", "has_documentation"]

_CJK = re.compile(r"[぀-ヿ㐀-鿿]")

_ALIGN = "對齊方式：aligned 同向、anti_aligned 反向、auto 依目前位置自動判斷"
_NAME = "名稱（省略時自動命名）"
_NEW_NAME = "新的名稱"
_POS3 = "位置 [x, y, z]（mm）"

PARAMETER_DOCS: dict[str, dict[str, str]] = {
    # ------------------------------------------------------------------ assembly
    "mate_edit": {"alignment": _ALIGN, "name": "結合的新名稱"},
    "mate_retype": {"mate_id": "要改類型的結合 id（mate_add 的回傳或 assembly_info 的 mates）"},
    "smart_mate": {"alignment": _ALIGN, "flip": "true＝反轉方向（距離方向、角度反向尺寸，或相切改為內切）"},
    "mate_references_apply": {"component_id": "要自動套用結合參考的零組件 id"},
    "component_mate_references": {"component_id": "要查詢結合參考的零組件 id"},
    "mate_reference_add": {"part_id": "要加結合參考的零件 id"},
    "motor_add": {"name": "馬達名稱（省略時自動命名）"},
    "motor_edit": {
        "speed": "轉速（度／秒；線性馬達為 mm／秒），須大於 0",
        "start": "起始角度（度；線性馬達為起始位移 mm）",
        "end": "結束角度（度；線性馬達為結束位移 mm）",
        "name": "馬達的新名稱",
        "profile": "速度曲線：constant 等速、ease_in 漸快、ease_out 漸慢、ease_in_out 先漸快再漸慢",
    },
    "route_edit": {
        "name": "佈線的新名稱",
        "mode": "佈線方式：orthogonal 直角折線、polyline 任意折線、spline 平滑曲線",
    },
    "wire_edit": {
        "number": "電線編號（字串，例如 W001）",
        "spec": "電線規格名稱（用 wire_library_list 查詢）",
        "color": "電線顏色（例如 red、blue 或 #RRGGBB）",
        "extra_pct": "額外長度百分比（%，加在量測長度上做裕度）",
    },
    "stdpart_insert": {"name": "插入後零組件的名稱（省略時依標準件規格自動命名）"},
    "assembly_hole_add": {"reverse": "true＝反向（朝平面的另一側打孔）", "name": _NAME},
    "assembly_feature_edit": {
        "reverse": "true＝反向切除方向",
        "both": "true＝雙向切除（朝兩側各切 depth）",
        "name": "特徵的新名稱",
    },
    "component_pattern_linear": {"name": "排列名稱（省略時自動命名）"},
    "component_pattern_circular": {"name": "排列名稱（省略時自動命名）"},
    "component_pattern_feature": {"name": "排列名稱（省略時自動命名）"},
    "component_pattern_edit": {
        "count": "方向 1 的數量（含種子，整數）",
        "spacing": "方向 1 的間距（mm）",
        "count2": "方向 2 的數量（含種子，整數；線性排列）",
        "spacing2": "方向 2 的間距（mm；線性排列）",
        "angle": "環狀排列的總角度（度），equal=true 時在此角度內均分",
        "equal": "環狀排列：true＝在 angle 內均分，false＝angle 是相鄰兩個之間的角度",
        "direction": "方向 1 的方向向量 [x, y, z]（世界座標）",
        "direction2": "方向 2 的方向向量 [x, y, z]（世界座標）",
        "axis_point": "環狀排列旋轉軸上的一點 [x, y, z]（mm，世界座標）",
        "axis_dir": "環狀排列旋轉軸的方向向量 [x, y, z]（世界座標）",
        "name": "排列的新名稱",
    },
    "display_state_rename": {"name": "要改名的顯示狀態名稱", "new_name": _NEW_NAME},
    "display_state_delete": {"name": "要刪除的顯示狀態名稱"},
    "ext_ref_lock": {"locked": "true＝鎖定（來源移動也不更新），false＝解除鎖定"},
    # ------------------------------------------------------------------ drawing
    "sheet_edit": {
        "name": "圖頁的新名稱",
        "size": "紙張大小：A0、A1、A2、A3、A4",
        "orientation": "紙張方向：landscape 橫向、portrait 直向",
    },
    "sheet_delete": {"sheet_id": "要刪除的圖頁 id（drawing_info 的 sheets）"},
    "view_add": {"name": "視圖名稱（省略時依視角自動命名）"},
    "view_projected_add": {"name": "視圖名稱（省略時自動命名）"},
    "view_section_add": {"name": "視圖名稱（省略時自動命名，例如 剖面 A-A）"},
    "view_detail_add": {"name": "視圖名稱（省略時自動命名，例如 細部 B）"},
    "view_auxiliary_add": {"name": "視圖名稱（省略時自動命名）"},
    "view_aligned_section_add": {"name": "視圖名稱（省略時自動命名）"},
    "dimension_edit": {"dimension_id": "要修改的尺寸 id（drawing_info 的 dimensions）"},
    "dimension_reattach": {
        "dimension_id": "要重新吸附的尺寸 id（狀態為懸置者）",
        "radius": "圓／弧的半徑（視圖模型座標 mm），搭配 pts 指定圓心時使用",
    },
    "dimension_delete": {"dimension_id": "要刪除的尺寸 id"},
    "dimension_tolerance_set": {"dimension_id": "要設定公差的尺寸 id"},
    "mark_delete": {"mark_id": "要刪除的中心符號線／中心線 id（drawing_info 的 marks）"},
    "note_add": {"text": "註解文字（可含換行）"},
    "note_edit": {"note_id": "要修改的註解 id", "text": "新的註解文字", "height": "字高（圖紙 mm，須大於 0）"},
    "note_delete": {"note_id": "要刪除的註解 id"},
    "balloon_edit": {
        "balloon_id": "要修改的零件號球 id",
        "position": "號球圓圈的新位置 [x, y]（圖紙座標 mm）",
        "target": "引線指向的新位置 [x, y]（圖紙座標 mm）",
        "item": "新的項次編號（整數，1 起算）",
    },
    "balloon_delete": {"balloon_id": "要刪除的零件號球 id"},
    "table_edit": {"table_id": "要修改的表格 id（drawing_info 的 tables）"},
    "table_delete": {"table_id": "要刪除的表格 id"},
    "table_cell_set": {"text": "儲存格的新文字"},
    "table_column_add": {"header": "新欄的標題文字", "width": "新欄的寬度（mm，至少 5）"},
    "view_broken_out_edit": {
        "broken_out_id": "要修改的局部剖視 id",
        "depth": "新的剖切深度（視圖法向 mm，須大於 0）",
        "profile": "新的剖切範圍輪廓，格式同 view_broken_out_add 的 profile",
    },
    "view_broken_out_delete": {"broken_out_id": "要刪除的局部剖視 id"},
    "view_break_edit": {
        "break_id": "要修改的斷裂 id",
        "axis": "斷裂方向：x 沿水平軸斷開、y 沿垂直軸斷開",
        "start": "斷裂起點（視圖模型座標 mm，沿 axis 方向）",
        "end": "斷裂終點（視圖模型座標 mm，沿 axis 方向）",
        "gap": "斷裂後兩段之間保留的間隙（圖紙 mm，0 以上）",
        "style": "斷裂線樣式：zigzag 鋸齒、straight 直線、curve 波浪曲線",
    },
    "view_break_delete": {"break_id": "要刪除的斷裂 id"},
    "sheet_format_text_add": {"height": "字高（圖紙 mm，0.5～50）", "rotation": "旋轉角度（度，逆時針）"},
    "drawing_property_set": {"name": "自訂屬性名稱（可在圖頁格式文字用 $PRP:\"名稱\" 連結）"},
    "drawing_sketch_add": {
        "anchor": "文字的對齊錨點：bl 左下、bc 下中、br 右下、ml 左中、mc 正中、mr 右中、tl 左上、tc 上中、tr 右上",
        "style": "線型：continuous 實線、dashed 虛線、center 中心線",
    },
    "drawing_sketch_edit": {
        "radius": "新的半徑（圖紙 mm，須大於 0；圓、弧）",
        "start": "弧的新起始角度（度）",
        "end": "弧的新結束角度（度）",
        "text": "新的文字內容（文字圖元）",
        "height": "新的字高（圖紙 mm，至少 0.5；文字圖元）",
        "points": "新的頂點清單 [[x, y], ...]（至少 3 點；多邊形、雲形線、填充區）",
    },
    "drawing_sketch_delete": {"item_id": "要刪除的圖元 id（drawing_sketch_add 的回傳）"},
    # ------------------------------------------------------------------ motion
    "motion_key_edit": {"name": "關鍵影格的新名稱"},
    "motion_settings_set": {"interpolation": "插值方式：linear 線性、smooth 平順"},
}


def has_documentation(name: str, schema: dict[str, Any], command_description: str) -> bool:
    """True when the parameter has Chinese text of its own or its name is explained in the command description."""
    if _CJK.search(str(schema.get("description") or "")):
        return True
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", command_description) is not None


def describe_parameters(command: str, schema: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``schema`` whose undocumented top-level parameters got their description from ``PARAMETER_DOCS``."""
    out = copy.deepcopy(schema)
    docs = PARAMETER_DOCS.get(command)
    properties = out.get("properties")
    if not docs or not isinstance(properties, dict):
        return out
    for name, text in docs.items():
        prop = properties.get(name)
        if isinstance(prop, dict) and not _CJK.search(str(prop.get("description") or "")):
            prop["description"] = text
    return out
