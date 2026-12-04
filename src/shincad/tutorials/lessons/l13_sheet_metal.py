"""Lesson 13 「鈑金：電器盒蓋」: 鈑金參數, 基材凸緣, 邊線凸緣, 斜接凸緣, 摺邊, 成形工具, 展平 and the DXF export."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, command, step, ui


def _edge(x: float, y: float, z: float) -> dict:
    """The long straight edge of the sheet whose centre is nearest to (x, y, z): never a raw edge index."""
    return {"kind": "edge", "selector": {"filters": [{"type": "line"}], "pick": {"nearest": [x, y, z]}}}


#: The upper surface of the plate (z =板厚 1.5), away from the flanges that stand on its edges.
_PLATE_TOP = {
    "kind": "face",
    "selector": {"filters": [{"type": "plane"}, {"normal": {"dir": [0, 0, 1]}}, {"near": {"point": [0, 0, 1.5], "dist": 12}}]},
}

STEPS = (
    step(
        "welcome", "認識鈑金分頁",
        """
這一課做一個 100 × 60 mm 的電器盒蓋：先做平板，再折出邊、做斜接角、摺邊、壓一個凸點，最後展平成 DXF 給雷射或沖床加工。
**鈑金** 分頁的按鈕都在這一課會用到；鈑金零件有三個關鍵數字：**板厚**、**彎折半徑** 和 **K 係數**，它們決定每個彎折展開後有多長。
""",
        targets=("tab:鈑金", "ui:feature_tree"),
        tip="鈑金件做完後可以隨時雙擊特徵管理員裡的特徵，改角度或長度，整個零件會重新計算。",
        shot="before",
    ),
    step(
        "sketch_top", "在上視基準面開始草圖",
        """
鈑金的第一個特徵是一張封閉輪廓的草圖，會被做成一片有板厚的平板。我們把輪廓畫在 **上視基準面**，平板就會躺在水平面上。
""",
        clicks=("在特徵管理員點 **上視基準面**", "按 **草圖** 分頁的 **草圖**"),
        tip="先按 **草圖** 再點平面也可以。",
        targets=("tree:plane.top", "action:sketch"),
        check=check("sketch_open", plane="top"),
        demo=(ui("select", plane="top"), ui("sketch_begin", plane="top")),
    ),
    step(
        "rectangle", "畫一個以原點為中心的矩形",
        """
按 **矩形** 右邊的 **▾** 選 **中心矩形**，先點草圖原點、再點一個角。把中心放在原點，平板就對稱於座標軸，之後做凸緣時各邊的位置很好記。
大小先隨便畫，下一步用尺寸決定。
""",
        clicks=("按 **矩形** 右邊的 **▾**，選 **中心矩形**", "點一下草圖原點作為中心", "在右上方任一處點第二下當作角點"),
        targets=("action:sketch.center_rectangle", "ui:viewport"),
        check=check("sketch_has", kind="rectangle"),
        demo=(ui("sketch_add", entity="center_rectangle", width=60, height=36),),
    ),
    step(
        "dimensions", "標註 100 × 60 mm",
        """
用 **智慧型尺寸** 先點矩形的底邊標 100，再點右邊標 60。兩個尺寸都標好，草圖會變成黑色（完全定義）。
展開圖的大小全由這個輪廓決定，所以先把尺寸定死。
""",
        clicks=("按 **智慧型尺寸**，點矩形的底邊，輸入 100 後按 Enter", "點矩形的右邊，輸入 60 後按 Enter"),
        targets=("action:sketch.dimension", "ui:viewport"),
        check=check("sketch_fully_defined"),
        demo=(ui("sketch_dimension", type="length", line=0, value=100), ui("sketch_dimension", type="length", line=1, value=60)),
    ),
    step(
        "exit_sketch", "結束草圖",
        """
按圖形區右上角的 **✓** 確認草圖，它會變成特徵管理員裡的 **草圖1**，而且自動被選取。
下一步要用這張草圖做基材凸緣。
""",
        clicks=("按圖形區右上角的 **✓**（確認）",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch"),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "sheet_params", "設定鈑金參數",
        """
