"""Dimensions, centre marks, centre lines and balloons as drawing primitives."""

from __future__ import annotations

import math
from collections.abc import Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any

from shincad.core.units import MMGS, DocUnits, format_angle, format_length
from shincad.drawing import prims as P
from shincad.drawing.prims import DimEntity, Prim, Vec2

__all__ = ["balloon_prims", "dim_base_text", "dim_entity", "dim_prims", "dim_text", "dim_text_parts", "dxf_dim_text", "mark_prims", "measure", "tolerance_of"]

TEXT_H = 3.5
ARROW = 3.0
EXT_GAP = 1.0  # between the measured point and the extension line
EXT_OVER = 2.0  # extension line past the dimension line
BALLOON_R = 5.0
DIM = "DIMENSIONS"


@dataclass(frozen=True)
class DimStyle:
    """How the dimensions of a document look (文件屬性: units, dimension standard); the default is plain ISO in millimetres."""

    units: DocUnits = field(default_factory=lambda: MMGS)
    arrow: str = "filled"
    text_height: float = TEXT_H
    #: ``auto`` shows each tolerance as it was entered; ``hidden``, ``bilateral`` and ``limit`` force one way
    tolerance: str = "auto"

    @property
    def arrow_length(self) -> float:
        return ARROW * self.text_height / TEXT_H

    @property
    def plain(self) -> bool:
        return self == DimStyle()


_STYLE: ContextVar[DimStyle] = ContextVar("shincad_dim_style", default=DimStyle())


def style_of(document: Any) -> DimStyle:
    """The dimension style stored in ``document`` (its 文件屬性); the default for anything that has none."""
    from shincad.core.doc_props import get_properties

    if document is None or isinstance(document, dict):
        return DimStyle()
    props = get_properties(document)
    return DimStyle(props.units, props.standard.arrow_style, float(props.standard.text_height), props.standard.tolerance_display)


def use_style(document: Any) -> Token:
    """Make the dimensions drawn from now on (in this context) follow ``document``'s properties; give the token to ``reset_style``."""
    return _STYLE.set(style_of(document))


def reset_style(token: Token) -> None:
    _STYLE.reset(token)


def style() -> DimStyle:
    return _STYLE.get()


def _head(tip: Vec2, direction: Vec2, owner: str, out: list[Prim], length: float | None = None) -> None:
    """Append the arrow head of the document's arrow style (實心 / 開放 / 封閉 / 斜線 / 圓點) pointing along ``direction`` to ``tip``."""
    st = style()
    size = st.arrow_length if length is None else length
    kind = st.arrow
    if kind == "filled":
        out.append(P.arrow_head(tip, direction, size, owner=owner))
        return
    n = math.hypot(*direction) or 1.0
    ux, uy = direction[0] / n, direction[1] / n
    bx, by = tip[0] - ux * size, tip[1] - uy * size
    wing = 0.2 * size
    left, right = (bx - uy * wing, by + ux * wing), (bx + uy * wing, by - ux * wing)
    if kind == "open":
        out.append(P.line(DIM, tip, left, owner=owner))
        out.append(P.line(DIM, tip, right, owner=owner))
    elif kind == "closed":
        out.append(P.poly(DIM, [tip, left, right], closed=True, owner=owner))
    elif kind == "slash":
        half = 0.5 * size * 0.7071
        c = (tip[0] - ux * half * 0.0, tip[1] - uy * half * 0.0)
        out.append(P.line(DIM, (c[0] - (ux - uy) * half, c[1] - (uy + ux) * half), (c[0] + (ux - uy) * half, c[1] + (uy + ux) * half), width=0.5, owner=owner))
    else:  # dot
        out.append(P.solid(DIM, [(tip[0] + math.cos(a) * 0.3 * size, tip[1] + math.sin(a) * 0.3 * size) for a in (i * math.pi / 6 for i in range(12))], owner=owner))


