"""Lesson 2 「旋轉與掃出」: a stepped shaft by 旋轉填料/基材 (profile + centerline), a bent handle by 掃出填料/基材."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, step, ui

#: Outline of the shaft in the front plane (sketch x = world X, sketch y = world Z): hub, neck, shaft; its bottom edge lies on the axis.
_SHAFT = [[0, 0], [0, 10], [30, 10], [30, 7], [80, 7], [80, 0]]
#: The handle's path leaves the hub's end face at the origin, runs 40 mm to -X and bends 90 degrees (R30) upwards.
_ARC_MID = [-40 - 30 * 0.7071067811865476, 30 - 30 * 0.7071067811865476]

STEPS = (
    step(
        "welcome", "這一課要做什麼",
        """
這一課做一支「握把」：先用 **旋轉填料/基材** 做出一根階梯軸，再用 **掃出填料/基材** 接上一段彎曲的把手。
旋轉適合圓形零件，只要畫出半個剖面；掃出適合管子、彈簧、把手，要一個輪廓和一條路徑。
兩個特徵都需要先畫草圖，所以你會多畫幾張草圖，每一張在特徵管理員裡都是一個獨立的項目。
""",
        targets=("ui:feature_tree", "ui:command_manager"),
        shot="before",
    ),
    step(
        "sketch_front", "在前視基準面開始草圖",
        """
旋轉軸會畫在草圖裡，所以我們選 **前視基準面**：它是正對你的垂直平面，水平方向是 X、垂直方向是 Z。
軸線會沿著水平方向，旋轉後軸就躺在 X 軸上，和之後的把手方向剛好配合。
""",
        clicks=("在特徵管理員點 **前視基準面**", "按 **草圖** 分頁的 **草圖**"),
        tip="先按 **草圖** 再點平面也可以。",
        targets=("tree:plane.front", "action:sketch"),
        check=check("sketch_open", plane="front"),
        demo=(ui("select", plane="front"), ui("sketch_begin", plane="front")),
    ),
    step(
        "centerline", "畫一條中心線當旋轉軸",
        """
**中心線** 是一條「建構線」：它不會變成實體的邊，只用來告訴旋轉特徵繞哪一條線轉。
從原點往右畫一條水平線，長度大約 90 就夠，畫完會是虛線（點劃線）。草圖裡只有這一條中心線時，旋轉特徵會自動用它當軸。
""",
        clicks=("按 **直線** 右邊的 **▾**，選 **中心線**", "點草圖原點當起點", "往右移動，點第二下結束"),
        tip="畫完按 Esc 結束工具，不要再點到別處。",
        targets=("action:sketch.centerline", "ui:viewport"),
        check=check("sketch_construction"),
        shot="after",
        demo=(ui("sketch_draw", entity="centerline", p1=[0, 0], p2=[90, 0]),),
    ),
    step(
        "profile", "畫出軸的半邊輪廓",
        """
旋轉只需要軸的一半剖面。用 **直線** 從原點開始，依序畫出：往上、往右、往下一小段、再往右、往下回到軸上，最後沿著軸線回到原點，圍成封閉的階梯形。
線端點靠近時會自動吸附成黃點，連成一串；接近水平垂直的線會自動變成水平或垂直。大小先隨便，下一步用尺寸決定。
""",
        clicks=("按 **直線**", "點原點，往上點第二點", "依序點出階梯的每一個轉角", "最後回到原點，圍成封閉輪廓"),
        tip="輪廓必須封閉，而且不能跨過中心線；底邊貼在軸上是可以的。",
        targets=("action:sketch.line", "ui:viewport"),
        check=check("sketch_has", kind="line", count=">=6"),
        shot="after",
        demo=(ui("sketch_draw", entity="polyline", points=_SHAFT, closed=True), ui("view", name="fit")),
    ),
    step(
        "dimensions", "用尺寸讓草圖完全定義",
        """
用 **智慧型尺寸** 依序標註：左邊高 10（軸頭半徑）、頂邊長 30、右邊高 7（軸半徑）、底邊長 80（軸全長），最後連中心線的長度也標 90。
每標一個，輪廓就依數字改變大小。全部標完，線都變成黑色，狀態列顯示「完全定義」，旋轉的結果才不會莫名其妙變形。
""",
        clicks=(
            "按 **智慧型尺寸**", "點左邊的垂直線，放置尺寸，輸入 10", "點頂邊，輸入 30", "點右邊較短的垂直線，輸入 7",
            "點底邊，輸入 80", "點中心線，輸入 90",
        ),
        targets=("action:sketch.dimension", "ui:viewport"),
        check=check("sketch_fully_defined"),
        shot="after",
        demo=(
            ui("sketch_dimension", type="length", line=0, value=10),
            ui("sketch_dimension", type="length", line=1, value=30),
            ui("sketch_dimension", type="length", line=4, value=7),
            ui("sketch_dimension", type="length", line=5, value=80),
            ui("sketch_dimension", type="length", line="cline:0", value=90),
            ui("view", name="fit"),
        ),
    ),
    step(
        "exit_profile", "結束草圖",
        """
