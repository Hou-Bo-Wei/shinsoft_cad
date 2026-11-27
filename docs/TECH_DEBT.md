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

## M2-4v（3D 視圖取景與裁切，獨立審核發現的既有問題）
- `Scene.render_to_png` 不會依輸出尺寸重新取景（直式匯出時水平方向超出畫面：600×800 的 NDC 約 1.17，400×900 約 1.98）。裁切範圍已改為依輸出尺寸重算、匯出後還原。
- 對已掛在視窗上的 Scene 呼叫 `render_to_png` 之後，renderer 失去視窗，再繪製原視窗會當機（access violation；M0 條目「搶走 renderer」的加重版；做匯出圖片或 VLM 截圖前必修）。
- 裁切取捨（接受）：模型在相機前方時，near 下限是「far 的 1%」與「模型最近深度」取小者，因此比 far 的 1% 更貼近相機、且比模型更近的基準物件會被裁掉。
- 相機在模型包圍盒外、但盒面比 far 的 0.1% 更近時，near 跟著盒面走，深度精度下降，隱藏邊或面會透出。凹形零件的盒面附近可能沒有實際幾何也會觸發：100 mm 的 L 形件、相機在盒面外 0.01 mm 俯視，800×600 約 1,200 px 錯誤（距離 0.1 mm 時為 0）。若要修，需在「模型永不裁切」與深度精度之間重新取捨。
- 相機在模型包圍盒內（含邊界）時，比 far 的 0.1% 更近的表面仍會被裁掉（下限與 VTK 內建相同）。
- `reset_clipping_range` 每次滑鼠移動都執行；大量包圍盒跨越視錐側面且無法略過時仍逐一做多邊形裁切，刻意構造的最壞情況 500 個約 43 ms、2000 個約 148 ms（一般排列 2000 個約 7 ms）。

## M1-1（params / schema）
- `schema.py`：關鍵字值型別錯誤（`enum: 5`、`required: 5`、`properties: 5`、`minLength: "x"`、`minItems: None`、`type: [["number"]]`）會漏出 `TypeError`，應逐一檢查並丟 `SchemaError`（含 path）。
- `params.py`：`set()/__init__/from_dict` 沒攔截 `RecursionError`（只有 evaluate 有）；深度上限 64 與加入順序相關（evaluate_all 與 evaluate 結果可能不一致）；`_FUNCTION_NAMES` 未使用、`starred_args` 死碼、`round` 特例繞過 `_FUNCTIONS`；`True/None/if/lambda` 可當參數名卻永遠無法引用（用 `keyword.iskeyword` 拒絕）。
- 測試缺口：`RecursionError` 攔截專屬測試、「每個參數只解析一次」的計數式測試（取代會卡死的計時測試）、運算式長度 500/501 邊界。

## M1-2（kernel 布林/基本體、feature 註冊表）
- `kernel/booleans.py`：碎片相對門檻（1e-9 × 最大 Solid 體積）會悄悄丟掉遠小於大實體的真實分離實體；總體積 ≤ 1e-9 mm³ 的有效結果會被誤報「結果為空」。皆為極端情況，規格允許。
- `core/features.py:140`：`BuildContext._coerce` 的 `FeatureError` 訊息仍是英文。
- 測試缺口：feature 層位置範圍只測 box 的 x、cylinder 的 z（其餘軸未測）；sphere 缺 `±1e6` 邊界與 `1.0000001e6`；feature 層尺寸 1e-7/1e7/1e300 只測 box `dx`、cylinder `radius`；`booleans.py` 「碎片全被濾掉 → KernelError」分支無測試。
- 測試品質：`test_feature_types.py:229`、`test_features.py:134` 的 `pytest.raises` 缺 `match`；`test_filtered_compound_marked_invalid_raises` 與 `test_filter_invalid_compound_via_cut_raises`、`test_fuse_with_sliver_solid_keeps_one_solid` 與 `test_tiny_sliver_solid_is_dropped_after_cut` 近似重複；`test_absolute_volume_floor_drops_1e12_sliver` 名稱與實際碎片體積（1.25e-10）不符。

## M2-2（相機 / 互動）
- `gui/camera.py`：`zoom_at` docstring 有排版殘留 `(    no error)`；orbit 沒有極點夾限（連續拖曳會翻過極點，ViewUp 仍正常，是否要夾限待 UX 決定）；Qt 高 DPI 下 `on_left_click`/`on_right_click` 給的是裝置像素，之後做拾取時要換算。
- 燈光：軸向對齊的面在預設燈光下顏色幾乎相同（頂面/前面/右面對比低），M2 收尾時調整燈光或加輕微面向著色。

