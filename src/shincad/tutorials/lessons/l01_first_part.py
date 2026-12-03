"""Lesson 1 「第一個零件」: sketch, dimension, extrude, cut, fillet, material, mass properties, save."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, command, step, ui

_TOP_FACE = {"filters": [{"type": "plane"}, {"side": "top"}]}


def _vertical_edge_refs() -> list[dict]:
    """The four vertical edges at the corners of the 80 x 50 x 20 block (the hole's seam edge is not one of them)."""
    return [
        {"kind": "edge", "selector": {"filters": [{"direction": {"dir": [0, 0, 1]}}], "pick": {"nearest": [sx * 40.0, sy * 25.0, 10.0]}}}
        for sx in (-1, 1) for sy in (-1, 1)
    ]


STEPS = (
    step(
        "welcome", "認識畫面",
        """
這一課要做一個 80 × 50 × 20 mm 的方塊，中間挖一個圓孔，四個角倒圓角，最後指定材質並算出重量。
畫面上方是 **CommandManager**（指令分頁），左邊是 **特徵管理員**（記錄你做過的每一步），中間是圖形區，右邊就是這個教學窗格。

每一步會告訴你要做什麼，並用橘色閃爍框指出要按哪裡；你做完它會自動打勾並前進。
卡住時按 **示範這一步**，程式會替你做一次，你再看結果。
""",
        targets=("ui:command_manager", "ui:feature_tree"),
        tip="做錯了隨時按 Ctrl+Z 復原，不會弄壞任何東西。",
        shot="before",
    ),
    step(
        "sketch_top", "在上視基準面開始草圖",
        """
所有實體都從一張 2D **草圖** 開始。草圖要畫在一個平面上，我們選 **上視基準面**，就是水平的地板。
選好平面再按 **草圖**，圖形區會轉成正對平面的視角，左邊出現草圖的屬性管理員。
""",
        clicks=("在特徵管理員點 **上視基準面**", "按 **草圖** 分頁的 **草圖** 按鈕"),
        tip="先按 **草圖** 再點平面也可以。",
        targets=("tree:plane.top", "action:sketch"),
        check=check("sketch_open", plane="top"),
        demo=(ui("select", plane="top"), ui("sketch_begin", plane="top")),
    ),
    step(
        "center_rectangle", "畫一個以原點為中心的矩形",
        """
**中心矩形** 先點中心、再點一個角。把中心放在草圖原點（兩條紅色座標軸的交會處），矩形就會對稱於原點，之後很好定位。
靠近原點時游標會自動吸附，畫面上會出現黃色圓點標記。大小先隨便畫，下一步再用尺寸決定。
""",
        clicks=("按 **矩形** 右邊的 **▾**，選 **中心矩形**", "點一下草圖原點作為中心", "在右上方任一處點第二下當作角點"),
        targets=("action:sketch.center_rectangle", "ui:viewport"),
        check=check("sketch_has", kind="rectangle"),
        demo=(ui("sketch_add", entity="center_rectangle", width=60, height=36),),
    ),
    step(
        "dim_width", "標註寬度 80 mm",
        """
**智慧型尺寸** 用來決定圖元的大小：點選一條線，再點旁邊放置尺寸，輸入數字按 Enter。
先標註底邊的長度 80。尺寸一加上去，矩形就會被拉成剛好 80 mm 寬。
""",
        clicks=("按 **智慧型尺寸**", "點矩形的下方邊線", "往下移動後點一下放置尺寸", "輸入 80 後按 Enter"),
        targets=("action:sketch.dimension", "ui:viewport"),
        check=check("sketch_dimension", type="length", value=80),
        demo=(ui("sketch_dimension", type="length", line=0, value=80),),
    ),
    step(
        "dim_height", "標註高度 50 mm",
        """
接著點矩形的右邊線，標註高度 50。兩個尺寸都標好後，矩形的位置和大小就完全確定了。
因為矩形已經對稱於原點，不需要再標註它離原點多遠。
""",
        clicks=("點矩形的右邊線", "往右移動後點一下放置尺寸", "輸入 50 後按 Enter"),
        targets=("action:sketch.dimension", "ui:viewport"),
        check=check("sketch_fully_defined"),
        demo=(ui("sketch_dimension", type="length", line=1, value=50),),
    ),
    step(
        "colors", "黑色與藍色代表什麼",
        """
草圖的線會用顏色告訴你它還能不能亂動。**藍色** 的線還沒完全決定，用滑鼠拖拖看，它還會跑；**黑色** 的線已經完全定義，位置和大小都被尺寸與限制條件鎖住了。
現在矩形應該全是黑色，狀態列也會顯示「完全定義」。習慣把草圖定義到全黑，之後修改模型才不會莫名其妙變形。
""",
        targets=("ui:status_bar",),
        tip="紅色表示尺寸或限制條件互相衝突，按 Ctrl+Z 復原剛才那一步。",
        shot="before",
    ),
    step(
        "exit_sketch", "結束草圖",
        """
草圖畫好了，按圖形區右上角的綠色 **✓** 確認，草圖就會存進特徵管理員，成為第一個特徵。
接下來用它長出實體。
""",
        clicks=("按圖形區右上角的 **✓**（確認）",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch"),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "extrude_open", "打開伸長填料",
        """
**伸長填料／基材** 把草圖的封閉輪廓朝垂直方向拉出厚度，變成實體。
剛結束的草圖已經被選取，直接按指令按鈕，左邊會變成 **伸長填料** 的屬性管理員，3D 視圖會預覽出黃色的實體。
""",
        clicks=("按 **特徵** 分頁的 **伸長填料/基材**",),
        targets=("tab:特徵", "action:extrude_boss"),
        check=check("form_open", type="extrude"),
        shot="after",
        demo=(ui("form_open", action="extrude_boss"),),
    ),
    step(
        "extrude_depth", "深度設為 20 mm 並確定",
        """
在 **深度** 欄輸入 20（單位是 mm），預覽的高度會跟著改變。確認沒問題後按 **確定** 或圖形區的 **✓**。
完成後特徵管理員多了一個 **伸長填料**，你有了第一個實體。
""",
        clicks=("在 **深度** 欄輸入 20", "按 **確定**"),
        targets=("field:extrude.depth", "ui:form_ok"),
        check=check("feature_param", type="extrude", key="depth", value=20),
        demo=(ui("form_set", values={"depth": 20}), ui("form_apply")),
    ),
    step(
        "face_sketch", "在方塊的頂面開始新草圖",
        """
下一個特徵要在方塊頂面挖一個孔，所以草圖要畫在頂面上。直接點方塊的 **頂面**（面會變色），再按 **草圖**。
在模型的面上畫草圖時，如果之後方塊的大小改變，草圖會跟著頂面移動。
""",
        clicks=("在圖形區點方塊的頂面", "按 **草圖**"),
        tip="用滑鼠滾輪放大、按住中鍵旋轉視角，比較容易點到頂面。",
        targets=("ui:viewport", "action:sketch"),
        check=check("sketch_open", plane="face"),
        demo=(ui("select", face=_TOP_FACE), ui("sketch_begin", face=_TOP_FACE)),
    ),
    step(
        "circle", "在原點畫一個圓",
        """
按 **圓**，先點圓心再點圓周。圓心要放在草圖原點（頂面的正中央），游標靠近時會吸附成黃色圓點。
圓的大小先隨便，下一步用尺寸決定。
""",
        clicks=("按 **圓**", "點草圖原點當圓心", "往外移動後再點一下決定大小"),
        targets=("action:sketch.circle", "ui:viewport"),
        check=check("sketch_has", kind="circle"),
        demo=(ui("sketch_add", entity="circle", center=[0, 0], radius=15),),
    ),
    step(
        "circle_dim", "標註直徑 20 mm",
        """
用 **智慧型尺寸** 點一下圓，放置尺寸並輸入 20，圓會變成直徑 20 mm。
圓心已經在原點，所以這個圓只差直徑就完全定義，會變成黑色。
""",
        clicks=("按 **智慧型尺寸**", "點圓周", "放置尺寸，輸入 20 後按 Enter"),
        targets=("action:sketch.dimension", "ui:viewport"),
        check=check("sketch_dimension", type="diameter", value=20),
        demo=(ui("sketch_dimension", type="diameter", circle=0, value=20),),
    ),
    step(
        "exit_sketch2", "結束第二張草圖",
        """
和剛才一樣，按右上角的 **✓** 確認草圖。特徵管理員現在有兩張草圖和一個伸長填料。
""",
        clicks=("按圖形區右上角的 **✓**",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch", count=2),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "extrude_cut", "伸長除料：完全貫穿",
        """
**伸長除料** 是伸長填料的相反：用草圖的輪廓把實體挖掉。按指令後在 **終止型態** 選 **完全貫穿**，不管方塊多厚都會一路切穿。
預覽會顯示被切掉的部分，確認後按 **確定**，方塊中間就有一個直徑 20 的孔了。
""",
        clicks=("按 **特徵** 分頁的 **伸長除料**", "在 **終止型態** 選 **完全貫穿**", "按 **確定**"),
        targets=("action:extrude_cut", "field:extrude.end"),
        check=check("feature_exists", type="extrude", mode="cut"),
        shot="after",
        demo=(
            ui("form_open", action="extrude_cut"),
            ui("form_set", values={"end": "through_all"}),
            ui("form_apply"),
        ),
    ),
    step(
        "fillet_edges", "選出四條垂直邊",
        """
**圓角** 把尖銳的邊磨成圓弧。按 **圓角** 後，在圖形區依序點方塊四個角落的垂直邊線，選到的邊會出現在表單的 **邊** 清單。
中間孔洞的內壁不要選，只選外面四條。
""",
        clicks=("按 **特徵** 分頁的 **圓角**", "點方塊的四條垂直邊線"),
        tip="點錯時再點一次就取消選取；轉動視角可以看到背面的邊。",
        targets=("action:fillet", "field:fillet.edges"),
        check=check("form_field", key="edges", count=">=4"),
        shot="after",
        demo=(ui("form_open", action="fillet"), ui("form_set", values={"edges": _vertical_edge_refs()})),
    ),
    step(
        "fillet_radius", "圓角半徑 3 mm",
        """
把 **半徑** 設成 3，預覽會顯示四個圓角。確定後方塊的四個角就變圓了。
特徵管理員會依你做的順序記錄 **圓角**，之後可以雙擊它再改半徑。
""",
        clicks=("在 **半徑** 欄輸入 3", "按 **確定**"),
        targets=("field:fillet.radius", "ui:form_ok"),
        check=check("feature_exists", type="fillet"),
        demo=(ui("form_set", values={"radius": 3}), ui("form_apply")),
    ),
    step(
        "material", "指定材質：鋁合金",
        """
材質決定零件的密度，才算得出重量。在特徵管理員的 **材質** 上按右鍵選 **編輯材質…**，從材質庫選 **鋁合金 6061**，再按 **套用**。
零件的顏色也會跟著材質改變。
""",
        clicks=("在特徵管理員的 **材質** 上按右鍵", "選 **編輯材質…**", "選 **鋁合金 6061** 後按 **套用**"),
        targets=("tree:material",),
        check=check("part_material", contains="鋁合金"),
        demo=(command("part_material_set", {"part_id": "${part_id}", "name": "鋁合金 6061"}),),
    ),
    step(
        "mass", "計算質量屬性",
        """
**質量屬性** 會算出體積、表面積、質量和重心。因為剛才指定了鋁合金，質量就是用鋁的密度算出來的。
重心會在圖形區用標記顯示；你可以對照一下，它應該剛好在方塊的正中央。
""",
        clicks=("按 **評估** 分頁的 **質量屬性**",),
        targets=("tab:評估", "action:evaluate.mass_properties"),
        check=check("panel_open", id="mass_properties"),
        shot="after",
        demo=(ui("open_panel", id="mass_properties"),),
    ),
    step(
        "save", "儲存檔案",
        """
最後把零件存起來。按 **儲存**（或 Ctrl+S），輸入檔名，零件會存成 `.shcad` 檔，之後隨時可以再開啟，也能拿去做組合件與工程圖。
恭喜，你完成了第一個零件！
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="第一個零件"),),
    ),
)

LESSON = Lesson(
    id="first-part",
    number=1,
    category="入門",
    title="第一個零件",
    summary="從草圖開始，做出一個有孔、有圓角的鋁合金方塊，並算出它的質量。",
    minutes=25,
    kind="part",
    goal="學會畫草圖並用尺寸完全定義、伸長填料與除料、加圓角、指定材質、查看質量屬性並存檔。",
    steps=STEPS,
)
