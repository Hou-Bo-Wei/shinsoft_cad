# ShinCAD 目前進度與待辦（2026-12-03，Wave A～AN 完成）

完整規劃見 `docs/ROADMAP.md`，低優先問題見 `docs/TECH_DEBT.md`，使用者文件見 `docs/使用說明.md`。本檔是接續開發用的現況快照：第 1～4 節是目前狀態的摘要，各 Wave 的實作細節與限制在第 4 節之後的「Wave X 實作備忘」。

## 1. 啟動試用

雙擊專案根目錄的 `run_shincad.bat`（會同時開一個命令視窗，出錯訊息顯示在那裡）。開發環境用 `.venv\Scripts\python.exe -m shincad`。

**打包版（Wave K）**：`powershell -ExecutionPolicy Bypass -File packaging\build.ps1 [-Zip] [-SkipSmoke]` 約 4 分鐘產生 `dist\ShinCAD\ShinCAD.exe`（onedir，約 476 MB；`-Zip` 另存 `dist\ShinCAD.zip` 約 148 MB），建置結束會自動跑 `ShinCAD.exe --selftest` 與 `--screenshot`。整個資料夾複製到別台 Windows 電腦即可執行。`dist\`、`build\` 不進版控。打包版只在開發機驗證過（見 Wave K 備忘）。

**測試**：`.venv\Scripts\python.exe -m pytest -q`；含 VTK 視窗的測試用真實 Qt 平台、放在副螢幕且不搶焦點（`tests/gui/screen_placement.py`）。每個 Wave 只跑自己新增與受影響的測試，完整測試在整段開發結束時跑一次。

## 2. 現在能做什麼

三種文件（零件 `.shcad`、組合件 `.shasm`、工程圖 `.shdrw`），各自一個視窗，共用 Command 層（`core/commands.py`）：GUI 與 AI 助手執行同一套指令、同一個復原堆疊。各分頁與按鈕的操作步驟見 `docs/使用說明.md`。

| 領域 | 目前有的功能（括號內是 Wave） |
|---|---|
| 檔案與介面 | 新建／開啟／儲存／匯出 STEP・STL・OBJ・IGES 輸入、另存影像（F、AE）；SolidWorks 式版面：快速存取列、CommandManager 分頁、左窗格（特徵管理員／屬性管理員／參數／組態管理員）＋飛出式特徵樹、右側任務窗格（AI 助手、最近文件、文件復原、設計庫、組態）、HUD 工具列、確認角、狀態列（F、AK）；3D 選取與高亮、檢視動畫、顯示樣式（A、F、G）；視窗自動縮到螢幕內、1280 px 下指令列不撐寬（AK） |
| 草圖 | 直線／矩形／圓／圓弧／槽口／多邊形／點、雲形線、橢圓、文字（可沿曲線）、剪力修剪／延伸／偏移／鏡射／圓角倒角／複製排列／移動複製旋轉縮放、轉換圖元（可連動模型）、外部參考尺寸、限制條件與完全定義狀態、智慧型尺寸、方程式曲線、交叉曲線、分割圖元、草圖圖片、區塊、3D 草圖（B、E、G、O、S、X、AC、AI） |
| 實體特徵 | 伸長／旋轉（填料、除料、薄件）、掃出（引導線、扭轉）、疊層拉伸（引導曲線、相切）、圓角（固定／變動／面／完整）、倒角、異型孔精靈（含螺紋孔、錐管螺紋孔）、薄殼、拔模、肋、圓頂、線性／環狀／曲線導出／草圖導出複製排列、鏡射、參考基準面與基準軸、雙擊顯示與修改特徵尺寸、編輯回溯、即時預覽（A～E、T、X） |
| 鈑金 | 鈑金參數、基材凸緣、邊線凸緣（可部分寬度）、斜接凸緣、摺邊、閉合角落、繪製的彎折、自訂輪廓凸緣、成形工具、轉換為鈑金、展開／摺疊、展平、平板型式 DXF 與工程圖視圖（U、AA、AJ） |
| 曲面、直接編輯、多本體 | 伸長／旋轉／掃出／疊層拉伸／平坦／偏移／填補／延伸曲面、修剪、縫織、加厚、以曲面除料、刪除面成曲面；移動面／偏移面（3D 拖曳箭頭）／刪除面（填補）／取代面；輸入 STEP／IGES 本體、組合／分割／移動複製／刪除保留本體、特徵範圍（AB、AD、AE） |
| 熔接件 | 結構構件（型材程式庫，可擴充）、修剪／延伸、頂蓋、角板、除料清單（特徵樹資料夾、CSV、工程圖表）（AC） |
| 螺紋、外觀 | 螺紋孔、裝飾螺紋、建模螺紋；零件／本體／面外觀、材質庫（18 種內建，含降伏強度）、質量屬性（X、AE） |
| 模具 | 縮水率、分模線、關閉曲面、分模面、模具分割（AJ）；包覆、分割線、比例縮放、彎曲（AI） |
| 組態 | 零件組態（覆寫參數、特徵數值、壓縮、材質）、設計表格（對話框、CSV）、組合件零組件與工程圖視圖可選組態、BOM 分列（Z） |
| 評估與分析 | 量測（圖面上畫線與數值、XYZ 分量、法向距離、角度、投影、點對點、歷程；零件與組合件，BD）、質量屬性、剖面視角（最多三個剖面，封蓋，零件與組合件）、拔模／底切／曲率／斑馬紋／厚度分析、幾何檢查（F、AG） |
| 靜態應力分析 | 體素六面體網格有限元素（粗／中／細）、夾具與力／壓力負載、von Mises／位移／安全係數／變形圖、HTML 報告；背景執行可取消（AN）；多重網格加速、切割格（體積分率）精度、薄壁警告、結果隨檔存、探測點、psi 單位、頻率分析（AP） |
| 組合件 | 結合（重合、平行、垂直、相切、同軸心、距離、角度、鎖定、寬度、對稱、路徑、齒輪、齒條、螺旋，範圍限制）、基準面與原點結合、智慧結合、結合參考、自由度與拖曳、爆炸視圖、干涉與碰撞偵測、子組合件（剛性／彈性）、BOM、質量屬性、標準件庫與智慧扣件、組合件除料與孔、零組件排列與鏡射、組合件曲線、組態與顯示狀態、大型組合件輕量化、在組合件中編輯零件與插入新零件（外部參考，含面）、SpeedPak、結合診斷（MateXpert）、間隙驗證與孔對正（I、M、V、Y、AF、AM、AQ） |
| 動作研究 | 旋轉／線性馬達與速度曲線、關鍵影格時間軸、循環／往返、碰撞停止、匯出 PNG 序列與 GIF（I、AN）；關鍵影格可解結合、自適應調色盤 GIF（AP） |
| 電氣佈線 | 連接點與佈線點、內建電氣零件、電線庫、3D 佈線（正交避障／折線／曲線，即時跟隨）、電線指派與從／至清單、電線清單與攤平佈線 DXF（L、P、Q） |
| 工程圖 | 標準三視圖、模型／投影／剖面（含偏移、對齊）／細部／輔助／局部剖視／斷裂／裁剪／平板型式視圖；模型項目尺寸（隨模型重新吸附）、智慧型尺寸與公差、中心線、註解、號球（含自動）、BOM（選項與自訂欄）、表面粗糙度、幾何公差、基準、熔接符號、孔表、修訂表、一般表格、除料清單表；圖頁格式（`$PRP` 屬性連結、範本 `.shdrt`）、圖層、工程圖草圖、帶邊線塗彩；PDF／DXF 輸出（J、N、R、W、AA、AL） |
| AI 助手 | 零件、組合件、工程圖三種視窗都有對話面板（H、L、R）：Claude API（金鑰 DPAPI 加密）、串流、工具呼叫＝同一套 Command、一個請求一個復原步驟、選取內容附在請求裡、長對話壓縮。**Wave AO**：所有 AI 可用的指令都有完整中文 schema（有測試檢查）；工具分「常用」與「進階類別」，進階類別用 `more_tools` 啟用（見 Wave AO 備忘）；系統提示說明各功能族與典型指令順序 |
| 選項與生產力 | 系統選項與文件屬性（單位 MMGS／CGS／MKS／IPS、尺寸標準、網格）、可自訂快速鍵、S 鍵快捷列、滑鼠手勢、自動儲存與當機復原、最近文件（縮圖）、打包（Pack and Go）（AH） |
| 打包 | PyInstaller onedir、`--selftest`、`--screenshot`、使用說明（K） |

### 已知限制（概要）

各項細節在對應的 Wave 備忘；`docs/使用說明.md` 第 12 節是給使用者看的版本。

- **草圖**：沒有拋物線、圓錐曲線；偏移出來的雲形線／橢圓是固定複本；區塊可帶內部限制條件與文字（Wave AR）；點在雲形線上只讓點滑動；等曲率限制沒做；角度尺寸沒有正負號（Wave E、O、S、AI 備忘）。
- **特徵**：沒有 PBR；外觀只有零件／本體／面三層；管螺紋不建模；包覆做圓柱面、圓錐面與平面（Wave AR）；熔接件輪廓是尖角；鈑金成形工具可 3D 點選放置（Wave AR）；曲面填補只有 G1；模具關閉曲面可用選取的邊迴圈，曲面上的孔用填補曲面（Wave AR）。
- **組合件**：SpeedPak 只簡化顯示與結合（不加速載入，見 Wave AQ 備忘）；鏡射零組件只對對稱零件正確；排列複製品不能個別結合；角度結合在 0°／180° 附近可能不穩定；動作研究時間軸只內插姿態。
- **工程圖**：塗彩顯示是近似；BOM 沒有質量欄；裝飾螺紋在剖面與傾斜視圖不畫；DXF 單位固定 mm。
- **模擬**：體素網格（切割格以體積分率修正，仍非貼合曲面）、沒有接觸與非線性、頻率分析在「細」網格很慢（約 2.5 分鐘）。
- **AI 助手**：需要網路與自己的 API 金鑰；沒有用真 API 驗證過整條路徑（只用假客戶端）；碰不到剖面視角、分析顯示、動畫匯出、檔案命令。
- **操作手感**：滑鼠手勢、3D 拖曳箭頭、設計庫拖放到孔、真人連續拖曳點位只用合成事件測過。
- **打包版**：只在 Windows 64 位元的開發機驗證；沒有簽章；缺少 `python_solvespace` 時無法啟動。

## 3. 里程碑狀態

| 項目 | 內容 | 狀態 |
|---|---|---|
| M0～M3 | 骨架、文件、指令、復原、參數、存讀檔、匯出；顯示、相機、原點基準面；特徵樹與屬性面板；草圖模型、求解、編輯工具、面上草圖 | 完成（Wave A、E） |
| Wave B／F | SVG 圖示組、CommandManager、確認角、智慧尺寸；SolidWorks 式版面、評估、雙擊顯示尺寸、右鍵選單 | 完成 |
| M4（Wave A、C、D、T） | 幾何選取器、伸長／旋轉、圓角倒角、孔／薄殼／拔模、複製排列／鏡射、掃出／疊層拉伸（引導線、相切、扭轉）、參考幾何、變動／面／完整圓角 | 完成 |
| M5（Wave H） | Claude 連線層、金鑰加密、對話建模迴圈、設定視窗、對話面板 | 完成（只用假客戶端驗證，沒用真 API；M5-5 建模評測腳本已寫、未執行，會花 API 費用） |
| M6（Wave I、M、Q、V、Y） | 組合件（結合、自由度、拖曳）、干涉檢查、動作研究、爆炸視圖、基準面與角度結合、進階結合、子組合件、BOM、碰撞偵測、彈性子組合件、標準件庫 | 完成 |
| Wave L、P | 組合件 AI 面板、草圖圓弧條件、電氣佈線（連接點／佈線點、電線庫、佈線、電線指派、從／至清單、電線清單與攤平佈線）、佈線即時跟隨與避障 | 完成 |
| Wave O、S、X | 草圖雲形線、橢圓、連動轉換圖元；草圖文字、肋、圓頂、材質庫與質量屬性 | 完成 |
| M7（Wave J、N、R、W） | 工程圖：視圖、剖面、細部、標註、BOM、DXF／PDF、攤平佈線；孔／圓角／倒角模型項目、尺寸重新吸附；AI 面板、偏移剖面；輔助視圖、對齊剖面、局部剖視、斷裂、符號與表格 | 完成 |
| M8（Wave K） | 打包（PyInstaller onedir、瘦身、凍結版自我測試、使用說明） | 完成（沒有在乾淨電腦上驗證） |
| Wave U、AA、AJ | 鈑金：基礎、補強（斜接、摺邊、閉合角落、平板型式視圖）、成形／轉換／展開摺疊、模具工具 | 完成 |
| Wave Z | 零件組態與設計表格 | 完成 |
| Wave AB、AD、AE | 輸入本體、直接編輯、多本體；曲面；螺紋、取代面、外觀、另存影像 | 完成 |
| Wave AC | 3D 草圖、熔接件、除料清單 | 完成 |
| Wave AF | 組合件補完：組合件特徵、零組件排列、智慧扣件、逐零件檢查 | 完成 |
| Wave AG、AI | 評估與分析工具（剖面視角、顏色分析、幾何檢查）；草圖補完、包覆／縮放／彎曲／分割線 | 完成 |
| Wave AH、AK | 選項、單位、快速鍵、S 鍵、手勢、自動儲存、打包；介面整理（視窗縮放、單位欄位、燈光） | 完成 |
| Wave AL | 工程圖生產力：圖頁格式、圖層、工程圖草圖、熔接符號、BOM 選項、自動號球、塗彩顯示 | 完成 |
| Wave AM | 在組合件中編輯零件、智慧結合、組合件組態與顯示狀態、大型組合件 | 完成 |
| Wave AN | 靜態應力分析、動作研究補完（馬達型式、關鍵影格、動畫匯出） | 完成 |
| Wave AP | 模擬與動作補強：多重網格、切割格精度、結果存檔、探測點、頻率分析、關鍵影格解結合、GIF 調色盤 | 完成 |
| Wave AO | AI 助手工具涵蓋稽核（schema 完整性測試）、進階類別延遲啟用（`more_tools`）、系統提示、劇本化假模型情境測試、使用說明與本檔更新 | 完成（見 Wave AO 備忘） |
| Wave BC | 組合件操作手感（使用者實測）：插入零組件跟著游標、結合選取順序不拘、結合預覽滑動動畫、3D 右鍵零組件選單 | 完成（見 Wave BC 備忘） |

完整測試只在整段開發結束時跑一次（上一次完整測試是 2026-11-27，Wave F 後：`tests/gui` 880 通過；其餘 3146 通過、18 跳過），之後各 Wave 只跑自己與受影響的測試；各 Wave 備忘記有當時別的 Wave 造成的失敗。

## 4. 接下來的建議順序

1. 使用者試用各分頁（鈑金、曲面、熔接件、組態、組合件進階、工程圖），回報操作手感問題；滑鼠手勢、拖曳箭頭、設計庫拖放目前只有程式測試。
2. 第一次真 API 測試（照下方「AI 助手手動測試清單」，約花幾美分），並用真實模型驗證新的進階類別啟用流程（`more_tools`）；再執行 M5-5 建模評測。
3. 全專案完整測試一次，修掉各 Wave 並行造成的全域清單測試（註冊的特徵型別、指令清單、分頁順序、選擇器工具）。
4. 組合件補強：鏡射零組件的左右手零件（SpeedPak、外部參考面已在 Wave AQ 完成，動作研究解結合已在 Wave AP 完成）。
5. 工程圖補強：BOM 質量欄、塗彩的剖面視圖、DXF 標誌內嵌。
6. 模擬補強：更多負載型式（重力、軸承、扭矩）、模態分析加速（細網格）、接觸。
7. 打包版：在乾淨電腦驗證、補 .ico 圖示與檔案關聯、評估數位簽章（避免防毒軟體誤刪）、`vtk.libs` 還能再瘦。

### Wave AG 實作備忘（評估與分析工具）
- **剖面視角**（`gui/analysis_section.py` 的 `SectionView`／`SectionHandle`，面板與動作 `gui/analysis_section_ui.py` 的 `SectionTools`／`SectionPanel`，平面數學 `kernel/analysis_section.py` 的 `SectionPlane`）：HUD 最右邊的按鈕（也在「評估」分頁與「工具 → 評估」；再按一次關閉）。面板最多三個剖面：參考剖面（前／上／右視基準面，或「所選的平面或面」＝選取的面、基準面、參考基準面）、偏移距離、繞 X／Y 旋轉、反轉方向，另有「顯示剖面封蓋」；確定保留、取消還原。裁切用 GPU（`mapper.AddClippingPlane`，拖曳不重新網格化），封蓋是模型與平面的截面（`vtkCutter`＋`vtkContourTriangulator`，孔與島都處理），顏色＝該零件／零組件目前的顏色（組合件每個零組件各一個封蓋，姿態用 actor 矩陣換到世界座標），加黑色截面輪廓線；封蓋被其他剖面裁掉。約定：平面法向那一側被切掉。圖面上有半透明平面與沿法向的箭頭，拖曳箭頭改偏移（面板的偏移欄同步；`SectionHandle` 用 Qt 事件過濾器，量測軸在拖曳開始時固定）。模型重建、零組件移動後 `refresh()` 重新裁切與封蓋（零件走 `ViewportSync.after_update`，組合件走 `AssemblyDisplay.pose_listeners`；簽名不變就不重算）。不改文件、不進復原堆疊。
- **顏色分析**（`gui/analysis_tools.py` 的 `AnalysisTools`、顯示 `gui/analysis_display.py`、面板 `gui/analysis_panels.py`、引擎 `kernel/analysis.py`）：一次只跑一個，關閉面板或再按一次動作＝還原一般塗彩（模型的塗彩面藏起來，由一個 overlay actor 代替，黑色邊線保留；`Scene.set_surfaces_hidden`／`overlay_actors`，剖面視角也會裁切 overlay）。**拔模分析**：脫模方向（三個基準面法線或「所選的面、基準面、直線邊」，可反轉）＋角度；每個頂點的拔模角 = asin(n·d)，面分成 正拔模（最小 ≥ θ）、負拔模（最大 ≤ −θ）、跨立面（兩種都有）、需要拔模（其餘），面板列出各類顏色與面數。**底切分析**：每個面取樣射線，沿 ±脫模方向沒被擋住才算可脫模（方向 1／方向 2／平行），被擋住＝底切。**曲率**：`BRepLProp_SLProps` 在每個網格頂點求值，平均／高斯／最大／最小主曲率，凸為正（球 +1/R、孔壁 −1/R），藍→灰→紅色階（取 95% 位數為上限）＋色標。**斑馬紋**：貼圖座標 = 視線經面反射後在螢幕水平（或垂直）軸上的分量，相機動就重算，所以條紋隨視角移動；平面只顯示單色。**厚度分析**：把網格細分到邊長約對角線/30，從每個頂點沿法線反向射線（numpy Möller–Trumbore，約 4000 個取樣點）求到第一個面的距離；目標厚度以下紅→黃，以上綠→藍，色標；「分析」按鈕才算（模型改變後結果作廢，需重按），調目標厚度只重上色。
- **幾何檢查**（`kernel/analysis_check.py`、`GeometryCheckDialog`）：`BRepCheck_Analyzer`（無效的面／邊，附狀態名稱）、過短的邊（預設 < 0.01 mm，退化邊不算）、開放邊（`ShapeAnalysis_FreeBounds`，只對實體的殼；曲面實體本來就是開的不算）。清單可依種類過濾，點一筆就在模型裡選取那個面／邊（高亮）。
- **量測**（`kernel/analysis_measure.py`，`measure.measure(shapes, condition=)`）：兩個項目可選最短（`BRepExtrema`）、中心（圓邊／球／環面＝圓心，圓柱／圓錐面＝軸線）、最長（兩者的取樣點，容差 0.01 mm）距離；結果行加上 ΔX／ΔY／ΔZ（投影距離）與兩個端點座標；單一圓邊顯示圓心、球面顯示球心。`gui/analysis_measure.py` 原本的 `MeasureDialog` 已由 Wave BD 的 `MeasurePanel` 取代（見「Wave BD 實作備忘」）。
- **順手修的 bug**：`kernel/mesh._tessellate_single_face` 的法向用了三角網格的 location，但 (u,v) 屬於曲面自己的座標系；從側面鑽出的孔（曲面與三角網格位置不同）法向是錯的（變成軸向）。改用 `BRepAdaptor_Surface.Trsf()`（回歸測試在 `test_wave_ag_analysis.py`）。
- **測試**：`tests/kernel/test_wave_ag_analysis.py`（30：拔模角度分類、底切、球／圓柱／孔曲率、斑馬座標、板厚與薄區、幾何檢查壞形狀、量測圓弧條件、剖面平面數學）、`tests/gui/test_wave_ag_ui.py`（20，真實 Qt 平台、副螢幕：剖面封蓋面積、像素確認真的切掉、面板編輯／確定／取消／切換、模型改變後仍有效、拖曳箭頭（API 與真實滑鼠事件）、所選面／基準面當參考、組合件各零組件封蓋顏色與姿態跟隨、各分析面板、幾何檢查清單選取、量測對話框）；探測 `build/probe_wave_ag.py`，截圖 `build/waveAG_*.png`。改了 `test_wave_f_layout`（評估分頁清單、HUD 七個按鈕）。
- **沒做／限制**：剖面視角不是文件狀態（不存檔、不是 Command，AI 助手碰不到）；3D 選取仍會點到被切掉的部分；封蓋對曲面實體（開放曲面）不畫；多本體重疊時各自封蓋；匯出影像（另存影像）不含封蓋。顏色分析只在零件視窗（組合件只有剖面視角）。厚度分析是取樣近似（取樣點之間可能漏掉很小的薄點），NaN（沒打到東西）顯示灰色；底切分析是取樣判斷，非精確的脫模模擬。斑馬紋是反射條紋近似（沒有真的環境貼圖）。拔模面板的方向選「所選…」時只認平面面、基準面、直線邊。曲率色階不可手動調。新增的 vtk 類別（`vtkFiltersGeneral` 的 `vtkContourTriangulator` 等）已加進 `gui/vtk_api.py`；`packaging/` 沒動，打包版要確認 `vtkmodules.vtkFiltersGeneral` 有收進去。
- **別的 Wave 的現象**：（執行中途 `test_startup_layout_has_every_solidworks_region` 曾因別的 Wave 在工作窗格加分頁而失敗，後來又過了）；載入外掛時 `shincad.core.mold_features`／`shincad.sketch.mold_features` 找不到（Wave AJ 進行中）。

### Wave AC 實作備忘（3D 草圖、熔接件、除料清單）
- **3D 草圖**（`sketch3d/`，特徵 `sketch3d`「3D 草圖」）：資料模型 `Sketch3D`（點、直線、三點圓弧、雲形線；限制條件 `along_x／along_y／along_z／parallel／perpendicular／coincident／fixed／equal／length／distance／coord_x／y／z`），`curves()`、`chains()`、`polyline()` 供掃出路徑與其他特徵使用；存檔 dict 帶 `"dim": 3`。**求解器是自己寫的 numpy Levenberg–Marquardt**（`sketch3d/solver.py`）：python-solvespace 的 3D `PARALLEL` 會讓行程原生 assert 直接崩潰，所以不用；自由度用 Jacobian 的秩算。
- **編輯器**（`gui/sketch3d/editor3d.py`、`panel3d.py`、`render3d.py`）：「草圖」分頁／「插入」選單的「3D 草圖」；游標平面 XY → YZ → ZX（Tab 切換，三軸游標圖示標出目前平面）；點選畫線，貼近軸向 3° 內自動鎖定並加沿 X／Y／Z；吸附到草圖點與模型頂點（**吸附只複製座標，不加重合限制**）；右下限制條件按鈕依選取啟用、長度／距離彈出輸入框、衝突會退回並提示；草圖內 Ctrl+Z／Ctrl+Y。進入時整個主視窗凍結（指令列與選單停用），確認用屬性管理員或右上角 ✓ ✗。特徵樹右鍵／按兩下 3D 草圖進入編輯；3D 草圖在視窗以折線顯示、可被點選（pick 種類同一般草圖）。
- **熔接件**：特徵 `structural_member`（結構構件，**放在 `sketch3d/member_features.py` 而不是 `core/`**，因為要讀草圖而 core 不可 import sketch）、`weld_trim`（修剪/延伸）、`end_cap`（頂蓋）、`gusset`（角板）在 `core/weldment_features.py`。型材程式庫 `kernel/weld_profiles.py`（方管、矩形管、圓管、角鋼、C 型鋼、H／I 型鋼，CNS／ISO 風格尺寸；使用者可用 `weld_profiles.json` 擴充，指令 `weld_profile_list`）。幾何在 `kernel/weldment.py`：每根構件一個本體；轉角 `miter`（斜接，兩根延伸到斜接面）、`butt1`／`butt2`（對接）、`none`，另有間隙；T 型接頭一律對接；弧與雲形線沿曲線掃出（不做轉角處理）。每個群組可有自己的旋轉／鏡射／貫穿點／轉角／間隙。成員資料經 `BuildContext.publish_resolved`（新增，幾何特徵也能發佈 resolved 資料）存成 `{"kind":"weldment","members":[…]}`，除料清單讀最後一個熔接特徵的紀錄。
- **除料清單**（`core/cutlist.py`、指令 `cutlist_get`／`cutlist_export_csv`）：說明＋長度＋兩端角度（0.01）相同的構件合併一列：項次、數量、說明、長度、角度1／角度2。特徵樹「除料清單(n)」資料夾（按兩下開表格、右鍵匯出 CSV）；表格對話框 `gui/weldment_ui.py`；工程圖表格 `cutlist_table_add`（`drawing/cutlist_table.py`，table kind `cutlist`）。
- **GUI 其他**：新分頁「熔接件」（3D 草圖、結構構件、修剪/延伸、頂蓋、角板、除料清單）；結構構件表單的型材種類／尺寸是連動下拉，路徑群組用草圖選取框（一般草圖或 3D 草圖，點特徵樹）；掃出的路徑可直接用 3D 草圖（`sweep_features` 的 `path` 接受 `sketch3d`）。`selection_sync` 把 `sketch3d` 當 `sketch` pick。
- **測試**：`tests/sketch3d/test_wave_ac_sketch3d.py`（11）、`tests/kernel/test_wave_ac_weldment.py`（24）、`tests/core/test_wave_ac_features.py`（18）、`tests/drawing/test_wave_ac_cutlist_table.py`（2）、`tests/gui/test_wave_ac_sketch3d_ui.py`（11，真實 Qt、副螢幕）；因本 Wave 更新 `test_lazy_registration`、`test_rebuild`、`test_assistant_tools` 的全域清單與 `test_architecture`（`sketch3d` 層禁 import Qt／vtk）。探測腳本 `build/probe_wave_ac.py`（截圖 `build/waveAC_*.png`）。
- **沒做／限制**：群組在 GUI 只能選整個草圖（`entities` 子集只能用 AI／JSON 指定）；一個轉角有三根以上構件（例如盒狀骨架的角）時斜接沒有明確順序，結果可用但不一定是 SolidWorks 的切法；尖角輪廓（沒有圓角半徑）；弧／雲形線構件沒有轉角處理；掃出沿「直線＋有折角的雲形線」路徑會失敗（核心 sweep 的限制，一般草圖也一樣，沒處理）；滑鼠真實連續拖曳點位只用合成事件測過；工程圖除料清單表的 GUI 表單沒做（只有指令）；3D 草圖不能標角度尺寸、沒有平面／面上的草圖點。
- **其他 Wave 造成的既有失敗（不是本 Wave）**：`test_icons_command_manager::test_show_text…`、`test_wave_f_layout::test_startup_layout…`（「特徵」分頁在 1280 寬放不下文字）、`test_wave_f_layout::test_right_click_menus…`（面的右鍵多了外觀）、`test_sketch_wave_e_ui::test_feature_tab…`、`test_wave_ab_ui::test_buttons_follow…`（取代面）、`test_assistant_tools::test_selectors_are_only_offered…`（cosmetic_thread）。

### Wave AF 實作備忘（組合件補完、組合件特徵、零組件排列、智慧扣件）
- **逐零件（彈性子組合件）**：干涉檢查（`interference.placed_shapes`）、拖曳碰撞（`drag.members`／群組檢查）、佈線障礙（`routing_avoid.component_obstacles`）都改成彈性子組合件裡每個零件各算各的（巢狀 id），不再把整個子組合件當一個方塊；干涉結果與 `interference_check` 指令用巢狀零件名稱。剛性子組合件仍是一個 compound。
- **框架漂移**：`nested.anchor_frames` 把彈性子組合件的框架對到第一個固定（或第一個）零件的姿態（旋轉也處理），每次求解寫回時呼叫。**沒有重現過漂移**（有沒有錨定偏差都是 0），所以只是多一道保證不變量，不是修好某個已觀察到的錯誤。
- **子組合件零件的基準**：特徵樹的子零組件項目改用巢狀 id（`comp3/comp1`，原本是索引），底下有它自己的原點、前／上／右基準面與基準面／軸特徵；3D 的基準面／原點／參考幾何也畫、可點（顯示開關同零組件基準；剛性子組合件的零件用「子組合件姿態×別名矩陣」）。結合表單開著時點樹上的子零件會加入選取（零組件參考，可鎖定）。
- **路徑結合 GUI**：特徵樹「曲線」資料夾（組合件曲線，右鍵刪除）、3D 顯示（洋紅折線）、結合表單可選「頂點＋曲線」（樹上點曲線；兩個參考、第二個是曲線時自動選路徑）或「頂點＋同一零組件的邊」；「組合件」分頁「由邊建立曲線」（選邊再按＝`assembly_curve_from_edges`）。**3D 點選曲線沒做**（只能從樹選）。
- **標準件**：M2、M2.5、M3…M12、M14、M16、M20（螺釘／螺栓／螺帽／墊圈各自的表）；新增 ISO 4026（內六角止付螺絲，平端，只有同軸心）、ISO 4035（薄六角螺帽）、DIN 127（B 型彈簧墊圈，有開口）。`stdpart_insert` 新參數 `auto_stop`（找孔朝向觀看者的那一端當止擋面）與 `toward`。
- **智慧扣件**（`assembly/fasteners.py`，指令 `stdpart_smart_fasteners`）：給一個孔（可選「相同的孔全部」＝同零件上半徑相同、軸平行的孔，依軸線去重），每孔放：〔平墊圈〕＋螺釘（頭側，朝向 `toward`，預設等角視圖由上往下）、遠端〔平墊圈〕〔彈簧墊圈〕螺帽（`nut_standard` 可改 ISO 4035）；尺寸依孔徑（ISO 7089 d1）選、長度依孔深加墊圈與螺帽挑最短夠長的；一次一個復原步驟。GUI：設計庫頁新增「智慧扣件」勾選項與按鈕（圖形區先選孔）；「組合件」分頁的「智慧扣件」按鈕會展開設計庫頁並對選取的孔執行；標準件清單項目可**拖放到圖形區的孔（圓柱面）**＝`stdpart_insert hole+auto_stop`，頭側用相機方向（`window.toward_viewer`）。拖放事件本身（Qt 的 DnD）**沒有用滑鼠實測**，測試是直接呼叫 `drop_standard_part_on` 與檢查 mime。
- **組合件特徵**（`assembly/asm_features.py`，指令 `assembly_cut_add`／`assembly_hole_add`／`assembly_feature_edit／delete／suppress／info`）：輪廓（圓、矩形、多邊形）在基準面（含偏移）或零組件的平面上，深度或貫穿、反向、兩側對稱；受影響的零組件自動找出（也可手動勾選），**預設只存在組合件、不改零件檔**，`propagate=true`（表單「傳播到零件」，預設關）才把草圖＋除料寫進零件檔。特徵進特徵樹（「組合件特徵」資料夾，可編輯／抑制／刪除），影響顯示、干涉檢查、質量屬性、碰撞、工程圖（`drawing/source.py`）。結合仍用零件原本的面（選取、結合都以未切的形狀為準，切出來的新面不能選）。剛性子組合件裡的零件不能直接除料（請設成彈性）。GUI：`gui/assembly/af_panel.py` 表單（預覽切除體、受影響零組件清單）。
- **零組件排列**（`assembly/patterns.py`，指令 `component_pattern_linear／circular／feature`、`component_mirror`、`component_pattern_edit／delete／info`）：複製品是一般零組件（`Component.derived`＝排列 id），求解時固定、每次求解後由種子姿態重算（移動種子，複製品跟著；複製品不能個別結合或移動）；每個種子只能有一個排列。線性可加第二方向；環狀用 X／Y／Z 軸或圓柱面軸；特徵驅動＝種子在某個孔裡，零件上其他同半徑平行軸的孔各得一個複製品（孔移動時跟著）；鏡射＝對稱放置（姿態不含反射：把零件座標裡最接近鏡射面法向的軸翻轉，繞零件包圍盒中心；**只有對自己中間面對稱的零件才是真正的鏡像**，沒有左右手相反的零件檔）。特徵樹「零組件排列」項目（複製品收合在底下）。
- **在地（in-context）編輯**：零件在別處（另一個視窗）存檔後，組合件視窗啟用時（`reload_changed_parts`，比對檔案時間）重新載入零件並重新求解；結合用持久參考，所以保留並對到新幾何（有 `test_a_changed_part_file_is_reloaded_and_the_mates_are_kept`）；結合表單、佈線、爆炸、組合件特徵表單開著或動作研究播放時不重載。沒有檔案監看器（只有視窗啟用時檢查）。
- **測試**：`tests/assembly/test_wave_af_features.py`（19）、`test_wave_af_fasteners.py`（15）、`test_wave_af_leftovers.py`（8）、`tests/gui/test_wave_af_ui.py`（18，真實 Qt、副螢幕）；因本 Wave 更新 `tests/stdparts/test_wave_y_stdparts.py` 兩處清單（標準件與尺寸）。既有組合件 GUI 測試（`test_assembly_window`、`test_wave_u／v／w／y_ui`、`test_assembly_chat`、`test_assembly_routing_ui`）84 通過。探測 `build\probe_wave_af.py`，截圖 `build\waveAF_*.png`（智慧扣件 4 孔、除料表單與完成、線性排列二維、特徵驅動排列、子零件基準面結合）。
- **沒做／沒驗證**：滑鼠真實拖放（DnD）、3D 點選組合件曲線、鏡射的左右手零件、排列複製品個別抑制（跳過）、排列的複製品在結合表單被選為參考時的行為、傳播到零件的除料在零件檔又被改動時的衝突處理；`test_wave_y_routing_speed::test_search_with_many_fine_boxes_is_fast` 在電腦忙碌（多個 Wave 同時跑測試）時曾因計時失敗一次（與本 Wave 無關，單獨重跑通過）。

### Wave Y 實作備忘（組合件補完、標準件庫）
- **巢狀 id**（`assembly/nested.py`，無 Qt）：子組合件裡的零組件用路徑 id 稱呼，如 `comp3/comp1`（可多層）。`component_record`、`world_pose`、`locate`（剛性子組合件 compound 上點到的面／邊／頂點 → 它屬於哪個零件與零件內的索引）、`leaves_of`。`mate_add` 的 `component`、`MateRef.component` 都可以是巢狀 id；`component_delete` 傳巢狀 id 會刪頂層那個；3D 點選剛性子組合件的面會自動換成該零件的巢狀參考。
- **彈性子組合件**（指令 `component_flexible`；樹右鍵「設為彈性／剛性子組合件」，標題「（彈性）」）：`Component.flexible`、`Component.sub_poses`（各零件相對框架的姿態）。實作是「框架 body（真正的零組件、沒有幾何）＋每個零件一個虛擬 body」，子組合件自己的結合改名成 `框架/結合id` 一起進父組合件求解；固定的（或第一個）零件用鎖定限制綁在框架上。`component_move` 可直接移動彈性零件；顯示、拖曳、動作研究、爆炸偏移（零件跟著子組合件）都吃 `nested.stored_poses`。
- **路徑結合用組合件曲線**：`Assembly.curves`（`Curve`：世界座標折線）、`MateRef(kind="curve")`；指令 `assembly_curve_add`（點列）、`assembly_curve_from_edges`（把某零組件的邊線轉成曲線）、`assembly_curve_delete`。`mate_add` 路徑結合可以是「點＋組合件曲線」或「點＋另一零組件的邊」。
- **角度結合參考方向**：`mate_add reverse_ref`、`mate_edit reverse_ref／ref_dir`（`Mate.ref_dir`）；結合表單的角度類型顯示「角度參考方向」列與「反向」鈕，圖形區在第一個參考上畫橘色小箭頭（`window.reference_arrow`，重用 `ExplodeTriad`），反向後預覽立刻換邊；取消編輯會還原儲存的方向。
- **質量屬性（組合件）**（`assembly/massprops.py`、指令 `assembly_mass_properties`、「評估」分頁／選單「質量屬性」、`gui/assembly/mass_dialog.py`）：每個零件體積×密度（`Part.material`，沒有材質以 1000 kg/m³ 並列在「沒有指定材質」）、平行軸定理合成；質量、質心、主軸與主慣性矩、取自質心與世界原點的張量；抑制的零組件不算；子組合件（剛性或彈性）逐零件計算。單位 g、mm、g·mm²。
- **避障預覽加速**（`assembly/routing_avoid.py` `_search`）：A* 啟發式加上「剩餘彎折數下限」（`BEND_BOUND`），格點索引改成扁平整數；容差 1e-5（1e-9 會讓啟發式不可採納）；150 組隨機場景成本與舊版完全相同；預覽約 12 ms（原 112～270 ms）。
- **標準件庫**（`src/shincad/stdparts/`，無 Qt）：ISO 4762（內六角圓柱頭螺釘）、ISO 4017（六角頭螺栓全牙）、ISO 4032（六角螺帽）、ISO 7089（平墊圈）、ISO 15（6000 系列深溝球軸承）、ISO 2338（圓柱銷）。每個尺寸用草圖＋拉伸特徵產生參數化 `.shcad`（螺紋是 cosmetic，不建模），快取在 `%APPDATA%\shincad\stdparts`（環境變數 `SHINCAD_STDPARTS` 可改）；`description` 是 `ISO 4762 M6x20`，BOM 直接顯示；材質鋼（軸承／銷也是鋼）。指令 `stdpart_list`、`stdpart_insert`（`standard`、`size`、`length`、`position`、可選 `hole`／`stop`／`flip`）。
- **智慧扣件**：`stdpart_insert` 給 `hole`（圓柱面）→ 自動加「同軸心」，再給 `stop`（平面）→ 加「重合」（螺釘頭底面貼板面）；孔可以是別的標準件的軸（墊圈、螺帽疊在螺釘上）。GUI：右側任務窗格新分頁「設計庫」（`gui/assembly/library_panel.py`）：選標準、尺寸、長度，先在圖形區選孔與承靠面再按「插入」，雙擊清單項目也是插入；沒有選孔就放在零件旁邊。
- **測試**：`tests/assembly/test_wave_y_nested.py`（19）、`test_wave_y_mass.py`（7）、`test_wave_y_routing_speed.py`（6）、`tests/stdparts/test_wave_y_stdparts.py`（19）、`tests/gui/test_wave_y_ui.py`（10，真實 Qt 平台，副螢幕）；探測 `build\probe_wave_y.py`，截圖 `build\waveY_*.png`（彈性子組合件移動、子零件結合、質量屬性對話框、設計庫頁、M6 螺釘自動結合進孔、螺釘＋墊圈＋螺帽疊件、角度參考小箭頭）。
- **已知缺口／沒驗證**：彈性子組合件的框架設計（框架會隨結合漂移，旋轉自由度由第一個固定零件鎖定）；彈性零件在干涉檢查、碰撞偵測、佈線障礙裡仍把整個子組合件當一體（沒有逐零件）；零件預設密度 1000 kg/m³ 只是沒材質時的假設；組合件曲線目前只能用指令或「從邊線建立」產生，沒有 GUI 草圖曲線；圓柱銷只加同軸心；標準件沒有拖放插入（點擊或雙擊插入）；設計庫只有幾種常用規格，沒有 ISO 4014／平頭／沉頭等其他系列；子組合件裡零件的基準面／原點不能個別選取結合（只能選面、邊、頂點）。

### Wave AA 實作備忘（鈑金補強、工程圖補強）
- **鈑金核心**（`kernel/sheetmetal_ext.py`，無 Qt）：`flange_chain`（邊線凸緣與斜接凸緣共用：把相連的邊鏈轉成每段的局部座標、轉角處用平分面半空間切出斜接，間隙 `gap` 兩邊各留一半，體積檢查 ΔV = g·√2·A）、`hem`（closed 閉合間隙 0.02／open 間隙 gap／teardrop 淚滴／rolled 捲邊；展平長度 = 剩餘平面 + BA + 直線段，測試用公式逐項驗證）、`closed_corner`（把凸緣端面延伸到相鄰壁面：butt 留 gap、overlap 穿過）。釋放槽 rectangular／obround／tear（寬 max(0.01, 0.02T)）只切完全落在材料內的部分；`kernel/sheetmetal.py` 的展開改用圓柱 u 掃角（≥180° 的摺邊才展得對）並支援尾端（捲邊）彎折。
- **特徵型別**：`miter_flange`（`sketch/sheetmetal_features.py`，邊鏈＋選填輪廓草圖＋gap／角隅釋放槽）、`hem`、`closed_corner`（`core/sheetmetal_more_features.py`）；`edge_flange` 新增 `start_offset`／`end_offset`／`width`／`relief_type`。皆有完整中文 schema（AI 可用）。GUI：鈑金分頁新增「斜接凸緣／摺邊／閉合角落」（圖示 `miter_flange.svg`、`hem.svg`、`closed_corner.svg`）。
- **平板型式視圖**（`drawing/flat_view.py`）：視圖 kind `flat`（上視座標、以展開外形中心為原點），外形與孔畫成實線、每道彎折一條中心線並標「B1 上 90° R2」；表格 kind `bend`（彎折、方向、角度、內半徑、BA，最後兩列板厚／K 與展開長寬）。指令 `flat_view_add`（`sheet_id`、`scale`、`position`、`with_bend_table`），視窗新增「平板型式」按鈕（只有鈑金零件啟用，圖示 `flat_view.svg`）。`ViewGeometry.bend_lines` 新欄位。
- **表面粗糙度**（`drawing/symbols.py`）：`surface_finish_layout(angle)`；符號尖端在表面（或延伸線）上、材料外側，長邊朝右上，橫線在長邊上，Ra 在橫線下；basic／required（封閉三角形）／prohibited（圓）；表面朝右或朝下時用延伸線、直立放置（朝下時延伸線依符號高度加長），其餘跟著邊線旋轉，文字從下方或右方可讀。
- **對齊剖面 3 點以上**：`aligned_zones`／`aligned_section_shape`（半平面分區）；指令 `view_aligned_section_add` 接受 `path`（≥3 點）或 `p1`／`center`／`p2`；GUI 工具第三點之後按住 Shift 繼續加點。
- **輔助視圖**：預設傾斜（圖面與父視圖箭頭對齊），`horizontal=true`（表單「旋轉到水平」、`view_edit horizontal`）轉成邊線水平；舊檔沒有此欄位維持水平。
- **自動排開與斷裂視圖**：候選位置以繪製座標取步長、排除斷裂縫、斷裂線算障礙。**孔表**：孔特徵＋沿視線方向的圓柱貫穿孔（由實體偵測，盲孔、凸台、圓弧不算），去重，不再有「所有圓」的後備。
- **驗證**：`tests/kernel/test_wave_aa_sheetmetal.py`（29）、`tests/core/test_wave_aa_features.py`、`tests/drawing/test_wave_aa.py`（23）、`tests/gui/test_wave_aa_ui.py`（5，真實 Qt）；更新 `test_wave_u_ui`（鈑金分頁清單）、`test_wave_w`（輔助視圖 horizontal、孔表尺寸文字）、`test_lazy_registration`、`test_rebuild`、`test_assistant_tools`。探測 `build/probe_wave_aa.py`＋`build/waveAA_*.png`（斜接、摺邊、閉合角落、平板型式視圖、四邊粗糙度符號放大、3／4 點對齊剖面、傾斜與水平輔助視圖）。
- **沒做／沒驗證**：teardrop／rolled 摺邊在 GUI 只用表單參數（沒有預覽）；轉角釋放槽（circular／square）只在斜接凸緣；平板型式視圖不處理多本體或有成形工具的鈑金，也沒有「彎折線畫兩條切線」的選項；對齊剖面 GUI 的 4 點路徑只在工具測試中驗證流程，沒有手動操作手感；`tests/gui/test_property_panel.py::test_form_is_generated_from_schema` 因 Wave AB 的 extrude `merge` 欄位失敗（非本 Wave）。

### Wave AB 實作備忘（輸入本體、直接編輯、多本體、圓角／倒角切換）
- **特徵型別**：`imported_body`（輸入N，BREP 文字＋zlib＋base64 存在 params，`merge=false` 時成為另一個本體）、`combine`（加入／切除／共同，`main`、`keep_tools`）、`split_body`（基準面或草圖封閉輪廓貫穿柱，`sketch/split_features.py`）、`move_body`（平移＋旋轉，可複製多份）、`delete_body`（`keep` 切換刪除／保留）、`move_face`、`offset_face`、`delete_face`（`kernel/direct_edit.py`）。伸長／旋轉加 `merge`（預設 true）、`scope`（all／selected）、`scope_bodies`；多本體切除逐本體做（`_cut_bodies`），因為重疊本體的體積恆等檢查會失敗。
- **指令**：`feature_retype`（原地換特徵型別，圓角↔倒角用，單一復原步驟）、`part_import_file`（`touches_files`，AI 看不到）。
- **本體參照**：`{"kind":"body","center":[x,y,z],"volume":v}`，以最近質心＋體積解析（`kernel/bodies.py`）；面的選取在本體框會自動換成所屬本體。
- **直接編輯演算法**：刪除面＝`BOPAlgo_RemoveFeatures`；偏移面＝`BRepOffset_MakeOffset`＋`SetOffsetOnFace`；移動面：與面法向平行且不旋轉時等同偏移，否則先 RemoveFeatures 取出特徵體積（凸台＝S−S0、孔＝S0−S）再變換後融合／切回。OCCT 7.9 沒有 `HashCode`，用 `hash(face.wrapped)`。
- **GUI**：`gui/kind_switch.py`（屬性面板頂端的類型下拉，固定／可變／面／完整圓角與倒角；跨型別切換延後到事件迴圈再重建表單）、`gui/body_ui.py`、`gui/body_tools.py`（特徵分頁三個小按鈕＋刪除／保留本體、「直接編輯」分頁、插入選單「本體」「直接編輯」「輸入檔案…」）、特徵樹「實體(N)」資料夾（兩個以上本體才顯示）、右鍵刪除／保留本體、開啟檔案支援 STEP／IGES；圓角群組按鈕的分割箭頭改用 `::menu-arrow` 樣式。
- **測試**：`tests/kernel/test_wave_ab_bodies.py`（12）、`test_wave_ab_direct_edit.py`（14）、`tests/core/test_wave_ab_features.py`（16）、`tests/gui/test_wave_ab_ui.py`（16）。全域清單測試（lazy registration、rebuild、assistant tools、版面分頁、`touches_files`）已更新。探測腳本 `build/probe_wave_ab.py`，截圖 `build/waveAB_*.png`。
- **沒做／限制**：（取代面、刪除並填補、3D 拖曳、sweep／loft／孔的 merge／scope 已於 Wave AE 補上）曲面分割工具；平面在自己平面內滑動（拒絕並提示）；移動面需把整個特徵（壁＋底）的面都選；兩次輸入同一檔會得到重疊本體；分割後兩本體共用的面，面選取歸第一個本體；`open_cad_file` 在匯入失敗時已替換掉原文件。

### Wave AE 實作備忘（螺紋、外觀、直接編輯補完）
- **螺紋資料**（`kernel/thread_data.py`，無 Qt）：ISO 公制粗牙／細牙 M2～M24（螺距、攻牙底孔、小徑）與錐管螺紋（Rc／NPT 風格表，錐度 1:16）；`metric_spec`、`pipe_spec`、`parse_size`；外螺紋牙深 0.6134P、內螺紋 0.5413P，牙側 30°。
- **孔**（`core/solid_features.py`）：`hole_type` 新增 `tapped`（螺紋孔，直徑預設攻牙底孔，`thread_size`／`thread_series`／`thread_depth`／`cosmetic`）與 `pipe_tapped`（錐孔，需盲孔）；孔表單選螺紋孔時自動帶入攻牙底孔直徑。孔也有 `scope`／`scope_bodies`；sweep、loft 加上 `merge`／`scope`。
- **裝飾螺紋**（特徵 `cosmetic_thread`，`core/thread_features.py`，不改實體）：3D 以虛線圓與虛線畫（`gui/thread_display.py`）；工程圖依 ISO 6410：端視圖細線 3/4 圓、側視圖細線（`drawing/threads.py`、`drawing/render.py`）；螺紋孔與裝飾螺紋也產生孔標註（`M6x1.0 ▽12`、`4X M6 貫穿` 風格，`drawing/feature_dims.py`）。
- **建模螺紋**（特徵 `thread`，`kernel/threads.py`）：OCC 螺旋掃出（`Wire.makeHelix`）切除或加料，內外螺紋、左旋。螺旋與圓柱的布林運算會隨起始相位失敗，所以試多個相位、以解析體積驗證結果（模糊容差 1e-4）。
- **取代面／刪除並填補**（`replace_face`、`delete_face mode=fill`，`kernel/direct_edit.py` 的 `replace_faces`／`fill_faces`）；**3D 拖曳**：`gui/face_handle.py`，開著移動面／偏移面表單且第一個面是平面時，面上出現橘色箭頭，拖曳寫入表單 `distance`／`translate` 即時預覽，按確定是一個復原步驟。
- **外觀**（`core/appearance.py`、指令 `part_appearance_set`、`Part.appearances` 存檔且可復原）：零件／本體／面三層（面 > 本體 > 零件 > 材質預設）、預設 matte／metal／chrome／plastic／rubber／glass（顏色、光澤、透明度）；材質依名稱與類別給預設光澤。3D 每個不同外觀一個表面 actor（`Scene.show_shape(looks=)`）。GUI：「外觀」分頁、右鍵「外觀…／清除外觀」。
- **另存影像**（檔案 → 另存影像…，`gui/image_export.py`）：離屏渲染，大小預設 1280x720～3840x2160 或自訂、白色／漸層／透明背景、超取樣（2～4 倍，渲染後方格平均）反鋸齒，不動畫面上的場景。
- **版面決定**：裝飾螺紋／螺紋兩個按鈕放在「直接編輯」分頁（和取代面在一起），因為「特徵」分頁再加按鈕會讓文字標籤被自動隱藏；插入選單也有。
- **測試**：`tests/core/test_wave_ae_threads.py`（24）、`tests/drawing/test_wave_ae_threads.py`（8）、`tests/kernel/test_wave_ae_direct_edit.py`（8）、`tests/gui/test_wave_ae_appearance.py`（16）、`tests/gui/test_wave_ae_ui.py`（9，真實 Qt、副螢幕）；因本 Wave 更新 `test_lazy_registration`、`test_rebuild`、`test_assistant_tools`、`test_wave_f_layout`（右鍵選單）、`test_wave_ab_ui`（直接編輯分頁）。探測 `build\probe_wave_ae.py`，截圖 `build\waveAE_*.png`（螺紋孔 3D 與工程圖標註、裝飾螺紋 3D 與工程圖、建模螺紋、面外觀、輸出影像 `waveAE_export.png`）。
- **沒做／限制**：沒有 PBR（只有 Phong 光澤）；外觀只有零件／本體／面三層（沒有特徵層，也不隨組態切換）；錐管螺紋不建模（只有錐孔＋標註）；螺旋布林在奇怪的幾何上可能失敗（回報錯誤）；取代面的側面沿法向直線延伸，平面工具視為無限平面；裝飾螺紋在剖面視圖與傾斜視圖不畫；孔標註一定含螺距；拖曳箭頭只對平面；`test_session_revert_in_group` 的 `touches_files` 清單失敗是別的 Wave（`cutlist_export_csv`）造成的，沒修；尚未重跑整個 `tests/gui`（只跑了本 Wave 與受影響檔）。

### Wave AD 實作備忘（曲面）
- **模型**：曲面實體 = `Part.shape`（Solid 或 Compound）裡不屬於任何 Solid 的自由面，彼此共邊的面算同一個曲面實體；實體在 Compound 前面，所以實體的面索引不變。`FeatureType.surface_aware`：曲面特徵拿到整個 Compound，其他幾何特徵只拿到實體（`Part._rebuild_uncached` 先 `split_surface_bodies`，建完再 `join_bodies` 接回曲面）。
- **特徵型別**：`sketch/surface_features.py`＝`extruded_surface`、`revolved_surface`、`swept_surface`、`lofted_surface`（`ruled`）、`planar_surface`、`trim_surface`（`mode` standard／mutual、`keep`、`pieces`＋`pieces_mode`、工具＝基準面／平面特徵／實體平面／曲面／草圖）；`core/surface_features.py`＝`offset_surface`、`fill_surface`（`tangent`）、`extend_surface`（linear／same_surface）、`knit_surface`（`try_solid`、`tolerance`）、`thicken`（side1／side2／both、`merge`）、`surface_cut`（`reverse`）、`delete_surface_faces`、`delete_surface`。核心演算法全在 `kernel/surfaces.py`（無 Qt）。
- **曲面參照**：`{"kind":"surface","center":[x,y,z],"area":a}`，以最近質心＋面積解析；面、邊沿用既有選取器；在曲面上點到的面代表整個曲面實體。
- **整合**：`kernel/bodies.py` `BodyInfo.kind`、`kernel/inspect.py` 有 `surfaces` 摘要、`kernel/measure.py` 質量屬性忽略曲面（只回傳面積）、`kernel/export.py` 的 STEP 含曲面（只有曲面的零件也能匯出）。
- **GUI**：`gui/surface_tools.py`（曲面分頁、插入 → 曲面選單、按鈕啟用狀態）、`gui/surface_ui.py`（表單表格、曲面參照說明）、特徵樹「曲面實體(N)」資料夾（右鍵刪除曲面實體）、`pick_scene`／`selection`／`selection_sync` 的 `surface` 選取種類、`scene.show_shape(surfaces=True)` 以兩面顯示、半透明加邊線；圖示 15 個 `gui/icons/surface*.svg`。
- **測試**：`tests/kernel/test_wave_ad_surfaces.py`（15）、`tests/core/test_wave_ad_features.py`（32）、`tests/gui/test_wave_ad_ui.py`（8）。探測 `build\probe_wave_ad.py`，截圖 `build\waveAD_*.png`（疊層拉伸曲面、修剪後縫織成實體、加厚、以曲面除料）。
- **沒做／限制**：填補曲面的曲率連續（G2）只有切線（G1）；延伸曲面 `same_surface` 對非解析曲面可能失敗並回報；相互修剪的區塊以點選取；曲面不參與組合件的碰撞／質量；表單沒有曲面的即時預覽高亮（有一般的預覽）；曲面的外觀（顏色）沿用零件顏色。
- **別的 Wave 造成的失敗（不是本 Wave）**：`test_lazy_registration`／`test_rebuild::test_registry_has_only_builtin_types_after_all_tests`（鈑金、焊件等型別）、`test_assistant_tools` 選取器測試（cosmetic_thread）、`test_wave_ab_ui` 直接編輯分頁（取代面）、`test_wave_f_layout`／`test_sketch_wave_e_ui`／`test_icons_command_manager` 的 特徵分頁按鈕清單與文字顯示（螺紋、外觀按鈕使「特徵」分頁太寬）。

### Wave Z 實作備忘（設定組態）
- **模型**（`core/configurations.py`，無 Qt）：零件永遠有基準組態（預設，可改名、不可刪），其他組態只存「相對基準的覆寫」：`params`（參數表值）、`features`（`{特徵id: {set:{鍵:值}, remove:[鍵]}}`，粒度是特徵參數的第一層鍵，所以草圖尺寸＝整個 `sketch` 值）、`suppressed`、`material`（有／無覆寫旗標）、`description`。**零件的 `features/params/material` 永遠是「使用中組態」的有效資料**（重建引擎、屬性表單、尺寸覆蓋層、AI 指令都不用改）；非基準組態啟用時 `PartConfigs._base` 留一份基準快照，`Part.to_dict` 寫出基準資料＋`configurations`，使用中組態的覆寫＝即時資料對基準快照的差異（`sync()`，每次序列化時重算）。因此任何指令改資料，在非預設組態下自動變成「此組態」的覆寫；舊檔沒有 `configurations` 欄位，只有預設。
- **指令**（`core/config_commands.py`，皆可復原、有中文 AI schema）：`config_add`（複製使用中或 `copy_from`，`activate`）、`config_rename`、`config_delete`（預設與使用中的不可刪）、`config_activate`、`config_set_value`（kind＝param／feature_param／suppressed／material／description，`clear`＝沿用預設；不用切換組態）、`design_table_set`（整張表一個復原步驟，失敗全部不套用，不存在的組態自動建立，空白儲存格＝沿用預設，`delete_missing`）、`design_table_get`（只讀，含可用欄位）。既有指令多了 `config_scope`（auto／this／all）：`feature_edit`、`param_set`、`feature_suppress`（預設 this，另有 `config` 指定組態）；auto＝預設組態啟用時等於所有組態（舊行為）、其他組態啟用時等於此組態。this＋預設組態啟用＝其他組態先保留舊值（`materialize_others`）；all＋非預設組態＝值寫回基準並清掉其他組態的覆寫（`commit_all`）。
- **設計表格欄位**（`core/design_table.py`）：`w`（參數）、`depth@特徵名稱`（特徵數值）、`c3@草圖名稱`（草圖尺寸，經 `sketch/config_dims.py` 重新求解；角度尺寸不支援）、`$壓縮@特徵`（儲存格 壓縮／恢復壓縮）、`$材質`、`$說明`。CSV 為 UTF-8 含 BOM，第一格是標籤，第一欄是組態名稱。
- **重建快取**：多組態零件的 `Part.rebuild` 以「特徵＋參數表＋回溯」內容雜湊為鍵，全域保留最近 8 組結果（切換回去、復原都不用重算）；只用於有多個組態的零件。
- **GUI**：左窗格第三個分頁「組態管理員」（`gui/configuration_manager.py`：列表、新增＝複製使用中並切換、重新命名、刪除、雙擊切換、說明欄可編輯、覆寫數；屬性表單或草圖開啟時停用）、`gui/design_table_dialog.py`（選擇欄位、新增／刪除列、匯入／匯出 CSV、套用；沒改過且與預設相同的儲存格維持「跟著預設」）、`gui/config_tools.py`（插入選單「設計表格…」）。尺寸覆蓋層修改數值時，零件有多個組態就問「此組態／所有組態」（預設此組態；測試可換 `overlay.ask_scope`）。特徵樹右鍵改成「壓縮／恢復壓縮」（顯示「已壓縮」），零件列顯示 `<組態>`。
- **使用端**：組合件零組件有 `config`（指令 `component_config_set`／`component_config_list`；`library.load(path, config)`、`library.configurations(path)`；樹的右鍵「組態」子選單，標題 `<組態>`）；BOM 以（檔案，組態）分列，名稱顯示為 `零件〔組態〕`，說明取該組態的說明。工程圖視圖有 `configuration`（指令 `view_configuration_set`，衍生視圖跟隨來源視圖；`source.configured_source`；屬性欄「零件組態」）。
- **測試**：`tests/core/test_wave_z_configs.py`（25）、`tests/assembly/test_wave_z_assembly.py`（5）、`tests/drawing/test_wave_z_drawing.py`（5）、`tests/gui/test_wave_z_ui.py`（10）、`tests/gui/test_wave_z_consumers_ui.py`（3，真實 Qt）；改了 `test_feature_tree`（壓縮用語）、`test_main_window`（左窗格四個分頁）。探測 `build/probe_wave_z.py`，截圖 `build/waveZ_*.png`。
- **沒做／限制**：草圖是整個 `sketch` 值當覆寫，所以在某組態改過草圖後，基準草圖的形狀變動（加線）不會傳進那個組態（只有尺寸值以外的差異會各自保留）；設計表格的草圖欄不含角度尺寸；`part_material_set` 沒有 `config_scope`（預設組態啟用時＝所有沒覆寫的組態跟著變）；重建快取不認外部檔案相依（匯入特徵若讀檔，改檔後切換組態可能用到舊結果）；組合件零組件選組態時，面／邊結合的參考是依該組態的形狀解析，組態間拓撲不同可能使結合失效；子組合件內零組件的組態只在 BOM 與形狀有效，樹裡沒有選單；工程圖的標題欄材質仍讀零件檔存檔時的組態；零件視窗沒有「另存組態成獨立零件」。

### Wave X 實作備忘（草圖文字、肋、圓頂、材質與質量屬性）
- **草圖文字**（`sketch/text.py`，無 Qt）：圖元 `Text`（`anchor` 點 id、`text`、`height`、`font`、`angle`、`bold`、`italic`、`width_factor`、`spacing`、`halign`、`curve` 圖元 id、`flip`）。輪廓用 OCP `StdPrs_BRepFont` 取字面，不需要 Qt；字型預設微軟正黑體，缺字逐字換 微軟雅黑／新細明體／宋體／Arial／Segoe UI，中文不會變方框；斜體是剪切變換。沿曲線排列：曲線弧長參數化，每個字以中點剛性放在切線上，錨點投影到曲線上決定起點。`sketch_to_faces` 把字面加進去，所以伸長／除料不用改。草圖工具「文字」＋左窗格文字表單（內容 400 ms 後套用、確認草圖時一併套用）。
- **肋**（`rib`，`sketch/rib_features.py`、`kernel/extra_ops.py`）：參數 `sketch`、`thickness`、`side`（both／one／other）、`direction`（parallel 平行於草圖／normal 垂直於草圖）、`flip`、`draft_angle`。平行：牆在草圖平面內，成長方向 = 法向 × 弦向（`flip` 反向），厚度在平面兩側，兩端沿切線延伸；垂直：曲線在平面內加厚再沿 ±法向伸長。工具體被實體切開後，只留碰到草圖曲線且碰到實體的部分。
- **圓頂**（`dome`，`core/extra_features.py`）：參數 `face`、`height`、`elliptical`、`reverse`。精確的球冠／半橢球（旋轉做出），底是面本身的圓／橢圓；其他形狀的面用外接橢圓近似，修剪到面的柱體後接合（凸）或切除（反向＝凹）。
- **材質**：`core/materials.py`（`Material`、`MaterialLibrary`、內建 18 種）、指令 `part_material_set`（`part_id`、`name`；空字串＝清除；給 `density` 等就是自訂材質）、`part_color_set`（`color` 或 null）；`Part.material`（快照 dict）與 `Part.color_override` 只在有值時才存檔。`gui/material_ui.py`＝`MaterialDialog`／`MaterialTools`（測試可換掉 `run_dialog`，避免開出模態視窗）。顯示顏色 `viewport_sync.body_color`。組合件 BOM 本來就讀 `Part.material["name"]`；新建工程圖時 `drawing/fileio.py` 從零件檔讀出材質名稱放進標題欄「材質」（只在建立時，之後可在屬性欄改）。
- **質量屬性**：`kernel/measure.mass_properties(shape, density)`（`BRepGProp`，體積校正成精確體積）、`mass_report`；慣性矩約定 I = ∫(r²δ − r rᵀ) dm，已用長方體、圓柱、L 形的解析值驗證；主軸用 `numpy.linalg.eigh`（升冪、右手系）。
- **測試**：`tests/sketch/test_wave_x_text.py`（33）、`tests/core/test_wave_x_features.py`（17）、`tests/core/test_wave_x_materials.py`（16）、`tests/kernel/test_wave_x_mass.py`（6）、`tests/drawing/test_wave_x_title_material.py`（2）、`tests/gui/test_wave_x_ui.py`（13，真實 Qt 平台）；探測 `build/probe_wave_x.py`，截圖 `build/waveX_*.png`。改了 `test_sketch_schema_strict`、`test_feature_tree`、`test_main_window`、`test_assistant_tools`（清單加入 text／dome／材質列）。
- **沒做／限制**：封閉輪廓裡的文字是獨立區域，不會變成島；平行肋假設曲線大致單調、只有一個成長方向；非圓形面的圓頂用外接橢圓近似；垂直肋有拔模時角落約有 0.4% 的圓角誤差；材質對話框的顏色選擇器（QColorDialog）沒有用真實滑鼠測過；材質沒有進組合件的質量／質心計算，也沒有進工程圖的自動更新；沒有熱處理、表面處理等其他屬性。
- 既有失敗（與本 Wave 無關）：`tests/gui/test_wave_f_layout.py::test_startup_layout_has_every_solidworks_region`（Wave U 加了「鈑金」分頁，清單要更新）。

### Wave W 實作備忘（工程圖：更多視圖與註記）
- **引擎**（`drawing/`，無 Qt）：`clip2d.py`（多邊形／帶狀裁剪，圓弧精確切開）、`breaks.py`（`BreakMap`：真實座標⇄斷裂後的繪製座標、斷裂線）、`special_views.py`（對齊剖面與局部剖視的實體切割、裁剪／斷裂後處理）、`symbols.py`（表面粗糙度、14 種幾何公差符號、基準特徵，全用一般圖元，PDF／DXF 自動可用，沒有新圖層）、`tables.py`（孔表、修訂表）、`view_commands.py`、`annotation_commands.py`（指令延遲註冊，與 `commands.register_commands` 一起載入）。資料：`view["aux"]`（輔助視圖，`kind:"auxiliary"`）、對齊剖面＝`section` 加 `aligned:true` 與三點 `path`、`view["broken_out"]`、`view["breaks"]`、`view["crop"]`、`drawing["annotations"]`（id 前綴 `anno`）、`dim["tol"]`、表格 `kind: hole／revision／general`。
- **新指令（26）**：`view_auxiliary_add`、`view_aligned_section_add`、`view_broken_out_add／edit／delete`、`view_break_add／edit／delete`、`view_crop_set／clear`、`surface_finish_add`、`gdt_add`、`datum_add`、`annotation_edit／delete`、`dimension_tolerance_set`、`hole_table_add／edit`、`revision_table_add`、`revision_row_add`、`general_table_add`、`table_cell_set`、`table_row_add／delete`、`table_column_add／delete`；全是 `drawing_only`、可復原、有中文 schema。
- **斷裂視圖**：被拿掉的長條在視圖座標（真實模型座標）裁掉，繪製時兩半靠攏、留 `gap`（圖紙 mm）；`view_transform` 變成非線性，`view_inverse`（GUI 的 `to_local`）反向。尺寸仍綁真實點，所以跨斷裂的尺寸顯示真實長度；DXF 的 DIMENSION 在斷裂視圖上改寫成字面文字（實體自己的點是縮短後的，量測值會錯）。
- **GUI**（`gui/drawing/`）：`tools_w.py`（11 個工具）、`forms_w.py`（註記／表格／視圖特徵／尺寸公差表單）、`panels.py` 樹與屬性欄、`window.py` 動作與選單，新分頁「註記」、插入選單；`gui/icons/` 11 個新 SVG。圓形範圍＝兩下點擊，Shift＋第一下＝封閉雲形線（按兩下或 Enter 結束）。
- **測試**：`tests/drawing/test_wave_w.py`（40）、`tests/gui/test_wave_w_ui.py`（11，真實 Qt 平台）；探測 `build/probe_wave_w.py`，截圖 `build/waveW_*.png`（頁面圖由場景離屏繪出，`waveW_window_*.png` 是副螢幕上的視窗截圖）。
- **沒做／限制**：輔助視圖在圖紙上以參考邊水平顯示（不傾斜）；對齊剖面只支援兩段剖面線（三點）、旋轉軸平行於父視圖視線；局部剖視只能做在模型、投影、輔助視圖，斷裂可加在模型、投影、剖面、輔助視圖（細部放大圖與攤平佈線圖不行）；孔表的孔來自孔特徵，沒有孔特徵時才用視圖上看得到的圓；自動排開標註不認斷裂視圖；DXF 的尺寸公差靠 MTEXT 堆疊碼（`\S上^下;`），各 CAD 顯示可能不同；幾何公差框的基準不檢查是否存在對應的基準特徵符號；真 AI 沒有實測；輔助視圖預設位置在很擠的圖頁上可能與父視圖重疊（可拖曳）。
- 既有失敗（與本 Wave 無關）：`tests/core/test_lazy_registration.py`（3）與 `tests/llm/test_assistant_tools.py`（2，schema 內的 `selector` 與特徵清單）因 Wave X 的 dome／rib 等特徵失敗。

### Wave U 實作備忘（鈑金）
- **模型**（`kernel/sheetmetal.py`，無 Qt）：R 一律是內半徑、T 板厚、K 係數；彎折展開量 `BA = π·(R+K·T)·角度/180`。`bent_profile`（開放線串→折彎實體）、`edge_flange`（邊線凸緣）、`sketched_bend`（沿草圖線折彎）、`flat_pattern`（從 B-rep 展開）。邊線凸緣位置：材料在內／材料在外／彎折在外，長度可由外側虛擬交點、內側虛擬交點或切線端起算。
- **特徵型別**：`sheet_metal`（不產生幾何，參數存在零件一份：板厚、彎折半徑、K 係數、釋放槽類型／比例；`core/sheetmetal_features.py`）、`edge_flange`、`base_flange`、`sketched_bend`（後兩者在 `sketch/sheetmetal_features.py`），皆走 lazy provider；AI 的 `feature_add__<type>` 自動產生，說明為中文。
- **指令**（`core/sheetmetal_commands.py`）：`flat_pattern_info`、`flat_pattern_set`（view_only；不可展平的零件會拒絕）、`flat_pattern_export_dxf`（touches_files，不開放給 LLM）。展平狀態在 `document.runtime["flat_pattern"]`，**不存檔**。DXF（`core/sheetmetal_export.py`）：OUTLINE、BEND（虛線）、BEND_NOTES 三圖層，註記如「上 90° R2」。
- **展平演算法**：在薄板同一側取相切連續的面，以最大平面為底（同大時取 +z 側），沿彎折圓柱做 BFS，每個彎折以展平空間的軸旋轉 ±θ 再平移 BA；彎折帶涵蓋整個圓柱軸向範圍，各片熔合成外形面；「上／下」相對底面。
- **GUI**（`gui/sheetmetal.py`）：新分頁「鈑金」（基材凸緣、邊線凸緣、繪製的彎折、展平、匯出展平圖樣、鈑金參數；SVG 圖示）與「插入 → 鈑金」子選單；「基材凸緣」若零件還沒有鈑金參數會先開「鈑金參數」表單、確認後再開基材凸緣表單（取消會一併取消）。特徵管理員多一個虛擬的「平板型式」項目（雙擊切換、右鍵匯出 DXF）。編輯 `sheet_metal` 時不會把模型回溯到該特徵之前（`WHOLE_PART_TYPES`）。
- **測試**：`tests/kernel/test_wave_u_sheetmetal.py`（51）、`tests/core/test_wave_u_features.py`（21）、`tests/gui/test_wave_u_ui.py`（14）；探測腳本 `build\probe_wave_u.py`，截圖 `build\waveU_*.png`、`build\waveU_bracket_flat.dxf`。
- **沒做／限制**：斜接凸緣、摺邊／閉合轉角沒做；邊線凸緣一定佔滿整條邊（沒有部分寬度）；釋放槽只有矩形，且轉角處略過；繪製的彎折用平板的包圍範圍決定彎折區；彎折角 ≥ 180° 不支援、特徵樹有環的鈑金不可展平；開放輪廓草圖只能是直線串（不分岔）；基材凸緣必須是零件的第一個實體；開放輪廓的板厚方向是從 (u,v) 較小端點出發的左側（「反向」翻轉）。
- 其他 Wave 的既有失敗（與本 Wave 無關）：Wave X 的 dome／rib／text 讓 `test_lazy_registration`、`test_rebuild`、`test_assistant_tools` 的清單類測試失敗；`kernel/measure.py` 當時有語法錯誤；Wave W 的工程圖指令提供者載入錯誤。

### Wave V 實作備忘（組合件進階結合、子組合件、BOM、碰撞偵測）
- **新結合類型**（`assembly/couplings.py`，無 Qt）：`width`（4 個平面，槽的中面與凸耳中面重合）、`symmetric`（2 個圖元＋1 個鏡射面，同向自動判斷）、`path`（點沿同一零件邊線鏈的折線，邊線取樣約 1 mm）、`gear`（比率＝半徑比，`flip`＝內齒輪同向）、`rack_pinion`（齒條沿邊線方向移動 ＝ 2πr × 角度／2π）、`screw`（右旋，螺距）。`Mate.refs` 依類型 2～12 個。耦合結合的角度只知道 mod 2π，所以每個 `Coupling` 存「展開後的錨點角度」，求解收斂後才更新（`commit_couplings`）；軸向、符號、相位存在 `Mate.data`。
- **範圍限制**：`Mate.limit_min/limit_max`（距離、角度；`mate_add/mate_edit` 的 `min`/`max`/`clear_limits`）。殘差是單邊 hinge；有限差分 Jacobian 跨過折點會讓 LM 停滯，所以 `solve()` 用 active set：違反的界線暫時釘成等式再解。動作研究的驅動結合會清掉自己的限制。
- **拖曳與動作研究**：`drag_pose(refine=True)` 多一段不含 hold 項的 LM，耦合的零組件才會精確到目標；`MotionStudy` 有耦合時把每步切成 ≤ 20°，避免大角度跳到錯誤分支。馬達轉齒輪甲，齒輪乙依比率轉（探測：A −112.5°、B −135°，B＋2A＝0）；齒條 r=10 轉 180° 移動 31.416 mm。
- **子組合件**：`component_insert` 接受 `.shasm`；`library.load` 把子組合件的各零組件（解算後）合成一個 Compound，預設剛性。快取戳記含所有相依檔案，內含自己（循環）會報「循環」。結合可以選子組合件裡面的面（compound 的面選取器）。特徵樹縮排顯示巢狀的零組件（右鍵「開啟子組合件」）。存檔用相對路徑，資料夾搬家後仍可開啟（測過）。
- **BOM**（`assembly/bom.py`、`gui/assembly/bom_panel.py`、指令 `bom_info`／`bom_export`）：模式 頂層／縮排／僅零件（數量逐層相乘）；說明與材質取自零件的 `material`（Wave X）。CSV 是 UTF-8 含 BOM。面板在動作研究面板下面，隨編輯更新。
- **碰撞偵測**（`assembly/collision.py`、`drag.py`）：世界 AABB → OCC `BRepExtrema_DistShapeShape` → 共同體積 > 容差才算碰撞；拖曳開始時已重疊的配對忽略；`swept()` 防止一步穿牆。「停止於碰撞」模式在第一次接觸二分 4 次，被擋時維持最後的好姿態；「標示」模式讓零件穿過並以紅色標出重疊體積。「評估」選單／分頁的「碰撞偵測」與「停止於碰撞」。
- **測試**：`tests/assembly/test_wave_v_mates.py`（35）、`test_wave_v_sub_bom.py`（16）、`test_wave_v_collision.py`（9）、`tests/gui/test_wave_v_ui.py`（11，真實 Qt 平台）；探測 `build/probe_wave_v.py`＋`build/waveV_*.png`（gear_motor、rack_pinion、width_mate、subassembly_twice、bom_panel、collision_drag_stopped）。
- **已知缺口／沒驗證**：（彈性子組合件、組合件層級 3D 曲線的路徑結合、子組合件內零組件個別結合已於 Wave Y 完成）；非整數比率超過一圈後重新開檔只保留 mod 圈數；`tests/assembly/test_routing_avoid.py::test_preview_goes_around_obstacles_too_and_stays_fast`（Wave P）在這台機器耗時 136～270 ms（限制 100 ms），時間花在 `routing_avoid.find_corners` 的 A*（已於 Wave Y 改善到約 12 ms）；`tests/llm/test_assistant_tools.py`、`tests/core/test_lazy_registration.py` 的 5 個失敗來自其他 Wave 加的 `text`／`dome`／`sketch_pattern` 清單，沒有改。

### Wave T 實作備忘（零件特徵缺口）
- **掃出**（`sketch/sweep_features.py`、`kernel/sweep.py`）：新參數 `orientation`（follow_path／keep_normal／twist）、`twist_angle`、`guides`（最多 2 條草圖）、薄壁（開放輪廓＝帶狀）。有引導線或扭轉時走 `sweep_sections`（沿路徑取 12～90 個截面，旋轉最小化座標系，1 條引導線＝相似變換、2 條＝線性映射，再疊層拉伸）；路徑需 G1 平滑。
- **疊層拉伸**（`kernel/loft.py`，新）：`guides`、`start/end_tangency`（none／normal／direction／face）＋`*_direction`／`*_faces`／`*_length`（≤2.5）。引導線時輪廓先取樣並配對（循環位移／反向）；邊數不同只有在沒有引導線時可行。
- **複製排列**（`sketch/pattern_features.py`，新）：`curve_pattern`（草圖或邊、count、equal_spacing／spacing、align_to_source／follow_curve、reverse、skip）與 `sketch_pattern`（草圖點與圓／弧／橢圓圓心，reference＝centroid／origin／point）；原件在曲線離種子最近的端點。
- **圓角**（`kernel/solid_ops.py`）：`fillet_type` constant／variable（`radii` 每個頂點一個，順序＝字典序較小端點先，`reverse` 反轉）／face（`faces`＋`faces2`）／full（兩側面＋`center_face`，半徑＝間距/2×(1−1e-6)）。變動圓角中間的半徑律不是嚴格線性（與線性解析值差約 2%）。
- **伸長／旋轉／孔**：開放輪廓薄壁（inside／outside／mid）、斜向穿透（`extrude_faces(inclined=True)`，沿方向量長度）、孔可放在圓柱面（`points` 為 [x,y,z] 世界座標，投影到曲面沿內法線鑽）、旋轉軸 `{"kind":"sketch_line","line":id}`（屬性面板在軸欄位下有草圖直線下拉）。
- GUI：屬性面板條件式欄位、`radii`／方向數值欄、特徵樹圖示、指令列兩顆新鈕（與直線複製排列同組）、引導／排列草圖不再另外畫線。
- 測試：`tests/kernel/test_wave_t_solid_ops.py`（16）、`tests/core/test_wave_t_features.py`（29）、`tests/gui/test_wave_t_ui.py`（10，真實 Qt）；`tests/llm/test_assistant_tools.py` 的 selector 白名單加入 curve_pattern、loft。探測 `build/probe_wave_t.py`，截圖 `build/waveT_*.png`。
- **沒做／限制**：中心線疊層拉伸；面圓角只支援相鄰面組（不橋接間隙）；完整圓角只支援平行平面側面；疊層拉伸引導線需邊數相同；面相切用每個取樣點的方向、轉角處取平均；旋轉軸只能從表單清單選（不能在 3D 直接點草圖線）；曲線／草圖導出複製排列與既有複製排列一樣重播特徵增減的材料。

### Wave S 實作備忘（雲形線／橢圓：修剪、延伸、偏移、關係、表單、連動轉換）
- **新檔**：`sketch/pcurve.py`（參數曲線介面：點、導數、曲率、最近點、交點；雲形線＝段序號＋t、橢圓＝角度）與 `sketch/curve_ops.py`（修剪／延伸／偏移）。`ops.trim_*`／`extend_*`／`offset_entities` 遇到雲形線或橢圓就轉到這裡；直線、圓、圓弧也能被雲形線／橢圓切。
- **修剪**：雲形線用交點把 Bézier 鏈切開，新端點帶釘住的切線控制點（`Δu·導數/新弦長`），被刪掉的通過點與其控制點一併移除，`point_on`／重合限制轉移給保留的那一段；封閉雲形線切一刀＝開放、兩刀以上＝多段。完整橢圓兩刀以上→部分橢圓；部分橢圓可再切成共用中心／長短軸點的多段。交點永遠建新點（不重用橢圓自己的軸端點，否則求解器會判成多餘）。`ops.trim_at` 之後呼叫 `_drop_self_point_on` 移除端點落在自己身上的多餘 `point_on`。
- **延伸**：部分橢圓端點延伸到下一個交點；雲形線端點沿外插曲線延伸（最多一段長）到交點，加一個通過點，舊曲線不變（重算保留的控制點導數）。
- **偏移**：取樣精確偏移曲線再迭代加密到 `OFFSET_TOLERANCE`（12～128 點），結果是雲形線（封閉橢圓→封閉雲形線）；偏移距離大於曲率半徑會報「太大」；雙向／建構線選項照舊；訊息裡不提「連動」，因為它是固定複本。
- **關係**：`point_on(點, 雲形線)`——線性化成釘在最近點的切線（隱藏固定線）＋外圈重新求解至間隙 ≤1e-8（≤12 次）；`point_on(點, 橢圓)`——重用 trammel（5 條限制）；拖曳目標會先投影到曲線。`tangent(雲形線, 圓)`：端點在圓上（幾何上或 point_on 限制）即可，任意位置相切；方向檢查：求解後若切線控制點朝反方向會鏡射回來（拖曳中、外部參考、已被其他限制管的不動），加入相切時也先鏡射；等曲率沒做。限制條件名稱：「點在雲形線上」「點在橢圓上」（`relation_label_for`）。
- **求解器修正**：所有 `PT_ON_LINE` 改 `PT_LINE_DISTANCE=0`（漂移的根因：SolveSpace 的 PT_ON_LINE 即使已滿足仍會讓線與點沿線滑動）；點到線距離依目前側選正負號；被釘住且已在曲線上的 `point_on` 不產生方程式（否則「多餘」）；被釘住卻不在曲線上＝衝突（`inconsistent`）。
- **屬性欄**：雲形線表格（X、Y、力度、角度，封閉核取方塊；在沒有控制點的列輸入力度／角度會自動加控制點；一次編輯＝一個復原步驟）；橢圓表單（中心 X/Y 平移整個橢圓、長／短軸半徑＝在軸線上加距離尺寸、長軸角度＝角度尺寸）。工作區方法 `spline_rows`／`set_spline_value`／`set_spline_closed`／`ellipse_values`／`set_ellipse_value`。
- **連動轉換**：外部參考新增 kind `ellipse`（傾斜圓邊線與橢圓邊取投影共軛半徑的主軸；幾乎正圓就當圓／圓弧）與 `spline`（BSpline 邊取樣 16 點）；重建時重新解析、重解。
- **驗證**：`tests/sketch/test_wave_s_engine.py`（23）、`tests/gui/test_wave_s_ui.py`（10，真實 Qt）；既有 `tests/sketch`（1164）與 11 個草圖 GUI 檔（272）通過。探測 `build/probe_wave_s.py`，截圖 `build/waveS_*.png`（修剪、偏移橢圓、點在雲形線上、雲形線表單、連動轉換橢圓）。
- 沒驗證到：真人拖曳手感、很複雜的多段雲形線修剪後的外觀誤差（最多約 0.06 mm）、其他草圖來源的雲形線／橢圓轉換不連動、偏移雲形線（約 50 個通過點）的自由度很多（99），要完全定義得自己加尺寸。

### Wave N 實作備忘（工程圖尺寸升級）
- **模型項目**（`drawing/feature_dims.py`，由 `model_items.model_dimensions` 呼叫）：用 `Part.traces`（特徵前後形狀）找出特徵做了什麼——孔取「移除的實體」的重心當孔中心（所以孔排列／鏡射的副本也算，`4X` 前綴＝實例數），圓角找新出現的圓柱面、倒角找新出現的平面（只認平面倒角）、薄殼找開口面的環形面、拔模找拔模後的平面。新增尺寸型別 `callout`（引線＋多行文字；`annotate._callout`），`DIM_TYPES`／`dimension_add` 的 enum 不變（AI 只能經 `dimension_import_model` 產生）。每個特徵只放在**第一個**同時「看得到真實大小」且「在 HLR 可見線裡找得到對應圓／弧／線」的視圖（`once=True`；草圖尺寸與拉伸深度維持舊行為：每個符合平面的視圖都放）。旋轉角度只處理單向、<180°、軸為草圖線；`edge_distance` 轉成對齊／水平／垂直尺寸（圓用最近／最遠邊或圓心）。
- **重新吸附**：模型項目不再只靠匯入時存的座標——`drawing/resolve.py` 在每次 `render_sheet` 時用 `ref`（特徵＋草圖尺寸／參數／callout）向目前的零件重算 `fresh_items`（每個載入的零件快取在 `ModelSource.cache`），找不到就懸置。手動尺寸與中心符號線在建立時（`dimension_add`／`dimension_edit pts`／`center_mark_add`）若每個點都落在模型頂點（邊端點）或圓心上，就存 `attach.anchors`：每個 anchor 是 `kernel.references.edge_reference` 的邊選取器＋`at`（`end`＝沿 `dir` 方向的那一端、`center`＝圓心與半徑；`drawing/anchors.py`）。只要有一點不在頂點上就維持舊的純座標尺寸（舊 `.shdrw` 不受影響）。**渲染不寫文件**：存的座標是「基準」，顯示時尺寸線位置＝存的 `placement`＋點的位移平均（拖曳尺寸仍直接改 `placement`，匯入更新時一併換新基準）。懸置時用存的座標與數值畫出、圖層 `DANGLING`（橄欖色，DXF 也有此圖層）、`SheetRender.dangling[owner]` 帶原因；`dimension_reattach`（綁到最後顯示位置或給 `pts`）可救手動尺寸，模型項目請「重新匯入」（會清掉懸置的）。
- **爆炸狀態視圖**（Wave M 加的 `assembly.explode`）：模型視角的 `exploded: true`（`view_add`／`view_standard_add`／`view_edit`，屬性欄「以爆炸狀態顯示」），投影／剖面／細部視圖跟隨來源視圖（`views.is_exploded`／`view_source`）；`source.exploded_source` 用 `explode_offsets`＋`exploded_poses` 重新擺零件，座標原點仍用組合狀態的包圍盒中心（切換時視圖不跳位置），零件號球的目標點也用爆炸後的位置。組合件沒有爆炸步驟時等於沒作用。
- 測試：`tests/drawing/test_wave_n.py`（16）、`tests/gui/test_wave_n_ui.py`（4，真實 Qt 平台）；探測 `build/probe_wave_n.py`（板＋4X 孔＋圓角＋倒角→模型項目→改寬度與孔徑→跟著更新→刪倒角→懸置），截圖 `build/waveN_1_model_items.png`／`waveN_2_followed.png`／`waveN_3_dangling.png`。
- **沒做／限制**：DXF 仍把尺寸拆成基本圖元（沒寫 `DIMENSION` 實體）；錨點只認頂點與圓心（邊中點、邊上任意點、曲線交點不認，所以標在這些位置的尺寸維持舊的座標型）；頂點的身分是「它所在的邊」，上游特徵改動該邊（例如刪掉倒角、圓角吃掉頂點）就會懸置；剖面／細部視圖上的手動尺寸幾乎不會吸附；組合件圖的尺寸不吸附；拔模只標註文字（`拔模 3°`，不是角度尺寸）、薄殼壁厚用水平尺寸量開口環的右側壁、只處理平面倒角與直線邊的圓角（圓邊圓角是環面，不處理）；孔標註的引線預設指向最外圈圓、不迴避其他尺寸（可拖曳）；沒用真實 CAD 零件驗證（只用測試用零件）。

### Wave R 實作備忘（工程圖補強）
- **邊線錨點**（`drawing/anchors.py` 重寫）：錨點多了 `at: "line"`（整條直邊，`dir` 指出哪一端是 head）。`attach.mode`：省略＝一個錨點對一個點；`distance`＝[點或平行邊, 第二條邊]，點取第一條邊的中點、第二點是它在第二條邊上的垂足（兩條平行邊之間的距離、點到線距離）；`angle`＝兩條邊，頂點＝兩邊在視圖上的交點（可以是虛擬頂點，平行了就懸置）、兩個遠端取 `dir` 指向的那一端。邊長＝同一條邊的兩個 `end` 錨點（`attach_length`）。`dimension_add` 新參數 `edge`：`length`（兩點是同一條邊的兩端）／`between`（邊與邊的距離、夾角）時優先綁邊；省略時先試頂點、失敗再試邊（AI 與舊流程不變）。智慧型尺寸工具點到直線時自動帶 `edge`。建立時 `pts` 會立刻換成由邊算出的值（基準＝解出來的點）。圓弧半徑／直徑＝既有的 `center` 錨點。剖面／細部視圖用同一套（座標框相同）；原模型沒有的邊（剖切產生的輪廓）不會吸附。
- **組合件**：錨點帶 `component`（零組件 id），參照做在零件自己的形狀上、再乘零組件目前的姿態（`SourceComponent.pose`；`dir` 存零件座標），所以零組件被拖動、結合改變時尺寸跟著走；零組件被刪除就懸置（訊息「所參照的零組件已不存在…」）。爆炸視圖用爆炸後的姿態（`resolve` 用 `view_source`）。中心符號線一樣支援組合件。
- **DXF**：`prims.DimEntity`＋`annotate.dim_entity` 把每個尺寸輸出成定義（`SheetRender.dim_entities`），`dxf.py` 寫成 `DIMENSION`（線性、對齊＝旋轉線性、半徑、直徑、3 點角度；`.render()` 產生顯示區塊）；尺寸樣式 `SHINCAD`（字高 3.5、箭頭 3、尺寸界線偏移 1／超出 2、文字在線上）；視圖比例用 `dimlfac = 1/比例` 讓 CAD 顯示模型值（量測值是紙面值）；使用者取代文字的 `<DIM>` 轉成 `<>`；懸置尺寸在 `DANGLING` 圖層。孔／圓角／倒角標註寫成 `LEADER`＋`MTEXT`。R2000 的 MTEXT 把非 Latin 字寫成 U+XXXX 跳脫序列（AutoCAD 認得；ezdxf 讀回不會自動解，測試自己解）。檔案仍是 R2000（`AC1015`）。
- **AI 面板**：`ChatPanel(drawing=True)`；`build_toolset(include_drawing=True)` 只給 `drawing_only` 且不碰檔案的指令（沒有零件／組合件工具）；`DRAWING_SYSTEM_PROMPT`；`summarize_document` 加 `drawing`（圖頁、視圖、尺寸清單）；`gui/drawing/ai_context.py` 給目前圖頁、使用中的工具與選取項目；`DrawingController` 有 `locked`／`set_locked`（助手執行時拒絕編輯與復原，同組合件視窗）。視窗右側任務窗格＋檢視選單「任務窗格」。
- **剖面**：`section = {p1, p2, flip, path?}`；`path`＝偏移剖面折線（切割段與垂直轉折段交替，第一段與最後一段必須是切割段、沿第一段方向前進；`model.section_steps` 驗證）。切割＝各段半空間盒聯集∩模型（`views._section_shape`），影線取每個切割平面上的面，轉折處的牆邊（在剖面視圖上是一條垂直線）會被濾掉不畫。父視圖標記在每個轉折處與兩端畫粗線、兩端畫箭頭。`view["hatch"] = {angle, spacing}`（剖面線角度、圖紙 mm 間距，預設 45°／3）：`view_section_add`／`view_edit` 的 `hatch_angle`／`hatch_spacing`、`section_path`；屬性欄有兩個數字欄；剖面視圖工具按住 Shift 再按＝加入轉折點。沒做對齊剖面（旋轉到同一平面）。
- **自動排開**（`drawing/layout.py`）：尺寸多了 `auto: true`（匯入的模型項目、沒給 `placement` 的 `dimension_add`；`dimension_edit placement`／拖曳會清掉）。`dimension_import_model` 結束時與新指令 `dimension_declutter`（`view_id`／`sheet_id`）對 auto 尺寸做貪婪排位：候選位置（圓形標註繞圓心每 15° 取四種半徑；線性尺寸沿法向每 7 mm 疊）依與目前位置的距離排序，取第一個沒碰撞的，否則取碰撞最少的；障礙＝本頁所有視圖曲線（格子索引）、手動尺寸、已排好的尺寸；引線在尖端 2 mm 內與圓周上不算碰撞。
- 測試：`tests/drawing/test_wave_r.py`（14）、`tests/gui/test_wave_r_ui.py`（9，真實 Qt 平台）；改了 `test_drawing_engine.py` 的 DXF 測試（尺寸文字現在在 DIMENSION 區塊的 MTEXT 裡）；探測 `build/probe_wave_r.py`（截圖 `build/waveR_*.png`）。
- **沒做／限制**：對齊剖面；偏移剖面的轉折只能是垂直轉折；邊錨點遇到圓角後變成曲線的邊（橢圓弧）不吸附；半徑／直徑只認面對視圖的圓；`between` 的距離與角度要兩條邊都是直線；自動排開是貪婪法，不保證全域最佳，也不處理零件號球、表格與不同視圖尺寸的互相穿越；DXF 的引線用 LEADER 不用 MULTILEADER（R2000 沒有）；真 AI 沒有實測（只用假客戶端）；`tests/llm/test_assistant_tools.py::test_selectors_are_only_offered_by_the_reference_consuming_tools` 在 `feature_add__loft` 失敗（Wave T 的區域，與本 Wave 無關）。

### Wave K 實作備忘（打包）
- **建置**：`packaging/shincad.spec` + `packaging/build.ps1`（只清 `build\pyinstaller` 與 `dist\ShinCAD`，`build\` 其他檔案保留；PyInstaller 訊息 `-WARN`）。入口是 `__main__` → `launcher.main`，所以凍結版也有啟動畫面（用 `build\probe_wave_k.py`（不進版控）在副螢幕啟動凍結版、不搶焦點，截圖 `build\waveK_frozen_splash.png`／`waveK_frozen.png` 驗證）。`collect_submodules("shincad")` 涵蓋以字串動態載入的外掛（`_plugins`、`core.commands._COMMAND_PROVIDERS`、`llm.claude_client` 的 `.claude_transport`）——這些載入失敗會被吞掉，所以自我測試的 `providers` 項目專門檢查指令與特徵型別真的註冊了。`anthropic`（`collect_submodules`，略過 bedrock／vertex／foundry）、`httpx2`、`httpcore2` 等隱含匯入都在 spec 裡；舊版「打包版載不到 Claude 套件」的問題已解。
- **只有一個 exe（`ShinCAD.exe`，console 子系統）**：原本做了無命令視窗版（runw）加 console 版兩個 exe，但這台電腦的趨勢科技（Ntrtscan）會在建置完一分鐘內把 runw 版 `ShinCAD.exe` 刪掉（連複製出去的也刪；console 版與簡單的 runw 範例不會）。所以改成單一 console exe：雙擊時（沒有參數、且這個行程獨佔該 console）`__main__._release_own_console` 呼叫 `FreeConsole` 並把 stdout／stderr 改寫到 `%LOCALAPPDATA%\ShinCAD\shincad.log`；從終端機執行則保留 console，`--selftest`／`--screenshot` 照常印出。代價：雙擊瞬間會閃一下黑視窗。`build.ps1` 在 `ShinCAD.exe` 不見時會明講可能是防毒軟體刪的。
- **瘦身 838.5 MB → 476.1 MB（-43%）**，zip 147.9 MB：
  - `import cadquery` 在最上層 import `casadi`（組合件約束求解）、`nlopt`（草圖求解），ShinCAD 完全不呼叫；`numba`／`scipy`／`llvmlite` 只在 `cadquery.vis`／`jupyter_tools`／`nurbs` 的函式內被靜態分析抓到、執行時永遠不會走到。spec 排除它們（連同 PIL、matplotlib、trame、wslink、yaml、aiohttp、pytest…），`packaging/rthook_stubs.py`（runtime hook）把 `casadi`／`nlopt` 換成「能 import、一用就丟明確錯誤」的替身。不能改成直接用 OCP：`cadquery.Shape` 型別遍及 core／assembly／drawing 數十個檔案。
  - `import cadquery` 載入 `OCP.IVtkOCC`，後者需要名為 `vtk` 的模組（匯總 VTK 全部 ~200 MB 的 DLL，PyInstaller 因此全收）。凍結版排除 `vtk`，runtime hook 登記一個只含 `vtkCommonCore`＋`vtkCommonDataModel` 的小 `vtk` 模組（`toVtkPolyData` 仍可用，已測）。GUI 改用 `shincad/gui/vtk_api.py`（明列用到的 VTK 類別並匯入 OpenGL2／FreeType／InteractionStyle／RenderingUI 等註冊用模組），11 個檔案的 `import vtk` 換成 `from shincad.gui import vtk_api as vtk`；新用到的 VTK 類別要加進 `vtk_api`；`tests/test_architecture.py::test_src_never_imports_the_vtk_aggregator` 禁止 src 內 `import vtk`。結果 `vtk.libs` 264→171 MB、`vtkmodules` 42→27 MB。
  - Qt：排除 QtOpenGL／QtNetwork／QtQml／QtQuick／QtPdf 與其外掛拖進來的 DLL（虛擬鍵盤、PDF 影像格式、TLS）、只留 zh_TW／en 翻譯，PySide6 102→64 MB。仍保留 `opengl32sw.dll`（20 MB，沒有顯卡驅動時的軟體 OpenGL）。
  - 剩下的大頭：`vtk.libs` 171（`vtkCommonCore` 47、`vtkFiltersCore` 21、`vtkRenderingVolume` 12 是 RenderingOpenGL2 的相依）、OCP 84＋`cadquery_ocp.libs` 62（OpenCASCADE 本體）、PySide6 64、`numpy.libs` 20。
- **自我測試（`ShinCAD.exe --selftest`，`src/shincad/selftest.py`，14 項）**：原有 7 項＋`providers`（外掛與指令註冊）、`part`（草圖→伸長→圓角、存檔重開體積相同、STEP 匯出再匯入、STL）、`assembly`（兩零組件＋平面結合、存檔重開）、`drawing`（標準三視圖＋模型尺寸、DXF、存檔、`DrawingController` 開啟後匯出 PDF）、`routing`（兩個內建連接器、一條佈線、一條電線有長度；電線庫路徑換成暫存目錄，不碰使用者的 `wires.json`）、`claude_sdk`（匯入 SDK 與 transport，不送請求）、`gui_modules`（主視窗、AI 對話面板、組合件／工程圖視窗可 import，圖示 >50 個找得到，Qt SVG 外掛與 zh_TW 翻譯在）。任何一項失敗退出碼 1。原始碼與凍結版都通過。
- **開發者選項**：環境變數 `SHINCAD_SECONDARY_SCREEN=1` 讓 `ShinCAD.exe`（或原始碼啟動）的所有視窗開在非主螢幕且不搶焦點（`gui/screen_hint.py`，與 `tests/gui/screen_placement.py` 同一做法的複本，因為測試目錄不會被打包）。
- **沒驗證到**：乾淨電腦（沒裝 Python／VC++ 可轉散發套件）執行（VCRUNTIME140 等已隨附）；沒有顯卡的機器；其他 DPI／語系；SmartScreen／其他防毒軟體的反應；真實 API 呼叫（只驗證 SDK 能 import）；沒有 .ico 圖示（exe 用預設圖示）；沒有檔案關聯。使用說明裡的操作步驟是依現有選單文字與 PROGRESS 撰寫，沒有逐步實機照做。

### Wave J 實作備忘（工程圖）
- 資料：`Document.drawing_data`（純 dict：`model`、`sheets`、`views`、`dimensions`、`marks`、`notes`、`balloons`、`tables`、`title`、`projection`），所以快照式復原／存檔沿用；`.shdrw` 由 `drawing/fileio.py` 讀寫（模型路徑存相對路徑）。`CommandSpec.drawing_only` 標記工程圖指令，`build_toolset` 不會給零件／組合件助手。
- 引擎（`src/shincad/drawing/`，不 import Qt）：`model.py`（常數、視圖座標框 `resolve_frame`、剖面／投影方向）、`source.py`（載入零件／組合件成形狀，戳記快取）、`views.py`（`compute_view`，48 筆 LRU）、`geom2d.py`（曲線工具、重疊扣除、圓裁切、剖面線）、`prims.py`（Qt 場景與 DXF 共用的圖元模型）、`render.py`（圖框、標題欄、表格、視圖、標註圖元）、`annotate.py`、`model_items.py`、`bom.py`、`harness.py`、`picking.py`、`dxf.py`、`commands.py`。核心 HLR 在 `kernel/hlr.py`（`HLRBRep_Algo`，隱藏線落在可見線上的部分在 2D 扣除）。
- 視圖座標＝模型 mm（x 向右、y 向上，原點＝模型包圍盒中心）；紙面座標 `pos + (p - offset) * scale`。第一角／第三角只差在投影視圖的方位對調。剖面保留箭頭側、切面用半空間盒裁切；細部放大圖是父視圖曲線裁切到圓內（不重新 HLR）。
- GUI（`gui/drawing/`）：`controller.py`（文件、Session、復原）、`scene.py`（`SheetScene`／`DrawingView`，文字用 `QPainterPath` 輪廓）、`tools.py`（選取、各放置／標註工具）、`panels.py`（圖頁特徵樹、屬性欄、工具面板）、`window.py`、`pdf.py`、`setup_dialog.py`。`gui/windows.py` 的 `open_drawing_window`／`new_drawing_flow` 串接新建與「從零件建立工程圖」。
- 測試：`tests/kernel/test_hlr.py`（4）、`tests/drawing/test_drawing_engine.py`（37）、`tests/drawing/test_picking.py`（6）、`tests/gui/test_drawing_window.py`（23，真實 Qt 平台，放副螢幕）；探測腳本 `build/probe_wave_j.py`（截圖 `build/waveJ_*.png`，PDF 轉 PNG `build/waveJ_plate_pdf.png`）。
- 已知缺口（Wave N 已補：`edge_distance`、孔／圓角／倒角等模型項目、尺寸重新吸附；Wave R 已補：組合件尺寸吸附、偏移剖面與剖面線角度／間距、DXF DIMENSION 實體、工程圖視窗 AI 面板）：組合件尺寸只能手動標（也不會重新吸附）；剖面不支援偏移／轉折／對齊剖面；細部放大圖由父視圖曲線衍生；剖面線只有單一角度；PDF 文字是輪廓；DXF 尺寸拆成基本圖元（沒有 DIMENSION 實體）；攤平佈線表格欄位固定；工程圖視窗沒有 AI 面板；剖面視圖第一下點擊必須落在父視圖框（外加 2 mm）內。

### Wave M 實作備忘（爆炸視圖、基準面結合、角度結合）
- 角度結合（`assembly/solver.py` `_angle_residual`）：殘差改成幾何角 `atan2(|d1×d2|, d1·d2) − θ`（平面—直線則是線對面的角，`atan2(d1·d2, |d1×d2|)`），梯度到處長度 1，不再像 cos／sin 在 0°／180°（平面—直線是 90°）梯度為 0；目標剛好在錐頂（0°、180°）時改用平行／反向平行的向量方程式，自由度回報也正確（移除 2 個而不是 0 個）。值先化到 [0°, 180°]（`value` 超出範圍時等同其圓錐，和以前的 cos 一樣），參數名稱不變，舊檔照常載入。從錐頂起算的第一步方向由有限差分決定（任意但固定）；沒有「對角度取正負號」的表示，所以從 +30° 掃到 −30° 是鏡射回來而不是轉到另一側。`measure_angle` 供結合表單取初值。
- 基準面／原點結合：`MateRef` 新增 `ref_plane`／`ref_axis`（`feature` 欄位，`name` 只是顯示名稱快取）；`PartLibrary.datums(path)` 讀出零件裡的基準面／基準軸特徵（`PartDatum`）；`entity_from_ref(ref, shape, datums)`。GUI：`gui/assembly/datums.py`（每個零組件的 `DatumItem`、`ComponentDatumDisplay`、Pick 鍵規則：組合件自己的 `datum_plane/key=top`、`origin/key=""`；零組件的 `"<零組件 id>:<名稱或特徵 id>"`）、`picking.py`（`set_datum_items`：只有「正在顯示」的可以點，全部都可高亮；原點像頂點一樣被面擋住時不可點）、`tree.py`（零組件底下的原點／基準面／參考幾何）、`mate_panel.py`、`window.py`（檢視選單、飛出式特徵樹 `FlyoutTree`）。
- 爆炸視圖：`assembly/model.py` `ExplodeStep`／`ExplodeView`（方向三選一：`axis`、`vector`、`ref`＝MateRef，隨零組件位姿換算）；`assembly/explode.py`（`explode_offsets`、`exploded_poses`，自動間隔依方向上的位置排序）；`assembly/explode_commands.py`。顯示：`AssemblyDisplay.set_explode(offsets, scale)`（`set_poses` 收的是求解後位姿，爆炸在裡面加，所以拖曳、動作研究、結合預覽都自動顯示爆炸；`pose_listeners` 讓零組件基準面跟著動）；拖曳爆炸中的零組件時 `AssemblyPicker.offset_of` 把抓取點換算回求解座標。GUI：`explode_panel.py`（表單與預覽）、`explode_triad.py`（箭頭繪製與點選：螢幕距離 10 px，距離＝滑鼠射線最近的軸上點）、`window.py` 的動畫（`QTimer` 30 ms、24 格、smoothstep；測試環境 `SHINCAD_VIEW_ANIMATION=0` 時直接跳到結果，`explode_animation_enabled` 可改）。`explode_animate` 指令只改狀態（與 `explode_toggle` 相同），動畫在視窗播放。
- 測試：`tests/assembly/test_angle_mate_stable.py`（24）、`tests/assembly/test_wave_m_engine.py`（14）、`tests/gui/test_wave_m_ui.py`（13，真實 Qt 平台）；探測腳本 `build/probe_wave_m.py`（截圖 `build/waveM_*.png`）。
- 已知缺口：**工程圖不能「以爆炸狀態顯示」**（`src/shincad/drawing` 由另一個 Wave 負責，沒有碰；引擎已提供 `explode_offsets`，工程圖載入組合件時套用 `exploded_poses` 即可）；爆炸方向沒有在 3D 直接拖到任意方向（只能三軸箭頭或選邊／面／軸）；爆炸步驟的零組件不能是子組合件（沒有子組合件）；爆炸直線是零組件包圍盒中心的直線，不是 SolidWorks 的折線；多個零組件的自動間隔只沿單一方向；（角度結合的正負號已於 Wave Q 完成）檢視選單裡組合件的「基準面／原點」與零組件的是分開的開關（零組件預設隱藏）；步驟名稱預設「步驟N」，沒有「爆炸視圖」改名。

### Wave Q 實作備忘（組合件結合與佈線補強）
- **有正負號的角度結合**：`Mate.ref_dir`（新欄位，存在第一個參考的零組件座標；沒有零組件時為世界座標，只在有值時寫進檔案）是角度的參考旋轉軸；`Constraint.ref_dir` 有值時殘差是 `wrap(atan2(軸·(d1×u), d1·u) − 目標)`，+30° 與 −30° 是不同姿態，動作研究可從 −90° 連續掃到 +90°（0°／±180° 仍用平行／反向平行的向量方程式）。`flip`＝SolidWorks 的「反向尺寸」（目標取負；平面—直線也是）。新結合建立時（`settle_mate` → `reference_axis_for`）取目前兩方向的外積當參考軸，所以「目前角度為正」，最近解就是原本那側；平行時取固定的垂直方向。舊檔沒有 `ref_dir` ＝ 舊的無號行為（最近的鏡射解）；`mate_edit` 對舊角度結合設負值或 flip 時才轉成有號。`measure_angle` 有 `ref_dir` 時回傳有號角度。結合面板：角度的「反向尺寸」勾選、值範圍 −180～180。
- **相切**：平面–圓柱面（原有）、平面–球面、圓柱面–圓柱面（平行軸，外切；勾「內切」＝`flip`，中心距 |r1−r2|）、圓柱面–球面、球面–球面。球面實體是帶半徑的 `point`。平面—圓柱／球面的對齊（在平面法線哪一側）改由目前位置判斷（`auto_alignment`），不再看軸向與法線的點積。不支援的組合（平面–平面、無半徑的直線邊或頂點）回中文錯誤並列出可用組合（`solver.tangent_error`、`TANGENT_HELP`）。面板的建議類型：平面＋球面、圓柱＋球面、球面＋球面也會建議相切。
- **佈線障礙物取真實形狀**：`assembly/routing_voxels.py`（無 Qt）——零件曲面三角化一次（依 shape 快取，零件座標），密集取樣，依姿態轉到世界座標、沿法線往材料側推一點點放進格子；格線＝頂點座標（≤14 條，稜柱形零件如平板、L、U 形精確分解）或均勻格（旋轉、曲面零件，16→2 格依序嘗試）；挑總體積最小且 ≤24 個方盒的結果。外面到不了的格子算實心，但靠近「外側取樣點」的封閉空腔保持空（可穿進密閉空殼內部）。`Obstacle.parts` 是這些方盒（`boxes()` 展開），`component_obstacles(assembly, shape_of, poses=None, fine=True)`；`fine=False` ＝每個零組件一個盒（舊行為）。避障（`AvoidSpec.leg_boxes`）逐方盒判斷；細格搜尋格線超過 `FINE_MAX_GRID`（40 萬）時退回整體盒子（`GridTooLarge`）。20 個零組件（含 U／L 形）求解 < 1 s（測試）。
- **折線／曲線避障**：`_with_corners` 對 polyline／spline 在「直線會撞到零組件」的那一段插入 A* 航點（其他段不動）；曲線另外取樣檢查（距離 ≥ 線束半徑＋½ 間隙），先試原曲線，不行才用繞行航點並剃掉不必要的航點，仍碰到就加大間隙重試，最後退回不避障曲線並警告。避障預設仍是 `avoid=true`，所以舊的折線／曲線佈線若穿過零組件，現在會被繞開（可關）；佈線表單的「避開零組件」對三種方式都可用。
- **拖曳預覽**：`preview_paths`（`preview_routes` 是它的簡化版）回傳 `PreviewPath(points, bad)`；`poses` 裡移動過的零組件，其障礙物跟著移（平移＝直接位移方盒；旋轉最多 3 個重建，其餘轉角點重新取盒），所以「不屬於這條佈線但被拖到它旁邊」的零組件也會讓佈線即時繞開（沒有變化的不重畫）。`bad`＝彎折半徑小於電線最小彎折半徑（`rr.required_bend`）的區段（與完整求解同一個空間規則；曲線取樣曲率半徑），`RoutingDisplay` 把它畫成較粗的紅管（`preview_violations`、`_bad_actors`）。
- 測試：`tests/assembly/test_wave_q_mates.py`（24）、`tests/assembly/test_wave_q_routing.py`（15）、`tests/gui/test_wave_q_ui.py`（4，真實 Qt 平台）；更新 `test_assembly_window.py`（圓柱–圓柱相切現在可用）、`test_wave_p_ui.py`（折線也可避障）；探測腳本 `build/probe_wave_q.py`（截圖 `build/waveQ_*.png`：±30° 角度、圓柱相切、穿過 U 形槽的佈線、繞過高塊的曲線、紅色彎折違規預覽）。
- 已知缺口／沒驗證：球面相切只有引擎層測試（沒有用真實球形零件走過指令）；錐面也被當圓柱（半徑取面的 `radius`，不對）；（角度結合參考方向的小箭頭與「反向」已於 Wave Y 完成）；障礙物格子是保守的（旋轉零件、曲面零件會多佔一點，窄於格子的縫穿不過去）；取樣面積很大的零件（數千個三角形）第一次建立障礙物較慢（之後依姿態快取）；預覽的紅段只是「彎折空間不足」，沒有檢查避障後的圓角靠近零件；曲線避障的繞行航點是正交 A* 角點，曲線可能比最短路徑繞更遠；密閉空殼內部可穿進去，但殼上的小孔（小於格子）不會被當成入口。

### Wave O 實作備忘（雲形線、橢圓、連動轉換圖元）
- **雲形線 `Spline(points, closed, tangents, construction)`**：曲線只由通過點（與可選的切線控制點）決定，求解器完全不碰曲線本身——只求解那些點。曲線是通過各點的三次 Bézier 鏈（`sketch/spline.py`：弦長參數、C2 自然樣條的三對角求解，封閉用週期解；有控制點的位置把切線釘成「控制點 − 通過點」，力度取相鄰弦長平均）。相切（`tangent` 加 spline 的組合）作用在雲形線端點與另一圖元端點重合處，用隱藏的「通過點→控制點」線平行直線／垂直圓弧半徑／平行另一條雲形線的控制點線；缺控制點會自動建立（`add_constraint` 失敗時還原）。端點未重合時中文訊息要求先加重合。
- **橢圓 `Ellipse(center, major, minor, major_axis, minor_axis, start, end)`**：三個點決定橢圓（中心、長軸端、短軸端；a = 中心到長軸端、b = 短軸端在長軸垂直方向的分量），兩條自帶建構線 `major_axis`／`minor_axis` 讓半徑／角度可標；求解器自動加隱藏的垂直限制，部分橢圓的兩端點用 trammel（隱藏滑動點＋三個 PT_ON_LINE＋兩個等長）限制在橢圓上，每個端點剩 1 個自由度（沿橢圓）。自由度：完整橢圓 5、部分 7。
- **輪廓**：雲形線／橢圓是「poly」曲線（密集折線做距離、射線、包圍盒、自交檢查；面積用 Green 積分算精確值），OCC 邊是單一 3 次 BSpline／`makeEllipse`；面積驗證改用 `BRepGProp.SurfaceProperties_s(…, 1e-10, True)`（OCC 預設 `Area()` 在樣條邊界不準）。自交、洞、與直線圍區域都有測試。
- **連動轉換圖元**：沿用 Wave G 的外部參考（`Sketch._converted`，`externals[...]["convert"]=true`）。轉換出的實體是一般（非建構）幾何，但固定在求解器裡（與外部參考相同）、計入包圍盒、不會被 `remove_unused_externals` 清掉；`reference_members()` 只含純參考（紫色虛線），轉換圖元畫成一般線並帶「在邊線上」圖示（`on_edge.svg`，id 前綴 `link:`，不是限制條件、點不到）。重建時 `_follow_externals` 重新解析來源並重解；來源懸置的訊息為「轉換圖元的來源「…」失效（懸置）…」。`ConvertItem.sources` 與 `external.convert_sources_for_edge` 決定哪些邊可連動（單一直線／圓／圓弧）；其他仍走舊的固定複本。`Sketch.break_links()`／右鍵「中斷連結」把選取的轉換圖元（含其端點被選）變成一般圖元。舊檔案不含 `convert` 欄位，載入後維持原樣。
- **編輯器**：`SplineTool`／`EllipseTool`／`PartialEllipseTool`（`tools_draw.py`）；草圖分頁新增「橢圓／部分橢圓」下拉與「雲形線」鈕（圖示 `spline.svg`、`ellipse.svg`、`ellipse_partial.svg`）；點雲形線通過點右鍵有「加入／移除切線控制點」；智慧尺寸點橢圓曲線改標最近的軸線、點雲形線出中文提示；選取工具可拖曳雲形線整條或單點、橢圓整個。
- **AI**：草圖參數 schema 新增 `spline {points, closed?, tangents?}`、`ellipse {center, major, minor, major_axis?, minor_axis?, start?, end?}`，外部參考項目可加 `convert: true`。
- **驗證**：`tests/sketch/test_wave_o_engine.py`（21）、`tests/gui/test_wave_o_ui.py`（17）、`tests/llm/test_assistant_tools.py` 期望值更新；`build/probe_wave_o.py`＋`build/waveO_*.png`（雲形線封閉 → 拉伸，體積與面積積分差 2.5e-6；橢圓標註 30／14 → 切除體積與 π·a·b·深度差 2e-7 相對；面上轉換邊線 → 改母草圖寬度 40→55，轉換草圖跟著變 55）。
- 沒驗證到：真實使用者拖曳控制點的手感、很扁的橢圓與部分橢圓在特殊位置（端點在軸端）的求解穩定度、雲形線與圓相切、連動轉換圖元在「面被重新命名／拓樸改變很大」時的重新找回成功率（沿用 Wave G 的 edge 參考，限制相同）。

### Wave P 實作備忘（佈線即時跟隨、避障自動佈線）
- 避障：`assembly/routing_avoid.py`（無 Qt）。障礙物＝每個零組件在世界座標的軸向包圍盒（`component_obstacles`）；佈線自己的起點、終點、經過的接頭／線夾零組件不算。每一段（航點之間）先用原本的正交角點檢查，沒撞到就**完全沿用舊結果**；撞到才在「逃逸格線」上跑 A*（格線座標＝端點與各障礙盒膨脹後的面，另加端點±轉彎最短直線長；成本＝長度＋每個彎 `10+R`；兩彎之間直線至少 `2R` 讓圓角放得下；有泛洪連通檢查，封閉時立刻判無路）。間隙＝線束半徑＋「間隙」欄；端點本來就離障礙更近時，那一段只要求端點有的距離。圓角會往內切，所以圓角離障礙小於線束半徑時以多 0.41R 的膨脹重搜一次。找不到路、或避障後的圓角放不下時退回直接正交路徑，`RouteResult.warnings`／`PathResult.warnings` 以中文點名擋住的零組件，並進 `RoutingResult.messages`（→ 指令結果的 `warnings`、AI 助手看得到）。
- 資料／指令：`Route.avoid`（預設 true）、`Route.clearance`（預設 3 mm），非預設值才寫進檔案；`route_create`／`route_edit` 新增 `avoid`、`clearance`（含完整中文 schema），`route_create/edit` 回傳 `warnings`，`routing_info` 也列出。
- 即時跟隨：`assembly/routing_preview.py` 的 `preview_routes(assembly, poses, vias, solved, obstacles)` 只重算被動到的佈線（中心線折線，無圓角檢查，避障沿用上一次解的障礙盒位置；約 20 ms／次含搜尋）。GUI：`RoutingDisplay.request_preview`（節流 30 Hz，來不及的最後一次由單發 QTimer 補畫）以 8 邊細管取代完整管體，連接點標記與引出線用使用者矩陣跟著零組件動；`window._poses_drawn` 掛在 `AssemblyDisplay.pose_listeners`（所以拖曳、動作研究都會跟隨），經過點拖曳在 `_via_drag_move`。放開時照舊走 `component_move`／`route_move_via`（一個復原步驟）完整重算並重畫。
- 爆炸視圖：佈線跟著**未爆炸**的解，所以爆炸中整個佈線繪圖（管、標記）隱藏（`RoutingDisplay.set_hidden`），收合後恢復；沒有做「佈線隨爆炸位移」。
- 表單：`route_panel.py` 新增「避開零組件」核取方塊、「間隙」、「從清單選點」下拉（`零組件名稱 – 連接點名稱（連接點／佈線點）`）＋「加入」（`add_selected_point`）。
- 測試：`tests/assembly/test_routing_avoid.py`（16）、`tests/gui/test_wave_p_ui.py`（9，真實 Qt 平台）；探測腳本 `build/probe_wave_p.py`（截圖 `build/waveP_*.png`）。
- 已知缺口：（障礙物真實形狀、折線／曲線避障、拖曳預覽用其他零組件的拖曳姿態與彎折違規紅段已於 Wave Q 完成）；避障只保證路徑段，電線穿過線夾與線夾所在零組件之間不另外檢查；拖曳預覽用的障礙盒是拖曳開始前的位置（被拖的零組件對「其他」佈線不會即時變成新障礙）；預覽沒有圓角與彎折半徑檢查，錯誤要放開才看到；佈線搜尋沒有考慮「線束沿著零件表面走」的偏好；預覽用 30 Hz 節流，零組件很多時障礙搜尋可能略超過 33 ms。

### Wave L 實作備忘（電氣佈線、組合件 AI 面板、圓弧條件）
- 資料：佈線存在 `Document.assembly_data` 的 `routes`／`wires`／`extra_pct`（只在非空時寫出，舊檔相容）；型別化檢視 `assembly/routing_model.py`（`Route`、`RouteNode`、`WireAssignment`、`WireEnd`、`Routing`）。零件節點存「零組件 id＋零件裡連接點／佈線點的特徵 id」，所以隨零組件位姿移動；經過點存世界座標。求解結果放 `Document.runtime["routing"]`（`routing_solve.solve_routing`，掛在結合求解之後的 rebuild hook）。
- 零件特徵：`core/routing_features.py`（`cpoint`、`rpoint`，`produces_geometry=False`，結果放 `Part.resolved`）；`assembly/library.py` 的 `PartLibrary.routing_points(path)` 讀出（`PartPoint`）。
- 路徑：`assembly/routing_path.py`——錨點→航點（連接點引出 `max(stub, r+2)`；線夾前後直線段 `r+4`）→正交轉角（六種軸向順序取轉彎成本最小，折返加罰）→圓角（鄰近轉角共用 0.5 的空間，可用半徑小於最小彎折半徑就報錯）；曲線模式用 OCC 樣條（端點切線、不經過引出尖端），以取樣的外接圓半徑檢查曲率；本體用 `kernel.sweep.sweep_faces`（follow_path，失敗退到新的 `"frenet"` 方向）。兩階段求解：先估各佈線的需求彎折半徑與直徑，再排路徑與長度。
- 網路與電線：`routing_solve.py`——節點＝連接點／佈線點／經過點（0.5 mm 內合併為一個分岔），Dijkstra 最短路徑；長度＝沿路徑節點位置差總和 ×（1＋額外 %）；電纜只算一次直徑；線夾檢查用束徑對 `inner_diameter`。
- 輸出：`routing_outputs.py`（CSV 解析／輸出、攤平 DXF）；電線庫 `routing_wires.py`；內建零件 `routing_parts.py`。指令在 `routing_commands.py`（失敗時 Session 還原快照，不留半成品）。
- GUI：`gui/assembly/routing_display.py`（管狀路徑、藍／綠／黃標記、螢幕空間點選）、`route_panel.py`（佈線表單）、`wire_dialogs.py`（電線指派、電線庫）、`tree.py`（電氣佈線資料夾）、`picker.py`（新增 `handle_begin/move/end` 掛鉤，經過點拖曳走這條路）、`window.py`（佈線分頁、選單、點選／拖曳接線）。零件視窗：`property_panel.py`（`cpoint`／`rpoint` 選取框與腳位欄）、`main_window.py`（插入 → 電氣佈線）。
- 草圖圓弧條件：限制類型 `edge_distance`（`Constraint.conditions`，每個圖元 `center/min/max/""`）；求解器用隱藏的 `PT_ON_CIRCLE`＋共線／垂徑建構點，點到線的有號距離由初始所在側決定正負；值 0 改成相切／點在圓上（相碰的最近點會讓系統奇異）。GUI：`DimensionTool.arc_choice/edge_clicks`（面板按鈕與 Shift 點擊）。
- 測試：`tests/assembly/test_routing.py`（28）、`tests/gui/test_assembly_routing_ui.py`、`tests/gui/test_routing_part_ui.py`、`tests/gui/test_assembly_chat.py`、`tests/gui/test_sketch_arc_conditions.py`；探測腳本 `build/probe_wave_l.py`（截圖 `build/waveL_*.png`）。
- 已知缺口：攤平佈線除了 DXF，也可在工程圖放成圖頁（Wave J，靜態表格欄位）；（零組件拖曳、經過點拖曳的即時跟隨與「從清單選連接點」已在 Wave P 完成）；電纜以單一束徑走同一路徑，不模擬芯線扭絞；沒有線夾自動吸附或剝線／端子標示；（自動佈線避開零件已在 Wave P 完成，限制見 Wave P 備忘）；樣條模式沒有逐段彎折半徑下限的自動放寬；部分未用真實 CAD 零件驗證（只用內建零件）。

### Wave I 實作備忘（組合件）
- 資料：組合件存在 `Document.assembly_data`（純 dict），所以既有的快照式復原／存檔不用改；型別化檢視在 `assembly/model.py`（`Assembly`、`Component`、`Mate`、`Motor`、`MateRef`）。`Document.runtime`（不存檔）放求解狀態與警告；`Document.rebuild_hooks`（類別層級）在 `rebuild_all` 尾端呼叫，`assembly/problem.py` 註冊求解器。`core/commands.default_registry()` 用字串延遲載入 `shincad.assembly.commands`，所以 `core` 沒有靜態 import `assembly`。
- 求解器（`assembly/solver.py`，numpy，無新相依）：每個零組件一個剛體（4x4）；平面／直線／點三種實體；殘差依結合類型與實體種類配對；Levenberg-Marquardt、有限差分 Jacobian；自由度用中央差分 Jacobian 的 SVD 秩（區分旋轉與平移）；衝突診斷（`diagnose`）一個一個加結合，找出第一個無法同時滿足者與相關的先前結合（多餘但相容的結合不算衝突）。拖曳（`drag_point`／`drag_pose`）用保持項＋最後只含結合的修正解。
- 持久結合參照：`MateRef`（面／邊／頂點／基準面／原點／零組件，加 `kernel.references` 的選取器），零件重建後仍找得到；找不到時狀態列出中文原因，該結合被標為錯誤而不是整個組合件失敗。同向／反向對齊在建立時就定下（`settle_mate`），鎖定結合記下相對位姿。
- 零件載入：`assembly/library.py` 的 `PartLibrary` 以 (mtime, size) 判斷檔案是否變動。
- 動作：`assembly/motion.py` 的 `MotionStudy`（馬達或結合驅動、暖啟動、大步長自動細分）；干涉：`assembly/interference.py`。
- GUI（`gui/assembly/`）：`window.py`（`AssemblyWindow`）、`controller.py`、`tree.py`、`mate_panel.py`、`motion_panel.py`、`picker.py`（滑鼠）、`picking.py`（合併全部零組件的選取場景）、`display.py`（每個零組件一組 actor，用 `SetUserMatrix` 移動，拖曳時不重新三角化）。`gui/camera.py` 新增左鍵拖曳掛鉤（`on_left_drag_begin/on_left_drag/on_left_drag_end`）。`gui/windows.py` 管理所有視窗；`gui/new_document_dialog.py` 是 零件／組合件 對話框。`tests/gui/conftest.py` 加了自動套用的 fixture，把 `windows.ask_new_kind` 換成回傳「零件」，否則觸發「新建」的舊測試會卡在對話框。
- 測試：`tests/assembly/`（求解器 17、指令與檔案 18）、`tests/gui/test_assembly_window.py`（18）。
- 已知缺口：（相切已於 Wave Q 擴充）；「開啟零件」開新的零件視窗。（組合件 AI 面板已於 Wave L 完成；角度結合 0°／180° 奇異、GUI 點選基準面／原點、爆炸視圖已於 Wave M 完成。）

### Wave H 實作備忘（AI 對話面板）
- 檔案：`gui/chat_panel.py`（面板、對話流程、工具行文字）、`gui/chat_widgets.py`（自動調高的文字、泡泡、工具行、通知、輸入框）、`gui/chat_markdown.py`（Markdown 簡易轉 Qt 富文字，所有文字都先跳脫）、`gui/chat_runner.py`（工作執行緒與 `GuiExecutor`）、`gui/ai_selection.py`（選取轉文字）。`main_window.py` 只接線：`ChatPanel(controller, selection)`、`can_start`（草圖／表單開著就擋）、設定視窗存檔後 `settings_changed()`、`closeEvent` 先 `chat_panel.shutdown()`、`_refresh_state` 在 `controller.locked` 時停用編輯動作。
- 執行緒：`ModelingAssistant.run` 在 daemon 執行緒；助理對文件的所有讀寫經 `GuiExecutor`（佇列訊號送到 GUI 執行緒執行、工作緒等結果）。事件經佇列訊號回 GUI。GUI 執行緒從不等工作緒，除了關閉：`shutdown()` 先 `stop_and_wait()`（取消後用本地事件迴圈等請求自己結束，上限 5 秒，會正常關閉復原群組），再關閉 executor（之後的工作一律拒絕、未開始的不執行）。卡在網路的工作緒是 daemon，隨程式結束。
- 鎖定：`DocumentController.set_locked(原因)`；鎖定時 `execute`／`execute_checked`／`undo`／`redo` 回傳失敗並發 `error` 訊息、`new`／`open` 丟 RuntimeError（選單動作已停用，這只是保險）。助理直接用 `Session`，不受鎖定影響。3D 視窗右鍵「編輯特徵」仍能開表單，但鎖定期間確定會被拒絕。
- 助理層小改：`ModelingAssistant(context_provider=…)`（每個請求開始時經 executor 取一段文字，放在使用者訊息的 `<selection>` 區塊；上限 3000 字元；提供者出錯會被忽略）、`history_chars()`、`compact_history(keep_turns=2)`（舊回合的工具結果 >300 字元換成一行、舊的 `<model_state>`／`<selection>` 區塊移除；忙碌中會丟 RuntimeError）、系統提示改成「沒有對應工具就不要假裝」（舊版寫圓角、旋轉等做不到，已過時）並說明 `<selection>`。
- 選取的描述：面（類型、面積、中心、法向、半徑）、邊（類型、長度、中點、半徑）＋`reference_from_pick` 的持久參照（和特徵表單存的同一種）；基準面、特徵（id、名稱、型別）；最多 12 項。
- 預設的「有沒有金鑰」檢查只看設定、金鑰檔是否存在與環境變數是否有值，不解密金鑰；`tests/gui/conftest.py` 在所有 GUI 測試把它換成假的，所以測試不會讀到你真正的金鑰或設定。
- 測試：`tests/gui/test_chat_panel.py`（21，假客戶端 `tests/gui/chat_fakes.py`）、`test_chat_window.py`（7，真主視窗）、`test_chat_markdown.py`、`test_ai_selection.py`、`tests/llm/test_assistant_context_compact.py`。`QTest.keyClicks` 送非 ASCII 字會讓程序直接中止，測試改用 `insertPlainText`。
- 已知缺口：沒有「重新產生／編輯上一則」；對話不存檔（關掉就沒了）；每回合只在開始時看一次選取（請求中途改選取，助理不會知道）；token 只顯示數量，不換算費用；壓縮是粗略的（沒有摘要）；不支援貼圖片。

### AI 助手手動測試清單（用真金鑰，約幾美分）
1. 「工具 → AI 助手設定…」存入金鑰、按測試連線；開右側「AI 助手」分頁，上方應顯示模型 `claude-sonnet-5-5`，沒有「尚未設定金鑰」提示。
2. 輸入「畫一個 100×60×20 的板子，四角各一個 M6 柱孔」按 Enter：字應逐步出現；出現「✓ 新增特徵 …」行；3D 視窗邊做邊更新；結束後特徵樹有方塊與孔、體積約 115,700 mm³（100×60×20 減四個孔）；底下有本次與累計 token。展開工具行看參數與結果。
3. 按一次 Ctrl+Z：整個 AI 步驟（板子與孔）一次消失；編輯選單的復原文字是「復原 AI：畫一個 100×60×20 的板子…」。Ctrl+Y 重做會全部回來。
4. 在 3D 點板子的一條邊（或一個面），輸入「把選取的邊倒角 2 mm」（或「這個面上打一個直徑 8 的孔」）：助理應用選到的那個面／邊，不是別處。
5. 送出一個長請求後立刻按「停止」：狀態應很快變「已停止」，不會當掉；已套用的特徵保留，Ctrl+Z 一次還原；之後還能繼續對話。請求進行中確認復原／新增／特徵樹是灰的。
6. 斷網（或把設定裡的位址改錯）再送出：應出現紅色中文錯誤與「重試」鈕，不出現金鑰字樣；恢復後按重試成功。
7. 請求進行中直接關視窗：不應當機或跳出錯誤；（有未存檔會照常問要不要存）。
8. 連續做五、六輪修改（「把板子加厚到 30」「孔改成 M8」…），確認它會修改既有特徵而不是重建；多輪之後看是否出現「對話已很長…已省略」的說明，且之後仍能正確修改。
9. 「新對話」按鈕清空畫面與 token 累計；開新檔案後對話也自動重新開始。

### Wave G 實作備忘（啟動畫面、檢視動畫、外部參考尺寸）
- 啟動：`__main__` → `launcher.py`（輕量，不匯入 VTK／CadQuery）；`Startup` 顯示 `gui/splash.py`（`StartupSplash`，只用 QtWidgets），背景執行緒依序匯入 `background_stages()`，主執行緒建 `MainWindow(settings, progress=…)`（建構中的步驟文字經 `progress` 回呼）。`shincad.app.main` 的 GUI 分支轉給 `launcher.main_gui`；`--selftest`／`--screenshot` 仍在 `app.py`。
- 忙碌指示：`core/document.py` 的模組變數 `rebuild_progress`（每個特徵重建前回報 index/總數/名稱）＋ `gui/busy.py`（`BusyIndicator`：等待游標、0.5 秒後或上次很慢時顯示狀態列忙碌條）；`DocumentController.busy` 包住 execute／execute_checked／rebuild／undo／redo／open／preview。核心在 GUI 執行緒執行，所以只能在特徵邊界重繪。
- 檢視動畫：純數學在 `gui/view_interp.py`（`ViewState`、`interpolate`、`slerp`、`ease_in_out`，無 Qt／VTK）；`gui/view_animator.py`（QTimer 驅動，15 ms 一格）；`ViewportWidget.change_view(apply)` 是所有視角變更的入口（套用終點 → 還原起點 → 動畫），草圖編輯器進出平面視角也走它。滑鼠中鍵／滾輪經 `CadInteractorStyle.on_camera_input` 中斷動畫。
- 外部參考：`sketch/external.py`（來源格式見檔頭、`resolve_source`、`refresh_externals`、`collect_items`、`pick_item`、`orient_line_for_point`）；`Sketch.add_external`／`externals`／`external_members`（存檔多一個選填鍵 `externals`，沒用到就不寫）；求解器在 `_pin_externals` 把外部點與圓半徑釘死（外部圓弧的終點不釘，求解後還原，並從 dof 扣掉）；`sketch/features.py` 的 `_build_sketch` 在有外部參考時重新解析→求解，結果放在 `Part.resolved[sketch_id]["sketch"]`，`effective_sketch_data` 優先使用它（存檔的 params 仍是儲存時的座標）。`external_env_for_part(part, before_feature_id)` 給編輯器用同一套環境。GUI：`SketchWorkspace.external_items／hover_external／adopt_external／prune_externals`、`DimensionTool._target_at`、`SelectTool`（Shift）、`render.py` 的 `PURPLE` 虛線與 `ws.hover_external` 高亮。
- 求解器的點到線距離有正負號：標到外部直線時 `orient_line_for_point` 會把線的方向調成點在右側，重建時 `refresh_externals` 保持原方向，所以重建後不會翻到另一側。
- 測試：`tests/gui/test_wave_g_startup.py`、`test_view_interp.py`、`test_view_animation.py`、`test_wave_g_external_dims.py`；`tests/sketch/test_external_refs.py`（引擎）。

### Wave F 實作備忘（SolidWorks 式版面）
- 主視窗（`gui/main_window.py`）不再有 QDockWidget：中央是 CommandManager 疊在 `QSplitter`［`LeftPane`｜圖形區｜`TaskPane`］上方；快速存取列是放在選單列左角的 QToolBar。`LeftPane`（`gui/left_pane.py`）三個分頁，屬性管理員頁由表單與草圖面板輪流佔用；開啟時 `release_tree()` 把同一個 `FeatureTree` 交給 `FlyoutTree`（`gui/flyout_tree.py`），關閉時 `take_back_tree()` 搬回。
- 疊在 VTK 圖形區上的小工具（確認角、HUD、飛出式特徵樹、尺寸標籤）都是 `WA_NativeWindow` 子視窗，位置在圖形區 Resize 事件過濾器中重算，判斷用 `isHidden()`（視窗未顯示時 `isVisible()` 恆為 False），不能用圓角（原生視窗角落會露黑）。
- CommandManager（`gui/command_manager.py`）每頁依寬度自動降級：`LAYOUT_MODES`＝(文字,32)→(無文字,32)→26→20；`minimumSizeHint` 固定 320，視窗不會被撐寬。項目型別：`QAction`、`CommandGroup`（下拉）、`CommandStack`（疊在一欄的小按鈕）、`CommandMenu`（參考幾何）、`None`＝分隔線。
- 顯示樣式在 `Scene._apply_appearance()`；每個 actor 的原始外觀存在 `_base_looks`，重建模型後樣式保留。「顯示隱藏線」是近似（面半透明＋灰色邊線，不是真的以虛線畫被遮住的邊）。
- 上一個視角：相機 ModifiedEvent＋300 ms 沉澱計時器存歷史（`Viewport.previous_view`）；局部放大用事件過濾器畫 `vtkActor2D` 矩形，放開後 `pan`＋`zoom_at`；正視於是 `apply_normal_view`。
- `datum_visibility_set` 新增項目 `sketches`（所有草圖線）；沒有新增 Command 或特徵型別。
- 智慧型尺寸在草圖外：`SketchEditor.start_smart_dimension()`——選了草圖／基準面就開（編輯）草圖並選工具，否則提示。`D` 快捷鍵只在草圖中掛上。
- 顯示特徵尺寸（`gui/dimension_items.py`、`dimension_overlay.py`、`graphics_context.py`）：每種特徵的可顯示參數在 `PARAM_SPECS`，改值走 `feature_edit`（一個復原步驟）；草圖尺寸改的是草圖限制條件。標籤用 Qt 子視窗，位置由 `renderer.WorldToDisplay` 算，錨點是近似位置（伸長在草圖質心沿法向的終點，其餘多半在被參照面／實體的中心）。圖形區雙擊用 VTK 的 `GetRepeatCount()>0` 偵測。
- 量測（`kernel/measure.py`）：`BRepExtrema_DistShapeShape` 求最短距離，夾角只對平面與直線；質量屬性用 `kernel.volume`。
- 測試：`tests/gui/test_wave_f_layout.py`（27 項，真實 Qt／VTK 視窗）、`tests/kernel/test_measure.py`、`tests/core/test_view_state.py`（sketches 項目）。

### Wave E 實作備忘（草圖工具）
- 純數學：`sketch/curves.py`（線／圓／弧的交點、參數、距離）、`sketch/ops.py`（修剪、延伸、偏移、鏡射、複製排列、圓角倒角、槽口、多邊形、切線弧、轉換）；`kernel/projection.py` 把模型邊線投影到草圖平面。三者都不 import Qt／VTK，各有無視窗測試（`tests/sketch/test_sketch_ops.py`、`tests/kernel/test_projection.py`）。
- 工具狀態機：`gui/sketch/tools.py`（基底、`Option`、框選）、`tools_draw.py`、`tools_edit.py`；用合成的 `Pointer` 測（`tests/gui/test_sketch_tools_more.py`），真實滑鼠流程在 `tests/gui/test_sketch_wave_e_ui.py`。工具有 `options`（面板自動長表單）、`actions()`（面板按鈕）、`prompt`（引導文字）、`highlight()`、`finished`（做完自動回到選取工具）；預覽用 `trial_polylines`（在草圖複本上試跑同一個運算）。
- 沒有新增 Command／特徵型別：草圖編輯仍在 `SketchWorkspace` 的交易裡，按確認才走 `feature_add`／`feature_edit`。
- 求解器注意：弧自帶「圓心到起點＝圓心到終點」，圓心、起點、終點三個都被釘死會被判為多餘（inconsistent）；`add_projected_curves` 與 `mirror_entities` 都為此避開。從選取工具換到別的工具時選取保留（編輯器的 `set_tool`），否則「先選好再按工具」會失效。
- 換工具時 `SelectTool.cancel()` 會清選取，所以 `SketchEditor.set_tool` 會先存起來再還原。

### Wave D 實作備忘（複製排列、鏡射、掃出、疊層拉伸、編輯回溯）
- **複製排列的做法**（`core/pattern_features.py`、`kernel/patterns.py`）：`Part.rebuild` 現在記錄每個特徵建構前後的形狀（`Part.before_shapes`、`Part.traces`，`BuildContext.upstream_trace`、`Part.shape_before(id)`）。複製排列／鏡射對每個來源特徵取「建構後減建構前」＝填料體、「建構前減建構後」＝除料體（`feature_delta`，原始 OCC 布林），把這些體搬到每個實例位置：填料體副本逐個聯集（檢查沒有變成不相連的新實體）、除料體副本一次切除（失敗退回逐個，錯誤會指出第幾個副本）。所以任何會改變實體的特徵（伸長、旋轉、孔精靈、掃出…）都能複製排列，不必知道它怎麼做出來。限制：它複製的是特徵「造成的改變」，不是重新執行特徵，所以貫穿到材料外的除料副本只切到有重疊的部分；來源特徵之後才被改動的面不會跟著變。
- 特徵型別：`linear_pattern`（`target`=features／bodies、`features`＝特徵 id 清單、`direction`／`direction2`＝直線或平面參照、`spacing`、`count`、`reverse`、`skip`＝[[i,j],…]、`merge`）、`circular_pattern`（`axis` 可為圓柱面、`count`、`angle`、`equal_spacing`、`skip`＝[i,…]）、`mirror`（`plane`）。全部有完整中文 schema 說明。`feature_for_face(part, face_index, shape, before)`：用各特徵的改變體判斷某個面是哪個特徵做的（3D 點面→特徵）。
- 掃出／疊層拉伸（`sketch/sweep_features.py`、`kernel/sweep.py`）：`sweep`（`profile`、`path`、`mode`、`orientation`、`transition`）、`loft`（`profiles`、`mode`、`ruled`、`start_tangency`／`end_tangency` 只有 none）。`sketch/profiles.py` 新增 `sketch_to_wire`（把非建構的線／弧接成一條開放或封閉的線；不連續或分岔會報錯），輪廓偵測 `find_profiles` 沒有改。掃出：路徑端點需在輪廓平面上（`orient_path` 會自動把路徑調頭）、結果用 `BOPAlgo_ArgumentAnalyzer` 檢查自我相交；轉角預設 `right`（尖角接合，L 形管體積精確）。
- 編輯回溯：`DocumentController.display_shape`／`set_edit_context(feature_id)`／`display_changed`；`PropertyPanel` 在 `edit_feature` 設定、`clear`／`new_feature` 清除；`ViewportSync`、`ModelPicker`、屬性面板的選取框都改讀 `display_shape`。預覽在編輯中段特徵時只建構到該特徵。
- GUI：新 `Pick` 種類 `feature`（特徵樹點選實體特徵）；`ReferenceBox` 的 `RefSpec.id_kind` 讓參數存 id 字串（`features`、`profile`、`path`、`profiles`）；`skip` 欄位是文字（`1,1; 2,0`）。新圖示 7 個（`pattern_linear`、`pattern_circular`、`mirror`、`sweep_boss/cut`、`loft_boss/cut`）。被掃出／疊層拉伸用掉的草圖和伸長一樣不再畫成線框。

### Wave C 實作備忘（旋轉、圓角、倒角、孔、薄殼、拔模）
- 引擎：`kernel/solid_ops.py`（圓角／倒角／薄殼／拔模／旋轉／孔刀具／薄件輪廓／半空間修剪，失敗訊息為中文）；`core/solid_features.py` 註冊 `fillet`、`chamfer`、`hole`、`shell`、`draft`（`HOLE_SIZES` 是 M3～M12 尺寸表）；`sketch/features.py` 新增 `revolve`，`extrude` 新增 `end=up_to`、`up_to`、`direction_ref`、`thin`／`thin_thickness`／`thin_side`。所有邊／面用 Wave A 的持久參照（`{"kind": "face"|"edge", "selector": …}`），上游尺寸改變會跟著重建。
- 圓角半徑過大時，核心失敗後會二分搜尋可行最大值，訊息才能寫「最大約 X mm」；`tangent_propagation=false` 只是不主動延伸（OCC 對相切邊一律延伸，沒有關閉的 API）。
- GUI：`property_panel.py` 的 `RefSpec.multi`（可累積多個參照的選取框，`ReferenceBox.refs()`）、`CONDITIONAL_FIELDS`（依另一欄位值顯示／隱藏欄位）、`PointsEdit`（孔位置）、`LABEL_OVERRIDES`；新特徵表單會自動啟用第一個選取框（`AUTO_ACTIVATE_TYPES`），單一參照填好後跳到下一格（拔模：中立面→面）。`model_picker.point_placer` ＋ `PickScene.face_point` 做「在面上點選放置」。
- 預覽：`DocumentController.preview_feature`（在零件複本上建構）→ `PropertyPanel.preview_changed` → `Scene.set_preview`（半透明綠，原模型淡化）。
- 空文件視角：`Scene._frame_camera` 在沒有模型時改用基準面預設範圍（±`DEFAULT_HALF_EXTENT`），`ViewportWidget` 啟動時就設等角視角；`ViewportSync` 在模型消失或新建文件時回到預設視角。
- 已知限制：薄件只支援封閉輪廓（沒有開放輪廓）；通過傾斜方向的「完全貫穿」不支援；孔只能在平面上；旋轉軸不能直接點選草圖內的線（用草圖中唯一的建構線，或選模型直線邊／基準軸）；沒有可變半徑圓角、面圓角、完全圓角。

### Wave B 實作備忘（圖示介面、智慧尺寸）
- `gui/icons/`：`icon(name)`（快取，含灰階停用版）、`overlay_icon`、`faded_icon`、`render_image`；SVG 在同資料夾，打包用 `packaging/shincad.spec` 的 `datas`（`PySide6.QtSvg` 隱含匯入），凍結版從 `sys._MEIPASS/shincad/gui/icons` 讀。
- `gui/command_manager.py`、`gui/confirmation_corner.py`、`gui/actions.py`（`make_action` 建圖示＋提示）；`MainWindow(settings)` 可傳入 `QSettings`（測試用 ini）。
- 草圖模型：新增尺寸型別 `hdistance`／`vdistance`（求解器以輔助點實作，自由度不變），尺寸可選欄位 `placement`（[x,y]）與 `reference`（從動，求解器略過）；舊檔沒有這兩個鍵仍可讀，AI 工具 schema 已列出選填鍵。
- `gui/sketch/dimensioning.py`：`make_spec`（依游標選變體）、`layout`（延伸線／尺寸線／箭頭／文字位置）、角度象限（`angle_sector`）；`workspace.place_dimension` 負責過度定義判斷；`inline_edit.InlineValueBox` 是「修改」小框；`SketchPanel.set_properties` 是屬性欄。
- 渲染：`render.py` 的 `FillLayer`（箭頭）、`GlyphSprite`（SVG 轉貼圖的四邊形，貼在草圖平面上）。

### Wave A 實作備忘（3D 選取、面上草圖、參考幾何）
- `kernel/references.py`：面／邊／頂點的持久參照（幾何簽章選取器，`selectors.py` 新增 `{"nearest": [x,y,z]}` 取最近形心）；
  邊優先用「兩側的面」描述，尺寸大幅變動也跟得上。找不到時回傳中文訊息。
- 特徵型別 `ref_plane`／`ref_axis`（`core/reference_features.py`）、`sketch` 新增選填 `face_ref`（平面參照）。
  不產生實體的特徵可回傳 dict，成為「解析資料」（`Part.resolved`、`BuildContext.upstream_resolved`）。
- 顯示／隱藏是 `Document.view`，指令 `datum_visibility_set`（`view_only`：不重建、不進復原、檔案內 `view` 欄位，舊檔預設全顯示）。
- GUI：`selection.py`（`SelectionModel`）、`pick_scene.py`（numpy 射線／螢幕空間選取）、`model_picker.py`、`highlight.py`、
  `reference_display.py`、`selection_sync.py`（特徵樹同步）；屬性面板的 `ReferenceBox`＋`REFERENCE_FIELDS` 表供後續特徵共用。
- 已知限制：基準面只能點邊框選取（填色區不可點，否則會吃掉空白處的點擊）。

## 5. 尚未記入 TECH_DEBT 的重點

- 打包版只在開發機驗證過（見 Wave K 備忘「沒驗證到」）；趨勢科技會刪除 runw（無命令視窗）版 exe，所以只有 console 版。
- 缺少 `python_solvespace` 時主程式無法啟動。
- 長對話只有簡易壓縮（見 Wave H）：沒有摘要，被省略的舊結果模型只能用 `model_state` 重新查；Claude 的 prompt cache 在壓縮那一次會失效。
- Claude 連線層依賴 `httpx2`／SDK 的內部介面，升級套件時要重新檢查。

## 6. 開發規則

- 實作由 Sonnet 5.5（high）子代理做，Claude 規劃與驗收；先跑完整測試再 commit（只 commit 本機，不 push）。
- 本地 LLM 寫的程式若整段品質差，可直接重寫。
- 測試視窗與截圖一律在副螢幕、不搶焦點（見 `AGENTS.md`）。

### Wave AC 實作備忘（3D 草圖、熔接件、除料清單）
- `sketch3d` 特徵（`src/shincad/sketch3d/`）：點、直線、三點圓弧、雲形線；限制條件 沿X/Y/Z、平行、垂直、重合、固定、相等、長度、距離、座標。python-solvespace 的 3D 平行會觸發原生 assertion 讓行程中止，所以改用自寫的 numpy Levenberg-Marquardt 解算器（自由度由 Jacobian 秩計算）。`curves()/chains()/polyline()` 供其他功能使用；掃出路徑可用 3D 草圖。
- 編輯器 `gui/sketch3d/editor3d.py`：Tab 切換游標平面 XY→YZ→ZX、三軸游標、吸附草圖點與模型頂點、接近軸向自動加沿 X/Y/Z、尺寸可雙擊修改、完全定義狀態；確認時一個 `feature_add`/`feature_edit` 指令。
- 熔接件：`structural_member` 放在 `sketch3d` 套件（因為要讀草圖，core 不可 import sketch）；`weld_trim`、`end_cap`、`gusset` 在 `core/weldment_features.py`。型材程式庫 `kernel/weld_profiles.py`（可用使用者 JSON 擴充）。幾何特徵用 `BuildContext.publish_resolved` 公開構件記錄，除料清單（`core/cutlist.py`，指令 `cutlist_get`、`cutlist_export_csv`、`weld_profile_list`）讀最後一個熔接特徵。
- GUI：「熔接件」分頁（`gui/weldment_ui.py`）、特徵樹「除料清單」資料夾（雙擊開表格、右鍵匯出 CSV）。結構構件表單的群組以整個草圖為單位挑選（entities 子集只能經 JSON/AI 指定）。
- 限制：型材輪廓為尖角（無內外圓角）；弧／雲形線構件不做角落處理；工程圖的除料清單表格未做。

### Wave AE 實作備忘（螺紋、直接編輯補完、外觀、另存影像）
- 螺紋資料 `kernel/thread_data.py`（ISO 粗／細牙、攻牙鑽頭、管螺紋 1:16）；實體螺紋 `kernel/threads.py`（`Wire.makeHelix`＋Frenet 掃出；OCC 對螺旋面的布林運算與起始相位有關，所以依 `_PHASES` 重試、fuzzy 1e-4，並用解析體積驗證結果）。特徵 `cosmetic_thread`、`thread`（`core/thread_features.py`）、`replace_face`（`core/face_replace_features.py`）；孔新增 `tapped`／`pipe_tapped` 與 `thread_size`／`thread_series`／`thread_depth`／`pipe_size`／`cosmetic`／`scope`。
- 工程圖：`drawing/threads.py`（端視細實線 3/4 圓、側視細線／隱藏虛線）；孔標註在 `feature_dims.py`。
- `delete_face` 新增 `mode=fill`（`direct_edit.fill_faces`）；`direct_edit.replace_faces`。3D 拖曳：`gui/face_handle.py`（平面面中心沿法向的箭頭，射線最近點換算距離，寫回表單 `distance`／`translate` 即時預覽，按確定才成為一個復原步驟）。
- 外觀：`core/appearance.py`（面 > 本體 > 零件 > 材質預設）、指令 `part_appearance_set`、`Part.appearances` 存檔；場景每種外觀一個 actor（Phong，無 PBR）。另存影像 `gui/image_export.py`（離屏、白色／漸層／透明背景、超取樣平滑）。GUI：`thread_ui.py`、`appearance_ui.py`（「外觀」分頁、右鍵、檔案 → 另存影像…）。
- **沒做／限制**：無 PBR；外觀不分組態、不分特徵；管螺紋不做實體螺紋；螺旋布林在特殊幾何可能失敗（會報錯）；取代面的側面沿法向直線延伸、平面工具視為無限平面；剖面與傾斜視圖不畫裝飾螺紋；標註一律含螺距；拖曳箭頭只支援平面面、取第一個面；真人拖曳手感未驗證。
- **別的 Wave 的失敗**：`test_session_revert_in_group::test_command_flags_default_off_and_feature_add_offers_variants`（Wave AC 的 `cutlist_export_csv`）。

### Wave AJ 實作備忘（鈑金成形／轉換／展開摺疊、模具工具）
- **鈑金**：`kernel/sheetmetal_forming.py`（百葉窗、凸點、壓筋、抽牙孔、卡榫；局部座標 w＝面外法向、鈑金在 w∈[-T,0]，`flip` 對板厚中面鏡射）＋特徵 `forming_tool`（`core/sheetmetal_forming_features.py`，位置用輸入的 x,y,z，預設面中心，沒有點選放置）。平板型式不展平成形，只在 `FlatPattern.marks` 標出（顯示用薄環＋十字實體，DXF 新增 `FORMING` 圖層）。
- `kernel/sheetmetal_convert.py`＋`convert_to_sheet_metal`：等厚薄殼件自動找彎折邊對（外 R+T／內 R，用沿法向偏移 −T 的平面）、倒圓角、沿角平分線切撕裂縫，最後驗證可展開。厚度與鈑金參數不符會報錯。
- `kernel/sheetmetal_fold.py`＋`unfold`／`fold`：局部展開（剛體矩陣傳遞、彎折帶補實體），摺疊時把展開狀態的切除對映回彎折；跨彎折的矩形切除用環形楔精確回推，斜切只用外接矩形近似。展開要求彎折和相鄰板同寬。
- `kernel/sheetmetal_profile.py`＋`edge_flange_profile`：輪廓底邊定彎折寬度，之後把平的部分裁成輪廓；只支援材料在內。斜接凸緣 `corner_relief` 新增 `obround`／`tear` 與 `corner_relief_ratio`。
- **模具**（新分頁「模具工具」，`gui/mold_ui.py`）：`kernel/mold.py`＋`core/mold_features.py`（`shrink`、`parting_line`、`shut_off`、`parting_surface`）＋`sketch/mold_features.py`（`tooling_split`）。`shrink` 獨立於 Wave AI 的 `scale`。分模線：拔模方向＝型心退出的方向，正負拔模面之間的邊，中性面預設忽略；分模面用平坦環（offset2D 要用乾淨幾何重建邊，否則位置錯）或直紋拉伸；`tooling_split` 預設保留原零件，本體順序 [零件, 母模, 型心]，型心＝拔模方向那一半，`separation` 把兩半拉開顯示。
- **測試**：`tests/kernel/test_wave_aj_{forming,sheetmetal,mold}.py`（41）、`tests/core/test_wave_aj_features.py`（19）、`tests/gui/test_wave_aj_ui.py`（8）；探測 `build/probe_wave_aj.py`（截圖 `build/waveAJ_*.png`）。
- **沒做／限制**：成形工具不能在 3D 點選放置；關閉曲面只做貫穿孔／選取邊圍成的迴圈；拔模分析只有引擎層（`mold.classify_faces`），沒有色彩顯示；分模線沒有在視窗中另外高亮；自訂輪廓凸緣不支援材料在外；平板型式 3D 顯示中成形標記只是薄實體。
- **別的 Wave 的失敗**：`test_lazy_registration`／`test_rebuild::test_registry_has_only_builtin_types…`／`test_assistant_tools::test_selectors_are_only_offered…` 還缺 Wave AI 的 `wrap`／`split_line`／`scale`／`flex`；`test_sketch_wave_e_ui` 的特徵分頁與草圖分頁清單缺 Wave AI 的按鈕（包覆、分割圖元）。

### Wave AH 實作備忘（選項與生產力）
- 單位只管顯示與輸入：`core/units.py`（`DocUnits`、`parse_quantity`、`format_*`）；沒有單位字尾的數字就是文件單位，帶單位字尾（`1in`、`2 1/2"`）會換算，內部永遠是 mm／度／公克。文件屬性存在 `Document.props`（只隨檔案存，不進復原快照），`core/doc_props.py`；指令 `document_properties_get/set`、`options_get/set`、`pack_and_go`（`core/productivity_commands.py`）。
- 系統選項存在 `%APPDATA%\shincad\options.json`（環境變數 `SHINCAD_DATA_DIR` 可改，測試一律改到暫存資料夾）；最近檔案 `recent.json`；當機復原副本在 `recovery/`（用 ctypes 判斷行程是否還活著，Windows 上不能用 `os.kill(pid, 0)`）。
- 縮圖：存檔後由 `controller.saved` 觸發，離屏渲染成 PNG 放進壓縮檔的 `thumbnail.png`（`core/thumbnail.py`）。
- 每個視窗一個 `ProductivityHost`（`gui/productivity.py`，part/assembly/drawing）：選項／自訂對話框、S 鍵快捷列、滑鼠手勢、狀態列單位選單、最近檔案、自動儲存與復原窗格。`ActionRegistry`（`gui/shortcuts.py`）掃描視窗上的 `*_action` 產生指令 id。
- 工程圖尺寸樣式用 `drawing/annotate.py` 的 ContextVar `DimStyle`，`render_sheet` 傳入 Document 時才套用。
- 已知限制：3D 尺寸編輯、數值清單欄位（平移等）、其他面板尚未換成文件單位；`sketch.dimension` 的快速鍵由模式自己管理；DXF 輸出仍是 mm；真人手感的滑鼠手勢未實測。

