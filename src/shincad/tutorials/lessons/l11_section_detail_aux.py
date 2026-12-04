"""Lesson 11 「剖面、細部與輔助視圖」: section, detail and auxiliary views, crop, centre marks, hole callout, symbols, notes."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, command, step, ui
from shincad.tutorials.startfiles_drawing import drawing_start, wedge_part

STEPS = (
    step(
        "welcome", "這一課的零件與目標",
        """
這一課的零件是 **斜面座**：80 × 50 × 30 mm 的塊，右上角有一個 45° 斜面，頂面有一個貫穿的柱孔（Ø10，柱孔 Ø18 深 8），斜面與頂面相交處有 R3 圓角。
只看三視圖看不出孔的內部形狀，也看不出斜面的真實大小，所以我們要用 **剖面視圖**、**輔助視圖** 和 **細部放大圖** 補上，再加中心線、孔標註、表面粗糙度、基準與幾何公差。
這一課的工程圖已經建好，是還沒有視圖的 A3 空白圖紙。
""",
        targets=("ui:viewport", "ui:feature_tree"),
        shot="before",
    ),
    step(
        "standard_views", "放入標準三視圖",
        """
先放基礎視圖：**標準三視圖** 會放前視、上視、右視和等角視。後面的剖面、細部與輔助視圖都是從這些視圖「長」出來的，所以要先有它們。
按 **模型視角** 右邊的 **▾**，選 **標準三視圖**。
""",
        clicks=("按 **工程圖** 分頁的 **模型視角** 右邊的 **▾**", "選 **標準三視圖**"),
        targets=("tab:工程圖", "action:standard"),
        check=check("drawing_views", count=">=4"),
        shot="after",
        demo=(command("view_standard_add", {}),),
    ),
    step(
        "section_view", "畫剖面線，產生剖面視圖",
        """
**剖面視圖** 用一個切平面把零件切開，看內部。我們要切過圓孔的中心：在 **上視圖**（前視圖下方那個長方形）上畫一條水平的剖面線，經過圓孔的中心。
按 **剖面視圖** 後，在上視圖左邊緣、與圓孔同高處按第一點，水平往右移到視圖右邊緣外按第二點（接近水平時會自動吸附），再往下移到空白處按一下放置。
""",
        clicks=(
            "按 **工程圖** 分頁的 **剖面視圖**", "在上視圖左邊緣、與圓孔圓心同高的地方按一下（剖面線起點）",
            "水平往右移到視圖右邊緣外，再按一下（剖面線終點）", "往下移到空白處按一下，放置剖面視圖",
        ),
        tip="剖面線兩端的箭頭指向看過去的方向；放置時按在哪一側，箭頭就指向那一側。放反了可以在屬性欄勾選 **反向**。",
        targets=("tab:工程圖", "action:section", "ui:viewport"),
        check=check("drawing_views", kind="section"),
        shot="after",
        demo=(command("view_section_add", {"parent_id": "${view_top}", "p1": [-50, 0], "p2": [50, 0], "position": [194, 88]}),),
    ),
    step(
        "hatch", "調整剖面線間距",
        """
剖面視圖在被切到的材料上畫斜線（剖面線），讀圖的人一看就知道哪裡是實心。視圖名稱 **剖面 A-A** 的字母和圖上剖面線兩端的字母是對應的。
點選剖面視圖（在圖紙上或特徵管理員的 **剖面 A-A**），在左邊屬性欄把 **剖面線間距** 改成 2，按 Enter，斜線會變密。
""",
        clicks=("在圖紙上點剖面視圖，或點特徵管理員的 **剖面 A-A**", "在屬性欄的 **剖面線間距** 輸入 2，按 Enter"),
        tip="**剖面線角度** 預設 45°；相鄰零件的剖面線通常用不同角度，才分得出來。",
        targets=("tree:text.剖面 A-A", "ui:property_manager"),
        check=check("drawing_views", kind="section", hatch_spacing=2),
        demo=(command("view_edit", {"view_id": "${view_section}", "hatch_spacing": 2}),),
    ),
    step(
        "detail_view", "細部放大圖：看清 R3 圓角",
        """
