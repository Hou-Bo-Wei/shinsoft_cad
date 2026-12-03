"""Cosmetic threads in drawing views, as ISO 6410 shows them.

End view (the axis points at the viewer): a thin circle of 3/4 turn, at the major diameter of an internal thread and
at the minor diameter of an external one. Side view (the axis lies in the sheet plane): two thin lines along the
thread length, at the minor diameter of an external thread and at the major diameter of an internal one (an internal
thread is hidden inside the part, so its lines are drawn dashed). Oblique views get none.
"""

from __future__ import annotations

import math

from shincad.kernel.hlr import Curve, Frame

__all__ = ["thread_curves"]

Vec3 = tuple[float, float, float]
_PARALLEL = 1e-6


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def thread_curves(part, frame: Frame, origin: Vec3) -> tuple[list[Curve], list[Curve]]:  # type: ignore[no-untyped-def]
    """``(visible thin curves, hidden curves)`` of the cosmetic threads of ``part`` in view coordinates."""
    from shincad.core.thread_features import thread_marks

    visible: list[Curve] = []
    hidden: list[Curve] = []
    for mark in thread_marks(part):
        along = _dot(mark.axis, frame.eye)
        centre = frame.to_view(mark.origin, origin)
        radius = (mark.major if mark.internal else mark.minor) / 2.0
        if abs(along) >= 1.0 - _PARALLEL:
            arc: Curve = ("arc", centre, radius, 90.0, 360.0)  # open in the upper right quadrant
            # an internal thread seen from the far side of the part is hidden behind the material
            (hidden if (mark.internal and along > 0.0) else visible).append(arc)
        elif abs(along) <= _PARALLEL:
            end = frame.to_view(mark.end, origin)
            dx, dy = end[0] - centre[0], end[1] - centre[1]
            length = math.hypot(dx, dy)
            if length < 1e-9:
                continue
            nx, ny = -dy / length * radius, dx / length * radius
            lines: list[Curve] = [
                ("line", (centre[0] + nx, centre[1] + ny), (end[0] + nx, end[1] + ny)),
                ("line", (centre[0] - nx, centre[1] - ny), (end[0] - nx, end[1] - ny)),
            ]
            (hidden if mark.internal else visible).extend(lines)
    return visible, hidden
