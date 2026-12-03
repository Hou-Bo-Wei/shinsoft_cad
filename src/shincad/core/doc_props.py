"""文件屬性: what is stored per document (units, dimension standard, grid / snap), kept in ``Document.props``.

The properties are display and input settings: they never change geometry. They are saved with the file (``props`` in the
document record) but are not part of the undo history, like the shown / hidden state.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from shincad.core.units import MMGS, DocUnits, UnitError

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = [
    "ARROW_STYLES",
    "DocumentProperties",
    "DimensionStandard",
    "GridSettings",
    "STANDARDS",
    "TOLERANCE_DISPLAYS",
    "get_properties",
    "set_properties",
    "units_of",
]

#: 箭頭樣式 (key -> label)
ARROW_STYLES = {"filled": "實心箭頭", "open": "開放箭頭", "closed": "封閉空心箭頭", "slash": "斜線", "dot": "圓點"}
#: 公差顯示 (key -> label)
TOLERANCE_DISPLAYS = {"auto": "依各尺寸設定", "hidden": "不顯示", "bilateral": "雙向", "limit": "極限"}
STANDARD_LABELS = {"ISO": "ISO", "ANSI": "ANSI", "CNS": "CNS（中華民國國家標準）"}


@dataclass(frozen=True)
class DimensionStandard:
    """尺寸標準: the look of dimensions on drawings and in the 3D view."""

    name: str = "ISO"
    arrow_style: str = "filled"
    #: dimension text height in mm
    text_height: float = 3.5
    tolerance_display: str = "auto"

    def __post_init__(self) -> None:
        if self.name not in STANDARD_LABELS:
            raise ValueError(f"不支援的尺寸標準 {self.name!r}（可用：{'、'.join(STANDARD_LABELS)}）")
        if self.arrow_style not in ARROW_STYLES:
            raise ValueError(f"不支援的箭頭樣式 {self.arrow_style!r}（可用：{'、'.join(ARROW_STYLES)}）")
        if self.tolerance_display not in TOLERANCE_DISPLAYS:
            raise ValueError(f"不支援的公差顯示 {self.tolerance_display!r}（可用：{'、'.join(TOLERANCE_DISPLAYS)}）")
        height = self.text_height
        if isinstance(height, bool) or not isinstance(height, (int, float)) or not 0.5 <= float(height) <= 50.0:
            raise ValueError(f"文字高度必須在 0.5～50 mm 之間，收到 {height!r}")

    @classmethod
    def preset(cls, name: str) -> "DimensionStandard":
        presets = {
            "ISO": cls("ISO", "filled", 3.5),
            "ANSI": cls("ANSI", "filled", 3.18),
            "CNS": cls("CNS", "closed", 3.5),
        }
        if name not in presets:
            raise ValueError(f"不支援的尺寸標準 {name!r}（可用：{'、'.join(presets)}）")
        return presets[name]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "arrow_style": self.arrow_style, "text_height": float(self.text_height),
            "tolerance_display": self.tolerance_display,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "DimensionStandard":
        if not isinstance(data, dict):
            return cls()
        try:
            return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        except (ValueError, TypeError):
            return cls()


@dataclass(frozen=True)
class GridSettings:
    """網格／鎖點 defaults of the sketches of this document (mm)."""

    visible: bool = False
    snap: bool = False
    spacing: float = 10.0

    def __post_init__(self) -> None:
        if isinstance(self.spacing, bool) or not isinstance(self.spacing, (int, float)) or not 0.001 <= float(self.spacing) <= 100000:
            raise ValueError(f"網格間距必須在 0.001～100000 mm 之間，收到 {self.spacing!r}")

    def to_dict(self) -> dict[str, Any]:
        return {"visible": bool(self.visible), "snap": bool(self.snap), "spacing": float(self.spacing)}

    @classmethod
    def from_dict(cls, data: Any) -> "GridSettings":
        if not isinstance(data, dict):
            return cls()
        try:
            return cls(
                visible=bool(data.get("visible", False)), snap=bool(data.get("snap", False)),
                spacing=float(data.get("spacing", 10.0)),
            )
        except (ValueError, TypeError):
            return cls()


@dataclass(frozen=True)
class DocumentProperties:
    units: DocUnits = MMGS
    standard: DimensionStandard = field(default_factory=DimensionStandard)
    grid: GridSettings = field(default_factory=GridSettings)

    @property
    def is_default(self) -> bool:
        return self == DocumentProperties()

    def to_dict(self) -> dict[str, Any]:
        return {"units": self.units.to_dict(), "standard": self.standard.to_dict(), "grid": self.grid.to_dict()}

    @classmethod
    def from_dict(cls, data: Any) -> "DocumentProperties":
        if not isinstance(data, dict):
            return cls()
        return cls(DocUnits.from_dict(data.get("units")), DimensionStandard.from_dict(data.get("standard")), GridSettings.from_dict(data.get("grid")))


def get_properties(document: "Document") -> DocumentProperties:
    """The document's properties (defaults for a document that never set any)."""
    return DocumentProperties.from_dict(getattr(document, "props", None))


def units_of(document: "Document | None") -> DocUnits:
    return MMGS if document is None else get_properties(document).units


def apply_changes(current: DocumentProperties, changes: dict[str, Any]) -> DocumentProperties:
    """``current`` with the given partial ``units`` / ``standard`` / ``grid`` entries; ``ValueError`` (zh-TW) when invalid."""
    units, standard, grid = current.units, current.standard, current.grid
    unit_changes = changes.get("units")
    if isinstance(unit_changes, dict):
        known = {"system", "length", "angle", "mass", "length_decimals", "angle_decimals", "mass_decimals"}
        extra = set(unit_changes) - known
        if extra:
            raise ValueError(f"units 沒有欄位 {sorted(extra)}（可用：{sorted(known)}）")
        if unit_changes.get("system") == "自訂" and not any(k in unit_changes for k in ("length", "angle", "mass")):
            unit_changes = {**unit_changes}  # 自訂 without units keeps the present ones
        try:
            units = units.with_changes(**unit_changes)
        except UnitError as exc:
            raise ValueError(str(exc)) from None
    standard_changes = changes.get("standard")
    if isinstance(standard_changes, dict):
        extra = set(standard_changes) - set(DimensionStandard.__dataclass_fields__)
        if extra:
            raise ValueError(f"standard 沒有欄位 {sorted(extra)}")
        if "name" in standard_changes and standard_changes["name"] != standard.name:
            standard = DimensionStandard.preset(standard_changes["name"])
        standard = replace(standard, **{k: v for k, v in standard_changes.items() if k != "name"})
    grid_changes = changes.get("grid")
    if isinstance(grid_changes, dict):
        extra = set(grid_changes) - set(GridSettings.__dataclass_fields__)
        if extra:
            raise ValueError(f"grid 沒有欄位 {sorted(extra)}")
        grid = replace(grid, **grid_changes)
    return DocumentProperties(units, standard, grid)


def set_properties(document: "Document", properties: DocumentProperties) -> None:
    """Store ``properties`` on the document (an all-default set stores nothing, so old files stay byte-identical)."""
    extras = {k: v for k, v in document.props.items() if k not in ("units", "standard", "grid")}  # e.g. the stress studies
    document.props = {**({} if properties.is_default else copy.deepcopy(properties.to_dict())), **extras}


STANDARDS = tuple(STANDARD_LABELS)
