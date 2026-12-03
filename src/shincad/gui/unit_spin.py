"""A QDoubleSpinBox that shows and takes numbers in the document's units while ``value()`` stays mm / degrees.

The panels of the assembly window keep their spin boxes in model units (mm, degrees); ``UnitSpinBox`` only changes what
the user sees and types (``0.25``, ``1/4"``, ``6.35 mm`` all work), so the panels' logic and ranges are untouched.
The unit name is the spin box's suffix (kept up to date). ``units_provider`` returns the document's ``DocUnits``
each time the text is made, so a change of units shows up the next time the box is shown or its value is set.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDoubleSpinBox, QLabel, QWidget

from shincad.core.units import ANGLE_UNITS, MMGS, DocUnits, UnitError, format_number, parse_quantity

#: Internal precision (decimals of the mm / degree value); what is shown follows ``decimals`` of the panel's choice.
INTERNAL_DECIMALS = 6


class UnitSpinBox(QDoubleSpinBox):
    """``kind`` is ``"length"`` or ``"angle"`` (``None``: a plain number, nothing converted)."""

    def __init__(self, kind: str | None = "length", units_provider: Callable[[], DocUnits] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._kind = kind
        self._shown_decimals = 2
        self.units_provider: Callable[[], DocUnits] = units_provider or (lambda: MMGS)
        super().setDecimals(INTERNAL_DECIMALS)
        self._apply_suffix()

    # -- kind / units ---------------------------------------------------------------------------------

    @property
    def kind(self) -> str | None:
        return self._kind

    def set_kind(self, kind: str | None) -> None:
        """Switch between length and angle (the mate panel shares one box for both)."""
        if kind != self._kind:
            self._kind = kind
            self.refresh_text()

    def units(self) -> DocUnits:
        try:
            return self.units_provider() or MMGS
        except Exception:  # noqa: BLE001  (a controller without a document: millimetres)
            return MMGS

    def unit_name(self) -> str:
        if self._kind == "length":
            return self.units().length
        if self._kind == "angle":
            return "°" if self.units().angle == "deg" else "rad"
        return ""

    def _factor(self) -> float:
        units = self.units()
        if self._kind == "length":
            return units.length_factor
        if self._kind == "angle":
            return ANGLE_UNITS[units.angle]
        return 1.0

    def _apply_suffix(self) -> None:
        if self._kind is not None:
            super().setSuffix(f" {self.unit_name()}" if self._kind == "length" else self.unit_name())

    def refresh_text(self) -> None:
        """Show the current value again (after the document's units changed)."""
        self._apply_suffix()
        self.lineEdit().setText(self.textFromValue(self.value()) + self.suffix())

    # -- the QDoubleSpinBox hooks ---------------------------------------------------------------------

    def setDecimals(self, decimals: int) -> None:  # noqa: N802  (Qt API)
        """The shown decimals; the value itself keeps ``INTERNAL_DECIMALS`` so inches do not round to 0.1 mm."""
        self._shown_decimals = max(0, int(decimals))
        self.refresh_text()

    def decimals(self) -> int:
        return self._shown_decimals

    def setSuffix(self, suffix: str) -> None:  # noqa: N802
        """Length and angle boxes always show the document's unit as suffix; a caller's ``mm`` / ``度`` is replaced."""
        if self._kind is None:
            super().setSuffix(suffix)
        else:
            self._apply_suffix()

    def textFromValue(self, value: float) -> str:  # noqa: N802
        """The number in the document's unit (the unit itself is the suffix)."""
        factor = self._factor()
        if self._kind is None or factor == 1.0:
            return format_number(value, self._shown_decimals, trim=False)
        units = self.units()
        decimals = max(self._shown_decimals, units.length_decimals if self._kind == "length" else units.angle_decimals)
        return format_number(value / factor, decimals, trim=False)

    def valueFromText(self, text: str) -> float:  # noqa: N802
        text = text.strip()
        suffix = self.suffix().strip()
        if suffix and text.endswith(suffix):
            text = text[: -len(suffix)].strip()
        if self._kind is None:
            try:
                return float(text)
            except ValueError:
                return self.value()
        try:
            return parse_quantity(text, self._kind, self.units(), None)
        except (UnitError, ValueError):
            return self.value()

    def validate(self, text: str, pos: int):  # type: ignore[no-untyped-def]  # noqa: A003
        stripped = text.strip()
        suffix = self.suffix().strip()
        if suffix and stripped.endswith(suffix):
            stripped = stripped[: -len(suffix)].strip()
        if not stripped or stripped in "-+.":
            return QValidator.State.Intermediate, text, pos
        try:
            if self._kind is None:
                float(stripped)
            else:
                parse_quantity(stripped, self._kind, self.units(), None)
        except (UnitError, ValueError):
            # half-typed units and fractions ("1 1/", "2i") stay editable
            return QValidator.State.Intermediate, text, pos
        return QValidator.State.Acceptable, text, pos

    def showEvent(self, event) -> None:  # type: ignore[no-untyped-def]  # noqa: N802
        super().showEvent(event)
        self.refresh_text()


def unit_text(template: str, units: DocUnits) -> str:
    """``template`` with the millimetre / degree written in it replaced by the document's units (``距離（mm）``)."""
    text = template
    if units.length != "mm":
        text = text.replace("(mm", f"({units.length}").replace("（mm", f"（{units.length}")
    if units.angle != "deg":
        text = text.replace("(度)", "(rad)").replace("（度）", "（rad）")
    return text


class UnitLabel(QLabel):
    """A label whose ``template`` (written with mm / 度) follows the document's units each time it is shown."""

    def __init__(self, template: str, units_provider: Callable[[], DocUnits] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(template, parent)
        self.template = template
        self.units_provider: Callable[[], DocUnits] = units_provider or (lambda: MMGS)
        self.refresh_text()

    def set_template(self, template: str) -> None:
        self.template = template
        self.refresh_text()

    def refresh_text(self) -> None:
        try:
            units = self.units_provider() or MMGS
        except Exception:  # noqa: BLE001
            units = MMGS
        self.setText(unit_text(self.template, units))

    def showEvent(self, event) -> None:  # type: ignore[no-untyped-def]  # noqa: N802
        super().showEvent(event)
        self.refresh_text()


def spin_for_suffix(suffix: str, controller) -> QDoubleSpinBox:  # type: ignore[no-untyped-def]
    """A spin box for a value whose suffix was written as ``" mm"`` or ``"°"``: it follows the controller's document units.

    Any other suffix gives a plain QDoubleSpinBox.
    """
    kind = {"mm": "length", "°": "angle"}.get(suffix.strip())
    if kind is None:
        spin = QDoubleSpinBox()
        spin.setSuffix(suffix)
        return spin
    from shincad.gui.units_ui import units_of_controller

    return UnitSpinBox(kind, lambda: units_of_controller(controller))


def refresh_unit_widgets(window: QWidget) -> None:
    """Show every unit-aware spin box and label of ``window`` again (the document's units changed)."""
    for widget in window.findChildren(UnitSpinBox):
        widget.refresh_text()
    for widget in window.findChildren(UnitLabel):
        widget.refresh_text()
