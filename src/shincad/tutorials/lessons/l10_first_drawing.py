"""Lesson 10 「第一張工程圖」: sheet size and format, standard views, model items, a manual dimension, tidy up, title block, PDF / DXF."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, command, step, ui
from shincad.tutorials.startfiles_drawing import drawing_start, plate_part

STEPS = (
    step(
        "welcome", "認識工程圖視窗",
        """
這一課要替 **支撐板**（100 × 60 × 10 mm、兩個 Ø10 圓孔、四角 R5）畫出第一張工程圖。工程圖和零件檔是連在一起的：視圖都是從 `支撐板.shcad` 即時算出來的，零件改了，工程圖按 **重新計算** 就跟著更新。
畫面左邊是工程圖的 **特徵管理員**（圖頁與視圖的清單）和下面的屬性欄，中間是白色圖紙，上方的指令分頁是 **工程圖**、**註記**、**工程圖草圖**、**圖頁格式**、**輸出**。
平常你在零件視窗按 **從零件建立工程圖** 就會得到一張這樣的空白工程圖；這一課已經替你建好了。
""",
        targets=("ui:command_manager", "ui:feature_tree", "ui:viewport"),
        tip="工程圖裡的尺寸和視圖不是畫出來的，而是模型投影出來的，所以不會和零件不一致。",
        shot="before",
    ),
    step(
        "sheet_size", "圖紙大小改成 A4",
        """
這個零件只有 100 mm 寬，A3 的圖紙太大了，我們換成 **A4**。紙張大小在左邊的 **工程圖屬性** 裡，沒有選取任何東西時就會顯示這個表單。
如果表單太矮，把滑鼠放在屬性欄上用滾輪往下捲，就會看到 **圖頁** 下面的 **紙張大小**。
""",
        clicks=("在圖紙的空白處按一下，取消所有選取", "在左邊屬性欄的 **圖頁** 區找到 **紙張大小**，選 **A4**"),
        tip="**方向** 可以選橫式或直式；機械圖通常用橫式。",
        targets=("ui:property_manager",),
        check=check("drawing_sheet", size="A4"),
        demo=(command("sheet_edit", {"sheet_id": "sheet1", "size": "A4"}),),
    ),
    step(
        "sheet_format", "套用 CNS 圖頁格式",
        """
**圖頁格式** 是印在空白圖紙上的圖框和標題欄。預設是一個簡單的標題欄，我們改用 **CNS** 的標準格式。
在屬性欄的 **圖頁格式** 區，**內建格式** 下拉選單選 **CNS**，再按 **套用**；圖紙大小不會改變，仍然是 A4。
""",
        clicks=("在屬性欄的 **圖頁格式** 區，**內建格式** 選 **CNS**", "按旁邊的 **套用**"),
        tip="選 **CNS A3** 之類帶紙張大小的格式，紙張大小也會一起改。",
        targets=("ui:property_manager",),
        check=check("drawing_sheet", format="CNS"),
        demo=(command("sheet_format_apply", {"sheet_id": "sheet1", "format": "CNS", "keep_size": True}),),
    ),
    step(
        "title_block", "填寫標題欄",
        """
標題欄的文字來自 **工程圖屬性**：名稱和材質已經自動取自零件（支撐板、鋁合金 6061），日期是今天。
我們補上 **圖號** 和 **繪圖者**：在屬性欄的 **圖號** 欄輸入 `SP-001`，在 **繪圖者** 欄輸入你的名字，各按 Enter。圖紙右下角的標題欄會立刻更新。
""",
        clicks=("在屬性欄的 **圖號** 欄輸入 SP-001，按 Enter", "在 **繪圖者** 欄輸入你的名字，按 Enter"),
        targets=("ui:property_manager",),
        check=check("drawing_title", fields="number,author"),
        demo=(command("drawing_properties", {"number": "SP-001", "author": "學員"}),),
    ),
    step(
        "standard_views", "放入標準三視圖",
        """
