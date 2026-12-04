"""Lesson 15 「曲面：花盆」: 疊層拉伸曲面, 平坦曲面, 伸長曲面, 旋轉曲面, 修剪曲面, 縫織曲面 and 加厚."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, command, step, ui

STEPS = (
    step(
        "welcome", "曲面是什麼",
        """
曲面是沒有厚度的面。做形狀複雜的零件時，先用曲面把外形畫出來，再縫成一個封閉的面、最後加厚成實體，比直接堆疊實體特徵容易控制。
這一課做一個花盆：疊層拉伸曲面做盆身、平坦曲面做盆底、伸長曲面做盆口，修剪出排水孔再用旋轉曲面接一小段排水管，縫在一起後加厚。
""",
        targets=("tab:曲面", "ui:feature_tree"),
        tip="曲面實體會放在特徵管理員的 **曲面實體** 資料夾，半透明兩面顯示，可以在 3D 或樹上點選。",
        shot="before",
    ),
    step(
        "sketch_top", "在上視基準面開始草圖",
        """
盆底是一個直徑 60 mm 的圓，畫在 **上視基準面**，也就是水平的地面（高度 0）。盆身會從這個圓往上放樣。
""",
        clicks=("在特徵管理員點 **上視基準面**", "按 **草圖** 分頁的 **草圖**"),
        targets=("tree:plane.top", "action:sketch"),
        check=check("sketch_open", plane="top"),
        demo=(ui("select", plane="top"), ui("sketch_begin", plane="top")),
    ),
    step(
        "circle_bottom", "畫圓並標註直徑 60 mm",
        """
按 **圓**，圓心點在原點、再往外點一下；然後用 **智慧型尺寸** 點圓周，輸入 60。
圓心在原點，這個圓就完全定義了。
""",
        clicks=("按 **圓**，點原點當圓心，往外點第二下", "按 **智慧型尺寸**，點圓周，輸入 60 後按 Enter"),
        targets=("action:sketch.circle", "action:sketch.dimension"),
        check=check("sketch_dimension", type="diameter", value=60),
        demo=(ui("sketch_add", entity="circle", center=[0, 0], radius=20), ui("sketch_dimension", type="diameter", circle=0, value=60)),
    ),
    step(
        "exit_sketch1", "結束草圖",
        """
按右上角的 **✓**，草圖1 進了特徵管理員。這個圓之後會被盆身和盆底共用，兩個曲面的邊才會剛好接在一起。
""",
        clicks=("按圖形區右上角的 **✓**（確認）",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch"),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "ref_plane", "做一個高 80 mm 的基準面",
        """
盆口在比盆底高 80 mm 的地方，所以要一個平行於上視基準面的新平面。先點 **上視基準面**，按 **基準面**，**偏移距離** 輸入 80，按 **確定**。
放樣需要兩個輪廓在不同的平面上，這個基準面就是第二個輪廓的家。
""",
        clicks=("在特徵管理員點 **上視基準面**", "按 **特徵** 分頁的 **基準面**", "**偏移距離** 輸入 80", "按 **確定**"),
        targets=("tree:plane.top", "action:ref_plane", "field:ref_plane.offset"),
        check=check("feature_exists", type="ref_plane"),
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "ref_plane", "params": {"base": {"kind": "datum", "name": "top"}, "offset": 80},
        }),),
    ),
    step(
        "sketch_plane", "在新基準面上開始草圖",
        """
在特徵管理員點剛做好的 **基準面1**，再按 **草圖**。草圖的平面可以是基準面、模型的面，也可以是你自己做的參考基準面。
""",
        clicks=("在特徵管理員點 **基準面1**", "按 **草圖** 分頁的 **草圖**"),
        targets=("tree:feature.ref_plane", "action:sketch"),
        check=check("sketch_open", plane="face"),
        demo=(ui("select", feature="${ref_plane_1}"), ui("sketch_begin_on", feature="${ref_plane_1}")),
    ),
    step(
        "circle_top", "畫圓並標註直徑 90 mm",
        """
和剛才一樣畫一個圓心在草圖原點的圓，直徑標註 90。盆口比盆底大，放樣出來的盆身就是向外張開的圓錐形。
""",
        clicks=("按 **圓**，點草圖原點當圓心，往外點第二下", "按 **智慧型尺寸**，點圓周，輸入 90 後按 Enter"),
        targets=("action:sketch.circle", "action:sketch.dimension"),
        check=check("sketch_dimension", type="diameter", value=90),
        demo=(ui("sketch_add", entity="circle", center=[0, 0], radius=20), ui("sketch_dimension", type="diameter", circle=0, value=90)),
    ),
    step(
        "exit_sketch2", "結束第二張草圖",
        """
