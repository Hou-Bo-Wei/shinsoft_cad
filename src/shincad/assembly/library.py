"""Part files used by an assembly: loaded once, reloaded when the file changes on disk."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cadquery

__all__ = ["ASSEMBLY_SUFFIX", "SPEEDPAK", "PartDatum", "PartLibrary", "PartMateRef", "PartPoint", "SubNode", "library"]

ASSEMBLY_SUFFIX = ".shasm"
#: Component configuration of a subassembly that selects its SpeedPak (see ``speedpak``).
SPEEDPAK = "SpeedPak"
#: First item of the stamp of an entry that was set with ``PartLibrary.set_live``.
LIVE = "live"


@dataclass(frozen=True)
class PartPoint:
    """A routing point of a part, in the part's own coordinates (see ``core.routing_features``)."""

    id: str  # feature id
    name: str  # feature name (what the user sees in the tree)
    kind: str  # "cpoint" | "rpoint"
    origin: tuple[float, float, float]
    direction: tuple[float, float, float]
    pins: tuple[str, ...] = ()
    stub: float = 10.0
    inner_diameter: float = 0.0


@dataclass(frozen=True)
class PartDatum:
    """A reference plane (基準面) or axis (基準軸) feature of a part, in the part's own coordinates."""

    id: str  # feature id
    name: str
    kind: str  # "plane" | "axis"
    origin: tuple[float, float, float]
    #: plane: the in-plane x / y directions (the normal is x cross y); axis: x_dir is the direction
    x_dir: tuple[float, float, float]
    y_dir: tuple[float, float, float] = (0.0, 0.0, 0.0)

    @property
    def normal(self) -> tuple[float, float, float]:
        a, b = self.x_dir, self.y_dir
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


@dataclass(frozen=True)
class PartMateRef:
    """A 結合參考 of a part (feature ``mate_reference``): an entity that mates by itself when inserted near a match."""

    id: str  # feature id
    name: str  # what two parts must share to match
    #: "face" | "edge" | "vertex"
    kind: str
    selector: dict
    #: a mate type, or "auto" (the obvious one for the two entities)
    mate_type: str = "auto"
    #: "aligned" | "anti_aligned" | "closest"
    alignment: str = "closest"


@dataclass(frozen=True)
class SubNode:
    """One component of a subassembly file (for the nested tree and the BOM), recursively."""

    name: str
    path: str
    #: "part" | "assembly"
    kind: str
    children: tuple["SubNode", ...] = ()
    suppressed: bool = False
    #: Part configuration (組態) the component uses (empty = the saved one).
    config: str = ""
    #: Its id inside the subassembly file (the pieces of a nested id such as ``comp3/comp1``).
    id: str = ""


def _key(path: "str | os.PathLike", config: str = "") -> str:
    """Cache key of a part file, with the part configuration (組態) when one is asked for."""
    if config and (Path(path).suffix.lower() != ASSEMBLY_SUFFIX or config == SPEEDPAK):
        return f"{Path(path)}::{config}"
    return str(Path(path))


@dataclass
class _Entry:
    stamp: Any
    shape: cadquery.Shape | None
    error: str
    points: tuple[PartPoint, ...] = ()
    datums: tuple[PartDatum, ...] = ()
    #: Subassembly files only: the files its shape was built from (for change detection) and its component tree.
    deps: tuple[str, ...] = ()
    children: tuple[SubNode, ...] = ()
    #: "material" / "description" of the part, when it has them (for the BOM).
    props: tuple[tuple[str, str], ...] = ()
    #: The part's material snapshot (``Part.material``: name, density kg/m³ ...), when it has one (for mass properties).
    material: dict | None = None
    mate_refs: tuple[PartMateRef, ...] = ()
    #: SpeedPak entries only: which part of which part each face of the shell is (see ``speedpak.ShellLeaf``).
    shell: tuple = ()


def _datums(part) -> tuple[PartDatum, ...]:  # type: ignore[no-untyped-def]
    found: list[PartDatum] = []
    for feature in part.features:
        data = part.resolved.get(feature.id)
        if not isinstance(data, dict) or feature.type not in ("ref_plane", "ref_axis") or feature.suppressed:
            continue
        try:
            origin = tuple(float(c) for c in data["origin"])
            if data.get("kind") == "plane":
                found.append(
                    PartDatum(
                        feature.id, feature.name, "plane", origin,  # type: ignore[arg-type]
                        tuple(float(c) for c in data["x_dir"]), tuple(float(c) for c in data["y_dir"]),  # type: ignore[arg-type]
                    )
                )
            elif data.get("kind") == "axis":
                found.append(
                    PartDatum(feature.id, feature.name, "axis", origin, tuple(float(c) for c in data["direction"]))  # type: ignore[arg-type]
                )
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(found)


