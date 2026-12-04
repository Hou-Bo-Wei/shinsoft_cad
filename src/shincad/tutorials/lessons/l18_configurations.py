"""Lesson 18 「組態與評估工具：可調整的底板」: parameters, configurations, the design table, 質量屬性, 量測, 剖面視角, 曲率 and 斑馬紋."""

from __future__ import annotations

from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.tutorials.model import Lesson, check, command, step, ui
from shincad.tutorials.startfiles import part_start


def _build_plate(session: Session) -> None:
    """An 80 x 50 x 10 mm plate with a Ø12 hole in the middle (the thickness is a plain number for now)."""
    part_id = session.document.parts[0].id
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(-40, -25, 40, 25)
    sketch.add_circle_xy(0, 0, 6)
    made = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}, "name": "底板草圖"})
    session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": made.data["feature_id"], "depth": 10}, "name": "底板"})


def _bottom_edge(y: float) -> dict:
    """A long straight edge of the plate's bottom face at ``y`` (the bottom stays at z = 0 whatever the thickness)."""
    return {"filters": [{"type": "line"}, {"near": {"point": [0, y, 0], "dist": 1}}]}


STEPS = (
    step(
        "welcome", "一個零件，好幾種尺寸",
        """
同一個底板常常要做成薄的、標準的、厚的好幾種；為每一種各存一個檔案很難維護。**組態** 讓一個零件記住好幾種版本，換組態時模型自動重新計算。
這一課先用 **參數** 把厚度變成可調的數字，再做出 **厚版** 與 **薄版** 組態和 **設計表格**，最後用評估工具檢查結果。
""",
        targets=("ui:feature_tree", "menu:插入"),
        tip="左窗格有四個分頁：**特徵管理員**、**屬性管理員**、**組態管理員** 和 **參數**，這一課會用到後三個。",
        shot="before",
    ),
    step(
        "parameter", "新增參數 t",
        """
**參數** 是整個零件共用的變數，特徵的數字欄可以直接打參數名稱或運算式。切到左窗格的 **參數** 分頁，**名稱** 填 t、**值／運算式** 填 10，按 **新增／更新**。
這個 t 就是底板的厚度。
""",
        clicks=("在左窗格切到 **參數** 分頁", "**名稱** 填 t、**值／運算式** 填 10", "按 **新增／更新**"),
        targets=("ui:feature_tree",),
        check=check("part_param", name="t", value=10),
        demo=(command("param_set", {"part_id": "${part_id}", "name": "t", "value": 10}),),
    ),
    step(
        "equation", "讓厚度等於 t",
        """
在特徵管理員雙擊 **底板**，把 **深度** 欄的數字換成 t，按 **確定**。欄位裡也可以寫運算式，例如 t*2 或 t/2+1。
從現在起厚度由參數 t 決定，改 t 整個零件就跟著變。
""",
        clicks=("在特徵管理員雙擊 **底板**", "把 **深度** 欄改成 t", "按 **確定**"),
        tip="打錯參數名稱時表單會顯示紅字錯誤；參數名稱不分大小寫以外的字元都要完全相同。",
        targets=("tree:feature.extrude", "field:extrude.depth"),
        check=check("feature_param", type="extrude", key="depth", value="t"),
        demo=(command("feature_edit", {"part_id": "${part_id}", "feature_id": "${extrude_1}", "params": {"depth": "t"}}),),
    ),
    step(
        "add_config", "新增組態：厚版",
        """
切到左窗格的 **組態管理員**，按 **新增組態**，名稱輸入「厚版」。新組態是目前組態（**預設**）的複本，而且會自動切換過去。
之後在厚版做的修改，只會影響厚版。
""",
        clicks=("在左窗格切到 **組態管理員** 分頁", "按 **新增組態**，輸入名稱 厚版後按 **確定**"),
        targets=("ui:feature_tree",),
        check=check("config_active", name="厚版"),
        demo=(command("config_add", {"part_id": "${part_id}", "name": "厚版", "description": "厚 20 mm", "activate": True}),),
    ),
    step(
        "thick_value", "在厚版把 t 改成 20",
        """
確定現在使用中的組態是 **厚版**，回到 **參數** 分頁把 t 改成 20，按 **新增／更新**。
如果程式問你要改 **此組態** 還是 **所有組態**，選 **此組態**，這樣預設組態的 t 仍然是 10。
""",
        clicks=("在 **參數** 分頁選 t，**值／運算式** 改成 20", "按 **新增／更新**，選 **此組態**"),
        targets=("ui:feature_tree",),
        check=check("part_param", name="t", value=20),
        shot="after",
        demo=(command("param_set", {"part_id": "${part_id}", "name": "t", "value": 20, "config_scope": "this"}),),
    ),
    step(
        "design_table", "設計表格：一次編輯所有組態",
        """
按 **插入 → 設計表格…**（或組態管理員的 **設計表格…**），表格每一列是一個組態、每一欄是一個參數或屬性。按 **選擇欄位…** 選 t 和 **$說明**，再按 **新增列** 加一列「薄版」，t 填 5。
按 **套用**，薄版組態就建好了，預設是 10、厚版是 20、薄版是 5。
""",
        clicks=("按 **插入** 功能表的 **設計表格…**", "按 **選擇欄位…** 勾選 t 與 $說明", "按 **新增列** 加一列 薄版，t 填 5", "按 **套用**，再按 **關閉**"),
        tip="欄位可以是參數（t）、特徵的數字（depth@底板）、草圖尺寸、壓縮狀態（$壓縮@特徵）、材質（$材質）和說明（$說明）；也能匯入匯出 CSV。",
        targets=("action:config_tools.design_table", "menu:插入"),
        check=check("config_exists", count=3),
        shot="after",
        demo=(command("design_table_set", {
            "part_id": "${part_id}", "columns": ["t", "$說明"],
            "rows": [
                {"config": "預設", "values": [10, "標準 10 mm"]},
                {"config": "厚版", "values": [20, "厚 20 mm"]},
                {"config": "薄版", "values": [5, "薄 5 mm"]},
            ],
        }),),
    ),
    step(
        "switch_config", "切換到薄版",
        """
在 **組態管理員** 雙擊 **薄版**（或選好後按 **切換**），模型立刻重新計算成 5 mm 厚。切換組態是可以復原的。
組態名稱旁會標「（使用中）」，**覆寫** 欄顯示這個組態改過幾個值。
""",
        clicks=("在 **組態管理員** 雙擊 **薄版**",),
        targets=("ui:feature_tree",),
        check=check("config_active", name="薄版"),
        shot="after",
        demo=(command("config_activate", {"part_id": "${part_id}", "name": "薄版"}),),
    ),
    step(
        "mass", "質量屬性：三種組態的重量",
        """
**質量屬性** 會用目前使用中的組態算體積、質量和重心。薄版的體積大約是標準版的一半，切到別的組態再看一次，數字會跟著變。
這個零件還沒有指定材質，要看質量請先在 **材質** 指定一個。
""",
        clicks=("按 **評估** 分頁的 **質量屬性**", "切換不同的組態，看數字的變化"),
        targets=("tab:評估", "action:evaluate.mass_properties"),
        check=check("panel_open", id="mass_properties"),
        shot="after",
        demo=(ui("open_panel", id="mass_properties"),),
    ),
    step(
        "measure_open", "量測：開始量測",
        """
按 **量測**，會出現量測面板。在圖形區點選面、邊或頂點就會量測，不需要按 Ctrl；再點一次已選的項目可移除，點空白處清除。
面板上的 **圓弧／圓** 可以選 **最短距離**、**中心距離** 或 **最長距離**。
""",
        clicks=("按 **評估** 分頁的 **量測**",),
        targets=("tab:評估", "action:evaluate.measure"),
        check=check("panel_open", id="measure"),
        demo=(ui("open_panel", id="measure"),),
    ),
    step(
        "measure_pick", "量兩條邊的距離",
        """
在圖形區依序點底板底面前後兩條長邊（先轉到下視或轉動視角，才看得到底面）。圖形區會直接畫出距離線和數字，面板的清單也記下 50 mm。
勾 **顯示 XYZ 量測** 會再畫出 ΔX（紅）、ΔY（綠）、ΔZ（藍）三段；**點對點** 則量任意兩點。
""",
        clicks=("轉到下視（按空白鍵選 **下視**）", "點底面前側的長邊，再點後側的長邊", "勾 **顯示 XYZ 量測**，看圖上的三段線"),
        tip="再按 **量測歷程** 可以看量過的所有結果，**複製** 能貼到文件裡。",
        targets=("ui:viewport", "action:view_actions.bottom"),
        check=check("selected", kind="edge", count=2),
        shot="after",
        demo=(ui("select", edges=[_bottom_edge(-25), _bottom_edge(25)]),),
    ),
    step(
        "section", "剖面視角：切開看裡面",
        """
按圖形區上方 **檢視工具列** 最右邊的 **剖面視角**，選 **前視基準面**，勾 **顯示剖面封蓋**，拖曳平面上的箭頭可以前後移動剖面。
這只是一種檢視，不會改模型、也不會存進檔案；按 **確定** 保留剖面，按 **取消** 還原。
""",
        clicks=("按 **檢視工具列** 最右邊的 **剖面視角**", "選 **前視基準面**，勾 **顯示剖面封蓋**", "拖曳箭頭看孔的截面，再按 **確定** 或 **取消**"),
        targets=("ui:hud",),
    ),
    step(
        "curvature", "曲率與斑馬紋：檢查曲面品質",
        """
按 **評估** 分頁的 **曲率**，凸的面是紅色、凹的面是藍色、平面是灰色，圓孔的內壁顏色和平面明顯不同；再按 **斑馬紋** 看反射條紋，曲面的條紋要連續才表示曲面光順。
一次只開一個分析，按面板的 **關閉** 會回到一般塗彩；兩個都看過後按 **下一步**。
""",
        clicks=("按 **評估** 分頁的 **曲率**，看過後按面板的 **關閉**", "按 **評估** 分頁的 **斑馬紋**，轉動視角看條紋移動", "按面板的 **關閉**"),
        tip="**曲率種類** 可選平均、高斯、最大、最小；**條紋密度** 與 **條紋方向** 可以調。",
        targets=("tab:評估", "action:analysis.curvature", "action:analysis.zebra"),
    ),
    step(
        "save", "儲存檔案",
        """
最後按 **儲存**。所有組態、參數和設計表格的內容都存在同一個 `.shcad` 檔裡；組合件與工程圖可以指定要用哪個組態。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="可調整底板"),),
    ),
)

LESSON = Lesson(
    id="configurations",
    number=18,
    category="進階",
    title="組態與評估工具：可調整的底板",
    summary="用參數與運算式讓厚度可調，做出厚版、薄版組態與設計表格，再用質量屬性、量測、剖面視角、曲率與斑馬紋檢查。",
    minutes=30,
    kind="part",
    goal="學會用參數、組態與設計表格管理同一零件的多種尺寸，並用質量屬性、量測、剖面與顏色分析檢查零件。",
    steps=STEPS,
    start=part_start(_build_plate, "可調整底板", "從一個 80 × 50 × 10 mm、中間有 Ø12 孔的底板開始"),
)