太小的特徵在整張圖上看不清楚，**細部放大圖** 圈出一小塊範圍，用較大的比例另外畫出來。我們圈前視圖右上角斜面和頂面相交的 R3 圓角。
按 **細部放大圖**，在前視圖斜面頂端的圓角處按一下作為圓心，再按圓周上的一點決定範圍（半徑約 8 mm），最後在右上方空白處按一下放置。
""",
        clicks=(
            "按 **工程圖** 分頁的 **細部放大圖**", "在前視圖斜面頂端的圓角處按一下（圓心）", "往外移再按一下，決定圓的大小",
            "在圖紙右上方的空白處按一下放置",
        ),
        tip="視圖上的圓和字母（B）會標出被放大的範圍。",
        targets=("tab:工程圖", "action:detail", "ui:viewport"),
        check=check("drawing_views", kind="detail"),
        shot="after",
        demo=(command("view_detail_add", {"parent_id": "${view_front}", "center": [20, 15], "radius": 8, "position": [372, 248]}),),
    ),
    step(
        "detail_scale", "把細部放大圖改成 4:1",
        """
細部放大圖預設是父視圖比例的 2 倍，圓角還是不夠大。選取 **詳細 B**，在屬性欄的 **比例** 欄輸入 4:1 再按 Enter。
放大圖標題下方會顯示新的比例；圖紙上的視圖範圍圓不變，變的是這張放大圖畫得多大。
""",
        clicks=("點特徵管理員的 **詳細 B**（或圖紙上的放大圖）", "在屬性欄的 **比例** 輸入 4:1，按 Enter"),
        targets=("tree:text.詳細 B", "ui:property_manager"),
        check=check("drawing_views", kind="detail", scale=4),
        demo=(command("view_edit", {"view_id": "${view_detail}", "scale": "4:1"}),),
    ),
    step(
        "aux_view", "輔助視圖：看斜面的真實大小",
        """
斜面和圖紙不平行，三視圖裡它被縮短了。**輔助視圖** 垂直於一條參考邊往外看，斜面就以真實大小出現。
按 **輔助視圖**，先點前視圖上的斜邊作為參考邊，再往斜面外側（右上方）移動，按一下放置。
""",
        clicks=("按 **工程圖** 分頁的 **輔助視圖**", "點前視圖右上的斜邊（參考邊）", "往右上方的空白處移動，按一下放置"),
        tip="新視圖永遠垂直於參考邊，只能沿著那個方向移動；擋到等角視的話，把等角視拖到別處。",
        targets=("tab:工程圖", "action:aux_view", "ui:viewport"),
        check=check("drawing_views", kind="auxiliary"),
        shot="after",
        demo=(
            command("view_edit", {"view_id": "${view_iso}", "position": [345, 135]}),  # out of the way of the new view
            command("view_auxiliary_add", {"parent_id": "${view_front}", "p1": [30, 5], "p2": [20, 15], "position": [244, 250]}),
        ),
    ),
    step(
        "crop_view", "裁剪輔助視圖",
        """
輔助視圖把整個零件都投影出來了，但我們只想看斜面。**裁剪視圖** 只保留圓內的線條：在輔助視圖按圓心，再按圓周上的一點。
按 **輔助視圖** 右邊的 **▾**，選 **裁剪視圖**；圓心點在斜面的中央，半徑大到蓋住整個斜面。
""",
        clicks=("按 **輔助視圖** 右邊的 **▾**，選 **裁剪視圖**", "在輔助視圖的斜面中央按一下（圓心）", "往外移，蓋住整個斜面後再按一下"),
        tip="按住 Shift 再按第一點，可以改畫封閉的雲形線，一個一個點描出範圍，按兩下結束。",
        targets=("tab:工程圖", "action:crop", "ui:viewport"),
        check=check("drawing_views", kind="auxiliary", cropped=True),
        shot="after",
        demo=(command("view_crop_set", {"view_id": "${view_aux}", "profile": {"kind": "circle", "center": [13, -13], "radius": 31}}),),
    ),
    step(
        "center_marks", "替圓孔加中心符號線",
        """
