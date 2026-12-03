"""大型組合件 (輕量化): open a big assembly without loading every part, draw it from cached meshes.

A large assembly (at least ``large_assembly_threshold`` components, an option) opens *lightweight*: the stored poses are
trusted, mates are solved only for the components they touch (those are 還原 = loaded in full), and the display comes
from a sidecar file beside the ``.shasm`` (``<name>.shlite``) that holds the tessellation of every distinct part. A
component's full shape is loaded on demand: when a mate, a feature or a pick needs its faces and edges
(``resolve_components``), or all at once (``set_lightweight(False)``).

The state lives in ``Document.runtime`` (never saved, never undone): ``lightweight`` (bool), ``resolved`` (component
ids loaded on request), ``asm_path`` and ``mesh_cache``. The sidecar is only a cache: a missing, damaged or stale one is
rebuilt from the part files.
"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from shincad.assembly import nested
from shincad.assembly.library import ASSEMBLY_SUFFIX, library
from shincad.assembly.model import Assembly
from shincad.assembly.problem import mate_involved

__all__ = [
    "DEFAULT_THRESHOLD", "MeshCache", "SIDECAR_SUFFIX", "display_meshes", "is_lightweight", "mesh_cache_of",
    "resolve_components", "set_lightweight", "shapes_needed", "should_open_lightweight", "sidecar_path", "threshold",
    "write_sidecar",
]

_logger = logging.getLogger("shincad.assembly")

SIDECAR_SUFFIX = ".shlite"
SIDECAR_VERSION = 1
DEFAULT_THRESHOLD = 100
#: Tessellation of the cached meshes (mm, rad): the same as the viewport draws parts with.
_TOLERANCE = 0.1
_ANGULAR = 0.1

Mesh = tuple[np.ndarray, np.ndarray]


def threshold() -> int:
    """The 大型組合件模式 option: components from which an assembly opens lightweight (0 = never)."""
    try:
        from shincad.core.options import app_options

        return int(app_options().large_assembly_threshold)
    except Exception:  # noqa: BLE001  (options are optional for the engine)
        return DEFAULT_THRESHOLD


def should_open_lightweight(component_count: int) -> bool:
    limit = threshold()
    return limit > 0 and component_count >= limit


def sidecar_path(assembly_path: str | Path) -> Path:
    return Path(assembly_path).with_suffix(SIDECAR_SUFFIX)


def is_lightweight(document: Any) -> bool:
    return bool(document.runtime.get("lightweight"))


def set_lightweight(document: Any, enabled: bool) -> None:
    """Switch the document between lightweight and fully loaded (the caller rebuilds afterwards)."""
    document.runtime["lightweight"] = bool(enabled)
    if not enabled:
        document.runtime.pop("resolved", None)


def resolved_ids(document: Any) -> set[str]:
    return set(document.runtime.get("resolved", ()))


def resolve_components(document: Any, ids: list[str] | None) -> list[str]:
    """Mark components as loaded in full (``None`` = all); returns the ids that were still lightweight."""
    assembly = Assembly.from_dict(document.assembly_data)
    wanted = {c.id for c in assembly.components} if ids is None else {nested.top_id(i) for i in ids}
    current = resolved_ids(document)
    fresh = sorted(wanted - current)
    document.runtime["resolved"] = sorted(current | wanted)
    return fresh


def shapes_needed(document: Any, assembly: Assembly) -> set[str] | None:
    """Components whose shape the solver must load; ``None`` = all of them (not lightweight, or it has subassemblies)."""
    if not is_lightweight(document):
        return None
    if any(c.flexible or nested.is_subassembly(c.part_path) for c in assembly.components):
        return None
    needed = resolved_ids(document) | (mate_involved(assembly) or set())
    for motor in assembly.motors:
        needed.add(nested.top_id(motor.component))
    return needed


# -- the sidecar -------------------------------------------------------------------------------------------


def _stamp(path: Path) -> list[int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return [info.st_mtime_ns, info.st_size]


def _key(path: str | Path, config: str, base: Path | None) -> str:
    rel = str(path)
    if base is not None:
        try:
            rel = Path(path).resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            rel = str(Path(path))
    return f"{rel}::{config}"


class MeshCache:
    """Meshes of part files keyed by (file, configuration); valid while the part file keeps its stamp."""

    def __init__(self, assembly_path: str | Path | None = None) -> None:
        self.assembly_path = Path(assembly_path) if assembly_path else None
        self._entries: dict[str, tuple[list[int], Mesh]] = {}
        self.dirty = False
        #: counters for tests and the status bar: meshes read from the sidecar / built from the part file
        self.hits = 0
        self.built = 0
        if self.assembly_path is not None:
            self._read()

    @property
    def _base(self) -> Path | None:
        return self.assembly_path.parent if self.assembly_path else None

    def _read(self) -> None:
        path = sidecar_path(self.assembly_path)  # type: ignore[arg-type]
        if not path.is_file():
            return
        try:
            with zipfile.ZipFile(path) as zf:
                index = json.loads(zf.read("index.json").decode("utf-8"))
                if index.get("version") != SIDECAR_VERSION:
                    return
                arrays = np.load(io.BytesIO(zf.read("meshes.npz")))
                for key, info in index.get("entries", {}).items():
                    self._entries[key] = (list(info["stamp"]), (arrays[info["v"]], arrays[info["t"]]))
        except Exception:  # noqa: BLE001  (a damaged cache is simply rebuilt)
            _logger.warning("damaged mesh sidecar %s ignored", path)
            self._entries.clear()

    def get(self, part_path: str | Path, config: str = "") -> Mesh | None:
        """The mesh of a part file: from the cache when its stamp still matches, else tessellated (``None`` = no solid)."""
        part = Path(part_path)
        key = _key(part, config, self._base)
        stamp = _stamp(part)
        known = self._entries.get(key)
        if known is not None and stamp is not None and known[0] == stamp:
            self.hits += 1
            return known[1]
        shape, _error = library.load(part, config)
        if shape is None or stamp is None:
            return None
        from shincad.kernel.mesh import tessellate

        vertices, triangles = tessellate(shape, _TOLERANCE, _ANGULAR)
        mesh = (vertices.astype(np.float32), triangles.astype(np.int32))
        self._entries[key] = (stamp, mesh)
        self.dirty = True
        self.built += 1
        return mesh

    def save(self, assembly_path: str | Path | None = None) -> bool:
        """Write the sidecar (only when something new was built or the file is missing); False when nothing was written."""
        if assembly_path is not None and self.assembly_path is None:
            self.assembly_path = Path(assembly_path)
        if self.assembly_path is None or not self._entries:
            return False
        path = sidecar_path(self.assembly_path)
        if not self.dirty and path.is_file():
            return False
        arrays: dict[str, np.ndarray] = {}
        entries: dict[str, Any] = {}
        for n, (key, (stamp, (vertices, triangles))) in enumerate(self._entries.items()):
            arrays[f"v{n}"], arrays[f"t{n}"] = vertices, triangles
            entries[key] = {"stamp": stamp, "v": f"v{n}", "t": f"t{n}"}
        buffer = io.BytesIO()
        np.savez_compressed(buffer, **arrays)
        try:
            tmp = path.with_suffix(path.suffix + ".tmp")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as zf:
                zf.writestr("index.json", json.dumps({"version": SIDECAR_VERSION, "entries": entries}))
                zf.writestr("meshes.npz", buffer.getvalue())
            tmp.replace(path)
        except OSError:
            _logger.warning("could not write the mesh sidecar %s", path)
            return False
        self.dirty = False
        return True


def mesh_cache_of(document: Any) -> MeshCache:
    cache = document.runtime.get("mesh_cache")
    if cache is None:
        cache = MeshCache(document.runtime.get("asm_path"))
        document.runtime["mesh_cache"] = cache
    return cache


def display_meshes(document: Any) -> dict[str, Mesh | None]:
    """Mesh of every drawn (not suppressed, top-level) component, from the sidecar cache; ``None`` = no solid."""
    assembly = Assembly.from_dict(document.assembly_data)
    cache = mesh_cache_of(document)
    meshes: dict[str, Mesh | None] = {}
    for component in assembly.components:
        if component.suppressed:
            continue
        meshes[component.id] = cache.get(component.part_path, "" if component.part_path.lower().endswith(ASSEMBLY_SUFFIX) else component.config)
    return meshes


def write_sidecar(document: Any, assembly_path: str | Path, force: bool = False) -> bool:
    """Make sure the sidecar of a saved assembly is complete and current (large assemblies only, unless ``force``)."""
    assembly = Assembly.from_dict(document.assembly_data)
    if not (force or is_lightweight(document) or should_open_lightweight(len(assembly.components))):
        return False
    document.runtime["asm_path"] = str(assembly_path)
    cache = document.runtime.get("mesh_cache")
    if cache is None or cache.assembly_path is None or Path(cache.assembly_path) != Path(assembly_path):
        cache = MeshCache(assembly_path)
        document.runtime["mesh_cache"] = cache
    display_meshes(document)
    return cache.save(assembly_path)
