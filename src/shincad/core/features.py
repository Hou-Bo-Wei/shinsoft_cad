"""Feature data model and feature type registry.

A ``Feature`` is the persisted, serializable record (what goes into ``.shcad``).
A ``FeatureType`` is the registered behavior: parameter schema plus a ``build``
callable that turns parameters into geometry via a ``BuildContext``.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import cadquery

from shincad.core.params import ParameterError, ParameterTable

__all__ = [
    "BuildContext",
    "Feature",
    "FeatureError",
    "FeatureType",
    "get_feature_type",
    "list_feature_types",
    "register_feature_type",
]


class FeatureError(Exception):
    """Raised when a feature cannot be built; the message is user-facing."""


@dataclass
class Feature:
    """Serializable feature record."""

    id: str
    type: str
    name: str
    params: dict[str, Any]
    suppressed: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dict (params deep-copied)."""
        return {
            "id": self.id,
            "type": self.type,
            "name": self.name,
            "params": copy.deepcopy(self.params),
            "suppressed": bool(self.suppressed),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Feature":
        """Deserialize; raises ValueError when required keys are invalid."""
        if not isinstance(d, dict):
            raise ValueError(f"feature record must be an object, got {type(d).__name__}")
        missing = [key for key in ("id", "type", "name") if key not in d or d[key] is None]
        if missing:
            raise ValueError(f"feature record is missing required keys: {', '.join(missing)}")
        for key in ("id", "type", "name"):
            value = d[key]
            if not isinstance(value, str) or not value:
                raise ValueError(f"feature {key!r} must be a non-empty string, got {value!r}")
        if "params" not in d:
            raise ValueError("feature record is missing required keys: params")
        if not isinstance(d["params"], dict):
            raise ValueError(f"feature {d['id']!r}: params must be an object")
        suppressed = d.get("suppressed", False)
        if not isinstance(suppressed, bool):
            raise ValueError(f"feature {d['id']!r}: suppressed must be a boolean")
        return cls(
            id=d["id"],
            type=d["type"],
            name=d["name"],
            params=copy.deepcopy(d["params"]),
            suppressed=suppressed,
        )


class BuildContext:
    """Per-feature build context: current shape, feature, parameter table."""

    def __init__(
        self,
        params: ParameterTable,
        feature: Feature,
        shape: cadquery.Shape | None,
    ) -> None:
        self.table = params
        self.feature = feature
        self.shape = shape

    def num(self, key: str, default: float | None = None) -> float:
        """Evaluate ``feature.params[key]`` via the table; FeatureError on failure."""
        if key not in self.feature.params:
            if default is None:
                raise FeatureError(f"特徵 {self.feature.name!r} 缺少必要的數值參數 {key!r}")
            return _require_finite(self._coerce(default), key, self.feature.name)
        return self._evaluate(key)

    def positive(self, key: str, default: float | None = None) -> float:
        """Like :meth:`num` but the value must be a finite positive number."""
        value = self.num(key, default)
        if not (math.isfinite(value) and value > 0):
            raise FeatureError(
                f"特徵 {self.feature.name!r} 的參數 {key!r} 必須是有限的正數，目前為 {value!r}"
            )
        return value

    def choice(self, key: str, allowed: tuple[str, ...], default: str) -> str:
        """Read a choice parameter; FeatureError when the value is not allowed."""
        if key not in self.feature.params:
            return default
        value = self.feature.params[key]
        if not isinstance(value, str) or value not in allowed:
            allowed_text = "、".join(allowed)
            raise FeatureError(
                f"特徵 {self.feature.name!r} 的參數 {key!r} 必須是 {allowed_text} 之一，目前為 {value!r}"
            )
        return value

    def _evaluate(self, key: str) -> float:
        raw = self.feature.params[key]
        try:
            value = self.table.evaluate(raw)
        except ParameterError as exc:
            raise FeatureError(f"特徵 {self.feature.name!r} 的參數 {key!r} 無效：{exc}") from None
        if not math.isfinite(value):
            raise FeatureError(f"特徵 {self.feature.name!r} 的參數 {key!r} 必須是有限數值，目前為 {value!r}")
        return value

    @staticmethod
    def _coerce(default: object) -> float:
        try:
            return float(default)  # type: ignore[arg-type]
        except (TypeError, ValueError, OverflowError):
            raise FeatureError(f"default value {default!r} is not a valid number") from None


def _require_finite(value: float, key: str, feature_name: str) -> float:
    if not math.isfinite(value):
        raise FeatureError(
            f"特徵 {feature_name!r} 的參數 {key!r} 必須是有限數值，目前為 {value!r}"
        )
    return value


@dataclass(frozen=True)
class FeatureType:
    """Registered feature behavior: display label, params schema, build callable."""

    name: str
    label: str
    schema: dict
    build: Callable[[BuildContext], cadquery.Shape]


_REGISTRY: dict[str, FeatureType] = {}


def register_feature_type(ft: FeatureType, *, replace: bool = False) -> None:
    """Register a feature type; duplicates raise ValueError unless replace=True."""
    if not isinstance(ft, FeatureType):
        raise TypeError(f"register_feature_type expects a FeatureType, got {type(ft).__name__}")
    if ft.name in _REGISTRY and not replace:
        raise ValueError(f"feature type {ft.name!r} is already registered")
    _REGISTRY[ft.name] = ft


def get_feature_type(name: str) -> FeatureType:
    """Look up a registered feature type; raises KeyError when unknown."""
    if not isinstance(name, str) or name not in _REGISTRY:
        raise KeyError(f"unknown feature type: {name!r}")
    return _REGISTRY[name]


def list_feature_types() -> list[FeatureType]:
    """Return all registered feature types in registration order."""
    return list(_REGISTRY.values())
