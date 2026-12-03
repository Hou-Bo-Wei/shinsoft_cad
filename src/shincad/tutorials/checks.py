"""Registry of named completion checks and the checks every lesson can use (no Qt).

A check is a function ``f(host, **params) -> bool`` registered with ``@register_check``; a lesson step refers to it by name
(``check("feature_exists", type="extrude")``). Checks about the document read ``host.document``; checks about what is on
screen call the ``TutorialHost`` methods. Count parameters accept an int (exactly) or a string such as ``">=2"``.

More checks live in ``checks_<topic>.py`` modules of this package (found automatically): add yours there, see
``docs/教學/撰寫教學.md``.
"""

from __future__ import annotations

import importlib
import logging
import math
import pkgutil
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from shincad.tutorials.host import TutorialHost
from shincad.tutorials.model import KINDS, Check, compare_count

__all__ = ["CHECKS", "CheckSpec", "evaluate", "register_check", "validate_check", "values_equal"]

_logger = logging.getLogger("shincad.tutorials")

#: Parameter types: ``str``, ``int``, ``num`` (a number), ``count`` (int or ">=2"), ``bool``, ``any``.
_TYPES = ("str", "int", "num", "count", "bool", "any")


@dataclass(frozen=True)
class CheckSpec:
    name: str
    func: Callable[..., bool]
    doc: str
    #: Parameter name -> ``"<type> <description>"``; a name ending in ``?`` is optional.
    params: dict[str, str] = field(default_factory=dict)
    #: Window kinds the check can be used in.
    kinds: tuple[str, ...] = KINDS
    #: True when it asks what is on screen (sketch, form, selection, panel) instead of reading only the document.
    needs_ui: bool = False

    def param_types(self) -> dict[str, tuple[str, bool]]:
        """Parameter name -> (type, optional)."""
        result = {}
        for key, text in self.params.items():
            result[key.rstrip("?")] = (text.split(" ", 1)[0], key.endswith("?"))
        return result


CHECKS: dict[str, CheckSpec] = {}


def register_check(
    name: str, doc: str, params: dict[str, str] | None = None, *, kinds: tuple[str, ...] = KINDS, needs_ui: bool = False
) -> Callable[[Callable[..., bool]], Callable[..., bool]]:
    """Register ``f(host, **params) -> bool`` as the check ``name``."""

    def decorate(func: Callable[..., bool]) -> Callable[..., bool]:
        if name in CHECKS:
            raise ValueError(f"check {name!r} is already registered")
        spec = CheckSpec(name, func, doc, dict(params or {}), kinds, needs_ui)
        for key, (kind, _optional) in spec.param_types().items():
            if kind not in _TYPES:
                raise ValueError(f"check {name!r}: parameter {key!r} has unknown type {kind!r}")
        CHECKS[name] = spec
        return func

    return decorate


def _type_ok(value: Any, kind: str) -> bool:
    if kind == "any":
        return True
    if kind == "str":
        return isinstance(value, str)
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "num":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "count":
        try:
            compare_count(0, value)
        except ValueError:
            return False
        return True
    return False


def validate_check(check: Check, window_kind: str | None = None) -> list[str]:
    """Problems with a ``Check`` (unknown name, wrong parameters, not usable in ``window_kind``); empty list: fine."""
    spec = CHECKS.get(check.name)
    if spec is None:
        return [f"沒有名為 {check.name!r} 的檢查；可用：{'、'.join(CHECKS)}"]
    problems = []
    types = spec.param_types()
    for key, value in check.params.items():
        if key not in types:
            problems.append(f"檢查 {check.name!r} 沒有參數 {key!r}；可用：{'、'.join(types) or '（無）'}")
        elif not _type_ok(value, types[key][0]):
            problems.append(f"檢查 {check.name!r} 的參數 {key!r} 要是 {types[key][0]}，收到 {value!r}")
    for key, (_kind, optional) in types.items():
        if not optional and key not in check.params:
            problems.append(f"檢查 {check.name!r} 缺少參數 {key!r}")
    if window_kind is not None and window_kind not in spec.kinds:
        problems.append(f"檢查 {check.name!r} 只能用在 {'、'.join(spec.kinds)} 課程，這門課是 {window_kind}")
    return problems


