"""Lesson 5 「草圖限制條件與尺寸」: relations (水平、垂直、重合、相等、相切), fully defined, over-defined and its fix, trim / extend,
construction lines, sketch fillet, 偏移圖元, 轉換圖元."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, step, ui

_TOP_FACE = {"filters": [{"type": "plane"}, {"side": "top"}]}
#: A roughly drawn quadrilateral (nothing is horizontal or vertical yet, nothing touches the origin).
_QUAD = [[10, 10], [70, 18], [66, 52], [14, 48]]

STEPS = (
    step(
        "welcome", "這一課要做什麼",
        """
草圖要能「聽話」：尺寸和 **限制條件**（也叫幾何關係，例如水平、垂直、相等）把圖元的位置和形狀鎖住，之後修改尺寸，草圖才會依你的意思變化。
這一課從一個歪歪的四邊形開始，用限制條件把它整理成正方形，再練習修剪、延伸、建構線、草圖圓角與偏移，最後長成一個有邊框的托盤。
草圖的顏色是你的儀表板：**藍色** 還有自由度，**黑色** 完全定義，**紅色** 代表限制條件互相衝突。
""",
        targets=("ui:status_bar", "ui:viewport"),
        shot="before",
    ),
    step(
        "sketch_top", "在上視基準面開始草圖",
        """
選 **上視基準面** 再按 **草圖**，我們在水平面上練習。
這一課的前半段只在這一張草圖裡操作，所以先不用管它之後要長成什麼形狀。
""",
        clicks=("在特徵管理員點 **上視基準面**", "按 **草圖** 分頁的 **草圖**"),
        targets=("tree:plane.top", "action:sketch"),
        check=check("sketch_open", plane="top"),
        demo=(ui("select", plane="top"), ui("sketch_begin", plane="top")),
    ),
    step(
        "quad", "畫一個歪歪的四邊形",
        """
用 **直線** 連續畫四條線，圍成一個四邊形：故意畫得歪一點，不要刻意畫水平或垂直，也不要靠近原點。
線一條接一條畫，端點靠近時會吸附成黃點，最後一條回到第一點把形狀封閉。全部都是藍色，因為還沒有任何限制條件。
""",
        clicks=("按 **直線**", "在畫面中央偏右上依序點四個角，最後點回第一個點", "按 Esc 結束直線工具"),
        tip="畫線時游標附近出現 **水平** 或 **垂直** 的小圖示，代表程式自動加了限制條件；這次要避開它。",
        targets=("action:sketch.line", "ui:viewport"),
        check=check("sketch_has", kind="line", count=">=4"),
        shot="after",
        demo=(ui("sketch_draw", entity="polyline", points=_QUAD, closed=True), ui("view", name="fit")),
    ),
    step(
        "horizontal", "底邊與頂邊設成水平",
        """
選取底邊，在屬性管理員的 **加入限制條件** 按 **水平**；再選頂邊，同樣按 **水平**。兩條線立刻轉成水平，整個四邊形跟著改變。
這就是限制條件：你不用輸入角度，只要說「這條線要水平」，求解器就會自己把它擺平。
""",
        clicks=("點底邊，按屬性管理員的 **水平**", "點頂邊，按 **水平**"),
        tip="選取圖元後，**加入限制條件** 會列出這個選取可以用的關係；按 Ctrl 可以多選。",
        targets=("action:sketch.add_constraint", "ui:property_manager", "ui:viewport"),
        check=check("sketch_constraint", type="horizontal", count=">=2"),
        shot="after",
        demo=(
            ui("sketch_relation", type="horizontal", entities=["line:0"]),
            ui("sketch_relation", type="horizontal", entities=["line:2"]),
        ),
    ),
    step(
        "vertical", "左右兩邊設成垂直",
        """
