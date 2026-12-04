"""Lesson 9 「組合件工具」: 干涉檢查, 間隙驗證, 量測, 質量屬性, 智慧扣件, 組態."""

from __future__ import annotations

from pathlib import Path

from shincad.tutorials.lessons._asm_parts import Cut, Disc, Rect, make_part, save_assembly_file
from shincad.tutorials.model import Lesson, StartFile, check, command, step, ui

_PLATE, _PIN, _COVER = "comp1", "comp2", "comp3"
_PLATE_TOP, _PLATE_LEFT, _PLATE_FRONT, _PLATE_HOLE_LEFT = 4, 1, 0, 6
_COVER_LEFT, _COVER_FRONT = 3, 0
_PIN_SHANK = 3


def _face(component: str, index: int) -> dict:
    return {"kind": "face", "component": component, "index": index}


def _build(folder: Path) -> Path:
    plate = make_part(folder, "底板", Rect(-50, -30, 50, 30, 10), Cut(-25, 0, 5), Cut(25, 0, 4), material="鋁合金 6061")
    pin = make_part(folder, "粗銷", Disc(0, 0, 8, 4), Disc(0, 0, 6, 22, down=True), material="鋼 AISI 1020")
    cover = make_part(folder, "蓋板", Rect(-15, -15, 15, 15, 8), material="鋁合金 6061")
    steps = [
        ("component_insert", {"path": str(plate)}),
        ("component_insert", {"path": str(pin), "position": [-25, 0, 10]}),
        ("component_insert", {"path": str(cover), "position": [0, 0, 11]}),
        ("mate_add", {"type": "concentric", "refs": [_face(_PIN, _PIN_SHANK), _face(_PLATE, _PLATE_HOLE_LEFT)]}),
        ("mate_add", {"type": "coincident", "alignment": "aligned",
                      "refs": [{"kind": "plane", "component": _PIN, "name": "top"}, _face(_PLATE, _PLATE_TOP)]}),
        ("mate_add", {"type": "distance", "value": 0.5, "flip": True,
                      "refs": [{"kind": "plane", "component": _COVER, "name": "top"}, _face(_PLATE, _PLATE_TOP)]}),
        ("mate_add", {"type": "distance", "value": 35, "refs": [_face(_COVER, _COVER_LEFT), _face(_PLATE, _PLATE_LEFT)]}),
        ("mate_add", {"type": "distance", "value": 15, "refs": [_face(_COVER, _COVER_FRONT), _face(_PLATE, _PLATE_FRONT)]}),
    ]
    return save_assembly_file(folder, "夾具組合件", steps)


_CLOSE_MATE = ui("close_panel", id="mate")

