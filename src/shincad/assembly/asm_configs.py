"""組合件組態 (assembly configurations) and 顯示狀態 (display states).

Same idea as the part configurations of Wave Z: the live data of the assembly (component suppression, which part
configuration a component uses, mate suppression, mate dimension values) is always that of the *active* configuration,
so the solver, the BOM and the display need no changes. ``Assembly.configs`` holds:

``{"default": name, "active": name, "base": {...}, "items": {name: {"description": str, "overrides": {...}}}}``

``overrides`` of a configuration are only what differs from the default one (``{"comp": {id: {key: value}}, "mate":
{id: {key: value}}}``); ``base`` is a snapshot of the default configuration's values, kept while another one is active.
:func:`sync` (called after every command by ``problem.refresh``) turns whatever the user changed in the active
configuration into its overrides.

A 顯示狀態 (``Assembly.display_states``) is display only: which components are hidden and, per component, a colour and
an opacity. It changes nothing in the mates, the BOM or the mass.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from shincad.assembly.model import Assembly

__all__ = [
    "DEFAULT_NAME", "COMPONENT_KEYS", "MATE_KEYS", "ConfigError", "activate", "add", "delete", "display_active",
    "display_add", "display_delete", "display_effective", "display_names", "display_rename", "display_set",
    "display_activate", "effective", "names", "active_name", "rename", "set_override", "sync", "summary",
]

DEFAULT_NAME = "預設"
COMPONENT_KEYS = ("suppressed", "config")
MATE_KEYS = ("suppressed", "value")
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")

State = dict[str, dict[str, dict[str, Any]]]


class ConfigError(ValueError):
    """A configuration operation that cannot be done (zh-TW message)."""


# -- live <-> state -----------------------------------------------------------------------------------


def _live(assembly: Assembly) -> State:
    return {
        "comp": {c.id: {"suppressed": c.suppressed, "config": c.config} for c in assembly.components},
        "mate": {m.id: {"suppressed": m.suppressed, "value": m.value} for m in assembly.mates},
    }


def _apply(assembly: Assembly, state: State) -> None:
    for component in assembly.components:
        values = state["comp"].get(component.id)
        if values is not None:
            component.suppressed = bool(values["suppressed"])
            component.config = str(values["config"])
    for mate in assembly.mates:
        values = state["mate"].get(mate.id)
        if values is not None:
            mate.suppressed = bool(values["suppressed"])
            mate.value = float(values["value"])


def _with_overrides(base: State, overrides: dict[str, Any]) -> State:
    state = copy.deepcopy(base)
    for group in ("comp", "mate"):
        for item_id, changes in overrides.get(group, {}).items():
            if item_id in state[group]:
                state[group][item_id].update(changes)
    return state


def _diff(base: State, state: State) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for group in ("comp", "mate"):
        for item_id, values in state[group].items():
            was = base[group].get(item_id, values)
            changes = {k: v for k, v in values.items() if was.get(k) != v}
            if changes:
                out.setdefault(group, {})[item_id] = changes
    return out


def names(assembly: Assembly) -> list[str]:
    """Configuration names, the default one first; just the default when the assembly has none of its own."""
    cfg = assembly.configs
    if not cfg:
        return [DEFAULT_NAME]
    default = cfg["default"]
    return [default, *[n for n in cfg["items"] if n != default]]


def active_name(assembly: Assembly) -> str:
    return assembly.configs.get("active", DEFAULT_NAME) if assembly.configs else DEFAULT_NAME


def _ensure(assembly: Assembly) -> dict[str, Any]:
    if not assembly.configs:
        assembly.configs = {
            "default": DEFAULT_NAME, "active": DEFAULT_NAME,
            "items": {DEFAULT_NAME: {"description": "", "overrides": {}}},
        }
    return assembly.configs


def _base_state(assembly: Assembly) -> State:
    """The default configuration's values: the live data while it is active, else the stored snapshot."""
    cfg = assembly.configs
    if cfg["active"] == cfg["default"] or "base" not in cfg:
        return _live(assembly)
    return cfg["base"]


def sync(assembly: Assembly) -> bool:
    """Make ``assembly.configs`` agree with the live data (what changed becomes the active configuration's overrides).

    Returns True when the stored data changed. Called after every command; a no-op without configurations.
    """
    cfg = assembly.configs
    if not cfg:
        return False
    before = copy.deepcopy(cfg)
    live = _live(assembly)
    if cfg["active"] == cfg["default"]:
        cfg.pop("base", None)
    else:
        base = cfg.setdefault("base", {"comp": {}, "mate": {}})
        for group in ("comp", "mate"):
            base[group] = {k: v for k, v in base[group].items() if k in live[group]}
            for item_id, values in live[group].items():
                base[group].setdefault(item_id, dict(values))
        cfg["items"][cfg["active"]]["overrides"] = _diff(base, live)
    for item in cfg["items"].values():  # drop overrides of components and mates that are gone
        for group in ("comp", "mate"):
            if group in item["overrides"]:
                item["overrides"][group] = {k: v for k, v in item["overrides"][group].items() if k in live[group]}
                if not item["overrides"][group]:
                    del item["overrides"][group]
    return cfg != before


