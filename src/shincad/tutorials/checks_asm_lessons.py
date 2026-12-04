"""Checks of the assembly lessons 07-09 (they read only the assembly document, so they run without a window)."""

from __future__ import annotations

from typing import Any

from shincad.tutorials.checks import register_check
from shincad.tutorials.host import TutorialHost
from shincad.tutorials.model import compare_count

_TOLERANCE = 1e-3


def _assembly(host: TutorialHost):  # type: ignore[no-untyped-def]
    from shincad.assembly.model import get_assembly

    return get_assembly(host.document)


def _live_mates(host: TutorialHost, mate_type: str | None):  # type: ignore[no-untyped-def]
    return [m for m in _assembly(host).mates if not m.suppressed and (mate_type is None or m.type == mate_type)]


@register_check(
    "mate_value", "有一個這種結合（距離、角度、齒輪…）的數值等於指定的值（距離 mm、角度度、齒輪比率）。",
    {"type": "str 結合種類，例如 distance、angle、gear", "value": "num 期望的數值", "count?": "count 符合的結合數量，預設 >=1"},
    kinds=("assembly",),
)
def _mate_value(host: TutorialHost, type: str, value: float, count: Any = ">=1") -> bool:  # noqa: A002
    found = [m for m in _live_mates(host, type) if abs(abs(m.value) - abs(value)) <= _TOLERANCE]
    return compare_count(len(found), count)


@register_check(
    "mate_limits", "有一個距離或角度結合設了範圍限制（最小～最大）；可指定最小與最大值。",
    {"type?": "str 結合種類，預設 angle", "min?": "num 最小值", "max?": "num 最大值"}, kinds=("assembly",),
)
def _mate_limits(host: TutorialHost, type: str = "angle", min: float | None = None, max: float | None = None) -> bool:  # noqa: A002
    for mate in _live_mates(host, type):
        if mate.limit_min is None or mate.limit_max is None:
            continue
        if (min is None or abs(mate.limit_min - min) <= _TOLERANCE) and (max is None or abs(mate.limit_max - max) <= _TOLERANCE):
            return True
    return False


@register_check(
    "component_suppressed", "組合件裡被抑制的零組件數量符合。", {"count": "count 數量，例如 '>=1'"}, kinds=("assembly",)
)
def _component_suppressed(host: TutorialHost, count: Any) -> bool:
    return compare_count(len([c for c in _assembly(host).components if c.suppressed]), count)


@register_check(
    "motor_exists", "組合件有馬達（旋轉或線性）。",
    {"kind?": "str rotary 或 linear；省略＝任何馬達", "count?": "count 數量，預設 >=1"}, kinds=("assembly",),
)
def _motor_exists(host: TutorialHost, kind: str | None = None, count: Any = ">=1") -> bool:
    motors = [m for m in _assembly(host).motors if kind is None or m.kind == kind]
    return compare_count(len(motors), count)


@register_check(
    "motion_key_count", "動作研究的關鍵影格數量符合。", {"count": "count 數量，例如 '>=2'"}, kinds=("assembly",)
)
def _motion_key_count(host: TutorialHost, count: Any) -> bool:
    return compare_count(len(_assembly(host).timeline.keys), count)


@register_check(
    "explode_step_count", "爆炸視圖的步驟數量符合。", {"count": "count 數量，例如 '>=2'"}, kinds=("assembly",)
)
def _explode_step_count(host: TutorialHost, count: Any) -> bool:
    return compare_count(len(_assembly(host).explode.steps), count)


@register_check(
    "exploded", "爆炸視圖目前是展開的（state=true）或已解除（state=false）；沒有爆炸步驟時一律算已解除。",
    {"state": "bool true＝展開、false＝已解除"}, kinds=("assembly",),
)
def _exploded(host: TutorialHost, state: bool) -> bool:
    explode = _assembly(host).explode
    return bool(explode.steps and explode.active) == state


@register_check(
    "asm_config_exists", "組合件有幾個組態（含預設組態）；可指定名稱。",
    {"count": "count 組態數量，例如 '>=2'", "name?": "str 要有這個名稱的組態"}, kinds=("assembly",),
)
def _asm_config_exists(host: TutorialHost, count: Any, name: str | None = None) -> bool:
    from shincad.assembly import asm_configs

    assembly = _assembly(host)
    names = asm_configs.names(assembly)
    return compare_count(len(names), count) and (name is None or name in names)


@register_check(
    "asm_config_active", "組合件目前使用的組態名稱含有這段文字。", {"contains": "str 組態名稱的一部分"}, kinds=("assembly",)
)
def _asm_config_active(host: TutorialHost, contains: str) -> bool:
    from shincad.assembly import asm_configs

    return contains in asm_configs.active_name(_assembly(host))