### Wave AI 實作備忘（草圖補完與包覆／縮放／彎曲／分割線）
- **草圖引擎**（`sketch/`）：`equation.py`（方程式曲線，來源 `type=equation`，連動 spline，三角函數用「度」，取樣數依內插誤差自動決定 8～400）、`intersect.py`（交叉曲線，來源 `type=section`，記錄 `near`／`kind`／`dir`，重建時以中點距離加種類與方向懲罰比對邊）、`ops_more.py`（`split_entity`、三種槽口、方程式／交叉曲線的新增）、`extras.py`（草圖圖片與區塊）。`Sketch` 新增 `pictures`／`blocks`／`instances`（存檔、驗證都在 `to_dict/from_dict`），`expanded()` 把實例展開成 `<實例>~<圖元>` 的真實圖元，`profiles.py` 的 `find_profiles`／`sketch_to_faces`／`sketch_to_wire` 與 3D 線框顯示都先 `expanded()`。
- **區塊是簡化版**：只存幾何（沒有區塊內限制條件），實例＝錨點＋角度＋縮放；編輯區塊時 `SketchWorkspace` 暫時把 `sketch` 換成區塊自己的草圖（`workspace_ai.py`），按「確認」／「完成區塊編輯」寫回並讓所有實例更新，「取消」放棄；連動模型的圖元（轉換、方程式、交叉）不能做成區塊；區塊不支援文字。草圖圖片以 base64 存在草圖資料裡（上限見 `extras.MAX_PICTURE_BYTES`）。
- **特徵**：`kernel/wrap.py`＋`sketch/wrap_features.py`（`wrap`、`split_line`）、`kernel/deform.py`＋`core/scale_features.py`（`scale`、`flex`）。包覆只支援圓柱面（外面或孔壁）；用圓柱座標 (θR, z) 展開草圖，封閉輪廓用週期內插（面積誤差約 0.1%，測試容差 2e-3），浮凸／蝕雕用把包覆面加厚的工具體做布林，工具體浮在圓柱外或體積方向不對會報錯。`flex` 用 NURBS 控制點對映（先插節點加密，再把每個控制點依彎曲映射搬位置；有 TopLoc 位置的面要先換座標），結果是自由曲面，彎曲半徑小於厚度會失敗；`scale` 非均勻縮放用 `GTransform`。體積用 `measure_volume`（`Shape.Volume()` 對 BSpline 實體不準）。
- **GUI**：草圖工具 `gui/sketch/tools_ai.py`（11 個，全在既有下拉群組裡：槽口組、雲形線組、修剪組、轉換圖元組、新增「草圖圖片」與區塊組），`Option` 新增 `str` 型（面板用 QLineEdit）；`render.py` 新增 `PictureSprite`（貼圖在草圖平面、比圖形略前）與區塊圖層（青綠色，選取時橘色）；特徵 `gui/shape_ui.py`＋`gui/shape_tools.py`（接在「肋／圓頂」下拉與「插入」選單，不增加分頁寬度）。
- **測試**：`tests/sketch/test_wave_ai_engine.py`（44）、`tests/core/test_wave_ai_features.py`（19）、`tests/gui/test_wave_ai_ui.py`（14）；探測 `build/probe_wave_ai.py`（截圖 `build/waveAI_1..7_*.png`，7 景）。更新的全域清單測試：`test_lazy_registration`、`test_rebuild`、`test_assistant_tools`、`test_sketch_wave_e_ui`（特徵分頁順序與草圖分頁下拉）。
- **沒做／限制**（交叉曲線選面、方程式解析曲線、區塊實例表單、草圖圖片 3D 顯示、包覆圓錐與平面已在 Wave AR 補上）：區塊與草圖圖片沒有右鍵選單；彎曲沒有「硬彎曲／錐度」等 SolidWorks 的其他選項；真人拖曳手感沒實測。

