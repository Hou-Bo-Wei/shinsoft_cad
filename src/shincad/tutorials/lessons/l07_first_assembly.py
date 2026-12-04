"""Lesson 7 「第一個組合件」: insert parts, mate them (重合, 同軸心, 距離), drag and rotate free parts, read the 自由度."""

from __future__ import annotations

from pathlib import Path

from shincad.tutorials.lessons._asm_parts import Cut, Disc, Rect, make_part, save_assembly_file
from shincad.tutorials.model import Lesson, StartFile, check, command, step, ui

#: Face numbers of the lesson's parts (the part files are built by ``_build`` below; ``tests/tutorials`` checks them).
_PLATE_FRONT, _PLATE_RIGHT, _PLATE_TOP, _PLATE_HOLE = 0, 2, 4, 6
_PIN_SHANK = 3
_COVER_FRONT, _COVER_RIGHT = 0, 1


def _build(folder: Path) -> Path:
    """The three part files and an empty assembly to start from."""
    make_part(folder, "底板", Rect(-40, -30, 40, 30, 10), Cut(-25, 0, 5), material="鋁合金 6061")
    make_part(folder, "插銷", Disc(0, 0, 8, 4), Disc(0, 0, 4.8, 22, down=True), material="鋼 AISI 1020")
    make_part(folder, "蓋板", Rect(-15, -15, 15, 15, 8), material="鋁合金 6061")
    return save_assembly_file(folder, "第一個組合件")


def _face(component: str, index: int) -> dict:
    return {"kind": "face", "component": component, "index": index}


def _plane(component: str, name: str = "top") -> dict:
    return {"kind": "plane", "component": component, "name": name}


_CLOSE_MATE = ui("close_panel", id="mate")

