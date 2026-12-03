"""Sheet-metal (鈑金) feature types that need no sketch: ``sheet_metal`` and ``edge_flange``.

``sheet_metal`` (SolidWorks' 「鈑金1」 item) stores the sheet parameters once per part - thickness, inner
bend radius, K-factor and the bend relief - and resolves them to numbers; the sheet-metal features
after it (``base_flange``, ``edge_flange``, ``sketched_bend``) read them with :func:`sheet_settings`.
The flat pattern (平板型式) is computed from the finished solid by :func:`flat_pattern_for_part`.
"""

from __future__ import annotations

from dataclasses import dataclass

from shincad.core.feature_types import _build_context
from shincad.core.features import BuildContext, FeatureError, FeatureType, register_feature_type
from shincad.kernel import references as refs
from shincad.kernel import sheetmetal as sm
from shincad.kernel import sheetmetal_ext as sme
from shincad.kernel.errors import KernelError
from shincad.kernel.references import StaleReferenceError

__all__ = [
    "EDGE_FLANGE",
    "SHEET_METAL",
    "SheetMetalError",
    "SheetSettings",
    "flat_pattern_for_part",
    "part_settings",
    "register_sheetmetal_features",
    "sheet_settings",
]

SHEET_METAL = "sheet_metal"
EDGE_FLANGE = "edge_flange"

RELIEF_TYPES = ("rectangular", "obround", "tear", "none")
_NUMBER = {"type": ["number", "string"]}
_NUMBER_TEXT = "數值（mm）或引用零件參數的運算式字串"


class SheetMetalError(Exception):
    """A sheet-metal query (flat pattern ...) failed; the message is user-facing (zh-TW)."""


@dataclass(frozen=True)
class SheetSettings:
    """Sheet parameters shared by the sheet-metal features of a part."""

    thickness: float
    bend_radius: float
    k_factor: float
    relief_type: str = "rectangular"
    relief_ratio: float = 0.5

    @property
    def relief_width(self) -> float:
        """Width of the relief notch beside a flange (0 when the relief is off or a tear)."""
        return self.thickness * self.relief_ratio if self.relief_type in ("rectangular", "obround") else 0.0

    def to_dict(self) -> dict:
        return {
            "thickness": self.thickness,
            "bend_radius": self.bend_radius,
            "k_factor": self.k_factor,
            "relief_type": self.relief_type,
            "relief_ratio": self.relief_ratio,
        }


# ---------------------------------------------------------------------------
# sheet_metal
# ---------------------------------------------------------------------------

_SHEET_METAL_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "thickness": {
            **_NUMBER,
            "default": 1,
            "description": "板厚（mm），正數；" + _NUMBER_TEXT,
        },
        "bend_radius": {
            **_NUMBER,
            "default": 1,
            "description": "預設彎折內側半徑 R（mm），不小於 0；" + _NUMBER_TEXT,
        },
        "k_factor": {
            **_NUMBER,
            "default": 0.5,
            "description": (
                "K 係數（0～1，預設 0.5）：中性層位置占板厚的比例；彎折展開長度 BA = π·(R + K·T)·角度/180；"
                "數值或參數運算式"
            ),
        },
        "relief_type": {
            "type": "string",
            "enum": list(RELIEF_TYPES),
            "default": "rectangular",
            "description": (
                "彎折釋放槽（凸緣沒有佔滿整條邊時，凸緣兩端旁邊的鈑金）：rectangular＝矩形；obround＝長圓形（槽底是半圓）；"
                "tear＝撕裂（極窄的切縫）；none＝不做"
            ),
        },
        "relief_ratio": {
            **_NUMBER,
            "default": 0.5,
            "description": "釋放槽寬度對板厚的比例（預設 0.5，即寬 0.5×T）；數值或參數運算式",
        },
    },
    "additionalProperties": False,
}


def _build_sheet_metal(ctx: BuildContext) -> dict:
    ctx = _build_context(ctx, _SHEET_METAL_SCHEMA)
    name = ctx.feature.name
    thickness = ctx.positive("thickness")
    radius = ctx.num("bend_radius")
    k_factor = ctx.num("k_factor")
    ratio = ctx.num("relief_ratio")
    if radius < 0:
        raise FeatureError(f"特徵 {name!r} 的彎折半徑不可為負數，目前為 {radius!r}")
    if not 0.0 <= k_factor <= 1.0:
        raise FeatureError(f"特徵 {name!r} 的 K 係數必須介於 0 與 1，目前為 {k_factor!r}")
    if ratio < 0:
        raise FeatureError(f"特徵 {name!r} 的釋放槽比例不可為負數，目前為 {ratio!r}")
    relief_type = ctx.choice("relief_type", RELIEF_TYPES, "rectangular")
    return SheetSettings(thickness, radius, k_factor, relief_type, ratio).to_dict()


