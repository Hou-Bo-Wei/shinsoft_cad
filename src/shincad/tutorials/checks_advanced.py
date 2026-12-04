"""Checks of the advanced part lessons (鈑金, 熔接件, 曲面, 模具, 靜態應力分析, 組態): they read only the document, so they run
without a window (no Qt)."""

from __future__ import annotations

from typing import Any

from shincad.tutorials.checks import register_check, values_equal
from shincad.tutorials.host import TutorialHost
from shincad.tutorials.model import compare_count


def _part(host: TutorialHost):  # type: ignore[no-untyped-def]
    parts = host.document.parts
    return parts[0] if parts else None


@register_check(
    "flat_pattern_on", "鈑金零件正顯示展平的平板型式（展平按鈕按下去）；on=false 時是回到摺疊的狀態。",
    {"on?": "bool 預設 true"}, kinds=("part",),
)
def _flat_pattern_on(host: TutorialHost, on: bool = True) -> bool:
    from shincad.core.sheetmetal_commands import is_flat

    part = _part(host)
    if part is None or not any(f.type == "sheet_metal" for f in part.features):
        return False
    return is_flat(host.document) == on


@register_check(
    "body_count", "零件實體裡有幾個獨立的本體（實體；熔接件的每根構件各是一個）。", {"count": "count 數量，例如 '>=4'"},
    kinds=("part",),
)
def _body_count(host: TutorialHost, count: Any) -> bool:
    from shincad.kernel import bodies

    part = _part(host)
    found = len(bodies.solids_of(part.shape)) if part is not None and part.shape is not None else 0
    return compare_count(found, count)


@register_check(
    "surface_body_count", "零件裡有幾個曲面實體（沒有厚度的面；縫織後會變少，加厚後變成實體）。", {"count": "count 數量，例如 '>=2'"},
    kinds=("part",),
)
def _surface_body_count(host: TutorialHost, count: Any) -> bool:
    from shincad.kernel import surfaces

    part = _part(host)
    found = len(surfaces.list_surface_bodies(part.shape)) if part is not None and part.shape is not None else 0
    return compare_count(found, count)


@register_check(
    "config_exists", "零件有這個組態（name），或組態的總數（含預設組態）符合 count。",
    {"name?": "str 組態名稱", "count?": "count 組態總數，預設 >=2"}, kinds=("part",),
)
def _config_exists(host: TutorialHost, name: str | None = None, count: Any = ">=2") -> bool:
    part = _part(host)
    if part is None:
        return False
    if name is not None:
        return part.configs.has(name)
    return compare_count(len(part.configs.names()), count)


@register_check("config_active", "使用中的組態是這一個。", {"name": "str 組態名稱"}, kinds=("part",))
def _config_active(host: TutorialHost, name: str) -> bool:
    part = _part(host)
    return part is not None and part.configs.active == name


@register_check(
    "part_param", "零件有這個全域參數（等號後的值或運算式，數值有容差）。",
    {"name": "str 參數名稱", "value?": "any 期望的值或運算式；省略＝只要有這個參數"}, kinds=("part",),
)
def _part_param(host: TutorialHost, name: str, value: Any = None) -> bool:
    part = _part(host)
    if part is None or name not in part.params:
        return False
    return value is None or values_equal(part.params.raw(name), value)


@register_check(
    "sim_setup", "零件的靜態應力分析設定了夾具與負載的數量（粗、中、細的網格另用 mesh 指定）。",
    {"fixtures?": "count 夾具數量，預設不檢查", "loads?": "count 負載數量，預設不檢查", "mesh?": "str coarse、medium 或 fine"},
    kinds=("part",),
)
def _sim_setup(host: TutorialHost, fixtures: Any = None, loads: Any = None, mesh: str | None = None) -> bool:
    from shincad.simulation.setup import get_study

    part = _part(host)
    if part is None:
        return False
    study = get_study(host.document, part.id)
    return (
        (fixtures is None or compare_count(len(study.fixtures), fixtures))
        and (loads is None or compare_count(len(study.loads), loads))
        and (mesh is None or study.mesh == mesh)
    )


@register_check("sim_result", "零件有最新的靜態應力分析結果（模型或設定改變後結果會作廢）。", kinds=("part",))
def _sim_result(host: TutorialHost) -> bool:
    from shincad.simulation.commands import cached_result

    part = _part(host)
    return part is not None and part.shape is not None and cached_result(host.document, part.id) is not None