### Wave AL 實作備忘（工程圖生產力）
- **圖頁格式**（`drawing/sheet_format.py`）：`sheet["format"]` 存線／文字／圖片，座標相對於圖框右下角（`border_corner`），所以與紙張大小無關；沒有 `format` 的圖頁維持舊的固定標題欄（預設，舊測試不受影響），第一次編輯時換成等價的 CNS 格式。內建 `CNS`／`ISO` 與 `CNS A0..A4`／`ISO A0..A4`。文字可寫 `$PRP:"材質"`（公司、名稱、圖號、材質、比例、日期、繪圖者、圖頁名稱／編號／數、檔案名稱、投影法，另有英文別名與 `drawing["properties"]` 的自訂屬性）。標誌圖片以 base64 存在工程圖內；範本檔 `.shdrt`。指令 `sheet_format_*`、`drawing_property_set`。GUI：「編輯圖頁格式」模式（`gui/drawing/al_install.py`，隱藏視圖、停用其他動作）、新增分頁「圖頁格式」、新建工程圖對話框可選格式。
- **圖層**（`drawing/layers.py`）：項目的 `"layer"` 欄位；`apply_layers` 在 `render_sheet` 最後套用（隱藏圖層的項目不畫、線型覆蓋）；`printable()` 讓 PDF 略過不列印圖層；DXF 寫使用者圖層（最接近的 ACI 顏色、線型、`plot=0`）。指令 `layer_add/edit/delete/assign`；GUI `LayerDialog`（非模式）與屬性表單的圖層下拉。
- **工程圖草圖**（`drawing/dsketch.py`，id 前綴 `dsk`，`drawing["sketch_items"]`）：線、矩形、圓、圓弧、文字、填充範圍；在視圖範圍內開始的圖元帶 `view`（視圖座標，跟著視圖走），否則放在圖紙上。指令 `drawing_sketch_add/edit/delete`。
- **熔接符號**（`drawing/weld_symbols.py`，註記 kind `weld`）：箭頭側在實線下、另一側在虛線上；填角／I 型／V／單邊 V／U／塞焊，全周圓與現場旗，`both_sides`。指令 `weld_symbol_add/edit`。
- **BOM 選項**（`drawing/bom_options.py`，`table["bom"]`）：模式 top／parts／indented、可選可排序欄位、自訂欄與可編輯儲存格。指令 `bom_options_set`、`bom_cell_set`。沒有 `table["bom"]` 維持舊的四欄表。
- **自動零件號球**（`drawing/balloon_layout.py`）：`balloon_auto_add` 新增 `layout`（around／radial）與 `stack`（靠近的零組件疊成多個圓）；號碼固定用最上層 BOM 編號。
- **顯示**：`display="shaded"`（帶邊線塗彩，`drawing/shading.py`，逐三角形 lambert 12 階、畫家演算法、只用在模型／投影／輔助視圖）；`tangent_style`（visible／dashed／removed）與 `threads` 開關。
- **除料清單表**：GUI 工具「除料清單表」（指令是 Wave AC 的 `cutlist_table_add`）。
- **測試**：`tests/drawing/test_wave_al.py`（21）、`tests/gui/test_wave_al_ui.py`（10）；探測 `build/probe_wave_al.py`（截圖 `build/waveAL_*.png`）。
- **沒做／限制**：塗彩是近似（畫家演算法，剖面／局部放大／斷裂／裁剪視圖不塗彩）；BOM 沒有質量欄、零件沒有自訂屬性可帶入；DXF 的標誌是旁邊另存的圖檔；熔接符號的箭頭側／另一側慣例是自行決定；圖層顏色在 DXF 只能取最接近的 ACI；PDF 的 SOLID 填色用灰階；真人拖曳手感未實測。
- **別的 Wave 的失敗**：`test_rebuild::test_registry_has_only_builtin_types…` 與 `test_assistant_tools::test_selectors_are_only_offered…` 缺 Wave AM 的 `mate_reference`。