def sheet_settings(ctx: BuildContext) -> SheetSettings:
    """The parameters of the closest earlier ``sheet_metal`` feature; FeatureError when there is none."""
    found: str | None = None
    for feature_id in ctx.upstream:
        if ctx.upstream[feature_id].type == SHEET_METAL:
            found = feature_id
    if found is None:
        raise FeatureError(
            f"特徵 {ctx.feature.name!r}：找不到鈑金參數，請先在它之前建立「鈑金」特徵（設定板厚、彎折半徑、K 係數）"
        )
    return SheetSettings(**ctx.upstream_resolved(found))


# ---------------------------------------------------------------------------
# edge_flange
# ---------------------------------------------------------------------------

_EDGE_FLANGE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "edge": {
            "type": "object",
            "description": (
                "要加凸緣的鈑金邊：鈑金端面（板厚那一側的窄面）的長直線邊，邊參照 "
                "{\"kind\": \"edge\", \"selector\": <邊選取器>}（本特徵之前的實體上的邊；選取器可由 3D 點選產生）"
            ),
        },
        "angle": {
            **_NUMBER,
            "default": 90,
            "description": "凸緣角度（度，大於 0 且不超過 179；90＝垂直折起）；數值或參數運算式",
        },
        "length": {
            **_NUMBER,
            "description": "凸緣長度（mm，正數），從 length_from 指定的位置量起；" + _NUMBER_TEXT,
        },
        "length_from": {
            "type": "string",
            "enum": list(sm.LENGTH_FROM),
            "default": "outer_virtual",
            "description": (
                "長度基準：outer_virtual＝外部虛擬交點（預設，沿凸緣外側面量）；inner_virtual＝內部虛擬交點；"
                "tangent＝從彎折結束的相切處量起"
            ),
        },
        "position": {
            "type": "string",
            "enum": list(sm.FLANGE_POSITIONS),
            "default": "material_inside",
            "description": (
                "凸緣位置：material_inside＝材料在內（凸緣外側面與鈑金端面的位置齊平，鈑金端面往內縮）；"
                "material_outside＝材料在外（凸緣內側面與端面齊平）；bend_outside＝彎折在外（彎折從端面開始，鈑金不縮短）"
            ),
        },
        "flip": {
            "type": "boolean",
            "default": False,
            "description": "反向：預設往所選邊所在的那一面折起，true＝往另一面折",
        },
        "bend_radius": {
            **_NUMBER,
            "description": "選填：這個凸緣的彎折內側半徑（mm）；省略＝使用鈑金特徵的彎折半徑",
        },
        "start_offset": {
            **_NUMBER,
            "default": 0,
            "description": "部分寬度：凸緣從邊的起點內縮多少（mm，預設 0＝佔滿整條邊）；" + _NUMBER_TEXT,
        },
        "end_offset": {
            **_NUMBER,
            "default": 0,
            "description": "部分寬度：凸緣從邊的終點內縮多少（mm，預設 0）；" + _NUMBER_TEXT,
        },
        "width": {
            **_NUMBER,
            "description": "選填：凸緣寬度（mm，從 start_offset 起算）；有填時忽略 end_offset；" + _NUMBER_TEXT,
        },
        "relief_type": {
            "type": "string",
            "enum": list(RELIEF_TYPES),
            "description": "選填：這個凸緣兩端的釋放槽類型；省略＝使用鈑金特徵的設定（只有部分寬度的凸緣才看得到）",
        },
    },
    "required": ["edge", "length"],
    "additionalProperties": False,
}


def _build_edge_flange(ctx: BuildContext) -> object:
    ctx = _build_context(ctx, _EDGE_FLANGE_SCHEMA)
    name = ctx.feature.name
    shape = ctx.shape
    if shape is None or not shape.Solids():
        raise FeatureError(f"特徵 {name!r}：需要先有鈑金實體（請先建立基材凸緣）")
    settings = sheet_settings(ctx)
    ref = ctx.feature.params["edge"]
    if not isinstance(ref, dict) or ref.get("kind") != "edge":
        raise FeatureError(f"特徵 {name!r} 的參數 'edge' 必須是 edge 參照，目前為 {ref!r}")
    try:
        index = refs.resolve_edge_reference(shape, ref.get("selector"))
    except StaleReferenceError as exc:
        raise FeatureError(f"特徵 {name!r} 的邊參照失效：{exc}") from None
    radius = ctx.num("bend_radius") if "bend_radius" in ctx.feature.params else settings.bend_radius
    params = ctx.feature.params
    relief_type = ctx.choice("relief_type", RELIEF_TYPES, settings.relief_type) if "relief_type" in params else settings.relief_type
    start = ctx.num("start_offset")
    end = ctx.num("end_offset")
    try:
        if "width" in params:
            edge_len = sme.edge_length(shape, index)
            width = ctx.positive("width")
            end = edge_len - start - width
            if end < -1e-9:
                raise FeatureError(f"特徵 {name!r}：起點偏移 {start:g} 加上寬度 {width:g} 超過邊長 {edge_len:g} mm")
            end = max(end, 0.0)
        partial = start > 0 or end > 0
        common = {
            "thickness": settings.thickness,
            "bend_radius": radius,
            "angle": ctx.num("angle"),
            "length": ctx.positive("length"),
            "length_from": ctx.choice("length_from", sm.LENGTH_FROM, "outer_virtual"),
            "position": ctx.choice("position", sm.FLANGE_POSITIONS, "material_inside"),
            "flip": bool(params.get("flip", False)),
        }
        if not partial and relief_type in ("rectangular", "none"):
            return sm.edge_flange(
                shape, index, relief=settings.relief_width if relief_type == "rectangular" else 0.0, **common
            )
        width_mm = settings.thickness * settings.relief_ratio
        return sme.flange_chain(
            shape, [index], start_offset=start, end_offset=end, relief_type=relief_type,
            relief_width=width_mm, **common,
        )
    except KernelError as exc:
        raise FeatureError(f"特徵 {name!r}：{exc}") from None


