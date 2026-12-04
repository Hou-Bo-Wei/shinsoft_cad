"""Lesson 12 「組合件工程圖與材料明細表」: assembly views, exploded view, BOM with options, automatic balloons, layers, revision table."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, command, step, ui
from shincad.tutorials.startfiles_drawing import assembly_drawing_start, clamp_assembly

STEPS = (
    step(
        "welcome", "組合件的工程圖",
        """
這一課的主角是 **夾板組合件**：一塊底板、一塊蓋板，加上兩根定位銷（同一個零件檔用了兩次）。組合件的工程圖和零件的一樣由視圖組成，但多了兩樣東西：說明每個零件是什麼的 **材料明細表**，和圖上對應的 **零件號球**。
平常在組合件視窗按 **從組合件建立工程圖** 就會得到一張空白的組合件工程圖；這一課已經替你建好了，組合件裡也先做好了 **爆炸視圖** 的步驟（蓋板與定位銷往上分開），等一下直接拿來用。
""",
        targets=("ui:viewport", "ui:feature_tree"),
        tip="材料明細表與零件號球的項次來自同一份清單，所以圖上的號球永遠對得上表格。",
        shot="before",
    ),
    step(
        "standard_views", "放入標準三視圖",
        """
先放基礎視圖。組合件的 **標準三視圖** 和零件一樣：前視、上視、右視加等角視，每個視圖都包含全部零組件。
按 **模型視角** 右邊的 **▾**，選 **標準三視圖**。
""",
        clicks=("按 **工程圖** 分頁的 **模型視角** 右邊的 **▾**", "選 **標準三視圖**"),
        targets=("tab:工程圖", "action:standard"),
        check=check("drawing_views", count=">=4"),
        shot="after",
        demo=(command("view_standard_add", {}),),
    ),
    step(
        "exploded_view", "等角視用爆炸狀態顯示",
        """
**爆炸視圖** 把零件往外分開，讓人看清楚怎麼組裝。爆炸的步驟是在組合件裡做好的，工程圖只決定「這個視圖要不要用爆炸狀態顯示」。
點選 **等角視**，在左邊屬性欄勾選 **以爆炸狀態顯示**，蓋板與定位銷就會往上分開。由這個視圖產生的投影、剖面與細部視圖也會跟著。
""",
        clicks=("在圖紙上點 **等角視**，或點特徵管理員的 **等角視**", "在屬性欄勾選 **以爆炸狀態顯示**"),
        tip="前視、上視、右視維持組裝狀態，這是工程圖的慣例：一個視圖爆炸，其他視圖照常。",
        targets=("tree:text.等角視", "ui:property_manager"),
        check=check("drawing_views", orientation="iso", exploded=True),
        shot="after",
        demo=(command("view_edit", {"view_id": "${view_iso}", "exploded": True}),),
    ),
    step(
        "bom_place", "放置材料明細表",
        """
**材料明細表** 依組合件的零組件產生：同一個零件檔會合併成一列，數量累計（兩根定位銷是一列，數量 2）。
按 **材料明細表**，再在圖紙右下角、標題欄上方按一下；表格的右下角會對齊你按下的位置。
""",
        clicks=("按 **工程圖** 分頁的 **材料明細表**", "在圖紙右下角、標題欄上方按一下"),
        tip="材料明細表只有組合件的工程圖才能用；零件的工程圖沒有零組件清單。",
        targets=("tab:工程圖", "action:bom", "ui:viewport"),
        check=check("drawing_table", kind="bom"),
        shot="after",
        demo=(command("bom_add", {}),),
    ),
    step(
        "bom_columns", "加上「材質」欄",
        """