### Wave AK 實作備忘（介面整理）
- **視窗大小**：`gui/window_fit.py`（全應用程式事件過濾器，`install()` 由三種主視窗建構時呼叫）在視窗／對話框顯示時縮到螢幕 `availableGeometry` 並移回螢幕內（含還原到太大的存檔幾何）。`gui/scroll_stack.py`：`ScrollStack`（組合件左窗格、零件屬性管理員頁，頁面包在 QScrollArea，`currentWidget()` 等仍回傳面板本身）與 `scrollable()`（工程圖屬性欄）讓最小高度從 807／1126／885 降到 ≤ 400。
- **工作窗格**：`gui/task_pane.py` 改成單欄圖示按鈕（含 tooltip、`pane_*.svg` 三個新圖示，未知名稱用首字），不再有捲動箭頭；`tab_names()`、`expand(name)` 等 API 不變。
- **CommandManager 1280 px**：草圖分頁合併下拉群組（圓／圓弧、橢圓／多邊形、轉換圖元＋偏移＋鏡射、移動＋排列、區塊＋草圖圖片、格線＋限制條件）、點／文字疊成一欄（`TOOL_LAYOUT` 的 `STACK`）；組合件分頁與工程圖分頁改成下拉群組。沒有刪任何指令。
- **單位**：`gui/unit_spin.py`（`UnitSpinBox`：顯示與輸入用文件單位，`value()` 仍是 mm／度；`UnitLabel`；`spin_for_suffix`；單位變更時 `ProductivityHost` 會刷新）。接上：結合面板、爆炸面板、組合件特徵面板（af）、佈線面板、工程圖屬性表單（公差、剖面線、原點等）、局部剖視深度；零件屬性面板的數字清單（平移、圓角半徑、參考點、孔位置、曲面點）。方向向量（拔模方向等）不換算。3D 尺寸雙擊編輯早已接好單位（本 Wave 加測試）。沒接：動作研究面板（AN 的檔案）、設計庫的標準件長度（標準值）、DXF 仍是 mm。
- **燈光**：`Scene` 用 `vtkLightKit`（`add_light_kit`，影像輸出共用）；表面環境光 0.08，金屬 0.32；剖面封蓋改成單色（無法線時光影會糊）。
- **剖面視角**：另存影像加入封蓋（`SectionView.export_actors`）；`PickScene.cut_provider`＋`section_cut_planes`讓 3D 選取忽略被切掉的半邊（面、邊、頂點，零件與組合件）。
- **文字**：除料清單項目、限制條件用語；S 鍵快捷列按鈕依最長名稱加寬並有 tooltip；src 內沒有簡體字（`test_no_simplified_chinese_in_the_ui_strings`）。
- **flaky 測試**：`test_spline_tangent_handles_and_dimensions_from_the_context_menu` 單獨、整檔、4 個行程並行都通過，沒重現，沒改。
- **測試**：`tests/gui/test_wave_ak_ui.py`（32）；探測 `build/probe_wave_ak_9.py`、截圖 `build/waveAK_*.png`。
- **別的 Wave 造成的失敗（未修）**：`test_assembly_window::test_tree_context_actions`、`test_assembly_chat`／`test_wave_y_ui` 的工作窗格名稱（多了「組態」分頁）、`test_wave_ag_ui::test_section_action_is_in_the_evaluate_tab…`（評估分頁多了「靜態分析」）。

