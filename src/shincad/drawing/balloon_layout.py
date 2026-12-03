"""Layout of automatic part balloons (自動零件號球): balloons sit on a rectangle around the view, in the order of their targets.

Everything here works in view coordinates for the inputs and results, and in paper millimetres for the spacing: each target
is projected from the view's centre onto the rectangle, then the positions are spread along the perimeter so that no two
balloons overlap. Targets that lie close together can be grouped into one stacked balloon (堆疊零件號球).
"""

from __future__ import annotations

import math

__all__ = ["layout_around", "stack_groups"]

Vec2 = tuple[float, float]


def _perimeter_point(t: float, hw: float, hh: float) -> Vec2:
    """The point at distance ``t`` along the rectangle ``[-hw, hw] x [-hh, hh]``, counter-clockwise from the lower right corner."""
    total = 4 * (hw + hh)
    t %= total
    if t < 2 * hh:  # right side, going up
        return (hw, -hh + t)
    t -= 2 * hh
    if t < 2 * hw:  # top, going left
        return (hw - t, hh)
    t -= 2 * hw
    if t < 2 * hh:  # left side, going down
        return (-hw, hh - t)
    t -= 2 * hh
    return (-hw + t, -hh)  # bottom, going right


def _perimeter_param(p: Vec2, hw: float, hh: float) -> float:
    x, y = p
    eps = 1e-9
    if abs(x - hw) < eps and -hh - eps <= y <= hh + eps:
        return y + hh
    if abs(y - hh) < eps:
        return 2 * hh + (hw - x)
    if abs(x + hw) < eps:
        return 2 * hh + 2 * hw + (hh - y)
    return 4 * hh + 2 * hw + (x + hw)


def layout_around(
    box: tuple[float, float, float, float], scale: float, targets: list[Vec2], *, radius: float = 5.0, margin: float = 12.0, gap: float = 2.0
) -> list[Vec2]:
    """Balloon centres (view coordinates) for ``targets``, one per target, on a rectangle ``margin`` paper mm outside ``box``.

    ``box`` is the view's drawing box (view coordinates), ``scale`` the view scale, ``radius`` the balloon radius (paper mm)."""
    if not targets:
        return []
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    spacing = 2 * radius + gap
    extra = 0.0
    while True:
        hw = (box[2] - box[0]) / 2 * scale + margin + extra
        hh = (box[3] - box[1]) / 2 * scale + margin + extra
        if 4 * (hw + hh) >= spacing * len(targets) * 1.05:
            break
        extra += 4.0  # too many balloons for this perimeter: stand a little further out
    params: list[tuple[float, int]] = []
    for index, (tx, ty) in enumerate(targets):
        dx, dy = (tx - cx) * scale, (ty - cy) * scale
        if math.hypot(dx, dy) < 1e-9:
            dx, dy = 1.0, 1.0
        k = min(hw / abs(dx) if abs(dx) > 1e-12 else math.inf, hh / abs(dy) if abs(dy) > 1e-12 else math.inf)
        params.append((_perimeter_param((dx * k, dy * k), hw, hh), index))
    params.sort()
    total = 4 * (hw + hh)
    values = [p for p, _ in params]
    for i in range(1, len(values)):  # push balloons forward until the gaps are wide enough
        values[i] = max(values[i], values[i - 1] + spacing)
    if values[-1] - values[0] > total - spacing:  # the chain would wrap onto its own start: spread them evenly instead
        values = [values[0] + i * total / len(values) for i in range(len(values))]
    out: list[Vec2 | None] = [None] * len(targets)
    for value, (_p, index) in zip(values, params):
        px, py = _perimeter_point(value, hw, hh)
        out[index] = (cx + px / scale, cy + py / scale)
    return [p for p in out if p is not None]


def stack_groups(targets: list[Vec2], scale: float, distance: float = 6.0) -> list[list[int]]:
    """Group target indices whose paper distance (``distance`` mm) chains them together; each group becomes one stacked balloon."""
    parent = list(range(len(targets)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(targets):
        for j in range(i + 1, len(targets)):
            if math.dist(a, targets[j]) * scale <= distance:
                parent[find(j)] = find(i)
    groups: dict[int, list[int]] = {}
    for i in range(len(targets)):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: g[0])