**鈑金參數** 記錄整個零件共用的板厚、彎折內側半徑和 K 係數；每個凸緣都用這一組，所以只要設定一次。
把 **板厚** 設 1.5、**彎折半徑** 設 2、**K 係數** 設 0.4（K 係數是中性層的位置，鋼板常用 0.33～0.5），按 **確定**。
""",
        clicks=("按 **鈑金** 分頁的 **鈑金參數**", "在 **板厚** 欄輸入 1.5", "在 **彎折半徑** 欄輸入 2，**K 係數** 欄輸入 0.4", "按 **確定**"),
        tip="如果直接按 **基材凸緣** 而零件還沒有鈑金參數，程式會先打開這個表單，確定之後再接著做基材凸緣。",
        targets=("action:sheetmetal.sheet_metal", "field:sheet_metal.thickness", "field:sheet_metal.k_factor"),
        check=check("feature_param", type="sheet_metal", key="thickness", value=1.5),
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "sheet_metal", "params": {"thickness": 1.5, "bend_radius": 2, "k_factor": 0.4},
        }),),
    ),
    step(
        "base_flange", "基材凸緣：做出平板",
        """
草圖還在被選取的狀態下按 **基材凸緣**，表單的 **輪廓草圖** 會自動填上草圖1。封閉的輪廓會長成一片板厚 1.5 mm 的平板。
按 **確定** 後，特徵管理員多了 **鈑金1** 資料夾與 **基材凸緣1**。
""",
        clicks=("在特徵管理員點 **草圖1**", "按 **鈑金** 分頁的 **基材凸緣**", "確認 **輪廓草圖** 是草圖1，按 **確定**"),
        targets=("action:sheetmetal.base_flange", "field:base_flange.sketch"),
        check=check("feature_exists", type="base_flange"),
        shot="after",
        demo=(command("feature_add", {"part_id": "${part_id}", "type": "base_flange", "params": {"sketch": "${sketch_1}"}}),),
    ),
    step(
        "edge_flange", "邊線凸緣：右側折起 20 mm",
        """
**邊線凸緣** 在鈑金的邊上折出一片凸緣。按指令後點平板右側那條窄邊（板厚那一面的長邊，先放大比較好點），把 **凸緣角度** 設 90、**凸緣長度** 設 20，**凸緣位置** 用預設的 **材料在內**。
預覽會顯示折起來的牆，彎折處自動帶 2 mm 的內側半徑。
""",
        clicks=("按 **鈑金** 分頁的 **邊線凸緣**", "放大後點平板右側（X 正方向）的窄邊", "**凸緣角度** 填 90、**凸緣長度** 填 20", "按 **確定**"),
        tip="點不到細邊時，滾輪放大、或先在平板側面窄邊附近移動滑鼠，邊線會變色再點。",
        targets=("action:sheetmetal.edge_flange", "field:edge_flange.edge", "field:edge_flange.length"),
        check=check("feature_exists", type="edge_flange"),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "edge_flange", "params": {"edge": _edge(50, 0, 1.5), "angle": 90, "length": 20},
        }),),
    ),
    step(
        "miter_flange", "斜接凸緣：兩邊轉角自動斜接",
        """
**斜接凸緣** 沿一串相連的邊折出凸緣，轉角處自動切成斜接並留 **斜接間隙**。依序點平板後側（Y 正方向）和左側的兩條窄邊，**凸緣長度** 20、**斜接間隙** 0.5。
相連的邊要首尾接在一起，所以選的是同一個角落的兩條邊。
""",
        clicks=("按 **鈑金** 分頁的 **斜接凸緣**", "點後側的窄邊，再點左側的窄邊", "**凸緣長度** 填 20、**斜接間隙** 填 0.5", "按 **確定**"),
        targets=("action:sheetmetal.miter_flange", "field:miter_flange.edges", "field:miter_flange.gap"),
        check=check("feature_exists", type="miter_flange"),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "miter_flange",
            "params": {"edges": [_edge(0, 30, 1.5), _edge(-50, 0, 1.5)], "angle": 90, "length": 20, "gap": 0.5},
        }),),
    ),
    step(
        "hem", "摺邊：前緣折回 8 mm",
        """