**標準三視圖** 一次放好 **前視**、**上視**、**右視** 和一個 **等角視**，並自動挑一個能放進圖紙的比例。前視是基準視圖，上視和右視都是它的投影視圖。
按 **模型視角** 右邊的 **▾**，在清單裡選 **標準三視圖**。
""",
        clicks=("按 **工程圖** 分頁的 **模型視角** 右邊的 **▾**", "選 **標準三視圖**"),
        tip="按鈕顯示的是上次用過的指令；如果已經顯示 **標準三視圖** 就直接按它。",
        targets=("tab:工程圖", "action:standard"),
        check=check("drawing_views", count=">=4"),
        shot="after",
        demo=(command("view_standard_add", {}),),
    ),
    step(
        "read_views", "認識視圖的排列",
        """
CNS 和 ISO 用 **第一角法**：從前面看到的前視放在中間，上視在它的 **下方**，右視在它的 **左邊**；美國的第三角法剛好相反。投影法可以在 **工程圖屬性** 的 **投影法** 切換。
上視和右視是前視的 **投影視圖**，永遠和前視對齊：拖曳上視只能上下移動，拖曳前視則三個視圖一起動。等角視是獨立的視圖，可以放在任何地方。
""",
        targets=("ui:viewport", "ui:feature_tree"),
        tip="特徵管理員裡，上視和右視縮排在前視底下，就是因為它們是前視的投影視圖。",
        shot="before",
    ),
    step(
        "move_iso", "把等角視移到右上角",
        """
整理圖面的第一步是把視圖放在好看的位置。等角視只是幫讀圖的人想像形狀，通常放在圖紙右上角。
用 **選取** 按住 **等角視** 的線條或框內，拖曳到右上方的空白處再放開；游標移到視圖的線條上時線條會高亮，表示點得到它。
""",
        clicks=("按 **工程圖** 分頁的 **選取**（預設就是它）", "在 **等角視** 上按住左鍵，拖到圖紙右上方的空白處，放開"),
        tip="要拖的是視圖本身；點到尺寸或註解會變成拖曳那個項目。",
        targets=("action:select", "ui:viewport"),
        check=check("drawing_view_at", orientation="iso", min_x=235, min_y=160),
        demo=(command("view_edit", {"view_id": "${view_iso}", "position": [255, 178]}),),
    ),
    step(
        "model_items", "匯入模型項目",
        """
**模型項目** 把零件裡已有的尺寸直接搬到工程圖：草圖的長、寬、孔徑、孔位、圓角半徑 R5 都會出現在對應的視圖上，不必一個一個重標。
沒有選視圖時會處理所有視圖；如果先選了某一個視圖，就只匯入那個視圖，而你剛拖曳過等角視，它還在選取中，所以要先取消選取。尺寸是自動排好位置的，之後可以拖曳調整。
""",
        clicks=("在圖紙的空白處按一下，取消選取", "按 **工程圖** 分頁的 **模型項目**"),
        tip="這些尺寸來自零件，要改數值得回零件改；工程圖上只能改它的文字與位置。",
        targets=("tab:工程圖", "action:model_items"),
        check=check("drawing_dimensions", source="model", count=">=7"),
        shot="after",
        demo=(command("dimension_import_model", {}),),
    ),
    step(
        "manual_dimension", "手動標註兩孔的中心距",
        """
零件裡沒有「兩孔中心距 60」這個尺寸，所以要自己標。**智慧型尺寸** 會依你點的東西猜你要標什麼：點兩個點就是兩點之間的距離。
在上視圖，先點左邊圓孔的圓心（游標靠近圓心會吸附成一個點），再點右邊圓孔的圓心，往上移動到圖形外面按一下放置，尺寸就出現了。
""",
        clicks=("按 **工程圖** 分頁的 **智慧型尺寸**", "在上視圖點左邊圓孔的圓心", "點右邊圓孔的圓心", "往上移動，在視圖外面按一下放置"),
        tip="尺寸線放在兩個點的上方或下方是水平尺寸，放在左右則是垂直尺寸；按 Esc 取消重來。",
        targets=("action:dimension", "ui:viewport"),
        check=check("drawing_dimensions", source="manual", count=">=1"),
        shot="after",
        demo=(command("dimension_add", {
            "view_id": "${view_top}", "type": "horizontal", "pts": [[-30, 0], [30, 0]], "placement": [0, 44],
        }),),
    ),
    step(
        "note", "加一則註解",
        """
