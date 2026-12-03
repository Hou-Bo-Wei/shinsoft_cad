"""UI targets a lesson step points at: the syntax and the static checks (no Qt; the GUI resolves them to widgets).

A target is a string ``"<kind>:<name>"``:

==================  ==========================================================================================
``action:<id>``     a command button / menu entry by action id (``extrude_boss``, ``sketch``, ``fillet``,
                    ``sketch.center_rectangle`` for the sketch tools, ``evaluate.mass_properties``). If the button is
                    on another CommandManager tab, that tab is highlighted first.
``tab:<name>``      a CommandManager tab (``特徵``, ``草圖``, ``評估``...).
``field:<t>.<key>`` a field of the PropertyManager form of feature type ``<t>`` (``field:extrude.depth``).
``ui:<name>``       a fixed part of the window: ``viewport``, ``feature_tree``, ``property_manager``,
                    ``form_ok``, ``form_cancel``, ``confirmation_corner``, ``command_manager``, ``status_bar``,
                    ``menu_bar``, ``task_pane``, ``hud``, ``quick_access``.
``tree:<spec>``     a row of the design tree: ``plane.top`` / ``plane.front`` / ``plane.right``, ``origin``,
                    ``material``, ``feature.<type>`` (the last feature of that type) or ``text.<words>`` (the
                    first row whose text contains the words; works in every window).
``menu:<a>/<b>``    a menu path (``說明/新手教學…``): the top-level menu is highlighted.
==================  ==========================================================================================
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["FIXED_UI", "TREE_KINDS", "Target", "TargetError", "parse_target"]

#: Names accepted by ``ui:<name>``.
FIXED_UI: tuple[str, ...] = (
    "viewport", "feature_tree", "property_manager", "form_ok", "form_cancel", "confirmation_corner", "command_manager",
    "status_bar", "menu_bar", "task_pane", "hud", "quick_access",
)
#: The first word of a ``tree:`` spec.
TREE_KINDS: tuple[str, ...] = ("plane", "origin", "material", "feature", "text")
_PLANES = ("top", "front", "right")
KINDS: tuple[str, ...] = ("action", "tab", "field", "ui", "tree", "menu")


class TargetError(ValueError):
    """A target string that is not valid (the message says why, in 繁體中文)."""


@dataclass(frozen=True)
class Target:
    kind: str
    #: Everything after the first colon.
    value: str

    @property
    def text(self) -> str:
        return f"{self.kind}:{self.value}"

    def field_parts(self) -> tuple[str, str]:
        """``(feature type, field key)`` of a ``field:`` target."""
        feature_type, _, key = self.value.partition(".")
        return feature_type, key

    def tree_parts(self) -> tuple[str, str]:
        """``(tree kind, argument)`` of a ``tree:`` target."""
        kind, _, argument = self.value.partition(".")
        return kind, argument


def parse_target(text: str) -> Target:
    """Parse and check the syntax of ``text``; ``TargetError`` when it is wrong."""
    if not isinstance(text, str) or ":" not in text:
        raise TargetError(f"目標 {text!r} 的格式要是「種類:名稱」，例如 action:extrude_boss")
    kind, _, value = text.partition(":")
    value = value.strip()
    if kind not in KINDS:
        raise TargetError(f"目標 {text!r} 的種類 {kind!r} 不存在；可用：{'、'.join(KINDS)}")
    if not value:
        raise TargetError(f"目標 {text!r} 缺少名稱")
    target = Target(kind, value)
    if kind == "ui" and value not in FIXED_UI:
        raise TargetError(f"目標 {text!r}：ui 名稱要是 {'、'.join(FIXED_UI)} 其中之一")
    if kind == "field":
        feature_type, key = target.field_parts()
        if not feature_type or not key:
            raise TargetError(f"目標 {text!r}：field 要寫成 field:<特徵型別>.<欄位>，例如 field:extrude.depth")
        _check_field(text, feature_type, key)
    if kind == "tree":
        tree_kind, argument = target.tree_parts()
        if tree_kind not in TREE_KINDS:
            raise TargetError(f"目標 {text!r}：tree 要是 {'、'.join(TREE_KINDS)} 開頭")
        if tree_kind == "plane" and argument not in _PLANES:
            raise TargetError(f"目標 {text!r}：plane 後面要是 {'、'.join(_PLANES)}")
        if tree_kind in ("feature", "text") and not argument:
            raise TargetError(f"目標 {text!r}：{tree_kind} 後面要有名稱")
    return target


def _check_field(text: str, feature_type: str, key: str) -> None:
    from shincad.core.features import get_feature_type

    try:
        feature = get_feature_type(feature_type)
    except KeyError:
        raise TargetError(f"目標 {text!r}：沒有特徵型別 {feature_type!r}") from None
    properties = feature.schema.get("properties", {}) if isinstance(feature.schema, dict) else {}
    if key not in properties:
        raise TargetError(f"目標 {text!r}：特徵 {feature_type!r} 沒有欄位 {key!r}；欄位有：{'、'.join(properties)}")
