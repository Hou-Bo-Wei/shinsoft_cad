"""UI operations a demo can run: what the user does in the window, by name (no Qt).

A demo action ``ui("sketch_begin", plane="top")`` calls ``host.run_ui("sketch_begin", {"plane": "top"})``. Both hosts (the
real window and the headless stand-in) implement every operation listed here with the same effect, so a lesson that
passes the headless end-to-end test also runs in the window. To add an operation: register it here, implement it in
``tutorials/headless.py`` (``op_<name>``) and in ``gui/tutorial_host.py`` (``op_<name>``); the tests compare the lists.
"""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["UI_OPS", "UiOp", "validate_ui_params"]


@dataclass(frozen=True)
class UiOp:
    name: str
    doc: str
    #: Parameter name -> short description. A name ending in ``?`` is optional.
    params: dict[str, str] = field(default_factory=dict)
    #: Groups of parameter names of which exactly one must be given (``select``, ``sketch_begin``).
    one_of: tuple[tuple[str, ...], ...] = ()


def _op(name: str, doc: str, params: dict[str, str] | None = None, one_of: tuple[tuple[str, ...], ...] = ()) -> UiOp:
    return UiOp(name, doc, params or {}, one_of)


_OPS = [
    _op(
        "select", "選取：基準面、面、邊或特徵（等於在特徵管理員或圖形區點選）；clear=true 清除選取。",
        {"plane?": "top|front|right", "face?": "面選取器（kernel.selectors 規格）", "edges?": "邊選取器清單",
         "feature?": "特徵 id（可用 ${變數}）", "clear?": "true"},
        one_of=(("plane", "face", "edges", "feature", "clear"),),
    ),
    _op(
        "sketch_begin", "開始草圖：在基準面（plane）或實體的平面（face，選取器）上。等於選好平面後按「草圖」。",
        {"plane?": "top|front|right", "face?": "面選取器"}, one_of=(("plane", "face"),),
    ),
    _op(
        "sketch_add", "在開啟的草圖畫一個圖元。entity: center_rectangle {width,height}（中心在原點）、"
        "rectangle {corner1,corner2}、line {p1,p2}、circle {center,radius}（center 為 [0,0] 時圓心就是草圖原點）。",
        {"entity": "圖元種類", "width?": "mm", "height?": "mm", "corner1?": "[x,y]", "corner2?": "[x,y]",
         "p1?": "[x,y]", "p2?": "[x,y]", "center?": "[x,y]", "radius?": "mm"},
    ),
    _op(
        "sketch_dimension", "在開啟的草圖標註尺寸（智慧型尺寸）。type: length {line, value}（直線長度；line＝第幾條非建構線，從 0 起）、"
        "diameter {circle, value}、radius {circle, value}、hdistance/vdistance/distance {points:[i,j], value}、angle {lines:[i,j], value}。",
        {"type": "尺寸種類", "value": "mm 或度", "line?": "整數", "circle?": "整數", "points?": "[i,j]", "lines?": "[i,j]"},
    ),
    _op("sketch_exit", "結束草圖並儲存（按確認 ✓）。"),
    _op("sketch_cancel", "放棄目前的草圖。"),
    _op(
        "form_open", "打開特徵的屬性管理員表單：按指令按鈕（action id，例如 extrude_boss、extrude_cut、fillet）。",
        {"action": "指令按鈕的 action id"},
    ),
    _op("form_set", "填表單欄位：values 是 {欄位: 值}（欄位名稱就是特徵型別的參數名稱）。", {"values": "{欄位: 值}"}),
    _op("form_apply", "按表單的 ✓ 確定。"),
    _op("form_cancel", "按表單的 ✗ 取消。"),
    _op("open_panel", "打開結果面板：mass_properties（質量屬性）、measure（量測）；組合件另有 mate、explode、motion、interference、clearance。", {"id": "面板代號"}),
    _op("close_panel", "關閉結果面板。", {"id": "面板代號"}),
    _op("set_tab", "切換 CommandManager 分頁。", {"name": "分頁名稱，例如 特徵"}),
    _op("select_faces", "組合件：選取零組件的面（等於在圖形區點選）；已選的會被取代。", {"faces": "[[零組件 id, 面編號], ...]"}),
    _op("fit_view", "縮放至適當大小（按 F）：讓全部零件或模型都進入 3D 視圖。"),
    _op("save", "把文件存到課程的工作資料夾（不跳檔案對話框）。", {"name": "檔名（不含副檔名）"}),
    _op("drawing_export", "工程圖匯出：把圖紙匯出成 PDF 或 DXF 到課程的工作資料夾（不跳檔案對話框）。",
        {"kind": "pdf 或 dxf", "name": "檔名（不含副檔名）"}),
]

UI_OPS: dict[str, UiOp] = {op.name: op for op in _OPS}

from shincad.tutorials.part_ops import PART_OPS as _PART_OPS  # noqa: E402  (sketch drawing / relations / edits of the part lessons)

UI_OPS.update({name: UiOp(name, doc, params, one_of) for name, doc, params, one_of in _PART_OPS})


def validate_ui_params(name: str, params: dict) -> list[str]:
    """Problems with the parameters of UI operation ``name`` (empty list: fine)."""
    op = UI_OPS.get(name)
    if op is None:
        return [f"沒有 UI 操作 {name!r}；可用：{'、'.join(UI_OPS)}"]
    known = {key.rstrip("?"): key.endswith("?") for key in op.params}
    problems = [f"UI 操作 {name!r} 沒有參數 {key!r}；可用：{'、'.join(known)}" for key in params if key not in known]
    problems += [f"UI 操作 {name!r} 缺少參數 {key!r}" for key, optional in known.items() if not optional and key not in params]
    for group in op.one_of:
        given = [key for key in group if key in params]
        if len(given) != 1:
            problems.append(f"UI 操作 {name!r} 要在 {'、'.join(group)} 之中剛好給一個")
    return problems
