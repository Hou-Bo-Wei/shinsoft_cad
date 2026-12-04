"""Lesson 8 「進階結合與動作」: 角度結合與限制, 齒輪結合, 旋轉馬達, 動作研究關鍵影格, 爆炸視圖."""

from __future__ import annotations

from pathlib import Path

from shincad.tutorials.lessons._asm_parts import Cut, Disc, Rect, make_part, save_assembly_file
from shincad.tutorials.model import Lesson, StartFile, check, command, step, ui

#: Component ids of the start assembly (inserted in this order) and the face numbers of the parts (the part files are
#: built by ``_build``; ``tests/tutorials/test_tutorial_lesson08.py`` checks them).
_BASE, _BIG, _SMALL, _ARM = "comp1", "comp2", "comp3", "comp4"
_BASE_FRONT, _BASE_TOP = 0, 4
_BASE_POSTS = {_BIG: 6, _SMALL: 7, _ARM: 8}
_HOLE = {_BIG: 3, _SMALL: 3, _ARM: 6}
_GEAR_OUTER = 0
_ARM_FRONT = 0
_CLOSE_MATE = ui("close_panel", id="mate")
_CLOSE_EXPLODE = ui("close_panel", id="explode")


def _face(component: str, index: int) -> dict:
    return {"kind": "face", "component": component, "index": index}


def _build(folder: Path) -> Path:
    """The four part files and an assembly with every part already on its post (同軸心 + 重合)."""
    base = make_part(folder, "底座", Rect(-70, -30, 70, 30, 6), Disc(-40, 0, 4, 22), Disc(-10, 0, 4, 22), Disc(20, 0, 4, 22))
    big = make_part(folder, "大齒輪", Disc(0, 0, 20, 6), Cut(0, 0, 4.2))
    small = make_part(folder, "小齒輪", Disc(0, 0, 10, 6), Cut(0, 0, 4.2))
    arm = make_part(folder, "擺臂", Rect(-8, -6, 40, 6, 6), Cut(0, 0, 4.2))
    steps: list[tuple[str, dict]] = [("component_insert", {"path": str(base)})]
    for path, x in ((big, -40), (small, -10), (arm, 20)):
        steps.append(("component_insert", {"path": str(path), "position": [x, 0, 20]}))
    for component, post in _BASE_POSTS.items():
        steps.append(("mate_add", {"type": "concentric", "refs": [_face(component, _HOLE[component]), _face(_BASE, post)]}))
        steps.append((
            "mate_add",
            {"type": "coincident", "alignment": "aligned",
             "refs": [{"kind": "plane", "component": component, "name": "top"}, _face(_BASE, _BASE_TOP)]},
        ))
    return save_assembly_file(folder, "齒輪與擺臂", steps)


