"""Lesson 16 「模具工具：塑膠杯」: 拔模分析, 縮水率, 分模線, 關閉曲面, 分模面 and 模具分割 (core and cavity)."""

from __future__ import annotations

from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.tutorials.model import Lesson, check, command, step, ui
from shincad.tutorials.startfiles import part_start


def _build_cup(session: Session) -> None:
    """A tapered plastic cup (revolved profile, 1 mm wall at the rim) with a Ø8 hole through its bottom."""
    part_id = session.document.parts[0].id

    def add(type_name: str, params: dict, name: str = "") -> str:
        result = session.execute("feature_add", {"part_id": part_id, "type": type_name, "params": params, "name": name})
        if not result.ok or result.data.get("state") == "error":
            raise RuntimeError(result.message or result.data.get("message", "start file failed"))
        return result.data["feature_id"]

    profile = Sketch(SketchPlane.named("front"))
    points = [(0, 0), (20, 0), (25, 30), (22, 30), (17, 3), (0, 3)]
    for a, b in zip(points, points[1:] + points[:1]):
        profile.add_line_xy(*a, *b)
    profile.add_line_xy(0, -5, 0, 35, construction=True)
    add("revolve", {"sketch": add("sketch", {"sketch": profile.to_dict()}, "杯身輪廓")}, "杯身")
    hole = Sketch(SketchPlane.named("top"))
    hole.add_circle_xy(0, 0, 4)
    add("extrude", {"sketch": add("sketch", {"sketch": hole.to_dict()}, "孔草圖"), "mode": "cut", "end": "through_all_both"}, "杯底孔")