def _fmt(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _flen(value: float) -> str:
    """A length in the document's unit (millimetres with two decimals by default)."""
    st = style()
    return _fmt(value) if st.units.is_default else format_length(value, st.units)


def _fangle(value: float) -> str:
    st = style()
    return _fmt(value) if st.units.is_default else format_angle(value, st.units)


def _angle_mark() -> str:
    return "°" if style().units.angle == "deg" else "rad"


def measure(dim: dict[str, Any]) -> float:
    """The measured value in model units (mm, degrees)."""
    kind = dim["type"]
    pts = dim.get("pts", [])
    if kind == "horizontal":
        return abs(pts[1][0] - pts[0][0])
    if kind == "vertical":
        return abs(pts[1][1] - pts[0][1])
    if kind == "aligned":
        return math.dist(pts[0], pts[1])
    if kind == "diameter":
        return 2.0 * float(dim["radius"])
    if kind == "radius":
        return float(dim["radius"])
    if kind == "callout":
        return 2.0 * float(dim.get("radius") or 0.0)
    v, a, b = pts[0], pts[1], pts[2]
    a1 = math.atan2(a[1] - v[1], a[0] - v[0])
    a2 = math.atan2(b[1] - v[1], b[0] - v[0])
    diff = abs(a2 - a1) % (2 * math.pi)
    return math.degrees(min(diff, 2 * math.pi - diff))


def _base_text(dim: dict[str, Any]) -> str:
    kind = dim["type"]
    value = _fangle(measure(dim)) if kind == "angle" else _flen(measure(dim))
    shown = {"diameter": f"Ø{value}", "radius": f"R{value}", "angle": f"{value}{_angle_mark()}"}.get(kind, value)
    override = dim.get("text")
    if isinstance(override, str) and override:
        return override.replace("<DIM>", shown)
    return shown


def dim_base_text(dim: dict[str, Any]) -> str:
    """The dimension text without tolerance: the measured value (with its Ø / R / ° mark) or the override with <DIM> filled in."""
    return _base_text(dim)


def _signed(value: float) -> str:
    text = _flen(abs(value))
    return text if text == "0" else ("+" if value > 0 else "-") + text


def tolerance_of(dim: dict[str, Any]) -> dict[str, Any] | None:
    """The valid ``tol`` record of a dimension (尺寸公差), or None. Callouts carry no tolerance."""
    tol = dim.get("tol")
    if not isinstance(tol, dict) or dim.get("type") == "callout" or tol.get("kind") not in ("symmetric", "bilateral", "limit", "fit"):
        return None
    return tol


def dim_text_parts(dim: dict[str, Any]) -> tuple[str, tuple[str, str] | None, bool]:
    """``(main text, stacked (upper, lower) or None, limit)`` of a dimension.

    ``main`` is what is drawn on the dimension line (the value, ``50 ±0.1``, ``Ø20 H7/g6``); a bilateral tolerance adds
    a small stacked pair to its right; a limit dimension replaces the value by the stacked limits (``limit`` True).
    """
    base = _base_text(dim)
    tol = tolerance_of(dim)
    if tol is None:
        return base, None, False
    kind = tol["kind"]
    upper = float(tol.get("upper", 0.0) or 0.0)
    lower = float(tol.get("lower", 0.0) or 0.0)
    shown = style().tolerance
    if shown == "hidden":
        return base, None, False
    if kind == "symmetric" and shown == "limit":
        kind, upper, lower = "limit", abs(upper), -abs(upper)
    elif kind == "bilateral" and shown == "limit":
        kind = "limit"
    elif kind == "limit" and shown == "bilateral":
        kind = "bilateral"
    if kind == "symmetric":
        return f"{base} ±{_flen(abs(upper))}", None, False
    if kind == "bilateral":
        return base, (_signed(upper), _signed(lower)), False
    if kind == "fit":
        fit = str(tol.get("fit", "")).strip()
        return (f"{base} {fit}" if fit else base), None, False
    value = measure(dim)
    prefix = {"diameter": "Ø", "radius": "R"}.get(dim["type"], "")
    suffix = _angle_mark() if dim["type"] == "angle" else ""
    show = _fangle if dim["type"] == "angle" else _flen
    return "", (f"{prefix}{show(value + upper)}{suffix}", f"{prefix}{show(value + lower)}{suffix}"), True


def dim_text(dim: dict[str, Any]) -> str:
    """The text shown: the measured value with its prefix/suffix, or the user's override (``<DIM>`` = the value)."""
    kind = dim["type"]
    if kind == "callout":
        override = dim.get("text")
        lines = str(override).split(chr(10)) if isinstance(override, str) and override else dim.get("lines") or []
        return chr(10).join(lines)
    main, stack, limit = dim_text_parts(dim)
    if stack is None:
        return main
    return f"{stack[0]} / {stack[1]}" if limit else f"{main} {stack[0]}/{stack[1]}"


def dxf_dim_text(dim: dict[str, Any]) -> str:
    """The text override of the DIMENSION entity (``<>`` = the measurement; empty = just the measurement)."""
    override = dim.get("text")
    plain = override.replace("<DIM>", "<>") if isinstance(override, str) and override else ""
    tol = tolerance_of(dim)
    if tol is None:
        return plain
    base = plain or "<>"
    kind = tol["kind"]
    upper = float(tol.get("upper", 0.0) or 0.0)
    lower = float(tol.get("lower", 0.0) or 0.0)
    if kind == "symmetric":
        return f"{base} ±{_fmt(abs(upper))}"
    if kind == "bilateral":
        return base + "{\\H0.7x;\\S" + f"{_signed(upper)}^{_signed(lower)};" + "}"
    if kind == "fit":
        fit = str(tol.get("fit", "")).strip()
        return f"{base} {fit}" if fit else base
    _main, stack, _limit = dim_text_parts(dim)
    return "\\S" + f"{stack[0]}^{stack[1]};" if stack else base


def _stack_prims(out: list[Prim], stack: tuple[str, str], limit: bool, label: str, owner: str) -> list[Prim]:
    """The small stacked tolerance texts next to (bilateral) or in place of (limit) the dimension text."""
    main = next((p for p in reversed(out) if p.kind == "text"), None)
    if main is None:
        return []
    ax, ay = main.pts[0]
    rot = main.rotation
    a = math.radians(rot)
    u, n = (math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))

    def at(s: float, o: float) -> Vec2:
        return (ax + u[0] * s + n[0] * o, ay + u[1] * s + n[1] * o)

    if limit:
        return [
            P.text(DIM, at(0.0, 1.4), stack[0], height=2.2, rotation=rot, anchor="bc", owner=owner),
            P.text(DIM, at(0.0, -0.9), stack[1], height=2.2, rotation=rot, anchor="bc", owner=owner),
        ]
    start = P.text_width(label, style().text_height) / 2 + 0.8
    return [
        P.text(DIM, at(start, 1.8), stack[0], height=1.7, rotation=rot, anchor="bl", owner=owner),
        P.text(DIM, at(start, 0.0), stack[1], height=1.7, rotation=rot, anchor="bl", owner=owner),
    ]