**中心符號線** 是圓孔中心的十字，讀圖的人靠它找孔位。按 **中心符號線** 後，點上視圖的圓孔邊線就替那個圓加上十字。
按住 Ctrl 再點視圖，會一次替那個視圖裡所有的圓加上。
""",
        clicks=("按 **工程圖** 分頁的 **中心符號線**", "按住 Ctrl，在上視圖按一下"),
        tip="只想加某一個圓時，不按 Ctrl，直接點那個圓的邊線。",
        targets=("tab:工程圖", "action:center_mark", "ui:viewport"),
        check=check("drawing_item_count", collection="marks", count=">=1"),
        shot="after",
        demo=(command("center_mark_add", {"view_id": "${view_top}"}),),
    ),
    step(
        "centerline", "在剖面視圖畫孔的中心線",
        """
剖面視圖裡的孔變成兩條平行的直線，需要用 **中心線**（點劃線）標出軸心。按 **中心符號線** 右邊的 **▾**，選 **中心線**。
依序點孔的左壁線和右壁線，中心線會自動畫在兩條線的正中間，上下各多伸出一小段。
""",
        clicks=("按 **中心符號線** 右邊的 **▾**，選 **中心線**", "點剖面視圖中孔的左壁線", "點孔的右壁線"),
        tip="也可以點兩個圓或兩個點，中心線會連起它們的中心。",
        targets=("tab:工程圖", "action:centerline", "ui:viewport"),
        check=check("drawing_item_count", collection="marks", count=">=2"),
        shot="after",
        demo=(command("centerline_add", {"view_id": "${view_section}", "p1": [-15, -14], "p2": [-15, 14]}),),
    ),
    step(
        "hole_callout", "模型項目：孔標註與圓角",
        """
孔不是用一般尺寸標，而是用 **孔標註**：`Ø10 通孔`，柱孔再加一行 `柱孔 Ø18 ▽8`（直徑與深度）。零件裡的孔特徵、圓角半徑 R3 都記得這些資料。
先按 **選取** 並在圖紙空白處按一下取消選取（有選視圖時只會匯入那個視圖），再按 **模型項目**，這些標註就會出現在適當的視圖上；孔排列時還會自動加上 `4X` 這類數量。
""",
        clicks=("按 **工程圖** 分頁的 **選取**，在圖紙的空白處按一下，取消選取", "按 **工程圖** 分頁的 **模型項目**"),
        tip="孔標註會跟著零件：把孔徑改掉再按 **重新計算**，文字也會更新。",
        targets=("tab:工程圖", "action:model_items"),
        check=check("drawing_dimensions", type="callout"),
        shot="after",
        demo=(command("dimension_import_model", {}),),
    ),
    step(
        "surface_finish", "標註表面粗糙度",
        """
加工面要標粗糙度。在 **註記** 分頁按 **表面粗糙度**，點前視圖的頂面邊線，符號就放在那條邊上，尖端朝向遠離視圖中心的一側。
放好後符號會被選取，左邊屬性欄出現 **表面粗糙度** 表單：把 **Ra 值** 從 3.2 改成 1.6，按 Enter。
""",
        clicks=("按 **註記** 分頁的 **表面粗糙度**", "點前視圖的頂面邊線", "在屬性欄把 **Ra 值** 改成 1.6，按 Enter"),
        tip="**加工方式** 可選需去除材料加工、基本符號或不去除材料。",
        targets=("tab:註記", "action:surface_finish", "ui:property_manager"),
        check=check("drawing_annotations", kind="surface_finish", field="ra", value="1.6"),
        shot="after",
        demo=(command("surface_finish_add", {"view_id": "${view_front}", "position": [-33, 15], "angle": 90, "ra": "1.6", "machining": "required"}),),
    ),
    step(
        "datum", "標註基準特徵 A",
        """