按右上角的 **✓**。現在有兩張草圖：一個在地面的小圓、一個在高處的大圓。
""",
        clicks=("按圖形區右上角的 **✓**（確認）",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch", count=2),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "loft", "疊層拉伸曲面：盆身",
        """
**疊層拉伸曲面** 通過依序選的幾個輪廓產生曲面。按指令後依序點兩張草圖（先小圓、後大圓），順序決定曲面的走向；預覽會顯示一個張開的圓錐面。
按 **確定**，曲面實體資料夾出現 **曲面-疊層拉伸1**。
""",
        clicks=("按 **曲面** 分頁的 **疊層拉伸曲面**", "依序點草圖1 與草圖2", "按 **確定**"),
        tip="疊層拉伸曲面在 **掃出曲面** 旁邊的群組裡，按右邊的 **▾** 選。",
        targets=("tab:曲面", "action:surface_tools.loft", "field:lofted_surface.profiles"),
        check=check("feature_exists", type="lofted_surface"),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "lofted_surface", "params": {"profiles": ["${sketch_1}", "${sketch_2}"]},
        }),),
    ),
    step(
        "planar", "平坦曲面：盆底",
        """
**平坦曲面** 把封閉輪廓填成一片平面。選草圖1（盆底的圓）再按指令，或在 **封閉輪廓草圖** 欄選它，按 **確定**。
圓的邊正好是盆身曲面下緣的邊，兩片曲面的邊重合，下一步縫織時才接得起來。
""",
        clicks=("在特徵管理員點 **草圖1**", "按 **曲面** 分頁的 **平坦曲面**", "按 **確定**"),
        targets=("action:surface_tools.planar", "field:planar_surface.sketch"),
        check=check("feature_exists", type="planar_surface"),
        demo=(command("feature_add", {"part_id": "${part_id}", "type": "planar_surface", "params": {"sketch": "${sketch_1}"}}),),
    ),
    step(
        "hole_sketch", "畫排水孔的草圖",
        """
花盆底要有排水孔。在 **上視基準面** 開新草圖，畫一個圓心在原點、直徑 12 mm 的圓，這個圓等一下當修剪的工具。
""",
        clicks=("在特徵管理員點 **上視基準面**，按 **草圖**", "按 **圓**，點原點當圓心，往外點第二下", "按 **智慧型尺寸**，點圓周，輸入 12 後按 Enter"),
        targets=("tree:plane.top", "action:sketch.circle", "action:sketch.dimension"),
        check=check("sketch_dimension", type="diameter", value=12),
        demo=(
            ui("select", plane="top"), ui("sketch_begin", plane="top"),
            ui("sketch_add", entity="circle", center=[0, 0], radius=8), ui("sketch_dimension", type="diameter", circle=0, value=12),
        ),
    ),
    step(
        "trim", "修剪曲面：切出排水孔",
        """
結束草圖後按 **修剪曲面**，**修剪類型** 用 **標準修剪**；**成形工具** 欄（修剪用的工具）選剛畫的草圖3，**保留側** 選 **工具法向那一側**，也就是圓的外面。
圓內的盆底被切掉，盆底多了一個排水孔。
""",
        clicks=("按圖形區右上角的 **✓**（確認）", "按 **曲面** 分頁的 **修剪曲面**", "**成形工具** 選草圖3、**保留側** 選 **工具法向那一側**", "按 **確定**"),
        tip="草圖會沿著它的法向貫穿所有曲面；盆身離圓很遠，不會被影響。",
        targets=("ui:confirmation_corner", "action:surface_tools.trim", "field:trim_surface.tool", "field:trim_surface.keep"),
        check=check("feature_exists", type="trim_surface"),
        shot="after",
        demo=(ui("sketch_exit"), command("feature_add", {
            "part_id": "${part_id}", "type": "trim_surface",
            "params": {"mode": "standard", "tool": {"kind": "sketch", "feature": "${sketch_3}"}, "keep": "positive"},
        })),
    ),
    step(
        "extrude_lip", "伸長曲面：盆口的直邊",
        """
**伸長曲面** 把草圖的曲線（封閉或開放都行）往法向拉成曲面。選草圖2（盆口的大圓），**深度** 設 12，往上拉出一圈直壁，盆口會比較挺。
""",
        clicks=("在特徵管理員點 **草圖2**", "按 **曲面** 分頁的 **伸長曲面**", "**深度** 填 12", "按 **確定**"),
        targets=("action:surface_tools.extrude", "field:extruded_surface.depth"),
        check=check("feature_exists", type="extruded_surface"),
        demo=(command("feature_add", {"part_id": "${part_id}", "type": "extruded_surface", "params": {"sketch": "${sketch_2}", "depth": 12}}),),
    ),
    step(
        "spout_sketch", "前視基準面畫排水管的輪廓",
        """
