"""Lesson 3 「疊層拉伸、薄殼與肋」: a hollow hopper (loft between two planes, shell removing a face) stiffened by a rib."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, step, ui

_TOP_FACE = {"kind": "face", "selector": {"filters": [{"type": "plane"}, {"side": "top"}]}}

STEPS = (
    step(
        "welcome", "這一課要做什麼",
        """
這一課做一個「漏斗」：下面是 60 × 40 的長方形，往上逐漸變成上面 30 × 20 的小長方形，中間挖空，再加一道肋補強。
**疊層拉伸** 把不同平面上的兩個輪廓連成一個實體；**薄殼** 把實體挖空成固定壁厚；**肋** 用一條線長出一道加強壁。
兩個輪廓不在同一個平面，所以要先用 **參考幾何** 做一個新的基準面。
""",
        targets=("ui:feature_tree", "ui:command_manager"),
        shot="before",
    ),
    step(
        "sketch_top", "在上視基準面開始草圖",
        """
第一個輪廓是底部的大長方形，畫在 **上視基準面**，也就是漏斗的地板。
選好平面再按 **草圖**，圖形區會轉成正對平面的視角。
""",
        clicks=("在特徵管理員點 **上視基準面**", "按 **草圖** 分頁的 **草圖**"),
        tip="先按 **草圖** 再點平面也可以。",
        targets=("tree:plane.top", "action:sketch"),
        check=check("sketch_open", plane="top"),
        demo=(ui("select", plane="top"), ui("sketch_begin", plane="top")),
    ),
    step(
        "base_rect", "畫 60 × 40 的中心矩形",
        """
用 **中心矩形** 以原點為中心畫一個矩形，再用 **智慧型尺寸** 標註寬 60、高 40。
兩個尺寸標好矩形變成黑色（完全定義）。輪廓放在原點中心，漏斗的上下兩個輪廓才會對齊。
""",
        clicks=(
            "按 **矩形** 右邊的 **▾**，選 **中心矩形**", "點原點當中心，再點一個角", "按 **智慧型尺寸**，點底邊，輸入 60",
            "點右邊線，輸入 40",
        ),
        targets=("action:sketch.center_rectangle", "action:sketch.dimension", "ui:viewport"),
        check=check("sketch_fully_defined"),
        shot="after",
        demo=(
            ui("sketch_add", entity="center_rectangle", width=50, height=30),
            ui("sketch_dimension", type="length", line=0, value=60),
            ui("sketch_dimension", type="length", line=1, value=40),
            ui("view", name="fit"),
        ),
    ),
    step(
        "exit_base", "結束第一張草圖",
        """
按右上角的 **✓** 確認。第一個輪廓完成了，它會留在特徵管理員裡等著被疊層拉伸使用。
""",
        clicks=("按圖形區右上角的 **✓**（確認）",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch"),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "ref_plane", "做一個高 40 mm 的基準面",
        """
第二個輪廓要在漏斗的頂部，所以需要一個比上視基準面高 40 的平面。先選 **上視基準面**，按 **參考幾何** 的 **基準面**，把 **偏移距離** 設為 40 再按 **確定**。
基準面不是實體，只是一個你可以在上面畫草圖的參考平面；特徵管理員會多一個 **基準面1**。
""",
        clicks=(
            "在特徵管理員點 **上視基準面**", "按 **特徵** 分頁 **參考幾何** 的 **基準面**", "在 **偏移距離** 欄輸入 40",
            "按 **確定**",
        ),
        tip="如果 **基準** 欄是空的，先點一下它，再點 **上視基準面**。",
        targets=("tree:plane.top", "action:ref_plane", "field:ref_plane.offset"),
        check=check("feature_exists", type="ref_plane"),
        shot="after",
        demo=(
            ui("select", plane="top"),
            ui("form_open", action="ref_plane"),
            ui("form_set", values={"base": {"kind": "datum", "name": "top"}, "offset": 40}),
            ui("form_apply"),
            ui("view", name="iso"),
        ),
    ),
    step(
        "sketch_on_plane", "在新基準面上開始草圖",
        """