## M1-3（Document / Part）
- `core/document.py`：`remove_part` 沒有先補計數器（規格 C5 要求；目前只有 `new_id`/`to_dict` 會補）；`Part` 沒有 Document 參考，直接 `insert_feature(Feature("f7"))` 後在沒呼叫任何 Document 方法前就 `remove_feature`，之後 `new_id` 會回到 `f7`（設計限制）。
- 測試缺口：沒有測 `to_dict` 內的補計數器（只做 `add_part` + `insert_feature(Feature("f7"))` 後直接 `to_dict()`，斷言 `counters["f"] == 7`）。
- 測試瑕疵：`test_document.py:461` 的 `doc2.parts == [doc2.parts[0]]` 恆真；`test_rebuild.py:245` 的 `counting_build` 沒有計數；`test_rebuild.py:113` 的 `"切除" in … or "cut" in …` 偏鬆。

## M1-4（指令 / Session）
- 每個指令對整棵樹重建兩次（handler 內 `part.rebuild()` 加 Session 的 `rebuild_all()`），依規格所致；大型零件（30 ms/步）時再優化。
- `Session.execute` 的 schema 驗證訊息夾帶英文原因（`SchemaError` 來自 `core/schema.py`）；`CommandResult.to_dict()` 不檢查 `data` 可否 JSON 序列化。
- `end_group` 忘記呼叫時沒有自動重設手段（已提供 `in_group`/`abort_group`，GUI/LLM 層要記得在例外時呼叫）。

## M2-4a（網格 / 拓撲）
- `tessellate_faces` 會對傳入形狀執行 `BRepTools.Clean_s`（清掉既有網格再重建，避免容差被快取忽略）；呼叫端若依賴形狀上既有的三角化要注意。
- 測試把三角形數寫死（`[124, 2162]`、1260 等），換 OCCT 版本可能需要更新；退化三角形門檻 5e-13 與 1e-12 的差別在真實網格測不出來（需要合成三角形）。
- 球極點法向用「兩個一階偏導叉積 < 1e-9 視為奇異點，走鄰接面法向修復」處理；其他奇異曲面（圓錐頂點、圓環退化點）已測，但沒有窮舉所有曲面型態。

## M1-5（.shcad 存讀檔 / 匯出）
- 讀檔含重建：50 零件 × 10 特徵約 6 秒，幾乎都是重建時間（IO 約 20 ms）；大型文件時考慮背景載入或快取形狀。
- STEP 寫出狀態檢查只以 fake writer 驗證（真 OCC 寫出失敗難以重現）。
- `test_kernel_must_not_import_core` 只檢查絕對 import，沒涵蓋相對 import（`from ..core import ...`）。
- `fileio` 的 `NotImplementedError` 轉換與 `RuntimeError` 等價（子類別），無法以測試區分，僅作文件用途。
- 暫存檔放在目標同資料夾（為了原子 `os.replace`）；唯讀目錄會得到 `FileFormatError`/`ExportError`，不會退回系統暫存。

## M3-1（草圖模型 `sketch/{model,plane,profiles}.py`）
- 突變測試殘留：model/plane 存活 `M21`/`M46`/`M47`/`M50`/`L06`，另有「`new_id` 忽略撞號」的手動突變存活（防禦性檢查，目前接受）。
- profiles 存活 18 個（`P01`/`P11`/`P14`/`P19`–`P25`/`P29`/`P31`/`P45`–`P47`/`P50`/`P75`/`P76`），多為等價或防禦性分支。

## M3-2（草圖求解器 `sketch/solver.py`）
已知限制（同模組 docstring 的 Known limitations），M3-3 草圖 UI 要配合：
- 重複求解不具冪等性：含 `point_on(point, line)` 或線–曲線相切時，每次 `apply=True` 未被拖曳的幾何會緩慢漂移（約線長 0.5%／次），UI 要避免無變更的重解。
- 拖曳點是硬釘：目標不可行時整體回 `inconsistent`，不會給最接近的可行位置。
- `did_not_converge`／`over_constrained` 的 `conflicting` 可能為空或不穩定。
- 弧半徑是自由變數；要固定大小需加 radius/diameter 限制。

測試缺口（突變存活，低風險）：
- `_read_solution` 的點座標非有限值檢查：現有測試的草圖含圓，被半徑檢查擋下；需要只有點／線的草圖。
- `Sketch.set_geometry` 的半徑有限值／正值檢查：後面的 `Circle.__post_init__` 也會擋，差別只在原子性；需要「同時傳 points 與無效 radii，斷言草圖完全不變」。
- 等價突變（不需處理）：`ARC_LINE_TANGENT` 的第二個端點旗標核心不使用（2026-11-26 實測四種組合結果相同）；相切限制對 point 簽名的提前返回。