### Wave AN 實作備忘（靜態應力分析、動作研究補完）
- **引擎**（`src/shincad/simulation/`，只用 numpy，不 import Qt/vtk）：`voxel.py` 用射線奇偶性體素化（粗／中／細目標約 6k／30k／120k 單元；薄方向若 ≥3 格且改動 ≤15% 就吸附 bbox）；`fem.py` 8 節點六面體（凝聚不相容模式，無剪力鎖死、所有單元共用一個 24×24 Ke）、無矩陣 block-3×3 Jacobi PCG、高斯點應力外插到節點取平均、並查集剔除與夾具不相連的單元；`setup.py` 夾具／負載（最近邊界節點、三線性權重；力平均分配、壓力 P×面積沿面法線；預設方向指向零件內，`reverse` 反向）；`study.py` `run_study`（對 `shape.copy()` 運算）、`StudyResult`、`GridField`、安全係數上限 100；`report.py` Markdown／HTML。
- **文件狀態**：設定存 `Document.props["simulation"][part_id]`（隨檔、不可復原、view_only 指令）；結果快取在 `document.runtime["simulation"]`，`part.shape` 變了就作廢（AP 起結果也隨檔存，見 Wave AP 備忘）。材質加 `yield_strength`（MPa；沒設時用同名內建材質），材質對話框有降伏強度欄。
- **指令**：`sim_study_get/sim_study_set/sim_fixture_add/sim_load_add/sim_remove/sim_clear/sim_run/sim_results/sim_report`（9）；動作研究 `motion_get/motion_key_add/motion_key_edit/motion_key_update/motion_key_delete/motion_settings_set`（6，組合件專用）；`motor_add` 加 `kind`／`profile`、`motor_edit` 加 `profile`。
- **GUI**：`gui/simulation_display.py`（結果沿用 `AnalysisDisplay.show_field` 疊圖，VTK 文字限 ASCII）、`gui/simulation_ui.py`（`StudyRunner` 執行緒＋訊號、`SimulationPanel`、`SimulationTools`）；`gui/assembly/motion_timeline.py`、`motion_export.py`、`motion_panel.py` 重寫（以 tau 步進）。動畫匯出：`assembly/animation_export.py`（numpy+zlib PNG、中位切分調色盤＋LZW 的 GIF，整段共用 256 色調色盤）。
- **驗證數字**：懸臂 100×10×10、E=200 GPa、F=100 N、h=2.5：端點撓度 0.1996 vs 0.2 mm（<1%）；跨中 σxx 恰為 30 MPa；夾持處最大 von Mises 約 61（h=1 時約 67：固定邊是奇異點，網格愈細愈高，不是誤差）。L=60/100/200、h=1～2 的撓度／尤拉梁比值 0.997～1.007。拉桿：應力 F/A 在 2%、伸長量 3% 內，反力＝−F。補丁測試精確；PCG 與稠密解一致。
- **效能**（L 型支架）：粗 2.1 s（5.9k 單元、1302 次迭代）、中 13～17 s（28k、2200 次）、細 89 s（116k、3716 次）。迭代數偏高（Jacobi，沒有多重網格）所以「細」很慢（AP 已改善，見 Wave AP 備忘）。探測（中）：16.8 s，最大 vM 131.9 MPa，最大位移 0.595 mm，最小安全係數 2.09，HTML 報告約 0.9 MB。
- **測試**：`tests/simulation/test_wave_an_engine.py`（18，含 1 個 `slow`）、`test_wave_an_commands.py`（5）、`tests/assembly/test_wave_an_motion.py`（24）、`tests/gui/test_wave_an_stress_ui.py`（9）、`tests/gui/test_wave_an_motion_ui.py`（12）；`pyproject.toml` 新增 pytest marker `slow`。探測 `build/probe_wave_an.py`，截圖 `build/waveAN_*.png`（應力：設定、面板、執行中、vM、位移、變形、FOS、報告；動作：馬達曲線、關鍵影格時間軸）、匯出的 PNG／GIF `build/waveAN_export_*`。
- **沒做／限制**：體素階梯誤差（薄方向吸附只對柱狀零件有用），薄於一格的壁可能消失（AP 已改：體積分率＋薄壁警告）；沒有多重網格（AP 已加）；時間軸只內插位姿，不解結合（AP 已加「解算結合」）；AI 助手可設定與執行研究，但不能算圖或匯出動畫；匯出動畫對話框只用 API 測，沒用滑鼠點；材質對話框降伏強度欄沒用滑鼠點；夾具／負載方向「面」模式只有指令、GUI 沒提供；結果不隨檔存（AP 已改）。
- **別的 Wave 造成的失敗（未修）**：`test_session_revert_in_group::test_command_flags_default_off…`（多了 AL 的 `sheet_format_save`）、`test_rebuild::test_registry_has_only_builtin_types…` 與 `test_assistant_tools::test_selectors_are_only_offered…`（AM 的 `mate_reference`）。