def effective(assembly: Assembly, name: str) -> State:
    """The values (suppression, part configuration, mate values) of configuration ``name``."""
    _require(assembly, name)
    if not assembly.configs or name == active_name(assembly):
        return _live(assembly)
    base = _base_state(assembly)
    return _with_overrides(base, assembly.configs["items"][name]["overrides"])


def _require(assembly: Assembly, name: str) -> None:
    if name not in names(assembly):
        raise ConfigError(f"找不到組合件組態「{name}」（有：{'、'.join(names(assembly))}）")


# -- operations ---------------------------------------------------------------------------------------


def add(assembly: Assembly, name: str, description: str = "", copy_from: str | None = None) -> str:
    """A new configuration, a copy of ``copy_from`` (default: the active one); it is not activated."""
    name = name.strip()
    if not name:
        raise ConfigError("組態名稱不可只有空白")
    cfg = _ensure(assembly)
    if name in cfg["items"]:
        raise ConfigError(f"已經有名為「{name}」的組態")
    source = copy_from or cfg["active"]
    _require(assembly, source)
    target = effective(assembly, source)
    cfg["items"][name] = {"description": description.strip(), "overrides": _diff(_base_state(assembly), target)}
    return name


def activate(assembly: Assembly, name: str) -> None:
    """Make ``name`` the active configuration: its values become the live data."""
    _require(assembly, name)
    if not assembly.configs or name == active_name(assembly):
        return
    sync(assembly)
    cfg = assembly.configs
    target = effective(assembly, name)
    base = copy.deepcopy(_base_state(assembly))
    _apply(assembly, target)
    cfg["active"] = name
    if name == cfg["default"]:
        cfg.pop("base", None)
    else:
        cfg["base"] = base
    sync(assembly)


def rename(assembly: Assembly, name: str, new_name: str) -> None:
    new_name = new_name.strip()
    _require(assembly, name)
    if not new_name:
        raise ConfigError("組態名稱不可只有空白")
    cfg = _ensure(assembly)
    if new_name != name and new_name in cfg["items"]:
        raise ConfigError(f"已經有名為「{new_name}」的組態")
    cfg["items"] = {(new_name if k == name else k): v for k, v in cfg["items"].items()}
    for key in ("default", "active"):
        if cfg[key] == name:
            cfg[key] = new_name


def delete(assembly: Assembly, name: str) -> None:
    _require(assembly, name)
    cfg = assembly.configs
    if not cfg or name == cfg["default"]:
        raise ConfigError("預設組態不可刪除")
    if name == cfg["active"]:
        raise ConfigError("使用中的組態不可刪除，請先切換到別的組態")
    del cfg["items"][name]
    if len(cfg["items"]) == 1:  # only the default one is left: the assembly is a plain one again
        assembly.configs = {}


def set_override(assembly: Assembly, name: str, group: str, item_id: str, key: str, value: Any, clear: bool = False) -> None:
    """Set (or ``clear`` = follow the default) one value of configuration ``name`` without activating it."""
    _require(assembly, name)
    if group not in ("comp", "mate"):
        raise ConfigError("kind 不正確")
    if key not in (COMPONENT_KEYS if group == "comp" else MATE_KEYS):
        raise ConfigError(f"不能設定 {key!r}")
    if item_id not in _live(assembly)[group]:
        raise ConfigError(f"找不到{'零組件' if group == 'comp' else '結合'} '{item_id}'")
    cfg = _ensure(assembly)
    sync(assembly)
    base = _base_state(assembly)
    if name == cfg["active"]:
        live = _live(assembly)
        wanted = base[group][item_id][key] if clear else value
        live[group][item_id][key] = wanted
        _apply(assembly, live)
        sync(assembly)
        return
    overrides = cfg["items"][name]["overrides"].setdefault(group, {}).setdefault(item_id, {})
    if clear:
        overrides.pop(key, None)
    else:
        overrides[key] = value
    if not overrides:
        del cfg["items"][name]["overrides"][group][item_id]


def summary(assembly: Assembly) -> list[dict[str, Any]]:
    cfg = assembly.configs
    out = []
    for name in names(assembly):
        item = cfg["items"][name] if cfg else {"description": "", "overrides": {}}
        count = sum(len(v) for v in item["overrides"].values())
        out.append({
            "name": name, "active": name == active_name(assembly), "default": (not cfg) or name == cfg["default"],
            "description": item["description"], "overrides": count,
        })
    return out