# ---------------------------------------------------------------------------
# flat pattern of a part
# ---------------------------------------------------------------------------


def part_settings(part) -> SheetSettings | None:  # type: ignore[no-untyped-def]
    """Settings of the last ``sheet_metal`` feature of ``part`` that built, or None (not a sheet-metal part)."""
    found = None
    for feature in part.features:
        status = part.statuses.get(feature.id)
        if feature.type == SHEET_METAL and not feature.suppressed and status is not None and status.state == "ok":
            found = feature
    if found is None or found.id not in part.resolved:
        return None
    return SheetSettings(**part.resolved[found.id])


def flat_pattern_for_part(part):  # type: ignore[no-untyped-def]
    """The flat pattern (``kernel.sheetmetal.FlatPattern``) of the part's sheet-metal solid.

    Raises :class:`SheetMetalError` (zh-TW) when the part has no sheet-metal feature, no solid, or the
    solid cannot be unfolded.
    """
    settings = part_settings(part)
    if settings is None:
        raise SheetMetalError("這個零件沒有鈑金特徵，不能展開（請先建立基材凸緣）")
    if part.shape is None or not part.shape.Solids():
        raise SheetMetalError("零件還沒有實體，不能展開")
    # forming tools (成形工具) are not flattened: unfold the sheet without them and mark where they are
    from shincad.core import sheetmetal_forming_features as forming

    has_forming = bool(forming.forming_features(part))
    shape = forming.clean_shape(part) if has_forming else part.shape
    if shape is None or not shape.Solids():
        raise SheetMetalError("零件還沒有實體，不能展開")
    try:
        flat = sm.flat_pattern(shape, settings.thickness, settings.k_factor)
    except KernelError as exc:
        raise SheetMetalError(f"無法展開：{exc}") from None
    if has_forming:
        forming.attach_marks(flat, part, shape)
    return flat


# ---------------------------------------------------------------------------
# registration
# ---------------------------------------------------------------------------

_SHEET_METAL_TYPE = FeatureType(
    name=SHEET_METAL,
    label="鈑金",
    schema=_SHEET_METAL_SCHEMA,
    build=_build_sheet_metal,
    produces_geometry=False,
    description=(
        "鈑金參數（不產生幾何）：板厚 thickness、彎折內側半徑 bend_radius、K 係數 k_factor、釋放槽。"
        "同一零件放在基材凸緣之前一次；之後的基材凸緣、邊線凸緣、斜接凸緣、摺邊、繪製的彎折都使用這組參數。"
    ),
)
_EDGE_FLANGE_TYPE = FeatureType(
    name=EDGE_FLANGE,
    label="邊線凸緣",
    schema=_EDGE_FLANGE_SCHEMA,
    build=_build_edge_flange,
    description=(
        "邊線凸緣：在鈑金端面的長直線邊加一段折起的凸緣（含彎折），角度 angle、長度 length；"
        "position 決定材料在內／材料在外／彎折在外，length_from 決定長度從外部虛擬交點、內部虛擬交點或彎折相切處量起。"
        "板厚與彎折半徑取自鈑金特徵。部分寬度：start_offset／end_offset（從兩端內縮）或 width（從 start_offset 起算的寬度），"
        "兩端旁邊的鈑金依釋放槽類型（矩形／長圓形／撕裂）切開。"
    ),
)


def register_sheetmetal_features() -> None:
    """Register ``sheet_metal`` and ``edge_flange``; idempotent."""
    register_feature_type(_SHEET_METAL_TYPE, replace=True)
    register_feature_type(_EDGE_FLANGE_TYPE, replace=True)


register_sheetmetal_features()