def _properties(part) -> tuple[tuple[str, str], ...]:  # type: ignore[no-untyped-def]
    """Material name and description of a part (whatever the part document offers; both may be missing)."""
    found: list[tuple[str, str]] = []
    material = getattr(part, "material", None)
    if isinstance(material, dict) and material.get("name"):
        found.append(("material", str(material["name"])))
    elif isinstance(material, str) and material:
        found.append(("material", material))
    description = getattr(part, "description", "") or (material.get("description", "") if isinstance(material, dict) else "")
    if description:
        found.append(("description", str(description)))
    return tuple(found)


def _material_of(part) -> dict | None:  # type: ignore[no-untyped-def]
    material = getattr(part, "material", None)
    return dict(material) if isinstance(material, dict) and material.get("density") else None


def _mate_refs(part) -> tuple[PartMateRef, ...]:  # type: ignore[no-untyped-def]
    found: list[PartMateRef] = []
    for feature in part.features:
        data = part.resolved.get(feature.id)
        if feature.suppressed or not isinstance(data, dict) or data.get("kind") != "mate_reference":
            continue
        found.append(PartMateRef(
            feature.id, feature.name, str(data["entity"]["kind"]), dict(data["entity"]["selector"]),
            str(data.get("mate_type", "auto")), str(data.get("alignment", "closest")),
        ))
    return tuple(found)


def _routing_points(part) -> tuple[PartPoint, ...]:  # type: ignore[no-untyped-def]
    points: list[PartPoint] = []
    for feature in part.features:
        data = part.resolved.get(feature.id)
        if not isinstance(data, dict) or data.get("kind") not in ("cpoint", "rpoint"):
            continue
        points.append(
            PartPoint(
                id=feature.id,
                name=feature.name,
                kind=data["kind"],
                origin=tuple(float(c) for c in data["origin"]),  # type: ignore[arg-type]
                direction=tuple(float(c) for c in data["direction"]),  # type: ignore[arg-type]
                pins=tuple(str(p) for p in data.get("pins", ())),
                stub=float(data.get("stub", 10.0)),
                inner_diameter=float(data.get("inner_diameter", 0.0)),
            )
        )
    return tuple(points)