def _sub(a: Vec2, b: Vec2) -> Vec2:
    return (a[0] - b[0], a[1] - b[1])


def _unit(v: Vec2) -> Vec2:
    n = math.hypot(*v)
    return (v[0] / n, v[1] / n) if n > 1e-12 else (1.0, 0.0)


def _upright(angle_deg: float) -> float:
    """Text angle readable from the bottom or the right of the sheet."""
    a = (angle_deg + 180.0) % 360.0 - 180.0
    if a > 90.0 + 1e-6:
        a -= 180.0
    elif a <= -90.0 + 1e-6:
        a += 180.0
    return a


def _linear(a: Vec2, b: Vec2, line_a: Vec2, line_b: Vec2, label: str, owner: str, out: list[Prim]) -> None:
    """Extension lines from a/b to the dimension line (line_a-line_b), arrows, and the text."""
    d = _sub(line_b, line_a)
    length = math.hypot(*d)
    u = _unit(d)
    n = (-u[1], u[0])
    for point, end in ((a, line_a), (b, line_b)):
        away = _sub(end, point)
        side = 1.0 if (away[0] * n[0] + away[1] * n[1]) >= 0 else -1.0
        gap_start = (point[0] + n[0] * side * EXT_GAP, point[1] + n[1] * side * EXT_GAP)
        stop = (end[0] + n[0] * side * EXT_OVER, end[1] + n[1] * side * EXT_OVER)
        if math.hypot(stop[0] - gap_start[0], stop[1] - gap_start[1]) > 0.1:
            out.append(P.line(DIM, gap_start, stop, owner=owner))
    width = P.text_width(label, style().text_height)
    angle = _upright(math.degrees(math.atan2(u[1], u[0])))
    mid = ((line_a[0] + line_b[0]) / 2, (line_a[1] + line_b[1]) / 2)
    if length >= 2 * style().arrow_length + 1.0:
        out.append(P.line(DIM, line_a, line_b, owner=owner))
        _head(line_a, (-u[0], -u[1]), owner, out)
        _head(line_b, u, owner, out)
    else:  # too short: arrows outside pointing in, with a stub of line
        out.append(P.line(DIM, (line_a[0] - u[0] * style().arrow_length, line_a[1] - u[1] * style().arrow_length), (line_b[0] + u[0] * style().arrow_length, line_b[1] + u[1] * style().arrow_length), owner=owner))
        _head(line_a, u, owner, out)
        _head(line_b, (-u[0], -u[1]), owner, out)
    lift = style().text_height * 0.35
    ang = math.radians(angle)
    up = (-math.sin(ang), math.cos(ang))
    anchor_pt = (mid[0] + up[0] * lift, mid[1] + up[1] * lift)
    if width + 2 * style().arrow_length > length and length >= 2 * style().arrow_length + 1.0:
        pass  # text wider than the line: it simply overlaps the arrows
    out.append(P.text(DIM, anchor_pt, label, height=style().text_height, rotation=angle, anchor="bc", owner=owner))