材料明細表的欄位可以自己選。點選明細表（圖紙上或特徵管理員的 **材料明細表**），屬性欄出現 **明細表選項**。
在 **欄位** 清單勾選 **材質**，表格就多一欄；材質取自零件檔的設定（鋁合金、鋼）。取消勾選就會拿掉那一欄。
""",
        clicks=("點選材料明細表", "在屬性欄 **明細表選項** 的 **欄位** 清單勾選 **材質**"),
        tip="**新增自訂欄** 可以加自己的欄位，例如「熱處理」，欄位的內容直接在下方的小表格輸入。",
        targets=("tree:text.材料明細表", "ui:property_manager"),
        check=check("drawing_table", kind="bom", column="material"),
        shot="after",
        demo=(command("bom_options_set", {"table_id": "${table_bom}", "columns": ["item", "name", "qty", "material"]}),),
    ),
    step(
        "bom_mode", "明細表的方式：只有零件",
        """
組合件裡還有子組合件時，明細表有三種 **方式**：**只有最上層**（子組合件算一列）、**只有零件（展開子組合件）**（把所有零件列出，數量相乘）、**縮排**（子組合件的零件接在它下面，項次 2.1、2.2…）。
這個組合件沒有子組合件，結果看起來一樣；請把 **方式** 選成 **只有零件（展開子組合件）**，這是出廠採購最常用的方式。
""",
        clicks=("在屬性欄 **明細表選項** 的 **方式** 選 **只有零件（展開子組合件）**",),
        targets=("ui:property_manager",),
        check=check("drawing_table", kind="bom", mode="parts"),
        demo=(command("bom_options_set", {"table_id": "${table_bom}", "mode": "parts"}),),
    ),
    step(
        "auto_balloons", "自動零件號球",
        """
**自動零件號球** 為選取的視圖補上明細表每個項次的號球，圍繞視圖排成一圈、互不重疊，引線指向零組件。
先點選 **等角視**，再到 **註記** 分頁按 **自動零件號球**；應該出現 1、2、3 三個號球，定位銷只有一個號球，因為兩根是同一個項次。
""",
        clicks=("點選 **等角視**", "按 **註記** 分頁的 **自動零件號球**"),
        tip="**自動零件號球（堆疊）** 會把靠得很近的零組件（螺栓、墊圈、螺帽）合成一組堆疊號球，共用一條引線。",
        targets=("tab:註記", "action:al.auto_balloon"),
        check=check("drawing_item_count", collection="balloons", count=">=3"),
        shot="after",
        demo=(command("balloon_auto_add", {"view_id": "${view_iso}", "layout": "around"}),),
    ),
    step(
        "layers", "建立圖層",
        """
**圖層** 把圖面的項目分類：例如把所有號球放在一個圖層，匯出 DXF 時就是獨立的圖層，並且可以整層隱藏或不列印。
到 **圖頁格式** 分頁按 **圖層…** 打開圖層對話框，按 **新增圖層**，會多出一個 `圖層1`；可以直接在名稱欄改名，顏色按鈕改顏色。
""",
        clicks=("按 **圖頁格式** 分頁的 **圖層…**", "按 **新增圖層**"),
        tip="對話框不是強制回應的，開著也能繼續操作圖紙；做完按 **關閉**。",
        targets=("tab:圖頁格式", "action:al.layers"),
        check=check("drawing_layers", count=">=1", assigned=">=0"),
        demo=(command("layer_add", {"name": "圖層1", "color": "#cc3300"}),),
    ),
    step(
        "layer_assign", "把號球放進圖層",
        """
項目要自己指定圖層：選取一個項目，它的屬性欄就多了 **圖層** 欄。點選任何一個零件號球（按在號球的圓圈上），在 **圖層** 欄選 `圖層1`。
被指定的項目會改用圖層的顏色與線型；沒有指定的項目留在預設圖層。
""",
        clicks=("在圖紙上點任一個零件號球的圓圈", "在屬性欄的 **圖層** 欄選 `圖層1`"),
        tip="一次選多個項目（按住 Ctrl 連續點）也可以指定同一個圖層。",
        targets=("ui:property_manager", "ui:viewport"),
        check=check("drawing_layers", assigned=">=1"),
        shot="after",
        demo=(command("layer_assign", {"items": ["${balloon_owner}"], "layer": "${layer_first}"}),),
    ),
    step(
        "revision_table", "放置修訂表",
        """