接著選左邊線按 **垂直**，再選右邊線按 **垂直**。現在四條線都是水平或垂直，四邊形變成長方形，每條線旁邊有小小的限制條件圖示。
畫面上的圖示可以用 **檢視** 選單的 **檢視草圖限制條件** 開關；要刪除某個限制條件，選它再按 Delete。
""",
        clicks=("點左邊線，按 **垂直**", "點右邊線，按 **垂直**"),
        targets=("ui:property_manager", "ui:viewport"),
        check=check("sketch_constraint", type="vertical", count=">=2"),
        shot="after",
        demo=(
            ui("sketch_relation", type="vertical", entities=["line:1"]),
            ui("sketch_relation", type="vertical", entities=["line:3"]),
        ),
    ),
    step(
        "coincident", "左下角與原點重合",
        """
**重合** 讓兩個點變成同一個點。選取長方形的左下角點和草圖原點，按 **重合**，整個長方形就移到原點，並且左下角被「釘」在原點上。
有了這一步，長方形的位置就固定了，只剩下大小沒有決定。
""",
        clicks=("點左下角的端點", "按住 Ctrl 再點草圖原點", "按屬性管理員的 **重合**"),
        tip="選不到原點時，放大畫面；原點在紅色與綠色座標軸的交會處。",
        targets=("ui:property_manager", "ui:viewport"),
        check=check("sketch_constraint", type="coincident"),
        shot="after",
        demo=(ui("sketch_relation", type="coincident", entities=["line:0.p1", "origin"]), ui("view", name="fit")),
    ),
    step(
        "equal", "底邊與左邊相等",
        """
**相等** 讓兩條線一樣長。選底邊和左邊，按 **相等**，長方形就變成正方形（四邊相等）。
現在整個圖形只剩下一個自由度：邊長。一個尺寸就能讓它完全定義。
""",
        clicks=("點底邊", "按住 Ctrl 點左邊", "按屬性管理員的 **相等**"),
        targets=("ui:property_manager", "ui:viewport"),
        check=check("sketch_constraint", type="equal"),
        shot="after",
        demo=(ui("sketch_relation", type="equal", entities=["line:0", "line:3"]),),
    ),
    step(
        "dimension", "標註邊長 50，完全定義",
        """
用 **智慧型尺寸** 點底邊，輸入 50。正方形的邊長一確定，所有線都變成黑色，狀態列顯示「完全定義」。
限制條件負責「形狀」，尺寸負責「大小」；兩者合起來，草圖才不會再亂動。
""",
        clicks=("按 **智慧型尺寸**", "點底邊，往下放置尺寸", "輸入 50 後按 Enter"),
        targets=("action:sketch.dimension", "ui:viewport"),
        check=check("sketch_fully_defined"),
        shot="after",
        demo=(ui("sketch_dimension", type="length", line=0, value=50),),
    ),
    step(
        "over_defined", "故意加一個互相衝突的限制條件",
        """
選底邊和左邊，按 **平行**：這兩條線互相垂直，不可能平行，所以草圖變紅，狀態列顯示「過度定義」。
紅色就是警告：限制條件衝突或多餘了。如果是加尺寸造成的，程式會問你要不要改成 **從動尺寸**（只顯示、不驅動），按 **是** 就能保留數字又不衝突。
""",
        clicks=("點底邊，按住 Ctrl 點左邊", "按屬性管理員的 **平行**"),
        tip="這一步是故意犯錯，下一步就把它修好。",
        targets=("ui:property_manager", "ui:viewport", "ui:status_bar"),
        check=check("sketch_over_defined"),
        shot="after",
        demo=(ui("sketch_relation", type="parallel", entities=["line:0", "line:3"]),),
    ),
    step(
        "fix_over", "刪除衝突的限制條件",
        """
修正方法：復原剛才那一步（Ctrl+Z），或在 **顯示/刪除限制條件** 清單裡選到那個 **平行** 再按 Delete。草圖回到黑色的完全定義狀態。
遇到紅色先不要慌，看最後加的那個條件就對了；除錯的順序是從新加的限制條件往回找。
""",
        clicks=("按 Ctrl+Z 復原", "或按 **顯示/刪除限制條件**，選取 **平行** 後按 Delete"),
        targets=("action:sketch.relations", "ui:viewport"),
        check=check("sketch_over_defined", over=False),
        shot="after",
        demo=(ui("sketch_relation", type="parallel", entities=[], remove=True),),
    ),
    step(
        "trim_extend", "畫一條橫線，修剪與延伸",
        """