def _circular(centre: Vec2, radius: float, place: Vec2, label: str, diameter: bool, owner: str, out: list[Prim]) -> None:
    """Diameter / radius dimension: a leader to the rim and the text on a shoulder (or across a hole when placed inside)."""
    d = _sub(place, centre)
    dist = math.hypot(*d)
    u = _unit(d) if dist > 1e-9 else _unit((1.0, 1.0))
    rim = (centre[0] + u[0] * radius, centre[1] + u[1] * radius)
    if dist < radius * 0.999:
        if diameter:
            far = (centre[0] - u[0] * radius, centre[1] - u[1] * radius)
            out.append(P.line(DIM, far, rim, owner=owner))
            _head(rim, u, owner, out)
            _head(far, (-u[0], -u[1]), owner, out)
        else:
            out.append(P.line(DIM, centre, rim, owner=owner))
            _head(rim, u, owner, out)
        angle = _upright(math.degrees(math.atan2(u[1], u[0])))
        ang = math.radians(angle)
        up = (-math.sin(ang), math.cos(ang))
        mid = ((centre[0] + rim[0]) / 2, (centre[1] + rim[1]) / 2)
        out.append(P.text(DIM, (mid[0] + up[0] * style().text_height * 0.35, mid[1] + up[1] * style().text_height * 0.35), label, height=style().text_height, rotation=angle, anchor="bc", owner=owner))
        return
    out.append(P.line(DIM, rim, place, owner=owner))
    _head(rim, (-u[0], -u[1]), owner, out)
    shoulder = P.text_width(label, style().text_height) + 2.0
    sign = 1.0 if u[0] >= 0 else -1.0
    end = (place[0] + sign * shoulder, place[1])
    out.append(P.line(DIM, place, end, owner=owner))
    out.append(P.text(DIM, ((place[0] + end[0]) / 2, place[1] + style().text_height * 0.35), label, height=style().text_height, anchor="bc", owner=owner))


def _callout(tip: Vec2, place: Vec2, lines: list[str], owner: str, out: list[Prim]) -> None:
    """A leader from ``tip`` to ``place`` ending in a shoulder, with the text lines stacked above it."""
    d = _sub(place, tip)
    u = _unit(d) if math.hypot(*d) > 1e-9 else _unit((1.0, 1.0))
    out.append(P.line(DIM, tip, place, owner=owner))
    _head(tip, (-u[0], -u[1]), owner, out)
    width = max((P.text_width(line, style().text_height) for line in lines), default=0.0) + 2.0
    sign = 1.0 if u[0] >= 0 else -1.0
    end = (place[0] + sign * width, place[1])
    out.append(P.line(DIM, place, end, owner=owner))
    mid_x = (place[0] + end[0]) / 2
    for k, line in enumerate(reversed(lines)):
        out.append(P.text(DIM, (mid_x, place[1] + style().text_height * 0.35 + k * style().text_height * 1.4), line, height=style().text_height, anchor="bc", owner=owner))


