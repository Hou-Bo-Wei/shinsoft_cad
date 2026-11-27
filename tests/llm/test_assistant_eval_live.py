"""Live evaluation of the modeling assistant against the configured model. COSTS MONEY.

Skipped unless ``SHINCAD_LLM_LIVE=1``. Uses the saved AI settings (provider,
model, key store or key environment variable); this file never reads a key.

    set SHINCAD_LLM_LIVE=1
    .venv\\Scripts\\python.exe tests\\llm\\test_assistant_eval_live.py      (pass-rate report)
    .venv\\Scripts\\python.exe -m pytest -q tests\\llm\\test_assistant_eval_live.py
"""

from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

LIVE = os.environ.get("SHINCAD_LLM_LIVE") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="set SHINCAD_LLM_LIVE=1 to run the paid live evaluation")

_PI = math.pi
_HEX = 3 * math.sqrt(3) / 2 * 30**2


@dataclass(frozen=True)
class Case:
    request: str
    volume: float
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]


CASES: list[Case] = [
    Case("做一個 100×60×40 的方塊", 240000, (0, 0, 0), (100, 60, 40)),
    Case(
        "做一個 100×60×40 的方塊，在頂面正中央打一個直徑 20 的貫穿孔（沿 Z 方向）",
        240000 - _PI * 100 * 40,
        (0, 0, 0),
        (100, 60, 40),
    ),
    Case("做一個直徑 50、高 30 的圓柱，底面圓心在原點，軸向朝上", _PI * 625 * 30, (-25, -25, 0), (25, 25, 30)),
    Case("在上視基準面畫一個 80×50 的矩形（左下角在原點），往上拉伸 10", 40000, (0, 0, 0), (80, 50, 10)),
    Case(
        "做一塊 120×80×10 的板子（角落在原點），四個角各打一個直徑 8 的通孔，孔中心距離兩側板邊各 10 mm",
        96000 - 4 * _PI * 16 * 10,
        (0, 0, 0),
        (120, 80, 10),
    ),
    Case(
        "做一個外徑 40、內徑 20、高 15 的墊圈，軸向為 Z，底面在 XY 平面、中心在原點",
        _PI * (400 - 100) * 15,
        (-20, -20, 0),
        (20, 20, 15),
    ),
    Case(
        "做一個 L 形支架：底板 60×40×8（X 0~60、Y 0~40、Z 0~8），再加一塊立板，範圍 X 0~8、Y 0~40、Z 8~58",
        60 * 40 * 8 + 8 * 40 * 50,
        (0, 0, 0),
        (60, 40, 58),
    ),
    Case(
        "在前視基準面畫一個 60×30 的矩形（草圖左下角在原點），兩側對稱拉伸，總厚度 20",
        36000,
        (0, -10, 0),
        (60, 10, 30),
    ),
    Case(
        "做一個 50×50×50 的立方體（角落在原點），從頂面中央往下挖一個 30×30、深 20 的方形凹槽",
        125000 - 30 * 30 * 20,
        (0, 0, 0),
        (50, 50, 50),
    ),
    Case(
        "做一個正六邊形柱：外接圓半徑 30、中心在原點、有兩個頂點在 X 軸上，從 XY 平面往上高 20",
        _HEX * 20,
        (-30, -30 * math.sqrt(3) / 2, 0),
        (30, 30 * math.sqrt(3) / 2, 20),
    ),
]


def _measure(session) -> tuple[float, list[float], list[float]] | None:
    volume, lo, hi = 0.0, [math.inf] * 3, [-math.inf] * 3
    found = False
    for part in session.document.parts:
        summary = part.summary()
        if summary is None:
            continue
        found = True
        volume += summary["volume"]
        lo = [min(a, b) for a, b in zip(lo, summary["bbox"]["min"])]
        hi = [max(a, b) for a, b in zip(hi, summary["bbox"]["max"])]
    return (volume, lo, hi) if found else None


def run_case(case: Case) -> tuple[bool, str, object]:
    from shincad.core.session import Session
    from shincad.llm import ModelingAssistant, create_client

    session = Session()
    assistant = ModelingAssistant(session, create_client())
    finished = assistant.run(case.request)
    measured = _measure(session)
    if finished.outcome != "done":
        return False, f"outcome={finished.outcome} {finished.error}", finished.usage
    if measured is None:
        return False, "沒有產生實體", finished.usage
    volume, lo, hi = measured
    ok = math.isclose(volume, case.volume, rel_tol=1e-3) and all(
        abs(a - b) <= 0.05 for a, b in zip(list(lo) + list(hi), list(case.bbox_min) + list(case.bbox_max))
    )
    detail = f"volume={volume:.1f} (期望 {case.volume:.1f}) bbox={lo}..{hi}"
    return ok, detail, finished.usage


@pytest.mark.parametrize("case", CASES, ids=[str(i) for i in range(1, len(CASES) + 1)])
def test_live_case(case: Case) -> None:
    ok, detail, _ = run_case(case)
    assert ok, detail


def main() -> int:
    if not LIVE:
        print("set SHINCAD_LLM_LIVE=1 to run (this calls the paid API)")
        return 2
    passed = 0
    total_prompt = total_output = 0
    for index, case in enumerate(CASES, 1):
        ok, detail, usage = run_case(case)
        passed += ok
        total_prompt += usage.prompt_tokens
        total_output += usage.completion_tokens
        print(f"[{'PASS' if ok else 'FAIL'}] {index}. {case.request}\n       {detail}")
    print(f"通過 {passed}/{len(CASES)}；tokens：輸入 {total_prompt}、輸出 {total_output}")
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