用 **直線** 在正方形中間畫一條水平線，左端伸出正方形外、右端還沒碰到右邊。先用 **修剪圖元** 點伸出去的左端，它會被剪到和左邊線的交點；再用 **延伸** 點右端，它會長到碰到右邊線為止。
修剪移除多餘的線，延伸補足太短的線，兩個都是整理草圖的基本工具。
""",
        clicks=(
            "按 **直線**，在正方形中間畫一條水平線，左端伸出左邊線、右端沒碰到右邊線", "按 **修剪圖元**，點伸出左邊線的那一段",
            "按 **延伸**，點橫線的右端",
        ),
        tip="修剪和延伸的結果會自動加上 **點在圖元上** 限制條件，端點之後不會離開邊線。",
        targets=("action:sketch.trim", "action:sketch.extend", "ui:viewport"),
        check=check("sketch_constraint", type="point_on", count=">=2"),
        shot="after",
        demo=(
            ui("sketch_draw", entity="line", p1=[-10, 25], p2=[40, 25]),
            ui("sketch_edit", action="trim", entity="line:4", at=[-5, 25]),
            ui("sketch_edit", action="extend", entity="line:4", at=[38, 25]),
        ),
    ),
    step(
        "construction", "把橫線變成建構線",
        """
**建構線** 是只用來輔助的線：它在草圖裡以虛線顯示，可以被標註尺寸、被別的圖元對齊，但不會變成實體的輪廓。
選取剛畫的橫線，按 **建構線**，它變成虛線。中心線（上一課旋轉用的軸）就是一種建構線；之後做伸長，輪廓裡就不會多出一條分隔線。
""",
        clicks=("點橫線", "按 **草圖** 分頁的 **建構線**"),
        targets=("action:sketch.construction", "ui:viewport"),
        check=check("sketch_construction"),
        shot="after",
        demo=(ui("sketch_edit", action="construction", entities=["line:4"]),),
    ),
    step(
        "sketch_fillet", "草圖圓角：右上角倒成圓弧",
        """
**草圖圓角** 把兩條線相交的角換成圓弧。按它，選 **半徑** 8，再點右上角，那個角就變成圓弧。
圓弧會自動和兩條邊 **相切**（相切＝在接點平順地銜接，沒有轉折），並且自己加上半徑 8 的尺寸，這就是相切限制條件最常見的來源。
""",
        clicks=("按 **草圖圓角**", "在屬性管理員 **半徑** 輸入 8", "點正方形右上角"),
        tip="相切也可以手動加：選一條線和一個圓弧（或圓），按 **相切**。",
        targets=("action:sketch.fillet_sketch", "ui:viewport"),
        check=check("sketch_has", kind="arc"),
        shot="after",
        demo=(ui("sketch_edit", action="fillet", corner=[50, 50], radius=8),),
    ),
    step(
        "offset", "偏移圖元：往內 5 mm 再畫一圈",
        """
**偏移圖元** 把一串相連的線和弧複製到平行的另一側。按它，**偏移距離** 輸入 5，勾選 **選擇鏈**，點正方形的一條邊，再把游標移到正方形裡面點一下。
整圈邊線（連圓弧）都往內縮 5，變成內外兩圈。把它伸長，就是一個有 5 mm 邊框的托盤。
""",
        clicks=("按 **偏移圖元**", "**偏移距離** 輸入 5，勾選 **選擇鏈**", "點正方形的一條邊", "游標移進正方形裡面，點一下"),
        tip="游標在哪一側，就往哪一側偏移；移到外面會往外長。",
        targets=("action:sketch.offset", "ui:viewport"),
        check=check("sketch_has", kind="line", count=">=8"),
        shot="after",
        demo=(ui("sketch_edit", action="offset", entities=["line:0"], distance=5, side=[25, 25]),),
    ),
    step(
        "extrude", "結束草圖並伸長 10 mm",
        """