# -- 顯示狀態 -------------------------------------------------------------------------------------------


def _display(assembly: Assembly) -> dict[str, Any]:
    if not assembly.display_states:
        assembly.display_states = {
            "default": DEFAULT_NAME, "active": DEFAULT_NAME, "items": {DEFAULT_NAME: {"hidden": [], "appearance": {}}},
        }
    return assembly.display_states


def display_names(assembly: Assembly) -> list[str]:
    ds = assembly.display_states
    if not ds:
        return [DEFAULT_NAME]
    return [ds["default"], *[n for n in ds["items"] if n != ds["default"]]]


def display_active(assembly: Assembly) -> str:
    return assembly.display_states.get("active", DEFAULT_NAME) if assembly.display_states else DEFAULT_NAME


def _display_require(assembly: Assembly, name: str) -> None:
    if name not in display_names(assembly):
        raise ConfigError(f"找不到顯示狀態「{name}」（有：{'、'.join(display_names(assembly))}）")


def display_add(assembly: Assembly, name: str, copy_from: str | None = None) -> str:
    name = name.strip()
    if not name:
        raise ConfigError("顯示狀態名稱不可只有空白")
    ds = _display(assembly)
    if name in ds["items"]:
        raise ConfigError(f"已經有名為「{name}」的顯示狀態")
    source = copy_from or ds["active"]
    _display_require(assembly, source)
    ds["items"][name] = copy.deepcopy(ds["items"][source])
    return name


def display_activate(assembly: Assembly, name: str) -> None:
    _display_require(assembly, name)
    if assembly.display_states:
        assembly.display_states["active"] = name


def display_rename(assembly: Assembly, name: str, new_name: str) -> None:
    new_name = new_name.strip()
    _display_require(assembly, name)
    if not new_name:
        raise ConfigError("顯示狀態名稱不可只有空白")
    ds = _display(assembly)
    if new_name != name and new_name in ds["items"]:
        raise ConfigError(f"已經有名為「{new_name}」的顯示狀態")
    ds["items"] = {(new_name if k == name else k): v for k, v in ds["items"].items()}
    for key in ("default", "active"):
        if ds[key] == name:
            ds[key] = new_name


def display_delete(assembly: Assembly, name: str) -> None:
    _display_require(assembly, name)
    ds = assembly.display_states
    if not ds or name == ds["default"]:
        raise ConfigError("預設顯示狀態不可刪除")
    if name == ds["active"]:
        raise ConfigError("使用中的顯示狀態不可刪除，請先切換到別的顯示狀態")
    del ds["items"][name]
    if len(ds["items"]) == 1:
        assembly.display_states = {}


def display_set(
    assembly: Assembly, name: str, component_ids: list[str], *, hidden: bool | None = None,
    color: str | None = None, opacity: float | None = None, clear: bool = False,
) -> None:
    """Hide/show components and set their colour / opacity in display state ``name`` (``clear`` = back to normal)."""
    _display_require(assembly, name)
    known = {c.id for c in assembly.components}
    for cid in component_ids:
        if cid not in known:
            raise ConfigError(f"找不到零組件 '{cid}'")
    if color is not None and not _COLOR.match(color):
        raise ConfigError("顏色必須是 #RRGGBB")
    if opacity is not None and not 0.0 <= opacity <= 1.0:
        raise ConfigError("透明度必須在 0～1 之間（1＝不透明）")
    state = _display(assembly)["items"][name]
    for cid in component_ids:
        if clear:
            if cid in state["hidden"]:
                state["hidden"].remove(cid)
            state["appearance"].pop(cid, None)
            continue
        if hidden is True and cid not in state["hidden"]:
            state["hidden"].append(cid)
        if hidden is False and cid in state["hidden"]:
            state["hidden"].remove(cid)
        look = state["appearance"].setdefault(cid, {})
        if color is not None:
            look["color"] = color.upper()
        if opacity is not None:
            look["opacity"] = float(opacity)
        if not look:
            del state["appearance"][cid]


def display_effective(assembly: Assembly, name: str | None = None) -> dict[str, dict[str, Any]]:
    """Per component: ``{"hidden": bool, "color": "#RRGGBB" | None, "opacity": float | None}`` in display state ``name``."""
    name = name or display_active(assembly)
    _display_require(assembly, name)
    state = assembly.display_states["items"][name] if assembly.display_states else {"hidden": [], "appearance": {}}
    out = {}
    for component in assembly.components:
        look = state["appearance"].get(component.id, {})
        out[component.id] = {
            "hidden": component.id in state["hidden"], "color": look.get("color"), "opacity": look.get("opacity"),
        }
    return out
