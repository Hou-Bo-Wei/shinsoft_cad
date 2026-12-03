"""Document / Part model and the feature tree rebuild engine.

A ``Document`` holds named ``Part``s; each ``Part`` is an ordered list of
``Feature`` records plus a parameter table. ``Part.rebuild()`` replays the
feature list in order: a failing feature is flagged, and later ones may
continue from the last good shape, without aborting the whole tree.
Runtime fields (``shape``, ``statuses``) are never serialized.
"""

from __future__ import annotations

import copy
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import cadquery

from shincad.core.features import (
    BuildContext,
    Feature,
    FeatureError,
    FeatureType,
    get_feature_type,
    unknown_type_message,
)
from shincad.core import configurations
from shincad.core.configurations import PartConfigs
from shincad.core.params import ParameterTable
from shincad.kernel.inspect import shape_summary
from shincad.kernel.surfaces import has_surface_bodies, join_bodies, split_surface_bodies

__all__ = ["Document", "FeatureStatus", "Part", "RebuildResult"]

#: Optional ``(feature index, feature count, feature name)`` callback the GUI sets while a command
#: runs, so a long rebuild can show progress. Called before each feature that is built.
rebuild_progress: Callable[[int, int, str], None] | None = None

_logger = logging.getLogger("shincad.core")

_ID_PREFIX_RE = re.compile(r"[A-Za-z_]+")
_ID_SUFFIX_RE = re.compile(r"([A-Za-z_]+)(\d+)")


@dataclass(frozen=True)
class FeatureStatus:
    """Rebuild outcome of one feature."""

    state: str  # "ok" | "error" | "suppressed" | "rolled_back"
    message: str = ""


@dataclass
class RebuildResult:
    """Aggregate rebuild outcome for a part."""

    shape: cadquery.Shape | None
    statuses: dict[str, FeatureStatus]  # keyed by feature id, in feature order

    @property
    def errors(self) -> list[tuple[str, str]]:
        """(feature_id, message) pairs for features whose state is error."""
        return [
            (feature_id, status.message)
            for feature_id, status in self.statuses.items()
            if status.state == "error"
        ]

    @property
    def ok(self) -> bool:
        """True when no feature ended in the error state."""
        return not self.errors


def _check_non_empty_str(value: object, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what} must be a non-empty string, got {value!r}")
    return value


def _check_clean_str(value: object, what: str) -> str:
    # Trailing newline/space ids are unreachable via exact-match lookups.
    _check_non_empty_str(value, what)
    if value != value.strip():
        raise ValueError(f"{what} must not have surrounding whitespace, got {value!r}")
    return value


def _ensure_unique_id(prefix: str, existing: dict[str, Any], candidate: str) -> None:
    if candidate in existing:
        raise ValueError(f"duplicate {prefix} id: {candidate!r}")


