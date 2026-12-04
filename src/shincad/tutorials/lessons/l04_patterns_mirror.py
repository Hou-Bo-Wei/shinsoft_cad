"""Lesson 4 「複製排列與鏡射」: a flange with a bolt circle (環狀複製排列), a row of holes in its tab (直線複製排列) and a mirrored tab."""

from __future__ import annotations

from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.tutorials.model import Lesson, check, step, ui
from shincad.tutorials.startfiles import part_start

_TOP_FACE = {"filters": [{"type": "plane"}, {"side": "top"}]}
#: The bore of the flange (the only cylinder of radius 10): the axis the bolt holes turn around.
_BORE = {"kind": "face", "selector": {"filters": [{"type": "cylinder"}, {"radius": {"min": 9.0, "max": 11.0}}]}}


def _build_flange(session: Session) -> None:
    """Disc Ø80 x 8 with a Ø20 bore and a 28 x 24 tab on the +X side (34 ≤ x ≤ 62)."""

    part_id = session.document.parts[0].id

    def sketch(fill) -> str:  # type: ignore[no-untyped-def]
        drawing = Sketch(SketchPlane.named("top"))
        fill(drawing)
        result = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": drawing.to_dict()}})
        if not result.ok:
            raise RuntimeError(result.message)
        return result.data["feature_id"]

    def extrude(sketch_id: str, mode: str, **more) -> None:  # type: ignore[no-untyped-def]
        params = {"sketch": sketch_id, "mode": mode, "end": "blind", "depth": 8, **more}
        result = session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": params})
        if not result.ok:
            raise RuntimeError(result.message)

    extrude(sketch(lambda s: s.add_circle_xy(0, 0, 40)), "add")
    extrude(sketch(lambda s: s.add_circle_xy(0, 0, 10)), "cut", end="through_all")
    extrude(sketch(lambda s: s.add_rectangle(34, -12, 62, 12)), "add")


