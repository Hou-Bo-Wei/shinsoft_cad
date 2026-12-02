"""The model a drawing shows: a part (``.shcad``) or an assembly (``.shasm``), loaded once and reloaded when the files change."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cadquery
import numpy as np

__all__ = ["ModelSource", "SourceComponent", "load_source", "source_for", "invalidate"]

Vec3 = tuple[float, float, float]


@dataclass
class SourceComponent:
    id: str
    name: str
    path: str
    shape: cadquery.Shape  # in assembly coordinates
    center: Vec3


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

    @property
    def bbox(self) -> tuple[Vec3, Vec3]:
        if self.shape is None:
            return ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
        box = self.shape.BoundingBox()
        return ((box.xmin, box.ymin, box.zmin), (box.xmax, box.ymax, box.zmax))

    @property
    def center(self) -> Vec3:
        lo, hi = self.bbox
        return ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)

    @property
    def key(self) -> tuple:
        """Changes whenever a file the model depends on changes (used to invalidate view geometry)."""
        return (self.kind, self.path, tuple(self.deps))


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


def _load_part(path: str) -> ModelSource:
    from shincad.core.fileio import FileFormatError, load_document

    source = ModelSource("part", path, deps=[_stamp(path)])
    try:
        document = load_document(path)
    except FileFormatError as exc:
        source.error = str(exc)
        return source
    except Exception as exc:  # noqa: BLE001  (a damaged file must not crash the drawing)
        source.error = f"無法讀取零件檔 '{path}'：{exc}"
        return source
    part = document.parts[0] if document.parts else None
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
    solids: list[cadquery.Shape] = []
    for component in assembly.components:
        source.deps.append(_stamp(component.part_path))
        shape = shapes.get(component.id)
        if shape is None:
            continue
        world = world_shape(shape, np.array(P.from_list(component.transform)))
        box = world.BoundingBox()
        source.components.append(
            SourceComponent(
                component.id, component.name, component.part_path, world,
                ((box.xmin + box.xmax) / 2, (box.ymin + box.ymax) / 2, (box.zmin + box.zmax) / 2),
            )
        )
        solids.append(world)
    if not solids:
        source.error = "組合件沒有可顯示的零組件" + (f"（{next(iter(errors.values()))}）" if errors else "")
        return source
    source.shape = cadquery.Compound.makeCompound(solids)
    return source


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


def source_for(drawing: dict[str, Any]) -> ModelSource:
    model = drawing.get("model") or {}
    return load_source(model.get("path", ""), model.get("kind", "none"))