按右上角的 **✓** 確認。草圖存進特徵管理員，而且剛結束的草圖會自動被選取，這正是下一步旋轉要用的輪廓。
""",
        clicks=("按圖形區右上角的 **✓**（確認）",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch"),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "revolve_open", "打開旋轉填料/基材",
        """
**旋轉填料/基材** 把草圖的輪廓繞軸轉成實體。草圖已經選好，按指令後左邊會出現 **旋轉** 的屬性管理員，圖形區用黃色預覽旋轉的結果。
如果草圖裡不只一條中心線，要在 **旋轉軸** 欄自己點選要用的那一條；這裡只有一條，已經自動選好了。
""",
        clicks=("按 **特徵** 分頁的 **旋轉填料/基材**",),
        targets=("tab:特徵", "action:revolve_boss"),
        check=check("form_open", type="revolve"),
        shot="after",
        demo=(ui("view", name="iso"), ui("form_open", action="revolve_boss")),
    ),
    step(
        "revolve_apply", "旋轉 360° 並確定",
        """
**旋轉角度** 預設是 360°，也就是轉滿一圈變成完整的圓軸；改成 90° 就只會轉出四分之一。保持 360，按 **確定**。
特徵管理員多了一個 **旋轉1**，你有了一根階梯軸，軸心在 X 軸上，從 X＝0 延伸到 X＝80。
""",
        clicks=("確認 **旋轉角度** 是 360", "按 **確定**"),
        tip="預覽方向不對時可以勾 **反向**。",
        targets=("field:revolve.angle", "ui:form_ok"),
        check=check("feature_exists", type="revolve"),
        shot="after",
        demo=(ui("form_set", values={"angle": 360}), ui("form_apply")),
    ),
    step(
        "path_sketch", "在前視基準面畫路徑草圖",
        """
掃出需要兩張草圖：一張是路徑，一張是輪廓。先畫路徑，同樣畫在 **前視基準面**，這樣路徑會和剛才的軸在同一個平面上，並且從軸的左端面出發。
""",
        clicks=("在特徵管理員點 **前視基準面**", "按 **草圖** 分頁的 **草圖**"),
        targets=("tree:plane.front", "action:sketch"),
        check=check("sketch_open", plane="front"),
        demo=(ui("select", plane="front"), ui("sketch_begin", plane="front")),
    ),
    step(
        "path_draw", "畫一條直線接一段圓弧",
        """
先用 **直線** 從原點往左畫約 40，再用 **三點圓弧** 從直線的終點開始，往上轉 90 度：點圓弧的起點（接在直線終點）、終點，最後拖出圓弧中間的位置。
路徑必須是一條連續、不分岔的線；起點要落在輪廓所在的平面上，這裡就是原點。路徑不用完全定義，大小大約對就好。
""",
        clicks=("按 **直線**，從原點往左畫約 40", "按 **三點圓弧**，點直線的終點當起點", "點圓弧的終點（往左上方）", "點圓弧中間經過的位置"),
        tip="圓弧起點要吸附在直線的終點，兩者之間才是連續的。",
        targets=("action:sketch.line", "action:sketch.arc_3pt", "ui:viewport"),
        check=check("sketch_has", kind="arc"),
        shot="after",
        demo=(
            ui("sketch_draw", entity="line", p1=[0, 0], p2=[-40, 0]),
            ui("sketch_draw", entity="arc_3pt", start=[-40, 0], mid=_ARC_MID, end=[-70, 30]),
            ui("view", name="fit"),
        ),
    ),
    step(
        "exit_path", "結束路徑草圖",
        """
按 **✓** 確認。路徑草圖存進特徵管理員，現在一共有兩張草圖和一個旋轉。
""",
        clicks=("按圖形區右上角的 **✓**",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch", count=2),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "profile_sketch", "在右視基準面畫輪廓草圖",
        """
