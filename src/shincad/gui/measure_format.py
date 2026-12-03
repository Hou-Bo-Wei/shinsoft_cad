"""Number format of the 量測 tool: the document's units, optionally another length unit, and the panel's precision."""

from __future__ import annotations

from shincad.core.units import ANGLE_UNITS, LENGTH_UNITS, MMGS, DocUnits
from shincad.kernel.measure_result import MeasureFormat

#: Length units the panel offers besides 「文件單位」.
UNIT_CHOICES: tuple[str, ...] = ("mm", "cm", "m", "in")
DEFAULT_DECIMALS = 3


def measure_format(units: DocUnits = MMGS, unit: str | None = None, decimals: int = DEFAULT_DECIMALS) -> MeasureFormat:
    """The format for ``units`` (the document's); ``unit`` overrides the length unit (None = the document's)."""
    length = unit if unit in LENGTH_UNITS else units.length
    return MeasureFormat(
        length_factor=LENGTH_UNITS[length],
        length_unit=length,
        decimals=int(decimals),
        angle_unit=units.angle if units.angle in ANGLE_UNITS else "deg",
    )