def evaluate(check: Check, host: TutorialHost) -> bool:
    """Run a check; an exception counts as "not done yet" (and is logged)."""
    spec = CHECKS.get(check.name)
    if spec is None:
        raise KeyError(f"unknown check {check.name!r}")
    try:
        return bool(spec.func(host, **check.params))
    except Exception:  # noqa: BLE001  (a check must never break the lesson window)
        _logger.exception("tutorial check %r failed", check.name)
        return False


def values_equal(actual: Any, wanted: Any) -> bool:
    """Numbers compare with a small tolerance, everything else exactly."""
    if isinstance(actual, bool) or isinstance(wanted, bool):
        return actual is wanted or actual == wanted
    if isinstance(wanted, (int, float)):
        try:
            return math.isclose(float(actual), float(wanted), rel_tol=1e-6, abs_tol=1e-6)
        except (TypeError, ValueError):
            return False
    return actual == wanted


# -- helpers --------------------------------------------------------------------------------------------------------


def _part(host: TutorialHost):  # type: ignore[no-untyped-def]
    parts = host.document.parts
    return parts[0] if parts else None


def _features(host: TutorialHost, type_name: str) -> list:
    part = _part(host)
    if part is None:
        return []
    return [f for f in part.features if f.type == type_name and not f.suppressed]


# -- general --------------------------------------------------------------------------------------------------------


@register_check("manual", "沒有自動檢查：學員按「下一步」才前進（說明畫面、認識介面的步驟用）。")
def _manual(host: TutorialHost) -> bool:
    return False


@register_check("window_kind", "目前的視窗是這種文件。", {"kind": "str part、assembly 或 drawing"})
def _window_kind(host: TutorialHost, kind: str) -> bool:
    return host.kind == kind


@register_check("tab_current", "CommandManager 目前停在這個分頁。", {"name": "str 分頁名稱，例如 草圖"}, needs_ui=True)
def _tab_current(host: TutorialHost, name: str) -> bool:
    return host.current_tab() == name


@register_check("panel_open", "結果面板開著（mass_properties＝質量屬性、measure＝量測）。", {"id": "str 面板代號"}, needs_ui=True)
def _panel_open(host: TutorialHost, id: str) -> bool:  # noqa: A002
    return host.panel_open(id)


@register_check(
    "selected", "選取了這種東西（kind: datum_plane / face / edge / vertex / feature / sketch / origin ...）。",
    {"kind": "str 選取種類", "key?": "str 例如基準面 top；省略＝不限", "count?": "count 數量，預設 >=1"}, needs_ui=True,
)
def _selected(host: TutorialHost, kind: str, key: str | None = None, count: Any = ">=1") -> bool:
    items = [k for (kind_, k) in host.selection() if kind_ == kind and (key is None or k == key)]
    return compare_count(len(items), count)


@register_check("document_saved", "文件已存檔，而且之後沒有再修改。", needs_ui=True)
def _document_saved(host: TutorialHost) -> bool:
    return host.saved_path() is not None and not host.is_dirty()


# -- part features --------------------------------------------------------------------------------------------------


@register_check(
    "feature_exists", "零件的特徵樹裡有這種特徵（略過被抑制的）。",
    {"type": "str 特徵型別，例如 sketch、extrude、fillet", "count?": "count 數量，預設 >=1",
     "mode?": "str 只算 params.mode 等於它的（extrude 的 add / cut）"},
    kinds=("part",),
)
def _feature_exists(host: TutorialHost, type: str, count: Any = ">=1", mode: str | None = None) -> bool:  # noqa: A002
    found = _features(host, type)
    if mode is not None:
        found = [f for f in found if f.params.get("mode", "add") == mode]
    return compare_count(len(found), count)


@register_check(
    "feature_param", "某種特徵（最後一個）的參數等於指定的值，例如 extrude 的 depth＝20。",
    {"type": "str 特徵型別", "key": "str 參數名稱", "value": "any 期望的值（數值有容差）"}, kinds=("part",),
)
def _feature_param(host: TutorialHost, type: str, key: str, value: Any) -> bool:  # noqa: A002
    found = _features(host, type)
    return bool(found) and key in found[-1].params and values_equal(found[-1].params[key], value)