def _angular(vertex: Vec2, a: Vec2, b: Vec2, place: Vec2, label: str, owner: str, out: list[Prim]) -> None:
    radius = max(math.dist(vertex, place), 1.0)
    a1 = math.atan2(a[1] - vertex[1], a[0] - vertex[0])
    a2 = math.atan2(b[1] - vertex[1], b[0] - vertex[0])
    diff = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi  # signed shortest sweep a1 -> a2
    start, end = (a1, a1 + diff) if diff >= 0 else (a2, a2 + (-diff))
    for point, ang in ((a, a1), (b, a2)):
        ux, uy = math.cos(ang), math.sin(ang)
        near = math.dist(vertex, point)
        tip = (vertex[0] + ux * radius, vertex[1] + uy * radius)
        if near + EXT_GAP < radius:
            out.append(P.line(DIM, (point[0] + ux * EXT_GAP, point[1] + uy * EXT_GAP), (tip[0] + ux * EXT_OVER, tip[1] + uy * EXT_OVER), owner=owner))
    out.append(P.arc(DIM, vertex, radius, math.degrees(start) % 360.0, math.degrees(end) % 360.0, owner=owner))
    for ang, sign in ((start, 1.0), (end, -1.0)):
        tip = (vertex[0] + radius * math.cos(ang), vertex[1] + radius * math.sin(ang))
        tangent = (-math.sin(ang) * sign, math.cos(ang) * sign)
        _head(tip, (-tangent[0], -tangent[1]), owner, out)
    mid = (start + end) / 2
    pos = (vertex[0] + (radius + style().text_height * 0.6) * math.cos(mid), vertex[1] + (radius + style().text_height * 0.6) * math.sin(mid))
    out.append(P.text(DIM, pos, label, height=style().text_height, rotation=_upright(math.degrees(mid) - 90.0), anchor="bc", owner=owner))


def dim_prims(dim: dict[str, Any], to_paper: Callable[[Vec2], Vec2], scale: float) -> list[Prim]:
    """Primitives of one dimension. ``to_paper`` maps view coordinates to the sheet; ``scale`` is the view scale."""
    owner = f"dim:{dim['id']}"
    out: list[Prim] = []
    kind = dim["type"]
    label, stack, limit = (dim_text(dim), None, False) if kind == "callout" else dim_text_parts(dim)
    place = to_paper(tuple(dim["placement"]))  # type: ignore[arg-type]
    if kind in ("horizontal", "vertical", "aligned"):
        a, b = to_paper(tuple(dim["pts"][0])), to_paper(tuple(dim["pts"][1]))  # type: ignore[arg-type]
        if kind == "horizontal":
            line_a, line_b = (a[0], place[1]), (b[0], place[1])
        elif kind == "vertical":
            line_a, line_b = (place[0], a[1]), (place[0], b[1])
        else:
            u = _unit(_sub(b, a))
            n = (-u[1], u[0])
            off = (place[0] - a[0]) * n[0] + (place[1] - a[1]) * n[1]
            line_a, line_b = (a[0] + n[0] * off, a[1] + n[1] * off), (b[0] + n[0] * off, b[1] + n[1] * off)
        if math.dist(line_a, line_b) > 1e-6:
            _linear(a, b, line_a, line_b, label, owner, out)
    elif kind == "callout":
        target = to_paper(tuple(dim["pts"][0]))  # type: ignore[arg-type]
        radius = float(dim.get("radius") or 0.0) * scale
        d = _sub(place, target)
        u = _unit(d)
        tip = (target[0] + u[0] * radius, target[1] + u[1] * radius) if radius > 0 and math.hypot(*d) > radius else target
        _callout(tip, place, label.split(chr(10)), owner, out)
    elif kind in ("diameter", "radius"):
        centre = to_paper(tuple(dim["pts"][0]))  # type: ignore[arg-type]
        _circular(centre, float(dim["radius"]) * scale, place, label, kind == "diameter", owner, out)
    else:
        v, a, b = (to_paper(tuple(p)) for p in dim["pts"][:3])  # type: ignore[arg-type]
        _angular(v, a, b, place, label, owner, out)
    if stack is not None:
        out.extend(_stack_prims(out, stack, limit, label, owner))
    return out