class Part:
    """A named part: ordered features + parameters; rebuilds into one shape."""

    def __init__(self, id: str, name: str) -> None:
        self.id = _check_clean_str(id, "part id")
        self.name = _check_non_empty_str(name, "part name")
        self.features: list[Feature] = []
        self.params = ParameterTable()
        self.rollback: int | None = None
        # assigned material (``Material.to_dict()`` snapshot) and a display colour that overrides the material's
        self.material: dict[str, Any] | None = None
        self.color_override: str | None = None
        #: 外觀 of the part, its bodies and faces (``shincad.core.appearance``); saved with the part
        self.appearances: list[dict[str, Any]] = []
        #: configurations (設定組態); the live features/params/material above are those of the active one
        self.configs = PartConfigs(self)
        self.shape: cadquery.Shape | None = None
        self.statuses: dict[str, FeatureStatus] = {}
        # data of the last rebuild's non-geometry features, keyed by feature id
        self.resolved: dict[str, dict] = {}
        # shape each feature was built on, and (before, after) of the geometry features,
        # both keyed by feature id and refreshed by every rebuild
        self.before_shapes: dict[str, cadquery.Shape | None] = {}
        self.traces: dict[str, tuple[cadquery.Shape | None, cadquery.Shape]] = {}

    def shape_before(self, feature_id: str) -> cadquery.Shape | None:
        """The solid as it was just before ``feature_id`` was built (None: nothing yet).

        This is what a SolidWorks feature form shows while the feature is edited.
        Features that were not built (rolled back) fall back to the final shape.
        """
        if feature_id in self.before_shapes:
            return self.before_shapes[feature_id]
        return self.shape

    def _check_feature_id_unique(self, feature: Feature) -> None:
        for existing in self.features:
            if existing.id == feature.id:
                raise ValueError(f"duplicate feature id: {feature.id!r}")

    def _check_rollback_value(self, n: int) -> None:
        if not isinstance(n, int) or isinstance(n, bool):
            raise ValueError(f"rollback must be an integer, got {n!r}")
        if not 0 <= n <= len(self.features):
            raise ValueError(
                f"rollback {n} is out of range 0..{len(self.features)}"
            )

    def _normalize_rollback(self) -> None:
        if self.rollback is not None and self.rollback >= len(self.features):
            self.rollback = None

    @property
    def description(self) -> str:
        """Description of the active configuration (the BOM shows it)."""
        return self.configs.description

    def rebuild(self) -> RebuildResult:
        """Rebuild the part for its active configuration (see ``_rebuild_uncached``).

        A part with several configurations remembers its last few results (switching back is instant).
        """
        if not self.configs.multi:
            return self._rebuild_uncached()
        key = configurations.state_key(self)
        cached = configurations.cache_get(key)
        if cached is not None:
            self.shape, self.statuses, self.resolved, self.before_shapes, self.traces = (
                cached[0], dict(cached[1]), cached[2], cached[3], cached[4]
            )
            return RebuildResult(shape=self.shape, statuses=dict(self.statuses))
        result = self._rebuild_uncached()
        configurations.cache_put(key, (self.shape, dict(self.statuses), self.resolved, self.before_shapes, self.traces))
        return result

    def _rebuild_uncached(self) -> RebuildResult:
        """Replay features in order; isolate per-feature failures.

        - features after the rollback bar: state ``rolled_back``, not built;
        - features flagged ``suppressed``: state ``suppressed``, not built;
        - unknown feature type: state ``error``, not an internal error;
        - the rest: built against the current shape. ``FeatureError``, any
          unexpected exception, and a non-shape build result become a
          per-feature error; the shape stays as it was and later features
          continue. The feature record passed to ``build`` is a copy, so a
          custom type cannot mutate the stored parameters. A second copy,
          taken before the build, is what later feature types see in
          ``BuildContext.upstream`` (only successful builds enter it).
        """
        current: cadquery.Shape | None = None
        statuses: dict[str, FeatureStatus] = {}
        upstream: dict[str, Feature] = {}
        resolved: dict[str, dict] = {}
        before_shapes: dict[str, cadquery.Shape | None] = {}
        traces: dict[str, tuple[cadquery.Shape | None, cadquery.Shape]] = {}

        # per-feature failure messages, only kept for the callers that follow
        built_failure: dict[int, str] = {}

        def fail(index: int, message: str) -> None:
            statuses[self.features[index].id] = FeatureStatus(
                state="error", message=message
            )
            built_failure[index] = message

        def make_explainer(own_index: int) -> Callable[[str], str]:
            # Binds the feature's own position so probes called after the loop
            # (part.future.rebuild()) still report against the right feature.
            def explain_unavailable(feature_id: str) -> str:
                reason = "不存在、不是先前的特徵，或該特徵未成功建構"
                for other_index, other in enumerate(self.features):
                    if other.id == feature_id:
                        if self.rollback is not None and other_index >= self.rollback:
                            reason = "在回溯棒之後"
                        elif other_index > own_index:
                            reason = "排在本特徵之後"
                        elif other.suppressed:
                            reason = "已被抑制"
                        elif other_index in built_failure:
                            reason = f"本身建構失敗（{built_failure[other_index]}）"
                        break
                return reason

            return explain_unavailable

        for index, feature in enumerate(self.features):
            if self.rollback is not None and index >= self.rollback:
                statuses[feature.id] = FeatureStatus(state="rolled_back")
                continue
            before_shapes[feature.id] = current
            if feature.suppressed:
                statuses[feature.id] = FeatureStatus(state="suppressed")
                continue
            if rebuild_progress is not None:
                try:
                    rebuild_progress(index, len(self.features), feature.name)
                except Exception:  # noqa: BLE001 - a progress display must never break a rebuild
                    _logger.exception("rebuild progress callback raised")
            try:
                feature_type: FeatureType = get_feature_type(feature.type)
            except KeyError:
                fail(index, unknown_type_message(feature.type))
                continue
            try:
                feature_copy = replace(feature, params=copy.deepcopy(feature.params))
                record = replace(feature, params=copy.deepcopy(feature.params))
                # surface bodies (曲面) ride along: only surface-aware features see them, the others work on the solids
                build_shape, carried = current, []
                if (
                    current is not None
                    and feature_type.produces_geometry
                    and not feature_type.surface_aware
                    and has_surface_bodies(current)
                ):
                    build_shape, carried = split_surface_bodies(current)
                context = BuildContext(
                    self.params, feature_copy, build_shape, upstream, make_explainer(index), resolved, traces
                )
                built: Any = feature_type.build(context)
            except FeatureError as exc:
                fail(index, str(exc))
                continue
            except Exception as exc:  # noqa: BLE001  (keep the tree alive)
                fail(index, f"internal error: {exc}")
                continue
            if feature_type.produces_geometry:
                if not isinstance(built, cadquery.Shape):
                    fail(index, "特徵未回傳有效的實體")
                    continue
                traces[feature.id] = (build_shape, built)
                current = join_bodies(built, carried) if carried else built
            elif isinstance(built, dict):
                resolved[feature.id] = built
            statuses[feature.id] = FeatureStatus(state="ok")
            upstream[feature.id] = record
        self.shape = current
        self.statuses = statuses
        self.resolved = resolved
        self.before_shapes = before_shapes
        self.traces = traces
        return RebuildResult(shape=current, statuses=dict(statuses))

    def find(self, feature_id: str) -> Feature:
        """Return the feature with ``feature_id``; KeyError when missing."""
        return self.features[self.index_of(feature_id)]

    def index_of(self, feature_id: str) -> int:
        """Return the index of ``feature_id``; KeyError (with the id) when missing."""
        for index, feature in enumerate(self.features):
            if feature.id == feature_id:
                return index
        raise KeyError(f"unknown feature id: {feature_id!r}")

    def insert_feature(self, feature: Feature, index: int | None = None) -> None:
        """Insert ``feature``; without an index, above the rollback bar (if any).

        With a rollback bar and no explicit index the feature goes at the bar
        and the bar moves down by one (the new feature stays active). With an
        explicit index below the bar the bar also shifts down; an explicit
        index equal to the bar leaves the bar and the feature is rolled back.
        """
        if not isinstance(feature, Feature):
            raise TypeError(
                f"insert_feature expects a Feature, got {type(feature).__name__}"
            )
        self._check_feature_id_unique(feature)
        if index is None:
            if self.rollback is None:
                self.features.append(feature)
            else:
                self.features.insert(self.rollback, feature)
                self.rollback += 1
            self._normalize_rollback()
            return
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError(f"index must be an integer, got {index!r}")
        if not 0 <= index <= len(self.features):
            raise IndexError(f"index {index} is out of range 0..{len(self.features)}")
        self.features.insert(index, feature)
        if self.rollback is not None and index < self.rollback:
            self.rollback += 1
        self._normalize_rollback()

    def remove_feature(self, feature_id: str) -> Feature:
        """Remove and return the feature ``feature_id``; fixes the bar if needed."""
        index = self.index_of(feature_id)
        removed = self.features.pop(index)
        if self.rollback is not None and index < self.rollback:
            self.rollback -= 1
        self._normalize_rollback()
        self.configs.forget_feature(feature_id)
        return removed

    def move_feature(self, feature_id: str, new_index: int) -> None:
        """Move a feature to ``new_index``; the rollback bar stays put."""
        if not isinstance(new_index, int) or isinstance(new_index, bool):
            raise TypeError(f"new_index must be an integer, got {new_index!r}")
        if not 0 <= new_index < len(self.features):
            raise IndexError(
                f"new_index {new_index} is out of range 0..{len(self.features) - 1}"
            )
        current_index = self.index_of(feature_id)
        feature = self.features.pop(current_index)
        self.features.insert(new_index, feature)
        self._normalize_rollback()

    def set_rollback(self, n: int | None) -> None:
        """Set the rollback bar; ``n == len(features)`` is stored as ``None``."""
        if n is not None:
            self._check_rollback_value(n)
            if n == len(self.features):
                n = None
        self.rollback = n
        self._normalize_rollback()

    def summary(self) -> dict | None:
        """Geometric summary of the current shape (None when never rebuilt)."""
        if self.shape is None:
            return None
        return shape_summary(self.shape)

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe dict; runtime fields (shape/statuses) are excluded."""
        features, params, material = self.configs.base_data()  # the base configuration's data
        configs = self.configs.to_dict()
        return {
            "id": self.id,
            "name": self.name,
            "features": features,
            "params": params,
            "rollback": self.rollback,
            **({"material": material} if material is not None else {}),
            **({"color_override": self.color_override} if self.color_override is not None else {}),
            **({"appearances": copy.deepcopy(self.appearances)} if self.appearances else {}),
            **({"configurations": configs} if configs is not None else {}),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Part":
        """Deserialize; unknown keys ignored, rebuild is never run automatically."""
        if not isinstance(d, dict):
            raise ValueError(f"part record must be an object, got {type(d).__name__}")
        missing = [key for key in ("id", "name") if key not in d]
        if missing:
            raise ValueError(f"part record is missing required keys: {', '.join(missing)}")
        part = cls(id=d["id"], name=d["name"])
        features = d.get("features", [])
        if not isinstance(features, list):
            raise ValueError(f"part {d['id']!r}: features must be a list")
        for item in features:
            feature = Feature.from_dict(item)
            part._check_feature_id_unique(feature)
            part.features.append(feature)
        params = d.get("params", {})
        part.params = ParameterTable.from_dict(params)
        rollback = d.get("rollback", None)
        if rollback is not None:
            if isinstance(rollback, bool) or not isinstance(rollback, int):
                raise ValueError(f"part {d['id']!r}: rollback must be an integer or null")
            part._check_rollback_value(rollback)
        part.rollback = rollback
        material = d.get("material")
        if material is not None:
            if not isinstance(material, dict):
                raise ValueError(f"part {d['id']!r}: material must be an object or null")
            part.material = copy.deepcopy(material)
        override = d.get("color_override")
        if override is not None:
            if not isinstance(override, str):
                raise ValueError(f"part {d['id']!r}: color_override must be a string or null")
            part.color_override = override
        appearances = d.get("appearances")
        if appearances is not None:
            if not isinstance(appearances, list) or not all(isinstance(e, dict) for e in appearances):
                raise ValueError(f"part {d['id']!r}: appearances must be a list of objects")
            part.appearances = copy.deepcopy(appearances)
        part._normalize_rollback()
        part.configs.load(d.get("configurations"))
        return part


@dataclass
class _Counters:
    """Per-prefix id counters; deleted ids are never reused."""

    by_prefix: dict[str, int] = field(default_factory=dict)


class Document:
    """Collection of parts with unique ids, listeners and serialization."""

    def __init__(self, name: str = "未命名") -> None:
        self.name = _check_non_empty_str(name, "document name")
        self.parts: list[Part] = []
        self._counters = _Counters()
        self._listeners: list[Callable[[Document], None]] = []
        self._view_listeners: list[Callable[[Document], None]] = []
        # Display state saved with the file but outside the undo history:
        # ``{"hidden": [datum token or reference feature id, ...]}``.
        self.view: dict[str, Any] = {"hidden": []}
        #: 文件屬性 (units, dimension standard, grid) as plain JSON, see ``shincad.core.doc_props``; saved with the file,
        #: outside the undo history. Empty = all defaults.
        self.props: dict[str, Any] = {}
        #: Assembly content (components, mates, motors) as plain JSON, or None for a part document.
        #: Typed access lives in ``shincad.assembly.model``; keeping it a dict makes undo snapshots free.
        self.assembly_data: dict[str, Any] | None = None
        #: Drawing content (sheets, views, annotations) as plain JSON, or None; see ``shincad.drawing.model``.
        self.drawing_data: dict[str, Any] | None = None
        #: Derived, never serialized (assembly solve status, warnings ...), refreshed by the rebuild hooks.
        self.runtime: dict[str, Any] = {}

    def _all_ids(self) -> set[str]:
        ids: set[str] = set()
        for part in self.parts:
            ids.add(part.id)
            for feature in part.features:
                ids.add(feature.id)
        if self.assembly_data is not None:
            for key in ("components", "mates", "motors", "routes", "wires"):
                for item in self.assembly_data.get(key, []):
                    if isinstance(item, dict) and isinstance(item.get("id"), str):
                        ids.add(item["id"])
        if self.drawing_data is not None:
            for key in ("sheets", "views", "dimensions", "marks", "notes", "balloons", "tables", "annotations"):
                for item in self.drawing_data.get(key, []):
                    if isinstance(item, dict) and isinstance(item.get("id"), str):
                        ids.add(item["id"])
        return ids

    def _bump_counters_to_cover_existing_ids(self) -> None:
        """Raise each counter to the largest digit suffix already in use.

        Suffixes longer than 18 digits are treated as opaque user ids, not
        counter results (they can never collide with generated candidates,
        and parsing them as ints risks unbounded growth).
        """
        for candidate in self._all_ids():
            match = _ID_SUFFIX_RE.fullmatch(candidate)
            if match is None:
                continue
            if len(match.group(2)) > 18:
                continue
            prefix, suffix = match.group(1), int(match.group(2))
            if suffix > self._counters.by_prefix.get(prefix, 0):
                self._counters.by_prefix[prefix] = suffix

    def new_id(self, prefix: str) -> str:
        """Fresh id like ``part1``/``f2``; never repeats an id already in use."""
        if not isinstance(prefix, str) or not _ID_PREFIX_RE.fullmatch(prefix):
            raise ValueError(f"invalid id prefix: {prefix!r}")
        self._bump_counters_to_cover_existing_ids()
        existing = self._all_ids()
        while True:
            counter = self._counters.by_prefix.get(prefix, 0) + 1
            self._counters.by_prefix[prefix] = counter
            candidate = f"{prefix}{counter}"
            if candidate not in existing:
                return candidate

    def add_part(self, name: str, id: str | None = None) -> Part:
        """Append a part; id defaults to ``new_id("part")``; duplicates raise."""
        _check_non_empty_str(name, "part name")
        if id is None:
            part = Part(id=self.new_id("part"), name=name)
        else:
            _check_clean_str(id, "part id")
            _ensure_unique_id("part", {part.id: part for part in self.parts}, id)
            part = Part(id=id, name=name)
        self.parts.append(part)
        self._bump_counters_to_cover_existing_ids()
        return part

    def remove_part(self, part_id: str) -> Part:
        """Remove and return the part ``part_id``; KeyError when missing."""
        part = self.get_part(part_id)
        self.parts.remove(part)
        return part

    def get_part(self, part_id: str) -> Part:
        """Return the part ``part_id``; KeyError when missing."""
        for part in self.parts:
            if part.id == part_id:
                return part
        raise KeyError(f"unknown part id: {part_id!r}")

    #: Called with the document at the end of every ``rebuild_all`` (the assembly package adds its solver here).
    rebuild_hooks: list[Callable[["Document"], None]] = []

    def rebuild_all(self) -> dict[str, RebuildResult]:
        """Rebuild every part, keyed by part id (and refresh derived assembly state)."""
        results = {part.id: part.rebuild() for part in self.parts}
        for hook in list(Document.rebuild_hooks):
            hook(self)
        return results

    def to_dict(self, *, with_view: bool = False) -> dict[str, Any]:
        """JSON-safe dict; counters survive roundtrips so ids never repeat.

        ``view`` (what is shown or hidden) is only included for the project
        file: undo snapshots leave it out, so it is not part of the history.
        """
        self._bump_counters_to_cover_existing_ids()
        data: dict[str, Any] = {
            "name": self.name,
            "counters": dict(self._counters.by_prefix),
            "parts": [part.to_dict() for part in self.parts],
        }
        if self.assembly_data is not None:
            data["assembly"] = copy.deepcopy(self.assembly_data)
        if self.drawing_data is not None:
            data["drawing"] = copy.deepcopy(self.drawing_data)
        if with_view and self.view["hidden"]:
            data["view"] = copy.deepcopy(self.view)
        if with_view and self.props:
            data["props"] = copy.deepcopy(self.props)
        return data

    # -- display state (not undoable) -----------------------------------------

    def is_hidden(self, item: str) -> bool:
        """True when ``item`` (datum token or reference feature id) is hidden."""
        return item in self.view["hidden"]

    def set_hidden(self, item: str, hidden: bool) -> bool:
        """Show or hide ``item``; returns True when the state changed."""
        current = self.view["hidden"]
        if hidden == (item in current):
            return False
        if hidden:
            current.append(item)
        else:
            current.remove(item)
        return True

    def add_view_listener(self, cb: Callable[[Document], None]) -> None:
        """Register a listener for display-state changes (``notify_view``)."""
        self._view_listeners.append(cb)

    def notify_view(self) -> None:
        """Tell the view listeners the shown/hidden state changed."""
        for listener in list(self._view_listeners):
            try:
                listener(self)
            except Exception:
                _logger.exception("document view listener raised: %r", listener)

    @staticmethod
    def _view_from_dict(raw: Any) -> dict[str, Any]:
        hidden: list[str] = []
        if isinstance(raw, dict) and isinstance(raw.get("hidden"), list):
            for item in raw["hidden"]:
                if isinstance(item, str) and item and item not in hidden:
                    hidden.append(item)
        return {"hidden": hidden}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Document":
        """Deserialize; missing name/counters/parts use defaults."""
        if not isinstance(d, dict):
            raise ValueError(f"document record must be an object, got {type(d).__name__}")
        document = cls(name=d.get("name", "未命名"))
        counters = d.get("counters", {})
        if not isinstance(counters, dict):
            raise ValueError("document record: counters must be an object")
        for key, value in counters.items():
            if not isinstance(key, str):
                raise ValueError("document record: counters keys must be strings")
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(
                    f"document record: counters[{key!r}] must be a non-negative integer,"
                    f" got {value!r}"
                )
        document._counters.by_prefix = dict(counters)
        parts = d.get("parts", [])
        if not isinstance(parts, list):
            raise ValueError("document record: parts must be a list")
        for item in parts:
            part = Part.from_dict(item)
            _ensure_unique_id("part", {p.id: p for p in document.parts}, part.id)
            document.parts.append(part)
        document._bump_counters_to_cover_existing_ids()
        document.view = cls._view_from_dict(d.get("view"))
        if isinstance(d.get("props"), dict):
            document.props = copy.deepcopy(d["props"])
        assembly = d.get("assembly")
        if assembly is not None:
            if not isinstance(assembly, dict):
                raise ValueError("document record: assembly must be an object")
            document.assembly_data = copy.deepcopy(assembly)
        drawing = d.get("drawing")
        if drawing is not None:
            if not isinstance(drawing, dict):
                raise ValueError("document record: drawing must be an object")
            document.drawing_data = copy.deepcopy(drawing)
        return document

    def load_state(self, d: dict[str, Any]) -> None:
        """Replace contents in place from ``d`` (same object kept, for undo)."""
        replacement = Document.from_dict(d)
        self.name = replacement.name
        self.parts = replacement.parts
        self._counters = replacement._counters
        self.assembly_data = replacement.assembly_data
        self.drawing_data = replacement.drawing_data
        # the display state is not part of snapshots; ``self.view`` stays

    def add_listener(self, cb: Callable[[Document], None]) -> None:
        """Register a change listener; listener exceptions are logged, not fatal."""
        self._listeners.append(cb)

    def remove_listener(self, cb: Callable[[Document], None]) -> None:
        """Remove a listener; ValueError with the callback when not registered."""
        try:
            self._listeners.remove(cb)
        except ValueError:
            raise ValueError(f"listener not registered: {cb!r}") from None

    def notify(self) -> None:
        """Call all listeners in order; one failing listener must not stop the rest."""
        for listener in list(self._listeners):
            try:
                listener(self)
            except Exception:
                _logger.exception("document listener raised: %r", listener)
