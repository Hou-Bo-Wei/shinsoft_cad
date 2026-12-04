"""Lesson 6 「異型孔精靈、倒角與螺紋」: counterbored holes with the hole wizard, chamfer then fillet, a cosmetic thread, an appearance."""

from __future__ import annotations

from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.tutorials.model import Lesson, check, command, step, ui
from shincad.tutorials.startfiles import part_start

_TOP = {"filters": [{"type": "plane"}, {"side": "top"}]}
#: The top face of the block (z = 20); the boss has its own top at z = 34.
_BLOCK_TOP_SELECTOR = {"filters": [{"type": "plane"}, {"near": {"point": [0, 0, 20], "dist": 1}}]}
_BLOCK_TOP = {"kind": "face", "selector": _BLOCK_TOP_SELECTOR}
_BOSS_WALL = {"kind": "face", "selector": {"filters": [{"type": "cylinder"}, {"radius": {"min": 7.9, "max": 8.1}}]}}


def _edge(x: float, y: float, z: float, direction: list[int]) -> dict:
    return {"kind": "edge", "selector": {"filters": [{"direction": {"dir": direction}}], "pick": {"nearest": [x, y, z]}}}


_TOP_EDGES = [_edge(0, 25, 20, [1, 0, 0]), _edge(0, -25, 20, [1, 0, 0]), _edge(40, 0, 20, [0, 1, 0]), _edge(-40, 0, 20, [0, 1, 0])]
_VERTICAL_EDGES = [_edge(sx * 40, sy * 25, 8, [0, 0, 1]) for sx in (-1, 1) for sy in (-1, 1)]
#: Hole positions on the block top (u = world X, v = world Y; the origin is the middle of the block).
_HOLES = [[-30, -15], [30, -15], [-30, 15], [30, 15]]


def _build_block(session: Session) -> None:
    """A block 80 x 50 x 20 with a Ø16 x 14 boss in the middle of its top face."""
    part_id = session.document.parts[0].id

    def add(type_name: str, params: dict) -> str:
        result = session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params})
        if not result.ok:
            raise RuntimeError(result.message)
        return result.data["feature_id"]

    base = Sketch(SketchPlane.named("top"))
    base.add_rectangle(-40, -25, 40, 25)
    add("extrude", {"sketch": add("sketch", {"sketch": base.to_dict()}), "mode": "add", "end": "blind", "depth": 20})
    boss = Sketch(SketchPlane((0, 0, 20), (1, 0, 0), (0, 1, 0)))
    boss.add_circle_xy(0, 0, 8)
    boss_sketch = add("sketch", {"sketch": boss.to_dict(), "face_ref": {"kind": "face", "selector": _TOP}})
    add("extrude", {"sketch": boss_sketch, "mode": "add", "end": "blind", "depth": 14})