排水孔下面接一小段排水管。在 **前視基準面** 開草圖，先用 **中心線** 沿 Z 軸（通過原點的垂直線）畫旋轉軸，再用 **直線** 在 X = 6 處從 Z = 0 往下畫 8 mm 的線。
線的上端剛好在排水孔的圓邊上，旋轉一圈會得到一個圓筒面。
""",
        clicks=("在特徵管理員點 **前視基準面**，按 **草圖**", "按 **中心線**，通過原點畫一條垂直線", "按 **直線**，在 X = 6 的位置從 Z = 0 往下畫 8 mm"),
        tip="座標軸上點到時會出現黃色的吸附點；尺寸可以用 **智慧型尺寸** 補上。",
        targets=("tree:plane.front", "action:sketch.centerline", "action:sketch.line"),
        check=check("sketch_has", kind="line"),
        demo=(
            ui("select", plane="front"), ui("sketch_begin", plane="front"),
            ui("sketch_draw", entity="centerline", p1=[0, -10], p2=[0, 10]),
            ui("sketch_draw", entity="line", p1=[6, 0], p2=[6, -8]),
        ),
    ),
    step(
        "revolve_spout", "旋轉曲面：排水管",
        """
按 **✓** 結束草圖，草圖被選取的狀態下按 **旋轉曲面**。旋轉軸會自動用草圖裡唯一的中心線，**旋轉角度** 360，按 **確定**。
得到一個圓筒面，上緣和排水孔的邊重合。
""",
        clicks=("按圖形區右上角的 **✓**（確認）", "按 **曲面** 分頁的 **旋轉曲面**", "確認 **旋轉角度** 是 360，按 **確定**"),
        targets=("ui:confirmation_corner", "action:surface_tools.revolve", "field:revolved_surface.angle"),
        check=check("feature_exists", type="revolved_surface"),
        demo=(ui("sketch_exit"), command("feature_add", {
            "part_id": "${part_id}", "type": "revolved_surface", "params": {"sketch": "${sketch_4}", "angle": 360},
        })),
    ),
    step(
        "knit", "縫織曲面：縫成一片",
        """
目前有好幾片分開的曲面。按 **縫織曲面**，**要縫織的曲面** 不選就是全部；邊與邊的間隙小於 **縫織公差** 就會接起來。
縫完是一片完整的曲面（這個花盆是開口的，所以不會自動變實體）。
""",
        clicks=("按 **曲面** 分頁的 **縫織曲面**", "不用選曲面（全部縫織），按 **確定**"),
        targets=("action:surface_tools.knit", "field:knit_surface.surfaces"),
        check=check("surface_body_count", count=1),
        demo=(command("feature_add", {"part_id": "${part_id}", "type": "knit_surface", "params": {"try_solid": True}}),),
    ),
    step(
        "thicken", "加厚成實體",
        """
最後按 **加厚**，**厚度** 填 3，**加厚方向** 用 **往法向那一側**。曲面長出 3 mm 的壁厚，變成真正的實體。
有了實體，就可以量測體積、算質量、做工程圖和匯出 STEP。
""",
        clicks=("按 **曲面** 分頁的 **加厚**", "**厚度** 填 3", "按 **確定**"),
        targets=("action:surface_tools.thicken", "field:thicken.thickness"),
        check=check("part_volume", min=60000, max=120000),
        shot="after",
        demo=(command("feature_add", {"part_id": "${part_id}", "type": "thicken", "params": {"thickness": 3, "side": "side1"}}),),
    ),
    step(
        "save", "儲存檔案",
        """
把花盆存起來。按 **儲存**，輸入檔名即可。整串曲面特徵都在特徵管理員裡，雙擊其中任何一個還能再改尺寸，花盆會跟著重新生成。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="花盆"),),
    ),
)

LESSON = Lesson(
    id="surfaces",
    number=15,
    category="進階",
    title="曲面：花盆",
    summary="用疊層拉伸、平坦、伸長與旋轉曲面拼出花盆，修剪排水孔、縫織後加厚成實體。",
    minutes=35,
    kind="part",
    goal="學會建立伸長、旋轉、疊層拉伸與平坦曲面，用草圖修剪曲面，縫織成一片再加厚成實體。",
    steps=STEPS,
)
