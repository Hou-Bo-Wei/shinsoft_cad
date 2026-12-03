"""外觀 (appearance): colour and finish of a part, a body or a face, and how they resolve into a display look.

``Part.appearances`` is a list of entries ``{"scope": "part" | "body" | "face", "ref": <reference or None>,
"appearance": {...}}`` saved with the part. An appearance dict has any of ``preset`` (a key of :data:`PRESETS`),
``color`` (``#rrggbb``), ``opacity`` (0..1), ``specular`` (0..1) and ``specular_power`` (1..300); what it leaves out
is inherited: face over body over part over the material's default finish.

No Qt / VTK here: :func:`resolve_looks` turns the entries into :class:`Look` values the viewport renders.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import Any

from shincad.core.materials import Material, MaterialError, normalize_color

__all__ = [
    "Appearance",
    "AppearanceError",
    "Look",
    "LookSet",
    "PRESETS",
    "SCOPES",
    "default_preset_for_material",
    "normalize_appearance",
    "resolve_looks",
]

SCOPES = ("part", "body", "face")
DEFAULT_COLOR = (0.75, 0.80, 0.86)  # the grey-blue the viewport used before appearances
Rgb = tuple[float, float, float]


class AppearanceError(ValueError):
    """An appearance or its target is invalid; the message is user-facing (zh-TW)."""


@dataclass(frozen=True)
class Preset:
    label: str
    specular: float
    power: float
    opacity: float = 1.0
    color: Rgb | None = None  # used only when nothing else gives the part a colour
    tint: float = 0.0  # 0..1: how much of the surface colour the highlight takes (metals: coloured highlights)


#: 外觀 presets by key.
PRESETS: dict[str, Preset] = {
    "matte": Preset("啞光", 0.05, 8.0),
    "paint": Preset("烤漆", 0.60, 60.0),
    "plastic": Preset("塑膠", 0.45, 40.0),
    "rubber": Preset("橡膠", 0.04, 5.0, color=(0.13, 0.13, 0.14)),
    "metal": Preset("光澤金屬", 0.85, 90.0, color=(0.72, 0.74, 0.78), tint=0.55),
    "brushed_metal": Preset("拉絲金屬", 0.45, 22.0, color=(0.70, 0.72, 0.75), tint=0.6),
    "chrome": Preset("鍍鉻", 1.0, 160.0, color=(0.86, 0.88, 0.92), tint=0.2),
    "glass": Preset("玻璃", 1.0, 220.0, opacity=0.32, color=(0.74, 0.88, 0.95)),
}

_NUMERIC = {"opacity": (0.0, 1.0), "specular": (0.0, 1.0), "specular_power": (1.0, 300.0)}


def default_preset_for_material(material: dict[str, Any] | None) -> str | None:
    """The finish a material gets by default: metals shiny, plastics glossy, rubber dull, glass see-through."""
    if not material:
        return None
    category = str(material.get("category", ""))
    name = str(material.get("name", ""))
    if "橡膠" in name:
        return "rubber"
    if "玻璃" in name:
        return "glass"
    if "木" in name:
        return "matte"
    if category == "金屬":
        return "metal"
    if category == "塑膠":
        return "plastic"
    return None


def normalize_appearance(data: Any) -> dict[str, Any]:
    """A clean copy of an appearance dict; ``AppearanceError`` on an unknown key or a bad value."""
    if not isinstance(data, dict):
        raise AppearanceError(f"外觀必須是物件，收到：{type(data).__name__}")
    unknown = sorted(set(data) - {"preset", "color", "opacity", "specular", "specular_power"})
    if unknown:
        raise AppearanceError(f"外觀有不認得的欄位：{'、'.join(unknown)}")
    out: dict[str, Any] = {}
    if data.get("preset") not in (None, ""):
        if data["preset"] not in PRESETS:
            raise AppearanceError(f"沒有外觀預設 {data['preset']!r}；可用：{'、'.join(PRESETS)}")
        out["preset"] = data["preset"]
    if data.get("color") not in (None, ""):
        try:
            out["color"] = normalize_color(data["color"])
        except MaterialError as exc:
            raise AppearanceError(str(exc)) from None
    for key, (lo, hi) in _NUMERIC.items():
        value = data.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lo <= value <= hi:
            raise AppearanceError(f"{key} 必須是 {lo:g}～{hi:g} 之間的數值，收到：{value!r}")
        out[key] = float(value)
    return out


@dataclass(frozen=True)
class Appearance:
    """A validated appearance dict (see the module docstring)."""

    data: dict[str, Any]

    @classmethod
    def from_dict(cls, data: Any) -> "Appearance":
        return cls(normalize_appearance(data))

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self.data)


@dataclass(frozen=True)
class Look:
    """What the viewport draws a surface with. ``color`` ``None`` keeps the viewport's default colour."""

    color: Rgb | None = None
    opacity: float = 1.0
    specular: float = 0.4
    specular_power: float = 40.0
    specular_color: Rgb = (1.0, 1.0, 1.0)