STEPS = (
    step(
        "welcome", "認識組合件視窗",
        """
**組合件** 把好幾個零件放在一起，並用 **結合** 規定它們彼此的位置關係。這一課要把一塊 **底板**、一支 **插銷** 和一塊 **蓋板** 組起來。
上方 **組合件** 分頁有 **插入零組件** 和 **結合**；左邊的特徵管理員會列出每個零組件和它的結合；視窗右下角的狀態列會顯示 **自由度**，也就是零組件還能怎麼動。
三個零件檔都已經放在課程資料夾裡，等一下插入時對話框會直接開在那裡。
""",
        targets=("ui:command_manager", "ui:feature_tree", "ui:status_bar"),
        shot="before",
    ),
    step(
        "insert_base", "插入第一個零組件：底板",
        """
組合件裡的第一個零組件通常是其他零件都要靠它定位的基礎件。按 **插入零組件**，在對話框選 **底板.shcad**。
第一個零組件會自動放在組合件的原點並 **固定**，固定就是它不會被拖動、也不會被結合推走，後面所有零組件都以它為基準。
""",
        clicks=("按 **組合件** 分頁的 **插入零組件**", "在對話框選 **底板.shcad**，按 **開啟**"),
        tip="對話框會直接開在課程資料夾；底板放好後，特徵管理員會出現 **(f) 底板-1**，(f) 就是固定。",
        targets=("action:insert", "ui:feature_tree"),
        check=check("component_count", count=">=1"),
        demo=(command("component_insert", {"path": "{workdir}/底板.shcad"}),),
    ),
    step(
        "insert_pin", "插入第二個零組件：插銷（跟著游標放）",
        """
從第二個零組件開始，選好檔案後零件會以半透明的樣子跟著游標，你可以先看清楚位置再決定放哪裡。
在圖形區空白處點一下就放下；先不要放在底板上，放在旁邊的空位就好，因為接下來要用結合把它移到正確位置。按 Esc 可以取消這次插入。
""",
        clicks=("按 **插入零組件**，選 **插銷.shcad**", "移動游標到底板旁邊的空白處", "按一下滑鼠左鍵放下"),
        tip="放下之後零件是 **浮動** 的，特徵管理員顯示 **(-)**；位置不用準，結合會把它移到對的地方。零件跑出畫面時按 F（**縮放至適當大小**）。",
        targets=("action:insert", "ui:viewport"),
        check=check("component_count", count=">=2"),
        demo=(command("component_insert", {"path": "{workdir}/插銷.shcad", "position": [70, 0, 40]}), ui("fit_view")),
    ),
    step(
        "insert_cover", "插入第三個零組件：蓋板",
        """
用同樣的方法再插入 **蓋板.shcad**，放在底板前面的空位。三個零組件都放好後，特徵管理員的每一列都是一個零組件，名稱是「檔名-編號」。
同一個零件可以插入很多次，編號會自動加一。
""",
        clicks=("按 **插入零組件**，選 **蓋板.shcad**", "在底板前方的空白處按一下放下"),
        targets=("action:insert", "ui:viewport"),
        check=check("component_count", count=">=3"),
        demo=(command("component_insert", {"path": "{workdir}/蓋板.shcad", "position": [0, -70, 30]}), ui("fit_view")),
    ),
    step(
        "fixed_floating", "固定與浮動",
        """
看特徵管理員：**底板-1** 前面是 **(f)**，表示固定；**插銷-1** 和 **蓋板-1** 前面是 **(-)**，表示 **浮動**，還沒有被完全限制。
浮動的零組件有六個自由度（沿 X、Y、Z 平移和繞三軸旋轉），狀態列的 **自由度** 就是所有浮動零組件剩下的自由度總和。
結合的目標，就是把自由度一個一個減掉，直到零組件只剩下你想要它動的方式。
""",
        targets=("tree:text.底板-1", "ui:status_bar"),
        tip="在底板-1 上按右鍵可以選 **浮動**，反過來在浮動零組件上選 **固定**；一個組合件至少要有一個固定的零組件。",
    ),
    step(
        "drag_move", "用滑鼠把零組件拉過來",
        """
浮動的零組件可以直接用滑鼠拖：在 **插銷** 上按住左鍵拖曳，它就會跟著游標移動；這是 **移動零組件** 工具，預設就是開著的。
拖曳不是結合，只是暫時擺位置；被結合限制的方向拖不動，只能在剩下的自由度內動。
試著把插銷拖到底板上方、孔的附近，等一下結合會更容易看清楚。
""",
        clicks=("在 **插銷** 上按住滑鼠左鍵，拖到底板的孔附近放開",),
        tip="底板是固定的，拖不動；若拖曳時整個畫面在轉，表示滑鼠不在零組件上。",
        targets=("ui:viewport",),
        shot="after",
    ),
    step(
        "drag_rotate", "右鍵拖曳旋轉零組件、右鍵選單",
        """
在浮動零組件上按住 **右鍵** 拖曳，是把這個零組件轉向；在空白處按住右鍵拖曳則是旋轉整個視角。
如果按右鍵之後沒有拖曳，會在零組件上跳出選單：**固定／浮動**、**隱藏**、**變更透明度**、**抑制**、**編輯零件**、**刪除**…跟特徵管理員裡按右鍵是同一個選單。
這些操作都可以用 Ctrl+Z 復原。
""",
        clicks=("在 **蓋板** 上按住滑鼠右鍵拖曳，看它轉向", "在 **蓋板** 上單按右鍵，看選單，再按 Esc 關掉選單"),
        tip="想把右鍵拖曳改成旋轉視角，到 **工具** → **選項** → **檢視** 改 **組合件右鍵拖曳**。",
        targets=("ui:viewport", "tree:text.蓋板-1"),
        shot="after",
    ),
    step(
        "open_mate", "開啟結合",
        """
按 **組合件** 分頁的 **結合**，左邊會換成結合的屬性管理員。你可以先按 **結合** 再選要結合的東西，也可以先選好再按 **結合**，兩種順序都可以。
接下來每次選兩個實體（面、邊、頂點、基準面或原點），程式會依你選的種類建議結合類型，零件會先滑到位置讓你預覽。
""",
        clicks=("按 **組合件** 分頁的 **結合**",),
        targets=("action:mate", "ui:property_manager"),
        check=check("panel_open", id="mate"),
        demo=(ui("open_panel", id="mate"),),
        shot="after",
    ),
    step(
        "mate_axis", "同軸心：讓插銷對準孔",
        """
先讓插銷的軸線和孔的軸線重疊。點底板上孔的內壁，再點插銷細的那一段圓柱面，不需要按 Ctrl；兩個選好之後，結合類型會自動選 **同軸心**。
插銷會用動畫滑到孔的位置，這是預覽：按右上角的綠色 **✓**（或 Enter）確認，按紅色 **✗**（或 Esc）取消，插銷會精確回到原來的地方。
""",
        clicks=("點底板孔的內壁", "點插銷細的圓柱面", "確認類型是 **同軸心**，按 **✓**"),
        tip="孔的內壁不好點時，改點孔的圓形邊也行；第三次點選會取代前一個，點錯了再點一次已選的就能取消。",
        targets=("ui:viewport", "ui:confirmation_corner"),
        check=check("mate_exists", type="concentric"),
        demo=(_CLOSE_MATE, command("mate_add", {"type": "concentric", "refs": [_face("comp2", _PIN_SHANK), _face("comp1", _PLATE_HOLE)]})),
    ),
    step(
        "mate_seat", "重合：讓插銷坐在板子上",
        """
插銷的頭要貼在底板的上表面。因為插銷頭的底面藏在頭的下面不好點，我們改用基準面：在特徵管理員展開 **插銷-1**，點它的 **上視基準面**，剛好就是插銷頭貼板子的那個面。
再點底板的上表面，類型選 **重合**，按 **✓**。
""",
        clicks=("在特徵管理員展開 **插銷-1**，點 **上視基準面**", "點底板的上表面", "確認類型是 **重合**，按 **✓**"),
        tip="零組件的基準面和原點都能拿來結合，看不到底面時就用這個方法；結合表單開著時，特徵樹會縮成圖形區左上角的小樹。",
        targets=("tree:text.插銷-1", "ui:viewport"),
        check=check("mate_exists", type="coincident"),
        demo=(_CLOSE_MATE, command("mate_add", {"type": "coincident", "refs": [_plane("comp2"), _face("comp1", _PLATE_TOP)]})),
    ),
    step(
        "dof_pin", "看自由度：插銷還能轉",
        """
插銷現在已經插進孔裡、坐在板上，看狀態列的 **自由度**：剩下的是蓋板的 6 個加上插銷的 1 個。插銷這 1 個自由度是繞著孔軸線轉動，這跟真的插銷一樣。
試著在插銷上按住左鍵拖曳：它只會在原地自轉，不會離開孔。
""",
        clicks=("在 **插銷** 上按住滑鼠左鍵拖曳，看它只會自轉",),
        targets=("ui:status_bar", "ui:viewport"),
        shot="after",
    ),
    step(
        "cover_seat", "重合：蓋板放在底板上",
        """
蓋板也用同樣的方法定位：先讓蓋板的底面貼在底板的上表面。在特徵管理員展開 **蓋板-1**，點它的 **上視基準面**，再點底板的上表面，類型 **重合**。
這個結合會擋住蓋板上下移動和歪斜，剩下 3 個自由度：在板子上前後左右滑動，和繞垂直軸轉動。
""",
        clicks=("按 **結合**，在特徵管理員展開 **蓋板-1**，點 **上視基準面**", "點底板的上表面，按 **✓**"),
        targets=("action:mate", "tree:text.蓋板-1"),
        check=check("mate_exists", type="coincident", count=">=2"),
        demo=(_CLOSE_MATE, command("mate_add", {"type": "coincident", "refs": [_plane("comp3"), _face("comp1", _PLATE_TOP)]})),
    ),
    step(
        "cover_x", "距離：蓋板右側離底板右邊 5 mm",
        """
**距離** 結合讓兩個平行的面保持固定間距。點蓋板的右側面，再點底板的右側面，在 **結合類型** 選 **距離**，**距離** 欄輸入 5，按 Enter。
蓋板會往右滑到離底板右邊 5 mm 的地方。如果方向不對，勾選 **反轉尺寸方向**。
""",
        clicks=("按 **結合**，點蓋板的右側面", "點底板的右側面", "選 **距離**，在 **距離** 欄輸入 5，按 **✓**"),
        tip="距離結合可以勾 **範圍限制（最小～最大）**，讓兩個面只能在一段距離內活動。",
        targets=("action:mate", "ui:viewport"),
        check=check("mate_value", type="distance", value=5),
        demo=(
            _CLOSE_MATE,
            command("mate_add", {"type": "distance", "value": 5, "refs": [_face("comp3", _COVER_RIGHT), _face("comp1", _PLATE_RIGHT)]}),
        ),
    ),
    step(
        "cover_y", "距離：蓋板前面離底板前面 15 mm",
        """
再用一個 **距離** 結合固定另一個方向：點蓋板的前面，再點底板的前面，距離輸入 15，按 **✓**。
兩個互相垂直的距離加上先前的重合，蓋板的位置和方向就全部決定了，不會再有任何自由度。
""",
        clicks=("按 **結合**，點蓋板的前面（朝向你的那一面）", "點底板的前面", "選 **距離**，輸入 15，按 **✓**"),
        targets=("action:mate", "ui:viewport"),
        check=check("mate_value", type="distance", value=15),
        demo=(
            _CLOSE_MATE,
            command("mate_add", {"type": "distance", "value": 15, "refs": [_face("comp3", _COVER_FRONT), _face("comp1", _PLATE_FRONT)]}),
        ),
    ),
    step(
        "check_result", "檢查結果",
        """
看狀態列：**自由度：1**，只剩插銷自轉那一個。在蓋板上按住左鍵拖曳，它動都不動，狀態列會告訴你這個零組件被結合完全限制了。
特徵管理員的 **結合** 資料夾裡列出剛才做的所有結合，在結合上按右鍵可以編輯、抑制或刪除，改距離也在那裡改。
""",
        clicks=("在 **蓋板** 上拖曳，確認拖不動", "在特徵管理員展開 **結合**，看五個結合"),
        targets=("ui:status_bar", "tree:text.結合"),
        shot="after",
    ),
    step(
        "save", "存檔",
        """
組合件檔 `.shasm` 只記住每個零組件的檔案位置和結合，零件本身還在原來的 `.shcad` 檔裡；所以改了零件檔，組合件會跟著更新。
按 Ctrl+S 存檔（也可以按 **檔案** → **儲存**）。你已經學會插入零組件、跟著游標放置、重合、同軸心、距離和看自由度了。
""",
        clicks=("按 Ctrl+S 存檔",),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="第一個組合件"),),
    ),
)

LESSON = Lesson(
    id="first-assembly",
    number=7,
    category="組合件",
    title="第一個組合件",
    summary="把底板、插銷和蓋板組起來：插入零組件、重合、同軸心、距離，學會看自由度和用滑鼠移動零件。",
    minutes=25,
    kind="assembly",
    goal="能把幾個零件插入組合件，用重合、同軸心、距離把它們定位，並看懂自由度。",
    steps=STEPS,
    start=StartFile(_build, "從一個空的組合件開始，底板、插銷、蓋板三個零件檔放在課程資料夾"),
)
