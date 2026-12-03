"""PropertyManager tables and helpers of wave AD (surfaces, 曲面).

``property_panel`` merges these tables into its own at import time (``RefSpec`` is passed in because this module
must not import the panel). The helpers describe and pick surface-body references for the selection boxes.
"""

from __future__ import annotations

from shincad.gui.selection import Pick
from shincad.kernel import surfaces

__all__ = [
    "AUTO_ACTIVATE",
    "CONDITIONAL_FIELDS",
    "FIRST_ONLY",
    "KEY_LABELS",
    "LABEL_OVERRIDES",
    "SURFACE_FEATURE_ICONS",
    "TYPE_VALUE_LABELS",
    "describe_surface",
    "reference_fields",
    "surface_pick_for_reference",
    "surface_ref_from_face_pick",
]

#: Tree icons of the surface feature types.
SURFACE_FEATURE_ICONS = {
    "extruded_surface": "surface_extrude",
    "revolved_surface": "surface_revolve",
    "swept_surface": "surface_sweep",
    "lofted_surface": "surface_loft",
    "planar_surface": "surface_planar",
    "offset_surface": "surface_offset",
    "fill_surface": "surface_fill",
    "extend_surface": "surface_extend",
    "trim_surface": "surface_trim",
    "knit_surface": "surface_knit",
    "thicken": "surface_thicken",
    "surface_cut": "surface_cut",
    "delete_surface_faces": "face_delete",
    "delete_surface": "surface_delete",
}

KEY_LABELS = {
    "surfaces": "曲面實體",
    "tangent": "與相鄰面相切",
    "try_solid": "嘗試形成實體",
    "tolerance": "縫織公差 (mm)",
    "keep": "保留側",
    "tool": "修剪工具",
    "pieces": "指定區塊的點 (x, y, z; …)",
    "pieces_mode": "指定的區塊",
    "ruled": "直紋",
}

LABEL_OVERRIDES = {
    ("extruded_surface", "sketch"): "輪廓草圖",
    ("extruded_surface", "depth"): "深度 (mm)",
    ("extruded_surface", "direction_ref"): "方向參照",
    ("revolved_surface", "sketch"): "輪廓草圖",
    ("revolved_surface", "axis"): "旋轉軸",
    ("revolved_surface", "angle"): "旋轉角度 (°)",
    ("swept_surface", "profile"): "輪廓草圖",
    ("swept_surface", "path"): "路徑草圖",
    ("lofted_surface", "profiles"): "輪廓草圖（依序）",
    ("planar_surface", "sketch"): "封閉輪廓草圖",
    ("planar_surface", "edges"): "或封閉的邊",
    ("offset_surface", "faces"): "要偏移的面",
    ("offset_surface", "surfaces"): "要偏移的曲面實體",
    ("offset_surface", "distance"): "偏移距離 (mm)",
    ("offset_surface", "reverse"): "反向",
    ("fill_surface", "edges"): "邊界的邊",
    ("extend_surface", "edges"): "要延伸的邊",
    ("extend_surface", "distance"): "延伸距離 (mm)",
    ("extend_surface", "mode"): "延伸方式",
    ("knit_surface", "surfaces"): "要縫織的曲面（省略＝全部）",
    ("thicken", "surfaces"): "要加厚的曲面（省略＝全部）",
    ("thicken", "thickness"): "厚度 (mm)",
    ("thicken", "side"): "加厚方向",
    ("thicken", "merge"): "合併結果",
    ("surface_cut", "surface"): "切除用的曲面",
    ("surface_cut", "bodies"): "要切的實體（省略＝全部）",
    ("surface_cut", "reverse"): "移除另一側",
    ("trim_surface", "mode"): "修剪類型",
    ("trim_surface", "surfaces"): "要修剪的曲面（相互修剪至少兩個）",
    ("delete_surface_faces", "faces"): "要刪除的面",
    ("delete_surface", "surfaces"): "要刪除的曲面實體",
    ("delete_surface", "keep"): "保留所選（刪除其他）",
}

TYPE_VALUE_LABELS = {
    ("thicken", "side"): {"side1": "往法向那一側", "side2": "往反方向", "both": "兩側各一半"},
    ("trim_surface", "mode"): {"standard": "標準修剪", "mutual": "相互修剪"},
    ("trim_surface", "keep"): {"positive": "工具法向那一側", "negative": "工具的另一側"},
    ("trim_surface", "pieces_mode"): {"keep": "保留這些區塊", "remove": "移除這些區塊"},
    ("extend_surface", "mode"): {"linear": "沿切線直線延伸", "same_surface": "沿原曲面延伸"},
}

CONDITIONAL_FIELDS = {
    "extruded_surface": [("end", {"blind": {"depth"}, "symmetric": {"depth"}, "two_sided": {"depth", "depth2"}})],
    "revolved_surface": [("direction", {"one_way": set(), "mid_plane": set(), "two_way": {"angle2"}})],
    "trim_surface": [("mode", {"standard": {"tool"}, "mutual": set()})],
}

