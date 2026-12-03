"""Part configurations (設定組態): one part, several variants (SolidWorks' ConfigurationManager).

Model
-----
A part always has the *base* configuration (預設; renamable, never deletable) and any number of further ones. Each
non-base configuration stores only its **overrides** against the base: parameter-table values, individual feature
parameters (by top-level key), feature suppression, the material and a description.

The live part (``Part.features`` / ``Part.params`` / ``Part.material``) always holds the data of the **active**
configuration, so the rebuild engine, the property forms, the dimension overlay and every other reader work unchanged.
While a non-base configuration is active the part keeps a snapshot of the base data (``PartConfigs._base``); the
overrides of the active configuration are the difference between the live data and that snapshot, recomputed whenever the
part is serialized (``sync``). Any command that edits the live data therefore edits "this configuration" only; the few
commands that offer 「此組態／所有組態」 call ``materialize_others`` / ``commit_all`` around the edit.

Serialized (``Part.to_dict``): the features / params / material keys hold the *base* data (so the file is plain for old
readers), and ``configurations`` holds ``{"active": name, "items": [base, other, ...]}``. A part with only the default
configuration writes nothing extra.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from shincad.core.params import ParameterTable

if TYPE_CHECKING:
    from shincad.core.document import Part

__all__ = [
    "DEFAULT_CONFIG_NAME",
    "ConfigError",
    "Configuration",
    "PartConfigs",
    "check_config_name",
]

DEFAULT_CONFIG_NAME = "預設"
MAX_NAME_LENGTH = 64


class ConfigError(ValueError):
    """A configuration operation that cannot be done (the message is user-facing, zh-TW)."""


def check_config_name(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ConfigError("組態名稱不可空白")
    if name != name.strip():
        raise ConfigError(f"組態名稱前後不可有空白：{name!r}")
    if len(name) > MAX_NAME_LENGTH:
        raise ConfigError(f"組態名稱太長（最多 {MAX_NAME_LENGTH} 字）")
    return name


@dataclass
class Configuration:
    """One configuration; the base one carries only a name and a description."""

    name: str
    description: str = ""
    #: parameter-table overrides: name -> raw value
    params: dict[str, Any] = field(default_factory=dict)
    #: feature parameter overrides: feature id -> {"set": {key: value}, "remove": [key, ...]}
    features: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: suppression overrides: feature id -> suppressed
    suppressed: dict[str, bool] = field(default_factory=dict)
    #: ``material`` overrides the base material (``material`` None with it set = no material in this configuration)
    has_material: bool = False
    material: dict[str, Any] | None = None

    def copy(self, name: str | None = None) -> "Configuration":
        other = copy.deepcopy(self)
        if name is not None:
            other.name = name
        return other

    def override_count(self) -> int:
        return (
            len(self.params) + sum(len(v.get("set", {})) + len(v.get("remove", [])) for v in self.features.values())
            + len(self.suppressed) + (1 if self.has_material else 0)
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"name": self.name}
        if self.description:
            data["description"] = self.description
        if self.params:
            data["params"] = copy.deepcopy(self.params)
        if self.features:
            data["features"] = copy.deepcopy(self.features)
        if self.suppressed:
            data["suppressed"] = dict(self.suppressed)
        if self.has_material:
            data["material"] = copy.deepcopy(self.material)
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Configuration":
        if not isinstance(d, dict):
            raise ValueError("組態記錄必須是物件")
        name = check_config_name(d.get("name"))
        description = d.get("description", "")
        if not isinstance(description, str):
            raise ValueError(f"組態 {name!r} 的 description 必須是字串")
        params = d.get("params", {})
        features = d.get("features", {})
        suppressed = d.get("suppressed", {})
        if not isinstance(params, dict) or not isinstance(features, dict) or not isinstance(suppressed, dict):
            raise ValueError(f"組態 {name!r} 的 params／features／suppressed 必須是物件")
        clean_features: dict[str, dict[str, Any]] = {}
        for fid, entry in features.items():
            if not isinstance(entry, dict):
                raise ValueError(f"組態 {name!r} 的特徵覆寫 {fid!r} 必須是物件")
            clean_features[str(fid)] = {
                "set": copy.deepcopy(entry.get("set", {})),
                "remove": [str(k) for k in entry.get("remove", [])],
            }
        material = d.get("material")
        return cls(
            name=name,
            description=description,
            params=copy.deepcopy(params),
            features=clean_features,
            suppressed={str(k): bool(v) for k, v in suppressed.items()},
            has_material="material" in d,
            material=copy.deepcopy(material) if isinstance(material, dict) else None,
        )


@dataclass
class _Data:
    """The configuration-sensitive data of a part: parameter table, per-feature (params, suppressed), material."""

    params: dict[str, Any]
    features: dict[str, tuple[dict[str, Any], bool]]
    material: dict[str, Any] | None


# -- the rebuild cache --------------------------------------------------------------------------------------------------
# Switching between configurations rebuilds the part; remembering the last few results (keyed by the full content that
# the build depends on) makes switching back to a configuration instant. Only parts with several configurations use it.

_CACHE_LIMIT = 8
_cache: "OrderedDict[str, tuple]" = OrderedDict()


def cache_clear() -> None:
    _cache.clear()


def state_key(part: "Part") -> str:
    payload = [
        [[f.id, f.type, f.name, f.params, f.suppressed] for f in part.features],
        part.params.to_dict(),
        part.rollback,
    ]
    text = json.dumps(payload, sort_keys=True, default=repr, ensure_ascii=False)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def cache_get(key: str) -> tuple | None:
    entry = _cache.get(key)
    if entry is not None:
        _cache.move_to_end(key)
    return entry


def cache_put(key: str, entry: tuple) -> None:
    _cache[key] = entry
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_LIMIT:
        _cache.popitem(last=False)


# -- the per-part state -------------------------------------------------------------------------------------------------

#: Item descriptors for the 此組態／所有組態 helpers: ("param", name) | ("feature", feature id, key) |
#: ("suppressed", feature id) | ("material",)
Item = tuple


class PartConfigs:
    """The configurations of one part (``part.configs``)."""

    def __init__(self, part: "Part") -> None:
        self.part = part
        self.items: list[Configuration] = [Configuration(DEFAULT_CONFIG_NAME)]
        self.active: str = DEFAULT_CONFIG_NAME
        #: the base data while a non-base configuration is active (live data = base + that configuration's overrides)
        self._base: _Data | None = None

    # -- lookup ----------------------------------------------------------------------------------------------------

    @property
    def base(self) -> Configuration:
        return self.items[0]

    @property
    def multi(self) -> bool:
        return len(self.items) > 1

    @property
    def base_active(self) -> bool:
        return self.active == self.items[0].name

    def names(self) -> list[str]:
        return [c.name for c in self.items]

    def get(self, name: str) -> Configuration:
        for config in self.items:
            if config.name == name:
                return config
        raise ConfigError(f"找不到組態 {name!r}（現有：{'、'.join(self.names())}）")

    def has(self, name: str) -> bool:
        return any(c.name == name for c in self.items)

    def active_config(self) -> Configuration:
        return self.get(self.active)

    def is_default(self) -> bool:
        """True when nothing beyond the plain single default configuration exists (nothing to write)."""
        return not self.multi and self.base.name == DEFAULT_CONFIG_NAME and not self.base.description

    @property
    def description(self) -> str:
        return self.active_config().description

    # -- snapshots -------------------------------------------------------------------------------------------------

    def _snapshot_live(self) -> _Data:
        part = self.part
        return _Data(
            part.params.to_dict(),
            {f.id: (copy.deepcopy(f.params), bool(f.suppressed)) for f in part.features},
            copy.deepcopy(part.material),
        )

    def _write_live(self, data: _Data) -> None:
        part = self.part
        for name in part.params.names():
            part.params.delete(name)
        for name, value in data.params.items():
            part.params.set(name, value)
        for feature in part.features:
            entry = data.features.get(feature.id)
            if entry is not None:
                feature.params = copy.deepcopy(entry[0])
                feature.suppressed = entry[1]
        part.material = copy.deepcopy(data.material)

    @staticmethod
    def _overlay(data: _Data, config: Configuration) -> _Data:
        """``data`` (modified in place) with the overrides of ``config`` applied; unknown targets are skipped."""
        for name, value in config.params.items():
            if name in data.params:
                data.params[name] = copy.deepcopy(value)
        for fid, entry in config.features.items():
            if fid not in data.features:
                continue
            params = data.features[fid][0]
            for key, value in entry.get("set", {}).items():
                params[key] = copy.deepcopy(value)
            for key in entry.get("remove", []):
                params.pop(key, None)
        for fid, value in config.suppressed.items():
            if fid in data.features:
                data.features[fid] = (data.features[fid][0], bool(value))
        if config.has_material:
            data.material = copy.deepcopy(config.material)
        return data

    def sync(self) -> None:
        """Capture the overrides of the active (non-base) configuration from the live data."""
        base = self._base
        if base is None:
            return
        part = self.part
        config = self.active_config()
        live_ids = {f.id for f in part.features}
        for feature in part.features:
            if feature.id not in base.features:  # added while this configuration was active: shared by all
                base.features[feature.id] = (copy.deepcopy(feature.params), bool(feature.suppressed))
        for fid in [fid for fid in base.features if fid not in live_ids]:
            del base.features[fid]
        live_params = part.params.to_dict()
        for name in [n for n in base.params if n not in live_params]:  # deleted: gone from every configuration
            del base.params[name]
            for other in self.items:
                other.params.pop(name, None)
        for name, value in live_params.items():
            if name not in base.params:
                base.params[name] = value
        config.params = {n: copy.deepcopy(v) for n, v in live_params.items() if v != base.params[n]}
        features: dict[str, dict[str, Any]] = {}
        suppressed: dict[str, bool] = {}
        for feature in part.features:
            base_params, base_suppressed = base.features[feature.id]
            changed = {k: copy.deepcopy(v) for k, v in feature.params.items() if k not in base_params or base_params[k] != v}
            removed = [k for k in base_params if k not in feature.params]
            if changed or removed:
                features[feature.id] = {"set": changed, "remove": removed}
            if bool(feature.suppressed) != base_suppressed:
                suppressed[feature.id] = bool(feature.suppressed)
        config.features = features
        config.suppressed = suppressed
        if part.material != base.material:
            config.has_material = True
            config.material = copy.deepcopy(part.material)
        else:
            config.has_material = False
            config.material = None

    # -- serialization ---------------------------------------------------------------------------------------------

    def base_data(self) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any] | None]:
        """(feature dicts, parameter table, material) of the *base* configuration, for ``Part.to_dict``."""
        part = self.part
        if self._base is None:
            return [f.to_dict() for f in part.features], part.params.to_dict(), copy.deepcopy(part.material)
        self.sync()
        base = self._base
        features = []
        for feature in part.features:
            params, suppressed = base.features[feature.id]
            record = feature.to_dict()
            record["params"] = copy.deepcopy(params)
            record["suppressed"] = suppressed
            features.append(record)
        return features, dict(base.params), copy.deepcopy(base.material)

    def to_dict(self) -> dict[str, Any] | None:
        if self.is_default():
            return None
        self.sync()
        return {"active": self.active, "items": [c.to_dict() for c in self.items]}

    def load(self, raw: Any) -> None:
        """Restore from ``Part.from_dict``; the live data holds the base at that point."""
        if raw is None:
            return
        if not isinstance(raw, dict) or not isinstance(raw.get("items"), list) or not raw["items"]:
            raise ValueError("configurations 必須是含 items 清單的物件")
        items = [Configuration.from_dict(item) for item in raw["items"]]
        names = [c.name for c in items]
        if len(set(names)) != len(names):
            raise ValueError("組態名稱不可重複")
        base = items[0]
        base.params, base.features, base.suppressed, base.has_material, base.material = {}, {}, {}, False, None
        self.items = items
        self.active = base.name
        self._base = None
        target = raw.get("active")
        if isinstance(target, str) and target in names and target != base.name:
            self._enter(self.get(target))

    def _enter(self, config: Configuration) -> None:
        base = self._snapshot_live()
        self._write_live(self._overlay(copy.deepcopy(base), config))
        self._base = base
        self.active = config.name

    def _leave(self) -> None:
        self.sync()
        assert self._base is not None
        self._write_live(self._base)
        self._base = None
        self.active = self.base.name

    # -- operations ------------------------------------------------------------------------------------------------

    def activate(self, name: str) -> None:
        config = self.get(name)
        if config.name == self.active:
            return
        if self._base is not None:
            self._leave()
        if config is not self.base:
            self._enter(config)
        self.active = config.name

    @contextmanager
    def editing(self, name: str | None) -> Iterator[None]:
        """Make ``name`` the active configuration for the duration (edits land in it), then switch back."""
        previous = self.active
        if name is None or name == previous:
            yield
            return
        self.activate(name)
        try:
            yield
        finally:
            self.activate(previous)

    def add(self, name: str, description: str = "", copy_from: str | None = None) -> Configuration:
        """A new configuration: a copy of ``copy_from`` (default: the active one)."""
        check_config_name(name)
        if self.has(name):
            raise ConfigError(f"已經有名稱是 {name!r} 的組態")
        self.sync()
        source = self.get(copy_from or self.active)
        config = source.copy(name) if source is not self.base else Configuration(name)
        config.description = description or ""
        self.items.append(config)
        return config

    def rename(self, name: str, new_name: str) -> None:
        check_config_name(new_name)
        config = self.get(name)
        if new_name != name and self.has(new_name):
            raise ConfigError(f"已經有名稱是 {new_name!r} 的組態")
        config.name = new_name
        if self.active == name:
            self.active = new_name

    def delete(self, name: str) -> None:
        config = self.get(name)
        if config is self.base:
            raise ConfigError(f"預設組態「{name}」不可刪除")
        if name == self.active:
            raise ConfigError(f"組態「{name}」正在使用中，請先切換到其他組態")
        self.items.remove(config)

    def forget_feature(self, feature_id: str) -> None:
        """A feature was deleted: drop what the configurations stored about it."""
        for config in self.items:
            config.features.pop(feature_id, None)
            config.suppressed.pop(feature_id, None)
        if self._base is not None:
            self._base.features.pop(feature_id, None)

    # -- 此組態／所有組態 -----------------------------------------------------------------------------------------------

    def _live_item(self, item: Item) -> tuple[bool, Any]:
        part = self.part
        kind = item[0]
        if kind == "param":
            return (item[1] in part.params, part.params.raw(item[1]) if item[1] in part.params else None)
        if kind == "feature":
            params = part.find(item[1]).params
            return (item[2] in params, copy.deepcopy(params.get(item[2])))
        if kind == "suppressed":
            return (True, bool(part.find(item[1]).suppressed))
        return (True, copy.deepcopy(part.material))

    @staticmethod
    def _set_override(config: Configuration, item: Item, present: bool, value: Any) -> None:
        kind = item[0]
        if kind == "param":
            if present:
                config.params[item[1]] = copy.deepcopy(value)
        elif kind == "feature":
            entry = config.features.setdefault(item[1], {"set": {}, "remove": []})
            key = item[2]
            if present:
                entry["set"][key] = copy.deepcopy(value)
                if key in entry["remove"]:
                    entry["remove"].remove(key)
            else:
                entry["set"].pop(key, None)
                if key not in entry["remove"]:
                    entry["remove"].append(key)
        elif kind == "suppressed":
            config.suppressed[item[1]] = bool(value)
        else:
            config.has_material = True
            config.material = copy.deepcopy(value)

    @staticmethod
    def _has_override(config: Configuration, item: Item) -> bool:
        kind = item[0]
        if kind == "param":
            return item[1] in config.params
        if kind == "feature":
            entry = config.features.get(item[1], {})
            return item[2] in entry.get("set", {}) or item[2] in entry.get("remove", [])
        if kind == "suppressed":
            return item[1] in config.suppressed
        return config.has_material

    @staticmethod
    def _drop_override(config: Configuration, item: Item) -> None:
        kind = item[0]
        if kind == "param":
            config.params.pop(item[1], None)
        elif kind == "feature":
            entry = config.features.get(item[1])
            if entry is not None:
                entry["set"].pop(item[2], None)
                if item[2] in entry["remove"]:
                    entry["remove"].remove(item[2])
                if not entry["set"] and not entry["remove"]:
                    del config.features[item[1]]
        elif kind == "suppressed":
            config.suppressed.pop(item[1], None)
        else:
            config.has_material = False
            config.material = None

    def materialize_others(self, items: list[Item]) -> None:
        """Before editing the base with 「此組態」: the other configurations keep today's value as an explicit override."""
        if self._base is not None:
            raise ConfigError("materialize_others 只能在預設組態啟用時使用")
        for item in items:
            present, value = self._live_item(item)
            for config in self.items[1:]:
                if not self._has_override(config, item):
                    self._set_override(config, item, present, value)

    def commit_all(self, items: list[Item]) -> None:
        """After editing a non-base configuration with 「所有組態」: the value becomes the base, no override survives."""
        base = self._base
        if base is None:
            return
        for item in items:
            present, value = self._live_item(item)
            kind = item[0]
            if kind == "param":
                if present:
                    base.params[item[1]] = value
            elif kind == "feature":
                params = base.features[item[1]][0]
                if present:
                    params[item[2]] = copy.deepcopy(value)
                else:
                    params.pop(item[2], None)
            elif kind == "suppressed":
                base.features[item[1]] = (base.features[item[1]][0], bool(value))
            else:
                base.material = copy.deepcopy(value)
            for config in self.items:
                if config.name != self.active:
                    self._drop_override(config, item)

    def reset_to_base(self, items: list[Item]) -> None:
        """The active non-base configuration inherits ``items`` from the base again (live data back to the base value)."""
        base = self._base
        if base is None:
            raise ConfigError("預設組態沒有可清除的覆寫")
        part = self.part
        for item in items:
            kind = item[0]
            if kind == "param":
                if item[1] in base.params:
                    part.params.set(item[1], base.params[item[1]])
            elif kind == "feature":
                params = base.features[item[1]][0]
                feature = part.find(item[1])
                if item[2] in params:
                    feature.params[item[2]] = copy.deepcopy(params[item[2]])
                else:
                    feature.params.pop(item[2], None)
            elif kind == "suppressed":
                part.find(item[1]).suppressed = base.features[item[1]][1]
            else:
                part.material = copy.deepcopy(base.material)

    # -- reading another configuration ------------------------------------------------------------------------------

    def data_of(self, name: str) -> _Data:
        """The effective data of configuration ``name`` (a copy; works for any configuration)."""
        config = self.get(name)
        if name == self.active:
            return self._snapshot_live()
        self.sync()
        base = self._base if self._base is not None else self._snapshot_live()
        copy_of = _Data(dict(base.params), {k: (copy.deepcopy(v[0]), v[1]) for k, v in base.features.items()}, copy.deepcopy(base.material))
        return copy_of if config is self.base else self._overlay(copy_of, config)

    def override_items(self, name: str) -> int:
        """How many values the configuration overrides (for display)."""
        config = self.get(name)
        if name == self.active:
            self.sync()
        return config.override_count()


SCOPES = ("auto", "this", "all")


@contextmanager
def scoped_edit(part: "Part", scope: str, items: list[Item]) -> Iterator[None]:
    """Wrap an edit of the live data with SolidWorks' 此組態／所有組態.

    ``this``: only the active configuration changes (editing the base keeps the others' values as overrides);
    ``all``: the value becomes the base value and no configuration overrides it; ``auto``: ``this`` while a non-base
    configuration is active (the edit simply becomes its override), ``all`` while the base is. A part with a single
    configuration is not affected at all.
    """
    configs = part.configs
    active = bool(configs.multi and items)
    if active and configs.base_active and scope == "this":
        configs.materialize_others(items)
    yield
    if active and not configs.base_active and scope == "all":
        configs.commit_all(items)