@register_check("feature_count", "零件的特徵總數（含草圖）。", {"count": "count 數量"}, kinds=("part",))
def _feature_count(host: TutorialHost, count: Any) -> bool:
    part = _part(host)
    return compare_count(len(part.features) if part is not None else 0, count)


@register_check("rebuild_ok", "所有特徵都重建成功（沒有錯誤）。", kinds=("part",))
def _rebuild_ok(host: TutorialHost) -> bool:
    part = _part(host)
    return part is not None and bool(part.features) and all(s.state != "error" for s in part.statuses.values())


@register_check("part_material", "零件的材質名稱含有這段文字。", {"contains": "str 例如 鋁合金"}, kinds=("part",))
def _part_material(host: TutorialHost, contains: str) -> bool:
    part = _part(host)
    return part is not None and bool(part.material) and contains in str(part.material.get("name", ""))


@register_check(
    "part_volume", "零件實體的體積（mm³）在範圍內，確認形狀做對了。",
    {"min?": "num 最小體積", "max?": "num 最大體積"}, kinds=("part",),
)
def _part_volume(host: TutorialHost, min: float | None = None, max: float | None = None) -> bool:  # noqa: A002
    from shincad.kernel.volume import measure_volume

    part = _part(host)
    if part is None or part.shape is None or not part.shape.Solids():
        return False
    volume = measure_volume(part.shape).value
    return (min is None or volume >= min) and (max is None or volume <= max)


# -- the sketch being edited ----------------------------------------------------------------------------------------


@register_check(
    "sketch_open", "正在編輯草圖；plane 指定平面：top / front / right（基準面）、face（模型的面或參考面）、any。",
    {"plane?": "str 預設 any"}, kinds=("part",), needs_ui=True,
)
def _sketch_open(host: TutorialHost, plane: str = "any") -> bool:
    sketch = host.sketch()
    if sketch is None:
        return False
    name = sketch.plane.to_dict().get("name")
    if plane == "any":
        return True
    if plane == "face":
        return name is None
    return name == plane


@register_check("no_sketch_open", "沒有正在編輯的草圖。", kinds=("part",), needs_ui=True)
def _no_sketch_open(host: TutorialHost) -> bool:
    return host.sketch() is None


@register_check(
    "sketch_tool", "目前的草圖工具是它（center_rectangle、circle、dimension、line、select ...）。",
    {"name": "str 工具名稱（和 action id sketch.<name> 的 <name> 相同）"}, kinds=("part",), needs_ui=True,
)
def _sketch_tool(host: TutorialHost, name: str) -> bool:
    return host.sketch_tool() == name


def _is_axis_rectangle(sketch, a, b, c, d) -> bool:  # type: ignore[no-untyped-def]
    """Four lines a-b-c-d forming a closed loop of horizontal and vertical segments."""
    ends = []
    for line in (a, b, c, d):
        ends.append((line.p1, line.p2))
    # each point must be used by exactly two of the four lines
    counts: dict[str, int] = {}
    for p, q in ends:
        counts[p] = counts.get(p, 0) + 1
        counts[q] = counts.get(q, 0) + 1
    if len(counts) != 4 or set(counts.values()) != {2}:
        return False
    for line in (a, b, c, d):
        p, q = sketch.get(line.p1), sketch.get(line.p2)
        if abs(p.x - q.x) > 1e-6 and abs(p.y - q.y) > 1e-6:
            return False
    return True


def _rectangle_count(sketch) -> int:  # type: ignore[no-untyped-def]
    from itertools import combinations

    lines = [line for line in sketch.lines if not line.construction]
    return sum(1 for four in combinations(lines, 4) if _is_axis_rectangle(sketch, *four))


