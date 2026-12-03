"""Units of the result values: stress in MPa or psi and lengths in the document's unit (the engine always works in MPa / mm)."""

from __future__ import annotations

from dataclasses import dataclass

from shincad.core.units import LENGTH_UNITS, MMGS, DocUnits

__all__ = ["MPA_TO_PSI", "ResultUnits", "result_units"]

MPA_TO_PSI = 145.03773773


@dataclass(frozen=True)
class ResultUnits:
    stress_label: str = "MPa"
    #: value in MPa times this = value in ``stress_label``
    stress_factor: float = 1.0
    length_label: str = "mm"
    #: millimetres in one ``length_label``
    length_factor: float = 1.0

    def stress(self, mpa: float) -> float:
        return mpa * self.stress_factor

    def length(self, mm: float) -> float:
        return mm / self.length_factor

    def stress_text(self, mpa: float, digits: int = 4) -> str:
        return f"{self.stress(mpa):.{digits}g} {self.stress_label}"

    def length_text(self, mm: float, digits: int = 4) -> str:
        return f"{self.length(mm):.{digits}g} {self.length_label}"


def result_units(units: DocUnits | None) -> ResultUnits:
    """MPa and mm unless the document works in inches / feet / pounds, which get psi and the document's length unit."""
    units = units or MMGS
    imperial = units.length in ("in", "ft") or units.mass == "lb"
    return ResultUnits(
        "psi" if imperial else "MPa", MPA_TO_PSI if imperial else 1.0, units.length, LENGTH_UNITS[units.length]
    )
