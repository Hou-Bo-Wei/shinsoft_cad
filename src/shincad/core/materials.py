"""材質 (materials): the material library and the material assigned to a part.

A part stores a snapshot of its material (``Part.material``: name, density, elastic modulus, Poisson's ratio, colour)
so a project file is complete without the library. The library is a JSON file in the user's app data folder
(``%APPDATA%\\shincad\\materials.json``, overridable with the ``SHINCAD_MATERIALS`` environment variable); it is
written with the common materials on first use and the user can add, edit and delete entries.

Units: density kg/m³, elastic modulus GPa, colour ``#RRGGBB``.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "Material",
    "MaterialError",
    "MaterialLibrary",
    "builtin_materials",
    "material_for_part",
    "library_path",
    "normalize_color",
]

_logger = logging.getLogger("shincad.materials")
_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}\Z")
CUSTOM_CATEGORY = "自訂材質"


class MaterialError(ValueError):
    """A material record or request is invalid; the message is user-facing (zh-TW)."""


def normalize_color(value: Any, what: str = "顏色") -> str:
    """``#rrggbb`` (lower case) from a ``#RRGGBB`` string, else ``MaterialError``."""
    if not isinstance(value, str) or _COLOR_RE.match(value) is None:
        raise MaterialError(f"{what}必須是 #RRGGBB 格式的字串，收到：{value!r}")
    return value.lower()


def _positive(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise MaterialError(f"{what}必須是大於 0 的有限數值，收到：{value!r}")
    return float(value)


@dataclass(frozen=True)
class Material:
    """One material: the physical constants the mass properties and the display colour need."""

    name: str
    density: float  # kg/m³
    elastic_modulus: float = 0.0  # GPa (0 = not given)
    poisson_ratio: float = 0.3
    color: str = "#c0c0c0"
    category: str = CUSTOM_CATEGORY
    yield_strength: float = 0.0  # MPa (0 = not given); the stress analysis' factor of safety needs it

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise MaterialError(f"材質名稱不可是空白，收到：{self.name!r}")
        object.__setattr__(self, "name", self.name.strip())
        object.__setattr__(self, "density", _positive(self.density, "密度"))
        modulus = self.elastic_modulus
        if isinstance(modulus, bool) or not isinstance(modulus, (int, float)) or not math.isfinite(modulus) or modulus < 0:
            raise MaterialError(f"彈性係數必須是不小於 0 的有限數值，收到：{modulus!r}")
        object.__setattr__(self, "elastic_modulus", float(modulus))
        ratio = self.poisson_ratio
        if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not (0.0 <= ratio < 0.5):
            raise MaterialError(f"浦松比必須介於 0 與 0.5 之間（不含 0.5），收到：{ratio!r}")
        object.__setattr__(self, "poisson_ratio", float(ratio))
        object.__setattr__(self, "color", normalize_color(self.color))
        if not isinstance(self.category, str) or not self.category.strip():
            raise MaterialError(f"材質分類不可是空白，收到：{self.category!r}")
        yield_value = self.yield_strength
        if isinstance(yield_value, bool) or not isinstance(yield_value, (int, float)) or not math.isfinite(yield_value) or yield_value < 0:
            raise MaterialError(f"降伏強度必須是不小於 0 的有限數值，收到：{yield_value!r}")
        object.__setattr__(self, "yield_strength", float(yield_value))

    @property
    def density_g_mm3(self) -> float:
        """Density in g/mm³ (what mass = volume × density needs when the volume is in mm³)."""
        return self.density * 1e-6

    @property
    def rgb(self) -> tuple[float, float, float]:
        """Colour as 0..1 floats."""
        return tuple(int(self.color[i : i + 2], 16) / 255.0 for i in (1, 3, 5))  # type: ignore[return-value]

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "category": self.category,
            "density": self.density,
            "elastic_modulus": self.elastic_modulus,
            "poisson_ratio": self.poisson_ratio,
            "color": self.color,
        }
        if self.yield_strength > 0:
            data["yield_strength"] = self.yield_strength
        return data

    @classmethod
    def from_dict(cls, data: Any) -> "Material":
        if not isinstance(data, dict):
            raise MaterialError(f"材質資料必須是物件，收到：{type(data).__name__}")
        if "name" not in data or "density" not in data:
            raise MaterialError("材質資料至少要有 name 與 density")
        return cls(
            name=data["name"],
            density=data["density"],
            elastic_modulus=data.get("elastic_modulus", 0.0),
            poisson_ratio=data.get("poisson_ratio", 0.3),
            color=data.get("color", "#c0c0c0"),
            category=data.get("category", CUSTOM_CATEGORY),
            yield_strength=data.get("yield_strength", 0.0),
        )


