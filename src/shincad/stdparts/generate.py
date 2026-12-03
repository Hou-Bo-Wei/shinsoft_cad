"""Build the standard parts as ordinary parametric parts (sketch + extrude features) and cache them as ``.shcad``.

The thread is cosmetic: the shank is a plain cylinder at the major diameter. The files are written once into the
user's folder (``%APPDATA%\\shincad\\stdparts``, overridable with ``SHINCAD_STDPARTS``) and rewritten when the
generator's version changes.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import shincad.sketch  # noqa: F401  (registers the sketch / extrude feature types)
from shincad.core.document import Document
from shincad.core.features import Feature
from shincad.core.fileio import save_document
from shincad.core.materials import Material
from shincad.kernel.topology import list_faces
from shincad.sketch.model import Sketch
from shincad.sketch.plane import SketchPlane
from shincad.stdparts.catalog import StdPart, StdSpec, get_standard

__all__ = ["MateFaces", "build_part", "cache_dir", "ensure_part", "mate_faces", "spec_of"]

_VERSION = 1
_STEEL = Material("鋼 AISI 1020", 7870, 205.0, 0.29, "#8d949c", "金屬")
_BEARING_STEEL = Material("合金鋼 AISI 4140", 7850, 205.0, 0.29, "#7f858c", "金屬")


def cache_dir() -> Path:
    override = os.environ.get("SHINCAD_STDPARTS")
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "shincad" / "stdparts"
    return Path.home() / ".config" / "shincad" / "stdparts"


def spec_of(standard: str, size: str, length: float | None = None) -> tuple[StdPart, StdSpec]:
    kind = get_standard(standard)
    return kind, kind.spec(size, length)


# -- feature helpers ---------------------------------------------------------------------------


class _Builder:
    def __init__(self, name: str) -> None:
        self.document = Document(name=name)
        self.part = self.document.add_part(name)

    def _add(self, type_name: str, name: str, params: dict) -> str:
        feature = Feature(id=self.document.new_id("f"), type=type_name, name=name, params=params)
        self.part.insert_feature(feature)
        return feature.id

    def extrude(self, name: str, z: float, fill, depth: float, *, down: bool = False, cut: bool = False) -> None:  # noqa: ANN001
        """Extrude a profile drawn on the plane ``z`` by ``depth`` (towards -Z with ``down``)."""
        sketch = Sketch(SketchPlane.from_dict({"origin": [0, 0, z], "x_dir": [1, 0, 0], "y_dir": [0, 1, 0]}))
        fill(sketch)
        sketch_id = self._add("sketch", f"{name} 草圖", {"sketch": sketch.to_dict()})
        params: dict = {"sketch": sketch_id, "depth": float(depth), "mode": "cut" if cut else "add"}
        if down:
            params["reverse"] = True
        self._add("extrude", name, params)

    def finish(self, material: Material, description: str, path: Path) -> Path:
        self.part.material = material.to_dict()
        self.part.configs.base.description = description
        self.document.rebuild_all()
        bad = [(f.name, s.message) for f in self.part.features if (s := self.part.statuses[f.id]).state == "error"]
        if bad:
            raise RuntimeError(f"標準件 {description} 建構失敗：{bad}")
        path.parent.mkdir(parents=True, exist_ok=True)
        save_document(self.document, path)
        return path


def _circle(radius: float):  # noqa: ANN202
    return lambda sketch: sketch.add_circle_xy(0.0, 0.0, radius)


def _hexagon(sketch: Sketch, across_flats: float) -> None:
    radius = across_flats / math.sqrt(3.0)  # corner radius
    points = [sketch.add_point(radius * math.cos(math.radians(60 * i)), radius * math.sin(math.radians(60 * i))) for i in range(6)]
    for i in range(6):
        sketch.add_line(points[i], points[(i + 1) % 6])


def build_part(standard: str, size: str, length: float | None, path: str | os.PathLike) -> Path:
    """Write the part ``standard size x length`` to ``path`` (a ``.shcad`` file)."""
    kind, spec = spec_of(standard, size, length)
    d = spec.dims
    builder = _Builder(spec.designation)
    if kind.key == "iso4762":
        builder.extrude("頭部", 0.0, _circle(d["dk"] / 2), d["k"])
        builder.extrude("桿部", 0.0, _circle(d["d"] / 2), spec.length or 0.0, down=True)
        builder.extrude("六角窩", d["k"], lambda s: _hexagon(s, d["s"]), d["t"], down=True, cut=True)
    elif kind.key == "iso4017":
        builder.extrude("頭部", 0.0, lambda s: _hexagon(s, d["s"]), d["k"])
        builder.extrude("桿部", 0.0, _circle(d["d"] / 2), spec.length or 0.0, down=True)
    elif kind.key == "iso4026":
        builder.extrude("桿部", 0.0, _circle(d["d"] / 2), spec.length or 0.0, down=True)
        builder.extrude("六角窩", 0.0, lambda s: _hexagon(s, d["s"]), d["t"], down=True, cut=True)
    elif kind.key in ("iso4032", "iso4035"):
        def nut(sketch: Sketch) -> None:
            _hexagon(sketch, d["s"])
            sketch.add_circle_xy(0.0, 0.0, d["d"] / 2)

        builder.extrude("螺帽本體", 0.0, nut, d["m"])
    elif kind.key == "din127":
        def spring(sketch: Sketch) -> None:
            sketch.add_circle_xy(0.0, 0.0, d["d2"] / 2)
            sketch.add_circle_xy(0.0, 0.0, d["d1"] / 2)

        height = 2.0 * d["s"]
        builder.extrude("墊圈本體", 0.0, spring, height)
        gap = max(0.15 * d["s"], 0.15)  # the split of the ring
        builder.extrude(
            "開口", 0.0, lambda s: s.add_rectangle(d["d1"] / 2 - 0.5, -gap / 2, d["d2"] / 2 + 0.5, gap / 2), height, cut=True
        )
    elif kind.key == "iso7089":
        def washer(sketch: Sketch) -> None:
            sketch.add_circle_xy(0.0, 0.0, d["d2"] / 2)
            sketch.add_circle_xy(0.0, 0.0, d["d1"] / 2)

        builder.extrude("墊圈本體", 0.0, washer, d["h"])
    elif kind.key == "iso15":
        inner, outer, width = d["d"] / 2, d["D"] / 2, d["B"]
        span = outer - inner

        def ring(low: float, high: float):  # noqa: ANN202
            def draw(sketch: Sketch) -> None:
                sketch.add_circle_xy(0.0, 0.0, high)
                sketch.add_circle_xy(0.0, 0.0, low)

            return draw

        builder.extrude("外環", 0.0, ring(outer - 0.3 * span, outer), width)
        builder.extrude("內環", 0.0, ring(inner, inner + 0.3 * span), width)
        # a thin disc between the two rings keeps the bearing one solid (the balls are not modelled)
        builder.extrude("保持環", 0.3 * width, ring(inner + 0.25 * span, outer - 0.25 * span), 0.4 * width)
    elif kind.key == "iso2338":
        builder.extrude("銷", 0.0, _circle(d["d"] / 2), spec.length or 0.0, down=True)
    else:  # pragma: no cover - the catalog and this function are edited together
        raise ValueError(f"沒有 {kind.standard} 的產生程式")
    material = _BEARING_STEEL if kind.role == "bearing" else _STEEL
    return builder.finish(material, spec.designation, Path(path))


def ensure_part(standard: str, size: str, length: float | None = None, folder: str | os.PathLike | None = None) -> Path:
    """The cached ``.shcad`` of a standard part, generated on first use (and again when the generator changed)."""
    kind, spec = spec_of(standard, size, length)
    base = (Path(folder) if folder is not None else cache_dir()) / f"v{_VERSION}" / kind.key
    target = base / f"{spec.file_stem}.shcad"
    if not target.is_file():
        build_part(standard, size, length, target)
    return target


# -- what a part can be mated through ------------------------------------------------------------------


class MateFaces:
    """Indices (into the part's current faces) of the faces the Smart Fastener rules use."""

    def __init__(self, cylinders: list[tuple[float, int]], stop: int | None) -> None:
        #: (radius, face index) of the cylindrical faces whose axis is the part axis
        self.cylinders = cylinders
        #: the bearing face at z = 0 with normal -Z (None for a pin)
        self.stop = stop

    def cylinder_near(self, radius: float) -> tuple[float, int] | None:
        if not self.cylinders:
            return None
        return min(self.cylinders, key=lambda item: abs(item[0] - radius))


def mate_faces(shape) -> MateFaces:  # noqa: ANN001
    cylinders: list[tuple[float, int]] = []
    stop: tuple[float, int] | None = None
    for face in list_faces(shape):
        if face.surface_type == "cylinder" and face.axis is not None and abs(abs(face.axis[2]) - 1.0) < 1e-6 and face.radius:
            cylinders.append((float(face.radius), face.index))
        elif (
            face.surface_type == "plane" and face.normal is not None and face.normal[2] < -0.999999
            and abs(face.center[2]) < 1e-6
        ):
            if stop is None or face.area > stop[0]:
                stop = (face.area, face.index)
    return MateFaces(cylinders, None if stop is None else stop[1])