輪廓要畫在「垂直於路徑起點」的平面上。路徑從原點沿 X 軸方向出發，所以垂直於它的平面是 **右視基準面**（YZ 平面）。
輪廓平面和路徑不在同一個平面上，這是掃出最常見的設定。
""",
        clicks=("在特徵管理員點 **右視基準面**", "按 **草圖** 分頁的 **草圖**"),
        targets=("tree:plane.right", "action:sketch"),
        check=check("sketch_open", plane="right"),
        demo=(ui("select", plane="right"), ui("sketch_begin", plane="right")),
    ),
    step(
        "profile_circle", "畫直徑 10 的圓",
        """
用 **圓** 在原點畫一個圓，再用 **智慧型尺寸** 標註直徑 10。把手就是這個圓沿著路徑走出來的圓管。
圓心必須放在原點，因為路徑的起點就在那裡；輪廓一定要碰到路徑的端點，掃出才成立。
""",
        clicks=("按 **圓**，點原點當圓心，往外拖後再點一下", "按 **智慧型尺寸**，點圓周，輸入 10"),
        targets=("action:sketch.circle", "action:sketch.dimension", "ui:viewport"),
        check=check("sketch_dimension", type="diameter", value=10),
        shot="after",
        demo=(
            ui("sketch_add", entity="circle", center=[0, 0], radius=7),
            ui("sketch_dimension", type="diameter", circle=0, value=10),
        ),
    ),
    step(
        "exit_profile2", "結束輪廓草圖",
        """
按 **✓** 確認。現在特徵管理員裡有三張草圖：軸的輪廓、把手的路徑、把手的輪廓。
""",
        clicks=("按圖形區右上角的 **✓**",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch", count=3),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "sweep_open", "打開掃出填料/基材",
        """
**掃出填料/基材** 和 **疊層拉伸填料/基材** 疊在同一個按鈕位置，按鈕上顯示最近用的那一個；如果看到的是疊層拉伸，按右邊的 **▾** 選掃出。
剛結束的輪廓草圖已經選好，所以 **輪廓草圖** 欄會自動填入。
""",
        clicks=("按 **特徵** 分頁的 **掃出填料/基材**（在 **疊層拉伸** 旁邊的下拉裡）",),
        targets=("tab:特徵", "action:sweep_boss"),
        check=check("form_open", type="sweep"),
        demo=(ui("form_open", action="sweep_boss"),),
    ),
    step(
        "sweep_pick", "指定輪廓與路徑",
        """
**輪廓草圖** 是那個圓，**路徑草圖** 是直線加圓弧。先確認輪廓欄是第三張草圖（圓），再點一下 **路徑草圖** 欄的選取框，然後在特徵管理員點第二張草圖。
預覽會顯示一根沿著路徑彎曲的圓管，從軸的左端面長出去。
""",
        clicks=("確認 **輪廓草圖** 已經是圓的草圖", "點 **路徑草圖** 欄", "在特徵管理員點路徑那張草圖（第二張）"),
        tip="選錯時可以在欄位裡點一下選取的項目再按 Delete，或重新選。",
        targets=("field:sweep.profile", "field:sweep.path"),
        check=check("form_field_set", key="path"),
        shot="before",
        demo=(ui("view", name="iso"), ui("form_set", values={"profile": "${sketch_3}", "path": "${sketch_2}"}), ui("view", name="fit")),
    ),
    step(
        "sweep_apply", "按確定完成掃出",
        """
預覽沒問題就按 **確定**。把手和軸合成一個實體，因為它們在軸的端面接觸，**合併結果** 預設是勾選的。
旋轉出圓形的軸、掃出彎曲的把手，這兩種特徵你都會用了。
""",
        clicks=("按 **確定**",),
        targets=("ui:form_ok",),
        check=check("feature_exists", type="sweep"),
        shot="after",
        demo=(ui("form_apply"), ui("view", name="iso")),
    ),
    step(
        "save", "儲存檔案",
        """
最後把零件存起來，檔名輸入「握把」。之後你可以用它練習圓角、倒角，或放進組合件。
你已經學會用旋轉做出圓形的軸，用掃出做出彎曲的管狀把手。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="握把"),),
    ),
)

LESSON = Lesson(
    id="revolve-sweep",
    number=2,
    category="零件",
    title="旋轉與掃出",
    summary="用旋轉做出階梯軸，再用掃出接上一段彎曲的把手：學會中心線、輪廓與路徑草圖。",
    minutes=25,
    kind="part",
    goal="學會用中心線與輪廓做旋轉填料，並用輪廓草圖加路徑草圖做掃出填料。",
    steps=STEPS,
)
