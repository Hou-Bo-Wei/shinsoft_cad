"""Qt-free glue between a document's units and the widgets that show or take numbers (Wave AH).

Everything here converts between what the user sees (the document's units) and what the model stores (mm, degrees, grams).
``FieldUnits`` is what a number field of the property panel uses; ``units_of_controller`` finds the units of a window's document.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from shincad.core.doc_props import units_of
from shincad.core.units import ANGLE_UNITS, MMGS, DocUnits, UnitError, param_kind, parse_quantity

__all__ = ["FieldUnits", "display_text", "field_units", "length_units", "mass_report_in_units", "relabel", "units_of_controller"]


def units_of_controller(controller: Any) -> DocUnits:
    """The units of the document a controller holds (MMGS when it has none)."""
    document = getattr(controller, "document", None)
    return units_of(document) if document is not None else MMGS


def display_text(value: float) -> str:
    """A number as typed into a field: up to 10 significant digits, no trailing zeros."""
    if value == 0:
        return "0"
    text = format(value, ".10g")
    return text


class FieldUnits:
    """Converts one numeric parameter between the document's unit and the stored one (mm or degrees)."""

    def __init__(self, kind: str, units: DocUnits, evaluate: Callable[[str], float] | None = None) -> None:
        self.kind = kind
        self.units = units
        self._evaluate = evaluate
        self.factor = units.length_factor if kind == "length" else ANGLE_UNITS[units.angle]

    @property
    def unit_name(self) -> str:
        return self.units.length if self.kind == "length" else ("°" if self.units.angle == "deg" else "rad")

    @property
    def identity(self) -> bool:
        return self.factor == 1.0

    def to_text(self, stored: float) -> str:
        return display_text(stored / self.factor)

    def from_number(self, shown: float) -> float:
        return shown * self.factor

    def from_text(self, text: str) -> float | None:
        """The stored value of text that carries a unit or is plain arithmetic; None when it is not such text (a parameter name ...)."""
        try:
            return parse_quantity(text, self.kind, self.units, None)
        except UnitError:
            return None


def field_units(controller: Any, key: str, prop: dict) -> FieldUnits | None:
    """The converter of a feature parameter, or None when it needs none (not a length / angle, or mm / degrees)."""
    kind = param_kind(key, prop)
    if kind is None:
        return None
    converter = FieldUnits(kind, units_of_controller(controller))
    return None if converter.identity else converter


def length_units(controller: Any) -> FieldUnits | None:
    """The length converter of a document (None when it works in mm)."""
    converter = FieldUnits("length", units_of_controller(controller))
    return None if converter.identity else converter


def relabel(label: str, converter: FieldUnits | None) -> str:
    """Replace the unit written in a form label (``深度 (mm)``) by the document's."""
    if converter is None:
        return label
    unit = converter.unit_name
    if converter.kind == "length":
        return label.replace("(mm)", f"({unit})").replace("（mm）", f"（{unit}）")
    return label.replace("(度)", f"({unit})").replace("（度）", f"（{unit}）")


# -- mass properties report in the document's units -----------------------------------------------------


def _tensor_lines(matrix, scale: float, decimals: int) -> list[str]:  # type: ignore[no-untyped-def]
    names = "xyz"
    return [
        "  " + "  ".join(f"I{names[i]}{names[j]} = {matrix[i][j] / scale:>16.{decimals}f}" for j in range(3))
        for i in range(3)
    ]


def mass_report_in_units(result: Any, units: DocUnits, *, title: str = "", material_line: str = "", parts: list[tuple[str, float, str]] | None = None) -> str:
    """The 質量屬性 text of a part or assembly result (``mass`` g, ``volume`` mm³, ``area`` mm², ``center`` mm, inertia g·mm²)
    in ``units``. ``parts`` are (name, mass in g, material text) rows listed at the end (assemblies)."""
    from shincad.core.units import MASS_UNITS, format_mass, format_volume, format_length, format_area

    length_factor = units.length_factor
    inertia_scale = MASS_UNITS[units.mass] * length_factor**2
    inertia_unit = f"{units.mass}·{units.length}²"
    decimals = max(units.length_decimals, 3)
    lines = [title] if title else []
    if material_line:
        lines.append(material_line)
    mass = getattr(result, "mass", None)
    if mass is not None:
        lines.append(f"質量：{format_mass(mass, units, decimals=max(units.mass_decimals, 3), unit=True)}")
    lines.append(f"體積：{format_volume(result.volume, units, decimals=decimals)}")
    area = getattr(result, "area", None)
    if area is not None:
        lines.append(f"表面積：{format_area(area, units, decimals=decimals)}")
    cx, cy, cz = (format_length(v, units, decimals=decimals, trim=False) for v in result.center)
    lines += [f"質心：X {cx}  Y {cy}  Z {cz} {units.length}", "", f"主軸與主慣性矩（取自質心，單位 {inertia_unit}）："]
    for label, value, axis in zip("123", result.principal_moments, result.principal_axes):
        lines.append(f"  P{label} = {value / inertia_scale:>16.{decimals}f}   軸向 ({axis[0]:+.4f}, {axis[1]:+.4f}, {axis[2]:+.4f})")
    lines += ["", f"慣性矩（取自質心，座標軸與世界座標平行，單位 {inertia_unit}）：", *_tensor_lines(result.inertia_center, inertia_scale, decimals)]
    lines += ["", f"慣性矩（取自世界座標原點，單位 {inertia_unit}）：", *_tensor_lines(result.inertia_origin, inertia_scale, decimals)]
    if parts:
        lines += ["", "各零件："]
        for name, part_mass, material in parts:
            lines.append(f"  {name}：{format_mass(part_mass, units, decimals=max(units.mass_decimals, 3), unit=True)}，材質 {material}")
    return "\n".join(lines)