STEPS = (
    step(
        "welcome", "模具工具的流程",
        """
塑膠件要射出成型，模具由兩半組成：**型心**（公模，伸進杯子裡面）和 **母模**（包住杯子外面）。這一課從一個已經做好的塑膠杯開始，依序做出縮水率、分模線、關閉曲面、分模面，最後用 **模具分割** 切出兩半模具。
**模具工具** 分頁的按鈕就是這個順序，由左往右做就對了。
""",
        targets=("tab:模具工具", "ui:feature_tree"),
        tip="杯子是旋轉出來的，杯壁有斜度（外壁往上張開），杯底中間還有一個直徑 8 mm 的孔。",
        shot="before",
    ),
    step(
        "draft_analysis", "拔模分析：檢查能不能脫模",
        """
零件沿著脫模方向要有斜度（拔模角），不然脫模時會卡住或刮傷表面。按 **拔模分析**，**脫模方向** 保持 **上視基準面的法線（+Z）**，**拔模角度** 設 1°。
綠色是正拔模（沿 +Z 脫模沒問題）、紅色是負拔模（要從反方向脫模）、黃色是需要拔模的面（太垂直）；杯底孔的壁沒有斜度，會顯示成黃色，之後用關閉曲面處理。
""",
        clicks=("按 **模具工具** 分頁的 **拔模分析**", "看 **脫模方向** 是 **上視基準面的法線（+Z）**，**拔模角度** 設 1", "讀完圖例後按面板的 **關閉**，再按教學窗格的 **下一步**"),
        tip="脫模方向可以選 **所選的面、基準面或直線邊**，也能用 **反轉方向** 反過來看。",
        targets=("action:mold.draft_analysis",),
    ),
    step(
        "shrink", "縮水率：補償成形後的收縮",
        """
塑膠冷卻後會收縮，所以模具要做得比零件大一點。按 **縮水率**，把 **縮水率 (%)** 設 0.5，**縮放中心** 用 **零件質心**，整個零件就會放大 0.5%。
不同塑膠的收縮率不同（ABS 約 0.4～0.7%），數字要照材料規格填。
""",
        clicks=("按 **模具工具** 分頁的 **縮水率**", "**縮水率 (%)** 填 0.5", "按 **確定**"),
        targets=("action:mold.shrink", "field:shrink.percent"),
        check=check("feature_exists", type="shrink"),
        demo=(command("feature_add", {"part_id": "${part_id}", "type": "shrink", "params": {"percent": 0.5}}),),
    ),
    step(
        "parting_line", "分模線：找出模具分開的邊",
        """
**分模線** 是零件上正拔模面和負拔模面交會的那一圈邊，模具就在這裡分成兩半。按指令後 **拔模方向 x, y, z** 保持 0, 0, 1，**沒有拔模的面** 用 **不參與**，按 **確定**。
杯口的外緣會變成紅色粗線，那就是分模線；面板也不會多出任何選取，全部自動找。
""",
        clicks=("按 **模具工具** 分頁的 **分模線**", "確認 **拔模方向** 是 0, 0, 1", "按 **確定**"),
        targets=("action:mold.parting_line", "field:parting_line.pull_direction"),
        check=check("feature_exists", type="parting_line"),
        shot="after",
        demo=(command("feature_add", {"part_id": "${part_id}", "type": "parting_line", "params": {}}),),
    ),
    step(
        "shut_off", "關閉曲面：補起貫穿孔",
        """
杯底的孔會讓型心與母模在孔裡接通，所以要用 **關閉曲面** 把孔補起來，補的位置是孔在脫模方向那一側的孔口。
**關閉方式** 用 **自動**，**要關閉的邊線** 不選，程式會自己找出沿脫模方向貫穿的孔，補上一片圓形曲面。
""",
        clicks=("按 **模具工具** 分頁的 **關閉曲面**", "**關閉方式** 選 **自動**，不用選邊線", "按 **確定**"),
        tip="孔在曲面上、邊不在同一平面時，**填補曲面** 會讓補片接續周圍的曲率；只點孔口的一條邊就會自動補全整圈。",
        targets=("action:mold.shut_off", "field:shut_off.mode"),
        check=check("feature_exists", type="shut_off"),
        shot="after",
        demo=(command("feature_add", {"part_id": "${part_id}", "type": "shut_off", "params": {"mode": "auto"}}),),
    ),
    step(
        "parting_surface", "分模面：從分模線往外延伸",
        """
**分模面** 從分模線往外長出一片曲面，把模具的空間一分為二。**分模線特徵** 會自動用最後一條分模線，**往外延伸** 填 25 mm（要延伸到模塊的邊緣）。
按 **確定** 後曲面實體資料夾裡多了一個環形平面。
""",
        clicks=("按 **模具工具** 分頁的 **分模面**", "確認 **分模線特徵** 是 分模線1，**往外延伸** 填 25", "按 **確定**"),
        targets=("action:mold.parting_surface", "field:parting_surface.parting_line", "field:parting_surface.distance"),
        check=check("feature_exists", type="parting_surface"),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "parting_surface", "params": {"parting_line": "${parting_line_1}", "distance": 25},
        }),),
    ),
    step(
        "tooling_split", "模具分割：切出型心與母模",
        """
**模具分割** 在零件外圍自動做一個方塊模塊（**模塊四周留量** 10 mm），再用分模面把模塊扣掉零件後的空間切成兩半。
按 **確定** 後出現三個本體：原本的零件、拔模方向那一半的 **型心**，和反方向的 **母模**。
""",
        clicks=("按 **模具工具** 分頁的 **模具分割**", "確認 **分模線特徵** 是 分模線1，**模塊四周留量** 填 10", "按 **確定**"),
        targets=("action:mold.tooling_split", "field:tooling_split.parting_line", "field:tooling_split.margin"),
        check=check("body_count", count=3),
        shot="after",
        demo=(command("feature_add", {
            "part_id": "${part_id}", "type": "tooling_split",
            "params": {"parting_line": "${parting_line_1}", "margin": 10, "separation": 0},
        }),),
    ),
    step(
        "open_mold", "開模：把兩半拉開",
        """
雙擊特徵管理員的 **模具分割1**，把 **開模移開距離** 設成 20 mm，型心會往 +Z 拉開、母模往 −Z 拉開，杯子就露出來了。
這只是顯示用的開模動作；改回 0 就合起來，也可以把 **保留原零件** 取消勾選，只留下模具的兩半。
""",
        clicks=("在特徵管理員雙擊 **模具分割1**", "**開模移開距離** 填 20", "按 **確定**"),
        targets=("tree:feature.tooling_split", "field:tooling_split.separation"),
        check=check("feature_param", type="tooling_split", key="separation", value=20),
        shot="after",
        demo=(command("feature_edit", {"part_id": "${part_id}", "feature_id": "${tooling_split_1}", "params": {"separation": 20}}),),
    ),
    step(
        "save", "儲存檔案",
        """
把成果存起來。按 **儲存**，輸入檔名；之後想改縮水率或杯子的形狀，從特徵管理員修改，分模線、分模面和模具會全部重新計算。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="塑膠杯模具"),),
    ),
)

LESSON = Lesson(
    id="mold-tools",
    number=16,
    category="進階",
    title="模具工具：塑膠杯",
    summary="從做好的塑膠杯開始，檢查拔模、設縮水率、找分模線、關閉孔洞、做分模面，切出型心與母模。",
    minutes=25,
    kind="part",
    goal="學會用模具工具的順序：拔模分析、縮水率、分模線、關閉曲面、分模面與模具分割，並開模檢視。",
    steps=STEPS,
    start=part_start(_build_cup, "塑膠杯", "從一個已經做好的塑膠杯零件開始（旋轉出來的杯身，杯底有一個孔）"),
)