def builtin_materials() -> list[Material]:
    """The common materials the library starts with."""
    metal, plastic, other = "金屬", "塑膠", "其他"

    def mat(name: str, category: str, density: float, modulus: float, poisson: float, color: str, yield_mpa: float = 0.0) -> Material:
        return Material(name, density, modulus, poisson, color, category, yield_mpa)

    return [
        mat("鋁合金 6061", metal, 2700, 68.9, 0.33, "#c9ced6", 276),
        mat("鋁合金 7075", metal, 2810, 71.7, 0.33, "#bfc5cf", 503),
        mat("鋼 AISI 1020", metal, 7870, 205.0, 0.29, "#8d949c", 350),
        mat("合金鋼 AISI 4140", metal, 7850, 205.0, 0.29, "#7f858c", 415),
        mat("不鏽鋼 304", metal, 8000, 193.0, 0.29, "#d4d8dc", 215),
        mat("不鏽鋼 316", metal, 8000, 193.0, 0.30, "#cfd3d8", 205),
        mat("黃銅", metal, 8500, 100.0, 0.34, "#d8b24a", 200),
        mat("銅", metal, 8960, 110.0, 0.34, "#c8794a", 70),
        mat("鈦合金 Ti-6Al-4V", metal, 4430, 113.8, 0.34, "#a7a9ad", 880),
        mat("鑄鐵", metal, 7200, 110.0, 0.28, "#6e7378", 130),
        mat("ABS", plastic, 1040, 2.3, 0.35, "#e8e2d0", 40),
        mat("PC 聚碳酸酯", plastic, 1200, 2.4, 0.37, "#dfe6ea", 62),
        mat("尼龍 PA6", plastic, 1140, 2.8, 0.39, "#efe9dc", 70),
        mat("POM 聚甲醛", plastic, 1410, 3.1, 0.35, "#f2f2ee", 65),
        mat("PTFE 鐵氟龍", plastic, 2200, 0.5, 0.46, "#fafafa", 12),
        mat("橡膠", other, 1100, 0.01, 0.49, "#2e2e30", 10),
        mat("木材（橡木）", other, 750, 11.0, 0.35, "#b98c58", 40),
        mat("玻璃", other, 2500, 70.0, 0.22, "#cfe6ee", 50),
    ]


def library_path() -> Path:
    """Where the user's material library file lives (not created until it is first loaded)."""
    override = os.environ.get("SHINCAD_MATERIALS")
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "shincad" / "materials.json"
    return Path.home() / ".config" / "shincad" / "materials.json"


class MaterialLibrary:
    """An ordered list of :class:`Material` with JSON load/save."""

    def __init__(self, materials: list[Material] | None = None) -> None:
        self.materials: list[Material] = list(materials) if materials is not None else builtin_materials()

    # -- lookup and editing ------------------------------------------------------------------------

    def get(self, name: str) -> Material | None:
        key = str(name).strip()
        for material in self.materials:
            if material.name == key:
                return material
        folded = key.casefold()
        return next((m for m in self.materials if m.name.casefold() == folded), None)

    def names(self) -> list[str]:
        return [m.name for m in self.materials]

    def categories(self) -> list[str]:
        seen: list[str] = []
        for material in self.materials:
            if material.category not in seen:
                seen.append(material.category)
        return seen

    def add(self, material: Material) -> None:
        if self.get(material.name) is not None:
            raise MaterialError(f"已有同名的材質「{material.name}」")
        self.materials.append(material)

    def update(self, name: str, material: Material) -> None:
        """Replace the entry called ``name`` (it may be renamed to a name not used by another entry)."""
        old = self.get(name)
        if old is None:
            raise MaterialError(f"找不到材質「{name}」")
        other = self.get(material.name)
        if other is not None and other is not old:
            raise MaterialError(f"已有同名的材質「{material.name}」")
        self.materials[self.materials.index(old)] = material

    def remove(self, name: str) -> None:
        material = self.get(name)
        if material is None:
            raise MaterialError(f"找不到材質「{name}」")
        self.materials.remove(material)

    # -- file --------------------------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {"format": "shincad-materials", "version": 1, "materials": [m.to_dict() for m in self.materials]}

    @classmethod
    def from_dict(cls, data: Any) -> "MaterialLibrary":
        if not isinstance(data, dict) or not isinstance(data.get("materials"), list):
            raise MaterialError("材質庫檔案內容不正確（缺少 materials 清單）")
        library = cls([])
        for item in data["materials"]:
            library.add(Material.from_dict(item))
        return library

    def save(self, path: str | os.PathLike | None = None) -> Path:
        target = Path(path) if path is not None else library_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, target)
        return target

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> "MaterialLibrary":
        """The library file (written with the built-in materials when it does not exist yet).

        A damaged file is never overwritten: the built-in materials are used for this session and the problem is
        logged, so the user can fix or delete the file."""
        target = Path(path) if path is not None else library_path()
        if not target.exists():
            library = cls()
            try:
                library.save(target)
            except OSError:
                _logger.warning("could not write the material library %s", target, exc_info=True)
            return library
        try:
            return cls.from_dict(json.loads(target.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:  # MaterialError and JSON errors are ValueErrors
            _logger.error("material library %s is unusable (%s); using the built-in list", target, exc)
            return cls()


def material_for_part(data: Any) -> Material | None:
    """The material of a part record's ``material`` value (None for an unassigned part)."""
    if data is None:
        return None
    return Material.from_dict(data)