幾何公差要有基準：**基準特徵符號** 是方框內寫字母，用引線與三角形指向基準面。先點要當基準的邊線（前視圖的底邊），再按一下放置方框。
代號會自動從 A 開始接續，之後可以在屬性欄的 **基準代號** 修改。
""",
        clicks=("按 **註記** 分頁的 **基準特徵符號**", "點前視圖的底邊", "在底邊下方按一下，放置方框"),
        targets=("tab:註記", "action:datum", "ui:viewport"),
        check=check("drawing_annotations", kind="datum"),
        shot="after",
        demo=(command("datum_add", {"view_id": "${view_front}", "position": [-30, -27], "target": [-30, -15]}),),
    ),
    step(
        "gdt", "標註幾何公差：頂面對基準 A 平行",
        """
**幾何公差** 是特徵控制框，說明一個面的形狀、方向或位置要多準。先點前視圖頂面的邊線（引線指向的位置），再按一下放置框。
工具放下的是預設內容（位置度 Ø0.1 A），在左邊屬性欄把 **符號** 改成 **平行度**，**公差值** 改成 0.05，並取消 **公差帶為直徑（Ø）**，意思是頂面必須與基準 A 平行到 0.05 mm 以內。
""",
        clicks=(
            "按 **註記** 分頁的 **幾何公差**", "點前視圖頂面的邊線", "在上方空白處按一下放置",
            "在屬性欄把 **符號** 改成 **平行度**，**公差值** 輸入 0.05，取消 **公差帶為直徑（Ø）**",
        ),
        tip="框裡最多可放三個基準（基準 1、2、3），欄位在屬性欄的最下面。",
        targets=("tab:註記", "action:gdt", "ui:property_manager"),
        check=check("drawing_annotations", kind="gdt", field="tolerance", value="0.05"),
        shot="after",
        demo=(command("gdt_add", {
            "view_id": "${view_front}", "position": [-8, 28], "target": [-12, 15], "symbol": "parallelism", "tolerance": "0.05",
            "diameter": False, "datums": [{"label": "A"}],
        }),),
    ),
    step(
        "note", "加一則技術要求註解",
        """
最後在圖紙空白處加一則註解，寫上通用的技術要求。按 **註解**，在圖紙左下方按一下，輸入文字後按 **確定**。
我們寫：`未註明倒角 C1，銳邊去除，表面處理：發黑`。
""",
        clicks=("按 **工程圖** 分頁的 **註解**", "在圖紙左下方空白處按一下", "輸入文字後按 **確定**"),
        targets=("action:note", "ui:viewport"),
        check=check("drawing_item_count", collection="notes", count=">=1"),
        shot="after",
        demo=(command("note_add", {"text": "未註明倒角 C1，銳邊去除，表面處理：發黑", "position": [20, 70]}),),
    ),
    step(
        "save", "儲存並整理",
        """
按 **儲存** 把工程圖存起來。回頭看整張圖：三視圖加上剖面 A-A、詳細 B 與輔助視圖 C，已經把孔的內部、小圓角和斜面的真實形狀都表達清楚。
視圖太擠時，用 **選取** 拖曳視圖調整；有對齊關係的視圖（剖面、輔助、投影）只能沿著它的對齊軸移動。
""",
        clicks=("按 **儲存**（或 Ctrl+S）",),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="斜面座工程圖"),),
    ),
)

LESSON = Lesson(
    id="section-detail-aux",
    number=11,
    category="工程圖",
    title="剖面、細部與輔助視圖",
    summary="替有柱孔和斜面的零件補上剖面視圖、細部放大圖與輔助視圖，並加中心線、孔標註、表面粗糙度、基準、幾何公差和註解。",
    minutes=35,
    kind="drawing",
    goal="學會用剖面、細部、輔助視圖與裁剪表達零件的內部與小特徵，並標註中心線、孔標註、表面粗糙度、基準與幾何公差。",
    steps=STEPS,
    start=drawing_start(wedge_part, "斜面座", "斜面座工程圖", "從一張還沒有視圖的 A3 工程圖開始（模型：斜面座）"),
)
