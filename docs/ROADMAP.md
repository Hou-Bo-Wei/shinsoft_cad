# ShinCAD 開發路線圖

目標：對標 SolidWorks 的基本功能 —— 零件（參數化草圖＋特徵樹）、組合件（配合＋運動模擬）、工程圖；
可輸出 STL / STEP / OBJ / DXF / PDF；內建對話助手（本地 LLM）用自然語言協助建模；最後打包成 Windows .exe。

## 已定案的技術路線
| 項目 | 選擇 |
|---|---|
| 語言/環境 | Python 3.11（本機現有）、專案內 `.venv` |
| 介面 | PySide6（Qt6），介面文字 zh-TW |
| 實體核心 | OpenCASCADE（`cadquery-ocp` 7.9，經 CadQuery 2.8 的 Shape API 包裝） |
| 3D 視窗 | VTK 9.6（`QVTKRenderWindowInteractor`） |
| 草圖約束 / 組合件配合求解 | `python-solvespace` 3.0.8 |
| 工程圖輸出 | `ezdxf`（DXF）、Qt PDF |
| 打包 | PyInstaller，資料夾版 + 啟動 `ShinCAD.exe` |
| LLM | OpenAI 相容 API（LiteLLM），tool-calling；金鑰不進 exe，讀環境變數 `LITELLM_API_KEY` 或設定檔 |
| 單位/座標 | mm、Z 軸朝上；上視=XY、前視=XZ、右視=YZ |
| 專案檔 | `.shcad`（zip 內 JSON，含版本號） |

## 架構（分層，core 不可依賴 Qt）
```
src/shincad/
  core/      文件、指令(Command)、undo/redo、特徵樹、參數表、存讀檔
  kernel/    OCC 包裝：拉伸/旋轉/布林/圓角/匯出入、tessellation
  sketch/    草圖模型、SolveSpace 約束求解、輪廓偵測
  assembly/  元件、配合、運動驅動、干涉檢查
  drawing/   HLR 視圖投影、圖紙、尺寸、DXF/PDF 輸出
  llm/       API client、tool schema（由 Command 自動產生）、agent 迴圈
  gui/       PySide6 + VTK（主視窗、特徵樹、屬性、草圖編輯器、對話面板）
tests/       pytest（core/kernel/sketch/assembly/drawing/llm 全可無頭測）
packaging/   shincad.spec、build.ps1
```
關鍵設計：**所有使用者動作（按鈕、LLM）都走同一套 Command**（有名稱、參數 JSON Schema、execute/undo）。
LLM 的 tools 由 Command registry 自動產生，因此 LLM 的操作會進特徵樹、可 undo、可預覽。

## 驗收方式
- 每個任務：本地 LLM 實作 → 自己跑 pytest → Sonnet 5.5 子代理審核 → Claude 驗收（跑測試、跑 `--selftest`、看截圖）。
- GUI 以 `QT_QPA_PLATFORM=offscreen` + VTK 離屏截圖做自動檢查；每個里程碑結束我會實際開視窗看畫面。

## 里程碑

### M0 骨架與打包風險驗證（先把最大的未知數排除）
- 0-1 venv、requirements、套件骨架、pytest；smoke test：用 CadQuery 做方塊 → 輸出 STL/STEP → 讀回驗體積
- 0-2 PySide6 主視窗空殼（選單/狀態列/停靠面板）+ VTK 視窗顯示一個 OCC 方塊
- 0-3 PyInstaller spec + build.ps1，打出資料夾版 exe；`ShinCAD.exe --selftest`（建方塊→tessellate→匯出 STL→退出碼 0）
- 通過條件：exe 能啟動並顯示 3D 方塊。若 CadQuery 依賴（numba/casadi 等）讓打包失控，改為直接用 OCP。

### M1 核心：文件、指令、特徵樹（純無頭，不碰 GUI）
- 1-1 Command registry + UndoStack + Document/Part 基礎
- 1-2 `.shcad` 存讀檔（含版本號，向前相容）
- 1-3 特徵樹重建引擎：依序重建、失敗特徵標記但不拖垮後面、抑制、回溯棒
- 1-4 匯出 STL（二進位/ASCII、公差）、STEP、OBJ；匯入 STEP
- 1-5 參數/方程式表（命名變數，特徵尺寸可引用）

