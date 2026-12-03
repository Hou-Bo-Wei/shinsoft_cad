"""Which assistant tools are always offered and which are enabled on demand (``more_tools``).

All tools of a part, assembly or drawing document together are far too many to send with every
request (about 120 to 220 tool definitions, 60 to 100 thousand tokens, all paid on every model
call). A *lazy* tool set therefore offers only the tools of one document kind that nearly every
request needs (the ``*_CORE`` sets) plus the read-only ``model_state`` and the ``more_tools`` tool.
The rest are grouped by topic; ``more_tools(category=...)`` adds a group's tools to the list sent
with the next request.

A tool that is neither core nor listed in a group lands in the group ``other`` (so a command added
later is never lost, only offered lazily until it is classified here).
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "ASSEMBLY_CORE",
    "DRAWING_CORE",
    "MORE_TOOLS_TOOL",
    "OTHER_GROUP",
    "PART_CORE",
    "ToolGroup",
    "classify",
    "group_definitions",
]

MORE_TOOLS_TOOL = "more_tools"
OTHER_GROUP = "other"


@dataclass(frozen=True)
class ToolGroup:
    """One on-demand category: ``members`` are tool names (command names or ``feature_add__<type>``)."""

    key: str
    label: str
    description: str
    members: frozenset[str]


def _fa(*types: str) -> frozenset[str]:
    return frozenset(f"feature_add__{name}" for name in types)


def _names(text: str) -> frozenset[str]:
    return frozenset(text.split())


PART_CORE = (
    _fa(
        "box", "cylinder", "sketch", "extrude", "revolve", "fillet", "chamfer", "hole", "shell",
        "linear_pattern", "circular_pattern", "mirror", "ref_plane",
    )
    | _names(
        "model_state more_tools part_create part_rename part_delete document_rename feature_edit "
        "feature_delete feature_suppress feature_move rollback_set param_set param_delete "
        "part_material_set part_color_set"
    )
)

ASSEMBLY_CORE = _names(
    "model_state more_tools component_insert component_move component_delete component_fix component_float "
    "component_suppress component_rename component_geometry component_new_part mate_add mate_edit "
    "mate_delete mate_suppress mate_retype smart_mate mate_alternatives assembly_info assembly_rebuild "
    "assembly_mass_properties interference_check bom_info stdpart_list stdpart_insert stdpart_smart_fasteners"
)

DRAWING_CORE = _names(
    "model_state more_tools drawing_info drawing_properties sheet_add sheet_edit sheet_delete view_add "
    "view_standard_add view_projected_add view_section_add view_detail_add view_edit view_delete "
    "dimension_import_model dimension_add dimension_edit dimension_delete dimension_declutter "
    "center_mark_add centerline_add mark_delete note_add note_edit note_delete balloon_auto_add bom_add "
    "annotation_edit annotation_delete"
)

_PART_GROUPS: tuple[ToolGroup, ...] = (
    ToolGroup(
        "shape_features", "更多成形特徵",
        "掃出 sweep、疊層拉伸 loft、拔模 draft、肋 rib、參考軸 ref_axis",
        _fa("sweep", "loft", "draft", "rib", "ref_axis"),
    ),
    ToolGroup(
        "sheet_metal", "鈑金",
        "鈑金零件：sheet_metal 參數 → base_flange 基材凸緣 → edge_flange 邊線凸緣…；展平圖樣查詢",
        _fa(
            "sheet_metal", "base_flange", "edge_flange", "sketched_bend", "miter_flange", "hem", "closed_corner",
            "forming_tool", "convert_to_sheet_metal", "unfold", "fold", "edge_flange_profile",
        )
        | _names("flat_pattern_info flat_pattern_set forming_tool_from_part"),
    ),
    ToolGroup(
        "surface", "曲面",
        "曲面建模：平面／伸長／旋轉／掃出／疊層拉伸曲面，偏移、填補、延伸、縫合、修剪、加厚、曲面切除",
        _fa(
            "planar_surface", "extruded_surface", "revolved_surface", "swept_surface", "lofted_surface",
            "offset_surface", "fill_surface", "extend_surface", "knit_surface", "trim_surface", "thicken",
            "surface_cut", "delete_surface_faces", "delete_surface",
        ),
    ),
    ToolGroup(
        "direct_edit", "直接編輯與多實體",
        "直接編輯面（移動、偏移、刪除、取代）與實體（合併、分割、移動、刪除、匯入實體）",
        _fa(
            "move_face", "offset_face", "delete_face", "replace_face", "combine", "split_body", "move_body",
            "delete_body", "imported_body",
        ),
    ),
    ToolGroup(
        "advanced_features", "進階特徵",
        "螺紋（裝飾／模型化）、圓頂、包覆、分割線、縮放、彎曲、曲線驅動與草圖驅動排列",
        _fa(
            "cosmetic_thread", "thread", "dome", "wrap", "split_line", "scale", "flex", "curve_pattern",
            "sketch_pattern",
        ),
    ),
    ToolGroup(
        "weldment", "熔接件",
        "熔接件：sketch3d 3D 草圖 → structural_member 結構件；剖面庫、修剪／延伸、端蓋、角撐板、切割清單",
        _fa("sketch3d", "structural_member", "weld_trim", "end_cap", "gusset")
        | _names("weld_profile_list cutlist_get"),
    ),
    ToolGroup(
        "mold", "模具工具",
        "模具：縮水率 shrink → 分模線 parting_line → 關閉曲面 shut_off → 分模面 parting_surface → tooling_split 模仁分割",
        _fa("shrink", "parting_line", "shut_off", "parting_surface", "tooling_split"),
    ),
    ToolGroup(
        "configurations", "組態與設計表",
        "零件組態：config_add、config_set_value、config_activate；設計表 design_table_set／design_table_get",
        _names(
            "config_add config_rename config_delete config_activate config_set_value "
            "design_table_set design_table_get"
        ),
    ),
    ToolGroup(
        "part_misc", "零件雜項",
        "外觀（顏色、材質貼圖）、文件屬性與單位選項、基準顯示、特徵改型、結合參考與連接點／佈線點",
        _names(
            "part_appearance_set document_properties_get document_properties_set options_get options_set "
            "datum_visibility_set feature_retype mate_reference_add"
        )
        | _fa("cpoint", "rpoint", "mate_reference"),
    ),
    ToolGroup(
        "simulation", "模擬（靜應力）",
        "靜應力分析：sim_study_set 設定 → sim_fixture_add 固定 → sim_load_add 載重 → sim_run 求解 → sim_results／sim_report／sim_probe；頻率分析 sim_frequency",
        _names(
            "sim_study_get sim_study_set sim_fixture_add sim_load_add sim_remove sim_clear sim_run "
            "sim_results sim_report sim_frequency sim_probe"
        ),
    ),
)

_ASSEMBLY_GROUPS: tuple[ToolGroup, ...] = (
    ToolGroup(
        "asm_patterns", "零組件排列與鏡射",
        "線性／環狀／特徵驅動的零組件排列、鏡射零組件，以及排列的修改與刪除",
        _names(
            "component_pattern_linear component_pattern_circular component_pattern_feature component_mirror "
            "component_pattern_edit component_pattern_delete component_pattern_info"
        ),
    ),
    ToolGroup(
        "asm_features", "組合件特徵與曲線",
        "組合件切除與孔（穿過多個零組件）、組合件參考曲線",
        _names(
            "assembly_cut_add assembly_hole_add assembly_feature_edit assembly_feature_delete "
            "assembly_feature_suppress assembly_feature_info assembly_curve_add assembly_curve_from_edges "
            "assembly_curve_delete"
        ),
    ),
    ToolGroup(
        "asm_config", "組合件組態與顯示狀態",
        "組合件組態、顯示狀態、零組件組態、輕量化／還原、SpeedPak、可撓性子組合件、外部參考與結合參考",
        _names(
            "asm_config_list asm_config_add asm_config_activate asm_config_rename asm_config_delete asm_config_set "
            "display_state_list display_state_add display_state_activate display_state_rename "
            "display_state_delete display_state_set component_config_set component_config_list "
            "assembly_lightweight assembly_lightweight_info component_resolve component_flexible "
            "ext_ref_list ext_ref_update ext_ref_lock ext_ref_break ext_ref_add ext_ref_add_face speedpak_info speedpak_build speedpak_use "
            "mate_references_apply component_mate_references"
        ),
    ),
    ToolGroup(
        "asm_checks", "檢查與診斷",
        "間隙檢查 clearance_check、孔對齊檢查 hole_alignment_check、結合衝突診斷 mate_diagnose",
        _names("mate_diagnose clearance_check hole_alignment_check"),
    ),
    ToolGroup(
        "asm_routing", "電氣佈線",
        "佈線：route_create → wire_assign（或 wire_fromto_import）；經過點、電線規格庫、佈線資訊",
        _names(
            "route_create route_edit route_delete route_suppress route_add_via route_move_via "
            "route_remove_node wire_assign wire_edit wire_delete routing_settings wire_fromto_import "
            "routing_info component_routing_points wire_library_list"
        ),
    ),
    ToolGroup(
        "asm_explode", "爆炸視圖",
        "爆炸步驟（explode_step_*）、爆炸／收合與動畫",
        _names(
            "explode_step_add explode_step_edit explode_step_delete explode_step_reorder explode_toggle "
            "explode_animate explode_clear explode_info"
        ),
    ),
    ToolGroup(
        "asm_motion", "馬達與動作關鍵影格",
        "旋轉／線性馬達，以及動作時間軸的關鍵影格（motion_key_*）與插值設定",
        _names(
            "motor_add motor_edit motor_delete motion_get motion_key_add motion_key_edit motion_key_update "
            "motion_key_delete motion_settings_set"
        ),
    ),
    ToolGroup(
        "part_basic", "零件基本建模",
        "（組合件內）零件的建模工具：part_create、feature_add__* 常用特徵、feature_edit 等；通常應在零件視窗做",
        PART_CORE - _names("model_state more_tools"),
    ),
)

_DRAWING_GROUPS: tuple[ToolGroup, ...] = (
    ToolGroup(
        "drawing_views", "進階視圖",
        "輔助視圖、對齊剖面、局部剖視、斷裂視圖、視圖裁剪、展開圖／線束圖、視圖組態",
        _names(
            "view_auxiliary_add view_aligned_section_add view_broken_out_add view_broken_out_edit "
            "view_broken_out_delete view_break_add view_break_edit view_break_delete view_crop_set "
            "view_crop_clear flat_view_add harness_view_add view_configuration_set"
        ),
    ),
    ToolGroup(
        "drawing_symbols", "符號與公差",
        "表面粗糙度、幾何公差、基準符號、熔接符號、尺寸公差；尺寸重新吸附（dimension_reattach）",
        _names(
            "surface_finish_add gdt_add datum_add weld_symbol_add weld_symbol_edit dimension_tolerance_set "
            "dimension_reattach"
        ),
    ),
    ToolGroup(
        "drawing_tables", "表格與零件號球",
        "孔表、修訂表、一般表格（列／欄／儲存格）、切割清單表、BOM 欄位與儲存格、手動零件號球",
        _names(
            "hole_table_add hole_table_edit revision_table_add revision_row_add general_table_add "
            "table_cell_set table_row_add table_row_delete table_column_add table_column_delete "
            "cutlist_table_add table_edit table_delete bom_options_set bom_cell_set balloon_add "
            "balloon_edit balloon_delete"
        ),
    ),
    ToolGroup(
        "drawing_format", "圖頁格式、圖層與草圖",
        "圖頁格式（框線、文字、圖片）、自訂屬性、圖層、工程圖 2D 草圖圖元",
        _names(
            "sheet_format_apply sheet_format_clear sheet_format_list sheet_format_line_add "
            "sheet_format_text_add sheet_format_image_add sheet_format_item_edit sheet_format_item_delete "
            "drawing_property_set layer_add layer_edit layer_delete layer_assign drawing_sketch_add "
            "drawing_sketch_edit drawing_sketch_delete"
        ),
    ),
)


def group_definitions(mode: str) -> tuple[ToolGroup, ...]:
    """The on-demand groups of a document kind (``part``, ``assembly`` or ``drawing``).

    The groups are listed in the order the ``more_tools`` description shows them. An assembly
    document also offers the part-side groups: the tools exist, but a part is normally modelled
    in its own window.
    """
    if mode == "drawing":
        return _DRAWING_GROUPS
    if mode == "assembly":
        return _ASSEMBLY_GROUPS + _PART_GROUPS
    return _PART_GROUPS


def core_names(mode: str) -> frozenset[str]:
    if mode == "drawing":
        return DRAWING_CORE
    if mode == "assembly":
        return ASSEMBLY_CORE
    return PART_CORE


def classify(mode: str, name: str) -> str | None:
    """Group key of a tool in the given document kind; None for an always-offered (core) tool."""
    if name in core_names(mode):
        return None
    for group in group_definitions(mode):
        if name in group.members:
            return group.key
    return OTHER_GROUP
