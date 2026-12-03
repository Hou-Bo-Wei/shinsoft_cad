"""Standard part tables (標準件庫): ISO fasteners, washers, bearings and pins, in mm.

Every part has its bearing face at ``z = 0`` (the face that sits on the part it is fastened to, normal ``-Z``) and
its axis along ``Z``; screws and pins stick out of that face towards ``-Z`` (the shank), everything else grows
towards ``+Z``. No Qt.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "STANDARDS",
    "StdPart",
    "StdSpec",
    "all_standards",
    "get_standard",
    "parse_size",
]

#: Length series (mm) the screws and pins are offered in.
_LENGTHS = (
    2, 3, 4, 5, 6, 8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 30, 32, 35, 38, 40, 45, 50, 55, 60, 65, 70, 80, 90, 100, 110, 120,
)
_THREAD_PITCH = {
    "M2": 0.4, "M2.5": 0.45, "M3": 0.5, "M4": 0.7, "M5": 0.8, "M6": 1.0, "M8": 1.25, "M10": 1.5, "M12": 1.75,
    "M14": 2.0, "M16": 2.0, "M20": 2.5,
}
_METRIC = ("M2", "M2.5", "M3", "M4", "M5", "M6", "M8", "M10", "M12", "M14", "M16", "M20")
#: Sizes of the set screw (ISO 4026 has no M14).
_SET_SIZES = tuple(size for size in _METRIC if size != "M14")


def _series(low: float, high: float) -> tuple[float, ...]:
    return tuple(float(v) for v in _LENGTHS if low <= v <= high)


@dataclass(frozen=True)
class StdSpec:
    """A resolved standard part: what to build and how to call it."""

    standard: str
    size: str
    length: float | None
    #: dimensions the generator needs (mm)
    dims: dict[str, float]

    @property
    def designation(self) -> str:
        """The BOM description, e.g. ``ISO 4762 M6x20`` or ``ISO 15 6005``."""
        if self.length is not None:
            return f"{self.standard} {self.size}x{self.length:g}"
        return f"{self.standard} {self.size}"

    @property
    def file_stem(self) -> str:
        return self.designation.replace(" ", "_")


@dataclass(frozen=True)
class StdPart:
    """A kind of standard part: its name, sizes and (for screws and pins) lengths."""

    #: "iso4762"
    key: str
    standard: str
    #: zh-TW name
    label: str
    #: zh-TW group in the library tree
    group: str
    sizes: tuple[str, ...]
    #: size -> (min, max) mm for parts that have a length; empty for nuts, washers and bearings
    length_range: dict[str, tuple[float, float]]
    #: "screw" | "nut" | "washer" | "bearing" | "pin" (what the Smart Fastener rules look at)
    role: str
    table: dict[str, dict[str, float]]

    @property
    def has_length(self) -> bool:
        return bool(self.length_range)

    def lengths(self, size: str) -> tuple[float, ...]:
        if size not in self.length_range:
            return ()
        low, high = self.length_range[size]
        return _series(low, high)

    def spec(self, size: str, length: float | None = None) -> StdSpec:
        if size not in self.table:
            raise ValueError(f"{self.standard} 沒有尺寸 {size!r}（可用：{'、'.join(self.sizes)}）")
        if self.has_length:
            if length is None:
                raise ValueError(f"{self.standard} {size} 需要指定長度（可用：{'、'.join(f'{v:g}' for v in self.lengths(size))}）")
            if float(length) not in self.lengths(size):
                options = "、".join(f"{v:g}" for v in self.lengths(size))
                raise ValueError(f"{self.standard} {size} 沒有長度 {length:g} mm（可用：{options}）")
            return StdSpec(self.standard, size, float(length), dict(self.table[size]))
        return StdSpec(self.standard, size, None, dict(self.table[size]))

    def mating_radii(self, spec: StdSpec) -> list[float]:
        """Radii of the cylindrical faces that can be made concentric with a hole or a shaft, best first."""
        d = spec.dims
        if self.role in ("screw", "pin", "nut"):
            return [d["d"] / 2.0]
        if self.role == "washer":
            return [d["d1"] / 2.0]
        return [d["D"] / 2.0, d["d"] / 2.0]  # a bearing sits in a bore (outer ring) or on a shaft (inner ring)


# -- ISO 4762 socket head cap screw: dk head diameter, k head height, s socket width across flats, t socket depth
_ISO4762 = {
    "M2": {"d": 2, "dk": 3.8, "k": 2, "s": 1.5, "t": 1.0},
    "M2.5": {"d": 2.5, "dk": 4.5, "k": 2.5, "s": 2, "t": 1.1},
    "M3": {"d": 3, "dk": 5.5, "k": 3, "s": 2.5, "t": 1.3},
    "M4": {"d": 4, "dk": 7, "k": 4, "s": 3, "t": 2},
    "M5": {"d": 5, "dk": 8.5, "k": 5, "s": 4, "t": 2.5},
    "M6": {"d": 6, "dk": 10, "k": 6, "s": 5, "t": 3},
    "M8": {"d": 8, "dk": 13, "k": 8, "s": 6, "t": 4},
    "M10": {"d": 10, "dk": 16, "k": 10, "s": 8, "t": 5},
    "M12": {"d": 12, "dk": 18, "k": 12, "s": 10, "t": 6},
    "M14": {"d": 14, "dk": 21, "k": 14, "s": 12, "t": 7},
    "M16": {"d": 16, "dk": 24, "k": 16, "s": 14, "t": 8},
    "M20": {"d": 20, "dk": 30, "k": 20, "s": 17, "t": 10},
}
# -- ISO 4017 hex head bolt: s width across flats, k head height
_ISO4017 = {
    "M2": {"d": 2, "s": 4, "k": 1.4},
    "M2.5": {"d": 2.5, "s": 5, "k": 1.7},
    "M3": {"d": 3, "s": 5.5, "k": 2},
    "M4": {"d": 4, "s": 7, "k": 2.8},
    "M5": {"d": 5, "s": 8, "k": 3.5},
    "M6": {"d": 6, "s": 10, "k": 4},
    "M8": {"d": 8, "s": 13, "k": 5.3},
    "M10": {"d": 10, "s": 16, "k": 6.4},
    "M12": {"d": 12, "s": 18, "k": 7.5},
    "M14": {"d": 14, "s": 21, "k": 8.8},
    "M16": {"d": 16, "s": 24, "k": 10},
    "M20": {"d": 20, "s": 30, "k": 12.5},
}
# -- ISO 4032 hex nut: s width across flats, m thickness
_ISO4032 = {
    "M2": {"d": 2, "s": 4, "m": 1.6},
    "M2.5": {"d": 2.5, "s": 5, "m": 2},
    "M3": {"d": 3, "s": 5.5, "m": 2.4},
    "M4": {"d": 4, "s": 7, "m": 3.2},
    "M5": {"d": 5, "s": 8, "m": 4.7},
    "M6": {"d": 6, "s": 10, "m": 5.2},
    "M8": {"d": 8, "s": 13, "m": 6.8},
    "M10": {"d": 10, "s": 16, "m": 8.4},
    "M12": {"d": 12, "s": 18, "m": 10.8},
    "M14": {"d": 14, "s": 21, "m": 12.8},
    "M16": {"d": 16, "s": 24, "m": 14.8},
    "M20": {"d": 20, "s": 30, "m": 18},
}
# -- ISO 4035 thin (chamfered) hex nut: s width across flats, m thickness
_ISO4035 = {
    "M2": {"d": 2, "s": 4, "m": 1.2},
    "M2.5": {"d": 2.5, "s": 5, "m": 1.6},
    "M3": {"d": 3, "s": 5.5, "m": 1.8},
    "M4": {"d": 4, "s": 7, "m": 2.2},
    "M5": {"d": 5, "s": 8, "m": 2.7},
    "M6": {"d": 6, "s": 10, "m": 3.2},
    "M8": {"d": 8, "s": 13, "m": 4},
    "M10": {"d": 10, "s": 16, "m": 5},
    "M12": {"d": 12, "s": 18, "m": 6},
    "M14": {"d": 14, "s": 21, "m": 7},
    "M16": {"d": 16, "s": 24, "m": 8},
    "M20": {"d": 20, "s": 30, "m": 10},
}
# -- ISO 7089 plain washer: d1 inner, d2 outer diameter, h thickness
_ISO7089 = {
    "M2": {"d": 2, "d1": 2.2, "d2": 5, "h": 0.3},
    "M2.5": {"d": 2.5, "d1": 2.7, "d2": 6, "h": 0.5},
    "M3": {"d": 3, "d1": 3.2, "d2": 7, "h": 0.5},
    "M4": {"d": 4, "d1": 4.3, "d2": 9, "h": 0.8},
    "M5": {"d": 5, "d1": 5.3, "d2": 10, "h": 1},
    "M6": {"d": 6, "d1": 6.4, "d2": 12, "h": 1.6},
    "M8": {"d": 8, "d1": 8.4, "d2": 16, "h": 1.6},
    "M10": {"d": 10, "d1": 10.5, "d2": 20, "h": 2},
    "M12": {"d": 12, "d1": 13, "d2": 24, "h": 2.5},
    "M14": {"d": 14, "d1": 15, "d2": 28, "h": 2.5},
    "M16": {"d": 16, "d1": 17, "d2": 30, "h": 3},
    "M20": {"d": 20, "d1": 21, "d2": 37, "h": 3},
}
# -- DIN 127 B spring lock washer: d1 inner, d2 outer diameter, s thickness (the free height is 2 s, with a split)
_DIN127 = {
    "M2": {"d": 2, "d1": 2.1, "d2": 4.4, "s": 0.5},
    "M2.5": {"d": 2.5, "d1": 2.6, "d2": 5.4, "s": 0.6},
    "M3": {"d": 3, "d1": 3.1, "d2": 6.2, "s": 0.8},
    "M4": {"d": 4, "d1": 4.1, "d2": 7.6, "s": 1.0},
    "M5": {"d": 5, "d1": 5.1, "d2": 9.2, "s": 1.2},
    "M6": {"d": 6, "d1": 6.1, "d2": 11.8, "s": 1.6},
    "M8": {"d": 8, "d1": 8.2, "d2": 14.8, "s": 2.0},
    "M10": {"d": 10, "d1": 10.2, "d2": 18.1, "s": 2.2},
    "M12": {"d": 12, "d1": 12.2, "d2": 21.1, "s": 2.5},
    "M14": {"d": 14, "d1": 14.2, "d2": 24.1, "s": 3.0},
    "M16": {"d": 16, "d1": 16.2, "d2": 27.4, "s": 3.5},
    "M20": {"d": 20, "d1": 20.2, "d2": 33.6, "s": 4.0},
}
# -- ISO 4026 hex socket set screw, flat point: s socket width across flats, t socket depth
_ISO4026 = {
    "M2": {"d": 2, "s": 0.9, "t": 1.0},
    "M2.5": {"d": 2.5, "s": 1.3, "t": 1.2},
    "M3": {"d": 3, "s": 1.5, "t": 1.5},
    "M4": {"d": 4, "s": 2, "t": 2},
    "M5": {"d": 5, "s": 2.5, "t": 2.5},
    "M6": {"d": 6, "s": 3, "t": 3},
    "M8": {"d": 8, "s": 4, "t": 4},
    "M10": {"d": 10, "s": 5, "t": 5},
    "M12": {"d": 12, "s": 6, "t": 6},
    "M16": {"d": 16, "s": 8, "t": 8},
    "M20": {"d": 20, "s": 10, "t": 10},
}
# -- ISO 15 deep groove ball bearing, 6000 series: d bore, D outer diameter, B width
_BEARINGS = {
    "6000": {"d": 10, "D": 26, "B": 8},
    "6001": {"d": 12, "D": 28, "B": 8},
    "6002": {"d": 15, "D": 32, "B": 9},
    "6003": {"d": 17, "D": 35, "B": 10},
    "6004": {"d": 20, "D": 42, "B": 12},
    "6005": {"d": 25, "D": 47, "B": 12},
    "6006": {"d": 30, "D": 55, "B": 13},
    "6007": {"d": 35, "D": 62, "B": 14},
    "6008": {"d": 40, "D": 68, "B": 15},
    "6009": {"d": 45, "D": 75, "B": 16},
    "6010": {"d": 50, "D": 80, "B": 16},
}
# -- ISO 2338 cylindrical (dowel) pin
_DOWELS = {f"{d}": {"d": float(d)} for d in (2, 3, 4, 5, 6, 8, 10, 12)}
_DOWEL_LENGTHS = {
    "2": (6, 16), "3": (6, 24), "4": (8, 32), "5": (10, 40), "6": (12, 50), "8": (14, 60), "10": (18, 80), "12": (22, 100),
}

STANDARDS: tuple[StdPart, ...] = (
    StdPart(
        "iso4762", "ISO 4762", "內六角圓柱頭螺釘", "螺栓與螺釘", _METRIC,
        {
            "M2": (3, 20), "M2.5": (4, 25), "M3": (5, 40), "M4": (6, 50), "M5": (8, 60), "M6": (10, 80), "M8": (12, 100),
            "M10": (16, 100), "M12": (20, 120), "M14": (25, 120), "M16": (25, 120), "M20": (30, 120),
        },
        "screw", _ISO4762,
    ),
    StdPart(
        "iso4017", "ISO 4017", "六角頭螺栓（全牙）", "螺栓與螺釘", _METRIC,
        {
            "M2": (4, 20), "M2.5": (5, 25), "M3": (6, 30), "M4": (8, 40), "M5": (10, 50), "M6": (12, 80), "M8": (16, 100),
            "M10": (20, 100), "M12": (25, 120), "M14": (30, 120), "M16": (35, 120), "M20": (40, 120),
        },
        "screw", _ISO4017,
    ),
    StdPart(
        "iso4026", "ISO 4026", "內六角止付螺絲（平端）", "螺栓與螺釘", _SET_SIZES,
        {
            "M2": (2, 10), "M2.5": (3, 12), "M3": (4, 20), "M4": (5, 25), "M5": (6, 30), "M6": (8, 50), "M8": (10, 60),
            "M10": (12, 60), "M12": (16, 60), "M16": (20, 60), "M20": (25, 60),
        },
        "pin", _ISO4026,
    ),
    StdPart("iso4032", "ISO 4032", "六角螺帽", "螺帽", _METRIC, {}, "nut", _ISO4032),
    StdPart("iso4035", "ISO 4035", "薄六角螺帽", "螺帽", _METRIC, {}, "nut", _ISO4035),
    StdPart("iso7089", "ISO 7089", "平墊圈", "墊圈", _METRIC, {}, "washer", _ISO7089),
    StdPart("din127", "DIN 127", "彈簧墊圈（B 型，有開口）", "墊圈", _METRIC, {}, "washer", _DIN127),
    StdPart("iso15", "ISO 15", "深溝球軸承（6000 系列）", "軸承", tuple(_BEARINGS), {}, "bearing", _BEARINGS),
    StdPart(
        "iso2338", "ISO 2338", "圓柱銷（定位銷）", "銷", tuple(_DOWELS),
        {size: (float(low), float(high)) for size, (low, high) in _DOWEL_LENGTHS.items()}, "pin", _DOWELS,
    ),
)

_BY_KEY = {s.key: s for s in STANDARDS}
_BY_NAME = {s.standard.replace(" ", "").lower(): s for s in STANDARDS}


def all_standards() -> tuple[StdPart, ...]:
    return STANDARDS


def get_standard(name: str) -> StdPart:
    """The standard called ``"ISO 4762"``, ``"iso4762"`` or ``"4762"`` (``ValueError`` listing the choices otherwise)."""
    text = str(name).strip().replace(" ", "").lower()
    if text in _BY_KEY:
        return _BY_KEY[text]
    if text in _BY_NAME:
        return _BY_NAME[text]
    if text.startswith("iso") is False and f"iso{text}" in _BY_KEY:
        return _BY_KEY[f"iso{text}"]
    choices = "、".join(f"{s.standard}（{s.label}）" for s in STANDARDS)
    raise ValueError(f"沒有標準件 {name!r}（可用：{choices}）")


def parse_size(text: str) -> tuple[str, float | None]:
    """``"M6x20"`` -> ``("M6", 20.0)``; ``"M6"`` -> ``("M6", None)``."""
    body = str(text).strip().replace(" ", "")
    for sep in ("x", "X", "×"):
        if sep in body:
            size, _, length = body.partition(sep)
            return size, float(length)
    return body, None
