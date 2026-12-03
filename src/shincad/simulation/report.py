"""結果報告: the study summary as Markdown or HTML (HTML embeds the result pictures)."""

from __future__ import annotations

import base64
import html
from datetime import datetime

from shincad.simulation.setup import DIRECTION_MODES, LOAD_TYPES, StudyConfig
from shincad.simulation.study import StudyResult
from shincad.simulation.units import ResultUnits

__all__ = ["PLOT_TITLES", "build_html", "build_markdown", "summary_lines"]

#: result picture key -> title
PLOT_TITLES = {"vm": "等效（von Mises）應力", "disp": "位移", "fos": "安全係數", "deformed": "變形形狀（放大）"}


def _vec(values: list[float], units: ResultUnits | None = None) -> str:
    shown = values if units is None else [units.length(v) for v in values]
    return "（" + "、".join(f"{v:.1f}" for v in shown) + "）"


def _load_text(load) -> str:  # type: ignore[no-untyped-def]
    unit = "N" if load.type == "force" else "MPa"
    direction = DIRECTION_MODES[load.direction["mode"]]
    if load.direction["mode"] == "vector":
        direction += _vec(load.direction["vector"])
    reverse = "，反向" if load.reverse else ""
    kind = LOAD_TYPES[load.type]
    return f"{load.name}：{kind} {load.magnitude:g} {unit}，{direction}{reverse}，作用於 {len(load.faces)} 個面"


def summary_lines(result: StudyResult, part_name: str = "", units: ResultUnits | None = None) -> list[tuple[str, str]]:
    """The (label, value) rows of the result table (stress in MPa / psi and lengths in the document's unit)."""
    u = units or ResultUnits()
    s = result.stats
    fos = s["min_factor_of_safety"]
    rows = [
        ("零件", part_name or result.config.part_id),
        ("材質", f"{s['material']}（E = {result.material.elastic_modulus:g} GPa，ν = {result.material.poisson_ratio:g}，降伏強度 {u.stress_text(s['yield_strength'], 5)}）"
         if s["yield_strength"] else f"{s['material']}（E = {result.material.elastic_modulus:g} GPa，ν = {result.material.poisson_ratio:g}，降伏強度未給）"),
        ("網格", f"{s['elements']} 個六面體單元，邊長 {u.length_text(s['cell_size'], 3)}，{s['nodes']} 個節點"),
        ("最大 von Mises 應力", f"{u.stress_text(s['max_von_mises'])}，位置 {_vec(s['max_von_mises_at'], u)} {u.length_label}"),
        ("最大位移", f"{u.length_text(s['max_displacement'])}，位置 {_vec(s['max_displacement_at'], u)} {u.length_label}"),
        ("最小安全係數", "—" if fos is None else f"{fos:.3g}，位置 {_vec(s['min_factor_of_safety_at'], u)} {u.length_label}"),
        ("判定", result.verdict()),
        ("求解", f"{s['iterations']} 次迭代，殘差 {s['residual']:.1e}，{s['solve_seconds']:.1f} 秒"),
        ("力平衡", f"負載合力 {_vec(s['applied_force'])} N；夾具反力 {_vec(s['reaction_force'])} N"),
    ]
    return rows


def _setup_lines(config: StudyConfig) -> tuple[list[str], list[str]]:
    fixtures = [f"{f.name}：{len(f.faces)} 個面完全固定" for f in config.fixtures]
    loads = [_load_text(load) for load in config.loads]
    return fixtures, loads


def build_markdown(result: StudyResult, part_name: str = "", images: dict[str, str] | None = None, units: ResultUnits | None = None) -> str:
    """``images``: plot key -> file name to reference."""
    fixtures, loads = _setup_lines(result.config)
    lines = [f"# 靜態應力分析報告：{part_name or result.config.part_id}", "", f"產生時間：{datetime.now():%Y-%m-%d %H:%M}", ""]
    lines += ["## 結果摘要", "", "| 項目 | 內容 |", "| --- | --- |"]
    lines += [f"| {label} | {value} |" for label, value in summary_lines(result, part_name, units)]
    lines += ["", "## 夾具", ""] + [f"- {t}" for t in fixtures]
    lines += ["", "## 負載", ""] + [f"- {t}" for t in loads]
    if result.warnings:
        lines += ["", "## 注意事項", ""] + [f"- {w}" for w in result.warnings]
    if images:
        lines += ["", "## 結果圖", ""]
        for key, name in images.items():
            lines += [f"### {PLOT_TITLES.get(key, key)}", "", f"![{PLOT_TITLES.get(key, key)}]({name})", ""]
    lines += ["", "> 體素（六面體）網格的簡化分析，適合初步設計判斷；尖角附近的應力會隨網格而變，重要結果請用更細的網格複核。", ""]
    return "\n".join(lines)


_CSS = (
    "body{font-family:'Microsoft JhengHei',sans-serif;margin:24px;color:#222;max-width:960px}"
    "table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:6px 10px;text-align:left}"
    "th{background:#f0f2f5;width:160px}img{max-width:100%;border:1px solid #ddd}.ok{color:#17803d}.bad{color:#b91c1c}"
    "h1{border-bottom:2px solid #2b6cb0;padding-bottom:6px}.note{color:#666;font-size:12px}"
)


def build_html(result: StudyResult, part_name: str = "", images: dict[str, bytes] | None = None, units: ResultUnits | None = None) -> str:
    """A self-contained page; ``images`` are PNG bytes by plot key."""
    fixtures, loads = _setup_lines(result.config)
    esc = html.escape
    fos = result.stats["min_factor_of_safety"]
    css_class = "ok" if fos is not None and fos >= 1.0 else "bad"
    rows = []
    for label, value in summary_lines(result, part_name, units):
        shown = f'<span class="{css_class}">{esc(value)}</span>' if label == "判定" else esc(value)
        rows.append(f"<tr><th>{esc(label)}</th><td>{shown}</td></tr>")
    parts = [
        "<!doctype html><html lang='zh-TW'><head><meta charset='utf-8'>",
        f"<title>靜態應力分析報告 - {esc(part_name or result.config.part_id)}</title><style>{_CSS}</style></head><body>",
        f"<h1>靜態應力分析報告：{esc(part_name or result.config.part_id)}</h1>",
        f"<p class='note'>產生時間：{datetime.now():%Y-%m-%d %H:%M}</p>",
        "<h2>結果摘要</h2><table>", *rows, "</table>",
        "<h2>夾具</h2><ul>", *[f"<li>{esc(t)}</li>" for t in fixtures], "</ul>",
        "<h2>負載</h2><ul>", *[f"<li>{esc(t)}</li>" for t in loads], "</ul>",
    ]
    if result.warnings:
        parts += ["<h2>注意事項</h2><ul>", *[f"<li>{esc(w)}</li>" for w in result.warnings], "</ul>"]
    if images:
        parts.append("<h2>結果圖</h2>")
        for key, data in images.items():
            encoded = base64.b64encode(data).decode("ascii")
            parts.append(f"<h3>{esc(PLOT_TITLES.get(key, key))}</h3><img alt='{esc(PLOT_TITLES.get(key, key))}' src='data:image/png;base64,{encoded}'>")
    parts.append("<p class='note'>體素（六面體）網格的簡化分析，適合初步設計判斷；尖角附近的應力會隨網格而變，重要結果請用更細的網格複核。</p></body></html>")
    return "\n".join(parts)