圖面上的文字說明用 **註解**。按 **註解** 後在圖紙上空白處按一下，跳出對話框，輸入文字再按確定。
我們寫一則加工說明：`未註明圓角 R5，毛邊去除`。註解會放在你按下的位置，之後可以拖曳，或在上面按兩下改文字。
""",
        clicks=("按 **工程圖** 分頁的 **註解**", "在圖紙左下方的空白處按一下", "輸入文字後按 **確定**"),
        targets=("action:note", "ui:viewport"),
        check=check("drawing_item_count", collection="notes", count=">=1"),
        shot="after",
        demo=(command("note_add", {"text": "未註明圓角 R5，毛邊去除", "position": [18, 48]}),),
    ),
    step(
        "save", "儲存工程圖",
        """
工程圖要存成它自己的 `.shdrw` 檔，檔案裡只記錄視圖與標註，並用相對路徑指向零件檔，所以零件檔和工程圖放在同一個資料夾最不容易出問題。
按 **儲存**（或 Ctrl+S）；因為這份檔案是從檔案開啟的，會直接存回原來的位置。
""",
        clicks=("按 **儲存**（或 Ctrl+S）",),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="支撐板工程圖"),),
    ),
    step(
        "export_pdf", "匯出 PDF",
        """
要交給廠商或列印時，匯出 PDF 最方便：每張圖頁會變成一頁，紙張大小與比例都是正確的，線條是向量，放大不會糊。
到 **輸出** 分頁按 **匯出 PDF…**，在檔案對話框確認檔名後按 **存檔**。
""",
        clicks=("按 **輸出** 分頁的 **匯出 PDF…**", "在對話框按 **存檔**"),
        targets=("tab:輸出", "action:pdf"),
        check=check("drawing_exported", kind="pdf"),
        demo=(ui("drawing_export", kind="pdf", name="支撐板工程圖"),),
    ),
    step(
        "export_dxf", "匯出 DXF",
        """
**DXF** 是給 CAD 與雷射、CNC 軟體交換用的格式。**匯出 DXF…** 匯出的是目前這張圖頁，單位 mm，視圖、尺寸與註解都變成 DXF 的實體與圖層。
同樣在 **輸出** 分頁按 **匯出 DXF…**，按 **存檔**。
""",
        clicks=("按 **輸出** 分頁的 **匯出 DXF…**", "在對話框按 **存檔**"),
        targets=("tab:輸出", "action:dxf"),
        check=check("drawing_exported", kind="dxf"),
        demo=(ui("drawing_export", kind="dxf", name="支撐板工程圖"),),
    ),
    step(
        "wrap_up", "完成：零件改了，圖會跟著改",
        """
你完成了第一張工程圖：設定圖紙與標題欄、放標準三視圖、匯入模型項目、手動補尺寸、加註解，並匯出 PDF 與 DXF。
最後一個觀念：視圖和模型項目尺寸都跟著零件走。回到零件把孔徑改掉，再回到工程圖按 **重新計算**（Ctrl+B），孔和它的尺寸都會更新；手動標的尺寸因為吸附在邊線上，也會跟著移動。
下一課會學剖面視圖、細部放大圖與符號。
""",
        targets=("action:rebuild",),
        tip="尺寸或符號失去吸附的邊線時會變成橄欖色（懸置），可以刪除或重新吸附。",
    ),
)

LESSON = Lesson(
    id="first-drawing",
    number=10,
    category="工程圖",
    title="第一張工程圖",
    summary="替一個鋁合金支撐板建立 A4 工程圖：CNS 圖框、標準三視圖、模型項目與手動尺寸、註解，最後匯出 PDF 與 DXF。",
    minutes=25,
    kind="drawing",
    goal="學會建立並整理一張工程圖：選紙張與圖頁格式、填標題欄、放標準三視圖、匯入與手動標註尺寸、儲存與匯出。",
    steps=STEPS,
    start=drawing_start(plate_part, "支撐板", "支撐板工程圖", "從一張還沒有視圖的 A3 工程圖開始（模型：支撐板）"),
)