STEPS = (
    step(
        "welcome", "這一課要做什麼",
        """
這一塊 80 × 50 × 20 的底座中間有一根直徑 16 的圓柱。我們要在底座上打四個 M6 的柱孔、替邊緣加上倒角與圓角、替圓柱加上螺紋標註，最後換上顏色。
**異型孔精靈** 用規格（M6）一次決定孔徑、柱孔大小，不用自己畫草圖；**倒角** 與 **圓角** 處理銳利的邊；**裝飾螺紋** 只是標註，不改變形狀。
""",
        targets=("ui:feature_tree", "ui:viewport"),
        shot="before",
    ),
    step(
        "hole_open", "選頂面並打開異型孔精靈",
        """
先在圖形區點底座的 **頂面**（不是圓柱頂），再按 **異型孔精靈**。左邊的屬性管理員出現 **孔** 的欄位，**孔所在的面** 已經填好，圖形區的頂面變色。
孔會從這個面往實體內部鑽。
""",
        clicks=("在圖形區點底座的頂面", "按 **特徵** 分頁的 **異型孔精靈**"),
        tip="按指令後再點面也可以；選到圓柱頂時，先點一下別的地方取消再重選。",
        targets=("ui:viewport", "action:hole", "field:hole.face"),
        check=check("form_open", type="hole"),
        shot="after",
        demo=(
            ui("view", name="iso"),
            ui("select", face=_BLOCK_TOP_SELECTOR),
            ui("form_open", action="hole"),
            ui("form_set", values={"face": _BLOCK_TOP}),
        ),
    ),
    step(
        "hole_type", "孔類型選柱孔，規格 M6",
        """
**孔類型** 選 **柱孔**：孔口多一段較大的圓柱凹槽，讓螺絲頭可以沉進去。**規格** 選 M6，屬性管理員會自動帶入孔徑 6.6（M6 的間隙孔）和柱孔直徑、深度。
選錯規格也不用擔心，孔徑、柱孔直徑和深度都可以再手動改。
""",
        clicks=("在 **孔類型** 選 **柱孔**", "在 **規格** 選 M6"),
        targets=("field:hole.hole_type", "field:hole.size"),
        check=check("form_field", key="hole_type", value="counterbore"),
        demo=(ui("form_set", values={"hole_type": "counterbore", "size": "M6"}),),
    ),
    step(
        "hole_end", "終止條件：完全貫穿",
        """
**終止條件** 選 **完全貫穿**，孔一路鑽穿底座。如果選 **指定深度**，要再填 **孔深**，做出不通的盲孔。
貫穿孔的好處是不管之後底座改厚多少，孔都一定穿透。
""",
        clicks=("在 **終止條件** 選 **完全貫穿**",),
        targets=("field:hole.end",),
        check=check("form_field", key="end", value="through_all"),
        demo=(ui("form_set", values={"end": "through_all"}),),
    ),
    step(
        "hole_points", "指定四個孔的位置",
        """
**孔位置** 欄每一行是一個孔的 u, v 座標（面上的水平與垂直位置，原點是底座中心）。你可以直接在底座頂面上點四下放孔，也可以在欄位裡輸入座標做精確定位。
這裡輸入四行：`-30, -15`、`30, -15`、`-30, 15`、`30, 15`，四個孔分佈在圓柱的四周。
""",
        clicks=("在底座頂面點四個孔的大概位置", "或在 **孔位置** 欄輸入四行座標：-30, -15／30, -15／-30, 15／30, 15"),
        tip="座標單位是 mm；孔位置要在面的範圍內，而且避開圓柱。",
        targets=("field:hole.points", "ui:viewport"),
        check=check("form_field", key="points", count=4),
        shot="after",
        demo=(ui("form_set", values={"points": _HOLES}),),
    ),
    step(
        "hole_apply", "確定打孔",
        """
預覽會顯示四個柱孔。按 **確定**，特徵管理員多了一個 **孔1**，四個孔都在同一個特徵裡。
想改孔位置時，雙擊 **孔1**，在 **孔位置** 欄改座標就行，不用重畫草圖。
""",
        clicks=("按 **確定**",),
        targets=("ui:form_ok",),
        check=check("feature_exists", type="hole"),
        shot="after",
        demo=(ui("form_apply"), ui("view", name="iso")),
    ),
    step(
        "chamfer_edges", "倒角：選頂面的四條外緣",
        """
**倒角** 把邊削成斜面。按 **倒角**，依序點底座頂面外圍的四條邊（不是圓柱，也不是孔），選到的邊會出現在 **邊** 清單；**距離** 設成 2。
倒角的距離兩邊相等時，削出來是 45° 的斜面，適合需要「去除毛邊」的位置。
""",
        clicks=("按 **特徵** 分頁的 **倒角**（和 **圓角** 同一組，在 **▾** 裡）", "依序點底座頂面外圍的四條邊", "在 **距離 (mm)** 輸入 2"),
        tip="轉動視角可以看到後面的邊；點錯時再點一次取消選取。",
        targets=("action:chamfer", "field:chamfer.edges", "field:chamfer.distance"),
        check=check("form_field", key="edges", count=4),
        shot="after",
        demo=(
            ui("form_open", action="chamfer"),
            ui("form_set", values={"edges": _TOP_EDGES, "distance": 2}),
        ),
    ),
    step(
        "chamfer_apply", "確定倒角",
        """
按 **確定**，頂面四周多了一圈 2 mm 的斜面。
下一步要換成 **圓角** 處理四個直立的角；兩個指令在同一個群組，按鈕會記住你上次用的那一個。
""",
        clicks=("按 **確定**",),
        targets=("ui:form_ok",),
        check=check("feature_exists", type="chamfer"),
        shot="after",
        demo=(ui("form_apply"),),
    ),
    step(
        "fillet_switch", "換成圓角：選四條直立邊",
        """
倒角的按鈕現在顯示在群組上，按它右邊的 **▾** 選 **圓角**，**半徑** 輸入 4，依序點底座四個角落的直立邊。
倒角是平的斜面，圓角是圓弧；兩者目的相近，要看零件的用途選擇：圓角適合手會碰到的地方，倒角適合需要簡單加工的邊。
""",
        clicks=("按 **倒角** 右邊的 **▾**，選 **圓角**", "點底座四個角落的直立邊", "在 **圓角半徑 (mm)** 輸入 4"),
        targets=("action:fillet", "field:fillet.edges", "field:fillet.radius"),
        check=check("form_field", key="edges", count=4),
        shot="after",
        demo=(ui("form_open", action="fillet"), ui("form_set", values={"edges": _VERTICAL_EDGES, "radius": 4})),
    ),
    step(
        "fillet_apply", "確定圓角",
        """
按 **確定**。四個直立的角變圓，並且和剛才的倒角平順地接在一起。
特徵管理員依序記錄了 **孔1**、**倒角1**、**圓角1**，順序不同結果就可能不同，先倒角再圓角和先圓角再倒角做出來的轉角不一樣。
""",
        clicks=("按 **確定**",),
        targets=("ui:form_ok",),
        check=check("feature_exists", type="fillet"),
        shot="after",
        demo=(ui("form_apply"), ui("view", name="iso")),
    ),
    step(
        "thread_open", "裝飾螺紋：選圓柱",
        """
圓柱是一根要車螺紋的螺柱。切換到 **直接編輯** 分頁按 **裝飾螺紋**，點圓柱的側面，**規格** 選 M16（和圓柱直徑 16 相符），**螺紋長度** 輸入 10。
裝飾螺紋只是在模型上加註記（虛線圓和線），不改變實體，所以重建很快，工程圖也會依標準畫出螺紋。
""",
        clicks=("按 **直接編輯** 分頁的 **裝飾螺紋**", "點圓柱的側面", "**規格** 選 M16，**螺紋長度** 輸入 10"),
        tip="點不到圓柱側面時，旋轉視角讓它正對你。",
        targets=("tab:直接編輯", "action:threads.cosmetic", "field:cosmetic_thread.target"),
        check=check("form_field_set", key="target"),
        shot="after",
        demo=(
            ui("set_tab", name="直接編輯"),
            ui("form_open", action="threads.cosmetic"),
            ui("form_set", values={"target": _BOSS_WALL, "size": "M16", "end": "blind", "length": 10}),
        ),
    ),
    step(
        "thread_apply", "確定螺紋",
        """
按 **確定**，特徵管理員多了 **裝飾螺紋1**。圓柱側面出現螺紋的虛線標示。
如果孔是用 **攻牙孔** 類型打的，異型孔精靈也會自動加上裝飾螺紋，不需要另外加。
""",
        clicks=("按 **確定**",),
        targets=("ui:form_ok",),
        check=check("feature_exists", type="cosmetic_thread"),
        shot="after",
        demo=(ui("form_apply"), ui("set_tab", name="特徵")),
    ),
    step(
        "appearance", "外觀：換上顏色",
        """
切換到 **外觀** 分頁，按 **外觀**，在對話框裡選一個顏色再按 **確定**。外觀只改變顯示的顏色和光澤，不影響體積、質量或形狀。
沒有選任何面時，外觀會套用到整個零件；也可以先選面或本體，只改那一部分。
""",
        clicks=("按 **外觀** 分頁的 **外觀**", "選一個顏色", "按 **確定**"),
        tip="外觀對話框會擋住畫面，選好顏色按 **確定** 後就會關閉。",
        targets=("tab:外觀", "action:appearance.apply"),
        check=check("part_has_appearance"),
        shot="after",
        demo=(
            command("part_appearance_set", {"part_id": "${part_id}", "scope": "part", "appearance": {"color": "#c0392b"}}),
            ui("view", name="iso"),
        ),
    ),
    step(
        "save", "儲存檔案",
        """
最後存檔，檔名輸入「底座」。你學會了用規格打孔、用倒角和圓角處理邊、用裝飾螺紋標註螺紋，並用外觀替零件上色。
這些都是零件設計裡最常用的收尾動作。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="底座"),),
    ),
)

LESSON = Lesson(
    id="hole-chamfer-thread",
    number=6,
    category="零件",
    title="異型孔精靈、倒角與螺紋",
    summary="用異型孔精靈打四個 M6 柱孔，依序加倒角與圓角，替圓柱加上裝飾螺紋，最後換上外觀顏色。",
    minutes=25,
    kind="part",
    goal="學會用異型孔精靈指定孔類型、規格與位置，分辨倒角與圓角，加上裝飾螺紋，並設定外觀。",
    steps=STEPS,
    start=part_start(_build_block, "底座起點", "從一個已做好的底座開始：長方塊上有一根圓柱"),
)