在特徵管理員點剛做好的 **基準面1**（或直接點圖形區的基準面），再按 **草圖**。
草圖畫在基準面上，座標原點就在上視基準面原點的正上方，和第一張草圖的中心對齊。
""",
        clicks=("在特徵管理員點 **基準面1**", "按 **草圖** 分頁的 **草圖**"),
        targets=("tree:feature.ref_plane", "action:sketch"),
        check=check("sketch_open", plane="face"),
        demo=(ui("select", feature="${ref_plane_1}"), ui("sketch_begin_on", feature="${ref_plane_1}")),
    ),
    step(
        "top_rect", "畫 30 × 20 的中心矩形",
        """
和剛才一樣畫 **中心矩形** 並標註寬 30、高 20。上面的輪廓比下面小，疊層拉伸就會做出逐漸收縮的漏斗形。
兩個輪廓的邊數要一樣（都是四條邊），形狀才會平順地連起來。
""",
        clicks=("按 **中心矩形**，點原點當中心，再點一個角", "按 **智慧型尺寸**，點底邊，輸入 30", "點右邊線，輸入 20"),
        targets=("action:sketch.center_rectangle", "action:sketch.dimension", "ui:viewport"),
        check=check("sketch_fully_defined"),
        shot="after",
        demo=(
            ui("sketch_add", entity="center_rectangle", width=24, height=16),
            ui("sketch_dimension", type="length", line=0, value=30),
            ui("sketch_dimension", type="length", line=1, value=20),
        ),
    ),
    step(
        "exit_top", "結束第二張草圖",
        """
按 **✓** 確認。現在有兩張草圖、一個基準面，可以做疊層拉伸了。
""",
        clicks=("按圖形區右上角的 **✓**",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch", count=2),
        demo=(ui("sketch_exit"), ui("view", name="iso")),
    ),
    step(
        "loft_open", "打開疊層拉伸並選兩個輪廓",
        """
按 **疊層拉伸填料/基材**，再依序選輪廓草圖：先選下面的大長方形，再選上面的小長方形。選取順序就是連接的順序，兩個輪廓的對應角要在同一側，才不會扭曲。
你可以在特徵管理員點兩張草圖，也可以直接在圖形區點輪廓線。
""",
        clicks=(
            "按 **特徵** 分頁的 **疊層拉伸填料/基材**（和 **掃出** 在同一個下拉裡）", "點 **輪廓草圖（依序）** 欄",
            "依序點 **草圖1**、**草圖2**",
        ),
        tip="預覽會顯示黃色的實體；如果看到扭曲，按住 Delete 移除後重選順序。",
        targets=("action:loft_boss", "field:loft.profiles"),
        check=check("form_field", key="profiles", count=2),
        shot="after",
        demo=(
            ui("form_open", action="loft_boss"),
            ui("form_set", values={"profiles": ["${sketch_1}", "${sketch_2}"]}),
        ),
    ),
    step(
        "loft_apply", "確定疊層拉伸",
        """
預覽是一個從 60 × 40 平順收縮到 30 × 20 的實心塊。按 **確定**，特徵管理員多了 **疊層拉伸1**。
其他選項這一課用預設值就好：**直紋** 勾選會用直線連接，不勾選則是平滑曲面；引導曲線可以控制輪廓之間的走向。
""",
        clicks=("按 **確定**",),
        targets=("ui:form_ok",),
        check=check("feature_exists", type="loft"),
        shot="after",
        demo=(ui("form_apply"), ui("view", name="iso")),
    ),
    step(
        "shell", "薄殼：移除頂面挖空成漏斗",
        """
