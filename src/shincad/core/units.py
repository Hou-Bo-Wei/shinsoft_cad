"""Document units: display and input only. Internally lengths are mm, angles degrees, masses grams.

``DocUnits`` is the per-document choice (單位系統 MMGS / CGS / MKS / IPS / 自訂 with length, angle and mass units and
decimals). The ``format_*`` functions turn internal values into text, the ``parse_*`` functions read what the user typed:
a bare number is in the document's unit (as in SolidWorks), a number with a unit (``1in``, ``25.4 mm``, ``1/2in``,
``90deg``, ``2lb``) is converted, and an expression that names parameters keeps meaning what it always meant.
No Qt, no kernel.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

__all__ = [
    "ANGLE_UNITS",
    "DocUnits",
    "LENGTH_UNITS",
    "MASS_UNITS",
    "MMGS",
    "SYSTEMS",
    "UnitError",
    "format_angle",
    "format_area",
    "format_length",
    "format_mass",
    "format_number",
    "format_volume",
    "param_kind",
    "parse_angle",
    "parse_length",
    "parse_mass",
    "parse_quantity",
]


class UnitError(ValueError):
    """A unit system or a typed quantity is not valid; the message is zh-TW."""


#: unit -> (factor to the internal unit, label shown)
LENGTH_UNITS: dict[str, float] = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}
ANGLE_UNITS: dict[str, float] = {"deg": 1.0, "rad": 180.0 / math.pi}
MASS_UNITS: dict[str, float] = {"g": 1.0, "kg": 1000.0, "lb": 453.59237}

LENGTH_LABELS = {"mm": "毫米", "cm": "公分", "m": "公尺", "in": "英吋", "ft": "英呎"}
ANGLE_LABELS = {"deg": "度", "rad": "弧度"}
MASS_LABELS = {"g": "公克", "kg": "公斤", "lb": "磅"}

#: What the user may type after a number (lower case).
_LENGTH_ALIASES = {
    "mm": "mm", "millimeter": "mm", "millimeters": "mm", "cm": "cm", "m": "m", "meter": "m", "meters": "m",
    "in": "in", "inch": "in", "inches": "in", '"': "in", "ft": "ft", "foot": "ft", "feet": "ft", "'": "ft",
}
_ANGLE_ALIASES = {"deg": "deg", "degree": "deg", "degrees": "deg", "°": "deg", "度": "deg", "rad": "rad", "radian": "rad", "radians": "rad"}
_MASS_ALIASES = {"g": "g", "gram": "g", "grams": "g", "kg": "kg", "lb": "lb", "lbs": "lb", "pound": "lb", "pounds": "lb"}
_ALIASES = {"length": _LENGTH_ALIASES, "angle": _ANGLE_ALIASES, "mass": _MASS_ALIASES}
_FACTORS = {"length": LENGTH_UNITS, "angle": ANGLE_UNITS, "mass": MASS_UNITS}

#: The unit-system presets: name -> (length, angle, mass).
SYSTEMS: dict[str, tuple[str, str, str]] = {
    "MMGS": ("mm", "deg", "g"),
    "CGS": ("cm", "deg", "g"),
    "MKS": ("m", "deg", "kg"),
    "IPS": ("in", "deg", "lb"),
}
SYSTEM_NAMES = {
    "MMGS": "毫米、公克、秒（MMGS）",
    "CGS": "公分、公克、秒（CGS）",
    "MKS": "公尺、公斤、秒（MKS）",
    "IPS": "英吋、磅、秒（IPS）",
    "自訂": "自訂",
}
CUSTOM = "自訂"
MAX_DECIMALS = 8


@dataclass(frozen=True)
class DocUnits:
    """The unit system of one document (frozen: use ``replace``/``with_system`` for changes)."""

    system: str = "MMGS"
    length: str = "mm"
    angle: str = "deg"
    mass: str = "g"
    length_decimals: int = 2
    angle_decimals: int = 2
    mass_decimals: int = 2

    def __post_init__(self) -> None:
        if self.length not in LENGTH_UNITS:
            raise UnitError(f"不支援的長度單位 {self.length!r}（可用：{'、'.join(LENGTH_UNITS)}）")
        if self.angle not in ANGLE_UNITS:
            raise UnitError(f"不支援的角度單位 {self.angle!r}（可用：{'、'.join(ANGLE_UNITS)}）")
        if self.mass not in MASS_UNITS:
            raise UnitError(f"不支援的質量單位 {self.mass!r}（可用：{'、'.join(MASS_UNITS)}）")
        for name in ("length_decimals", "angle_decimals", "mass_decimals"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_DECIMALS:
                raise UnitError(f"小數位數必須是 0～{MAX_DECIMALS} 的整數，收到 {value!r}")
        if self.system not in SYSTEMS and self.system != CUSTOM:
            raise UnitError(f"不支援的單位系統 {self.system!r}（可用：{'、'.join([*SYSTEMS, CUSTOM])}）")

    @classmethod
    def preset(cls, system: str, **decimals: int) -> "DocUnits":
        if system not in SYSTEMS:
            raise UnitError(f"不支援的單位系統 {system!r}（可用：{'、'.join(SYSTEMS)}；自訂請分別給長度、角度、質量單位）")
        length, angle, mass = SYSTEMS[system]
        return cls(system, length, angle, mass, **decimals)

    @property
    def is_default(self) -> bool:
        return self == MMGS

    @property
    def length_factor(self) -> float:
        """Millimetres in one length unit."""
        return LENGTH_UNITS[self.length]

    @property
    def label(self) -> str:
        """Status-bar text: the preset's name, or 自訂."""
        return self.system

    @property
    def description(self) -> str:
        if self.system in SYSTEMS:
            return f"單位系統：{SYSTEM_NAMES[self.system]}"
        return f"單位系統：自訂（長度 {LENGTH_LABELS[self.length]}、角度 {ANGLE_LABELS[self.angle]}、質量 {MASS_LABELS[self.mass]}）"

    def to_dict(self) -> dict[str, Any]:
        return {
            "system": self.system, "length": self.length, "angle": self.angle, "mass": self.mass,
            "length_decimals": self.length_decimals, "angle_decimals": self.angle_decimals, "mass_decimals": self.mass_decimals,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "DocUnits":
        """Lenient: unknown or bad entries fall back to the defaults (a damaged file must still open)."""
        if not isinstance(data, dict):
            return MMGS
        try:
            return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        except (UnitError, TypeError):
            return MMGS

    def with_changes(self, **changes: Any) -> "DocUnits":
        """A copy with the given fields; changing a unit of a preset makes the system 自訂 (and a match goes back to the preset)."""
        data = {**self.to_dict(), **{k: v for k, v in changes.items() if v is not None}}
        units_changed = any(k in changes and changes[k] is not None and changes[k] != getattr(self, k) for k in ("length", "angle", "mass"))
        if "system" in changes and changes["system"] in SYSTEMS:
            length, angle, mass = SYSTEMS[changes["system"]]
            data.update(length=length, angle=angle, mass=mass)
        elif units_changed or data["system"] == CUSTOM:
            triple = (data["length"], data["angle"], data["mass"])
            data["system"] = next((n for n, t in SYSTEMS.items() if t == triple), CUSTOM)
        return DocUnits(**data)


MMGS = DocUnits()


# -- numbers -----------------------------------------------------------------------------------


def format_number(value: float, decimals: int, *, trim: bool = True) -> str:
    """``value`` rounded to ``decimals`` places; trailing zeros are dropped unless ``trim`` is False."""
    if not math.isfinite(value):
        return str(value)
    text = f"{value:.{decimals}f}"
    if trim and "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    return text


def format_length(value_mm: float, units: DocUnits = MMGS, *, decimals: int | None = None, unit: bool = False, trim: bool = True) -> str:
    """A length in the document's unit (``unit=True`` appends the unit name)."""
    d = units.length_decimals if decimals is None else decimals
    text = format_number(value_mm / units.length_factor, d, trim=trim)
    return f"{text} {units.length}" if unit else text


def format_angle(value_deg: float, units: DocUnits = MMGS, *, decimals: int | None = None, unit: bool = False, trim: bool = True) -> str:
    d = units.angle_decimals if decimals is None else decimals
    text = format_number(value_deg / ANGLE_UNITS[units.angle], d, trim=trim)
    if unit:
        return f"{text}°" if units.angle == "deg" else f"{text} rad"
    return text


def format_mass(value_g: float, units: DocUnits = MMGS, *, decimals: int | None = None, unit: bool = False, trim: bool = True) -> str:
    d = units.mass_decimals if decimals is None else decimals
    text = format_number(value_g / MASS_UNITS[units.mass], d, trim=trim)
    return f"{text} {units.mass}" if unit else text


def format_area(value_mm2: float, units: DocUnits = MMGS, *, decimals: int | None = None, unit: bool = True) -> str:
    d = units.length_decimals if decimals is None else decimals
    text = format_number(value_mm2 / units.length_factor**2, d)
    return f"{text} {units.length}²" if unit else text


def format_volume(value_mm3: float, units: DocUnits = MMGS, *, decimals: int | None = None, unit: bool = True) -> str:
    d = units.length_decimals if decimals is None else decimals
    text = format_number(value_mm3 / units.length_factor**3, d)
    return f"{text} {units.length}³" if unit else text


_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_QUANTITY_RE = re.compile(
    rf"^\s*(?P<mixed>[+-]?\d+\s+\d+\s*/\s*\d+)\s*(?P<unit1>[^\d\s+\-*/().,][^\s]*)?\s*$"
    rf"|^\s*(?P<frac>[+-]?\d+\s*/\s*\d+)\s*(?P<unit2>[^\d\s+\-*/().,][^\s]*)?\s*$"
    rf"|^\s*(?P<num>{_NUMBER})\s*(?P<unit3>[^\d\s+\-*/().,][^\s]*)?\s*$"
)
_IDENTIFIER_RE = re.compile(r"[A-Za-z_一-鿿]")


def _read_number(match: re.Match[str]) -> tuple[float, str]:
    if match.group("mixed"):
        whole, frac = match.group("mixed").split(None, 1)
        top, bottom = (int(p) for p in frac.replace(" ", "").split("/"))
        if bottom == 0:
            raise UnitError("分母不能是 0")
        sign = -1.0 if whole.startswith("-") else 1.0
        return sign * (abs(int(whole)) + top / bottom), match.group("unit1") or ""
    if match.group("frac"):
        top, bottom = (int(p) for p in match.group("frac").replace(" ", "").split("/"))
        if bottom == 0:
            raise UnitError("分母不能是 0")
        return top / bottom, match.group("unit2") or ""
    return float(match.group("num")), match.group("unit3") or ""


def parse_quantity(
    text: str, kind: str, units: DocUnits = MMGS, evaluate: Callable[[str], float] | None = None,
) -> float:
    """The internal value (mm, degrees or grams) of what the user typed for a ``kind`` of ``"length"``, ``"angle"`` or ``"mass"``.

    A bare number is in the document's unit; with a unit suffix it is converted. Anything else goes to ``evaluate``
    (parameter expressions): text without names is an arithmetic expression in the document's unit, text that names a
    parameter returns what the evaluator says (parameters hold internal values, so nothing is converted).
    Raises ``ValueError`` (``UnitError`` for a bad unit) with a zh-TW message.
    """
    if kind not in _FACTORS:
        raise ValueError(f"unknown quantity kind {kind!r}")
    text = str(text).strip()
    if not text:
        raise UnitError("請輸入數值")
    doc_unit = getattr(units, kind)
    factors = _FACTORS[kind]
    match = _QUANTITY_RE.match(text)
    if match is not None:
        number, suffix = _read_number(match)
        if suffix:
            key = _ALIASES[kind].get(suffix.lower()) or _ALIASES[kind].get(suffix)
            if key is None:
                other = next((k for k, table in _ALIASES.items() if k != kind and suffix.lower() in table), None)
                if other is not None:
                    names = {"length": "長度", "angle": "角度", "mass": "質量"}
                    raise UnitError(f"單位 {suffix!r} 是{names[other]}單位，這裡要輸入{names[kind]}")
                raise UnitError(f"看不懂的單位 {suffix!r}")
            return number * factors[key]
        return number * factors[doc_unit]
    if evaluate is None:
        raise UnitError(f"無法解讀的數值：{text}")
    value = float(evaluate(text))
    return value if _IDENTIFIER_RE.search(text) else value * factors[doc_unit]


def parse_length(text: str, units: DocUnits = MMGS, evaluate: Callable[[str], float] | None = None) -> float:
    """Millimetres of a typed length (``25.4`` in IPS is 25.4 in; ``1in`` is always 25.4 mm)."""
    return parse_quantity(text, "length", units, evaluate)


def parse_angle(text: str, units: DocUnits = MMGS, evaluate: Callable[[str], float] | None = None) -> float:
    return parse_quantity(text, "angle", units, evaluate)


def parse_mass(text: str, units: DocUnits = MMGS, evaluate: Callable[[str], float] | None = None) -> float:
    return parse_quantity(text, "mass", units, evaluate)


# -- which parameters are lengths / angles ----------------------------------------------------

#: Parameter names that are lengths although their description does not say mm.
_LENGTH_KEYS = frozenset({"x", "y", "z"})


def param_kind(key: str, prop: dict[str, Any] | None = None) -> str | None:
    """``"length"`` or ``"angle"`` for a numeric feature parameter, else None (counts, ratios, factors ...).

    Decided from the schema: an angle by its name (``angle``, ``rotation``) or a description that says 度; a length by a
    description that mentions mm (the descriptions all state the unit) or a bare coordinate name.
    """
    prop = prop or {}
    types = prop.get("type", [])
    types = [types] if isinstance(types, str) else list(types)
    if types and not ({"number", "integer"} & set(types)):
        return None
    if "enum" in prop or ("integer" in types and "number" not in types):
        return None
    description = str(prop.get("description", ""))
    lowered = key.lower()
    if "angle" in lowered or lowered in ("rotation", "rotate") or "（度）" in description or "(度)" in description:
        return "angle"
    if "mm" in description or lowered in _LENGTH_KEYS:
        return "length"
    return None