#: Types whose form opens with the first selection box ready for picks.
AUTO_ACTIVATE = (
    "swept_surface", "lofted_surface", "planar_surface", "offset_surface", "fill_surface", "extend_surface",
    "knit_surface", "thicken", "surface_cut", "delete_surface_faces", "delete_surface", "trim_surface",
)
#: Types that fill only their first box from the selection that exists when the form opens (profile first).
FIRST_ONLY = ("swept_surface", "lofted_surface")

_SURFACE_HINT = "在 3D 點選曲面（任一面），或在特徵樹的「曲面實體」資料夾點選（可連續選取）"


def reference_fields(ref_spec, plane_kinds: tuple[str, ...]) -> dict:  # type: ignore[no-untyped-def]
    """Selection boxes of the surface feature types, built with the panel's ``RefSpec``."""
    surface_box = lambda hint=_SURFACE_HINT: ref_spec(("surface",), multi=True, hint=hint)  # noqa: E731
    edges = lambda hint: ref_spec(("edge",), multi=True, hint=hint)  # noqa: E731
    faces = lambda hint: ref_spec(("face",), multi=True, hint=hint)  # noqa: E731
    sketch_box = lambda hint: ref_spec(("sketch",), id_kind="sketch", hint=hint)  # noqa: E731
    return {
        ("extruded_surface", "direction_ref"): ref_spec(
            ("edge", "axis_feature", *plane_kinds), hint="選填：直線邊、基準軸或平面（沿其法向）"
        ),
        ("revolved_surface", "axis"): ref_spec(
            ("edge", "axis_feature", "sketch_line"), hint="選填：直線邊、基準軸或下方選草圖中的線（省略＝草圖中唯一的建構線）"
        ),
        ("swept_surface", "profile"): sketch_box("選取輪廓草圖（開放或封閉的曲線）"),
        ("swept_surface", "path"): sketch_box("選取路徑草圖（一條連續曲線）"),
        ("lofted_surface", "profiles"): ref_spec(
            ("sketch",), multi=True, id_kind="sketch", hint="依序選取兩個以上的輪廓草圖（先選的在前）"
        ),
        ("planar_surface", "edges"): edges("或點選一圈封閉且共平面的邊（與草圖二選一）"),
        ("offset_surface", "faces"): faces("點選要偏移的面（實體或曲面的面，可連續點選）"),
        ("offset_surface", "surfaces"): surface_box(),
        ("fill_surface", "edges"): edges("依序點選圍成封閉迴圈的邊（曲面的自由邊或實體的邊）"),
        ("extend_surface", "edges"): edges("點選要延伸的曲面自由邊（可連續點選）"),
        ("knit_surface", "surfaces"): surface_box(),
        ("thicken", "surfaces"): surface_box(),
        ("surface_cut", "surface"): ref_spec(("surface",), hint=_SURFACE_HINT),
        ("surface_cut", "bodies"): ref_spec(
            ("body",), multi=True, hint="選填：要切的本體（省略＝所有實體）；在 3D 點選本體上的任一面"
        ),
        ("trim_surface", "tool"): ref_spec(
            ("datum", "face", "plane_feature", "surface", "sketch"),
            hint="選取修剪工具：基準面、實體平面、曲面，或草圖",
        ),
        ("trim_surface", "surfaces"): surface_box(),
        ("delete_surface_faces", "faces"): faces("點選要刪除（不修補）的面"),
        ("delete_surface", "surfaces"): surface_box(),
    }


# -- references of surface bodies in the selection boxes ------------------------------------------


def describe_surface(ref: dict, shape) -> str:  # type: ignore[no-untyped-def]
    """``曲面實體2（100 mm²）`` for a surface reference (the number is its place among the surface bodies)."""
    try:
        area = float(ref.get("area", 0.0))
    except (TypeError, ValueError):
        area = 0.0
    try:
        index = surfaces.resolve_surface_reference(shape, ref)
    except Exception:  # noqa: BLE001
        return f"曲面實體（{area:.0f} mm²）" if area else "曲面實體"
    return f"曲面實體{index + 1}（{area:.0f} mm²）"


def surface_pick_for_reference(ref: dict, shape) -> Pick | None:  # type: ignore[no-untyped-def]
    """The surface pick a reference resolves to now (``None`` when the part has no surface body)."""
    try:
        return Pick("surface", surfaces.resolve_surface_reference(shape, ref))
    except Exception:  # noqa: BLE001
        return None


def surface_ref_from_face_pick(pick: Pick, shape, face_ref: dict | None, accepts_face: bool) -> dict | None:  # type: ignore[no-untyped-def]
    """A face picked on a surface body stands for the body.

    A face of a solid keeps its ordinary face reference when the box takes faces, otherwise it is not accepted.
    """
    if shape is None or pick.kind != "face":
        return face_ref if accepts_face else None
    try:
        owner = surfaces.surface_face_owners(shape)[pick.index]
        if owner >= 0:
            return surfaces.surface_reference(shape, owner)
    except Exception:  # noqa: BLE001
        return face_ref if accepts_face else None
    return face_ref if accepts_face else None