STEPS = (
    step(
        "welcome", "認識起始組合件",
        """
這一課從一個已經組好一半的組合件開始：**底座** 固定在原點，**大齒輪**、**小齒輪** 和 **擺臂** 各自套在底座的一根軸上，每一個都已經有 **同軸心** 和 **重合** 結合。
所以現在每個零組件都只剩一個自由度，就是繞自己的軸轉動，狀態列的 **自由度** 是 3。
這一課要替它們加上角度限制、齒輪連動、馬達，錄一段動作研究，最後做爆炸視圖。
""",
        targets=("ui:feature_tree", "ui:status_bar"),
        shot="before",
    ),
    step(
        "angle_mate", "角度結合：決定擺臂轉到幾度",
        """
**角度** 結合規定兩個面之間的夾角。點擺臂朝向你的長側面，再點底座朝向你的前側面，結合類型選 **角度**，角度輸入 30。
擺臂會繞著它的軸轉到和底座前面夾 30 度的位置。擺臂應該往底座後面轉；如果它往前轉，就勾選 **反向尺寸**。
""",
        clicks=("按 **組合件** 分頁的 **結合**，點擺臂朝向你的長側面", "點底座朝向你的前側面", "選 **角度**，輸入 30，需要的話勾選 **反向尺寸**，按 **✓**"),
        tip="角度結合會先把角度固定下來，所以擺臂現在動不了；下一步把它改成一段可以活動的範圍。",
        targets=("action:mate", "ui:viewport"),
        check=check("mate_exists", type="angle"),
        demo=(
            _CLOSE_MATE,
            command("mate_add", {"type": "angle", "value": 30, "flip": True, "refs": [_face(_ARM, _ARM_FRONT), _face(_BASE, _BASE_FRONT)]}),
        ),
    ),
    step(
        "angle_limits", "改成有範圍的限制角度",
        """
真正的擺臂不是固定在一個角度，而是在一段範圍內活動。在特徵管理員展開 **結合**，對剛才的角度結合按右鍵選 **編輯結合**，勾選 **範圍限制（最小～最大）**，最小填 0、最大填 90，按 **✓**。
這樣擺臂就可以在 0 到 90 度之間自由轉動，超過就會被擋住。
""",
        clicks=("在特徵管理員展開 **結合**，對角度結合按右鍵，選 **編輯結合**", "勾選 **範圍限制（最小～最大）**，**最小** 填 0、**最大** 填 90", "按 **✓**"),
        tip="距離結合也有同樣的範圍限制，可以做出會前後滑動一段距離的零件。",
        targets=("tree:text.結合", "ui:property_manager"),
        check=check("mate_limits", type="angle", min=0, max=90),
        demo=(_CLOSE_MATE, command("mate_edit", {"mate_id": "mate7", "min": 0, "max": 90})),
    ),
    step(
        "test_limit", "拖曳擺臂，試試限制",
        """
在 **擺臂** 上按住左鍵拖曳，它會繞著軸轉，轉到 90 度或回到 0 度就停住，再拉也拉不過去。
零組件被結合限制時，只能在剩下的自由度和範圍裡動；想要一個機構「只能做它該做的動作」，就是靠這樣的限制。
""",
        clicks=("在 **擺臂** 上按住滑鼠左鍵，順著它轉動的方向拖曳，一直拉到它停住",),
        targets=("ui:viewport", "ui:status_bar"),
        shot="after",
    ),
    step(
        "gear_mate", "齒輪結合：兩個齒輪連動",
        """
**齒輪** 結合讓兩個旋轉的零組件按固定比率一起轉。按 **結合**，點大齒輪的外圓周面，再點小齒輪的外圓周面，結合類型選 **齒輪**。
比率欄會自動填入兩個圓的半徑比 2:1，也就是大齒輪轉一圈，小齒輪轉兩圈；按 **✓** 確認。
""",
        clicks=("按 **結合**，點大齒輪的外圓周面", "點小齒輪的外圓周面", "選 **齒輪**，確認比率是 2，按 **✓**"),
        tip="兩個齒輪要轉同一個方向（內齒輪）時，勾選 **同向轉動（內齒輪）**；要做直線運動的齒條，改選 **齒條與小齒輪** 結合，用法一樣。",
        targets=("action:mate", "ui:viewport"),
        check=check("mate_exists", type="gear"),
        demo=(_CLOSE_MATE, command("mate_add", {"type": "gear", "refs": [_face(_BIG, _GEAR_OUTER), _face(_SMALL, _GEAR_OUTER)]})),
    ),
    step(
        "gear_test", "拖曳大齒輪",
        """
在 **大齒輪** 上按住左鍵拖曳它轉動，小齒輪會跟著反方向轉，而且轉得比較快，因為它比較小。
狀態列的 **自由度** 現在是 2：擺臂在範圍內轉的 1 個，加上兩個齒輪連動後合起來的 1 個。
""",
        clicks=("在 **大齒輪** 上按住滑鼠左鍵拖曳，看小齒輪怎麼轉",),
        targets=("ui:viewport", "ui:status_bar"),
        shot="after",
    ),
    step(
        "motor", "旋轉馬達：讓大齒輪自己轉",
        """
**旋轉馬達** 是一個虛擬的馬達，可以讓零組件按指定的速度轉。按 **旋轉馬達**，再點大齒輪的外圓周面，馬達就裝在大齒輪上，視窗下方會出現 **動作研究** 面板。
也可以先選好圓柱面再按 **旋轉馬達**，兩種順序都可以。
""",
        clicks=("按 **組合件** 分頁的 **旋轉馬達**", "點大齒輪的外圓周面"),
        targets=("action:motor", "ui:viewport"),
        check=check("motor_exists", kind="rotary"),
        demo=(command("motor_add", {"component_id": _BIG, "axis": {"kind": "face", "index": _GEAR_OUTER}, "speed": 60}), ui("open_panel", id="motion")),
    ),
    step(
        "motor_play", "播放馬達",
        """
在 **動作研究** 面板左邊的下拉選單選 **旋轉馬達1**，按 **播放**：大齒輪照馬達的速度轉，小齒輪跟著轉，擺臂不動。
**速度/秒** 可以改轉速，**速度曲線** 可以改成漸快或漸慢；面板右邊的下拉選單從 **單次** 改成 **循環**，就會一直轉下去。按 **停止** 回到起點。
""",
        clicks=("在 **動作研究** 面板左邊的下拉選單選 **旋轉馬達1**", "按 **播放**，看幾秒後按 **停止**"),
        targets=("ui:viewport",),
        shot="after",
    ),
    step(
        "key_first", "關鍵影格：記錄起點",
        """
**關鍵影格** 記錄零組件在某個時間點的位置，播放時程式會自動算出兩個關鍵影格之間的動作。在 **動作研究** 面板左邊的下拉選單選 **關鍵影格時間軸**，擺臂維持現在的位置，按時間軸右邊第一個按鈕 **加入關鍵影格**（游標停上去會有提示），這就是 0 秒的起點。
""",
        clicks=("在 **動作研究** 面板左邊的下拉選單選 **關鍵影格時間軸**", "按時間軸右邊第一個按鈕 **加入關鍵影格**"),
        tip="沒有選取零組件時，關鍵影格會記錄所有零組件的位置。",
        targets=("ui:viewport",),
        check=check("motion_key_count", count=">=1"),
        demo=(ui("open_panel", id="motion"), command("motion_key_add", {"time": 0})),
    ),
    step(
        "key_second", "關鍵影格：記錄終點",
        """
在擺臂上按住左鍵把它拖到另一個角度，例如最大範圍的附近，再按一次 **加入關鍵影格**。第二個關鍵影格會排在上一個之後 1 秒，時間軸上多一個菱形。
選取這個菱形後，在 **時間** 欄把它改成 3，再按 Enter，動作就會變成 3 秒內從起點擺到終點。
""",
        clicks=("在 **擺臂** 上拖曳，把它轉到另一個角度", "按 **加入關鍵影格**", "點時間軸上新的菱形，在 **時間** 欄輸入 3，按 Enter"),
        targets=("ui:viewport",),
        check=check("motion_key_count", count=">=2"),
        demo=(command("component_move", {"component_id": _ARM, "position": [20, 0, 6], "rotation": [0, 0, 80]}), command("motion_key_add", {"time": 3})),
    ),
    step(
        "key_play", "播放動作研究",
        """
按 **播放**，擺臂就從起點慢慢擺到終點。**插值** 選 **平順（漸入漸出）** 可以讓開頭和結尾比較柔和；右邊的下拉選單從 **單次** 改成 **往復**，擺臂會來回擺動。
面板最右邊的 **匯出動畫** 按鈕可以把這段動作存成一連串 PNG 圖片或 GIF，用來做簡報。
""",
        clicks=("按 **播放**，看擺臂擺動", "把右邊的下拉選單改成 **往復**，再按 **播放**"),
        targets=("ui:viewport",),
        shot="after",
    ),
    step(
        "explode_open", "爆炸視圖：開啟",
        """
**爆炸視圖** 把零件沿著方向拉開，用來說明怎麼組裝。按 **爆炸視圖**，左邊換成它的屬性管理員：一次選幾個零組件，指定方向和距離，按 **新增步驟**，就是一個爆炸步驟。
""",
        clicks=("按 **組合件** 分頁的 **爆炸視圖**",),
        targets=("action:explode", "ui:property_manager"),
        check=check("panel_open", id="explode"),
        demo=(ui("open_panel", id="explode"),),
        shot="after",
    ),
    step(
        "explode_gears", "第一步：兩個齒輪往上拉開",
        """
在圖形區點大齒輪，再點小齒輪（不需要 Ctrl），**爆炸方向** 保持 **Z 軸**，**爆炸距離** 輸入 40，按 **新增步驟**。
兩個齒輪會一起沿 Z 軸往上移動 40 mm，從軸上拉開。
""",
        clicks=("點大齒輪，再點小齒輪", "**爆炸方向** 選 **Z 軸**，**爆炸距離** 輸入 40", "按 **新增步驟**"),
        tip="勾選 **自動間隔零組件**，選了好幾個零組件時它們會依序再多隔一段距離。",
        targets=("ui:property_manager", "ui:viewport"),
        check=check("explode_step_count", count=">=1"),
        demo=(_CLOSE_EXPLODE, command("explode_step_add", {"components": [_BIG, _SMALL], "direction": {"axis": "z"}, "distance": 40})),
    ),
    step(
        "explode_arm", "第二步：擺臂拉得更高",
        """
再點擺臂，**爆炸距離** 輸入 70，按 **新增步驟**。擺臂會往上移動 70 mm，比齒輪更高，不會擋住下面的零件。
步驟的順序就是組裝的順序，可以用 **上移**、**下移** 調整，按 **✓** 完成。
""",
        clicks=("點擺臂", "**爆炸距離** 輸入 70，按 **新增步驟**", "按 **✓**"),
        targets=("ui:property_manager", "ui:confirmation_corner"),
        check=check("explode_step_count", count=">=2"),
        demo=(_CLOSE_EXPLODE, command("explode_step_add", {"components": [_ARM], "direction": {"axis": "z"}, "distance": 70})),
    ),
    step(
        "collapse", "解除爆炸",
        """
做好的爆炸視圖可以隨時開關。在 **組合件** 分頁按 **爆炸視圖** 旁的 **▾**，選 **解除爆炸**（解除之後這個項目改叫 **爆炸**），零組件就回到組合好的位置；也可以在特徵管理員的爆炸視圖上按右鍵。
解除爆炸不會刪掉步驟，只是暫時收起來。
""",
        clicks=("按 **爆炸視圖** 旁的 **▾**，選 **解除爆炸**",),
        tip="選 **動畫解除爆炸** 會用動畫收合，簡報時很好用。",
        targets=("action:explode_toggle", "action:explode"),
        check=check("exploded", state=False),
        demo=(command("explode_toggle", {"exploded": False}),),
    ),
    step(
        "explode_again", "再爆炸一次並存檔",
        """
再選一次 **爆炸**，零件按步驟的順序拉開。確認之後按 Ctrl+S 存檔，爆炸視圖、馬達、關鍵影格和結合都會存在組合件檔裡。
你已經學會角度限制、齒輪結合、馬達、動作研究和爆炸視圖了。
""",
        clicks=("按 **爆炸視圖** 旁的 **▾**，選 **爆炸**", "按 Ctrl+S 存檔"),
        targets=("action:explode_toggle", "action:save"),
        check=check("document_saved"),
        demo=(command("explode_toggle", {"exploded": True}), ui("save", name="齒輪與擺臂")),
    ),
)

LESSON = Lesson(
    id="advanced-mates",
    number=8,
    category="組合件",
    title="進階結合與動作",
    summary="替擺臂加上角度限制、讓兩個齒輪連動、裝旋轉馬達、用關鍵影格錄動作研究，最後做爆炸視圖。",
    minutes=30,
    kind="assembly",
    goal="能用角度限制、齒輪結合、旋轉馬達和關鍵影格做出簡單的機構動作，並建立爆炸視圖。",
    steps=STEPS,
    start=StartFile(_build, "從一個已經把齒輪和擺臂套在軸上的組合件開始"),
)
