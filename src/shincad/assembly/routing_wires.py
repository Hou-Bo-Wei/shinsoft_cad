"""Wire and cable library: a small JSON file of wire specifications (電線／電纜規格).

Each entry has a name, a conductor size (mm² and/or AWG), the outer diameter, a colour and the smallest
bend radius. A cable has several cores (``cores``: a colour per core) and one outer diameter for the
whole cable. The library lives in the user's config folder (``%APPDATA%\\shincad\\wires.json``); when the
file does not exist the built-in defaults are used. Assignments copy the numbers they need, so editing
the library later never changes an assembly that already used a spec.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "COLOR_NAMES",
    "WireLibrary",
    "WireSpec",
    "default_specs",
    "library_path",
]

#: Colour names (zh-TW) with their display RGB; anything else is shown in grey.
COLOR_NAMES: dict[str, tuple[int, int, int]] = {
    "紅": (214, 40, 40),
    "黑": (30, 30, 30),
    "藍": (40, 90, 220),
    "綠": (40, 160, 70),
    "黃": (240, 200, 30),
    "白": (240, 240, 240),
    "橘": (240, 130, 30),
    "棕": (120, 75, 40),
    "紫": (130, 60, 180),
    "灰": (140, 140, 140),
    "粉紅": (240, 150, 190),
    "黃綠": (150, 200, 40),
}


@dataclass
class WireSpec:
    name: str
    #: conductor cross-section in mm² (0 = unknown) and AWG gauge (0 = unknown)
    size_mm2: float
    awg: int
    #: outer diameter of the wire, or of the whole cable (mm)
    outer_diameter: float
    color: str
    #: smallest bend radius (mm)
    bend_radius: float
    #: cable: the colour of each core (empty for a single wire)
    cores: list[str] = field(default_factory=list)

    @property
    def is_cable(self) -> bool:
        return bool(self.cores)

    @property
    def kind(self) -> str:
        return "cable" if self.is_cable else "wire"

    @property
    def size_text(self) -> str:
        parts = []
        if self.size_mm2:
            parts.append(f"{self.size_mm2:g} mm²")
        if self.awg:
            parts.append(f"AWG{self.awg}")
        return " / ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "size_mm2": self.size_mm2,
            "awg": self.awg,
            "outer_diameter": self.outer_diameter,
            "color": self.color,
            "bend_radius": self.bend_radius,
        }
        if self.cores:
            data["cores"] = list(self.cores)
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "WireSpec":
        if not isinstance(d, dict):
            raise ValueError("電線規格必須是物件")
        name = d.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("電線規格需要名稱 (name)")
        spec = cls(
            name=name.strip(),
            size_mm2=float(d.get("size_mm2", 0.0) or 0.0),
            awg=int(d.get("awg", 0) or 0),
            outer_diameter=float(d.get("outer_diameter", 0.0)),
            color=str(d.get("color", "") or ""),
            bend_radius=float(d.get("bend_radius", 0.0) or 0.0),
            cores=[str(c) for c in d.get("cores", []) or []],
        )
        spec.validate()
        return spec

    def validate(self) -> None:
        if not self.outer_diameter > 0:
            raise ValueError(f"電線規格「{self.name}」的外徑必須大於 0")
        if self.bend_radius < 0 or self.size_mm2 < 0 or self.awg < 0:
            raise ValueError(f"電線規格「{self.name}」的數值不可為負")
        if self.bend_radius == 0:
            self.bend_radius = round(self.outer_diameter * 4.0, 3)


def default_specs() -> list[WireSpec]:
    """Built-in library: common single-core hook-up wires and two cables."""
    def wire(name: str, mm2: float, awg: int, od: float, color: str) -> WireSpec:
        return WireSpec(name, mm2, awg, od, color, round(od * 4.0, 2))

    return [
        wire("AWG24 紅", 0.2, 24, 1.4, "紅"),
        wire("AWG24 黑", 0.2, 24, 1.4, "黑"),
        wire("AWG22 紅", 0.35, 22, 1.6, "紅"),
        wire("AWG22 黑", 0.35, 22, 1.6, "黑"),
        wire("AWG22 藍", 0.35, 22, 1.6, "藍"),
        wire("AWG22 黃", 0.35, 22, 1.6, "黃"),
        wire("AWG20 紅", 0.5, 20, 2.0, "紅"),
        wire("AWG20 黑", 0.5, 20, 2.0, "黑"),
        wire("AWG18 紅", 0.82, 18, 2.4, "紅"),
        wire("AWG18 黑", 0.82, 18, 2.4, "黑"),
        wire("AWG16 黑", 1.3, 16, 3.0, "黑"),
        WireSpec("2C AWG22 電纜", 0.35, 22, 4.2, "黑", 17.0, ["紅", "黑"]),
        WireSpec("4C AWG24 電纜", 0.2, 24, 4.8, "灰", 19.0, ["紅", "黑", "藍", "白"]),
    ]


def library_path() -> Path:
    """Where the user's library file lives (not created until it is saved)."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "shincad" / "wires.json"
    return Path.home() / ".config" / "shincad" / "wires.json"


class WireLibrary:
    """An ordered list of :class:`WireSpec` with JSON load/save."""

    def __init__(self, specs: list[WireSpec] | None = None) -> None:
        self.specs: list[WireSpec] = list(specs) if specs is not None else default_specs()

    def get(self, name: str) -> WireSpec | None:
        key = name.strip()
        for spec in self.specs:
            if spec.name == key:
                return spec
        folded = key.casefold()
        return next((s for s in self.specs if s.name.casefold() == folded), None)

    def names(self) -> list[str]:
        return [s.name for s in self.specs]

    def add(self, spec: WireSpec) -> None:
        spec.validate()
        if self.get(spec.name) is not None:
            raise ValueError(f"已有同名的電線規格「{spec.name}」")
        self.specs.append(spec)

    def remove(self, name: str) -> None:
        spec = self.get(name)
        if spec is None:
            raise KeyError(f"找不到電線規格「{name}」")
        self.specs.remove(spec)

    def to_dict(self) -> dict[str, Any]:
        return {"format": "shincad-wires", "version": 1, "wires": [s.to_dict() for s in self.specs]}

    @classmethod
    def from_dict(cls, data: Any) -> "WireLibrary":
        if not isinstance(data, dict) or not isinstance(data.get("wires"), list):
            raise ValueError("電線庫檔案內容不正確（缺少 wires 清單）")
        library = cls([])
        for item in data["wires"]:
            library.add(WireSpec.from_dict(item))
        return library

    def save(self, path: str | os.PathLike | None = None) -> Path:
        target = Path(path) if path is not None else library_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, target)
        return target

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> "WireLibrary":
        """The library at ``path`` (default: the user's file); built-in defaults when it does not exist.

        A damaged file raises ``ValueError`` (zh-TW) instead of silently falling back, so a user's list
        is never replaced by the defaults without them noticing."""
        target = Path(path) if path is not None else library_path()
        if not target.is_file():
            return cls()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"無法讀取電線庫 '{target}'：{exc}") from None
        return cls.from_dict(data)