STEPS = (
    step(
        "welcome", "認識夾具組合件",
        """
這一課用一個已經組好的小夾具練習組合件的檢查工具：**底板** 固定在原點，**粗銷** 插在左邊的孔裡，**蓋板** 浮在底板上面一點點，右邊還有一個空孔。
我們會找出零件互相撞到的地方、驗證零件之間夠不夠空隙、量零件之間的距離、算整個組合件的重量、用智慧扣件填孔，最後用組態做出另一個版本。
""",
        targets=("ui:feature_tree", "ui:viewport"),
        shot="before",
    ),
    step(
        "interference_open", "干涉檢查",
        """
**干涉檢查** 找出體積互相重疊的零組件：真的零件不能同時占同一個空間，重疊就代表尺寸或位置有錯。按 **組合件** 分頁的 **干涉檢查**，程式會把所有零組件兩兩比對。
結果會列在一個面板裡，圖形區也會把重疊的部分畫成紅色。
""",
        clicks=("按 **組合件** 分頁的 **干涉檢查**",),
        targets=("action:interference",),
        check=check("panel_open", id="interference"),
        demo=(ui("open_panel", id="interference"),),
        shot="after",
    ),
    step(
        "interference_look", "看干涉的結果",
        """
面板列出一組干涉：**底板-1** 和 **粗銷-1**，**干涉體積** 約 345.6 mm³。原因是粗銷的軸徑 12 mm 比孔的直徑 10 mm 還大，銷硬生生擠進板子裡。
點面板裡的那一列，畫面會放大到干涉的位置，並把兩個零組件上色；勾選 **讓沒有干涉的零組件變透明**，更容易看清楚。**重新檢查** 可以在修改之後再跑一次。
""",
        clicks=("在面板裡點 **底板-1** 和 **粗銷-1** 那一列，看畫面放大", "勾選 **讓沒有干涉的零組件變透明**，再取消"),
        tip="修正的辦法是把粗銷改細（編輯零件），或把孔放大；稍後我們用組態把粗銷拿掉，示範重新檢查。",
        targets=("ui:viewport",),
        shot="after",
    ),
    step(
        "clearance_open", "間隙驗證",
        """
有些零件雖然沒有重疊，卻靠得太近也不行，例如要留給熱漲冷縮或工具伸進去的空間。到 **評估** 分頁按 **間隙驗證…**，對話框的 **最小間隙 (mm)** 預設是 1，按 **驗證間隙**。
清單會列出每一對零組件的最短距離，不合格的標紅，圖形區也畫出最短距離的連線和數值：**底板-1** 和 **蓋板-1** 只有 0.5 mm，**間隙過小**。
""",
        clicks=("按 **評估** 分頁的 **間隙驗證…**", "按 **驗證間隙**，看清單和圖形區的距離線"),
        tip="**間隙驗證…** 也收在 **組合件** 分頁 **結合診斷** 旁的 **▾** 裡。",
        targets=("action:aq.clearance",),
        check=check("panel_open", id="clearance"),
        demo=(ui("open_panel", id="clearance"),),
        shot="before",
    ),
    step(
        "clearance_fix", "把蓋板抬高到 2 mm",
        """
蓋板的高度是由一個 **距離** 結合決定的：在特徵管理員展開 **結合**，對 **距離1** 按右鍵選 **編輯結合**，把 **距離** 從 0.5 改成 2，按 **✓**。
改完之後再按一次 **驗證間隙**，全部通過。結合的數值可以隨時修改，組合件會自動重新計算位置。
""",
        clicks=("在特徵管理員展開 **結合**，對 **距離1** 按右鍵，選 **編輯結合**", "把 **距離** 改成 2，按 **✓**", "在 **間隙驗證與孔對正** 對話框按 **驗證間隙**"),
        tip="在 **距離1** 上雙按也可以直接編輯；找不到的話，結合的數值在 **結合** 資料夾每一項的屬性裡。",
        targets=("tree:text.結合", "ui:property_manager"),
        check=check("mate_value", type="distance", value=2),
        demo=(_CLOSE_MATE, command("mate_edit", {"mate_id": "mate3", "value": 2})),
    ),
    step(
        "measure_open", "量測零組件之間的距離",
        """
**量測** 可以直接在畫面上量距離、長度、面積和角度。到 **評估** 分頁按 **量測**，視窗上會出現 **量測** 面板，這時每點一下圖形區就加入或移除一個項目，不需要按 Ctrl。
先不要點，下一步再選要量的東西。
""",
        clicks=("按 **評估** 分頁的 **量測**",),
        targets=("action:measure.measure", "ui:viewport"),
        check=check("panel_open", id="measure"),
        demo=(ui("close_panel", id="clearance"), ui("close_panel", id="interference"), ui("open_panel", id="measure")),
    ),
    step(
        "measure_read", "量測兩個面並讀結果",
        """
先點粗銷頭的上表面，再點蓋板的右側面，兩個面就量好了。圖形區會畫出兩個面之間的最短距離線，線上標著數值，**量測** 面板也列出 **最小距離**、**中心距離** 和 **最大距離**。
勾選 **顯示 XYZ 量測**，會再畫出沿 X、Y、Z 三個方向的分量，知道兩個零件在三個軸向各差多少；**量測歷程** 記住之前量過的項目。量完按 **關閉**。
""",
        clicks=("點粗銷頭的上表面", "點蓋板的右側面", "勾選 **顯示 XYZ 量測**，看三個方向的線；量完按 **關閉**"),
        tip="點錯了再點一次同一個面就取消；點空白處清空全部項目。",
        targets=("ui:viewport", "ui:status_bar"),
        check=check("selected", kind="face", count=">=2"),
        demo=(ui("select_faces", faces=[["comp2", 2], ["comp3", 1]]),),
        shot="after",
    ),
    step(
        "mass", "質量屬性",
        """
**質量屬性** 依每個零件的材質算出整個組合件的質量、體積、質心和慣性矩。底板和蓋板是鋁合金，粗銷是鋼，所以質量不只看體積，還要看密度。
到 **評估** 分頁按 **質量屬性**，報告出現的同時，圖形區會標出質心的位置，三個箭頭是主慣性軸。
""",
        clicks=("按 **量測** 面板的 **關閉**", "按 **評估** 分頁的 **質量屬性**", "看報告裡的 **質量**、**質心**，和圖形區的質心標記"),
        tip="零件沒有指定材質時，會用預設密度計算，報告會提醒你；**質量屬性** 也收在 **組合件** 分頁 **干涉檢查** 旁的 **▾** 裡。",
        targets=("action:mass", "ui:viewport"),
        check=check("panel_open", id="mass_properties"),
        demo=(ui("close_panel", id="measure"), ui("open_panel", id="mass_properties")),
        shot="after",
    ),
    step(
        "fastener", "智慧扣件：一次填好孔",
        """
**智慧扣件** 在孔裡放入螺釘，還會自動加上結合，不必一個一個插入。先在圖形區點底板右邊那個空孔的內壁（選圓柱面），再按 **組合件** 分頁的 **智慧扣件**。
程式依孔的直徑和深度挑出適合的螺釘，例如 M8，並放進孔裡；選項在右側的 **設計庫** 裡，可以加墊圈、螺帽，也可以選別的標準。
""",
        clicks=("按 **質量屬性** 報告的 **關閉**", "點底板右邊空孔的內壁", "按 **組合件** 分頁的 **智慧扣件**"),
        tip="先按 **智慧扣件** 再選孔也可以：右側的 **設計庫** 打開之後，選好孔按 **智慧扣件（填滿選取的孔）**。",
        targets=("ui:viewport", "action:fastener"),
        check=check("component_count", count=">=4"),
        demo=(
            ui("close_panel", id="mass_properties"),
            command("stdpart_smart_fasteners", {"holes": [{"component": "comp1", "index": 7}], "similar": True, "nut": True, "toward": [0, 0, 1]}),
            ui("fit_view"),
        ),
    ),
    step(
        "config_add", "組態：新增一個版本",
        """
**組態** 讓同一個組合件有好幾個版本，例如有不同的零件被抑制、結合數值不同。點視窗右邊的 **組** 圖示打開 **組態** 分頁，按 **組合件組態** 下方的 **新增**，名稱輸入 **不含粗銷**，按 **確定**。
新的組態一建立就會切換過去，之後的修改都只記在它裡面。
""",
        clicks=("點視窗右邊的 **組** 圖示，打開 **組態** 分頁", "在 **組合件組態** 按 **新增**", "名稱輸入 不含粗銷，按 **確定**"),
        targets=("ui:task_pane",),
        check=check("asm_config_exists", count=">=2", name="不含粗銷"),
        demo=(command("asm_config_add", {"name": "不含粗銷", "activate": True}),),
    ),
    step(
        "config_suppress", "在新組態裡抑制粗銷",
        """
**抑制** 讓零組件暫時從組合件消失，也不參與計算。在特徵管理員的 **粗銷-1** 上按右鍵，選 **抑制**。
因為現在使用的是 **不含粗銷** 組態，抑制只記在這個組態裡，**預設** 組態裡的粗銷不受影響。
""",
        clicks=("在特徵管理員對 **粗銷-1** 按右鍵，選 **抑制**",),
        targets=("tree:text.粗銷-1",),
        check=check("component_suppressed", count=">=1"),
        demo=(command("component_suppress", {"component_id": "comp2"}),),
    ),
    step(
        "config_recheck", "重新檢查干涉",
        """
再按一次 **干涉檢查**：粗銷被抑制了，面板顯示 **沒有發現干涉**，而且特徵管理員裡的 **粗銷-1** 變成灰色。
同一個組合件，換一個組態就有不同的結果，不需要另外存一份檔案。
""",
        clicks=("按 **干涉檢查**（或在已開的面板按 **重新檢查**）",),
        targets=("action:interference", "ui:feature_tree"),
        shot="after",
    ),
    step(
        "config_back", "切換回預設組態",
        """
在 **組態** 分頁的清單裡雙按 **預設**，就會切換回去：粗銷回來了，也再次出現干涉。
工程圖、材料明細表和質量屬性都跟著目前的組態算，所以做一個產品的不同規格時，組態很有用。
""",
        clicks=("在 **組態** 分頁的清單雙按 **預設**",),
        targets=("ui:task_pane",),
        check=check("asm_config_active", contains="預設"),
        demo=(command("asm_config_activate", {"name": "預設"}),),
    ),
    step(
        "save", "存檔",
        """
組合件裡所有的修改都會存進 `.shasm` 檔：結合的數值、組態、扣件和零組件的位置。按 Ctrl+S 存檔。
你已經學會用干涉檢查、間隙驗證、量測、質量屬性、智慧扣件和組態來檢查與管理組合件了。
""",
        clicks=("按 Ctrl+S 存檔",),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="夾具組合件"),),
    ),
)

LESSON = Lesson(
    id="assembly-tools",
    number=9,
    category="組合件",
    title="組合件工具",
    summary="用干涉檢查找出撞在一起的零件、驗證間隙、量測、算重量、用智慧扣件填孔，再用組態做出另一個版本。",
    minutes=30,
    kind="assembly",
    goal="能用干涉檢查、間隙驗證、量測、質量屬性、智慧扣件和組態檢查並管理一個組合件。",
    steps=STEPS,
    start=StartFile(_build, "從一個已經組好的夾具開始：粗銷會撞到底板、蓋板離底板太近"),
)
