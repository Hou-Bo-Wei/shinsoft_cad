# ShinCAD 專案慣例（給實作用的 AI 與人類共用）

這是 SolidWorks 類的 3D CAD 軟體（Python + PySide6 + VTK + OpenCASCADE）。完整規劃見 `docs/ROADMAP.md`。

## 規則
- Python 3.11，程式碼放 `src/shincad/`，測試放 `tests/`（pytest）。使用專案內 `.venv`：`.venv\Scripts\python.exe`。
- 分層：`core/`、`kernel/`、`sketch/`、`assembly/`、`drawing/`、`llm/` **絕對不可 import PySide6 / vtk**；只有 `gui/` 可以。
- 單位 mm、Z 軸朝上；上視=XY、前視=XZ、右視=YZ。
- 使用者介面文字用繁體中文；程式識別字、docstring 用英文；註解只在「為什麼」不明顯時才寫。
- 依賴方向：`core` 可以 import `kernel`，`kernel` 不可以 import `core`；`sketch`/`assembly`/`drawing` 可 import `kernel` 與 `core`；`llm` 可 import `core`；只有 `gui` 可 import Qt/vtk。
- 所有使用者動作都實作成 Command（`core/commands.py`），GUI 與 LLM 共用，不要在 GUI 事件裡直接改文件。
- 型別標註、dataclass 優先；不要新增 requirements.txt 以外的相依套件，需要時先在回報裡說明。
- 不要刪除或改寫與任務無關的檔案；不要 git push / reset / clean（版本控制由外部流程處理）。
- 每個任務都要有 pytest 測試，並實際執行；3D 渲染測試用離屏 `vtkRenderWindow`（`Scene.render_to_png`，不需要 Qt）；含 `QVTKRenderWindowInteractor` 的視窗測試必須用預設（真實）Qt 平台，因為 Qt 的 `offscreen` 平台會讓 VTK 的 OpenGL 視窗崩潰，不要再嘗試。遇到系統/驅動層問題時停下回報，不要自行調查。
- **任何會顯示視窗的測試、探測腳本與截圖，一律放在副螢幕且不搶鍵盤焦點**（開發者正在使用主螢幕）：用 `tests/gui/screen_placement.py` 的 `install(app)`（pytest 的 `tests/gui` 已自動套用；子行程與自寫腳本要自己呼叫）。要截圖但沒有副螢幕時就不要截，回報即可。
- 跑測試：`.venv\Scripts\python.exe -m pytest -q`
- 任務完成後回報：改了哪些檔案、跑了哪些驗證、結果。誠實標註沒驗證到的部分。
