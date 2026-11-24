# 技術債清單（低優先，之後找一個清理任務一次處理）

來源是各任務審核留下的低嚴重度項目。處理完請劃掉。

## M0
- `gui/main_window.py` 反向依賴 `shincad.app`（`show_demo_box`），應移到 `gui/scene.py`。
- 少數函式缺型別標註（`main_window.py` 的 `menu`/`slot`、`viewport.py`/`scene.py` 的 `shape` 等），QMessageBox 在函式內才 import。
- `tests/gui/test_scene.py` 中央像素與背景逐位元比較太脆弱（換 GPU 可能偶發失敗），改成區塊平均差。
- `tests/gui/test_main_window.py`：`calls` 在 lambda 之後才定義；選單測試應用 `act.trigger()`。
- `Scene.render_to_png` 會把 renderer 加到暫時視窗，若對已掛在 `ViewportWidget` 的 Scene 呼叫會搶走 renderer。
- `make_box` 的 `isValid()` 檢查（待 1-2 複審確認）。
- pytest 偶爾印 `Windows fatal exception: code 0x8001010d`（Qt/COM 雜訊，退出碼 0）。
- exe 839 MB：CadQuery 會連帶載入 casadi/numba/llvmlite/scipy/nlopt；M1 完成後評估改直接用 OCP 或擋掉。

## M1-1（params / schema）
- `schema.py`：關鍵字值型別錯誤（`enum: 5`、`required: 5`、`properties: 5`、`minLength: "x"`、`minItems: None`、`type: [["number"]]`）會漏出 `TypeError`，應逐一檢查並丟 `SchemaError`（含 path）。
- `params.py`：`set()/__init__/from_dict` 沒攔截 `RecursionError`（只有 evaluate 有）；深度上限 64 與加入順序相關（evaluate_all 與 evaluate 結果可能不一致）；`_FUNCTION_NAMES` 未使用、`starred_args` 死碼、`round` 特例繞過 `_FUNCTIONS`；`True/None/if/lambda` 可當參數名卻永遠無法引用（用 `keyword.iskeyword` 拒絕）。
- 測試缺口：`RecursionError` 攔截專屬測試、「每個參數只解析一次」的計數式測試（取代會卡死的計時測試）、運算式長度 500/501 邊界。