**薄殼** 把實體挖空，被你選取的面會被移除成為開口。按 **薄殼**，點選漏斗的頂面（小長方形那一面），把 **厚度** 設成 2 再按 **確定**。
結果是一個壁厚 2 mm、頂部開口、底部封閉的漏斗。如果厚度太大，薄殼會失敗並提示你；壁厚不能超過最薄處的一半。
""",
        clicks=("按 **特徵** 分頁的 **薄殼**（在 **拔模** 旁邊）", "點圖形區漏斗的頂面", "在 **厚度** 欄輸入 2", "按 **確定**"),
        tip="按 **薄殼** 前先選好頂面也可以。選不到頂面時，用滾輪放大再點。",
        targets=("action:shell", "field:shell.faces", "field:shell.thickness"),
        check=check("feature_exists", type="shell"),
        shot="after",
        demo=(
            ui("form_open", action="shell"),
            ui("form_set", values={"faces": [_TOP_FACE], "thickness": 2}),
            ui("form_apply"),
            ui("view", name="iso"),
        ),
    ),
    step(
        "rib_sketch", "在前視基準面開始草圖",
        """
**肋** 用一條開放的線長出一道薄壁，一直長到碰到實體為止。我們在 **前視基準面** 畫線，它剛好把漏斗從正中央剖開。
""",
        clicks=("在特徵管理員點 **前視基準面**", "按 **草圖** 分頁的 **草圖**"),
        targets=("tree:plane.front", "action:sketch"),
        check=check("sketch_open", plane="front"),
        demo=(ui("select", plane="front"), ui("sketch_begin", plane="front")),
    ),
    step(
        "rib_line", "畫一條水平線",
        """
用 **直線** 在高度約 20 的地方，由右往左畫一條水平線，長度約 36，兩端都落在漏斗的壁內也沒關係。肋會從這條線往下長，直到碰到漏斗的底和壁。
線不需要完全定義；肋會自動把線的兩端延伸到壁上。
""",
        clicks=("按 **直線**", "點漏斗右壁內側、高度約 20 的位置", "往左水平移動，點第二點"),
        tip="畫線的方向決定肋往哪一側長：由右往左畫會往下長；長錯邊時在下一步勾選 **反向**。",
        targets=("action:sketch.line", "ui:viewport"),
        check=check("sketch_has", kind="line"),
        shot="after",
        demo=(ui("sketch_draw", entity="line", p1=[18, 20], p2=[-18, 20]), ui("view", name="fit")),
    ),
    step(
        "rib_exit", "結束草圖並建立肋",
        """
按 **✓** 結束草圖，草圖已被選取。按 **特徵** 分頁的 **肋**，把 **厚度 (mm)** 設成 3，預覽會顯示一道橫向的加強壁，確認後按 **確定**。
肋的厚度加在草圖平面的兩側（預設 **兩側**），所以前視基準面剛好在肋的正中間。
""",
        clicks=("按圖形區右上角的 **✓**", "按 **特徵** 分頁的 **肋**（在 **圓頂** 旁的下拉裡）", "在 **厚度 (mm)** 欄輸入 3", "按 **確定**"),
        tip="**肋的草圖** 欄是空的時，在特徵管理員點剛畫好的草圖；預覽沒出現或報錯時勾 **反向** 再試。",
        targets=("ui:confirmation_corner", "action:rib", "field:rib.thickness"),
        check=check("feature_exists", type="rib"),
        shot="after",
        demo=(
            ui("sketch_exit"),
            ui("form_open", action="rib"),
            ui("form_set", values={"sketch": "${sketch_3}", "thickness": 3}),
            ui("form_apply"),
            ui("view", name="iso"),
        ),
    ),
    step(
        "save", "儲存檔案",
        """
最後存檔，檔名輸入「漏斗」。特徵管理員從上到下記錄了：兩張輪廓草圖、基準面、疊層拉伸、薄殼、肋草圖與肋。
你學到的三個特徵都是「先準備草圖或平面，再用特徵把它變成形狀」的同一種流程。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="漏斗"),),
    ),
)

LESSON = Lesson(
    id="loft-shell-rib",
    number=3,
    category="零件",
    title="疊層拉伸、薄殼與肋",
    summary="用基準面與兩個輪廓疊層拉伸出漏斗，薄殼挖空，再加一道肋補強。",
    minutes=25,
    kind="part",
    goal="學會建立參考基準面、用兩個輪廓做疊層拉伸、用薄殼移除一個面挖空實體，並用肋補強。",
    steps=STEPS,
)
