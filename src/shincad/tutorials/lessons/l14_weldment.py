"""Lesson 14 「熔接件：門形框架」: a frame from a 2D sketch, 結構構件, 修剪/延伸, 頂蓋, 角板 and the 除料清單."""

from __future__ import annotations

from shincad.tutorials.model import Lesson, check, command, step, ui

#: The cross brace and the right post as the 修剪/延伸 form stores them (a body is found again by its centre and volume).
_BRACE = {"kind": "body", "center": [-15.0, 0.0, 250.0], "volume": 235320.0}
_RIGHT_POST = {"kind": "body", "center": [300.459, 0.0, 250.23], "volume": 222000.0}


def _face(normal: list[int], point: list[float]) -> dict:
    """The flat face with this normal whose centre is near ``point`` (never a raw face index)."""
    return {
        "kind": "face",
        "selector": {"filters": [{"type": "plane"}, {"normal": {"dir": normal}}, {"near": {"point": point, "dist": 5}}]},
    }


STEPS = (
    step(
        "welcome", "認識熔接件分頁",
        """
熔接件是用型材（方管、圓管、角鋼、H 型鋼…）沿著骨架線焊出來的結構。這一課用 40 × 40 × 3 的方管做一個 600 × 500 mm 的門形框架，中間加一根橫撐。
做法是先畫骨架線，再讓 **結構構件** 沿線放型材；每一根構件都是獨立的實體，最後可以直接列出 **除料清單**。
""",
        targets=("tab:熔接件", "ui:feature_tree"),
        tip="立體的框架可以用 **3D 草圖** 畫骨架線；這一課用平面的 2D 草圖，做法一樣。",
        shot="before",
    ),
    step(
        "sketch_front", "在前視基準面開始草圖",
        """
門形框架立在垂直面上，所以骨架線畫在 **前視基準面**。草圖裡的每一條直線之後都會變成一根型材。
""",
        clicks=("在特徵管理員點 **前視基準面**", "按 **草圖** 分頁的 **草圖**"),
        targets=("tree:plane.front", "action:sketch"),
        check=check("sketch_open", plane="front"),
        demo=(ui("select", plane="front"), ui("sketch_begin", plane="front")),
    ),
    step(
        "frame_lines", "畫門形的三條骨架線",
        """
按 **直線**，從原點左邊約 300 mm 的地方往上畫一條立柱，接著往右畫橫梁，再往下畫另一根立柱，共三條相連的線。
線的位置不必精確：骨架線只決定構件的位置與長度，之後想精確再用 **智慧型尺寸** 標註。
""",
        clicks=("按 **直線**", "在原點左側點一下，往上點第二下", "往右點第三下，再往下點第四下，按 Esc 結束"),
        tip="相連的線要接在同一個點上，轉角才會自動斜接。",
        targets=("action:sketch.line", "ui:viewport"),
        check=check("sketch_has", kind="line", count=">=3"),
        demo=(ui("sketch_draw", entity="polyline", points=[[-300, 0], [-300, 500], [300, 500], [300, 0]]),),
    ),
    step(
        "brace_line", "畫一條橫撐",
        """
再畫一條水平線當橫撐：從左邊立柱中間（高度約 250）出發，往右畫到快碰到右邊立柱的地方，故意留一小段空隙。
空隙等一下用 **修剪/延伸** 補起來，這樣你就能學到構件和構件相接的兩種方式。
""",
        clicks=("按 **直線**", "在左邊立柱中段點一下", "水平往右點到離右立柱約 30 mm 處，按 Esc"),
        targets=("action:sketch.line", "ui:viewport"),
        check=check("sketch_has", kind="line", count=">=4"),
        demo=(ui("sketch_draw", entity="line", p1=[-300, 250], p2=[250, 250]),),
    ),
    step(
        "exit_sketch", "結束草圖",
        """
按右上角的 **✓** 確認。草圖進了特徵管理員並自動被選取，下一步直接用它放型材。
""",
        clicks=("按圖形區右上角的 **✓**（確認）",),
        targets=("ui:confirmation_corner",),
        check=check("feature_exists", type="sketch"),
        demo=(ui("sketch_exit"),),
    ),
    step(
        "member", "結構構件：放上方管",
        """
按 **結構構件**，**型材種類** 用 **方管**、**尺寸** 選 40x40x3，**路徑群組（草圖）** 會自動用剛才選的草圖。**角落處理** 保持 **斜接**，兩根構件相接的角落各切一半。
按 **確定** 後，特徵管理員出現 **實體** 資料夾，每一根方管都是一個本體。
""",
        clicks=("按 **熔接件** 分頁的 **結構構件**", "**型材種類** 選 **方管**、**尺寸** 選 40x40x3", "確認 **角落處理** 是 **斜接**，按 **確定**"),
        tip="換成 **圓管**、**角鋼** 或 **H 型鋼** 只要改 **型材種類** 與 **尺寸**；**貫穿點** 決定型材的哪一點對準骨架線。",
        targets=("action:weldment.member", "field:structural_member.profile_type", "field:structural_member.size", "field:structural_member.groups"),
        check=check("body_count", count=4),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "structural_member",
            "params": {"profile_type": "square_tube", "size": "40x40x3", "corner": "miter", "groups": [{"sketch": "${sketch_1}"}]},
        }),),
    ),
    step(
        "trim", "修剪/延伸：把橫撐接到右立柱",
        """
橫撐的右端離立柱還有一段空隙。按 **修剪/延伸**，在 **要修剪／延伸的構件** 選橫撐，在 **修剪到的本體** 選右邊的立柱，**構件的哪一端** 用 **自動**。
橫撐會一路延伸到碰到立柱的表面，端面也被立柱切齊；這也是構件長度比骨架線長一點的原因。
""",
        clicks=("按 **熔接件** 分頁的 **修剪/延伸**", "在圖形區點橫撐（加入 **要修剪／延伸的構件**）", "在 **修剪到的本體** 欄點右邊的立柱", "按 **確定**"),
        tip="選取框是目前亮著的那一格；點錯格子時先點一下想填的欄位，再到圖形區點構件。",
        targets=("action:weldment.trim", "field:weld_trim.members", "field:weld_trim.bodies"),
        check=check("feature_exists", type="weld_trim"),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "weld_trim", "params": {"members": [_BRACE], "bodies": [_RIGHT_POST], "end": "end"},
        }),),
    ),
    step(
        "cap", "頂蓋：封住立柱的下端",
        """
**頂蓋** 在沒有接到別的構件的自由端加一片封口板，防止灰塵和水進入管子。**頂蓋位置** 用 **自由端**、**頂蓋厚度** 3 mm、**頂蓋方向** 用 **向外加在構件端面外**。
兩根立柱的下端是自由端，各會多一片頂蓋；門形上方的轉角已經接合，不會加蓋。
""",
        clicks=("按 **熔接件** 分頁的 **頂蓋**", "**頂蓋位置** 選 **自由端**、**頂蓋厚度** 填 3", "按 **確定**"),
        targets=("action:weldment.cap", "field:end_cap.ends", "field:end_cap.thickness"),
        check=check("feature_exists", type="end_cap"),
        demo=(command("feature_add", {"part_id": "${part_id}", "type": "end_cap", "params": {"ends": "free", "thickness": 3}}),),
    ),
    step(
        "gusset", "角板：補強右上角",
        """
**角板** 是貼在兩個相交面之間的三角形補強板。按指令後，先點右立柱的內側面，再點橫梁的下表面，**邊長 1** 和 **邊長 2** 填 60、**角板厚度** 填 6。
角板獨立成一個本體，會出現在除料清單裡。
""",
        clicks=("按 **熔接件** 分頁的 **角板**", "點右立柱朝內的平面，再點橫梁朝下的平面", "**邊長 1**、**邊長 2** 填 60，**角板厚度** 填 6", "按 **確定**"),
        tip="兩個面要互相垂直或相交；平行的面做不出角板。",
        targets=("action:weldment.gusset", "field:gusset.faces", "field:gusset.thickness"),
        check=check("feature_exists", type="gusset"),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "gusset",
            "params": {
                "faces": [_face([-1, 0, 0], [280, 0, 240]), _face([0, 0, -1], [0, 0, 480])],
                "leg1": 60, "leg2": 60, "thickness": 6, "shape": "triangle",
            },
        }),),
    ),
    step(
        "material", "指定材質：鋼",
        """
在特徵管理員的 **材質** 上按右鍵選 **編輯材質…**，從材質庫選 **鋼 AISI 1020** 再按 **套用**。熔接件所有的本體共用這個材質，質量才算得出來。
""",
        clicks=("在特徵管理員的 **材質** 上按右鍵", "選 **編輯材質…**", "選 **鋼 AISI 1020** 後按 **套用**"),
        targets=("tree:material",),
        check=check("part_material", contains="鋼"),
        demo=(command("part_material_set", {"part_id": "${part_id}", "name": "鋼 AISI 1020"}),),
    ),
    step(
        "mass", "質量屬性：整個框架有多重",
        """
按 **質量屬性**，所有本體（方管、頂蓋、角板）的質量會加起來，重心也標在圖形區。熔接件的重量常常是報價和吊裝的依據。
""",
        clicks=("按 **評估** 分頁的 **質量屬性**",),
        targets=("tab:評估", "action:evaluate.mass_properties"),
        check=check("panel_open", id="mass_properties"),
        shot="after",
        demo=(ui("open_panel", id="mass_properties"),),
    ),
    step(
        "cutlist", "除料清單",
        """
按 **除料清單**，相同的構件會合併成一列：項次、數量、說明、長度和兩端的切角（斜接 45°、對接 0°）。工廠照這張表下料，不用再自己量長度。
視窗下方的 **匯出 CSV…** 可以存成試算表；讀完按 **關閉**，再按教學窗格的 **下一步**。
""",
        clicks=("按 **熔接件** 分頁的 **除料清單**", "看過表格後按 **關閉**"),
        tip="工程圖也可以放這張表（工程圖的 **除料清單表**），零件改了表格會跟著更新。",
        targets=("tab:熔接件", "action:weldment.cutlist"),
    ),
    step(
        "save", "儲存檔案",
        """
最後把框架存起來。按 **儲存**，輸入檔名，`.shcad` 檔會連同骨架草圖與所有構件一起保存，改骨架線就能重新生成框架。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="門形框架"),),
    ),
)

LESSON = Lesson(
    id="weldment",
    number=14,
    category="進階",
    title="熔接件：門形框架",
    summary="畫骨架線、沿線放方管，用修剪/延伸補空隙，加頂蓋與角板，最後列出除料清單。",
    minutes=30,
    kind="part",
    goal="學會用 2D 草圖當骨架放結構構件、修剪延伸、加頂蓋與角板，並讀懂除料清單。",
    steps=STEPS,
)