@dataclass(frozen=True)
class LookSet:
    """The look of the part's surfaces: ``base`` for every face, ``faces`` (index in ``shape.Faces()``) for the others."""

    base: Look
    faces: dict[int, Look]


def _rgb(hex_color: str) -> Rgb:
    return tuple(int(hex_color[i : i + 2], 16) / 255.0 for i in (1, 3, 5))  # type: ignore[return-value]


@dataclass
class _Spec:
    """An appearance being layered: later layers override the earlier ones field by field."""

    color: Rgb | None = None
    preset: str | None = None
    opacity: float | None = None
    specular: float | None = None
    power: float | None = None
    tint: float | None = None

    def apply(self, appearance: dict[str, Any]) -> "_Spec":
        out = _Spec(self.color, self.preset, self.opacity, self.specular, self.power, self.tint)
        if "preset" in appearance:
            p = PRESETS[appearance["preset"]]
            out.preset, out.opacity, out.specular, out.power, out.tint = appearance["preset"], p.opacity, p.specular, p.power, p.tint
        if "color" in appearance:
            out.color = _rgb(appearance["color"])
        if "opacity" in appearance:
            out.opacity = appearance["opacity"]
        if "specular" in appearance:
            out.specular = appearance["specular"]
        if "specular_power" in appearance:
            out.power = appearance["specular_power"]
        return out

    def look(self) -> Look:
        preset = PRESETS.get(self.preset) if self.preset else None
        color = self.color if self.color is not None else (preset.color if preset else None)
        specular = self.specular if self.specular is not None else 0.4
        tint = self.tint or 0.0
        base = color if color is not None else DEFAULT_COLOR
        spec_color = tuple(1.0 - tint * (1.0 - c) for c in base)
        return Look(
            color,
            1.0 if self.opacity is None else self.opacity,
            specular,
            40.0 if self.power is None else self.power,
            spec_color,  # type: ignore[arg-type]
        )


def _part_layer(part) -> _Spec:  # type: ignore[no-untyped-def]
    """Material finish and colour, then the part's own colour override."""
    spec = _Spec()
    material = part.material
    if material:
        preset = default_preset_for_material(material)
        if preset:
            spec = spec.apply({"preset": preset})
        try:
            spec = spec.apply({"color": Material.from_dict(material).color})
        except MaterialError:
            pass
    if part.color_override:
        spec = spec.apply({"color": part.color_override})
    return spec


def resolve_looks(part, shape) -> LookSet:  # type: ignore[no-untyped-def]
    """Resolve ``part.appearances`` against ``shape`` (the shape on display): a base look plus per-face looks.

    A reference that no longer resolves (a face that is gone after an edit) is skipped.
    """
    from shincad.kernel import bodies as kbodies
    from shincad.kernel import references as refs

    entries = [e for e in getattr(part, "appearances", []) if isinstance(e, dict)]
    base_spec = _part_layer(part)
    for entry in entries:
        if entry.get("scope") == "part":
            base_spec = base_spec.apply(entry["appearance"])
    faces: dict[int, Look] = {}
    if shape is None or not entries:
        return LookSet(base_spec.look(), faces)
    face_count = len(shape.Faces())
    layered: dict[int, _Spec] = {}
    owners: list[int] | None = None
    for scope in ("body", "face"):
        for entry in entries:
            if entry.get("scope") != scope:
                continue
            ref = entry.get("ref")
            try:
                if scope == "face":
                    targets = [refs.resolve_face_reference(shape, ref.get("selector"))]
                else:
                    if owners is None:
                        owners = kbodies.face_body_indices(shape)
                    body = kbodies.resolve_body_reference(shape, ref)
                    targets = [i for i, owner in enumerate(owners) if owner == body]
            except Exception:  # noqa: BLE001  (a stale reference only loses its appearance)
                continue
            for index in targets:
                if 0 <= index < face_count:
                    layered[index] = layered.get(index, base_spec).apply(entry["appearance"])
    base = base_spec.look()
    for index, spec in layered.items():
        look = spec.look()
        if look != base:
            faces[index] = look
    return LookSet(base, faces)