### M2 視窗與基本互動
- 2-1 OCC→網格→VTK：著色＋邊線顯示
- 2-2 相機（中鍵旋轉/Ctrl+中鍵平移/滾輪縮放，仿 SolidWorks）、標準視圖、視圖立方體、適合視窗
- 2-3 原點、基準面、座標軸
- 2-4 面/邊/點選取與高亮
- 2-5 特徵樹面板、屬性面板（右鍵：編輯/抑制/刪除/重新命名）
- 2-6 檔案選單串接（新建/開啟/儲存/匯出）、undo/redo

### M3 草圖
- 3-1 草圖模型（點/線/圓/弧/矩形/多段線/建構線）→ OCC wire/face、閉合輪廓與內孔偵測
- 3-2 SolveSpace 約束求解封裝：重合/水平/垂直/平行/垂直相交/相切/相等/對稱/距離/角度/半徑/固定；自由度與衝突回報
- 3-3 草圖編輯器 UI：正視草圖平面、繪製工具、吸附、拖曳、約束工具列、智慧尺寸、完全定義顏色提示
- 3-4 修剪/延伸/偏移/鏡射/2D 圓角
- 3-5 在實體面上開草圖

### M4 特徵
- 4-1 拉伸（凸起/切除；盲孔/貫穿/雙向/對稱；薄壁）
- 4-2 旋轉（凸起/切除）
- 4-3 圓角、倒角
- 4-4 孔（簡易/沉頭）、薄殼、拔模
- 4-5 線性/圓形陣列、鏡射
- 4-6 掃掠、放樣（基礎）
- 4-7 參考基準面/軸；尺寸引用方程式的 UI

### M5 LLM 對話助手（你的主要目標，M4 做到一半就會開始）
- 5-1 LLM client：OpenAI 相容、串流、tool-calling、逾時/錯誤處理、設定（網址/模型/金鑰）
- 5-2 Command → tool schema 自動產生；語意選取器（「最上面的面」「所有垂直邊」）
- 5-3 Agent 迴圈：系統提示、模型狀態摘要（特徵樹 JSON/包圍盒/體積）、工具結果回饋、步數上限、一次對話＝一個 undo 群組
- 5-4 對話面板 UI：串流、顯示工具呼叫、預覽後確認、中止、可附視窗截圖給 VLM
- 5-5 評測集：10–20 句自然語言建模需求，自動比對體積/包圍盒，用真實 dev-code 跑並回報通過率

### M6 組合件與零件活動模擬
- 6-1 Assembly 模型：元件（零件引用＋變換）、固定元件
- 6-2 配合：重合/同心/距離/角度/平行/垂直（SolveSpace 3D 求解），自由度顯示
- 6-3 運動副（旋轉/滑動）、驅動器與動畫（滑桿/播放/區間掃描）
- 6-4 干涉檢查（靜態與沿運動路徑）、爆炸圖
- 6-5 組合件 UI 與 LLM 指令擴充

### M7 工程圖
- 7-1 OCC HLR 視圖投影：前/上/右/等角/剖面/詳圖
- 7-2 圖紙（A4–A0、比例、標題欄）
- 7-3 尺寸與註解（自動＋手動、中心線）
- 7-4 匯出 DXF / PDF / SVG；工程圖 UI

### M8 收尾與交付
- 8-1 完整 PyInstaller 打包、icon、版本資訊，乾淨環境驗證
- 8-2 設定 UI、當機記錄、範例檔、使用說明
- 8-3 效能（重建與 tessellation 快取）

## 已知風險（誠實列出）
1. **本地模型能力**：`dev-code` 是 GLM flash 級別，寫大型 CAD 程式容易出錯。對策：任務切小、先寫測試、模組低耦合、Sonnet 審核、卡住就拆更小。
2. **拓撲命名問題**（改上游特徵後，「第 3 個面」可能換號）：v1 用「特徵 id＋幾何選取器」重新解析面/邊，不保證百分之百穩健。
3. **打包體積/相容**：Qt+VTK+OCC 預估 400–600 MB；M0 先驗證，避免到最後才發現打不出來。
4. **草圖/3D 互動 UI** 是最難由 LLM 一次寫對的部分，會預留較多修正輪次，並由我實際開視窗檢查。
5. **LLM 空間推理有限**：tool 設計成高階語意（「在 XY 面畫 50×30 矩形並拉伸 10」）並回傳幾何摘要，而不是讓它算座標。
6. **工程圖與運動模擬**是 SolidWorks 裡最深的兩塊，v1 只做基本功能。
