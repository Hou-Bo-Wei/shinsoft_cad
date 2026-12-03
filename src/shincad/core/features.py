"""Feature data model and feature type registry.

A ``Feature`` is the persisted, serializable record (what goes into ``.shcad``).
A ``FeatureType`` is the registered behavior: parameter schema plus a ``build``
callable that turns parameters into geometry via a ``BuildContext``.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import cadquery

from shincad import _plugins
from shincad.core.params import ParameterError, ParameterTable

__all__ = [
    "BuildContext",
    "Feature",
    "FeatureError",
    "FeatureType",
    "get_feature_type",
    "list_feature_types",
    "register_feature_type",
    "unknown_type_message",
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


class _UpstreamRecords(Mapping[str, Feature]):
    """Read-only view of earlier feature records; every access returns a copy.

    Handing out the stored records would let one feature type change what the
    later ones read.
    """

    def __init__(self, records: Mapping[str, Feature]) -> None:
        self._records = dict(records)

    def __getitem__(self, feature_id: str) -> Feature:
        return copy.deepcopy(self._records[feature_id])

    def __contains__(self, feature_id: object) -> bool:
        return feature_id in self._records

    def __iter__(self) -> Iterator[str]:
        return iter(self._records)

    def __len__(self) -> int:
        return len(self._records)


class BuildContext:
    """Per-feature build context: current shape, feature, parameter table.

    ``upstream`` maps feature id -> record of every earlier feature that built
    successfully in the same rebuild pass. Each access (indexing, ``get``,
    ``values``, ``upstream_feature``) returns a fresh deep copy, so changes to
    it reach neither the document nor any other reader. ``upstream_feature``
    raises ``FeatureError`` when the id is missing.
    """

    def __init__(
        self,
        params: ParameterTable,
        feature: Feature,
        shape: cadquery.Shape | None,
        upstream: Mapping[str, Feature] | None = None,
        unavailable_reason: Callable[[str], str] | None = None,
        resolved: Mapping[str, dict] | None = None,
        traces: Mapping[str, tuple[cadquery.Shape | None, cadquery.Shape]] | None = None,
    ) -> None:
        self.table = params
        self.feature = feature
        self.shape = shape
        # an existing view is reused: rewrapping it would copy every record
        self.upstream: Mapping[str, Feature] = (
            upstream
            if isinstance(upstream, _UpstreamRecords)
            else _UpstreamRecords(upstream or {})
        )
        self.unavailable_reason = unavailable_reason
        # data computed by earlier non-geometry features (resolved sketch planes,
        # reference planes and axes), keyed by feature id
        self._resolved: Mapping[str, dict] = resolved if resolved is not None else {}
        # (shape before, shape after) of every earlier feature that produced geometry
        self._traces: Mapping[str, tuple[cadquery.Shape | None, cadquery.Shape]] = (
            traces if traces is not None else {}
        )

    def with_feature(self, feature: Feature) -> "BuildContext":
        """A context for ``feature`` (e.g. with defaults applied) sharing everything else."""
        return BuildContext(
            self.table, feature, self.shape, self.upstream, self.unavailable_reason, self._resolved,
            self._traces,
        )

    def upstream_trace(self, feature_id: str) -> tuple[cadquery.Shape | None, cadquery.Shape]:
        """``(shape before, shape after)`` of an earlier feature that produced geometry.

        Patterns and mirrors use it to find out what the feature added or removed.
        ``FeatureError`` when the feature is missing or produced no geometry.
        """
        if not isinstance(feature_id, str) or feature_id not in self.upstream:
            raise FeatureError(self._missing_message(feature_id))
        if feature_id not in self._traces:
            name = self.upstream[feature_id].name
            raise FeatureError(f"特徵 {self.feature.name!r}：特徵 {name!r} 沒有產生實體，不能複製排列或鏡射")
        return self._traces[feature_id]

    def upstream_resolved(self, feature_id: str) -> dict:
        """Deep copy of the data an earlier non-geometry feature resolved.

        ``FeatureError`` when the feature is missing or produced no data.
        """
        if feature_id not in self._resolved or feature_id not in self.upstream:
            raise FeatureError(self._missing_message(feature_id))
        return copy.deepcopy(self._resolved[feature_id])

    def publish_resolved(self, data: dict) -> None:
        """Keep ``data`` as this feature's resolved data although it builds geometry.

        Non-geometry features return their data from ``build``; a geometry feature that also has data later features
        read (the weldment members and their cut list) publishes it here, at the end of a successful build.
        """
        if isinstance(self._resolved, dict):
            self._resolved[self.feature.id] = copy.deepcopy(data)

    def upstream_feature(self, feature_id: str) -> Feature:
        """Return a deep copy of the successful earlier feature with ``feature_id``."""
        if not isinstance(feature_id, str) or feature_id not in self.upstream:
            raise FeatureError(self._missing_message(feature_id))
        return self.upstream[feature_id]

    def _missing_message(self, feature_id: object) -> str:
        prefix = f"特徵 {self.feature.name!r} 找不到上游特徵 {feature_id!r}"
        if self.unavailable_reason is not None:
            return f"{prefix}（{self.unavailable_reason(str(feature_id))}）"
        return f"{prefix}（不存在、不是先前的特徵，或該特徵未成功建構）"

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
    """Registered feature behavior: display label, params schema, build callable.

    ``produces_geometry`` is False for feature types that only record data
    (e.g. a sketch); their build never sees shape combination and a
    successful build keeps the current shape unchanged. Such a build may
    return a JSON-style ``dict``: it becomes the feature's *resolved data*
    (``Part.resolved``, ``BuildContext.upstream_resolved``), e.g. the plane a
    face sketch ended up on or the position of a reference plane.

    ``description`` (zh-TW) explains what the type builds and how its
    parameters place geometry; it is shown to the LLM with the schema.
    ``tool_schema`` optionally replaces ``schema`` in LLM tool definitions when
    the parameters need more structure spelled out than validation checks
    (validation always uses ``schema``).
    """

    name: str
    label: str
    schema: dict
    build: Callable[[BuildContext], Any]
    produces_geometry: bool = True
    description: str = ""
    tool_schema: dict | None = None
    #: Maps a feature's params to the name stem of new features of this type
    #: (SolidWorks terms such as 伸長填料 / 伸長除料); ``label`` when not given.
    label_for: Callable[[dict], str] | None = None
    #: True for the surface features (曲面): they get the whole part shape, surface bodies included. Other
    #: geometry features are built on the solids only and the surface bodies are put back after them.
    surface_aware: bool = False

    def display_label(self, params: dict | None = None) -> str:
        """Label that depends on the parameters (e.g. fill vs. cut), else ``label``."""
        if self.label_for is not None:
            try:
                return self.label_for(params or {})
            except Exception:  # noqa: BLE001  (a naming helper must never break a command)
                pass
        return self.label

    def documented_schema(self) -> dict:
        """The schema to show the LLM: ``tool_schema`` when given, else ``schema``."""
        return self.tool_schema if self.tool_schema is not None else self.schema


_REGISTRY: dict[str, FeatureType] = {}


def register_feature_type(ft: FeatureType, *, replace: bool = False) -> None:
    """Register a feature type; duplicates raise ValueError unless replace=True."""
    if not isinstance(ft, FeatureType):
        raise TypeError(f"register_feature_type expects a FeatureType, got {type(ft).__name__}")
    if ft.name in _REGISTRY and not replace:
        raise ValueError(f"feature type {ft.name!r} is already registered")
    _REGISTRY[ft.name] = ft


def get_feature_type(name: str) -> FeatureType:
    """Look up a registered feature type; raises KeyError when unknown.

    The first lookup loads deferred plugin packages (e.g. sketch/extrude).
    """
    # a type that is already there must not pay for retrying a broken plugin
    known = isinstance(name, str) and name in _REGISTRY
    _plugins.ensure_loaded(retry_failed=not known)
    if not isinstance(name, str) or name not in _REGISTRY:
        raise KeyError(f"unknown feature type: {name!r}")
    return _REGISTRY[name]


def unknown_type_message(name: str) -> str:
    """User-facing reason for a missing feature type, with any plugin failure."""
    message = f"未知的特徵型別 '{name}'"
    failures = _plugins.load_failure_summary()
    return f"{message}（{failures}）" if failures else message


def list_feature_types() -> list[FeatureType]:
    """Return all registered feature types in registration order."""
    _plugins.ensure_loaded()
    return list(_REGISTRY.values())