圖面改版要留下紀錄，**修訂表** 有版次、說明、日期、核准四欄。到 **註記** 分頁按 **修訂表**，在圖紙右上角按一下，表格的右上角會對齊你按下的位置。
""",
        clicks=("按 **註記** 分頁的 **修訂表**", "在圖紙右上角按一下"),
        targets=("tab:註記", "action:revision_table", "ui:viewport"),
        check=check("drawing_table", kind="revision"),
        shot="after",
        demo=(command("revision_table_add", {}),),
    ),
    step(
        "revision_row", "記錄第一次修訂",
        """
點選修訂表，屬性欄出現修訂表的儲存格；按 **新增修訂列**，新的一列會自動接續版次字母（A、B、C…）並填入今天的日期。
然後在 **說明** 欄的儲存格點兩下，輸入 `初版發行`，按 Enter。
""",
        clicks=("點選修訂表", "在屬性欄按 **新增修訂列**", "在新增那一列的 **說明** 欄點兩下，輸入 初版發行，按 Enter"),
        tip="修訂紀錄會跟圖一起存檔；改版時再按一次 **新增修訂列**，並把圖號旁的版次也一併更新。",
        targets=("tree:text.修訂表", "ui:property_manager"),
        check=check("drawing_table", kind="revision", rows=">=1"),
        shot="after",
        demo=(command("revision_row_add", {"table_id": "${table_revision}", "description": "初版發行"}),),
    ),
    step(
        "save", "儲存工程圖",
        """
按 **儲存** 把工程圖存起來。工程圖檔案裡記著組合件檔的位置，視圖、明細表、號球與圖層都是即時從組合件算出來的。
所以組合件裡增加一個零件，工程圖按 **重新計算** 後，明細表與號球項次會自動更新。
""",
        clicks=("按 **儲存**（或 Ctrl+S）",),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="夾板工程圖"),),
    ),
    step(
        "export_pdf", "匯出 PDF",
        """
最後匯出 PDF 給廠商。到 **輸出** 分頁按 **匯出 PDF…**，在對話框按 **存檔**。
被指定為不列印的圖層不會輸出到 PDF；DXF 則會依圖層分開，方便雷射或 CNC 軟體使用。
""",
        clicks=("按 **輸出** 分頁的 **匯出 PDF…**", "在對話框按 **存檔**"),
        targets=("tab:輸出", "action:pdf"),
        check=check("drawing_exported", kind="pdf"),
        demo=(ui("drawing_export", kind="pdf", name="夾板工程圖"),),
    ),
    step(
        "wrap_up", "完成：組合件工程圖的流程",
        """
你完成了組合件工程圖：標準三視圖、爆炸狀態的等角視、含材質的材料明細表、自動零件號球、圖層和修訂表。
實務上的順序大致就是這樣：先在組合件做好爆炸視圖，再建工程圖，放視圖，生明細表與號球，最後加註記與修訂紀錄再輸出。
""",
        tip="零件號球可以拖曳；項次、數量和材質改了零件檔或組合件，按 **重新計算** 就會更新。",
        targets=("ui:viewport",),
    ),
)

LESSON = Lesson(
    id="assembly-drawing-bom",
    number=12,
    category="工程圖",
    title="組合件工程圖與材料明細表",
    summary="替一個夾板組合件做工程圖：爆炸狀態的等角視、材料明細表與欄位、自動零件號球、圖層與修訂表，最後匯出 PDF。",
    minutes=30,
    kind="drawing",
    goal="學會建立組合件的工程圖：爆炸視圖、材料明細表的方式與欄位、自動零件號球、圖層與修訂表。",
    steps=STEPS,
    start=assembly_drawing_start(clamp_assembly, "夾板工程圖", "從一張還沒有視圖的 A3 組合件工程圖開始（組合件：夾板組合件，已有爆炸步驟）"),
)
