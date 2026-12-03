"""PropertyManager tables and helpers of wave AB (imported bodies, multibody features, direct face editing).

``property_panel`` merges these tables into its own at import time (``RefSpec`` is passed in because this module
must not import the panel). The helpers describe and pick body references for the selection boxes.
"""

from __future__ import annotations

from typing import Any

from shincad.gui.selection import Pick
from shincad.kernel import bodies

__all__ = [
    "AUTO_ACTIVATE",
    "CONDITIONAL_FIELDS",
    "KEY_LABELS",
    "LABEL_OVERRIDES",
    "TYPE_VALUE_LABELS",
    "body_pick_for_reference",
    "body_ref_from_face_pick",
    "describe_body",
    "imported_summary",
    "reference_fields",
]

KEY_LABELS = {
    "bodies": "本體",
    "main": "主要本體",
    "keep_tools": "保留被扣除的本體",
    "translate": "平移 dx, dy, dz (mm)",
    "copy": "複製（保留原本體）",
    "keep": "保留所選本體（刪除其他）",
    "scope": "特徵範圍",
    "scope_bodies": "所選本體",
    "data": "幾何資料",
    "source": "來源檔案",
    "format": "檔案格式",
}

LABEL_OVERRIDES = {
    ("extrude", "merge"): "合併結果",
    ("revolve", "merge"): "合併結果",
    ("imported_body", "merge"): "與既有實體合併",
    ("combine", "mode"): "組合方式",
    ("move_body", "count"): "副本數",
    ("move_body", "angle"): "旋轉角度 (°)",
    ("move_body", "axis"): "旋轉軸",
    ("move_face", "axis"): "旋轉軸",
    ("move_face", "angle"): "旋轉角度 (°)",
    ("move_face", "faces"): "要移動的面",
    ("offset_face", "faces"): "要偏移的面",
    ("offset_face", "distance"): "偏移距離 (mm)",
    ("delete_face", "faces"): "要刪除的面",
    ("split_body", "plane"): "分割平面",
    ("split_body", "sketch"): "分割草圖（封閉輪廓）",
    ("split_body", "bodies"): "要分割的本體（選填）",
}

TYPE_VALUE_LABELS = {
    ("combine", "mode"): {"add": "加入", "subtract": "切除", "common": "共同"},
    ("extrude", "scope"): {"all": "所有本體", "selected": "所選本體"},
    ("revolve", "scope"): {"all": "所有本體", "selected": "所選本體"},
    ("imported_body", "format"): {"step": "STEP", "iges": "IGES"},
}

_SCOPE_RULES = [
    ("mode", {"add": {"merge"}, "cut": {"scope", "scope_bodies"}}),
    ("scope", {"all": set(), "selected": {"scope_bodies"}}),
]
CONDITIONAL_FIELDS = {
    "combine": [("mode", {"add": set(), "common": set(), "subtract": {"main", "keep_tools"}})],
    "move_body": [("copy", {True: {"count"}, False: set()})],
    "extrude": _SCOPE_RULES,
    "revolve": _SCOPE_RULES,
}

AUTO_ACTIVATE = ("combine", "split_body", "move_body", "delete_body", "move_face", "offset_face", "delete_face")

_BODY_HINT = "在 3D 點選本體上的任一面，或在特徵樹的「實體」資料夾點選本體（可連續選取）"


def reference_fields(ref_spec, plane_kinds: tuple[str, ...]) -> dict:  # type: ignore[no-untyped-def]
    """Selection boxes of the new feature types, built with the panel's ``RefSpec``."""
    bodies_box = lambda hint=_BODY_HINT: ref_spec(("body",), multi=True, hint=hint)  # noqa: E731
    axis_box = ref_spec(("edge", "axis_feature"), hint="選填：旋轉軸（直線邊或基準軸）")
    faces = lambda hint: ref_spec(("face",), multi=True, hint=hint)  # noqa: E731
    return {
        ("combine", "bodies"): bodies_box(),
        ("combine", "main"): ref_spec(("body",), hint="主要本體（被切除的本體）"),
        ("split_body", "plane"): ref_spec(plane_kinds, hint="選取基準面或實體的平面（與下面的草圖二選一）"),
        ("split_body", "bodies"): bodies_box("選填：要分割的本體（省略＝所有被穿過的本體）"),
        ("move_body", "bodies"): bodies_box(),
        ("move_body", "axis"): axis_box,
        ("delete_body", "bodies"): bodies_box(),
        ("move_face", "faces"): faces("點選要移動的面（孔、凸台、凹槽的所有面一起選，整個特徵一起移動）"),
        ("move_face", "axis"): axis_box,
        ("offset_face", "faces"): faces("點選要偏移的面（可連續點選多個）"),
        ("delete_face", "faces"): faces("點選要刪除並修補的面（圓角面、孔壁、凸台的面…）"),
        ("extrude", "scope_bodies"): bodies_box("特徵範圍選「所選本體」時，點選要切除的本體"),
        ("revolve", "scope_bodies"): bodies_box("特徵範圍選「所選本體」時，點選要切除的本體"),
    }


# -- references of bodies in the selection boxes ------------------------------------------------------


def describe_body(ref: dict, shape) -> str:  # type: ignore[no-untyped-def]
    """``本體2（8000 mm³）`` for a body reference (the number is its place in ``shape``)."""
    try:
        volume = float(ref.get("volume", 0.0))
    except (TypeError, ValueError):
        volume = 0.0
    try:
        index = bodies.resolve_body_reference(shape, ref)
    except Exception:  # noqa: BLE001
        return f"本體（{volume:.0f} mm³）" if volume else "本體"
    return f"本體{index + 1}（{volume:.0f} mm³）"


def body_pick_for_reference(ref: dict, shape) -> Pick | None:  # type: ignore[no-untyped-def]
    """The body pick a reference resolves to now (``None`` when the part has no body)."""
    try:
        return Pick("body", bodies.resolve_body_reference(shape, ref))
    except Exception:  # noqa: BLE001
        return None


def body_ref_from_face_pick(pick: Pick, shape) -> dict | None:  # type: ignore[no-untyped-def]
    """A face picked in the 3D view stands for the body it belongs to."""
    if shape is None or pick.kind != "face":
        return None
    try:
        return bodies.body_reference(shape, bodies.body_index_of_face(shape, pick.index))
    except Exception:  # noqa: BLE001
        return None


def imported_summary(key: str, value: Any) -> str:
    """Read-only text for the fields of an ``imported_body`` form (the geometry itself is never shown)."""
    if key == "data":
        size = len(value) if isinstance(value, str) else 0
        return f"{size / 1024:.0f} KB（內嵌在專案檔中）" if size else "（沒有資料）"
    if key == "format":
        return {"step": "STEP", "iges": "IGES"}.get(value, str(value) if value else "—")
    return str(value) if value else "—"