### Wave AP 實作備忘（模擬與動作補強）
- **多重網格**（`simulation/multigrid.py`，新）：幾何多重網格 V-cycle 當 PCG 前處理器。每層 2:1 粗化，粗層算子用 Galerkin（P^T K P，由 8 個常數三線性轉移矩陣逐單元組裝），平滑器是 block-3×3 Jacobi，阻尼 ω＝分數／λmax（冪次法估計；固定權重在 ω≥0.8 會發散），最粗層（≤600 節點）稠密反矩陣；夾具節點對應到最近的粗節點。`fem.pcg_solve(..., preconditioner="multigrid")` 為預設，`"jacobi"` 仍可選。`fem._apply` 向量化的 EBE 矩陣乘。
- **效能**（L 型支架，`build/bench_ap.py`）：細 48.9 s（2202 次迭代）→ 約 11.9 s（約 80 次）；粗 1.9→0.7 s，中 9.9→2.3 s。GUI 探測（另一個較大的支架，129k 單元）：細 27 s 含網格化，求解 23 s／84 次迭代；中 2.6 s。
- **切割格精度**（`simulation/voxel.py`）：每格存體積分率（沿 Z 對射線交點精確積分，xy 加 s×s 子射線，s=4／3／2／1 依預算），`MIN_FRACTION=0.15` 以下當空格；單元剛度乘分率、節點應力用分率加權、體積／反力統計用分率。非格線對齊的懸臂：端點撓度比（格 3.0／2.2／1.7）0.93／1.01／0.97，沒有分率時 1.48／0.71／0.93。薄壁：沿三軸最小連續厚度 <2 格的實體比例超過 3%（`THIN_WALL_WARN`）時警告並建議改「細」；`stats["thin_wall_share"]`。
- **結果隨檔存**（`simulation/persist.py`）：`Document.props["simulation_results"]`，位元打包遮罩、uint8 分率、位元組重排的 float32＋zlib＋base64；簽章（幾何、設定、材質雜湊）不符就丟棄，所以改了零件或設定後重開不會顯示過期結果。超過 `MAX_STORED_BYTES` 不存。探測：細網格結果檔 1.7 MB，重開不重算 1.3 s。
- **顯示**（`gui/simulation_display.py`）：Max／Min 標籤改為世界座標的 `vtkTextActor`（疊圖階段，永遠在最上層，不被實體遮住）；探測工具（面板「探測」勾選，`picker.point_placer`，點一下顯示該處數值，指令 `sim_probe`）；結果跟剖面視角（AG）一起被切；單位跟文件單位（MPa／psi、mm／in，`simulation/units.py`），改單位時重畫；報告也用文件單位。
- **頻率分析**（`simulation/modal.py`，新）：同一組網格與剛度矩陣，集中質量（密度 kg/m³×1e-12→t/mm³），LOBPCG 區塊特徵值求解＋多重網格前處理，最多 10 個模態；指令 `sim_frequency`（結果存快取與檔案，不顯示在 `sim_results`）；GUI 的「頻率分析」群組（模態數、執行、清單、點選顯示振型）。懸臂 vs 解析解 813.5 vs 815 Hz（<1%）。L 型支架細網格 4 個模態 155 s（慢；中網格快很多），頻率 1243／2248／3625／3907 Hz。
- **動作研究解結合**（`assembly/motion_solve.py`，新）：`MotionTimeline.solve_mates`（存檔，`motion_settings_set`／`motion_get` 可設）；有驅動的零組件（各關鍵影格姿態不同者）變成組合件 LM 求解器的額外殘差方程，其他零組件跟著結合走；分支連續性靠細分混合。面板有「解算結合」勾選。探測：曲柄滑塊在 1.5 s 滑塊 x＝79.2 mm。
- **GIF**（`assembly/animation_export.py`）：預設每格自己的中位切分 256 色調色盤＋4×4 有序抖動（`write_gif(..., palette="adaptive"|"shared", dither=True)`），舊的整段共用調色盤仍可用；沒做 MP4。
- **指令**：新增 `sim_frequency`、`sim_probe`（加入 `llm/tool_groups.py` 的 simulation 類別）；`sim_report` 帶單位；`motion_settings_set` 加 `solve_mates`。
- **測試**：`tests/simulation/test_wave_ap_engine.py`（17，含 1 個 `slow`）、`tests/assembly/test_wave_ap_motion.py`（8）、`tests/gui/test_wave_ap_ui.py`（7）、`tests/gui/test_wave_ap_motion_ui.py`（2），真實 Qt、副螢幕。更新的既有測試：`test_wave_an_engine`（迭代數 >0、`solid_volume`）、`test_wave_an_stress_ui`（疊圖標記 2 個、色階容差 0.3）。探測 `build/probe_wave_ap.py`（另有 `probe_wave_ap_section.py`、`bench_ap.py`），截圖 `build/waveAP_*.png`。
- **沒做／限制**：網格仍是體素（切割格只修剛度與體積，不貼合曲面），固定孔邊緣的尖峰應力對網格敏感（自動網格的 L 型支架最大位移在不同密度間仍差 15～20%，新舊方法皆然）；細網格的頻率分析很慢；沒有接觸／非線性；探測只在零件視窗；GIF 沒有 MP4；結果檔大小約 1.7 MB（細網格）。

### Wave AM 實作備忘（組合件：在組合件中編輯、智慧結合、組態、大型組合件）
- **在組合件中編輯零件**：`gui/assembly/context_window.py` 的 `PartContext`——右鍵零組件「編輯零件」開該零件自己的視窗（不是嵌在組合件視窗裡），其他零組件以半透明畫在周圍（不可選取），`part.asm_context`（`assembly/in_context.py` 的 `AssemblyContext`）讓草圖的參考挑選器多出其他零組件的邊／頂點／圓心。外部參考是草圖 `externals` 的新來源 `asm_ref`（`sketch/asm_ref.py`、`sketch/external.py`）：存零組件路徑、持久邊選擇器，以及換算到本零件座標的幾何快取；組合件改動後 `PartContext.assembly_changed` 自動更新（可復原的 `feature_edit`），「返回組合件」存檔並讓組合件重讀零件檔。**限制**：只支援邊、頂點、圓心（不支援面）；`ext_ref_*` 指令改寫零件檔，不能用組合件的復原回復；來源被抑制／刪除標成「中斷」。
- **插入新零件**：`component_new_part`（`assembly/in_context.py`）在選取的基準面或零組件面上建一個只有草圖的新零件檔並放進組合件，無偏移時加一個重合結合。樹根節點右鍵與插入選單有「插入新零件…」。
- **智慧結合**：`assembly/smart_mates.py`（`choose_mate`：圓柱／圓邊→同心、圓柱對平面→相切、其餘→重合）；指令 `smart_mate`、`mate_alternatives`、`mate_retype`；GUI 為 Alt＋拖曳一個面／邊到另一零組件（`AssemblyPicker.on_smart_drop`、`camera.alt_down()`）或選兩個後按「智慧結合」，彈出 `SmartMatePopup`（換類型、反向、數值、✓）。結合參考：零件特徵 `mate_reference`（`assembly/mate_ref_features.py`，延遲註冊）、`mate_reference_add`、`component_insert` 的 `auto_mate`、`mate_references_apply`。**限制**：圓邊對平面沒有精確的重合（落入圓柱／平面相切規則）。
- **組態與顯示狀態**：`assembly/asm_configs.py`（沿用 Wave Z 的「即時資料＝作用中組態，其他組態只存相對 base 的差異」），存於 `Assembly.configs`／`display_states`；涵蓋抑制、零組件組態、結合抑制與結合數值；顯示狀態管隱藏／顏色／透明度（`DisplayState`，不改組合件資料）。指令 `asm_config_*`、`display_state_*`（各 6）。GUI：工作窗格「組態」分頁（`gui/assembly/am_ui.py` 的 `ConfigPanel`）。
- **大型組合件**：`assembly/lightweight.py`——零組件數 ≥ 選項「大型組合件模式」門檻（`Options.large_assembly_threshold`，預設 100，0 = 關閉）就輕量化開啟：只載入結合用到的零件，畫面用 `.shlite` 側檔（zip：`index.json`＋`meshes.npz`，以檔案時間戳驗證，存檔時寫出）；點選輕量化零組件選到整個零組件，需要面／邊的表單會自動還原（`component_resolve`、樹右鍵「還原（完整載入）」）；`assembly_lightweight` 開關。開檔瓶頸其實是求解器的稠密 Jacobian：`solver.analyze` 超過 12 個自由本體時改按連通分群（區塊對角），200 個零組件 3.3 s → 0.15 s（`test_clustered_dof_matches_dense`）。實測 200 個不同零件檔（探測）：輕量化開啟約 2 s、載入 0 個零件檔；完整載入約 4 s → 約 1.2 s。輕量化時樹不載零件基準、佈線顯示略過。**SpeedPak 沒做。**
- **測試**：`tests/assembly/test_wave_am_topdown.py`（12）、`test_wave_am_smart.py`（11）、`test_wave_am_configs.py`（13）、`test_wave_am_lightweight.py`（10）、`tests/gui/test_wave_am_ui.py`（12，真實 Qt）。順手更新的既有測試預期：`test_lazy_registration`、`test_rebuild`（`mate_reference`）、`test_assistant_tools`（選擇器工具）、`test_assembly_window::test_tree_context_actions`（多了「編輯零件」）、`test_assembly_chat`／`test_wave_y_ui`（工作窗格多了「組態」）。探測 `build/probe_wave_am.py`，截圖 `build/waveAM_*.png`（在組合件中編輯＋外部參考前後、智慧結合彈出列、兩個組態、200 零組件輕量化）。