@register_check(
    "sketch_has", "開啟的草圖裡畫了這種圖元（建構線不算）：line、circle、arc、rectangle（水平垂直的四邊形）、spline、ellipse、point。",
    {"kind": "str 圖元種類", "count?": "count 數量，預設 >=1"}, kinds=("part",), needs_ui=True,
)
def _sketch_has(host: TutorialHost, kind: str, count: Any = ">=1") -> bool:
    sketch = host.sketch()
    if sketch is None:
        return False
    if kind == "rectangle":
        found = _rectangle_count(sketch)
    elif kind == "line":
        found = len([e for e in sketch.lines if not e.construction])
    elif kind == "circle":
        found = len([e for e in sketch.circles if not e.construction])
    elif kind == "arc":
        found = len([e for e in sketch.arcs if not e.construction])
    elif kind in ("spline", "ellipse", "point"):
        found = len([e for e in sketch.entities.values() if e.kind == kind])
    else:
        raise ValueError(f"unknown sketch entity kind {kind!r}")
    return compare_count(found, count)


_DIMENSION_TYPES = ("distance", "hdistance", "vdistance", "angle", "radius", "diameter", "edge_distance")


@register_check(
    "sketch_dimension", "開啟的草圖有驅動尺寸（不含從動尺寸）；可指定種類與數值。種類：length（距離）、hdistance、vdistance、angle、radius、diameter、any。",
    {"type?": "str 預設 any；length 即 distance", "value?": "num 尺寸數值（mm 或度）", "count?": "count 數量，預設 >=1"},
    kinds=("part",), needs_ui=True,
)
def _sketch_dimension(host: TutorialHost, type: str = "any", value: float | None = None, count: Any = ">=1") -> bool:  # noqa: A002
    sketch = host.sketch()
    if sketch is None:
        return False
    wanted = "distance" if type == "length" else type
    found = [
        c for c in sketch.constraints
        if c.type in _DIMENSION_TYPES and not c.reference and wanted in ("any", c.type)
        and (value is None or (c.value is not None and values_equal(c.value, value)))
    ]
    return compare_count(len(found), count)


@register_check(
    "sketch_constraint", "開啟的草圖有這種限制條件（horizontal、vertical、coincident、fixed、tangent ...）。",
    {"type": "str 限制條件種類", "count?": "count 數量，預設 >=1"}, kinds=("part",), needs_ui=True,
)
def _sketch_constraint(host: TutorialHost, type: str, count: Any = ">=1") -> bool:  # noqa: A002
    sketch = host.sketch()
    return sketch is not None and compare_count(len([c for c in sketch.constraints if c.type == type]), count)


@register_check("sketch_fully_defined", "開啟的草圖已完全定義（全部變成黑色）。", kinds=("part",), needs_ui=True)
def _sketch_fully_defined(host: TutorialHost) -> bool:
    return host.sketch() is not None and host.sketch_fully_defined()


# -- the PropertyManager form ---------------------------------------------------------------------------------------


@register_check(
    "form_open", "特徵的屬性管理員表單開著；type 指定特徵型別（省略＝任何表單）。",
    {"type?": "str 特徵型別，例如 extrude"}, kinds=("part",), needs_ui=True,
)
def _form_open(host: TutorialHost, type: str | None = None) -> bool:  # noqa: A002
    current = host.form()
    return current is not None and (type is None or current == type)


@register_check("no_form_open", "沒有開著的特徵表單。", kinds=("part",), needs_ui=True)
def _no_form_open(host: TutorialHost) -> bool:
    return host.form() is None


@register_check(
    "form_field", "開著的表單的欄位等於指定值（例如 depth＝20），或清單欄位的筆數符合（例如 edges 選了 4 條）。",
    {"key": "str 欄位名稱", "value?": "any 期望的值（數值有容差）", "count?": "count 清單欄位的筆數"},
    kinds=("part",), needs_ui=True,
)
def _form_field(host: TutorialHost, key: str, value: Any = None, count: Any = None) -> bool:
    if host.form() is None:
        return False
    current = host.form_value(key)
    if count is not None:
        return isinstance(current, (list, tuple)) and compare_count(len(current), count)
    return current is not None and values_equal(current, value)


def _load_extra_modules() -> None:
    """Import every ``checks_<topic>`` module of this package (each registers its checks)."""
    import shincad.tutorials as package

    for info in pkgutil.iter_modules(package.__path__):
        if info.name.startswith("checks_"):
            try:
                importlib.import_module(f"{package.__name__}.{info.name}")
            except Exception:  # noqa: BLE001
                _logger.exception("tutorial checks module %r failed to load", info.name)


_load_extra_modules()