**摺邊** 把邊折回去貼住鈑金，讓邊緣沒有銳利的切口，也更硬挺。點平板前側（Y 負方向）的窄邊，**摺邊種類** 選 **閉合**，**摺邊長度** 設 8。
另外還有 **開放**、**淚滴形** 和 **捲邊** 可以選。
""",
        clicks=("按 **鈑金** 分頁的 **摺邊**", "點前側的窄邊", "**摺邊種類** 選 **閉合**、**摺邊長度** 填 8", "按 **確定**"),
        targets=("action:sheetmetal.hem", "field:hem.hem_type", "field:hem.length"),
        check=check("feature_exists", type="hem"),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "hem", "params": {"edges": [_edge(0, -30, 1.5)], "hem_type": "closed", "length": 8},
        }),),
    ),
    step(
        "forming", "成形工具：在平板上壓一個凸點",
        """
**成形工具** 是做好的壓型：百葉窗、凸點、壓筋、抽牙孔、卡榫。先用滑鼠點平板的上表面（面會變色），再從 **成形工具** 選 **凸點**，面和位置就會自動帶入。
**直徑** 設 8、**高度** 設 3，按 **確定**；展開圖上之後會用標記畫出這個壓型。
""",
        clicks=("在圖形區點平板的上表面", "按 **成形工具** 右邊的 **▾**，選 **凸點**", "**直徑** 填 8、**高度** 填 3", "按 **確定**"),
        tip="要改位置時，在表單的 **位置 x, y, z** 輸入座標；不填就放在面的中心。",
        targets=("ui:viewport", "action:sheetmetal.dimple", "field:forming_tool.diameter"),
        check=check("feature_exists", type="forming_tool"),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "forming_tool",
            "params": {"face": _PLATE_TOP, "tool": "dimple", "position": [0, 0, 1.5], "diameter": 8, "height": 3},
        }),),
    ),
    step(
        "flatten", "展平：看展開後的樣子",
        """
按 **展平**，3D 視圖會顯示鈑金展開成平板的樣子；彎折都用 K 係數算出展開長度，成形工具則畫成標記。
這個按鈕不會改模型，只是切換顯示。
""",
        clicks=("按 **鈑金** 分頁的 **展平**",),
        targets=("action:sheetmetal.flatten",),
        check=check("flat_pattern_on"),
        shot="after",
        demo=(command("flat_pattern_set", {"part_id": "${part_id}", "flat": True}),),
    ),
    step(
        "export_dxf", "匯出展平圖樣",
        """
**匯出展平圖樣** 把平板輸出成 DXF：外形和孔在 OUTLINE 圖層，折彎線在 BEND 圖層，彎折角度與半徑則在註記圖層。
在存檔對話框輸入檔名後按 **存檔**，把檔案交給雷射切割或沖床；讀完這一步按 **下一步**。
""",
        clicks=("按 **鈑金** 分頁的 **匯出展平圖樣**", "輸入檔名後按 **存檔**"),
        targets=("action:sheetmetal.export",),
        tip="DXF 是文字檔，用任何 CAD 或雷射切割軟體都能開；彎折線的方向和角度都記在註記裡。",
        demo=(command("flat_pattern_export_dxf", {"part_id": "${part_id}", "path": "{workdir}/電器盒蓋-展平.dxf"}),),
    ),
    step(
        "fold_back", "摺回去",
        """
再按一次 **展平** 回到摺疊的樣子。鈑金特徵管理員裡沒有「展開」這個特徵，展平只是顯示方式，之後改尺寸展開圖會自動跟著更新。
""",
        clicks=("再按一次 **鈑金** 分頁的 **展平**",),
        targets=("action:sheetmetal.flatten",),
        check=check("flat_pattern_on", on=False),
        demo=(command("flat_pattern_set", {"part_id": "${part_id}", "flat": False}),),
    ),
    step(
        "save", "儲存檔案",
        """
最後把零件存起來。按 **儲存**，輸入檔名，之後可以隨時開啟、改尺寸，或拿去做工程圖的平板型式視圖。
恭喜，你完成了第一個鈑金零件！
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="電器盒蓋"),),
    ),
)

LESSON = Lesson(
    id="sheet-metal",
    number=13,
    category="進階",
    title="鈑金：電器盒蓋",
    summary="用鈑金參數做平板，折出邊線凸緣、斜接凸緣與摺邊，壓一個凸點，最後展平並匯出 DXF。",
    minutes=30,
    kind="part",
    goal="學會設定鈑金參數、做基材凸緣、邊線凸緣、斜接凸緣、摺邊與成形工具，並展平匯出展平圖樣。",
    steps=STEPS,
)
