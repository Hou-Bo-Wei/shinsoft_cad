"""質量屬性 in the graphics area (Wave BE): the centre of mass and the principal axes of inertia.

SolidWorks marks the centre of mass in the model and draws the principal axes through it, next to the report.  The
report dialog is modeless (the view stays usable) and everything drawn is taken away when it closes.  Part windows and
assembly windows share :class:`MassAnnotator`.
"""

from __future__ import annotations

import numpy as np

from shincad.core.units import MASS_UNITS, MMGS, DocUnits, format_length, format_mass
from shincad.gui.view_annotations import annotations_of

OWNER = "mass_properties"
CENTER_COLOR = (0.85, 0.10, 0.60)
AXIS_COLORS = ((0.90, 0.10, 0.10), (0.10, 0.62, 0.10), (0.15, 0.30, 0.95))

__all__ = ["MassAnnotator", "OWNER"]


class MassAnnotator:
    """Draws and removes the centre-of-mass marker and the principal-axes triad of one viewport."""

    def __init__(self, viewport) -> None:  # type: ignore[no-untyped-def]
        self.viewport = viewport
        self.annotations = annotations_of(viewport)

    @property
    def shown(self) -> bool:
        return self.annotations.has(OWNER)

    def show(
        self, center, axes, moments, mass: float | None, units: DocUnits = MMGS, *, name: str = "",
    ) -> None:
        """Marker at ``center`` (mm), triad along ``axes`` (rows, unit vectors), tags with the values.

        ``moments`` are the principal moments in g·mm², ``mass`` is in grams (or None).
        """
        self.clear()
        notes = self.annotations
        c = np.asarray(center, dtype=float)
        bounds = self.viewport.scene.model_bounds()
        side = max((bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4])) if bounds is not None else 100.0
        length = max(side * 0.35, 1e-3)
        scale = MASS_UNITS[units.mass] * units.length_factor**2
        unit = f"{units.mass}·{units.length}²"
        notes.add_points(OWNER, [c], CENTER_COLOR, 15.0, key="center")
        coordinates = "  ".join(f"{axis} {format_length(v, units, decimals=max(units.length_decimals, 3))}" for axis, v in zip("XYZ", c))
        lines = [f"{name + ' ' if name else ''}質心", f"{coordinates} {units.length}"]
        if mass is not None:
            lines.append(f"質量 {format_mass(mass, units, decimals=max(units.mass_decimals, 3), unit=True)}")
        notes.add_label(OWNER, "\n".join(lines), tuple(c), CENTER_COLOR, offset=(34, 36), key="center")
        tips = notes.add_triad(OWNER, tuple(c), axes, length, AXIS_COLORS, key="axes")
        for index, (tip, moment) in enumerate(zip(tips, moments), start=1):
            notes.add_label(OWNER, f"主軸 P{index}　{moment / scale:.4g} {unit}", tip, AXIS_COLORS[index - 1], offset=(14, -14), key="axes")
        self.viewport.render()

    def clear(self) -> None:
        if self.annotations.has(OWNER):
            self.annotations.clear(OWNER)