def dim_entity(dim: dict[str, Any], to_paper: Callable[[Vec2], Vec2], scale: float) -> DimEntity | None:
    """The definition of one dimension in paper millimetres (what a CAD tool's DIMENSION entity needs), or None."""
    owner = f"dim:{dim['id']}"
    kind = dim["type"]
    place = to_paper(tuple(dim["placement"]))  # type: ignore[arg-type]
    text = dxf_dim_text(dim)
    if kind in ("horizontal", "vertical", "aligned"):
        a, b = to_paper(tuple(dim["pts"][0])), to_paper(tuple(dim["pts"][1]))  # type: ignore[arg-type]
        if math.dist(a, b) < 1e-6:
            return None
        if kind == "aligned":
            u = _unit(_sub(b, a))
            offset = (place[0] - a[0]) * -u[1] + (place[1] - a[1]) * u[0]
            return DimEntity("aligned", owner, pts=(a, b), offset=offset, text=text, scale=scale)
        return DimEntity("linear", owner, pts=(a, b), base=place, angle=0.0 if kind == "horizontal" else 90.0, text=text, scale=scale)
    if kind in ("diameter", "radius"):
        centre = to_paper(tuple(dim["pts"][0]))  # type: ignore[arg-type]
        d = _sub(place, centre)
        angle = math.degrees(math.atan2(d[1], d[0])) if math.hypot(*d) > 1e-9 else 45.0
        return DimEntity(kind, owner, pts=(centre,), radius=float(dim["radius"]) * scale, angle=angle, text=text, scale=scale)
    if kind == "callout":
        target = to_paper(tuple(dim["pts"][0]))  # type: ignore[arg-type]
        radius = float(dim.get("radius") or 0.0) * scale
        d = _sub(place, target)
        u = _unit(d)
        tip = (target[0] + u[0] * radius, target[1] + u[1] * radius) if radius > 0 and math.hypot(*d) > radius else target
        lines = dim_text(dim).split(chr(10))
        width = max((P.text_width(line, style().text_height) for line in lines), default=0.0) + 2.0
        end = (place[0] + (1.0 if u[0] >= 0 else -1.0) * width, place[1])
        return DimEntity("callout", owner, pts=(tip, place, end), lines=tuple(lines), scale=scale)
    v, a, b = (to_paper(tuple(p)) for p in dim["pts"][:3])  # type: ignore[arg-type]
    a1 = math.atan2(a[1] - v[1], a[0] - v[0])
    a2 = math.atan2(b[1] - v[1], b[0] - v[0])
    diff = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
    first, second = (a, b) if diff >= 0 else (b, a)
    return DimEntity("angular", owner, pts=(v, first, second), base=place, text=text, scale=scale)


def mark_prims(mark: dict[str, Any], to_paper: Callable[[Vec2], Vec2], scale: float) -> list[Prim]:
    """A centre mark (cross over a circle) or a centre line."""
    owner = f"mark:{mark['id']}"
    ext = 2.0
    if mark["kind"] == "center_mark":
        c = to_paper(tuple(mark["center"]))  # type: ignore[arg-type]
        r = float(mark.get("radius", 0.0)) * scale + ext
        style = "center" if r > 4.0 else "continuous"
        return [
            P.line("CENTER", (c[0] - r, c[1]), (c[0] + r, c[1]), style=style, owner=owner),
            P.line("CENTER", (c[0], c[1] - r), (c[0], c[1] + r), style=style, owner=owner),
        ]
    a, b = to_paper(tuple(mark["p1"])), to_paper(tuple(mark["p2"]))  # type: ignore[arg-type]
    u = _unit(_sub(b, a))
    return [P.line("CENTER", (a[0] - u[0] * ext, a[1] - u[1] * ext), (b[0] + u[0] * ext, b[1] + u[1] * ext), style="center", owner=owner)]


def balloon_prims(balloon: dict[str, Any], to_paper: Callable[[Vec2], Vec2]) -> list[Prim]:
    owner = f"balloon:{balloon['id']}"
    pos = to_paper(tuple(balloon["pos"]))  # type: ignore[arg-type]
    target = to_paper(tuple(balloon["target"]))  # type: ignore[arg-type]
    d = _sub(target, pos)
    u = _unit(d)
    edge = (pos[0] + u[0] * BALLOON_R, pos[1] + u[1] * BALLOON_R)
    out = [P.circle(DIM, pos, BALLOON_R, owner=owner)]
    if math.hypot(*d) > BALLOON_R:
        out.append(P.line(DIM, edge, target, owner=owner))
        out.append(P.arrow_head(target, u, 2.2, 0.5, owner=owner))
    out.append(P.text("TEXT", pos, str(balloon.get("item", "?")), height=style().text_height, anchor="mc", owner=owner))
    away = (-u[0], -u[1]) if math.hypot(*d) > BALLOON_R else (0.0, 1.0)  # stacked balloons (堆疊): more circles beyond the first, away from the target
    for k, extra in enumerate(balloon.get("stack") or [], start=1):
        centre = (pos[0] + away[0] * 2 * BALLOON_R * k, pos[1] + away[1] * 2 * BALLOON_R * k)
        out.append(P.circle(DIM, centre, BALLOON_R, owner=owner))
        out.append(P.text("TEXT", centre, str(extra), height=style().text_height, anchor="mc", owner=owner))
    return out