class PartLibrary:
    """Cache of part shapes keyed by file path; an entry is refreshed when the file's stamp changes."""

    def __init__(self) -> None:
        self._entries: dict[str, _Entry] = {}
        #: part file -> (stamp, configuration names)
        self._configs: dict[str, tuple[Any, tuple[str, ...]]] = {}
        self._lock = threading.RLock()
        self._loading: set[str] = set()

    @staticmethod
    def _stamp(path: Path) -> tuple[int, int]:
        info = path.stat()
        return (info.st_mtime_ns, info.st_size)

    def _full_stamp(self, path: Path, entry: _Entry | None) -> Any:
        """Own stamp plus, for a subassembly, the stamps of every file inside it (any change reloads it)."""
        if entry is not None and entry.stamp and isinstance(entry.stamp, tuple) and entry.stamp[:1] == (LIVE,):
            return entry.stamp  # shown live from a part window that is open (see ``set_live``): the file is not what counts
        own = self._stamp(path)
        if entry is None or not entry.deps:
            return own
        return (own, tuple(self._stamp(Path(dep)) if Path(dep).exists() else None for dep in entry.deps))

    def load(self, path: str | os.PathLike, config: str = "") -> tuple[cadquery.Shape | None, str]:
        """(shape, "") or (None, zh-TW reason); ``config`` picks a part configuration (組態), empty = the saved one."""
        from shincad.core.fileio import FileFormatError, load_document

        target = Path(path)
        key = _key(target, config)
        with self._lock:
            entry = self._entries.get(key)
            try:
                stamp = self._full_stamp(target, entry)
            except OSError:
                self._entries.pop(key, None)
                return None, f"找不到零件檔 '{target}'"
            if entry is not None and entry.stamp == stamp:
                return entry.shape, entry.error
            if target.suffix.lower() == ASSEMBLY_SUFFIX:
                result = self._load_speedpak(target, key) if config == SPEEDPAK else self._load_subassembly(target, key)
                result.stamp = self._full_stamp(target, result)
                self._entries[key] = result
                return result.shape, result.error
            try:
                document = load_document(target)
            except FileFormatError as exc:
                result = _Entry(stamp, None, str(exc))
            except Exception as exc:  # noqa: BLE001  (a damaged part must not stop the assembly from opening)
                result = _Entry(stamp, None, f"無法讀取零件檔 '{target}'：{exc}")
            else:
                part = document.parts[0] if document.parts else None
                if part is not None and config and not part.configs.has(config):
                    result = _Entry(stamp, None, f"零件檔 '{target.name}' 沒有組態「{config}」（有：{'、'.join(part.configs.names())}）")
                    self._entries[key] = result
                    return result.shape, result.error
                if part is not None and config:
                    part.configs.activate(config)
                    part.rebuild()
                if part is None or part.shape is None:
                    result = _Entry(
                        stamp, None,
                        f"零件檔 '{target.name}' 還沒有實體（先在組合件中編輯零件，畫草圖並加伸長等特徵）" if part is not None and part.features
                        else f"零件檔 '{target.name}' 沒有實體",
                    )
                else:
                    result = _Entry(
                        stamp, part.shape, "", _routing_points(part), _datums(part), props=_properties(part),
                        material=_material_of(part), mate_refs=_mate_refs(part),
                    )
            self._entries[key] = result
            return result.shape, result.error

    def _load_subassembly(self, target: Path, key: str) -> _Entry:
        """A ``.shasm`` file as one rigid component: its solved components moved to their poses, as one compound."""
        from shincad.assembly import poses as P
        from shincad.assembly.fileio import load_assembly
        from shincad.assembly.model import get_assembly
        from shincad.assembly.problem import world_shape
        from shincad.core.fileio import FileFormatError

        own = self._stamp(target)
        if key in self._loading:
            return _Entry(own, None, f"子組合件 '{target.name}' 直接或間接包含它自己（循環參照）")
        self._loading.add(key)
        try:
            try:
                document = load_assembly(target, lightweight=False)
                assembly = get_assembly(document)
            except FileFormatError as exc:
                return _Entry(own, None, str(exc))
            except Exception as exc:  # noqa: BLE001  (a damaged subassembly must not stop the parent from opening)
                return _Entry(own, None, f"無法讀取子組合件 '{target}'：{exc}")
            placed: list[cadquery.Shape] = []
            deps: list[str] = []
            nodes: list[SubNode] = []
            for component in assembly.components:
                deps.append(component.part_path)
                shape, error = (None, "") if component.suppressed else self.load(component.part_path, component.config)
                sub = self._entries.get(str(Path(component.part_path)))
                kind = "assembly" if component.part_path.lower().endswith(ASSEMBLY_SUFFIX) else "part"
                nodes.append(
                    SubNode(component.name, component.part_path, kind, sub.children if sub else (), component.suppressed, component.config, component.id)
                )
                if sub is not None:
                    deps.extend(sub.deps)
                if shape is not None:
                    placed.append(world_shape(shape, P.from_list(component.transform)))
                elif error and not component.suppressed:
                    return _Entry(own, None, f"子組合件 '{target.name}' 的零組件「{component.name}」：{error}")
            if not placed:
                return _Entry(own, None, f"子組合件 '{target.name}' 沒有實體", deps=tuple(deps), children=tuple(nodes))
            compound = cadquery.Compound.makeCompound(placed)
            return _Entry(own, compound, "", deps=tuple(dict.fromkeys(deps)), children=tuple(nodes))
        finally:
            self._loading.discard(key)

    def _load_speedpak(self, target: Path, key: str) -> _Entry:
        """A subassembly as its SpeedPak: only the kept faces of its parts, as one compound (no volume)."""
        from shincad.assembly import speedpak
        from shincad.assembly.fileio import load_assembly
        from shincad.assembly.model import get_assembly
        from shincad.core.fileio import FileFormatError

        own = self._stamp(target)
        full = self.load(target)  # the real subassembly: its files are what the SpeedPak depends on
        full_entry = self._entries.get(str(target))
        deps = full_entry.deps if full_entry is not None else ()
        if full[0] is None and full_entry is not None and not full_entry.deps:
            return _Entry(own, None, full[1])
        try:
            assembly = get_assembly(load_assembly(target, lightweight=False))
        except FileFormatError as exc:
            return _Entry(own, None, str(exc))
        except Exception as exc:  # noqa: BLE001
            return _Entry(own, None, f"無法讀取子組合件 '{target}'：{exc}")
        if not speedpak.has_speedpak(assembly):
            return _Entry(own, None, f"子組合件 '{target.name}' 還沒有 SpeedPak（先建立 SpeedPak）", deps=deps)
        try:
            shell = speedpak.build_shell(str(target), assembly.speedpak, self.load)
        except speedpak.SpeedPakError as exc:
            return _Entry(own, None, f"子組合件 '{target.name}' 的 SpeedPak 無法建立：{exc}", deps=deps)
        if shell.shape is None:
            return _Entry(own, None, f"子組合件 '{target.name}' 的 SpeedPak 沒有任何面（保留的面都找不到了，請重建 SpeedPak）", deps=deps)
        return _Entry(own, shell.shape, "", deps=deps, children=full_entry.children if full_entry else (), shell=tuple(shell.leaves))

    def set_live(self, path: str | os.PathLike, shape: cadquery.Shape) -> bool:
        """Use ``shape`` -- the part as it is in an open part window, not yet saved -- instead of the file (in-context
        editing: the assembly follows every rebuild of the part). ``invalidate(path)`` goes back to the file."""
        key = str(Path(path))
        with self._lock:
            old = self._entries.get(key)
            if old is None:
                self.load(path)
                old = self._entries.get(key)
            if old is None:
                return False
            self._live_serial = getattr(self, "_live_serial", 0) + 1
            self._entries[key] = _Entry(
                (LIVE, self._live_serial), shape, "", old.points, old.datums, old.deps, old.children, old.props, old.material,
                old.mate_refs, old.shell,
            )
            return True

    def is_live(self, path: str | os.PathLike) -> bool:
        with self._lock:
            entry = self._entries.get(str(Path(path)))
            return entry is not None and isinstance(entry.stamp, tuple) and entry.stamp[:1] == (LIVE,)

    def shell_leaves(self, path: str | os.PathLike) -> tuple:
        """The parts of a SpeedPak shell (``speedpak.ShellLeaf``) in the order their faces appear; empty when not loaded."""
        self.load(path, SPEEDPAK)
        with self._lock:
            entry = self._entries.get(_key(path, SPEEDPAK))
            return entry.shell if entry is not None else ()

    def configurations(self, path: str | os.PathLike) -> tuple[str, ...]:
        """The configuration names of a part file (the default one first); empty for an assembly or an unreadable file."""
        from shincad.core.fileio import load_document

        if Path(path).suffix.lower() == ASSEMBLY_SUFFIX:
            return ()
        with self._lock:
            known = self._configs.get(str(Path(path)))
            try:
                stamp = self._stamp(Path(path))
            except OSError:
                return ()
            if known is not None and known[0] == stamp:
                return known[1]
            try:
                document = load_document(path)
                names = tuple(document.parts[0].configs.names()) if document.parts else ()
            except Exception:  # noqa: BLE001  (an unreadable file has no configurations to offer)
                names = ()
            self._configs[str(Path(path))] = (stamp, names)
            return names

    def properties(self, path: str | os.PathLike, config: str = "") -> dict[str, str]:
        """``material`` / ``description`` of the part file (only the ones it has)."""
        self.load(path, config)
        with self._lock:
            entry = self._entries.get(_key(path, config))
            return dict(entry.props) if entry is not None else {}

    def material(self, path: str | os.PathLike, config: str = "") -> dict | None:
        """The material (``name``, ``density`` kg/m³ ...) assigned to the part file, None when it has none."""
        self.load(path, config)
        with self._lock:
            entry = self._entries.get(_key(path, config))
            return dict(entry.material) if entry is not None and entry.material else None

    def children(self, path: str | os.PathLike) -> tuple[SubNode, ...]:
        """The component tree of a subassembly file (empty for a part or an unreadable file)."""
        if Path(path).suffix.lower() != ASSEMBLY_SUFFIX:
            return ()
        self.load(path)
        with self._lock:
            entry = self._entries.get(str(Path(path)))
            return entry.children if entry is not None else ()

    def routing_points(self, path: str | os.PathLike) -> tuple[PartPoint, ...]:
        """CPoints and RPoints of the part file (empty when it has none or cannot be loaded)."""
        self.load(path)
        with self._lock:
            entry = self._entries.get(str(Path(path)))
            return entry.points if entry is not None else ()

    def datums(self, path: str | os.PathLike, config: str = "") -> tuple[PartDatum, ...]:
        """Reference planes and axes of the part file (empty when it has none or cannot be loaded)."""
        self.load(path, config)
        with self._lock:
            entry = self._entries.get(_key(path, config))
            return entry.datums if entry is not None else ()

    def mate_references(self, path: str | os.PathLike, config: str = "") -> tuple[PartMateRef, ...]:
        """The 結合參考 of the part file (empty when it has none or cannot be loaded)."""
        self.load(path, config)
        with self._lock:
            entry = self._entries.get(_key(path, config))
            return entry.mate_refs if entry is not None else ()

    def is_stale(self, path: str | os.PathLike) -> bool:
        """True when the file changed (or appeared/vanished) since it was last loaded."""
        key = str(Path(path))
        with self._lock:
            for name, entry in self._entries.items():  # the plain entry and the ones of its configurations
                if name != key and not name.startswith(key + "::"):
                    continue
                try:
                    if self._full_stamp(Path(path), entry) != entry.stamp:
                        return True
                except OSError:
                    return True
            return False

    def invalidate(self, path: str | os.PathLike | None = None) -> None:
        with self._lock:
            if path is None:
                self._entries.clear()
                self._configs.clear()
            else:
                base = str(Path(path))
                for key in [k for k in self._entries if k == base or k.startswith(base + "::")]:
                    del self._entries[key]
                self._configs.pop(base, None)


#: Shared by every assembly in the process.
library = PartLibrary()
