"""Lesson 17 「靜態應力分析：懸臂樑」: material, fixture, load, mesh, run, the plots, the probe and the report."""

from __future__ import annotations

from shincad.core.session import Session
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.tutorials.model import Lesson, check, command, step, ui
from shincad.tutorials.startfiles import part_start


def _build_beam(session: Session) -> None:
    """A steel-less bar 100 x 20 x 10 mm along X (x = 0 .. 100)."""
    part_id = session.document.parts[0].id
    sketch = Sketch(SketchPlane.named("top"))
    sketch.add_rectangle(0, 0, 100, 20)
    made = session.execute("feature_add", {"part_id": part_id, "type": "sketch", "params": {"sketch": sketch.to_dict()}, "name": "樑草圖"})
    session.execute("feature_add", {"part_id": part_id, "type": "extrude", "params": {"sketch": made.data["feature_id"], "depth": 10}, "name": "樑"})


def _end_face(normal_x: int, x: float) -> dict:
    """The flat end face of the bar (normal along ±X) at ``x``: never a raw face index."""
    return {
        "kind": "face",
        "selector": {"filters": [{"type": "plane"}, {"normal": {"dir": [normal_x, 0, 0]}}, {"near": {"point": [x, 10, 5], "dist": 3}}]},
    }


STEPS = (
    step(
        "welcome", "靜態應力分析在做什麼",
        """
這一課檢查一根 100 × 20 × 10 mm 的鋼樑：左端固定在牆上，右端受 500 N 往下的力，問它會彎多少、哪裡最危險、夠不夠強。
靜態應力分析把零件切成小方格（網格），算出每個格子的受力，結果用顏色畫在模型上：**von Mises 應力**（越紅越危險）、**位移** 和 **安全係數**（降伏強度除以應力，小於 1 就會變形壞掉）。
""",
        targets=("tab:評估", "ui:viewport"),
        tip="這是線彈性的靜態分析：不含接觸與塑性變形，結果適合做設計初期的判斷。",
        shot="before",
    ),
    step(
        "open_panel", "打開靜態應力分析",
        """
按 **評估** 分頁的 **靜態應力分析**，圖形區旁邊會出現一個有五個分頁的面板：**1 夾具**、**2 外部負載**、**3 材質**、**4 執行**、**5 結果**。
照分頁順序由左到右做完，就是完整的分析；讀完按教學窗格的 **下一步**。
""",
        clicks=("按 **評估** 分頁的 **靜態應力分析**",),
        targets=("tab:評估", "action:simulation.stress"),
        tip="面板可以拖到別的位置；再按一次 **靜態應力分析** 就會關掉面板（設定仍然會留在檔案裡）。",
    ),
    step(
        "fixture", "夾具：固定左端",
        """
夾具是完全不能動的面，沒有夾具零件就會被力整個推走。在圖形區點樑左端的端面（X = 0，面會變色），到 **1 夾具** 按 **新增夾具（使用所選的面）**。
圖形區會用顏色標出被固定的面，清單多一筆 **夾具1**。
""",
        clicks=("在圖形區點樑左端（X = 0）的端面", "切到 **1 夾具** 分頁，按 **新增夾具（使用所選的面）**"),
        targets=("ui:viewport", "action:simulation.stress"),
        check=check("sim_setup", fixtures=1),
        shot="before",
        demo=(command("sim_fixture_add", {"part_id": "${part_id}", "faces": [_end_face(-1, 0)]}),),
    ),
    step(
        "load", "外部負載：右端 500 N 向下",
        """
負載是作用在面上的力或壓力。點樑右端的端面，到 **2 外部負載**：**類型** 選 **力**、**大小** 填 500、**方向** 選 **沿 −Z**（往下），按 **新增負載（使用所選的面）**。
圖形區會畫出箭頭；力預設垂直於面壓向零件，選 **沿 −Z** 才是往下拉。
""",
        clicks=("在圖形區點樑右端（X = 100）的端面", "切到 **2 外部負載** 分頁，**類型** 選 **力**、**大小** 填 500", "**方向** 選 **沿 −Z**，按 **新增負載（使用所選的面）**"),
        tip="壓力要選 **類型 → 壓力**，大小單位是 MPa；勾 **反向（拉出零件）** 可以把方向反過來。",
        targets=("ui:viewport", "action:simulation.stress"),
        check=check("sim_setup", loads=1),
        shot="before",
        demo=(command("sim_load_add", {
            "part_id": "${part_id}", "type": "force", "faces": [_end_face(1, 100)], "magnitude": 500,
            "direction": {"mode": "vector", "vector": [0, 0, -1]},
        }),),
    ),
    step(
        "material", "材質：鋼 AISI 1020",
        """
應力要有材料的彈性係數和降伏強度才算得出來。到 **3 材質**，在 **從材質庫選擇** 選 **鋼 AISI 1020**，按 **套用到零件**；它的降伏強度是 350 MPa，安全係數就是用它來算。
零件的材質也會一併改，之後做質量屬性和工程圖都會用到。
""",
        clicks=("切到 **3 材質** 分頁", "**從材質庫選擇** 選 **鋼 AISI 1020**", "按 **套用到零件**"),
        tip="也可以在特徵管理員的 **材質** 上按右鍵選 **編輯材質…**；降伏強度欄可以暫時覆寫材質的值。",
        targets=("tree:material", "action:simulation.stress"),
        check=check("part_material", contains="鋼"),
        demo=(command("part_material_set", {"part_id": "${part_id}", "name": "鋼 AISI 1020"}),),
    ),
    step(
        "run", "網格與執行",
        """
到 **4 執行**，把 **網格密度** 的滑桿拉到 **中**，再按 **執行分析**。網格越細越準也越慢；背景執行時可以按 **取消**，進度條會走到 100%。
分析完成後面板自動跳到 **5 結果**，模型被塗上 von Mises 應力的顏色。
""",
        clicks=("切到 **4 執行** 分頁", "把 **網格密度** 滑桿拉到 **中**", "按 **執行分析**，等進度條走完"),
        tip="薄壁的零件請用 **細** 網格；網格太粗時面板會警告。示範這一步為了快，用的是 **粗** 網格。",
        targets=("action:simulation.stress", "ui:viewport"),
        check=check("sim_result"),
        shot="before",
        demo=(
            command("sim_study_set", {"part_id": "${part_id}", "mesh": "coarse"}),
            command("sim_run", {"part_id": "${part_id}"}),
        ),
    ),
    step(
        "plot_vm", "von Mises 應力：哪裡最危險",
        """
在 **5 結果** 的 **顯示** 選 **von Mises 應力**，圖上有色標對照數值，勾 **標示最大／最小值** 會標出最大與最小的位置。
最大應力出現在固定端附近（彎矩最大的地方），尖角處的應力會偏高、網格越細數字越大；讀懂顏色後按 **下一步**。
""",
        clicks=("切到 **5 結果** 分頁", "**顯示** 選 **von Mises 應力**", "勾 **標示最大／最小值**，找出紅色最深的位置"),
        targets=("action:simulation.stress", "ui:viewport"),
        tip="結果頁最下面的文字有最大應力、最大位移、最小安全係數與判定（安全、有風險、會降伏）。",
        shot="before",
    ),
    step(
        "plot_disp", "位移：彎了多少",
        """
**顯示** 改選 **位移**，右端最紅，表示撓度最大；**變形比例** 可以把變形誇大（× 數字）才看得出來。
可以用梁公式 δ = F·L³ ÷ (3·E·I) 對照：這根樑算出來約 0.49 mm，程式的結果也差不多，確認設定沒有弄錯。
""",
        clicks=("**顯示** 選 **位移**", "調大 **變形比例**，看樑往下彎"),
        targets=("action:simulation.stress", "ui:viewport"),
        shot="before",
    ),
    step(
        "plot_fos", "安全係數：夠不夠強",
        """
**顯示** 改選 **安全係數**：它是降伏強度除以該處的 von Mises 應力，數字越小越危險，小於 1 表示會降伏。
這根樑最小約 2.2，勉強夠用；試著把力加大或把樑改薄，重新執行就看得到安全係數掉下去。
""",
        clicks=("**顯示** 選 **安全係數**", "找出顏色最危險的位置，對照文字裡的最小安全係數"),
        targets=("action:simulation.stress", "ui:viewport"),
        shot="before",
    ),
    step(
        "probe", "探測：點哪裡看哪裡",
        """
勾 **探測：點選模型表面看數值**，在樑的表面任意位置點一下，圖上會標出該點目前顯示項目的數值（再點一下就多一個點）。
想知道某個孔邊或某個角落的應力，就用這個功能，不必靠顏色猜；取消勾選會清除探測點。
""",
        clicks=("勾 **探測：點選模型表面看數值**", "在樑的表面點幾個位置，比較數字"),
        targets=("action:simulation.stress", "ui:viewport"),
    ),
    step(
        "report", "結果報告",
        """
按 **結果報告…**，選擇存檔位置，會產生一份 HTML 報告：設定（材質、夾具、負載、網格）、最大應力、最大位移、最小安全係數與判定，還有各結果圖。
這份報告可以直接附在設計文件裡；存好之後按 **下一步**。
""",
        clicks=("按 **5 結果** 分頁的 **結果報告…**", "選好位置後按 **存檔**"),
        tip="按 **關閉結果圖** 會回到一般的塗彩顯示，結果不會被刪掉。",
        targets=("action:simulation.stress",),
    ),
    step(
        "save", "儲存檔案",
        """
最後按 **儲存**。夾具、負載、網格設定和分析結果都會存在檔案裡，下次開啟不必重算；零件或設定改了，舊結果會自動作廢。
""",
        clicks=("按快速存取列的 **儲存**", "輸入檔名後按 **存檔**"),
        targets=("action:save",),
        check=check("document_saved"),
        demo=(ui("save", name="懸臂樑"),),
    ),
)

LESSON = Lesson(
    id="stress-analysis",
    number=17,
    category="進階",
    title="靜態應力分析：懸臂樑",
    summary="給一根鋼樑設定夾具、負載與材質，執行分析，看應力、位移與安全係數，探測任意一點並產生報告。",
    minutes=25,
    kind="part",
    goal="學會設定夾具、負載、材質與網格，執行靜態應力分析並讀懂 von Mises 應力、位移與安全係數。",
    steps=STEPS,
    start=part_start(_build_beam, "懸臂樑", "從一根 100 × 20 × 10 mm 的樑開始（還沒有材質）"),
)