### Wave AO 實作備忘（AI 助手涵蓋、使用說明）
- **工具涵蓋稽核**：`tests/llm/test_tool_schema_coverage.py` 走過指令登錄表，對零件／組合件／工程圖三種工具集檢查：每個工具的說明有中文、參數是 `object`、型別合法、`required` 都是存在的參數、列舉非空且不重複、陣列有 `items`、每個頂層參數有中文說明（參數自己的 `description`，或指令說明裡提到它的名字）、特徵型別的 `params` 也一樣；另檢查每個非檔案指令只出現在它該去的文件種類（`assembly_only`／`drawing_only`／兩者皆非）。當時 98 個頂層參數缺說明（多數是 `name`、各種 `*_id`、組合件排列與工程圖表格的欄位）。**修法**：不去改別的 Wave 正在編輯的 `assembly/`、`drawing/` 檔，而是新增 `llm/tool_docs.py`（`PARAMETER_DOCS`：指令 → 參數 → 中文說明；`describe_parameters` 只補沒有中文說明的參數，不覆蓋既有說明），`build_toolset` 組工具時套用。新指令要嘛在自己的 schema 寫說明，要嘛在這裡加一行；沒做就是測試失敗並指出是哪個參數。唯一改到來源的是 `assembly/commands.py` 的 `transform`（缺 `items`）。
- **進階類別延遲啟用**（`llm/tool_groups.py`，`build_toolset(lazy=True)`，GUI 的對話面板使用）：完整工具集零件 118 個／約 17 萬字元（約 7 萬 tokens）、組合件 222 個／約 23 萬字元（約 10 萬 tokens），每次模型呼叫都要付費且逼近上下文上限。lazy 工具集只附該文件種類的常用工具（零件 28 個、組合件 26 個、工程圖 29 個，含 `model_state` 與 `more_tools`），其餘依主題分組（零件：shape_features、sheet_metal、surface、direct_edit、advanced_features、weldment、mold、configurations、part_misc、simulation；組合件另有 asm_patterns、asm_features、asm_checks、asm_config、asm_routing、asm_explode、asm_motion、part_basic；工程圖：drawing_views、drawing_symbols、drawing_tables、drawing_format）。模型呼叫 `more_tools(category=…)`，該類別的工具從下一次模型呼叫起出現在 `tools`（`ToolSet.enable`；`ModelingAssistant` 每次請求都讀 `toolset.tools`，`reset()` 會清掉已啟用的類別）。模型直接呼叫還沒啟用的工具時，`run_tool` 會替它啟用該類別並回「請重新呼叫」（不執行），省一次來回。沒歸類的新指令會落在類別 `other`（仍可啟用），分類測試只發警告不失敗；新指令請加到 `tool_groups.py`。預設 `build_toolset()` 仍是完整工具集（既有測試與 `ModelingAssistant` 預設行為不變）；GUI 面板傳 `lazy=True`。Claude 的 prompt cache 斷點在最後一個工具，啟用類別那一次會使 cache 失效，之後同一組工具又會命中。實測大小（字元）：零件 lazy 約 5.2 萬（`feature_add__sketch` 就占 1.7 萬）、組合件約 2.3 萬、工程圖約 2.1 萬。
- **系統提示**：三個提示各加一段「工具分常用與進階類別」與典型指令順序（實體；鈑金 `sheet_metal`→`base_flange`→`edge_flange`→`flat_pattern_info`；熔接件 `sketch3d`→`structural_member`→`cutlist_get`；曲面、模具；組態 `config_add`→`config_set_value`→`config_activate`／`design_table_set`；模擬 `part_material_set`→`sim_study_set`→`sim_fixture_add`→`sim_load_add`→`sim_run`→`sim_results`；組合件組裝、組態、動作、爆炸；工程圖三視圖→匯入尺寸→排開→註記）。大小：零件 1752 字元、組合件 1714、工程圖 1165（原 869／1027／738）。
- **假模型情境**（`tests/llm/test_assistant_scenarios.py`，`ScriptedClient` 劇本，步驟可用 callable 依即時文件算選取器）：托架（圓角＋孔，驗體積與一次復原）、L 型鈑金支架＋展平資訊（經 `more_tools`，並驗證第 1 輪沒有鈑金工具、啟用後才出現）、模型忘了 `more_tools` 時的自動啟用、兩個零件的組合件加同軸心結合、新增組態並切換（體積驗證）、粗網格應力分析並讀結果（位移對照梁公式）。GUI：`tests/gui/test_chat_panel.py` 新增一個測試，驗證面板用 lazy 工具集且 `more_tools` 生效（`chat_fakes.StreamingClient` 現在也記錄 `tools`）。對話面板的工具行對 `more_tools` 顯示「啟用更多工具 <類別>」。
- **使用說明**（`docs/使用說明.md`）：整份重寫為任務導向，涵蓋 Wave K 之後的新分頁（鈑金、曲面、直接編輯、外觀、熔接件、模具工具、評估分析）、組態與設計表格、標準件與智慧扣件、由上而下設計、組合件組態與輕量化、爆炸、動作研究與動畫匯出、工程圖（圖頁格式、圖層、符號、表格、BOM 選項）、靜態應力分析、選項／單位／快速鍵／S 鍵／手勢／自動儲存／打包、AI 助手怎麼用與已知限制。按鈕名稱取自實際視窗的指令列（`build/probe_wave_ao.py` 傾印）。沒有放截圖（`build/` 不進版控）。
- **沒做／沒驗證**：沒有呼叫真 Claude API，所以 `more_tools` 的實際模型行為（會不會自己先啟用類別、提示是否夠清楚）沒驗證；token 數是用字元數估算（CJK 約 0.9 token／字）；分類是依指令名稱手工維護的表；`tool_docs.py` 的說明沒有逐條由指令作者審閱；使用說明沒有逐個按鈕實際操作驗證（依程式碼與 Wave 備忘撰寫）。
- **別的 Wave 的現象**：`test_assistant_tools::test_selectors_are_only_offered_by_the_reference_consuming_tools` 因 `feature_add__scale`（Wave AR 的檔案）的 schema 提到 selector 而失敗（沒改）；`tests/gui/test_assembly_chat.py` 在 Wave AQ 改 `gui/assembly/window.py` 的過程中曾因 `TopDownUi.show_context_feature` 不存在而出錯。

### Wave AQ 實作備忘（組合件補完：在組合件中編輯、面外部參考、SpeedPak、結合診斷、間隙驗證）
- **在組合件中編輯（改良版，沒有嵌進組合件視窗）**：`gui/assembly/context_window.py` 的 `PartContext` 仍是零件自己的視窗，但開啟時 `TopDownUi.edit_in_context` 會把兩個視窗左右並排（`arrange_side_by_side`）、同步相機（`sync_cameras`，80 ms 輪詢，以零組件位姿的逆換算；視窗上有「同步視角」勾選）、其他零組件半透明（`CONTEXT_OTHERS_OPACITY` 0.3）；零件每次重建後 150 ms 內以 `library.set_live`（`("live", n)` 戳記）即時更新組合件中那個零組件（`live_update`），關窗（Hide 事件過濾 → `_finish`）清掉即時項目與樹上的編輯標記。**沒嵌進去的原因**：零件視窗有自己的 Document／Session／草圖工作區／特徵樹與工具列，組合件視窗的 viewport 與指令列綁死組合件文件，嵌入等於重做一套雙文件的 GUI 外殼；風險遠大於這輪能驗證的範圍。**限制**：使用非預設零件組態的零組件不即時更新；相機同步是輪詢。
- **面外部參考**：`assembly/ext_faces.py`；零件的平面參考新種類 `asm_face`（`core/reference_features.py` 的 `resolve_plane_ref`／`describe_reference`），存持久面選擇器、來源零組件、換算到本零件座標的平面框架（`frame`，所以零件單獨重建不需要組合件）。放在 `sketch` 特徵的 `face_ref`（面上草圖）或 `ref_plane` 的 `base`（偏移基準面）。指令 `ext_ref_add_face`（`as`＝sketch／offset_plane、`offset`、`flip`）；`ext_ref_list`／`ext_ref_update`／`ext_ref_lock`／`ext_ref_break` 一併處理面參考（`local="face"`）。GUI：`gui/assembly/aq_ui.py` 的 `FaceRefDialog`；零件視窗開著時走該視窗自己的 Session（否則會被它覆蓋）。
- **組合件復原涵蓋 `ext_ref_*`**：`assembly/filesnap.py`——改寫零件檔前先把檔案內容快照存進 `document.runtime["file_snaps"]`，`Assembly.file_revs` 記權杖，`problem.refresh` 呼叫 `filesnap.sync` 在復原／重做時把檔案寫回原內容。**限制**：復原 `component_new_part` 不刪除新檔；零件視窗開著時用 `ext_ref_*` 改寫的檔案，不會重載到那個視窗的記憶體內容。
- **SpeedPak**：`assembly/speedpak.py`；`Assembly.speedpak`（隨子組合件檔存）記每個零件保留哪些面（`mode=outer` 用射線測試找外露面，`mode=faces` 指定）。零組件設 `config="SpeedPak"`（`library.SPEEDPAK`）時 `PartLibrary._load_speedpak` 組出只有面的殼；`nested.Leaf.face_map/edge_map/vertex_map` 把殼的面編號對回完整零件，所以結合與參考仍指向真實面；結合到沒保留的面會被 `speedpak.check_ref` 擋下。干涉、質量屬性仍用完整零件（`interference.full_shape_of`、`massprops`）。指令 `speedpak_build`（改寫子組合件檔，經 `filesnap` 可復原）、`speedpak_use`、`speedpak_info`；樹右鍵子組合件有「建立 SpeedPak」「使用 SpeedPak」「改用完整模型」。`component_config_set` 本來就不接受子組合件，不會干擾。**限制**：不縮短載入時間（殼由完整零件建出，零件仍會載入）；彈性子組合件不能用；用面挑選的 GUI 沒做（只有 `mode=faces` 指令）；巢狀的 SpeedPak（子組合件裡又有 SpeedPak）沒有專門測試。
- **圓邊對平面精確重合**：`solver.Entity.circle`（`entities._edge_entity` 設定、`nested.transform_entity` 保留）；圓邊對平面的重合殘差改為「圓的法向平行平面法向」＋「圓心到平面距離」，所以圓整個落在平面內（自由度驗證為 3）；`smart_mates.choose_mate` 圓邊對平面回 `coincident`。
- **MateXpert**：`assembly/matexpert.py`；求解失敗時用刪除過濾找出最小衝突結合組（`conflict_core`，最多 60 次求解），成功但有重複（Jacobian 秩不足，`redundant_constraints`，叢集超過 16 個本體或 40 個結合就略過）時列出重複的結合。報告含中文原因（例：「距離不同：5 mm 與 9 mm」）與抑制建議。`AssemblyStatus` 加 `conflict_mates`／`redundant_mates`／`over_defined`；指令 `mate_diagnose`（只讀）；GUI：樹上過度定義的零組件前綴「(+) 」、衝突／重複結合紅色圖示、`MateXpertDialog`（選取結合即在視窗中高亮）。
- **間隙驗證、孔對正**：`assembly/clearance.py`；`check_clearance` 用 BRepExtrema 求最近點對（`interference`／`contact`／`too_close`／`ok`，可指定 `against`）；`find_hole_alignment` 找凹圓柱面，軸線偏移／夾角超過容許者為 `misaligned`／`tilted`。指令 `clearance_check`、`hole_alignment_check`（只讀）；GUI `ClearanceDialog`（兩個分頁；結果在視窗中以標記顯示，`AssemblyDisplay.show_marks`）。
- **指令與註冊**：`mate_diagnose`、`clearance_check`、`hole_alignment_check`、`speedpak_info`、`speedpak_build`、`speedpak_use`（`assembly/wave_aq_commands.py`，由 `wave_am_commands` 末尾註冊）、`ext_ref_add_face`（`ext_refs.py`）。新增圖示 `mate_diagnose／clearance／hole_align／speedpak／face_reference.svg`。
- **測試**：`tests/assembly/test_wave_aq_assembly.py`（18）、`tests/gui/test_wave_aq_ui.py`（10，真實 Qt）。另跑受影響的既有測試（`test_wave_am_topdown／smart／lightweight`、`test_assembly_solver／commands`、`test_wave_v_collision`、`test_wave_y_mass`、`test_wave_q_mates`、`test_wave_y_nested`、`test_wave_af_*`、`test_wave_am_configs`、`tests/gui/test_wave_am_ui`、`test_assembly_window`、`test_icons_command_manager`、`test_wave_f_layout`、`test_lazy_registration`、`test_rebuild`、`test_session_revert_in_group`）全過。探測 `build/probe_wave_aq.py`，截圖 `build/waveAQ_*.png`（context_assembly／context_part、speedpak、matexpert、matexpert_dialog、clearance、clearance_dialog、holes、holes_dialog）。
- **沒驗證／沒做**：沒跑全套測試；SpeedPak 的巢狀與子組合件內結合參考檢查沒有專門測試；沒用滑鼠實際點過各對話框的每個按鈕（用 API／訊號驅動）；`test_assistant_tools::test_selectors_are_only_offered_by_the_reference_consuming_tools` 因別的 Wave 的 `feature_add__scale` 失敗（沒改）。

### Wave AR 實作備忘（零件端補完：草圖、模具、鈑金、形狀特徵）
- **草圖**：`sketch/equation.py` 新增 `curve_geometry`：取樣點恰好共線（單向）、共圓（角度單調，不到一圈）時回傳 `line`／`arc`／`circle`，否則是樣條；樣條改用適應式取樣（`ts` 存在來源裡，Lagrange 四點內插誤差 ≤ `TOLERANCE`，上限 `MAX_SAMPLES`），舊檔的 `samples` 均勻取樣照舊可讀。`ops_more.add_equation_curve`／`replace_equation_curve` 與 `external.py` 都走 `curve_geometry`。區塊（`sketch/extras.py`）帶 `constraints`（區塊內部的限制與尺寸，座標相對於區塊原點）和 `text` 圖元（沿曲線的文字要連曲線一起選）；分解時 `_restore_constraints` 重建限制（長度尺寸乘縮放；水平／垂直在 90°／270° 對調、非 90° 倍數就捨棄）。實例角度／縮放現在有「區塊實例」表單（`gui/sketch/panel.py`，選取實例錨點時出現，另有編輯／分解按鈕）。交叉曲線工具有「只對選取的 N 個面求交」（`intersect._section_edges` 接受面清單）。草圖圖片在 3D 視窗顯示：`gui/sketch_picture_display.py`（每張圖一個貼圖四邊形，重用 `PictureSprite`；正在編輯的草圖不畫，編輯器自己畫）；檢視功能表「顯示草圖圖片」存在文件顯示狀態（`datum_visibility_set` 的 `sketch_pictures`）。
- **模具**：模具工具分頁有「拔模分析」按鈕（重用 Wave AG 的分析顯示，脫模方向取最後一條分模線的 `pull`）；分模線在 3D 以紅色粗線顯示（`gui/mold_display.py`，跟著重建與壓縮更新）。`shut_off` 的 `mode` 多了 `auto`；選一條邊就補全整個迴圈（`mold.complete_loops`）；曲面上的孔用 `fill_surface` 接續主面（G1，失敗退回 C0）。`shrink` 與 `scale` 共用 `kernel/deform.scale_shape`（保留兩個特徵名稱）。
- **鈑金**：成形工具可在 3D 點面放置（`gui/forming_ui.py` 的 `FormingPlacement`：點面設定 `face`／`position` 並更新預覽，環形加旋鈕的旋轉把手拖曳設定 `rotation`）；自訂成形工具（`tool="custom"`，`kernel/sheetmetal_forming.CustomTool`、指令 `forming_tool_from_part`、對話框 `CustomFormingDialog`）：工具零件站在定位草圖平面上（停止面在平面上、朝草圖法向長出去），殼厚 = 板厚，移除面保持開口；展平圖的標記沿用 Wave AJ。自訂輪廓凸緣多了 `position`（`material_inside`／`material_outside`／`bend_outside`，位置公式與邊線凸緣一致）。
- **形狀特徵**：包覆可用圓錐面（等距展開）與平面（沿面法線正投影；草圖垂直於面時報錯、圖樣跨過錐頂時報錯）；彎曲半徑小於板厚時錯誤訊息列出半徑、內側厚度與建議的最小長度；比例縮放 `center="csys"`＋`csys`（基準面／面／平面特徵，座標系的 x、y、x×y 當縮放軸）。
- **測試**：`tests/core/test_wave_ar_shape.py`（14）、`tests/core/test_wave_ar_sheetmetal.py`（11）、`tests/sketch/test_wave_ar_engine.py`（11）、`tests/kernel/test_wave_ar_mold.py`（3）、`tests/gui/test_wave_ar_ui.py`（11，真實 Qt、副螢幕）。更新的既有測試：`test_wave_ai_features`（平面包覆改測「垂直」錯誤）、`test_wave_aj_ui`（模具分頁 6 個按鈕）、`test_wave_f_layout`（檢視功能表多「顯示草圖圖片」）、`test_assistant_tools`（`scale`、`forming_tool_from_part` 可帶選擇器，修掉 Wave AO 記錄的失敗）。探測腳本 `build\probe_wave_ar.py`，截圖 `build\waveAR_1～5_*.png`。
- **沒做／沒驗證**：等曲率（equal curvature）限制沒做（SolveSpace 求解器沒有對應的限制）；雲形線↔圓相切 Wave S 已有；成形工具把手與點選放置用合成事件／API 測過，沒有真人拖曳；自訂成形工具的工具零件要自己站在定位平面上（沒有自動對齊）；`test_main_window_datum::test_visibility_submenu_has_the_checkable_items` 失敗與 Wave AR 無關（HUD 最後一顆按鈕是 Wave AG 的剖面視角，測試還在比對舊的檢視功能表）。

### Wave BB 實作備忘（零件特徵的黃色預覽與選取框高亮）
- **共用模組**：`gui/feature_preview.py`（無 Qt／VTK，可在工作緒執行；`compute_preview` 用 `Part.to_dict()` 的快照重建試算零件，與特徵前的形狀比較）與 `gui/feature_highlight.py`（`FeatureHighlight`，主視窗建立，掛在 `PropertyPanel` 的訊號與 `ModelPicker` 的 hook 上）。沒有預覽產生器的特徵仍有選取框高亮。
- **選取框高亮**：表單裡每個選取框（`ReferenceBox`，含 id 型的草圖／特徵框）各一個 `HighlightLayer`：作用中的框用強藍色、其他框依序紫／綠／青／粉（`BOX_COLORS`）；邊是 5～6 px 粗線、面是半透明，偏移比一般選取高亮大。伸長／旋轉等的 `sketch` 下拉選單所選的草圖也會高亮（被伸長吃掉的草圖 3D 視窗本來不畫線，這裡從草圖資料直接畫）。框內條目移除（按框上的 ×，或在 3D 點已在作用中多選框的項目＝從框裡拿掉，不需 Ctrl）立即移除高亮。作用中框開著時橘色預選高亮只標示該框接受的種類（`FILLS`，`ModelPicker.hover_filter`）。
- **黃色預覽**（`PreviewData`，種類四種）：`faces`（圓角／倒角，所有種類含變半徑／面圓角、距離–距離、角度）＝新出現的面半透明黃 ＋ 消失的邊（被圓角／倒角的邊）與新面邊界為黃色粗線；`added`（填料、旋轉、掃出、疊層拉伸、肋、加體積的任何特徵）＝新增材料（結果減原形狀）半透明黃，模型不變暗；`removed`（除料、孔精靈）＝被移除的材料半透明橘紅（`CUT_COLOR`），邊為黃線，模型變暗（0.25）；`result`（薄殼、拔模、體積沒變的特徵）＝整個結果半透明黃 ＋ 新／變動面的黃線。新面判斷用曲面簽章（平面／圓柱／圓錐／球／環面的解析參數）與原形狀比對，消失的邊用沿邊三個取樣點到新形狀邊的距離判斷（只被縮短的鄰邊不會誤判）。
- **效能**：`PropertyPanel` 計時器（350 ms 去抖）改呼叫 `preview_runner.start`，在 `QThreadPool`（1 條工作緒）重建；每次表單值變動 `invalidate()` 使正在算的請求失效（世代計數，`compute_preview` 在階段之間檢查 `cancel`），過期結果丟棄、畫面上的舊預覽保留到新的出來；失敗（值不合法）不畫預覽、訊息顯示在表單、UI 不卡。`refresh_preview()` 維持同步（既有測試與 `FaceHandle` 拖曳用），`finish_preview` 是共同出口。重建在工作緒時 `busy._on_feature` 不碰狀態列（只在主執行緒顯示）。工作緒內對形狀先 `copy()` 再網格化，避免與文件共用的形狀被改。
- **清理**：`preview_changed(None)` 在 ✓（新增或編輯後重開表單）、✗／取消、切換到另一個特徵（`new_feature`／`edit_feature` 開頭）、值不合法時發出；Esc（3D 視窗或屬性面板內）取消開著的特徵表單（`ModelPicker.escape_hooks`）；視窗關閉時 `FeatureHighlight.shutdown` 等工作緒結束。`Scene.set_preview_actors`／`ViewportWidget.set_preview_actors` 是新的覆蓋層入口（舊的 `set_preview(shape)` 綠色預覽保留但主視窗不再接）。編輯既有圓角／倒角走同一條路（模型顯示為該特徵之前的狀態，選取框與預覽同上）。
- **小的共用檔改動**：`highlight.py`（`HighlightLayer` 多 `fill_opacity`／`line_width`／`offset` 參數，預設不變）、`model_picker.py`（`hover_filter`、`click_hooks`、`escape_hooks`）、`scene.py`、`viewport.py`、`busy.py`、`property_panel.py`（`highlights_changed` 訊號、`preview_runner`、`finish_preview`、`highlight_entries`、`active_box_spec`、`toggle_pick_in_active_box`、`_reference_for_pick` 由 `_take_selection` 抽出）、`main_window.py`（建立 `FeatureHighlight`、移除 `preview_changed → viewport.set_preview`、關閉時 shutdown）。
- **測試**：`tests/gui/test_wave_bb_highlight.py`（18，真實 Qt、副螢幕）；另跑受影響的既有測試（`test_property_panel`、`test_solid_feature_ui`、`test_wave_ab_ui`、`test_picking_3d`、`test_pick_scene`、`test_scene`、`test_reference_geometry_ui`、`test_pattern_sweep_ui`、`test_wave_ae_ui`、`test_wave_g_startup`、`test_architecture`）全過（360＋28）。探測 `build\probe_wave_bb.py`，截圖 `build\waveBB_fillet_yellow_preview／chamfer_distance_distance／extrude_preview／cut_preview／edit_fillet.png`。
- **沒做／沒驗證**：沒有逐種特徵（掃出、疊層拉伸、肋、孔精靈、拔模）用截圖驗證——它們走同一個體積／新面規則，只測了伸長填料／除料、薄殼、圓角（定值、迴圈、面圓角、變半徑只驗不報錯）、倒角；`feature` 型參照（圖樣的來源特徵）沒有 3D 高亮（特徵樹本來就會標示）；很大的零件預覽的布林運算時間沒量過（在工作緒，但單次重建不能中途取消）；沒用真人滑鼠點過「點已選項目移除」。

### Wave BA 實作備忘（零件草圖流程：原點吸附、特徵自動結束草圖、點選草圖平面）

使用者實測回報的三件事，全部用真實 Qt 滑鼠事件驗證。
- **原點**：繪圖工具第一下點在原點附近本來就會吸附成固定的原點點（共用同一個點，等於與原點重合）；這次把吸附記號改成黃色圈加小方塊（`render.py` 新增 `snap_hint` 圖層，水平／垂直推論仍是綠色），選取工具游標靠近原點也會亮出記號，**單擊原點即選取**（走既有的外部參考機制 `adopt_external`，沒用到的參考會自動丟掉），可再 Ctrl+點其他圖元加入重合／水平等限制；智慧型尺寸本來就能點原點（外部原點）。草圖原點 = 世界原點投影到該平面（面、基準面草圖都是）。
- **在草圖裡按特徵指令**：`MainWindow._leave_sketch_for_feature()` 在 `insert_extrude／revolve／rib／reference_plane／reference_axis／_open_new_feature`（掃出、疊層拉伸、圓角、孔、薄殼、拔模、複製排列…）最前面呼叫：開著草圖就等同按 ✓（`SketchEditor.confirm()`，一個復原步驟），草圖在特徵樹被選取，再開特徵表單；沒改動的編輯草圖也會選取該草圖；空草圖只關閉；輪廓不合（開放輪廓做填料）照樣關閉草圖，錯誤由特徵表單的 ✓ 顯示。草圖中這些指令按鈕保持可按（`_enable_feature_commands_in_sketch`），特徵分頁的按鈕也可以按。**其他分頁的曲面／鈑金／熔接件等指令在草圖中仍是灰的**（要先結束草圖）。
- **選草圖平面**：`gui/sketch/plane_pick.py` 的 `PlanePicker`。草圖指令在沒有可用選取時不再跳對話框，而是進入選平面狀態：三個預設基準面顯示（使用者原本隱藏的也暫時顯示，結束後還原）、屬性管理員顯示「選擇一個基準面或平面以建立草圖」、特徵樹變飛出式可點基準面／參考基準面、確認角只有 ✗ 有作用；3D 點選用 `ModelPicker.plane_mode`＋`PickScene.pick_plane_or_face`（只選面與基準面內部，不選邊與點，**模型的面優先於擋在前面的基準面**）；點到曲面顯示「不是平面」並繼續等待；Esc／✗／再按一次「草圖」取消；開特徵表單或按特徵指令也會取消。預選的平面或基準面（3D 或特徵樹）仍直接開始，預選曲面會提示後進入選平面狀態。右鍵：3D 的平面／面與特徵樹的基準面、參考基準面都有「草圖」（`SketchEditor.begin_on_pick`）；曲面／特徵產生的面本來就有「編輯草圖」。草圖建立仍走 `feature_add type=sketch ... face_ref`（沒有新增平行路徑）。
- **小的共用檔改動**：`main_window.py`（建立 `plane_picker`、屬性管理員／確認角分支、特徵指令前離開草圖）、`model_picker.py`（`plane_mode`）、`pick_scene.py`（`pick_plane_or_face`）、`feature_tree.py`（右鍵「草圖」與 `sketch_on_plane_requested`）、`graphics_context.py`（右鍵「草圖」改用 `begin_on_pick`）、`sketch/editor.py`（`insert_sketch` 改流程、`begin_on_pick`；`ask_plane` 對話框只剩給沒有 `plane_picker` 的視窗備用）、`sketch/tools.py`（選取工具原點）、`sketch/render.py`。
- **測試**：`tests/gui/test_wave_ba_sketch_flow.py`（30，真實 Qt、副螢幕、真實滑鼠事件與樹／按鈕點擊）；既有測試改了 `test_sketch_editor`（無選取時不再問平面）、`test_feature_tree`／`test_main_window_datum`（平面右鍵選單多「草圖」）。探測 `build\probe_wave_ba.py`，截圖 `build\waveBA_*.png`。
- **沒做／沒驗證**：斜向參考基準面的原點若不是世界原點的投影，繪圖工具不會吸附到「世界原點」（只吸附到草圖原點）；沒在高 DPI（縮放 125%／150%）螢幕上實機驗證；沒有試過使用者說的「完全點不到原點」在他機器上的確切成因（這台機器上各工具的原點吸附本來就成功，這次補的是選取工具／記號可見度）。

### Wave BC 實作備忘（組合件操作手感：插入跟著游標、結合選取順序、結合預覽動畫、3D 右鍵選單）

