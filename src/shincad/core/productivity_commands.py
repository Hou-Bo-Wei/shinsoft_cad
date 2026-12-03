"""Commands of 選項 and 檔案: 文件屬性 (units, dimension standard, grid), system options, 打包.

None of them changes geometry: the document properties and the options only change how numbers are shown and typed, so they
run as display-state commands (no rebuild, no undo entry).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from shincad.core import doc_props
from shincad.core.commands import CommandError, CommandRegistry, CommandSpec, DuplicateCommandError
from shincad.core.options import OptionsError, app_options
from shincad.core.packandgo import PackError, pack_and_go
from shincad.core.units import LENGTH_UNITS, MASS_UNITS, SYSTEMS, ANGLE_UNITS

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = ["register_commands"]

#: The system options the assistant may read and change (the shortcut, S-toolbar and gesture tables are for the dialogs).
OPTION_KEYS = (
    "background_bottom", "background_top", "background_gradient", "hover_color", "select_color", "view_animation",
    "view_animation_ms", "assembly_right_drag", "grid_visible", "grid_snap", "grid_spacing", "autosave_enabled", "autosave_minutes", "recent_max",
    "default_open_folder", "default_save_folder",
)


def _properties_data(document: "Document") -> dict:
    props = doc_props.get_properties(document)
    data = props.to_dict()
    data["units"]["description"] = props.units.description
    return data


def _cmd_document_properties_get(document: "Document", params: dict) -> dict:
    return _properties_data(document)


def _cmd_document_properties_set(document: "Document", params: dict) -> dict:
    changes = {k: params[k] for k in ("units", "standard", "grid") if isinstance(params.get(k), dict)}
    if not changes:
        raise CommandError("請至少給 units、standard 或 grid 其中一項")
    try:
        updated = doc_props.apply_changes(doc_props.get_properties(document), changes)
    except ValueError as exc:
        raise CommandError(str(exc)) from None
    doc_props.set_properties(document, updated)
    return _properties_data(document)


def _options_data() -> dict:
    options = app_options().options.to_dict()
    return {key: options[key] for key in OPTION_KEYS}


def _cmd_options_get(document: "Document", params: dict) -> dict:
    return _options_data()


def _cmd_options_set(document: "Document", params: dict) -> dict:
    changes = {k: v for k, v in params.items() if k in OPTION_KEYS}
    if not changes:
        raise CommandError(f"請至少給一個選項（{'、'.join(OPTION_KEYS)}）")
    try:
        app_options().apply(changes)
    except OptionsError as exc:
        raise CommandError(str(exc)) from None
    return _options_data()


def _cmd_pack_and_go(document: "Document", params: dict) -> dict:
    try:
        result = pack_and_go(params["source"], params["destination"], as_zip=bool(params.get("zip", False)))
    except PackError as exc:
        raise CommandError(str(exc)) from None
    return {
        "destination": str(result.destination),
        "files": [str(copy.name) for _src, copy in result.files],
        "missing": list(result.missing),
        "zip": result.zip_path is not None,
    }


_UNIT_PROPERTIES = {
    "system": {"type": "string", "enum": [*SYSTEMS, "自訂"], "description": "單位系統預設：MMGS 毫米公克秒、CGS 公分公克秒、MKS 公尺公斤秒、IPS 英吋磅秒；改單位會自動變成「自訂」"},
    "length": {"type": "string", "enum": list(LENGTH_UNITS), "description": "長度單位"},
    "angle": {"type": "string", "enum": list(ANGLE_UNITS), "description": "角度單位（deg 度、rad 弧度）"},
    "mass": {"type": "string", "enum": list(MASS_UNITS), "description": "質量單位"},
    "length_decimals": {"type": "integer", "minimum": 0, "maximum": 8, "description": "長度顯示的小數位數"},
    "angle_decimals": {"type": "integer", "minimum": 0, "maximum": 8, "description": "角度顯示的小數位數"},
    "mass_decimals": {"type": "integer", "minimum": 0, "maximum": 8, "description": "質量顯示的小數位數"},
}


def _specs() -> list[CommandSpec]:
    return [
        CommandSpec(
            name="document_properties_get",
            description=(
                "讀出文件屬性：單位系統（長度／角度／質量單位與小數位數）、尺寸標準（ISO／ANSI／CNS 的箭頭樣式、文字高度、公差顯示）、"
                "網格與鎖點預設。注意：模型內部永遠是 mm；單位只影響畫面顯示與輸入。只讀。"
            ),
            label="讀取文件屬性",
            schema={"type": "object", "properties": {}},
            handler=_cmd_document_properties_get,
            view_only=True,
        ),
        CommandSpec(
            name="document_properties_set",
            description=(
                "設定文件屬性（隨檔案存檔，不影響幾何）。units：單位系統與單位（改成 IPS 後使用者輸入的數字就是英吋；內部仍是 mm）；"
                "standard：尺寸標準 name=ISO／ANSI／CNS（換標準會套用該標準的預設箭頭與文字高度，其他欄位再覆蓋）、arrow_style、text_height（mm）、"
                "tolerance_display；grid：visible、snap、spacing（mm）。只需給要改的欄位。"
            ),
            label="設定文件屬性",
            schema={
                "type": "object",
                "properties": {
                    "units": {"type": "object", "description": "單位設定", "properties": _UNIT_PROPERTIES},
                    "standard": {
                        "type": "object",
                        "description": "尺寸標準",
                        "properties": {
                            "name": {"type": "string", "enum": list(doc_props.STANDARDS), "description": "ISO、ANSI 或 CNS"},
                            "arrow_style": {"type": "string", "enum": list(doc_props.ARROW_STYLES), "description": "箭頭樣式：filled 實心、open 開放、closed 封閉空心、slash 斜線、dot 圓點"},
                            "text_height": {"type": "number", "description": "尺寸文字高度（mm，0.5～50）"},
                            "tolerance_display": {"type": "string", "enum": list(doc_props.TOLERANCE_DISPLAYS), "description": "公差顯示：auto 依各尺寸自己的設定、hidden 不顯示公差、bilateral 雙向（上下偏差疊在數字旁）、limit 極限（上下限兩個數字）"},
                        },
                    },
                    "grid": {
                        "type": "object",
                        "description": "草圖網格與鎖點預設",
                        "properties": {
                            "visible": {"type": "boolean", "description": "是否顯示網格"},
                            "snap": {"type": "boolean", "description": "是否吸附到網格"},
                            "spacing": {"type": "number", "description": "網格間距（mm）"},
                        },
                    },
                },
            },
            handler=_cmd_document_properties_set,
            view_only=True,
        ),
        CommandSpec(
            name="options_get",
            description="讀出系統選項（背景顏色、選取／高亮顏色、檢視動畫、網格預設、自動儲存間隔、最近檔案數、預設資料夾）。只讀。",
            label="讀取系統選項",
            schema={"type": "object", "properties": {}},
            handler=_cmd_options_get,
            view_only=True,
        ),
        CommandSpec(
            name="options_set",
            description="修改系統選項（套用到所有視窗並存檔）。顏色用 #RRGGBB；只需給要改的項目。",
            label="設定系統選項",
            schema={
                "type": "object",
                "properties": {
                    "background_bottom": {"type": "string", "description": "圖形區背景下方顏色 #RRGGBB"},
                    "background_top": {"type": "string", "description": "圖形區背景上方顏色 #RRGGBB（漸層時）"},
                    "background_gradient": {"type": "boolean", "description": "背景是否漸層（否＝單色，用 background_bottom）"},
                    "hover_color": {"type": "string", "description": "游標下的高亮顏色 #RRGGBB"},
                    "select_color": {"type": "string", "description": "選取的高亮顏色 #RRGGBB"},
                    "view_animation": {"type": "boolean", "description": "切換視角時是否用動畫"},
                    "view_animation_ms": {"type": "integer", "minimum": 50, "maximum": 2000, "description": "視角動畫時間（毫秒，越小越快）"},
                    "assembly_right_drag": {
                        "type": "string", "enum": ["rotate_component", "rotate_view", "gesture"],
                        "description": "組合件右鍵拖曳：rotate_component=旋轉零組件（空白處旋轉視角，預設）、rotate_view=旋轉視角、gesture=滑鼠手勢",
                    },
                    "grid_visible": {"type": "boolean", "description": "新草圖預設顯示網格"},
                    "grid_snap": {"type": "boolean", "description": "新草圖預設吸附網格"},
                    "grid_spacing": {"type": "number", "description": "新草圖預設網格間距（mm）"},
                    "autosave_enabled": {"type": "boolean", "description": "是否自動儲存（當機復原用）"},
                    "autosave_minutes": {"type": "integer", "minimum": 1, "maximum": 240, "description": "自動儲存間隔（分鐘）"},
                    "recent_max": {"type": "integer", "minimum": 0, "maximum": 50, "description": "最近開啟檔案的保留數量"},
                    "default_open_folder": {"type": "string", "description": "開啟檔案對話框的預設資料夾（空白＝系統預設）"},
                    "default_save_folder": {"type": "string", "description": "另存新檔對話框的預設資料夾（空白＝系統預設）"},
                },
            },
            handler=_cmd_options_set,
            view_only=True,
        ),
        CommandSpec(
            name="pack_and_go",
            description=(
                "打包：把組合件（.shasm）或工程圖（.shdrw）連同它參照的所有零件、子組合件、模型檔複製到一個資料夾（或壓縮成 zip），"
                "並把檔案之間的相對路徑改成指向複本。參數 source（要打包的檔案）、destination（資料夾，或 zip 檔名）、zip（true＝輸出 zip）。"
                "找不到的參照會列在回傳的 missing。"
            ),
            label="打包",
            schema={
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": "要打包的 .shasm／.shdrw／.shcad 檔完整路徑"},
                    "destination": {"type": "string", "description": "目的資料夾（zip=true 時是 zip 檔路徑）"},
                    "zip": {"type": "boolean", "description": "輸出成 zip（預設 false＝資料夾）", "default": False},
                },
                "required": ["source", "destination"],
            },
            handler=_cmd_pack_and_go,
            touches_files=True,
            view_only=True,
        ),
    ]


def register_commands(registry: CommandRegistry) -> None:
    for spec in _specs():
        try:
            registry.register(spec)
        except DuplicateCommandError:
            pass
