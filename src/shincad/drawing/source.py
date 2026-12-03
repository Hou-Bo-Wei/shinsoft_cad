"""The model a drawing shows: a part (``.shcad``) or an assembly (``.shasm``), loaded once and reloaded when the files change."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cadquery
import numpy as np

__all__ = ["ModelSource", "SourceComponent", "configured_source", "exploded_source", "load_source", "source_for", "invalidate"]

Vec3 = tuple[float, float, float]


@dataclass
class SourceComponent:
    id: str
    name: str
    path: str
    shape: cadquery.Shape  # in assembly coordinates
    center: Vec3
    #: 4x4 pose that moved the part's own shape into assembly coordinates (for part-level references).
    pose: Any = None


@dataclass
class ModelSource:
    kind: str  # "part" | "assembly" | "none"
    path: str = ""
    shape: cadquery.Shape | None = None
    #: The loaded part (feature tree, sketches) of a part drawing, for 「模型項目」.
    part: Any = None
    components: list[SourceComponent] = field(default_factory=list)
    #: The typed assembly (``shincad.assembly.model.Assembly``) of an assembly drawing, for the harness view.
    assembly: Any = None
    error: str = ""
    deps: list[tuple[str, int, int]] = field(default_factory=list)
    #: Derived data that is valid as long as this loaded model is (edge tables, resolved references, model items).
    cache: dict = field(default_factory=dict, repr=False, compare=False)
    #: View coordinates are measured from this point (default: the centre of the bounding box).
    origin: Vec3 | None = None
    exploded: bool = False
    #: Part configuration (組態) this part was loaded in; empty = the one saved as active.
    config: str = ""

    @property
    def bbox(self) -> tuple[Vec3, Vec3]:
        if self.shape is None:
            return ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        box = self.shape.BoundingBox()
        return ((box.xmin, box.ymin, box.zmin), (box.xmax, box.ymax, box.zmax))

    @property
    def center(self) -> Vec3:
        if self.origin is not None:
            return self.origin
        lo, hi = self.bbox
        return ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)

    @property
    def key(self) -> tuple:
        """Changes whenever a file the model depends on changes (used to invalidate view geometry)."""
        return (self.kind, self.path, tuple(self.deps), self.exploded) + ((self.config,) if self.config else ())


_cache: dict[str, ModelSource] = {}
_lock = threading.RLock()


def _stamp(path: str) -> tuple[str, int, int]:
    try:
        info = os.stat(path)
        return (path, info.st_mtime_ns, info.st_size)
    except OSError:
        return (path, 0, -1)


def invalidate(path: str | None = None) -> None:
    with _lock:
        if path is None:
            _cache.clear()
        else:
            _cache.pop(str(Path(path)), None)


def _load_part(path: str, config: str = "") -> ModelSource:
    from shincad.core.fileio import FileFormatError, load_document

    source = ModelSource("part", path, deps=[_stamp(path)], config=config)
    try:
        document = load_document(path)
    except FileFormatError as exc:
        source.error = str(exc)
        return source
    except Exception as exc:  # noqa: BLE001  (a damaged file must not crash the drawing)
        source.error = f"無法讀取零件檔 '{path}'：{exc}"
        return source
    part = document.parts[0] if document.parts else None
    if part is not None and config:
        if not part.configs.has(config):
            source.error = f"零件檔 '{Path(path).name}' 沒有組態「{config}」（有：{'、'.join(part.configs.names())}）"
            return source
        part.configs.activate(config)
        part.rebuild()
    if part is None or part.shape is None:
        source.error = f"零件檔 '{Path(path).name}' 沒有實體"
        return source
    source.part = part
    source.shape = part.shape
    return source


def _load_assembly(path: str) -> ModelSource:
    from shincad.assembly import poses as P
    from shincad.assembly.fileio import FileFormatError, load_assembly
    from shincad.assembly.library import library
    from shincad.assembly.model import get_assembly
    from shincad.assembly.problem import component_shapes, world_shape

    source = ModelSource("assembly", path, deps=[_stamp(path)])
    try:
        document = load_assembly(path)
        assembly = get_assembly(document)
    except FileFormatError as exc:
        source.error = str(exc)
        return source
    except Exception as exc:  # noqa: BLE001
        source.error = f"無法讀取組合件檔 '{path}'：{exc}"
        return source
    source.assembly = assembly
    shapes, errors = component_shapes(assembly)
    if assembly.features:  # 組合件特徵 (除料／孔) show in the drawing views, the BOM and the mass
        from shincad.assembly.asm_features import effective_shapes

        shapes = effective_shapes(assembly, shapes)
    source.cache["local_shapes"] = shapes
    solids: list[cadquery.Shape] = []
    for component in assembly.components:
        source.deps.append(_stamp(component.part_path))
        shape = shapes.get(component.id)
        if shape is None:
            continue
        pose = np.array(P.from_list(component.transform))
        world = world_shape(shape, pose)
        box = world.BoundingBox()
        source.components.append(
            SourceComponent(
                component.id, component.name, component.part_path, world,
                ((box.xmin + box.xmax) / 2, (box.ymin + box.ymax) / 2, (box.zmin + box.zmax) / 2), pose,
            )
        )
        solids.append(world)
    if not solids:
        source.error = "組合件沒有可顯示的零組件" + (f"（{next(iter(errors.values()))}）" if errors else "")
        return source
    source.shape = cadquery.Compound.makeCompound(solids)
    return source


def exploded_source(source: ModelSource) -> ModelSource:
    """The assembly with its 爆炸視圖 steps applied (the same source when it has none or is not an assembly).

    View coordinates keep the origin of the assembled model, so a view switched to the exploded state stays where it is.
    """
    assembly = source.assembly
    if source.exploded or assembly is None or not assembly.explode.steps or source.shape is None:
        return source
    cached = source.cache.get("exploded")
    if cached is not None:
        return cached
    from shincad.assembly import poses as P
    from shincad.assembly.explode import explode_offsets, exploded_poses
    from shincad.assembly.problem import world_shape

    solved = {c.id: np.array(P.from_list(c.transform)) for c in assembly.components}
    moved = exploded_poses(solved, explode_offsets(assembly, solved))
    local = source.cache.get("local_shapes", {})
    result = ModelSource("assembly", source.path, assembly=assembly, deps=source.deps, origin=source.center, exploded=True)
    result.cache["local_shapes"] = local
    result.cache["local_edges"] = source.cache.setdefault("local_edges", {})
    solids: list[cadquery.Shape] = []
    for original in source.components:
        shape = local.get(original.id)
        if shape is None:
            continue
        world = world_shape(shape, moved[original.id])
        box = world.BoundingBox()
        result.components.append(
            SourceComponent(
                original.id, original.name, original.path, world,
                ((box.xmin + box.xmax) / 2, (box.ymin + box.ymax) / 2, (box.zmin + box.zmax) / 2), moved[original.id],
            )
        )
        solids.append(world)
    result.shape = cadquery.Compound.makeCompound(solids)
    source.cache["exploded"] = result
    return result


def load_source(path: str, kind: str) -> ModelSource:
    """Load (or fetch from the cache) the model at ``path``; ``source.error`` says why it could not be loaded."""
    if not path or kind == "none":
        return ModelSource("none", path)
    key = str(Path(path))
    with _lock:
        entry = _cache.get(key)
        if entry is not None and all(_stamp(p) == (p, m, s) for p, m, s in entry.deps):
            return entry
        if not Path(path).is_file():
            return ModelSource(kind, path, error=f"找不到模型檔 '{path}'", deps=[_stamp(path)])
        source = _load_assembly(path) if kind == "assembly" else _load_part(path)
        _cache[key] = source
        return source


def configured_source(source: ModelSource, config: str) -> ModelSource:
    """``source`` (a part) loaded in part configuration ``config`` (cached like the main source); others are returned as is."""
    if not config or source.kind != "part" or source.config == config or not source.path:
        return source
    key = f"{Path(source.path)}::{config}"
    with _lock:
        entry = _cache.get(key)
        if entry is not None and all(_stamp(p) == (p, m, s) for p, m, s in entry.deps):
            return entry
        result = _load_part(source.path, config)
        _cache[key] = result
        return result


def source_for(drawing: dict[str, Any]) -> ModelSource:
    model = drawing.get("model") or {}
    return load_source(model.get("path", ""), model.get("kind", "none"))