STEPS = (
    step(
        "welcome", "這一課要做什麼",
        """
這個法蘭是一個直徑 80 的圓盤，中間有直徑 20 的孔，右邊有一個凸耳。我們要在圓盤上做一圈螺栓孔、在凸耳上做一排小孔，最後把凸耳連同小孔鏡射到另一邊。
一個一個畫相同的孔很費工，而且修改時要改很多次。**複製排列** 只要做一次特徵，就能依規則重複；**鏡射** 則把特徵翻到平面的另一側。
""",
        targets=("ui:feature_tree", "ui:viewport"),
        shot="before",
    ),
    step(
        "face_sketch", "在頂面開始草圖",
        """
先畫第一個螺栓孔。直接點法蘭的 **頂面**（面會變色），再按 **草圖**，草圖就畫在這個面上。
這個面也包含凸耳的頂面，因為它們在同一個高度，是同一個平面。
""",
        clicks=("在圖形區點法蘭的頂面", "按 **草圖** 分頁的 **草圖**"),
        tip="用滾輪放大、按住中鍵旋轉，比較容易點到頂面。",
        targets=("ui:viewport", "action:sketch"),
        check=check("sketch_open", plane="face"),
        demo=(ui("view", name="iso"), ui("select", face=_TOP_FACE), ui("sketch_begin", face=_TOP_FACE)),
    ),
    step(
        "bolt_circle", "畫螺栓孔並定位",
        """
用 **圓** 在離中心大約 28 的地方畫一個小圓，**智慧型尺寸** 標註直徑 6，再標註圓心到原點的水平距離 28。最後選取圓心與原點，在屬性管理員按 **水平**，讓圓心落在 X 軸上。
孔位完全定義後，之後複製排列出的孔才會準確地分佈在同一個圓周上。
""",
        clicks=(
            "按 **圓**，在原點右邊點圓心，往外拖後再點一下", "按 **智慧型尺寸**，點圓周，輸入 6", "點原點再點圓心，往上放置尺寸，輸入 28",
            "按住 Ctrl 選取圓心與原點，按屬性管理員的 **水平**",
        ),
        targets=("action:sketch.circle", "action:sketch.dimension", "ui:viewport"),
        check=check("sketch_fully_defined"),
        shot="after",
        demo=(
            ui("sketch_add", entity="circle", center=[28, 0], radius=4),
            ui("sketch_dimension", type="diameter", circle=0, value=6),
            ui("sketch_dimension", type="hdistance", points=["origin", "circle:0.center"], value=28),
            ui("sketch_relation", type="horizontal", entities=["origin", "circle:0.center"]),
            ui("view", name="fit"),
        ),
    ),
    step(
        "bolt_cut", "結束草圖並除料切穿",
        """
按右上角的 **✓** 結束草圖，再按 **伸長除料**，**終止條件** 選 **完全貫穿**，按 **確定**。法蘭上多了一個 Ø6 的孔。
這個孔就是「種子」特徵：下一步要把它複製排列成一圈。
""",
        clicks=("按圖形區右上角的 **✓**", "按 **特徵** 分頁的 **伸長除料**", "在 **終止條件** 選 **完全貫穿**", "按 **確定**"),
        targets=("ui:confirmation_corner", "action:extrude_cut", "field:extrude.end"),
        check=check("feature_exists", type="extrude", mode="cut", count=2),
        shot="after",
        demo=(
            ui("sketch_exit"),
            ui("form_open", action="extrude_cut"),
            ui("form_set", values={"end": "through_all"}),
            ui("form_apply"),
            ui("view", name="iso"),
        ),
    ),
    step(
        "circular_open", "環狀複製排列：選要複製的特徵",
        """
按 **環狀複製排列**（和 **直線複製排列** 在同一個下拉裡），在 **要複製排列的特徵** 欄選取剛做的孔：在特徵管理員點最後一個 **伸長除料**。
複製排列的對象是「特徵」而不是草圖，所以要選特徵管理員裡的伸長除料，不是它的草圖。
""",
        clicks=("按 **特徵** 分頁的 **環狀複製排列**", "點 **要複製排列的特徵** 欄", "在特徵管理員點最後一個 **伸長除料**"),
        targets=("action:circular_pattern", "field:circular_pattern.features", "tree:feature.extrude"),
        check=check("form_field", key="features", count=1),
        shot="after",
        demo=(ui("form_open", action="circular_pattern"), ui("form_set", values={"features": ["${extrude_4}"]})),
    ),
    step(
        "circular_axis", "選旋轉軸",
        """
**旋轉軸** 是孔要繞著轉的軸。點一下 **旋轉軸** 欄，再點圖形區中間 Ø20 孔的圓柱面（孔的內壁），軸就是這個圓柱的中心線。
也可以選直線邊或基準軸；選圓柱面最方便，因為孔的中心就是法蘭的中心。
""",
        clicks=("點 **旋轉軸** 欄", "在圖形區點中間大孔的內壁（圓柱面）"),
        tip="孔壁在模型內側，轉到看得見孔再點；點錯時再點一次取消。",
        targets=("field:circular_pattern.axis", "ui:viewport"),
        check=check("form_field_set", key="axis"),
        demo=(ui("form_set", values={"axis": _BORE}),),
    ),
    step(
        "circular_apply", "設定個數 8 並確定",
        """
**實例數（含原件）** 填 8：原本的孔加 7 個副本，總共 8 個，**角度** 保持 360° 並且 **等距**，每個孔相隔 45°。
預覽會顯示一圈孔；按 **確定**。之後想改成 6 個孔，只要雙擊 **環狀複製排列1** 改個數，不用重畫。
""",
        clicks=("在 **實例數（含原件）** 輸入 8", "確認 **角度** 是 360 並勾選 **等距**", "按 **確定**"),
        targets=("field:circular_pattern.count", "ui:form_ok"),
        check=check("feature_param", type="circular_pattern", key="count", value=8),
        shot="after",
        demo=(ui("form_set", values={"count": 8}), ui("form_apply"), ui("view", name="iso")),
    ),
    step(
        "tab_sketch", "在凸耳頂面開始草圖",
        """
接著處理右邊的凸耳。再點一次頂面，按 **草圖**，我們要在凸耳上畫一個更小的孔，準備做成一排。
""",
        clicks=("在圖形區點頂面", "按 **草圖** 分頁的 **草圖**"),
        targets=("ui:viewport", "action:sketch"),
        check=check("sketch_open", plane="face"),
        demo=(ui("select", face=_TOP_FACE), ui("sketch_begin", face=_TOP_FACE)),
    ),
    step(
        "tab_hole", "畫 Ø4 的小孔",
        """
在凸耳的左端畫一個圓：直徑 4、圓心離原點水平 41，並讓圓心落在 X 軸上（和剛才的作法相同）。
這個孔位置靠近凸耳與圓盤相接的地方，往右排出去剛好落在凸耳上。
""",
        clicks=("按 **圓**，在凸耳左端畫一個圓", "**智慧型尺寸** 標註直徑 4 與圓心離原點的水平距離 41", "選取圓心與原點，按 **水平**"),
        targets=("action:sketch.circle", "action:sketch.dimension", "ui:viewport"),
        check=check("sketch_fully_defined"),
        shot="after",
        demo=(
            ui("sketch_add", entity="circle", center=[41, 0], radius=3),
            ui("sketch_dimension", type="diameter", circle=0, value=4),
            ui("sketch_dimension", type="hdistance", points=["origin", "circle:0.center"], value=41),
            ui("sketch_relation", type="horizontal", entities=["origin", "circle:0.center"]),
            ui("view", name="fit"),
        ),
    ),
    step(
        "tab_cut", "結束草圖並除料切穿",
        """
按 **✓**，再用 **伸長除料** 的 **完全貫穿** 切出這個小孔。
特徵管理員現在有第三個伸長除料；等一下複製排列要選的就是它。
""",
        clicks=("按圖形區右上角的 **✓**", "按 **伸長除料**，**終止條件** 選 **完全貫穿**，按 **確定**"),
        targets=("ui:confirmation_corner", "action:extrude_cut"),
        check=check("feature_exists", type="extrude", mode="cut", count=3),
        shot="after",
        demo=(
            ui("sketch_exit"),
            ui("form_open", action="extrude_cut"),
            ui("form_set", values={"end": "through_all"}),
            ui("form_apply"),
            ui("view", name="iso"),
        ),
    ),
    step(
        "linear_open", "直線複製排列：選特徵",
        """
按 **直線複製排列**，在 **要複製排列的特徵** 欄選取剛做的小孔（最後一個 **伸長除料**）。
**直線複製排列** 沿一條方向重複特徵：只要說明方向、間距和個數，不需要自己算每個孔的位置。
""",
        clicks=("按 **特徵** 分頁 **複製排列** 下拉裡的 **直線複製排列**", "在特徵管理員點最後一個 **伸長除料**"),
        targets=("action:linear_pattern", "field:linear_pattern.features", "tree:feature.extrude"),
        check=check("form_field", key="features", count=1),
        shot="after",
        demo=(ui("form_open", action="linear_pattern"), ui("form_set", values={"features": ["${extrude_5}"]})),
    ),
    step(
        "linear_apply", "方向 X、間距 8、共 3 個",
        """
**方向 1** 是複製排列的方向：點一個和 X 平行的邊，或點 **右視基準面**，它的法線方向就是 X。**間距** 填 8，**實例數** 填 3，小孔就會從左往右排成 3 個。
預覽確認後按 **確定**。方向反了時（孔跑到圓盤裡）勾選 **反轉方向 1**。
""",
        clicks=("點 **方向 1** 欄，再點 **右視基準面**", "**間距** 輸入 8，**實例數** 輸入 3", "按 **確定**"),
        tip="如果孔排到凸耳外面，勾 **反轉方向 1**。",
        targets=("field:linear_pattern.direction", "field:linear_pattern.spacing", "field:linear_pattern.count"),
        check=check("feature_exists", type="linear_pattern"),
        shot="after",
        demo=(
            ui("form_set", values={"direction": {"kind": "datum", "name": "right"}, "spacing": 8, "count": 3}),
            ui("form_apply"),
            ui("view", name="iso"),
        ),
    ),
    step(
        "mirror_open", "鏡射：選要鏡射的特徵",
        """
最後把凸耳連同小孔鏡射到另一邊。按 **鏡射**，在 **要複製排列的特徵** 欄依序選取三個特徵：做出凸耳的 **伸長填料**（第三個）、小孔的 **伸長除料**、以及 **直線複製排列1**。
鏡射可以一次帶走好幾個特徵；只要它們的順序在鏡射之前，結果都會一起翻到另一側。
""",
        clicks=("按 **特徵** 分頁 **複製排列** 下拉裡的 **鏡射**", "在特徵管理員點凸耳的 **伸長填料**（第二個）", "按住 Ctrl 再點小孔的 **伸長除料** 與 **直線複製排列1**"),
        targets=("action:mirror", "field:mirror.features"),
        check=check("form_field", key="features", count=3),
        shot="after",
        demo=(
            ui("form_open", action="mirror"),
            ui("form_set", values={"features": ["${extrude_3}", "${extrude_5}", "${linear_pattern_1}"]}),
        ),
    ),
    step(
        "mirror_apply", "選鏡射面並確定",
        """
**鏡射面** 選 **右視基準面**（YZ 平面）：凸耳在 X 的正側，鏡射後另一個凸耳出現在負側，兩個凸耳左右對稱。
按 **確定**。這樣法蘭有一圈螺栓孔和兩個各有三個小孔的凸耳。
""",
        clicks=("點 **鏡射面** 欄", "在特徵管理員點 **右視基準面**", "按 **確定**"),
        targets=("field:mirror.plane", "ui:form_ok"),
        check=check("feature_exists", type="mirror"),
        shot="after",
        demo=(ui("form_set", values={"plane": {"kind": "datum", "name": "right"}}), ui("form_apply"), ui("view", name="iso")),
    ),
    step(
        "save", "儲存檔案",
        """
最後存檔，檔名輸入「法蘭」。回頭看特徵管理員：環狀複製排列、直線複製排列與鏡射都是獨立的特徵，雙擊就能改個數、間距或鏡射面。
複製排列與鏡射省下重複的操作，也讓修改只需要改一個地方。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="法蘭"),),
    ),
)

LESSON = Lesson(
    id="patterns-mirror",
    number=4,
    category="零件",
    title="複製排列與鏡射",
    summary="在法蘭上用環狀複製排列做一圈螺栓孔、直線複製排列做一排小孔，再把凸耳鏡射到另一邊。",
    minutes=25,
    kind="part",
    goal="學會用環狀複製排列、直線複製排列與鏡射重複特徵，並能指定特徵、軸或方向、個數與間距。",
    steps=STEPS,
    start=part_start(_build_flange, "法蘭起點", "從一個已做好的圓盤法蘭開始：有中心孔和一個凸耳"),
)