按 **✓** 結束草圖，再按 **伸長填料/基材**，**深度** 輸入 10，按 **確定**。內外兩圈輪廓長出一圈 5 mm 厚的邊框，建構線不會進到實體裡。
如果草圖是完全定義的，之後改邊長或圓角半徑，整個托盤會乖乖跟著變。
""",
        clicks=("按圖形區右上角的 **✓**", "按 **特徵** 分頁的 **伸長填料/基材**", "在 **深度** 輸入 10", "按 **確定**"),
        targets=("ui:confirmation_corner", "action:extrude_boss", "field:extrude.depth"),
        check=check("feature_exists", type="extrude"),
        shot="after",
        demo=(
            ui("sketch_exit"),
            ui("form_open", action="extrude_boss"),
            ui("form_set", values={"depth": 10}),
            ui("form_apply"),
            ui("view", name="iso"),
        ),
    ),
    step(
        "face_sketch", "在邊框頂面開始新草圖",
        """
再疊高一圈邊框，不用重畫輪廓。點邊框的 **頂面**，按 **草圖**，草圖會畫在這個面上。
""",
        clicks=("在圖形區點邊框的頂面", "按 **草圖** 分頁的 **草圖**"),
        targets=("ui:viewport", "action:sketch"),
        check=check("sketch_open", plane="face"),
        demo=(ui("select", face=_TOP_FACE), ui("sketch_begin", face=_TOP_FACE)),
    ),
    step(
        "convert", "轉換圖元：把面的邊線帶進草圖",
        """
**轉換圖元** 把模型的邊投影到目前的草圖，變成可以用的線與弧（它們會連動模型，紫色虛線代表連動）。按它，再按提示列的 **加入草圖所在面的邊線** 和 **轉換**，邊框頂面內外兩圈的輪廓就進到草圖裡了。
這樣不用重畫，輪廓和模型保證完全吻合；之後模型的尺寸改了，轉換出的線也會跟著改。
""",
        clicks=("按 **轉換圖元**", "按屬性管理員的 **加入草圖所在面的邊線**", "按 **轉換**"),
        targets=("action:sketch.convert_entities", "ui:viewport"),
        check=check("sketch_has", kind="line", count=">=6"),
        shot="after",
        demo=(ui("sketch_edit", action="convert_face"), ui("view", name="fit")),
    ),
    step(
        "extrude_lip", "再伸長 4 mm 疊高邊框",
        """
按 **✓** 結束草圖，**伸長填料/基材** 深度設成 4，按 **確定**。邊框的輪廓一模一樣地往上再長 4 mm，成為托盤的「唇緣」。
特徵管理員現在有兩個伸長：先長出 10 mm 的邊框，再疊 4 mm。
""",
        clicks=("按圖形區右上角的 **✓**", "按 **伸長填料/基材**，**深度** 輸入 4", "按 **確定**"),
        targets=("ui:confirmation_corner", "action:extrude_boss", "field:extrude.depth"),
        check=check("feature_exists", type="extrude", count=2),
        shot="after",
        demo=(
            ui("sketch_exit"),
            ui("form_open", action="extrude_boss"),
            ui("form_set", values={"depth": 4}),
            ui("form_apply"),
            ui("view", name="iso"),
        ),
    ),
    step(
        "save", "儲存檔案",
        """
最後存檔，檔名輸入「托盤」。你練習了水平、垂直、重合、相等、相切等限制條件，以及完全定義、修剪、延伸、建構線、草圖圓角、偏移與轉換圖元。
養成習慣：先用限制條件整理形狀，再用尺寸決定大小，把草圖定義到全黑。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="托盤"),),
    ),
)

LESSON = Lesson(
    id="sketch-relations",
    number=5,
    category="零件",
    title="草圖限制條件與尺寸",
    summary="把歪歪的四邊形用水平、垂直、重合、相等整理成完全定義的正方形，再練習修剪、延伸、建構線、圓角與偏移，做出托盤。",
    minutes=30,
    kind="part",
    goal="學會用限制條件與尺寸完全定義草圖、判讀藍黑紅三種狀態並排除過度定義，並使用修剪、延伸、建構線、草圖圓角、偏移與轉換圖元。",
    steps=STEPS,
)