## M4-0（幾何選取器 `kernel/selectors.py`）
- 突變測試（149 個）殘留存活 23 個，多為容差等級的細節，行為已由 539 個測試、約 6 萬次 fuzz 與新舊版 2500 組等價比對支撐：
  `normal`/`axis_parallel`/`side` 預設 `angle_tol` 放寬 10 倍或縮小到 0.1° 沒有測試失敗（`g07`/`g11`/`g14`/`y02`）；`side` 與 `extreme` 的並列容差（`i06`/`i10`/`y08`）；`near` 在 dist=0 時的容差下限（`y03`）；邊的 `in_box` 永遠不命中（`h10`）與 `_in_range` 上界容差（`h12`）；`index` 差一（`j03`）；`on_face` 改 AND 語意（`j05`）；`pick.nth` 接受 bool（`k04`）；`between_faces` 深度防護（`l04`）；`in_box.max`、`between_faces` 元素型別、面選取器接受 `on_face` 的驗證（`m10`/`m12`/`m13`）；`face_edges`/`edge_by_index` 快取（`f05`/`f06`）。`d02`/`m16`/`y07` 為等價突變。
- 另有 21 個突變因 fix2a 改了程式碼而找不到錨點，未重新評估。
- 同一個 dict 重複引用（DAG）靠節點預算 10000 防護；純 JSON 輸入不會遇到。

## M5-1（LLM 用戶端 `llm/client.py`）
獨立審核（Sonnet）驗證過、尚未修的 low 項目（medium 的 `list_models` 外洩內部重試訊號、`error.code` 的 `ValueError`、`Transfer-Encoding: gzip, chunked` 已修）：
- 伺服器用 JSON 跳脫形式（`\/`、`/`）回顯 API key，且欄位不是 `error.message`/`message`（例如 FastAPI 的 `detail`）時，`_key_forms` 沒涵蓋，key 會出現在例外訊息。修法：補 `json.dumps(key)` 形式，或 fallback 先 `json.loads` 再遮蔽字串。
- `base_url` 內含帳密（userinfo）：`to_dict()`／`save_config(include_key=False)` 會把它寫進檔案，client 實際請求又靜默丟掉；`urlsplit` 的 NFKC 驗證失敗訊息會帶整個 netloc。修法：驗證時直接拒絕含 userinfo 的 URL，訊息用固定文字。
- 串流 tool call 以 `index` 合併：多個 call 全用 `index:0` 但 id 不同時只剩第一個。修法：同 index 收到不同的非空新 id 視為新 call（尚未確認目標伺服器 LiteLLM + GLM 會不會這樣送）。
- chunk 大小行沒有長度上限（25 MiB 無換行垃圾會全部緩衝）；大小行接受 `5_b`、`+5b`、`0x5b`。
- 取消發生在 DNS 階段時，helper 執行緒之後仍會連線（短命連線，`ResourceWarning`）。
- 連線後 `settimeout(0.05)` 也套用在送出 payload：Linux 上大 payload 遇到慢伺服器會誤報逾時（Windows 不受影響）；5-4 要送截圖給 VLM 或跨平台打包前要處理。
- 非串流 `chat()` 收到 204 要等滿 `timeout_read`；`stream()` 的未知參數延遲到第一次 `next()` 才丟 `TypeError`；非串流接受 `finish_reason == "tool_calls"` 卻沒有 tool_calls（串流會拒絕）。
- SSE：單獨 CR 結尾的行、多行 `data:` 事件不合併（OpenAI/LiteLLM 實務上不會送）。
- 測試缺口：HTTPS 成功路徑、JSON 訊息／串流錯誤路徑的「先遮蔽再截斷」、`_chunked_chunks` 結尾 CRLF 檢查、`quote(key)` 與非 ASCII 金鑰。

## 布林檢查與 AI 助理收尾（2026-11-27）
- `kernel/booleans.py` 的結果檢查（體積恆等式 + 兩個重疊量估計 + 未清理／fuzzy 重試）與 `kernel/volume.py` 的自適應體積量測合計約 600 行，行為有測試支撐但偏複雜；若之後要簡化，要先確認 `Shape.Volume()` 在 B-spline 修剪面上的 1e-3 誤差仍存在（`tests/kernel/test_volume.py`）。`extrude._check_union_bounds` 只檢查上下界，沒有逐一比對。
- 助理請求失敗／取消時，已套用的變更刻意保留（同一個 undo 步驟，可一次復原）；沒有「失敗即自動復原整個請求」的選項，若產品要這種行為需新增並讓 GUI 提示。
- `bounded_state_text` 超長時只是丟掉特徵參數、再硬截字串（不保證仍是合法 JSON）；500+ 特徵的文件需要更好的分頁摘要。
- 助理的錯誤訊息遮蔽只處理 Anthropic 形式的 key 與已註冊的金鑰；其他供應商的 key 格式（本地 LiteLLM）不會被遮蔽。
