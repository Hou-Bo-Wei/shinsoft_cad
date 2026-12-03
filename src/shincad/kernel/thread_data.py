"""Thread standards: ISO 261 metric coarse / fine series and ISO 7 (Rc) taper pipe threads.

Pure data and arithmetic (no geometry); shared by the hole wizard, the cosmetic thread, the modeled thread and the
drawing callouts. Values are the nominal ones of the standards; look the real standard up for production drawings.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

__all__ = [
    "METRIC_SIZES",
    "PIPE_SIZES",
    "ThreadSpec",
    "ThreadError",
    "external_depth",
    "internal_depth",
    "metric_spec",
    "parse_size",
    "pipe_spec",
]


class ThreadError(ValueError):
    """Unknown size / series; the message is user-facing (zh-TW)."""


#: nominal diameter -> (coarse pitch, fine pitch or None, tap drill of the coarse thread)
_METRIC: dict[str, tuple[float, float | None, float]] = {
    "M2": (0.4, 0.25, 1.6),
    "M2.5": (0.45, 0.35, 2.05),
    "M3": (0.5, 0.35, 2.5),
    "M3.5": (0.6, 0.35, 2.9),
    "M4": (0.7, 0.5, 3.3),
    "M5": (0.8, 0.5, 4.2),
    "M6": (1.0, 0.75, 5.0),
    "M8": (1.25, 1.0, 6.8),
    "M10": (1.5, 1.25, 8.5),
    "M12": (1.75, 1.25, 10.2),
    "M14": (2.0, 1.5, 12.0),
    "M16": (2.0, 1.5, 14.0),
    "M18": (2.5, 1.5, 15.5),
    "M20": (2.5, 1.5, 17.5),
    "M22": (2.5, 1.5, 19.5),
    "M24": (3.0, 2.0, 21.0),
}
METRIC_SIZES = tuple(_METRIC)

#: designation -> (major diameter, pitch, tap drill diameter at the large end), ISO 7 / EN 10226 (Rc / R)
_PIPE: dict[str, tuple[float, float, float]] = {
    "Rc1/8": (9.728, 0.907, 8.4),
    "Rc1/4": (13.157, 1.337, 11.2),
    "Rc3/8": (16.662, 1.337, 14.75),
    "Rc1/2": (20.955, 1.814, 18.25),
    "Rc3/4": (26.441, 1.814, 23.75),
    "Rc1": (33.249, 2.309, 30.0),
    "Rc1-1/4": (41.910, 2.309, 38.5),
    "Rc1-1/2": (47.803, 2.309, 44.5),
    "Rc2": (59.614, 2.309, 56.0),
}
PIPE_SIZES = tuple(_PIPE)
#: Taper of ISO 7 pipe threads on the diameter (1:16).
PIPE_TAPER = 1.0 / 16.0


@dataclass(frozen=True)
class ThreadSpec:
    """One thread: nominal ``major`` diameter, ``pitch``, the ``tap_drill`` of the internal thread."""

    size: str  # "M6" / "Rc1/4"
    major: float
    pitch: float
    tap_drill: float
    series: str  # coarse | fine | pipe
    tapered: bool = False

    @property
    def designation(self) -> str:
        """``M6x1.0`` for metric threads (always with the pitch), ``Rc 1/4`` for pipe threads."""
        if self.tapered:
            return "Rc " + self.size[2:].replace("-", " ")
        return f"{self.size}x{_pitch_text(self.pitch)}"

    @property
    def minor_external(self) -> float:
        """Minor diameter of the external thread (ISO 68-1 basic profile, d3 ≈ d - 1.2269 P)."""
        return self.major - 2.0 * external_depth(self.pitch)

    @property
    def minor_internal(self) -> float:
        """Minor diameter of the internal thread (D1 = D - 1.0825 P)."""
        return self.major - 2.0 * internal_depth(self.pitch)


def _pitch_text(pitch: float) -> str:
    text = f"{pitch:.3f}".rstrip("0")
    return text + "0" if text.endswith(".") else text


def external_depth(pitch: float) -> float:
    """Thread depth of an external thread (h3 = 0.6134 P)."""
    return 0.6134 * pitch


def internal_depth(pitch: float) -> float:
    """Thread depth of an internal thread (H1 = 0.5413 P)."""
    return 0.5413 * pitch


def metric_spec(size: str, series: str = "coarse", pitch: float | None = None) -> ThreadSpec:
    """ISO metric thread ``size`` ("M6") in the ``coarse`` or ``fine`` series, or with an explicit ``pitch``."""
    key = size.strip().upper().replace(" ", "")
    if key not in _METRIC:
        raise ThreadError(f"沒有螺紋規格 {size!r}；可用：{'、'.join(METRIC_SIZES)}")
    coarse, fine, drill = _METRIC[key]
    major = float(key[1:])
    if pitch is not None:
        if not (math.isfinite(pitch) and 0.05 <= pitch <= major):
            raise ThreadError(f"螺距 {pitch:g} 不合理（需介於 0.05 與 {major:g} mm）")
        return ThreadSpec(key, major, float(pitch), round(max(major - 1.0825 * pitch, 0.1), 2), "custom")
    if series == "coarse":
        return ThreadSpec(key, major, coarse, drill, "coarse")
    if series == "fine":
        if fine is None:  # pragma: no cover  (every listed size has a fine pitch)
            raise ThreadError(f"{key} 沒有細牙規格")
        return ThreadSpec(key, major, fine, round(major - fine, 2), "fine")
    raise ThreadError(f"螺紋系列必須是 coarse（粗牙）或 fine（細牙），收到 {series!r}")


def pipe_spec(size: str) -> ThreadSpec:
    """ISO 7 taper pipe thread (``Rc1/4``); ``major`` is the gauge diameter at the large end."""
    key = size.strip().replace(" ", "")
    if not key.startswith("Rc"):
        key = "Rc" + key
    if key not in _PIPE:
        raise ThreadError(f"沒有錐管螺紋規格 {size!r}；可用：{'、'.join(PIPE_SIZES)}")
    major, pitch, drill = _PIPE[key]
    return ThreadSpec(key, major, pitch, drill, "pipe", tapered=True)


_SIZE_RE = re.compile(r"^\s*M\s*(\d+(?:\.\d+)?)\s*(?:[x×]\s*(\d+(?:\.\d+)?))?\s*$", re.IGNORECASE)


def parse_size(text: str, series: str = "coarse") -> ThreadSpec:
    """``"M6"``, ``"M8x1"`` or ``"Rc1/4"`` -> :class:`ThreadSpec` (an explicit pitch overrides ``series``)."""
    if text.strip().lower().startswith("rc"):
        return pipe_spec(text)
    match = _SIZE_RE.match(text)
    if match is None:
        raise ThreadError(f"無法解析螺紋規格 {text!r}（例：M6、M8x1、Rc1/4）")
    size = "M" + match.group(1).rstrip("0").rstrip(".") if "." in match.group(1) else "M" + match.group(1)
    pitch = float(match.group(2)) if match.group(2) else None
    return metric_spec(size, series, pitch)
