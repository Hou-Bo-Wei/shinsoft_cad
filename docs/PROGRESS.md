# ShinCAD 目前進度與待辦（2026-12-02，Wave A～L 完成）

完整規劃見 `docs/ROADMAP.md`，低優先問題見 `docs/TECH_DEBT.md`。本檔是接續開發用的現況快照。

## 1. 啟動試用

雙擊專案根目錄的 `run_shincad.bat`（會同時開一個命令視窗，出錯訊息顯示在那裡）。

**打包版（Wave K）**：`powershell -ExecutionPolicy Bypass -File packaginguild.ps1 [-Zip] [-SkipSmoke]` 約 4 分鐘產生 `dist\ShinCAD\ShinCAD.exe`（onedir，476 MB；`-Zip` 另存 `dist\ShinCAD.zip` 約 148 MB），建置結束會自動跑 `ShinCAD.exe --selftest` 與 `--screenshot`。整個資料夾複製到別台 Windows 電腦即可執行，使用者文件見 `docs\使用說明.md`。`dist\`、`build\` 不進版控。

## 2. 現在能做什麼

| 功能 | 操作 |
|---|---|
| 新建／開啟／儲存／另存／匯出 STL・STEP・OBJ | 「檔案」選單（Ctrl+N／O／S／Shift+S），未儲存會提示 |
| 復原／重做 | 「編輯」選單、Ctrl+Z／Ctrl+Y |
| 3D 選取 | 滑鼠移過去預先高亮（橘），左鍵點選（藍）：面、邊、頂點、基準面（點邊框）、原點、參考基準面／軸、草圖線；Ctrl+點選加減；點空白處或 Esc 清除；點基準面／草圖會同步選到特徵樹項目，反之亦然 |
| 指令列（CommandManager） | 視窗最上方是選單列（左邊接快速存取列：新增、開啟、儲存、復原、重做、重新計算 Ctrl+B、選項），下面是 SolidWorks 式 CommandManager：一排大圖示（32 px，圖示下有文字），分頁在按鈕列下方「特徵／草圖／評估」；選單沒位置時自動縮成 32 px 無文字→26 px→20 px，不會撐寬視窗；右鍵分頁列「顯示文字」可切換。按鈕有下拉箭頭的是一組（伸長填料／基材、旋轉、掃出、疊層拉伸、直線／中心線、矩形…）。特徵頁：伸長填料／基材、旋轉填料／基材、掃出、疊層拉伸、圓角、倒角、異型孔精靈、薄殼、拔模、直線複製排列、鏡射、參考幾何▾（基準面、基準軸）。進入草圖自動切到「草圖」分頁；不可用的按鈕是灰色圖示 |
| 確認角 | 草圖模式或特徵表單開啟時，圖形區右上角出現 ✓ ／ ✗（等同確認／取消）；屬性管理員頂端也有同樣的 ✓ ✗ |
| 畫草圖 | 選「上視／前視／右視基準面」、參考基準面，或在 3D 點選一個平面，再按「草圖」分頁的「草圖」鈕（或「插入 → 草圖」）；在平面上畫的草圖會隨上游尺寸變動。草圖中這顆鈕變成「結束草圖」。在平面或草圖上右鍵也有「草圖」、「正視於」 |
| 參考幾何 | 「插入 → 參考幾何」：基準面（偏移或繞直線旋轉角度）、基準軸（直線邊、兩點、圓柱／圓錐面軸線、兩平面交線）；屬性面板的選取框點一下後在 3D／特徵樹選取 |
| 顯示／隱藏 | 圖形區上方中央的「隱藏/顯示項目」▾（眼睛圖示）、「檢視 → 隱藏/顯示項目」或特徵樹右鍵：檢視基準面（全部）與前／上／右視基準面、檢視原點、檢視基準軸、檢視參考幾何、檢視草圖（隱藏所有草圖線，草圖內仍照常顯示）、檢視草圖限制條件（只在草圖中可用）；隨檔案儲存，不進復原記錄 |
| 草圖工具（繪製） | 直線（連續，雙擊或 Esc 結束；畫線時游標旁即時顯示長度與角度（從 +X 起算的度數），按住 Shift 吸附 15° 倍數並畫出推論線）、中心線（建構線）、矩形、中心矩形、3 點矩形、平行四邊形、圓、周邊圓（三點）、圓弧（圓心→起點→終點）、三點圓弧、切線弧（點線或弧的端點，再點新弧的終點）、直槽口（兩端圓心＋寬度，5 自由度）、多邊形（邊數、內切／外切選項）、點；**Wave O**：雲形線（依序點經過的點，雙擊或 Esc 完成，再點第一個點＝封閉；曲線穿過所有點、拖曳點或整條曲線；點上右鍵「加入／移除切線控制點」，拖曳控制點改切線方向與力度；通過點可加尺寸與限制條件，端點可與直線／圓弧／雲形線相切）、橢圓（中心 → 長軸端點 → 短軸端點，短軸自動垂直；長短軸以建構線保留，點橢圓曲線標註＝標在較近的軸線上，也就是長軸／短軸半徑，軸線角度與中心位置可標）、部分橢圓（再點圓弧起點、終點，逆時針；兩端點可加重合等限制條件）；建構線、刪除、拖曳點與線。工具設定（邊數、距離…）在左窗格的屬性管理員，有引導文字與按鈕；選項在同一工作階段內記憶 |
| 草圖工具（編輯） | 剪力修剪（點一段刪除；按住拖曳畫過去＝強力修剪，一次一個復原步驟；「轉角」模式把兩條線修到交點）、延伸、偏移圖元（距離、選鏈、反向、雙向、做成建構線；鏈內每條線加平行限制，第一條帶距離尺寸）、鏡射圖元（先選好圖元＋一條中心線再按鈕，立即套用，用 symmetric 限制）、草圖圓角／倒角（點轉角或點兩條線；圓角帶相切＋半徑尺寸；倒角有距離–距離、角度–距離）、線性／環狀草圖複製排列（含第二方向、等距）、移動／複製／旋轉／縮放（點選或直接輸入數值）、轉換圖元（把模型邊線、3D 已選的面／邊、「草圖所在面的邊線」，或其他草圖的圖元投影進來；點固定、圓弧用半徑尺寸，重複轉換不會產生重複圖元。**Wave O：連動**——直線、圓、圓弧的邊線（或其他草圖的直線、圓、圓弧）轉換後是一般圖元（可當輪廓）但會顯示「在邊線上」小圖示，模型改變重建時跟著更新；來源消失時草圖以中文訊息指出是哪個轉換圖元失效；選取後右鍵「中斷連結」變成一般圖元；舊檔案的轉換圖元維持原樣；斜切成橢圓／樣條的邊線仍是不連動的固定複本）。選取後按工具鈕，選取會帶到工具 |
| 草圖輔助 | 格線（顯示／鎖點，間距隨縮放取 1・2・5 級）、中點鎖點與「點在線上」鎖點（會自動加 midpoint／point_on 限制）、框選（左→右＝視窗：完全包含才選；右→左＝交叉：碰到就選；Ctrl 加選）、右鍵選單（常用工具、所有草圖工具、對選取圖元可加的限制條件、建構線、刪除、顯示/隱藏限制條件、格線、確認／取消）、「顯示/隱藏限制條件」（只隱藏限制圖示，尺寸照常顯示） |
| 版面 | 整個視窗沒有浮動停靠窗：左側「左窗格」（預設 320 px，可拖分隔線）有三個分頁——特徵管理員（特徵樹）／屬性管理員／參數；開啟特徵表單或草圖時自動切到屬性管理員（標題列有圖示、標題與 ✓ ✗），此時特徵樹縮成圖形區左上角的「飛出式特徵樹」（可折疊、可點選基準面或特徵），做完 ✓ 或 ✗ 後樹回到左窗格。右側是窄的「工作窗格」分頁條（目前只有「AI 助手」），點分頁條展開、再點收起，也可用「檢視 → 任務窗格」。圖形區頂端置中是 Heads-up View 工具列：放大至適當大小、局部放大、上一個視角、視角方位▾、顯示樣式▾、隱藏/顯示項目▾。狀態列：左邊提示、草圖的座標與「完全定義／未完全定義／過度定義」，右邊「正在編輯：…」與「MMGS」。視窗位置與分隔線記在 QSettings（`window/geometry`、`window/splitter`） |
| 智慧型尺寸 | **位置：「草圖」分頁的第二顆按鈕「智慧型尺寸」（圖示是帶箭頭的尺寸）；也在「工具 → 尺寸 → 智慧型尺寸」、草圖中的右鍵選單，草圖中按 `D`。** 不必先進草圖：在特徵樹或 3D 先選一個草圖或基準面再按它，會自動開始（編輯）草圖並選好此工具；什麼都沒選會在狀態列提示「請選擇一個草圖或平面」。點一個圖元後預覽尺寸跟著游標（延伸線、帶箭頭的尺寸線、數值），再點一下放置，在尺寸旁彈出「修改」小框（數值已選取；可輸入數字或全域參數運算式；Enter／✓ 套用，Esc／✗ 取消；圓／圓弧有「改為半徑／直徑」鈕）。線：游標在線的 X 範圍內、Y 範圍外＝水平尺寸，反之＝垂直尺寸，其餘＝沿線距離；點＋點、點＋線（垂直距離）、平行線＋平行線、點或線＋圓／圓弧（圓心距離）；圓＝直徑、圓弧＝半徑；兩條不平行的線＝角度，游標所在象限決定四個角（含補角）中的哪一個。尺寸會記住位置（隨檔案儲存），可拖曳移動、雙擊改值、選取後 Delete 刪除。若新尺寸使草圖過度定義，會問「要改為從動尺寸嗎？」，是＝灰色括號顯示（不參與求解）、否＝取消 |
| 啟動畫面與忙碌指示 | `run_shincad.bat`／`python -m shincad` 一開始就顯示啟動畫面（ShinCAD 標誌、版本、進度條、目前階段文字與已過秒數）：載入 3D 顯示核心（VTK）→ 載入幾何核心（OpenCASCADE）→ 載入草圖求解器 → 載入特徵外掛 → 建立主視窗（各步驟文字）→ 完成，主視窗顯示後才關閉。重模組在背景執行緒匯入，主執行緒持續更新畫面，進度條在階段內會緩慢前進，不會停住。啟動失敗（例如缺 `python_solvespace`）會跳出中文訊息框，寫出失敗的階段與缺少的模組，並在命令視窗印出完整錯誤。程式內的長時間運算（重新計算、特徵指令、復原／重做、開啟檔案、預覽）期間游標變成等待游標，超過約 0.5 秒（或上一次就很慢）時狀態列右側出現「重新計算中…（特徵名稱 i/n）」與進度條。`--selftest`、`--screenshot` 不顯示畫面、行為不變 |
| 檢視動畫 | 正視於（Ctrl+8）、標準視角（Ctrl+1～7、視角方位）、放大至適當大小、上一個視角、進入／離開草圖都用約 0.35 秒的緩入緩出動畫轉過去（旋轉用四元數球面插值，180° 也不會翻轉；焦點與距離線性、縮放比例幾何內插；透視↔平行投影用推拉方式銜接）。動畫中再下視角指令會從目前畫面接續；滑鼠中鍵旋轉／平移或滾輪會中斷動畫。「檢視 → 檢視動畫」可關閉（記在設定 `view/animate`，預設開）；測試環境預設關閉（`SHINCAD_VIEW_ANIMATION=0`） |
| 尺寸標到模型幾何（外部參考） | 在草圖中用「智慧型尺寸」可直接點模型的邊線（直線、與草圖平行的圓／圓弧）、頂點、圓形邊線的圓心、原點、基準面（側看成一條線）、基準軸、其他草圖的圖元，標註草圖圖元到它的距離（點—點、點—線、線—線平行距離、圓心—…、原點—任何東西）或角度（草圖線與模型邊／軸）；游標移過去時以橘色高亮顯示（不同於草圖自己的圖元）。點下去就建立「連動的外部參考」：紫色虛線的建構圖元，求解時固定不動，存檔時記下它的來源（模型邊用持久的選取器、頂點用「所在邊＋靠近位置」、其他草圖用特徵 id＋圖元 id），**每次重建都重新找出來**，所以上游特徵（例如改塊的寬度）改變時尺寸會跟著動。找不到時該草圖重建失敗，訊息指出是哪個參考（「外部參考「模型邊線」失效（懸置）…」），不會當機。外部參考可選取後按 Delete 刪除（連同它的尺寸與限制條件）；沒被任何尺寸或限制條件用到的參考在取消、放置完成或確認時自動清掉。選取工具按住 Shift 點模型幾何可選進來，再加平行、垂直、重合、相切、相等…等限制條件。外部參考不能移動、旋轉、縮放、修剪 |
| 限制條件 | 選圖元後，屬性管理員（左窗格）會顯示該圖元的屬性與可加入的限制條件清單（草圖分頁的「加入限制條件」鈕會跳到清單）；3D 視窗內以圖示（與工具列同一組 SVG）標示在圖元旁，選取時橘底、衝突時紅底；「檢視草圖限制條件」可隱藏圖示；狀態列顯示「完全定義／未完全定義／過度定義」（滑鼠停在上面看自由度細節） |
| 草圖屬性欄 | 左窗格的屬性管理員上方：標題隨工具或選取改變（直線、圓、智慧型尺寸、加入限制條件…）。選一條線＝長度、角度（0～360°，從 +X 起算）；圓／圓弧＝半徑；點＝X、Y；畫線途中＝即時長度／角度，輸入後按 Enter 完成這一段。長度與半徑是驅動尺寸；角度是對一條隱藏的固定建構軸（原點→+X 10 mm）的角度尺寸；X／Y 直接搬動點 |
| 結束草圖 | 屬性管理員頂端的 ✓（確認）／✗（取消）、圖形區右上角的 ✓ ✗，或「結束草圖」鈕、Ctrl+Enter；草圖內 Ctrl+Z 是草圖自己的復原 |
| 伸長填料／伸長除料 | 特徵樹選草圖 →「插入」或「特徵」分頁 → 屬性管理員填深度 → 確定。終止條件：指定深度、兩側對稱、兩側不同深度、完全貫穿（單側／兩側）、成形至某一面（選面或基準面，傾斜面會修剪）；「拉伸方向參照」可選直線邊、基準軸或平面（沿法向）；「薄件特徵」勾選後填壁厚與向內／向外／中間（封閉輪廓變成環） |
| 旋轉填料／旋轉除料 | 特徵樹選草圖（草圖內要有一條建構線當中心線，或在屬性面板另選直線邊／基準軸）→「插入」或工具列 → 角度（預設 360）、方向（單向／中間平面／兩個方向）、反向、薄件。輪廓跨過旋轉軸時會顯示中文錯誤 |
| 圓角 | 先選邊（或面）再按「圓角」，或按了之後在 3D 連續點選邊（點選會累積，已選的保持高亮；× 清除）；半徑；「沿相切邊延伸」預設開（幾何核心對相切連接的邊一律延伸）；也可選面＝該面的所有邊。半徑太大會回報「最大約可做到 X mm」 |
| 倒角 | 同圓角的選取方式；距離–距離（只填距離＝相等，另填距離 2＝不等，「改量另一面」交換）、角度–距離 |
| 異型孔精靈 | 選一個平面再按「異型孔精靈」→ 孔類型（直孔／柱孔／錐孔）、規格 M3～M12（自動帶入間隙孔徑、柱孔、錐孔尺寸，仍可改）、孔深或完全貫穿；孔位置 (u, v) 每行一個，或按「在面上點選放置」後在 3D 的面上直接點（座標是該面座標系，原點是世界原點在面上的投影） |
| 薄殼 | 選要移除的面（可多個）→ 厚度，預設向內，可勾「向外加厚」 |
| 拔模 | 先點中立面（自動跳到下一格）再點要拔模的面；角度、反向。拔模方向是中立面的法向（面朝外），斷面沿該方向變大 |
| 即時預覽 | 圓角、倒角、孔、薄殼、拔模、旋轉、伸長的表單改動後約 0.35 秒，原模型淡化並以半透明綠色顯示結果；失敗時屬性面板顯示「預覽：…原因」。預覽在複本上建構，不影響文件與復原記錄 |
| 直線複製排列 | 「插入 → 直線複製排列」或「特徵」分頁：先在特徵樹點選要複製的特徵（可連續點多個），或在 3D 點特徵做出來的面（例如孔的壁）自動對應到該特徵；方向 1 選直線邊／基準軸／平面（沿法向），填間距與實例數（含原件），可反轉；選填方向 2 排成矩陣；「跳過的副本」填序號（方向 1, 方向 2；原件是 0,0 不可跳過）；「複製排列對象」改成「實體」則複製整個實體（可選是否與原實體合併）。填料特徵的副本長出材料，除料特徵與孔精靈的孔切出材料。副本離開材料（填料副本不相連、除料副本完全落空）會顯示中文錯誤 |
| 環狀複製排列 | 同上；旋轉軸可選基準軸、直線邊或圓柱面（取其軸線），角度預設 360 並「等距」（小於 360 度時首尾相隔該角度；取消等距則角度是相鄰實例的夾角），可反轉、跳過副本 |
| 鏡射 | 「插入 → 鏡射」：鏡射面選基準面或實體的平面，鏡射特徵或整個實體（可選合併） |
| 掃出填料／除料 | 先選輪廓草圖（封閉輪廓，可含孔）再「插入 → 掃出填料」，接著選路徑草圖（開放或封閉的連續線／弧，可在另一個平面，例如前視面畫的 L 形路徑；路徑的一端要落在輪廓平面上，從哪一端畫都可以）；轉角（尖角／圓角）、輪廓方向（隨路徑轉向／保持法線不變）；路徑轉彎半徑小於輪廓、輪廓自我相交會顯示「自我相交」錯誤 |
| 疊層拉伸（放樣） | 「插入 → 疊層拉伸填料／除料」：依序在特徵樹點選兩個以上的輪廓草圖（各在不同平面，每個草圖一個沒有孔的封閉輪廓），可選直紋；相切條件目前只有「無」，沒有引導曲線 |
| 編輯特徵 | 特徵樹右鍵：編輯特徵（草圖則是編輯草圖）、重新命名、刪除、抑制、上移／下移、回溯到此；在圖形區對面或草圖線右鍵也有「編輯特徵」「編輯草圖」「顯示尺寸」。**雙擊特徵（樹裡或圖形區的面）＝顯示它的尺寸**（見下一列），不再開編輯表單。編輯特徵時 3D 視窗會顯示該特徵之前的模型（像 SolidWorks 的編輯回溯）：選取框的面／邊、高亮與預覽都在那個位置運作，關閉表單後恢復完整模型 |
| 全域參數 | 左窗格的「參數」分頁 |
| 3D 檢視 | 中鍵旋轉、Ctrl+中鍵平移、滾輪縮放、`F` 放大至適當大小、Ctrl+1～7 標準視角、Ctrl+8 正視於所選的面／基準面、Shift+←（或 HUD「上一個視角」）回到上一個視角、HUD「局部放大」拖曳一個矩形放大；HUD「視角方位」▾列出前／後／左／右／上／下／等角視圖／正視於；HUD「顯示樣式」▾：帶邊線塗彩（預設）、塗彩、移除隱藏線、顯示隱藏線（用半透明面＋灰色邊線近似）、線架構 |
| 顯示特徵尺寸（雙擊） | 在特徵樹雙擊一個特徵，或在圖形區雙擊它做出來的面：圖形區出現它的尺寸標籤（伸長深度、旋轉角度、圓角半徑、倒角距離、薄殼厚度、拔模角度、孔徑與孔深、複製排列的間距與數量、參考基準面偏移；草圖則是它的尺寸限制）；雙擊標籤彈出「修改」框，改完模型立即重算（一個復原步驟）。點空白處或 Esc 隱藏；開草圖或表單時自動隱藏 |
| 評估 | 「評估」分頁（或「工具 → 評估」）：「量測」——先選一個或兩個面／邊／頂點（Ctrl 加選）再按，一個項目顯示長度／面積／半徑／直徑／座標，兩個項目顯示最短距離、ΔX／ΔY／ΔZ，兩個平面或直線再加夾角；「質量屬性」（Wave X）——材質（沒指定材質時以密度 1000 kg/m³ 計）、質量、體積、表面積、質心、主軸與主慣性矩、慣性矩張量（取自質心，座標軸與世界座標平行）與取自世界座標原點的慣性矩張量；單位 g、mm、g·mm²。結果在可複製的等寬字對話框 |
| 材質（Wave X） | 特徵管理員的「材質 <未指定>」（基準面下面）：雙擊或右鍵「編輯材質…」開材質對話框——左邊分類樹（金屬／塑膠／其他，18 種內建：鋁合金 6061／7075、鋼 AISI 1020／4140、不鏽鋼 304／316、黃銅、銅…），右邊名稱、分類、密度（kg/m³）、彈性係數（GPa）、浦松比、顏色；新增（複製目前選的）、刪除、儲存變更、套用、不指定材質。零件顏色預設跟隨材質，可勾掉「零件顏色跟隨材質」改自訂顏色。材質庫是 `%APPDATA%\shincad\materials.json`（環境變數 `SHINCAD_MATERIALS` 可改路徑），可手改；壞掉的檔案不會被覆寫。零件存一份材質快照，所以材質庫改了不會動到舊檔 |
| 重新計算 | 快速存取列的「重新計算」或 Ctrl+B：整個零件從頭重建（不是復原步驟） |
| 組合件（新建／開啟） | 「檔案 → 新建」（Ctrl+N）先問「零件」或「組合件」；組合件開在自己的視窗（`.shasm`，zip 內 JSON，零件路徑同時存相對與絕對）。「開啟」選 `.shasm` 會開組合件視窗。一個視窗一份文件 |
| 組合件：特徵管理員 | 組合件名稱、原點、前／上／右視基準面、各零組件、「結合」資料夾。零組件前綴 `(f)`＝固定、`(-)`＝未完全定義；抑制的灰掉。右鍵：固定／浮動、抑制、開啟零件、刪除、重新命名；結合右鍵：編輯、抑制、刪除。有錯誤的結合以紅字顯示 |
| 組合件：插入零組件 | 「組合件」分頁「插入零組件」→ 選 `.shcad` → 在 3D 點一下放置（Esc 取消）。第一個零組件自動固定在原點。零件檔在別處被存檔後，視窗回到前景時自動重新載入，也可按「重新計算」 |
| 組合件：結合 | 先選兩個面／邊／頂點（或按「結合」後再選），屬性管理員列出結合類型：重合、平行、垂直、相切、同軸心、距離（可反向）、角度、鎖定；依選取自動建議類型，可選「同向對齊／反向對齊」，即時預覽結果，✓ 確認、✗ 取消。會衝突的結合不會被加入，訊息指出是哪個結合與哪些先前的結合過度定義。每個零組件在特徵樹前綴顯示剩餘自由度，「評估」可看總自由度 |
| 組合件：拖曳與旋轉 | 左鍵在零組件的面上按住拖曳＝在結合允許的自由度內移動（銷只能繞軸轉、滑塊只能沿導軌滑）；「旋轉零組件」工具則拖曳繞零組件中心轉。放開是一個復原步驟；沒有結合的零組件可以隨意移動 |
| 組合件：基準面與原點結合（Wave M） | 結合表單可直接點選零組件的前／上／右基準面、原點、零件裡的基準面／基準軸特徵，以及組合件自己的前／上／右基準面與原點：在特徵樹展開零組件點選（做結合時特徵樹縮成圖形區左上的飛出式樹，樹裡的項目會加進選取），或在 3D 點基準面的邊框（先開「檢視 → 檢視零組件基準面／原點／參考幾何」；組合件自己的由「檢視基準面／原點」控制）。沒顯示的基準面仍可由特徵樹選取並高亮。結合參考新增 `ref_plane`／`ref_axis`（`feature`＝特徵 id 或名稱，`component_geometry` 的 `datums` 列出），AI 與 GUI 用同一套 |
| 爆炸視圖（Wave M） | 「組合件」分頁／「插入」的「爆炸視圖」：屬性管理員左邊列出爆炸步驟（步驟1、2…，可上移／下移／刪除，點選可編輯），下面是設定：先在 3D（Ctrl 不必，點選即累加）或特徵樹選零組件，方向選 X／Y／Z 軸或「選取的邊／面／基準軸」（取邊的方向、平面法線、圓柱軸線），反向、距離（輸入或在 3D 拖曳零組件上的箭頭三軸，即時預覽）、「自動間隔零組件」（多個零組件沿方向依序各多隔 `間距` mm）；「新增步驟」或「套用變更」；✓ 會先加入尚未新增的步驟，✗ 還原這次表單期間做的所有步驟。步驟只是結合求解之後的顯示位移，不改動結合與零組件位姿，移動被結合的零組件時爆炸保持相對。「爆炸／解除爆炸」切換、「動畫爆炸／動畫解除爆炸」（約 0.7 秒）、「檢視 → 顯示爆炸直線」（原位置到爆炸位置的虛線）。特徵管理員有「爆炸視圖1」及其步驟（右鍵：編輯／爆炸或解除爆炸／動畫／刪除）。步驟存在組合件資料的 `explode`（有步驟才寫出，舊檔相容）。AI 指令 `explode_step_add/edit/delete/reorder`、`explode_toggle`、`explode_animate`、`explode_clear`、`explode_info` |
| 干涉檢查 | 「評估」分頁「干涉檢查」：兩兩比對零組件共同體積（容差 0.001 mm³），跳出訊息列出干涉的零組件與體積，共同區域在圖形區以紅色標示 |
| 動作研究 | 「組合件」分頁「動作研究」：加入馬達（選旋轉軸的圓柱面，指定起訖角度與每秒度數）或選角度／距離結合當驅動；底部面板播放／暫停／停止、時間軸可拖、可循環、可勾「碰撞時停止」（用干涉檢查）。曲柄滑塊可轉滿 360° |
| 組合件 AI 指令 | `component_insert/move/delete/fix/float/suppress/rename`、`mate_add/edit/delete/suppress`、`motor_add/edit/delete`、`assembly_rebuild/info`、`interference_check`、`component_geometry`（都標 `assembly_only`，零件視窗的 AI 工具集看不到，`build_toolset(include_assembly=True)` 才有）。組合件視窗的右側「任務窗格 → AI 助手」已接上（見下一列）；電氣佈線的指令見「電氣佈線指令」列 |
| 組合件 AI 面板 | 組合件視窗「檢視 → 任務窗格」：和零件視窗同一個 `ChatPanel`（`assembly=True`）：用組合件工具集與組合件系統提示；選取的零組件／面／邊會附在請求裡（`gui/assembly/ai_context.py`）；請求進行中文件鎖住（`AssemblyController.set_locked`，復原／重做／新增／開啟／結合表單／佈線表單都停用）；結合表單、佈線表單或動作研究播放中不能送出 |
| 零件：連接點與佈線點 | 零件視窗「插入 → 電氣佈線 → 連接點／佈線點」（特徵類型 `cpoint`、`rpoint`，不產生幾何）。**連接點**＝電線接上連接器的位置：來源選面（平面取中心與外法向；圓柱面取軸線）、圓形邊（圓心與法向）、頂點或固定點；可另給方向（向量或參照）、反向、腳位清單（`pins`，例如 `1, 2, 3`）、出線直行長度 `stub`（預設 10 mm）。**佈線點**＝線夾環孔：位置、穿過方向、內徑 `inner_diameter`。在組合件裡會跟著零組件的位姿移動 |
| 內建電氣零件 | 組合件「插入 → 電氣零件」：2 孔連接器、4 孔連接器、P 型線夾、端子台（含連接點／佈線點）。檔案產生在 `%APPDATA%\shincad\routing_parts\`（有版本記號，內容更新時自動重建） |
| 電線庫 | 「佈線 → 電線庫」或電線指派視窗的「電線庫…」：可編輯的表格（名稱、面積、AWG、外徑、顏色、最小彎折半徑、電纜的芯線顏色），存在 `%APPDATA%\shincad\wires.json`；內建 AWG24～16 單芯線與 2 芯、4 芯電纜。數字格式錯誤時指出第幾列，不會覆蓋原檔 |
| 佈線（3D 路徑） | 組合件「佈線」分頁「開始佈線」／「自動佈線」（或右鍵特徵樹的佈線 → 編輯佈線）：左窗格出現佈線表單，在 3D 依序點連接點（藍）、線夾佈線點（綠）、最後點另一個連接點；點在路徑旁可加經過點；表單可移除、上移／下移節點，選佈線方式（正交＝自動以水平／垂直線段連接、轉角自動圓角；折線；曲線＝樣條）、彎折半徑（至少取佈線內電線的最小彎折半徑）、線束直徑（自動＝依電線計算：單線＝外徑，多條＝√(Σd²/0.75)）。路徑從連接點沿其方向先直行 `stub` 再轉彎；通過線夾時在佈線點前後各保留直線段。路徑以圓形斷面掃出成 3D 實體顯示（管狀，顏色＝電線顏色）。經過點可直接在圖形區拖曳（限制在面向相機的平面，放開一個復原步驟）。彎折空間不足、折返、線夾內徑小於線束直徑、找不到連接點等都以中文訊息說明，建立失敗不會留下半成品。**Wave P**：正交佈線預設「避開零組件」（表單核取方塊，間隙預設 3 mm）：自動搜尋水平／垂直的最短、最少彎折路徑繞過其他零組件（不含起點、終點與經過的接頭、線夾），繞不過去時改用直接的正交路徑並在訊息裡點名擋住的零組件；表單有「從清單選點」下拉（零組件名稱 – 連接點名稱）＋「加入」；拖曳零組件（或動作研究、拖曳經過點）時路徑以細管即時跟隨（≤30 Hz），放開才做完整計算；爆炸中佈線暫時隱藏 |
| 電線指派與從／至清單 | 「佈線 → 電線指派」（非強制回應的對話框）：電線表（編號、規格、顏色、從、至、3D 長度、經過的佈線、備註）、新增電線（規格＋兩端零組件與腳位；電纜用 `pins` 一芯一對）、刪除、額外長度 %。「匯入從／至清單」讀 CSV（欄位：電線編號、規格、顏色、從 零組件、從 腳位、至 零組件、至 腳位）；有問題的列略過並說明原因（第幾列、什麼原因），其餘照建；電纜芯線編號寫成 `C1-1`、`C1-2`。每條電線以佈線網路（連接點、佈線點、經過點為節點；距離 0.5 mm 內的經過點視為同一個分岔）上的最短路徑自動選路，不連通時說明是哪一端到不了 |
| 電氣輸出 | 電線長度＝3D 路徑長度（含連接點引出段）×（1＋額外長度 %）；電線清單 CSV（`wire_list_export`，UTF-8 含 BOM，Excel 可直接開）；從／至清單匯出（`wire_fromto_export`）；**攤平佈線匯出為 DXF**（`harness_flatten_export`，各分支依實際長度攤平成 2D 線束圖，ezdxf；工程圖模組尚未存在，所以沒有放進工程圖） |
| 電氣佈線指令（AI 可用） | 都標 `assembly_only`、可復原：`route_create/edit/delete/suppress`、`route_add_via/move_via/remove_node`、`wire_assign/edit/delete`、`routing_settings`、`wire_fromto_import/import_file/export`、`wire_list_export`、`harness_flatten_export`；唯讀：`routing_info`、`component_routing_points`、`wire_library_list`。節點以零組件名稱＋連接點名稱指定。零件的 `cpoint`／`rpoint` 特徵也能用 `feature_add` 建立。組合件的特徵管理員有「電氣佈線」資料夾：佈線N → 電線、線夾，沒有路徑的電線放在「未佈線的電線」。移動零組件（或結合解出新位置）後路徑與長度自動重算 |
| 草圖：圓弧條件 | 智慧型尺寸點兩個圖元且其中有圓／圓弧時，屬性欄出現「圓弧條件（第 N 個圖元）：中心／最小／最大」按鈕（預設中心，● 為目前選擇）；或按住 Shift 點圓的邊線：點在朝向另一個圖元的一側＝最小（最近的邊），背向＝最大（最遠的邊）。最小／最大建立 `edge_distance`（距離）限制，點—圓、圓—圓、圓—線都支援，同一對圖元可以有不同條件的多個尺寸。**最小距離輸入 0 會轉成「相切」（圓—圓、圓—線）或「點在圓上」**（最大距離不可為 0）。注意：圓的半徑沒標尺寸時，求解器可能改半徑來滿足距離（和相切限制一樣），請先標半徑 |
| Claude 金鑰 | 「工具 → AI 助手設定…」（金鑰須以 `sk-ant-` 開頭） |
| AI 助手（對話建模） | 右側工作窗格「AI 助手」分頁（「檢視 → 任務窗格」）。沒設金鑰時顯示提示與「開啟『AI 助手設定』」鈕；有金鑰時：上方是模型名稱與「新對話」，中間是對話（使用者藍色泡泡、助理白色泡泡，支援 Markdown 簡易格式：段落、清單、**粗體**、`程式碼`、程式碼區塊），助理的字邊收邊顯示；每次工具呼叫是一行小字（「✓ 新增特徵 方塊1」「✗ 新增特徵 孔失敗：原因」），點左邊的箭頭展開看參數與結果；下方是每回合與整段對話的 token 用量、目前選取了幾個項目、輸入框（Enter 送出、Shift+Enter 換行）與「送出」「停止」。助理用和介面完全相同的指令建模，樹與 3D 視窗邊做邊更新；**一個請求＝一個復原步驟「AI：…」**（Ctrl+Z 一次還原）。請求進行中，文件被鎖住（復原／重做／新增／開啟／草圖／特徵表單／特徵樹都停用，可以轉動視角），按「停止」或請求結束後解除；停止時已套用的變更保留（仍是一個復原步驟）。草圖或特徵表單開著時不能送出（會提示先結束）。3D 或特徵樹目前選取的面／邊／頂點／特徵會附在每個請求裡（含可直接用於特徵參數的 reference），所以可以說「把這個面打孔」「這幾條邊倒角」。網路／驗證／限流／過載等錯誤顯示紅色中文訊息與「重試」鈕（金鑰不會出現在畫面或記錄）。對話超過約 12 萬字元時，下一次送出前自動把較舊的工具結果與模型狀態縮成一行（保留你的訊息、助理的回覆與最近 2 輪）並在對話裡說明。開新檔案或開啟檔案、改設定都會讓對話重新開始（對話綁定文件） |
| 工程圖：建立 | 「檔案 → 新建」第三顆「工程圖」鈕（先選零件／組合件檔，再選 A0～A4／橫直／第一角或第三角，自動放標準三視圖＋等角視）；零件視窗「檔案 → 從零件建立工程圖…」、組合件視窗「從組合件建立工程圖…」（未存檔會先存）。`.shdrw` 檔存模型的相對路徑與全部圖頁資料，開檔時模型改過會重算視圖。圖框＋標題欄（公司、名稱、圖號、材質、比例、日期、繪圖者，皆可在屬性欄編輯）＋ISO 5456-2 投影符號 |
| 工程圖：視圖 | 「工程圖」分頁：模型視角（前後左右上下、等角，OCC HLR）、標準三視圖、投影視圖（點選父視圖，依第一／第三角往被點的那一側投影，與父視圖對齊拖曳）、剖面視圖（在父視圖點三下：線的兩端＋箭頭側，3 mm 間距 45° 剖面線）、細部放大圖（圓＋放置點，預設 2 倍）。每個視圖可改比例、顯示樣式（移除隱藏線／虛線顯示／線架構）、相切邊；模型改變後按「重建」重算 |
| 工程圖：標註 | 模型項目（匯入零件草圖尺寸（含邊距離）＋拉伸深度，落在各視圖上；**Wave N**：另匯入孔標註 `4X Ø6 通孔`／`Ø6 ▽10`（柱孔、錐孔多一行）、圓角 `R5`、倒角 `C2`／`1 x 45°`、薄殼壁厚、拔模角度、旋轉角度（<180°），這幾種每個特徵只放在第一個看得到真實大小的視圖；可重複匯入、保留使用者移過的位置）；智慧型尺寸（水平／垂直／對齊／直徑／半徑／角度，依點選的圖元與放置位置推斷）；中心符號線（整圓）、中心線（兩圓心或兩平行線）；註解（多行文字）；零件號球（點組合件視圖的零組件）＋材料明細表（項次／名稱／數量／檔案）；尺寸、註解、號球可拖曳，雙擊改文字；**尺寸會重新吸附（Wave N）**：模型項目與落在頂點／圓心上的手動尺寸、中心符號線會跟著模型改變自動更新位置與數值（重開檔也是），對應幾何消失時顯示成橄欖色「懸置」（提示文字、狀態列、特徵樹標示；可刪除、重新匯入模型項目，或在屬性欄按「重新吸附」） |
| 工程圖：輸出 | 「輸出」分頁：PDF（向量，`QPdfWriter`，每頁依圖頁紙張大小，文字為輪廓）、DXF（R2000，圖層 BORDER／VISIBLE／HIDDEN／CENTER／DIMENSIONS／HATCH／TEXT／TABLE；尺寸拆成線、箭頭實心填色與文字） |
| 工程圖：攤平佈線 | 組合件工程圖的「攤平佈線」鈕（`harness_view_add`）：新增一張圖頁，放平面展開的線束＋電線清單表（編號、規格、顏色、從、至、長度） |
| 工程圖 AI 指令 | `drawing_info`、`drawing_properties`、`sheet_add/edit/delete`、`view_add/view_standard_add/view_projected_add/view_section_add/view_detail_add/view_edit/view_delete`、`dimension_import_model/dimension_add/edit/reattach/delete`、`center_mark_add`、`centerline_add`、`mark_delete`、`note_add/edit/delete`、`balloon_add/balloon_auto_add/balloon_edit/balloon_delete`、`bom_add`、`table_edit/delete`、`harness_view_add`、`drawing_export_dxf`（都標 `drawing_only`，零件／組合件的 AI 工具集看不到；工程圖視窗還沒有 AI 面板） |

**還不能用：** 曲線導出的複製排列、交錯曲線、掃出引導線、放樣引導曲線與相切、組合件、工程圖。

### 已知限制（草圖）
- 沒有交錯曲線、拋物線、圓錐曲線。
- 雲形線／橢圓（Wave O、S）：偏移出來的是**固定複本**（以雲形線近似，誤差 ≤ 0.002 mm，不跟著原件、沒有尺寸；自由度多）；多段雲形線修剪／延伸後新端點用釘住的切線控制點，單段（兩個通過點）是精確的，多段與原曲線最多差約 0.06 mm；雲形線延伸一次最多延伸一段的長度；「點在雲形線上」只讓點沿曲線移動，不會拉動雲形線的通過點，且被釘住（拖曳、固定、模型參考）卻不在曲線上時會回報衝突；雲形線與圓／圓弧相切時端點要先落在該圓／弧上；沒有「等曲率」；橢圓只能標長短軸（點橢圓＝標較近的軸線），部分橢圓端點的求解在極端形狀（極扁、端點落在軸端）時可能不收斂；雲形線／橢圓圍成的面積用高精度積分驗證，OCC 對這種邊界的 `Volume()` 只準到約 1e-3～1e-5；轉換圖元可連動直線、圓、圓弧、橢圓（傾斜圓邊線、橢圓邊）與樣條邊（取樣 16 點的雲形線），其他草圖的雲形線／橢圓（`sketch_entity` 來源）仍是固定複本。
- 外部參考：傾斜的圓形邊線（投影成橢圓）、樣條邊不能整條當參考（可改選端點或圓心）；平面與軸是無限長，用兩側各 500 mm 的線段表示；與草圖平行的基準面沒有東西可標；頂點參考靠「所在邊的端點＋舊位置」找回，上游變動超過該邊長度時可能找到別的端點。
- 鏡射含圓弧的圖元時，每段鏡射弧有一個端點可沿弧滑動（弧自帶的「圓心到兩端等距」已經是一條方程式，再用對稱釘死會被求解器判為多餘）；要完全定義請再加尺寸或重合限制。
- 鏡射時若選取內同時有兩條以上建構線（例如槽口自帶的中心線），不會自動套用，要先取消其中一條再按鏡射，或用「下一步」手動選軸。
- 偏移的限制是「平行＋一個距離尺寸」，不是每段各一個距離；弧／圓與原件共圓心。
- 「點到線距離」尺寸（Wave S）：現在依點目前所在的一側取正負號，不再翻面；要換到另一側，先把點拖到那一側再改尺寸。
- 「含相切／點在線上限制的草圖小幅漂移」（Wave S 已修）：原因是 SolveSpace 的點在線上方程式會讓點和線一起沿線滑動，改用「點到線距離 = 0」。
- 角度尺寸沒有正負號：線在軸上下側不同時，欄位輸入角度會先把線轉到那一側再求解。
- 角度欄位會在草圖裡加一條隱藏的建構軸（原點與 (10,0) 兩個固定點）；它是建構線，不影響輪廓。
- 尺寸文字、箭頭用 VTK 畫（字型沒有中文，只畫數字、R、Ø、°）；限制條件圖示是 SVG 轉成貼圖，縮放時尺寸固定為 20 px。
- 「修改」小框是 Popup 視窗並用區域事件迴圈等待，不是真正的就地編輯欄。
- 特徵預設名稱由引擎產生並用 SolidWorks 詞彙：伸長填料N／伸長除料N、旋轉填料N／除料N、掃出填料N、疊層拉伸填料N、線性複製排列N、環狀複製排列N、鏡射N、圓角N…（`FeatureType.label_for`，編號取同名稱的最大號加 1）；舊檔裡的「拉伸N」名稱保留不變。

## 3. 里程碑狀態

| 項目 | 內容 | 狀態 |
|---|---|---|
| M0～M1 | 骨架、文件、指令、復原、參數、存讀檔、匯出 | 完成 |
| M2-1～2-4v | 顯示、相機、原點基準面、取景裁切 | 完成 |
| M2-5／2-6 | 特徵樹、屬性面板、檔案選單與復原 | 完成（`5c7b51e`） |
| M2-4b | 3D 面／邊選取高亮 | 完成（Wave A） |
| M3-1～3-3 | 草圖模型、求解、草圖編輯介面 | 完成（M3-3 見下方 commit） |
| M3-4 | 草圖修剪偏移圓角等編輯工具、格線、鎖點、框選、右鍵選單、轉換圖元 | 完成（Wave E） |
| M3-5 | 面上草圖 | 完成（Wave A） |
| Wave F | 版面改成 SolidWorks 式：快速存取列、CommandManager 三分頁、左窗格（特徵管理員／屬性管理員／參數）＋飛出式特徵樹、工作窗格、Heads-up View、狀態列、顯示樣式、上一個視角／局部放大／正視於、評估（量測、質量屬性）、雙擊顯示特徵尺寸、右鍵選單、指令名稱改 SolidWorks 用語 | 完成 |
| Wave B | SVG 圖示組（`gui/icons/`，55 個）、指令列、確認角、視窗內限制條件圖示、智慧尺寸重做、畫線角度輔助 | 完成 |
| M4-0／4-1 | 幾何選取器、伸長（薄壁未做）、切除體積檢查 | 完成 |
| M4-2 | 旋轉填料／除料（含薄件） | 完成（Wave C） |
| M4-3 | 圓角、倒角 | 完成（Wave C） |
| M4-4 | 孔（直／柱／錐孔）、薄殼、拔模 | 完成（Wave C） |
| M4-5 | 線性／環狀複製排列、鏡射 | 完成（Wave D） |
| M4-6 | 掃出、疊層拉伸 | 完成（Wave D；引導線、扭轉、相切、薄壁於 Wave T） |
| M4-7 | 參考幾何（基準面、基準軸） | 完成（Wave A） |
| M5-1～5-3 | Claude 連線層、金鑰加密、對話建模迴圈 | 完成（未用真 API 驗證） |
| M5-4a | AI 助手設定視窗 | 完成 |
| M5-4 | 對話面板 | 完成（Wave H；只用假客戶端驗證，未用真 API） |
| M5-5 | 建模評測 | 腳本已寫、未執行（會花 API 費用） |
| M6 | 組合件（結合、自由度、拖曳）、干涉檢查、動作研究 | 完成（Wave I；爆炸視圖、基準面結合、角度結合改良見 Wave M；組合件 AI 面板見 Wave L） |
| Wave L | 組合件 AI 面板、草圖圓弧條件尺寸、電氣佈線（連接點／佈線點、電線庫、佈線、電線指派、從／至清單、電線清單與攤平佈線輸出） | 完成（見 Wave L 備忘的限制） |
| Wave O | 草圖：雲形線、橢圓／部分橢圓、連動的轉換圖元（在邊線上、中斷連結）、AI 草圖 schema 加入 spline／ellipse | 完成（見 Wave O 備忘） |
| Wave P | 佈線即時跟隨（拖曳零組件／經過點）、自動佈線避開零組件、從清單選連接點 | 完成（見 Wave P 備忘） |
| Wave T | 零件特徵缺口：掃出／疊層拉伸引導線與端點相切、掃出扭轉與開放輪廓薄壁、曲線導出／草圖導出複製排列、圓角（變動半徑／面圓角／完整圓角）、開放輪廓薄壁伸長／旋轉、斜向穿透切除、圓柱面上的孔、旋轉軸可選草圖中任一直線 | 完成（見 Wave T 備忘） |
| Wave V | 組合件進階：寬度／對稱／路徑／齒輪／齒條與小齒輪／螺旋結合、距離／角度範圍限制、子組合件（.shasm 當零組件）、材料明細表面板（CSV）、拖曳碰撞偵測（停止／標示） | 完成（見 Wave V 備忘；彈性子組合件未做） |
| Wave U | 鈑金（簡化版）：鈑金參數、基材凸緣（封閉＝平板、開放線串＝折彎）、邊線凸緣、繪製的彎折、矩形釋放槽、展平／摺疊（K 係數展開）、平板型式 DXF（外形＋折彎線＋註記） | 完成（見 Wave U 備忘的限制） |
| Wave X | 草圖文字（TrueType、中文、沿曲線，可伸長／除料成浮凸或雕刻）、肋、圓頂、材質庫與「編輯材質」、質量屬性（質量、慣性矩、主軸）、材質進標題欄與 BOM | 完成（見 Wave X 備忘） |
| M7 | 工程圖（視圖、剖面、細部、標註、BOM、DXF／PDF、攤平佈線圖頁） | 完成（Wave J；Wave N 加上孔／圓角／倒角等模型項目、尺寸重新吸附、組合件爆炸狀態視圖；Wave R 加上邊線錨點、DXF DIMENSION 實體、AI 面板、偏移剖面、自動排開標註；Wave W 加上輔助視圖、對齊剖面、局部剖視、斷裂視圖、裁剪視圖、表面粗糙度／幾何公差／基準特徵符號、尺寸公差、孔表／修訂表／一般表格；見備忘的限制） |
| M8 | 打包（PyInstaller onedir、瘦身、凍結版自我測試、使用說明） | 完成（Wave K；沒有在乾淨電腦上驗證，見備忘） |

最近一次完整測試（2026-11-27，Wave F 後）：`tests/gui` 880 通過；其餘（`--ignore=tests/gui`）3146 通過、18 跳過。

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
- **已知缺口／沒驗證**：**彈性子組合件（「彈性」切換）沒做**；路徑結合只能用同一零件的邊線（不是組合件裡的草圖曲線）；子組合件裡的零組件不能用 id 個別結合（只能選 compound 的面）；非整數比率超過一圈後重新開檔只保留 mod 圈數；`tests/assembly/test_routing_avoid.py::test_preview_goes_around_obstacles_too_and_stays_fast`（Wave P）在這台機器耗時 136～270 ms（限制 100 ms），時間花在 `routing_avoid.find_corners` 的 A*，不是 Wave V 的程式；`tests/llm/test_assistant_tools.py`、`tests/core/test_lazy_registration.py` 的 5 個失敗來自其他 Wave 加的 `text`／`dome`／`sketch_pattern` 清單，沒有改。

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
- 已知缺口／沒驗證：球面相切只有引擎層測試（沒有用真實球形零件走過指令）；錐面也被當圓柱（半徑取面的 `radius`，不對）；角度結合的參考軸是建立當下自動取得，沒有 UI 可直接指定／顯示；障礙物格子是保守的（旋轉零件、曲面零件會多佔一點，窄於格子的縫穿不過去）；取樣面積很大的零件（數千個三角形）第一次建立障礙物較慢（之後依姿態快取）；預覽的紅段只是「彎折空間不足」，沒有檢查避障後的圓角靠近零件；曲線避障的繞行航點是正交 A* 角點，曲線可能比最短路徑繞更遠；密閉空殼內部可穿進去，但殼上的小孔（小於格子）不會被當成入口。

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

## 4. 接下來的建議順序

1. 使用者試用（基本建模、面上草圖、各特徵、草圖工具、智慧尺寸），回報問題。
2. 第一次真 API 測試（照下方「AI 助手手動測試清單」，約花幾美分）；再執行 M5-5 建模評測。
3. 組合件補強：爆炸視圖、結合可點選零件基準面／原點、角度結合在 0°/180° 的奇異點。
4. 工程圖補強（見 Wave J 備忘的缺口）。
5. 打包版：在乾淨電腦驗證、補 .ico 圖示與檔案關聯、評估數位簽章（避免防毒軟體誤刪）、`vtk.libs` 還能再瘦（換掉用到 `vtkInteractionWidgets` 的方向標記）。
6. 之後補強：掃出／疊層拉伸的引導線與相切、曲線導出複製排列、雲形線／橢圓的修剪／延伸／偏移與點在雲形線上（雲形線、橢圓、連結式轉換圖元已在 Wave O 完成）。

## 5. 尚未記入 TECH_DEBT 的重點

- 打包版只在開發機驗證過（見 Wave K 備忘「沒驗證到」）；趨勢科技會刪除 runw（無命令視窗）版 exe，所以只有 console 版。
- 缺少 `python_solvespace` 時主程式無法啟動。
- 長對話只有簡易壓縮（見 Wave H）：沒有摘要，被省略的舊結果模型只能用 `model_state` 重新查；Claude 的 prompt cache 在壓縮那一次會失效。
- Claude 連線層依賴 `httpx2`／SDK 的內部介面，升級套件時要重新檢查。

## 6. 開發規則

- 實作由 Sonnet 5.5（high）子代理做，Claude 規劃與驗收；先跑完整測試再 commit（只 commit 本機，不 push）。
- 本地 LLM 寫的程式若整段品質差，可直接重寫。
- 測試視窗與截圖一律在副螢幕、不搶焦點（見 `AGENTS.md`）。