使用者實測回報的四件事，都用真實 Qt 滑鼠／鍵盤事件打在 3D 視圖上驗證（`tests/gui/test_wave_bc_ui.py`，37 個）。新檔：`gui/assembly/interaction.py`（`AssemblyInteraction`：插入、預覽滑動、右鍵、等待選取的指令、Esc／Enter）、`placement.py`（半透明殘影）、`pose_animation.py`（`PoseAnimator`）。
- **原因（逐項）**：(1) 插入只有「點一下放在 Z=0」，沒有預覽，使用者看不到零件在哪；3D 拖曳其實早就能動自由零組件，但被固定或被結合完全限制時沒有說明。(2) 結合表單開著時 `AssemblyPicker.click` 仍是「取代選取」（只有爆炸／組合件特徵表單設了 `additive`），所以第二下沒有 Ctrl 就把第一個換掉；先按「結合」也一樣；點空白處會清空整個選取。(3) 結合預覽早就會算並把零組件直接跳到解出的位置，沒有動畫，取消時也沒有好好處理選取高亮。(4) 組合件的 3D 視圖根本沒接右鍵（`on_right_click` 沒設）。
- **插入零組件**：按「插入零組件」（或設計庫的「插入」、沒選孔時）後，零件以半透明（40%）殘影跟著游標；游標在某個面上就貼在那個面的點上，否則若視角往下看（|視線·Z|>0.25）放在地面 Z=0，從近乎水平的視角看則放在過原點、面向視角的平面；零件自己的原點落在該點。左鍵放置（一個 `component_insert`，一個復原步驟）、Esc 取消（殘影移除）、Enter 放在預設位置。空組合件的第一個零組件照舊直接放在原點並固定。`.shcad`／`.shasm` 檔從檔案總管拖進圖形區會直接放在放開的位置（`drop_part_files`）。拖曳既有零組件：維持原本的求解器拖曳（自由度內移動），**Shift＋拖曳＝旋轉**（新增 `CadInteractorStyle.shift_down`）；固定的零組件狀態列說「請先設為浮動」，被結合完全限制拖不動時說明並不產生復原步驟。
- **結合選取順序**：結合表單開著時一般點選就是加入（`picker.additive` ＋ 新的 `keep_on_empty_click`：點空白處不清空；爆炸與組合件特徵表單也套用）；先選好再按「結合」、先按「結合」再選、Ctrl＋點選、特徵樹基準面／原點與 3D 點選混用（樹上的點擊在表單開著時是加入）都可以。再點一次已選的實體＝取消；第三個實體若與前面的沒有任何結合類型可用（例如兩個圓柱＋一條邊），會**取代前一個**並在訊息說明（預先選了一堆再按「結合」則只提示，不動選取）；在「要結合的實體」清單選一項按 Delete 移除。類型會依每次選取重新建議，使用者按過類型就保留。Esc（視圖或面板）取消表單，Enter／✓ 確認（`ConfirmationCorner` 之外加了視圖的 Enter 快速鍵，因為 3D 視圖會吃掉一般按鍵；在數值欄裡的 Enter 仍是套用數值）。
- **其他指令的點選順序稽核**：馬達（旋轉／線性）、智慧結合、插入新零件、在組合件中編輯零件，在沒有選取時不再只顯示「請先選取」，而是**等待**使用者點選（`interaction.arm`；等待期間一般點選就是加入，選好即自動執行，Esc 取消）；爆炸視圖會接收按指令前已選的零組件（以前一開表單就清掉選取）。智慧扣件本來就是選孔再按設計庫的「智慧扣件」，選孔與設計庫選項的順序本來就不拘，沒改。干涉檢查／間隙驗證／組態／材料明細表本來就不需要點選順序。
- **結合預覽動畫**：兩個有效實體進入結合框就選建議類型（面＋面＝重合、圓柱／圓邊＋圓柱／圓邊＝同軸心…，沿用 `suggest_type`）、求解，**要動的零組件用約 0.32 秒（ease-in-out、`QTimer` 16 ms、不阻塞）從目前姿態滑到解出的姿態**，兩個零件碰在一起就是預覽；改類型／反向／距離／角度會從目前畫面上的位置再滑一次。誰動由求解器決定：固定的零組件不動；兩個都浮動時最小平方解讓「被其他結合限制較少、要走較短距離」的那個動（所以通常是第二個選到的、沒被固定的零件）。滑動結束後重建可點選的幾何與選取高亮（滑動中暫時隱藏高亮）。✗／Esc 精確還原（取消時直接跳回儲存的姿態；求解失敗時滑回原位）、不加結合；✓ 是一個復原步驟。求解失敗保持原位、表單不關，訊息沿用 `try_mate` 的衝突說明（同 MateXpert 的文字）。`SHINCAD_VIEW_ANIMATION=0`（測試預設）時不滑動、直接跳到位置。
- **3D 右鍵零組件選單**：在 3D 視圖的零組件（面、邊、頂點）上按右鍵＝選取該零組件並顯示**與特徵樹同一個選單**（`AssemblyTree.build_menu` 是唯一的建構處，視圖直接呼叫它）：開啟／編輯零件、固定／浮動、組態、隱藏／顯示、變更透明度（不透明／75／50／25%，走 `display_state_set`）、抑制、智慧型扣件…、重新命名、刪除；點空白處維持原本（沒有選單）；表單開著或放置中不顯示。選單項目「隱藏」「變更透明度」「智慧型扣件…」是這次新加（樹上也有）。
- **測試**：`tests/gui/test_wave_bc_ui.py`（37）；因本 Wave 更新 `tests/gui/test_assembly_window.py::test_tree_context_actions`（選單多了 3 項）與 `tests/gui/test_wave_y_ui.py::test_design_library_without_a_hole_just_inserts_the_part`（改成先跟著游標再放置）；另跑受影響的 `test_assembly_window`、`test_wave_am_ui`、`test_wave_y_ui`、`test_wave_m_ui`（爆炸）、`test_wave_af_ui`、`test_wave_aq_ui`、`test_assembly_routing_ui`、`test_assembly_chat`、`test_wave_ag_ui -k assembly` 全過。探測 `build\probe_wave_bc.py`，截圖 `build\waveBC_insert_follows_cursor.png`、`waveBC_mate_preview_touching.png`、`waveBC_viewport_context_menu.png`、`waveBC_component_highlighted_after_right_click.png`。
- **沒做／沒驗證**：右鍵選單沒有「面上的草圖」（組合件裡沒有這個功能；在組合件中編輯零件仍用「編輯零件」）；零件放下時只做平移，不會依面的法向轉向；殘影用整個零件的細分（很大的零件第一次出現會有延遲）；結合表單開著、路徑／寬度／對稱等多實體類型的選取替換規則只用「兩個圓柱＋邊」驗證；Esc 的實際按鍵派送（`QShortcut`）在測試視窗不是作用中視窗時無法觸發，測試是直接觸發快速鍵物件與把按鍵送到視窗，沒有用真的鍵盤在作用中視窗驗證；沒在高 DPI 螢幕驗證；Shift＋拖曳旋轉只有合成事件測過。

### Wave BE 稽核（結果只用文字視窗顯示 vs. 在 3D 視圖裡畫出來）

使用者發現「量測」只跳一個小文字視窗，SolidWorks 是在圖面上畫線與標註。這次逐項檢查零件、組合件、工程圖視窗的評估類指令，把落差最大的幾項補成「圖面上有圖形與數值，對話框／清單保留並可複製」。量測本身由 Wave BD 重寫，不在本稽核範圍。

| 功能 | 目前顯示（修正前） | SolidWorks 顯示 | 落差 | 已修？ |
|---|---|---|---|---|
| 質量屬性（零件） | 強制回應（modal）文字報告，開著時不能轉視角 | 報告＋圖面上的質心標記與主軸 | 圖面什麼都沒有；對話框擋住操作 | 已修：非強制回應報告；質心點＋標籤（座標、質量）、主軸三角架與 P1/P2/P3 標籤（主慣性矩）；關閉或模型變更時清除 |
| 質量屬性（組合件） | 非強制回應文字報告 | 同上 | 圖面沒有質心與主軸 | 已修：同上（標籤寫「組合件 質心」）；重新計算會更新 |
| 量測 | 小文字視窗 | 圖面標註＋延伸線 | 見 Wave BD | BD 負責 |
| 干涉檢查（組合件） | 強制回應訊息框列出文字；3D 有紅色體積但沒有數值，其他零組件不變 | 清單面板＋紅色干涉體積，其餘零組件透明；選清單項目放大到該處 | 沒有清單面板、沒有體積標籤、不能選取／放大、訊息框擋住視圖 | 已修：`InterferencePanel`（非強制回應表格：序號、兩零組件、體積）；紅色半透明體積＋「干涉 n／甲 × 乙／體積」標籤；沒有干涉的零組件變透明（可取消勾選）；選列＝黃色強調＋放大＋兩個零組件上色；組合件變更後標示過期；關閉清除 |
| 碰撞偵測（拖曳） | 紅色碰撞區域＋狀態列文字 | 紅色區域＋訊息 | 無明顯落差 | 不需要 |
| 間隙驗證 | 最短距離線＋端點圓點（只畫選取的那一列），沒有數值 | 距離線上標數值 | 圖面上看不到距離、其他組合要逐列點才看到 | 已修：所有組合的最短距離線一次畫出（不合格紅、合格綠），線上標「甲 ↔ 乙／間隙 值／結果」；選列＝黃色強調＋放大；關閉或組合件變更清除 |
| 孔對正 | 兩孔軸心連線＋圓點，沒有數值 | 偏移值標在圖面 | 同上 | 已修：同間隙驗證，標籤寫「偏移 值」 |
| 結合診斷 | 清單＋把有問題的零組件染色 | 同 | 無 | 不需要 |
| 自由度顯示 | 狀態列「自由度：n」＋特徵樹 (-)/(+) 記號 | 同 | 無 | 不需要 |
| 幾何檢查 | 清單；只有點某一列才在模型上選到那個面／邊（藍色選取） | 有問題的面／邊直接標紅，點清單項目放大 | 打開結果時圖面上看不到任何問題位置 | 已修：所有有問題的面（紅色半透明）與邊（紅粗線）一次畫出並附說明標籤（最多 40 個）；點列＝黃色強調＋放大＋照舊選取；重新檢查更新；關閉或模型變更清除 |
| 拔模分析／底切分析 | 面板有圖例＋計數，圖面只有顏色沒有圖例 | 面板圖例 | 圖面上的顏色沒有對照 | 已修：圖面右上角加色彩圖例（含各類面數）；關閉分析即清除 |
| 曲率／厚度分析 | 顏色＋圖面色階條（有數值） | 同 | 沒有標示最薄處／最大曲率的位置 | 沒修（低） |
| 斑馬紋、剖面視角 | 圖面 | 同 | 無 | 不需要 |
| 草圖 完全定義／過度定義 | 狀態列文字＋草圖線顏色（完全定義黑、未定義藍、衝突紅） | 同 | 無 | 不需要 |
| 草圖 檢查草圖輪廓 | 沒有這個指令 | 對話框＋圖面標示開放端點 | 功能本身不存在 | 沒做（功能缺，另開） |
| 截面屬性、統計 | 沒有這個指令 | 對話框＋圖面截面 | 功能本身不存在 | 沒做（功能缺，另開） |
| 鈑金 展平 | 3D 顯示平板型式；彎折資訊只在 DXF／狀態列 | 平板型式＋彎折註記 | 圖面沒有彎折角度／半徑標註 | 沒修（低） |
| 熔接件 除料清單 | 強制回應表格（長度、角度） | 樹裡的清單項目＋圖面上選取構件 | 點列不會在圖面上亮出該列的構件、圖面沒有長度標示 | 沒修（中：清單列只有構件名稱，沒有對應到實體的資料） |
| 模擬結果（應力、模態、頻率） | 圖面色階條＋最大／最小標記＋探針 | 同 | 無 | 不需要 |
| 材料明細表（組合件面板） | 表格面板 | 表格（在組合件或工程圖） | 無（SolidWorks 也是表格） | 不需要 |
| 工程圖 材料明細表／零件號球 | 直接畫在圖紙上 | 同 | 無 | 不需要 |
| 工程圖 量測、檢查 | 量測見 BD；沒有「圖紙檢查」指令 | — | — | BD／功能缺 |
| 動作研究（結果曲線、馬達） | 本次未深入稽核圖表輸出 | 圖形結果 | 未確認 | 未稽核 |

**共用的圖面標註層** `gui/view_annotations.py`（`annotations_of(viewport)`）：每個工具用自己的 owner 名稱，`clear(owner)` 只清掉自己畫的。元件：`add_label`（跟著 3D 錨點的標籤，加導線，互相重疊會自動錯開）、`add_points／add_segments／add_polyline／add_triad`（畫在模型之上的第二個 layer 的 renderer，質心在實體裡面也看得到）、`add_mesh`（紅色半透明面片，在模型的 renderer 裡，會被前面的東西遮住）、`add_legend`（角落的色彩圖例）、`emphasise(owner, key)`（選取列＝黃色強調）、`frame(owner, key)`（保持視角方向，移動並縮放到該項目）。標籤用 Qt 的 `QLabel`（和 `DimensionOverlay` 一樣用原生視窗疊在 OpenGL 上），所以中文字不會有 VTK 字型問題。`place_right` 把結果面板放在圖面右上角。
- **與 BD 的量測標註**：兩邊各自有一份圖面標籤程式（BD 的在 `gui/measure_overlay.py`，這裡是 Qt 標籤）；之後可以合併成同一個標註層，目前沒有互相 import。
- **新檔**：`gui/view_annotations.py`、`gui/mass_display.py`（質心／主軸）、`gui/check_display.py`（幾何檢查）、`gui/assembly/interference_panel.py`；改動：`gui/evaluate.py`（質量屬性不再 modal、呼叫標註層）、`gui/assembly/mass_dialog.py`、`gui/assembly/window.py`（質量屬性／干涉檢查）、`gui/assembly/display.py`（`fade_except／clear_fade`）、`gui/assembly/aq_ui.py`（間隙與孔對正標籤）、`gui/analysis_tools.py`、`gui/analysis_panels.py`（幾何檢查與圖例）。
- **測試**：`tests/gui/test_wave_be_ui.py`（15 個，真實 Qt、副螢幕）；因本 Wave 更新 `tests/gui/test_assembly_window.py::test_interference_check_marks_the_overlap`（干涉結果改成面板，不再是 `_show_info` 訊息框）。
- **沒做／沒驗證**：曲率／厚度的最大值位置標記；熔接件除料清單列與圖面構件的對應；草圖輪廓檢查、截面屬性、統計等指令本身不存在；組合件標註在爆炸視圖下用的是結合後的位置（紅色體積不跟著爆炸移動）；標籤不能拖曳；沒有高 DPI 螢幕實機。

### Wave BD 實作備忘（量測：像 SolidWorks 在圖面上畫線與數值）
使用者回饋：量測只跳一個小文字視窗，SolidWorks 是在圖面上畫線、標長度。重寫量測：結果畫在 3D 視圖，面板是可複製的浮動視窗。零件視窗與組合件視窗都有（工程圖視窗本來就沒有量測指令，沒做）。
- **引擎**（Qt／VTK 無關）：`kernel/measure_result.py` 的 `measure_items(items, condition, fmt, project)` 回傳 `MeasureResult`（`lines`＝結果文字列、`graphics`＝`Graphic` 圖形基本件（segment／polyline／point，附標籤與角色）、`values`＝數值、`points`＝量測的兩個點）。項目可以是面、邊、頂點、`(x, y, z)` 點（點對點）、`PlaneItem`（無限大基準面，`kernel/analysis_measure.py`）。單一項目：邊＝長度（直線加 ΔX/Y/Z；圓／弧加半徑、直徑、圓心、弧角度）、面＝面積＋周長（接縫不算；圓柱加直徑與軸線、球加球心、圓錐半角、環面兩個半徑）、頂點＝座標；兩個項目：距離（最短／中心／最長，圓弧條件照舊）、法向距離（平行平面、平面與點、平面與平行直線）、ΔX/Y/Z、角度（線線、面面、線面＝線與平面的夾角）、投影距離與投影面法向距離；三個以上：總面積、總長度與逐項標籤。`MeasureFormat` 管單位與小數位（`gui/measure_format.py` 由文件單位、面板單位與精度組出來）。`measure.measure()` 改成呼叫同一個引擎，所以文字與以前相容（面多了「周長」列；三個以上不再報錯而是給總和）。`sample_points` 現在也能處理單獨的邊。
- **圖面**（`gui/measure_overlay.py`）：全部是 2D 覆蓋層 actor（`vtkPolyDataMapper2D` 的座標系統是世界座標，文字 `vtkTextActor` 的位置是世界座標加螢幕像素位移）：模型擋不到、字體大小不隨縮放、跟著視角移動；標籤淺黃底、框的顏色依角色（距離洋紅、法向青、投影紫、角度橘、ΔX 紅／ΔY 綠／ΔZ 藍）；同一個位置的多個標籤自動往下錯開。中文字用系統字型檔（微軟正黑體，`cjk_font_file()`），VTK 內建字型沒有中文。游標旁的小標籤（沒選任何東西時，游標指到的邊／面顯示長度／面積／座標）也在這裡。
- **面板**（`gui/analysis_measure.py` 的 `MeasurePanel`，取代舊的 `MeasureDialog`）：圓弧／圓條件（最短／中心／最長）、單位（文件單位／mm／cm／m／in）與小數位、顯示 XYZ 量測、點對點、投影於（無／螢幕／選取的面…）、量測項目清單（雙擊或「移除所選」）、結果文字（複製）、量測歷程。非強制回應工具視窗，放在圖面左上角。
- **工具**（`gui/measure_tool.py`）：`MeasureTool` 在開啟期間接管圖面的左鍵與游標移動（關閉時還原）：點到的項目**不用 Ctrl** 就加入，再點一次已選的移除，點空白清除；原本就選好的項目一開工具就量。選取沿用視窗的 `SelectionModel`（藍色高亮）。別的工具佔住點擊時（零件：孔放置、選平面、選取框 `click_hooks`；組合件：`additive` 表單、`click_override`）把點擊交還給它。點對點：頂點與原點吸附，邊上最近點，否則面上的點；第三下重新開始。投影於螢幕：用目前視線方向，視角停下來後重算；投影於面：下一個點到的平面／基準面。Esc 先取消正在進行的步驟（等待投影面、已點的點），再才清選取。歷程：一次量測結束（下一次選取不再延伸它、點對點重新開始、工具關閉）才記入。`MeasureHost`／`PartMeasureHost`／`AssemblyMeasureHost` 把視窗的 pick 變成可量測項目：零件＝顯示中形狀的面邊點、原點、基準面、參考軸；組合件＝各零組件在**目前顯示姿態**（含爆炸）的面邊點，名稱寫成「零組件@面<n>」，加上組合件／零組件的原點與基準面。
- **入口**：零件 `EvaluateTools.measure_action`（`measure_tool` 屬性），組合件 `gui/assembly/measure_ui.py` 的 `AssemblyMeasure`（「工具 → 評估」與「評估」分頁最前面）。`ModelPicker`／`AssemblyPicker` 各加一個唯讀屬性 `hover_target`。
- **沒做**：自訂距離（每個項目各自選最短／中心／最長）；建立感測器；AI 助手沒有量測指令（本來就沒有），所以沒有要對齊的數字；工程圖視窗沒有量測指令；組合件的零組件整件（輕量化只有粗網格的零組件）不能量。
- **測試**：`tests/kernel/test_wave_bd_measure.py`（15）、`tests/gui/test_wave_bd_measure_ui.py`（真實 Qt、副螢幕）；因本 Wave 改了 `tests/kernel/test_measure.py`（面多周長、三項給總和）、`tests/gui/test_wave_f_layout.py`／`test_wave_ag_ui.py`（量測改成面板）。探測 `build/probe_wave_bd.py`，截圖 `build/waveBD_*.png`。

### Wave BF 實作備忘（新手教學框架 + 第一課「第一個零件」）
說明 → 新手教學… 開課程瀏覽器；選課後右側出現教學窗格（上一步／下一步／示範這一步／結束），橘色閃爍框指出要按的位置，做到了自動前進，進度存檔。教學內容是純資料，之後的課程只要照 `docs/教學/撰寫教學.md` 在 `src/shincad/tutorials/lessons/` 加一個模組。
- **課程格式**（Qt 無關，`src/shincad/tutorials/`）：`model.py` 的 `Lesson`／`Step`（`id`、`title`、`text`、`clicks`、`tip`、`targets`、`check`、`demo`、`image`、`shot`）。`check(name, **params)` 是完成條件（`checks.py`、`checks_assembly.py` 的具名檢查，看結果不看順序，所以使用者怎麼點都行）；`command(...)`（跟 AI 助手同一組 Session 指令）與 `ui(op, **params)`（`ui_ops.py`，選取、草圖、表單、面板等）組成示範；`targets` 是 `action:<id>`、`tab:`、`field:<type>.<key>`、`ui:`、`tree:`、`menu:`。課程由 `catalog.py` 自動探索（`lessons/` 底下的模組），編號區間依類別（入門 1–9、零件 10–29、組合件 30–39、工程圖 40–49、進階 50–99）。
- **驗證**：`validate.py` 檢查格式與風格；`LessonRunner.run_all(strict=True)` 用 `HeadlessHost`（不開視窗）把整課示範跑一遍，要求每個檢查示範前為假、示範後為真。`tests/tutorials` 對目錄中每一課參數化。
- **GUI**（`gui/tutorial_*.py`）：`GuiHost` 在真實視窗執行同樣的操作；`PulseRing` 是遮罩過的原生子視窗，所以能蓋在 VTK 上；窗格是右側 `QDockWidget`（不蓋圖形區）。每個視窗（零件、組合件、工程圖）都有 `tutorial_ui`；別種視窗的課程會開自己的視窗。
- **文字版**：`tools/make_tutorial_docs.py`（`--screenshots` 在副螢幕跑示範每步一張圖、`--lesson`、`--targets` 列出可用 action id）、`docs/教學/`。（腳本已移到有版控的 `tools/`；`build/probe_wave_bf.py` 仍不收錄）；渲染邏輯在有追蹤的 `shincad.tutorials.docs`。
- **第一課**：`lessons/l01_first_part.py`，19 步（中心矩形、尺寸、伸長填料、頂面草圖、圓、伸長除料、圓角、材質、質量屬性、存檔）。
- **改動既有檔案**（只加）：`gui/main_window.py`（說明選單）、`gui/assembly/window.py`、`gui/drawing/window.py`（說明選單與 `tutorial_ui`）、`tests/test_architecture.py`（`tutorials` 加入禁用 Qt／vtk 的層）。
- **測試**：`tests/tutorials/`（30）、`tests/gui/test_tutorial_ui.py`（20，真實 Qt、副螢幕，含整課 GUI 示範與手動完成）、`tests/test_architecture.py`、既有 `test_main_window`／`test_assembly_window`／`test_drawing_window`／`test_wave_ah_ui` 通過。
- **沒做／沒驗證**：打包後（frozen）的課程探索（`pkgutil`；spec 已 `collect_submodules("shincad")`，未實測）；`Step.image` 自備圖片不會被打包；每個 CommandManager 分頁的「說明」連結沒做；質量屬性對話框在截圖裡可能落在視窗外；高 DPI 未測。

### Wave BI 實作備忘（工程圖教學 10–12）
新增三課（類別 工程圖，`src/shincad/tutorials/lessons/`）：`l10_first_drawing.py`（第一張工程圖，14 步）、`l11_section_detail_aux.py`（剖面、細部與輔助視圖，16 步）、`l12_assembly_drawing_bom.py`（組合件工程圖與材料明細表，14 步）。文字版與截圖：`docs/教學/10-…`、`11-…`、`12-…`（44 張 PNG，每課都在 2.5 MB 內）。
- **起始檔**：`tutorials/startfiles_drawing.py`（支撐板、斜面座、夾板組合件含兩個爆炸步驟，以及 A3 工程圖起始檔；啟動時會清掉舊的 pdf／dxf，所以匯出檢查一開始為假）。
- **新檢查**（`checks_drawing.py`，皆只限工程圖）：`drawing_sheet`、`drawing_title`、`drawing_views`、`drawing_dimensions`、`drawing_annotations`、`drawing_view_at`、`drawing_exported`、`drawing_table`、`drawing_layers`；新 ui op `drawing_export`（headless 的 PDF 是佔位檔，DXF 是真的）。示範用變數 `view_front/top/right/iso/section/detail/aux`、`table_bom`、`table_revision`、`balloon_owner`、`layer_first` 來自 `drawing_vars.py`，由 `runner._variables()` 合併，所以手動做出視圖後示範仍能對得上。
- **改動既有檔案**（小而只加）：`tutorials/ui_ops.py`、`tutorials/headless.py`、`gui/tutorial_host.py`、`gui/tutorial_targets.py`（`ui:viewport`／`ui:property_manager` 在工程圖視窗的後備）、`tutorials/runner.py`、`gui/tutorial_ui.py`（工程圖開窗格後 `fit`）、`gui/drawing/window.py`（屬性欄分割比例；紙張大小或圖頁改變時自動 `fit`）、`tools/make_tutorial_docs.py`（工程圖截圖前 `fit`）、`docs/教學/撰寫教學.md`。
- **用真實工具驗出的學習者陷阱**：視圖被選取時「模型項目」只匯入該視圖；「中心線」工具啟用時點空白處不會取消，所以課文要先按「選取」。
- **測試**：`tests/tutorials/test_tutorial_drawing_lessons.py`（19，headless）、`tests/gui/test_tutorial_drawing_ui.py`（9，真實 Qt、副螢幕、含真實 PDF 輸出）。
- **沒做／沒驗證**：斷裂視圖只在課文提到、沒有步驟；headless 的 PDF 不是真 PDF；44 張截圖只逐張檢視約 10 張。

### Wave BJ 實作備忘（進階零件教學 13–18）
新增六課（類別 進階、零件，`src/shincad/tutorials/lessons/`）：`l13_sheet_metal.py`（鈑金：電器盒蓋，15 步，含成形工具、展平與 DXF）、`l14_weldment.py`（熔接件：門形框架，13 步，結構構件／修剪延伸／頂蓋／角板／除料清單）、`l15_surfaces.py`（曲面：花盆，18 步，疊層拉伸／平坦／修剪／伸長／旋轉曲面、縫織、加厚）、`l16_mold_tools.py`（模具工具：塑膠杯，9 步，拔模分析、縮水率、分模線、關閉曲面、分模面、模具分割、開模）、`l17_stress_analysis.py`（靜態應力分析：懸臂樑，12 步，示範用粗網格）、`l18_configurations.py`（組態與評估：可調整底板，13 步，參數、組態、設計表格、質量屬性、量測、剖面、曲率、斑馬紋）。文字版與截圖 `docs/教學/13-…`～`18-…`（80 張 PNG，每課 0.9～2.1 MB）。
- **新檢查**（`tutorials/checks_advanced.py`，只限零件、只讀文件）：`flat_pattern_on`、`body_count`、`surface_body_count`、`config_exists`、`config_active`、`part_param`、`sim_setup`、`sim_result`；已寫入 `docs/教學/撰寫教學.md` 的檢查表。
- **修的 app 缺陷**：`sketch/mold_features.py` 的 `tooling_split` 沒有用關閉曲面，零件有沿脫模方向貫穿的孔時型心與母模會在孔裡接通、報「分模面沒有把模塊切成兩半」；現在建分模面時一併加入 `shut_off_surfaces`（沒有貫穿孔就略過）。`gui/simulation_ui.py` 加 `stress_action` 別名，讓 `action:simulation.stress` 找得到靜態應力分析按鈕。
- **做法**：示範多半是 `command("feature_add", …)`，選取用選取規格（邊／面的 filters，不用索引）而不是原始編號；鈑金 `_edge`、熔接件 `_face`、模具起始檔的杯子、懸臂樑與底板都由 `part_start` 建。互動面板（拔模分析、靜態應力分析各分頁、剖面視角、曲率、斑馬紋、除料清單、結果報告）是手動步驟，因為 `open_panel` 只認得質量屬性與量測。
- **測試**：`tests/tutorials/test_tutorial_lessons_advanced.py`（11，headless；含體積／本體數／組態／撓度對梁公式、貫穿孔分模回歸）、`tests/gui/test_tutorial_advanced_lessons.py`（6，真實 Qt、副螢幕，整課示範）；目錄測試 `tests/tutorials -k` 六課全過；既有的模具、靜態應力 UI、`test_tutorial_ui` 的目標檢查通過。
- **沒做／沒驗證**：靜態應力步驟的截圖看不到夾具、負載與結果色塊（示範用指令，沒有開面板），所以前幾步用 `before` 圖；質量屬性面板在量測步驟的截圖裡還開著；鈑金展平圖的凸點很小看不出來；剖面視角、曲率、斑馬紋、拔模分析、除料清單沒有自動檢查也沒有截圖狀態；`ui_ops` 沒新增面板代號（`PANELS` 只有質量屬性與量測）；`撰寫教學.md` 的文件完整性測試仍缺別的 Wave 的 `sketch_construction` 等項目（非本 Wave）。

### Wave BH 實作備忘（組合件教學 07–09）
新增三課（類別 組合件，kind assembly，`src/shincad/tutorials/lessons/`）：`l07_first_assembly.py`（第一個組合件，16 步：插入底板、跟著游標插入插銷與蓋板、固定／浮動、左鍵拖移與右鍵轉動、結合面板任意點選順序的同軸心／重合／距離、狀態列自由度、檢查結果）、`l08_advanced_mates.py`（進階結合與動作，16 步：角度結合與範圍限制、齒輪結合、旋轉馬達與動作研究關鍵格、爆炸視圖分步與解除爆炸）、`l09_assembly_tools.py`（組合件工具，14 步：干涉檢查、間隙驗證、量測與 XYZ、質量屬性、智慧扣件、組態）。零件檔由 `lessons/_asm_parts.py`（`Rect`／`Disc`／`Cut`、`make_part`、`save_assembly_file`）在起始檔裡用程式建。文字版與截圖 `docs/教學/07-…`～`09-…`（每課約 1.6～1.8 MB）。
- **新檢查**（`tutorials/checks_asm_lessons.py`）：`mate_value`、`mate_limits`、`component_suppressed`、`motor_exists`、`motion_key_count`、`explode_step_count`、`exploded`、`asm_config_exists`、`asm_config_active`（原名 `config_*` 與 BJ 的 `checks_advanced.py` 重複登錄，已改名）。
- **新 UI 操作／面板**：`fit_view`、`select_faces`；`open_panel`／`close_panel` 在組合件視窗認得 `mate`、`explode`、`motion`、`interference`、`mass_properties`、`measure`、`clearance`（headless.py、gui/tutorial_host.py、ui_ops.py、`撰寫教學.md` 都已加）。
- **修的 app 缺陷**：`assembly/matexpert.py` 的 `redundant_constraints` 把「範圍限制」（不等式）結合當成多餘約束，設了角度限制後元件旁出現「(+)」過約束標記；現在略過有 `limits` 的結合（有回歸測試）。`gui/assembly/window.py`：教學進行中「插入零件」檔案對話框從課程工作資料夾開始。
- **測試**：`tests/tutorials/test_tutorial_lesson07.py`／`08`／`09`（headless，含幾何與結合結果）、`tests/gui/test_tutorial_assembly_lessons_ui.py`（9，真實 Qt、副螢幕，整課嚴格示範、面板開關、select_faces／fit_view、插入對話框資料夾）。
- **沒做／沒驗證**：拖移、右鍵轉動、結合預覽動畫等真實滑鼠流程只用指令與合成操作驗證；浮動對話框（干涉檢查面板、間隙驗證、質量報告）不會出現在視窗截圖，間隙驗證步驟只拍到開啟前；沒跑全套測試。

### Wave BG 實作備忘（零件教學 02–06）

- **課程**（`tutorials/lessons/l02`–`l06`）：02 旋轉與掃出（18 步，握把）、03 疊層拉伸、薄殼與肋（15 步，漏斗）、04 複製排列與鏡射（15 步，法蘭）、05 草圖限制條件與尺寸（19 步，框）、06 異型孔精靈、倒角與螺紋（14 步，底座）；文字課程與截圖在 `docs/教學/02`–`06`。
- **新 UI 操作**（`tutorials/part_ops.py`，無視窗版 `HeadlessPartOps`、視窗版 `gui/tutorial_part_ops.py`；`ui_ops.py` 末尾併入）：`sketch_draw`、`sketch_relation`、`sketch_edit`、`sketch_begin_on`、`view`；草圖操作兩邊都用同一個 `SketchWorkspace`，結果一致。`sketch_dimension` 的 `line`／`points` 也接受圖元代號（`cline:0`、`line:0.p1`）。
- **新檢查**（`tutorials/checks_features.py`）：`sketch_construction`、`sketch_over_defined`、`sketch_extent`、`form_field_set`、`part_has_appearance`；示範變數 `${<特徵型別>_<n>}`（`tutorials/part_vars.py`，`runner._variables` 併入）。
- **框架小改**：`model.NUMBER_RANGES` 放寬（零件 2–29、組合件 7–39、工程圖 10–49、進階 13–99），否則 02–09 號超出範圍。
- **已知粗糙處**：轉換圖元產生的線各自有獨立的端點，不會互相連成鏈，所以對它做偏移圖元會得到斷開的線（第 5 課改成偏移草圖自己畫的連續線）；重複尺寸會跳對話框而不是變紅，所以「過度定義」用互相衝突的限制條件（平行）示範。
- **測試**：`tests/tutorials/test_tutorial_part_lessons.py`（結果、操作、檢查、變數）、`tests/gui/test_tutorial_part_lessons.py`（真實視窗整課嚴格示範，副螢幕）。
- **沒驗證**：點擊路徑文字沒有用真實滑鼠逐一走過；沒跑全套測試。

