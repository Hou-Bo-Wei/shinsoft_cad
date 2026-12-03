"""Property panel: a form generated from a feature type's JSON parameter schema."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QObject, QSize, QTimer, Signal
from PySide6.QtWidgets import (
    QPlainTextEdit,
    QSizePolicy,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shincad.core.features import get_feature_type
from shincad.core.pattern_features import feature_for_face
from shincad.core.reference_features import describe_reference
from shincad.core.solid_features import HOLE_SIZES
from shincad.kernel import references as kernel_refs
from shincad.gui.document_controller import DocumentController
from shincad.gui.feature_tree import feature_icon_name, type_label
from shincad.gui.icons import icon
from shincad.gui import body_ui, mold_ui, sheetmetal_ui, shape_ui, surface_ui, thread_ui, units_ui, weldment_ui
from shincad.gui.kind_switch import KIND_SWITCH_TYPES, KindSwitchMixin
from shincad.gui.selection import Pick, SelectionModel, reference_from_pick
from shincad.sketch.features import effective_sketch_data
from shincad.sketch.model import Sketch

_UNSET = object()

IDLE_HINT = "在特徵樹連按兩下特徵即可編輯；或選取草圖後使用「插入」選單。"

KEY_LABELS = {
    "sketch": "草圖",
    "mode": "模式",
    "end": "終止條件",
    "depth": "深度 (mm)",
    "depth2": "反向深度 (mm)",
    "reverse": "反向",
    "dx": "長度 X (mm)",
    "dy": "長度 Y (mm)",
    "dz": "長度 Z (mm)",
    "x": "X (mm)",
    "y": "Y (mm)",
    "z": "Z (mm)",
    "radius": "半徑 (mm)",
    "height": "高度 (mm)",
    "axis": "軸向",
    "base": "基準",
    "offset": "偏移距離 (mm)",
    "flip": "反向",
    "edge": "邊",
    "points": "點（兩個）",
    "face": "圓柱／圓錐面",
    "planes": "平面（兩個）",
    "axis": "旋轉軸",
    "angle": "角度 (°)",
    "edges": "邊",
    "faces": "面",
    "tangent_propagation": "沿相切邊延伸",
    "distance": "距離 (mm)",
    "distance2": "距離 2 (mm)",
    "hole_type": "孔類型",
    "size": "規格",
    "diameter": "孔徑 (mm)",
    "cbore_diameter": "柱孔直徑 (mm)",
    "cbore_depth": "柱孔深度 (mm)",
    "csk_diameter": "錐孔直徑 (mm)",
    "csk_angle": "錐孔夾角 (°)",
    "thickness": "厚度 (mm)",
    "outward": "向外加厚",
    "neutral": "中立面",
    "direction": "旋轉方向",
    "angle2": "反向角度 (°)",
    "up_to": "終止面",
    "direction_ref": "方向參照",
    "thin": "薄件特徵",
    "thin_thickness": "壁厚 (mm)",
    "thin_side": "壁的位置",
    "target": "複製排列對象",
    "features": "要複製排列的特徵",
    "spacing": "間距 (mm)",
    "count": "實例數（含原件）",
    "reverse2": "反轉方向 2",
    "direction2": "方向 2",
    "spacing2": "間距 2 (mm)",
    "count2": "實例數 2",
    "skip": "跳過的副本",
    "merge": "合併實體",
    "plane": "鏡射面",
    "equal_spacing": "等距",
    "profile": "輪廓草圖",
    "path": "路徑草圖",
    "profiles": "輪廓草圖（依序）",
    "orientation": "輪廓方向",
    "transition": "轉角",
    "ruled": "直紋",
    "start_tangency": "起始相切",
    "end_tangency": "結束相切",
    "pins": "腳位（逗號分隔）",
    "stub": "出線直行長度 (mm)",
    "inner_diameter": "線夾內徑 (mm)",
    "fillet_type": "圓角種類",
    "radii": "各頂點半徑 (mm，逗號分隔)",
    "faces2": "第二組面",
    "center_face": "中間面",
    "twist_angle": "扭轉角度 (°)",
    "guides": "引導曲線",
    "start_direction": "起始方向向量 (x, y, z)",
    "end_direction": "結束方向向量 (x, y, z)",
    "start_faces": "起始相切的面",
    "end_faces": "結束相切的面",
    "start_length": "起始相切長度",
    "end_length": "結束相切長度",
    "reference": "參考點",
    "reference_point": "參考點座標 (x, y, z)",
    "bend_radius": "彎折半徑 (mm)",
    "k_factor": "K 係數",
    "relief_type": "釋放槽",
    "relief_ratio": "釋放槽比例（對板厚）",
    "length": "凸緣長度 (mm)",
    "length_from": "長度基準",
    "position": "凸緣位置",
    "mid_plane": "中間平面（對稱）",
    "fixed_side": "固定側",
}
#: Labels that differ from ``KEY_LABELS`` for one feature type.
LABEL_OVERRIDES = {
    ("cylinder", "axis"): "軸向",
    ("revolve", "axis"): "旋轉軸",
    ("revolve", "angle"): "旋轉角度 (°)",
    ("fillet", "radius"): "圓角半徑 (mm)",
    ("hole", "face"): "孔所在的面",
    ("hole", "points"): "孔位置（平面 u, v；曲面 x, y, z）",
    ("hole", "depth"): "孔深 (mm)",
    ("chamfer", "angle"): "角度 (°)",
    ("chamfer", "flip"): "改量另一面",
    ("draft", "angle"): "拔模角度 (°)",
    ("linear_pattern", "direction"): "方向 1",
    ("linear_pattern", "reverse"): "反轉方向 1",
    ("circular_pattern", "axis"): "旋轉軸",
    ("circular_pattern", "angle"): "角度 (°)",
    ("circular_pattern", "reverse"): "反轉方向",
    ("curve_pattern", "sketch"): "曲線草圖",
    ("curve_pattern", "edges"): "曲線（模型的邊）",
    ("curve_pattern", "orientation"): "實例方向",
    ("curve_pattern", "reverse"): "從另一端開始",
    ("curve_pattern", "equal_spacing"): "等距（平均分佈）",
    ("sketch_pattern", "sketch"): "含點的草圖",
    ("fillet", "reverse"): "反轉頂點順序",
    ("rib", "sketch"): "肋的草圖",
    ("rib", "side"): "厚度側",
    ("rib", "direction"): "拉伸方向",
    ("rib", "flip"): "反向",
    ("rib", "draft_angle"): "拔模角度 (°)",
    ("dome", "face"): "圓頂所在的面",
    ("dome", "height"): "圓頂高度 (mm)",
    ("dome", "elliptical"): "橢圓圓頂",
    ("dome", "reverse"): "凹陷（往內）",
    ("fillet", "faces"): "面（依種類）",
    ("sheet_metal", "thickness"): "板厚 (mm)",
    ("base_flange", "sketch"): "輪廓草圖",
    ("base_flange", "depth"): "寬度 (mm，開放輪廓)",
    ("base_flange", "reverse"): "寬度往反方向",
    ("base_flange", "flip"): "反轉板厚方向",
    ("edge_flange", "edge"): "鈑金邊線",
    ("edge_flange", "angle"): "凸緣角度 (°)",
    ("edge_flange", "flip"): "反向",
    ("edge_flange", "bend_radius"): "彎折半徑 (mm，選填)",
    ("sketched_bend", "sketch"): "折彎線草圖",
    ("sketched_bend", "angle"): "折彎角度 (°)",
    ("sketched_bend", "position"): "折彎位置",
    ("sketched_bend", "flip"): "反向",
    ("sketched_bend", "bend_radius"): "彎折半徑 (mm，選填)",
    ("edge_flange", "start_offset"): "起點偏移 (mm)",
    ("edge_flange", "end_offset"): "終點偏移 (mm)",
    ("edge_flange", "width"): "凸緣寬度 (mm，選填)",
    ("edge_flange", "relief_type"): "釋放槽類型 (選填)",
    ("miter_flange", "edges"): "鈑金邊線（連續的鏈）",
    ("miter_flange", "sketch"): "凸緣輪廓草圖 (選填)",
    ("miter_flange", "angle"): "凸緣角度 (°)",
    ("miter_flange", "length"): "凸緣長度 (mm)",
    ("miter_flange", "gap"): "斜接間隙 (mm)",
    ("miter_flange", "flip"): "反向",
    ("miter_flange", "start_offset"): "起點偏移 (mm)",
    ("miter_flange", "end_offset"): "終點偏移 (mm)",
    ("miter_flange", "bend_radius"): "彎折半徑 (mm，選填)",
    ("miter_flange", "relief_type"): "釋放槽類型 (選填)",
    ("miter_flange", "corner_relief"): "角落釋放槽",
    ("miter_flange", "corner_relief_size"): "角落釋放槽大小 (mm)",
    ("hem", "edges"): "鈑金邊線",
    ("hem", "hem_type"): "摺邊種類",
    ("hem", "length"): "摺邊長度 (mm)",
    ("hem", "gap"): "開放摺邊間隙 (mm)",
    ("hem", "radius"): "彎折半徑 (mm)",
    ("hem", "angle"): "角度 (°，淚滴形／捲邊)",
    ("hem", "flip"): "反向",
    ("hem", "start_offset"): "起點偏移 (mm)",
    ("hem", "end_offset"): "終點偏移 (mm)",
    ("hem", "relief_type"): "釋放槽類型 (選填)",
    ("closed_corner", "cap_face"): "要延伸的凸緣端面",
    ("closed_corner", "wall_face"): "相鄰凸緣的壁面",
    ("closed_corner", "corner_type"): "角落類型",
    ("closed_corner", "gap"): "間隙 (mm)",
}
VALUE_LABELS = {
    "mode": {
        "add": "填料",
        "cut": "除料",
        "edge": "直線邊",
        "points": "兩點",
        "surface": "圓柱／圓錐面",
        "planes": "兩平面交線",
        "offset": "偏移距離",
        "angle": "角度",
    },
    "end": {
        "blind": "指定深度",
        "symmetric": "兩側對稱",
        "two_sided": "兩側不同深度",
        "through_all": "完全貫穿",
        "through_all_both": "完全貫穿（兩側）",
        "up_to": "成形至某一面",
    },
    "direction": {
        "one_way": "單向", "mid_plane": "中間平面（對稱）", "two_way": "兩個方向",
        "parallel": "平行於草圖", "normal": "垂直於草圖",
    },
    "side": {"both": "兩側", "one": "單側", "other": "另一側"},
    "hole_type": {"simple": "直孔", "counterbore": "柱孔", "countersink": "錐孔"},
    "thin_side": {"inside": "向內", "outside": "向外", "mid": "中間"},
    "target": {"features": "特徵", "bodies": "實體"},
    "orientation": {
        "follow_path": "沿路徑",
        "keep_normal": "保持法線不變",
        "twist": "指定扭轉角",
        "align_to_source": "對齊到來源",
        "follow_curve": "曲線方向",
    },
    "fillet_type": {"constant": "固定半徑", "variable": "可變半徑", "face": "面圓角", "full": "完全圓角"},
    "reference": {"centroid": "來源的重心", "origin": "世界原點", "point": "指定座標"},
    "transition": {"right": "尖角", "round": "圓角"},
    "relief_type": {"rectangular": "矩形", "obround": "長圓形", "tear": "撕裂", "none": "無"},
    "hem_type": {"closed": "閉合", "open": "開放", "teardrop": "淚滴形", "rolled": "捲邊"},
    "corner_relief": {"none": "無", "circular": "圓形", "square": "方形"},
    "corner_type": {"butt": "對接", "overlap": "重疊"},
    "length_from": {"outer_virtual": "外部虛擬交點", "inner_virtual": "內部虛擬交點", "tangent": "彎折相切處"},
    "position": {
        "material_inside": "材料在內", "material_outside": "材料在外", "bend_outside": "彎折在外",
        "bend_centerline": "折彎中心線",
    },
    "fixed_side": {"left": "左側", "right": "右側"},
    "start_tangency": {"none": "無", "normal": "垂直於輪廓", "direction": "方向向量", "face": "與面相切"},
    "end_tangency": {"none": "無", "normal": "垂直於輪廓", "direction": "方向向量", "face": "與面相切"},
}
VALUE_LABELS["mode"].update({"distance": "距離–距離", "angle_distance": "角度–距離"})
# Fields that only matter for some value of another field: type -> [(controlling key,
# {value: keys shown for it})]. A key listed for any value of the controlling field is
# hidden unless the current value lists it.
CONDITIONAL_FIELDS: dict[str, list[tuple[str, dict[Any, set[str]]]]] = {
    "extrude": [
        ("end", {
            "blind": {"depth"}, "symmetric": {"depth"}, "two_sided": {"depth", "depth2"},
            "through_all": set(), "through_all_both": set(), "up_to": {"up_to"},
        }),
        ("thin", {True: {"thin_thickness", "thin_side"}, False: set()}),
    ],
    "revolve": [
        ("direction", {"one_way": set(), "mid_plane": set(), "two_way": {"angle2"}}),
        ("thin", {True: {"thin_thickness", "thin_side"}, False: set()}),
    ],
    "chamfer": [("mode", {"distance": {"distance2"}, "angle_distance": {"angle"}})],
    "fillet": [
        ("fillet_type", {
            "constant": {"edges", "faces", "radius", "tangent_propagation"},
            "variable": {"edges", "radii", "reverse"},
            "face": {"faces", "faces2", "radius"},
            "full": {"faces", "center_face"},
        }),
    ],
    "sweep": [
        ("orientation", {"follow_path": set(), "keep_normal": set(), "twist": {"twist_angle"}}),
        ("thin", {True: {"thin_thickness", "thin_side"}, False: set()}),
    ],
    "loft": [
        ("start_tangency", {
            "none": set(), "normal": {"start_length"}, "direction": {"start_direction", "start_length"},
            "face": {"start_faces", "start_length"},
        }),
        ("end_tangency", {
            "none": set(), "normal": {"end_length"}, "direction": {"end_direction", "end_length"},
            "face": {"end_faces", "end_length"},
        }),
    ],
    "curve_pattern": [
        ("target", {"features": {"features"}, "bodies": {"merge"}}),
        ("equal_spacing", {True: set(), False: {"spacing"}}),
    ],
    "sketch_pattern": [
        ("target", {"features": {"features"}, "bodies": {"merge"}}),
        ("reference", {"centroid": set(), "origin": set(), "point": {"reference_point"}}),
    ],
    "linear_pattern": [("target", {"features": {"features"}, "bodies": {"merge"}})],
    "circular_pattern": [("target", {"features": {"features"}, "bodies": {"merge"}})],
    "mirror": [("target", {"features": {"features"}, "bodies": {"merge"}})],
    "hole": [
        ("hole_type", {
            "simple": set(),
            "counterbore": {"cbore_diameter", "cbore_depth"},
            "countersink": {"csk_diameter", "csk_angle"},
        }),
        ("end", {"blind": {"depth"}, "through_all": set()}),
    ],
}
# Fields that only matter for some "mode" choices of a feature type.
MODE_FIELDS = {
    "ref_axis": {"edge": {"edge"}, "points": {"points"}, "surface": {"face"}, "planes": {"planes"}},
    "ref_plane": {"offset": {"offset"}, "angle": {"axis", "angle"}},
}
#: Feature types whose form opens with its first selection box ready to take picks.
AUTO_ACTIVATE_TYPES = (
    "fillet", "chamfer", "hole", "shell", "draft", "revolve",
    "linear_pattern", "circular_pattern", "mirror", "sweep", "loft", "cpoint", "rpoint",
    "curve_pattern", "sketch_pattern", "dome", "edge_flange", "miter_flange", "hem", "closed_corner",
)


@dataclass(frozen=True)
class RefSpec:
    """What a reference field accepts: reference kinds and how many of them."""

    accepts: tuple[str, ...]
    count: int = 1  # 1: the value is one reference dict; more: a list of exactly ``count``
    hint: str = "在 3D 視圖或特徵樹選取"
    multi: bool = False  # a list of any length (picks accumulate while the box is active)
    #: When set, the parameter holds feature ids (one string, or a list when ``multi``) and
    #: the box shows them as ``{"kind": id_kind, "feature": id}`` references.
    id_kind: str = ""


_PLANE_KINDS = ("datum", "face", "plane_feature")
#: Selection-box fields by (feature type, parameter). Later features add their own entries.
REFERENCE_FIELDS: dict[tuple[str, str], RefSpec] = {
    ("ref_plane", "base"): RefSpec(_PLANE_KINDS, hint="選取基準面或實體的平面"),
    ("ref_plane", "axis"): RefSpec(("edge", "axis_feature"), hint="選取旋轉軸（直線邊或基準軸）"),
    ("ref_axis", "edge"): RefSpec(("edge", "axis_feature"), hint="選取一條直線邊"),
    ("ref_axis", "points"): RefSpec(("vertex",), count=2, hint="依序選取兩個頂點"),
    ("ref_axis", "face"): RefSpec(("face",), hint="選取圓柱面或圓錐面"),
    ("ref_axis", "planes"): RefSpec(_PLANE_KINDS, count=2, hint="選取兩個平面"),
    ("fillet", "edges"): RefSpec(("edge",), multi=True, hint="點選要圓角的邊（可連續點選多條）"),
    ("fillet", "faces"): RefSpec(("face",), multi=True, hint="面（依圓角種類：所有邊／第一組面／兩個側面）"),
    ("fillet", "faces2"): RefSpec(("face",), multi=True, hint="面圓角的第二組面"),
    ("fillet", "center_face"): RefSpec(("face",), hint="完全圓角夾在兩個側面中間的面"),
    ("chamfer", "edges"): RefSpec(("edge",), multi=True, hint="點選要倒角的邊（可連續點選多條）"),
    ("chamfer", "faces"): RefSpec(("face",), multi=True, hint="選填：倒角這些面的所有邊"),
    ("hole", "face"): RefSpec(("face",), hint="點選要打孔的面（平面或圓柱面等曲面）"),
    ("shell", "faces"): RefSpec(("face",), multi=True, hint="點選要移除（開口）的面"),
    ("draft", "neutral"): RefSpec(_PLANE_KINDS, hint="選取中立面（基準面或平面）"),
    ("draft", "faces"): RefSpec(("face",), multi=True, hint="點選要拔模的面"),
    ("revolve", "axis"): RefSpec(
        ("edge", "axis_feature", "sketch_line"), hint="選填：直線邊、基準軸或下方選草圖中的線（省略＝草圖中唯一的建構線）"
    ),
    ("linear_pattern", "features"): RefSpec(
        ("feature", "face"), multi=True, id_kind="feature", hint="在特徵樹點選特徵，或在 3D 點選特徵產生的面"
    ),
    ("linear_pattern", "direction"): RefSpec(
        ("edge", "axis_feature", *_PLANE_KINDS), hint="選取直線邊、基準軸，或平面（沿其法向）"
    ),
    ("linear_pattern", "direction2"): RefSpec(
        ("edge", "axis_feature", *_PLANE_KINDS), hint="選填：第二個方向（直線邊、基準軸或平面）"
    ),
    ("circular_pattern", "features"): RefSpec(
        ("feature", "face"), multi=True, id_kind="feature", hint="在特徵樹點選特徵，或在 3D 點選特徵產生的面"
    ),
    ("circular_pattern", "axis"): RefSpec(
        ("edge", "axis_feature", "face"), hint="選取基準軸、直線邊或圓柱面"
    ),
    ("mirror", "features"): RefSpec(
        ("feature", "face"), multi=True, id_kind="feature", hint="在特徵樹點選特徵，或在 3D 點選特徵產生的面"
    ),
    ("mirror", "plane"): RefSpec(_PLANE_KINDS, hint="選取鏡射面（基準面或實體的平面）"),
    ("sweep", "profile"): RefSpec(("sketch",), id_kind="sketch", hint="選取輪廓草圖（封閉輪廓）"),
    ("sweep", "path"): RefSpec(("sketch",), id_kind="sketch", hint="選取路徑草圖（開放或封閉的連續曲線）"),
    ("loft", "profiles"): RefSpec(
        ("sketch",), multi=True, id_kind="sketch", hint="依序選取兩個以上的輪廓草圖（先選的在前）"
    ),
    ("sweep", "guides"): RefSpec(
        ("sketch",), multi=True, id_kind="sketch", hint="選填：引導曲線草圖（最多兩個，可連續點選）"
    ),
    ("loft", "guides"): RefSpec(
        ("sketch",), multi=True, id_kind="sketch", hint="選填：引導曲線草圖（最多兩個，須貫穿每個輪廓）"
    ),
    ("loft", "start_faces"): RefSpec(("face",), multi=True, hint="與起始輪廓相接、要相切的面"),
    ("loft", "end_faces"): RefSpec(("face",), multi=True, hint="與結束輪廓相接、要相切的面"),
    ("curve_pattern", "features"): RefSpec(
        ("feature", "face"), multi=True, id_kind="feature", hint="在特徵樹點選特徵，或在 3D 點選特徵產生的面"
    ),
    ("curve_pattern", "sketch"): RefSpec(("sketch",), id_kind="sketch", hint="選取曲線草圖（與下面的「模型的邊」擇一）"),
    ("curve_pattern", "edges"): RefSpec(("edge",), multi=True, hint="或選取連成一條鏈的模型邊"),
    ("sketch_pattern", "features"): RefSpec(
        ("feature", "face"), multi=True, id_kind="feature", hint="在特徵樹點選特徵，或在 3D 點選特徵產生的面"
    ),
    ("sketch_pattern", "sketch"): RefSpec(("sketch",), id_kind="sketch", hint="選取含點的草圖"),
    ("cpoint", "source"): RefSpec(("face", "edge", "vertex"), hint="選取連接器的出線面、圓形邊或頂點"),
    ("rpoint", "source"): RefSpec(("face", "edge", "vertex"), hint="選取線夾的環孔面、圓形邊或頂點"),
    ("cpoint", "direction"): RefSpec(
        ("edge", "axis_feature", *_PLANE_KINDS), hint="選填：方向參照（省略＝面／圓形邊的外法向）"
    ),
    ("rpoint", "direction"): RefSpec(
        ("edge", "axis_feature", *_PLANE_KINDS), hint="選填：電線穿過的方向參照（省略＝面／圓形邊的法向）"
    ),
    ("rib", "sketch"): RefSpec(("sketch",), id_kind="sketch", hint="選取肋的草圖（開放的線，通常一條直線）"),
    ("dome", "face"): RefSpec(("face",), hint="點選要做圓頂的平面"),
    ("edge_flange", "edge"): RefSpec(("edge",), hint="點選鈑金端面的長直線邊（板厚那一側的窄面）"),
    ("miter_flange", "edges"): RefSpec(
        ("edge",), multi=True, hint="依序點選首尾相連的鈑金端面長直線邊（可連續點選多條）"
    ),
    ("miter_flange", "sketch"): RefSpec(("sketch",), id_kind="sketch", hint="選填：凸緣輪廓草圖（一條開放的直線串）"),
    ("hem", "edges"): RefSpec(("edge",), multi=True, hint="點選要摺邊的鈑金端面長直線邊（可連續點選多條）"),
    ("closed_corner", "cap_face"): RefSpec(("face",), hint="點選要延伸的凸緣端面（凸緣在角落朝向相鄰凸緣的斷面）"),
    ("closed_corner", "wall_face"): RefSpec(("face",), hint="點選相鄰凸緣的壁面"),
    ("extrude", "up_to"): RefSpec(_PLANE_KINDS, hint="選取終止面（面或基準面）"),
    ("extrude", "direction_ref"): RefSpec(
        ("edge", "axis_feature", *_PLANE_KINDS), hint="選填：直線邊、基準軸或平面（沿其法向）"
    ),
}

# Wave AB (imported bodies, multibody, direct face editing) adds its own entries to the tables above.
REFERENCE_FIELDS.update(body_ui.reference_fields(RefSpec, _PLANE_KINDS))
KEY_LABELS.update(body_ui.KEY_LABELS)
LABEL_OVERRIDES.update(body_ui.LABEL_OVERRIDES)
TYPE_VALUE_LABELS = body_ui.TYPE_VALUE_LABELS
for _type, _rules in body_ui.CONDITIONAL_FIELDS.items():
    CONDITIONAL_FIELDS.setdefault(_type, []).extend(_rules)
AUTO_ACTIVATE_TYPES = (*AUTO_ACTIVATE_TYPES, *body_ui.AUTO_ACTIVATE)
# Wave AD (surfaces) likewise.
REFERENCE_FIELDS.update(surface_ui.reference_fields(RefSpec, _PLANE_KINDS))
KEY_LABELS.update(surface_ui.KEY_LABELS)
LABEL_OVERRIDES.update(surface_ui.LABEL_OVERRIDES)
TYPE_VALUE_LABELS = {**TYPE_VALUE_LABELS, **surface_ui.TYPE_VALUE_LABELS}
for _type, _rules in surface_ui.CONDITIONAL_FIELDS.items():
    CONDITIONAL_FIELDS.setdefault(_type, []).extend(_rules)
AUTO_ACTIVATE_TYPES = (*AUTO_ACTIVATE_TYPES, *surface_ui.AUTO_ACTIVATE)
# Wave AE (threads, replace face, scope on sweep / loft / hole) likewise.
REFERENCE_FIELDS.update(thread_ui.reference_fields(RefSpec, _PLANE_KINDS))
KEY_LABELS.update(thread_ui.KEY_LABELS)
LABEL_OVERRIDES.update(thread_ui.LABEL_OVERRIDES)
TYPE_VALUE_LABELS = {**TYPE_VALUE_LABELS, **thread_ui.TYPE_VALUE_LABELS}
for _key, _labels in thread_ui.VALUE_LABELS.items():
    VALUE_LABELS.setdefault(_key, {}).update(_labels)
VALUE_LABELS["hole_type"].update({"tapped": "攻牙孔", "pipe_tapped": "錐管螺紋孔"})
thread_ui.install_conditional_fields(CONDITIONAL_FIELDS)
AUTO_ACTIVATE_TYPES = (*AUTO_ACTIVATE_TYPES, *thread_ui.AUTO_ACTIVATE)
# Wave AC (weldments) likewise.
REFERENCE_FIELDS.update(weldment_ui.reference_fields(RefSpec, _PLANE_KINDS))
KEY_LABELS.update(weldment_ui.KEY_LABELS)
LABEL_OVERRIDES.update(weldment_ui.LABEL_OVERRIDES)
TYPE_VALUE_LABELS = {**TYPE_VALUE_LABELS, **weldment_ui.TYPE_VALUE_LABELS}
AUTO_ACTIVATE_TYPES = (*AUTO_ACTIVATE_TYPES, *weldment_ui.AUTO_ACTIVATE)
# Wave AJ (sheet-metal forming / convert / unfold / fold / profile flange, and the mold tools) likewise.
for _module in (sheetmetal_ui, mold_ui):
    REFERENCE_FIELDS.update(_module.reference_fields(RefSpec, _PLANE_KINDS))
    KEY_LABELS.update(_module.KEY_LABELS)
    LABEL_OVERRIDES.update(_module.LABEL_OVERRIDES)
    TYPE_VALUE_LABELS = {**TYPE_VALUE_LABELS, **_module.TYPE_VALUE_LABELS}
    for _key, _labels in _module.VALUE_LABELS.items():
        VALUE_LABELS.setdefault(_key, {}).update(_labels)
    AUTO_ACTIVATE_TYPES = (*AUTO_ACTIVATE_TYPES, *_module.AUTO_ACTIVATE)
for _type, _rules in sheetmetal_ui.CONDITIONAL_FIELDS.items():
    CONDITIONAL_FIELDS.setdefault(_type, []).extend(_rules)
VECTOR3_FIELDS = sheetmetal_ui.VECTOR3_FIELDS | mold_ui.VECTOR3_FIELDS
# Wave AI (wrap, scale, flex, split line).
REFERENCE_FIELDS.update(shape_ui.reference_fields(RefSpec, _PLANE_KINDS))
KEY_LABELS.update(shape_ui.KEY_LABELS)
LABEL_OVERRIDES.update(shape_ui.LABEL_OVERRIDES)
TYPE_VALUE_LABELS = {**TYPE_VALUE_LABELS, **shape_ui.TYPE_VALUE_LABELS}
AUTO_ACTIVATE_TYPES = (*AUTO_ACTIVATE_TYPES, *shape_ui.AUTO_ACTIVATE)
for _type, _rules in shape_ui.CONDITIONAL_FIELDS.items():
    CONDITIONAL_FIELDS.setdefault(_type, []).extend(_rules)
VECTOR3_FIELDS = VECTOR3_FIELDS | shape_ui.VECTOR3_FIELDS
#: The 3-number fields that are positions (lengths); the others are unitless directions.
LENGTH_VECTOR_FIELDS = {("forming_tool", "position"), ("scale", "point")}


def pick_for_reference(ref: dict, shape) -> Pick | None:  # type: ignore[no-untyped-def]
    """The current face or edge pick a persistent reference resolves to, or None when it is gone."""
    try:
        if ref.get("kind") == "face":
            return Pick("face", kernel_refs.resolve_face_reference(shape, ref.get("selector")))
        if ref.get("kind") == "edge":
            return Pick("edge", kernel_refs.resolve_edge_reference(shape, ref.get("selector")))
        if ref.get("kind") == "body":
            return body_ui.body_pick_for_reference(ref, shape)
        if ref.get("kind") == "surface":
            return surface_ui.surface_pick_for_reference(ref, shape)
    except Exception:  # noqa: BLE001
        return None
    return None


def _format_number(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _parse_text(text: str) -> Any:
    """Blank -> _UNSET; numbers become int/float; anything else stays a string.

    A string for a number-only parameter is rejected by schema validation, which
    is what the user sees inline.
    """
    text = text.strip()
    if not text:
        return _UNSET
    for convert in (int, float):
        try:
            return convert(text)
        except ValueError:
            continue
    return text


def sketch_summary(sketch: Any) -> str:
    """One-line description of stored sketch data (plane, entity and constraint counts)."""
    if not isinstance(sketch, dict):
        return "（無草圖資料）"
    plane = sketch.get("plane")
    plane_text = "?"
    if isinstance(plane, dict):
        plane_text = plane.get("name") or "自訂平面"
    entities = sketch.get("entities") or []
    constraints = sketch.get("constraints") or []
    return f"平面：{plane_text}；圖元 {len(entities)} 個；限制條件 {len(constraints)} 個"


class ReferenceBox(QWidget):
    """SolidWorks-style selection box: click it, then pick in the 3D view or the tree.

    Holds persistent references (``core.reference_features`` dicts), one or
    ``spec.count`` of them. While it is *active* the property panel feeds it
    from the selection.
    """

    activated = Signal(object)
    value_changed = Signal()

    ACTIVE_STYLE = "QLineEdit { border: 2px solid #2d7de0; background: #eaf3ff; }"

    def __init__(self, spec: RefSpec, describe, parent: QWidget | None = None) -> None:  # type: ignore[no-untyped-def]
        super().__init__(parent)
        self.spec = spec
        self._describe = describe
        self._refs: list[dict] = []
        self.active = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(layout)
        self.edit = QLineEdit()
        self.edit.setReadOnly(True)
        self.edit.setPlaceholderText(spec.hint)
        self.edit.installEventFilter(self)
        layout.addWidget(self.edit, 1)
        self.clear_button = QToolButton()
        self.clear_button.setText("×")
        self.clear_button.setToolTip("清除")
        self.clear_button.clicked.connect(lambda: self.set_value(None))
        layout.addWidget(self.clear_button)
        # What does not fit the box is repeated here, wrapped, so a long name is never cut off.
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet("color: #555; font-size: 11px;")
        self.detail.setVisible(False)
        outer.addWidget(self.detail)

    def _show_text(self, text: str) -> None:
        self.edit.setText(text)
        self.edit.setToolTip(text)
        self.edit.setCursorPosition(0)
        self.detail.setText(text)
        self._update_detail()

    def _update_detail(self) -> None:
        text = self.detail.text()
        room = max(self.edit.width() - 16, 80)
        self.detail.setVisible(bool(text) and self.edit.fontMetrics().horizontalAdvance(text) > room)

    def resizeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().resizeEvent(event)
        self._update_detail()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if obj is self.edit and event.type() == QEvent.Type.MouseButtonPress:
            self.activated.emit(self)
        return False

    def value(self) -> Any:
        """One reference dict (count 1), a list (count > 1), or None when empty."""
        if not self._refs:
            return None
        return self._refs[0] if self.spec.count == 1 and not self.spec.multi else list(self._refs)

    def set_value(self, value: Any) -> None:
        if value is None:
            refs: list[dict] = []
        elif isinstance(value, dict):
            refs = [value]
        else:
            refs = [r for r in value if isinstance(r, dict)]
        if not self.spec.multi:
            refs = refs[-self.spec.count:]
        if refs == self._refs:
            return
        self._refs = refs
        self._show_text("、".join(self._describe(r) for r in refs))
        self.value_changed.emit()

    def accept(self, refs: list[dict]) -> None:
        """Take the references that fit (newest last) from the current selection."""
        fitting = [r for r in refs if r.get("kind") in self.spec.accepts]
        if not fitting:
            return
        if self.spec.multi:
            # picks accumulate: only what is not in the box yet is added
            self.set_value([*self._refs, *(r for r in fitting if r not in self._refs)])
        else:
            self.set_value(fitting)

    def refs(self) -> list[dict]:
        """The references in the box, as a list."""
        return list(self._refs)

    def set_active(self, active: bool) -> None:
        self.active = active
        self.edit.setStyleSheet(self.ACTIVE_STYLE if active else "")


class PointsEdit(QWidget):
    """Hole positions: one ``u, v`` pair per line, plus a button to click them onto the face."""

    changed = Signal()
    placement_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None, units: "units_ui.FieldUnits | None" = None) -> None:
        super().__init__(parent)
        #: Length converter of the document's units (None: mm); the values handed in and out stay mm.
        self.units = units
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText(f"每行一個孔：平面 u, v；曲面 x, y, z（{units.unit_name if units else 'mm'}）")
        self.edit.setFixedHeight(76)
        self.edit.textChanged.connect(self.changed)
        layout.addWidget(self.edit)
        self.place_button = QPushButton("在面上點選放置")
        self.place_button.setCheckable(True)
        self.place_button.setToolTip("按下後，在 3D 視圖的平面上點一下即可新增孔位置；再按一次結束")
        self.place_button.toggled.connect(self.placement_toggled)
        layout.addWidget(self.place_button)

    def value(self) -> Any:
        """List of [u, v]; blank -> _UNSET; an unreadable line is passed on as text so validation reports it."""
        points: list[Any] = []
        for line in self.edit.toPlainText().splitlines():
            text = line.strip().replace("，", ",").replace(";", ",")
            if not text:
                continue
            parts = [p for p in text.replace(",", " ").split() if p]
            try:
                if len(parts) not in (2, 3):
                    raise ValueError
                points.append([float(p) if self.units is None else self.units.from_number(float(p)) for p in parts])
            except ValueError:
                points.append(line.strip())
        return points if points else _UNSET

    def set_value(self, value: Any) -> None:
        lines = []
        for point in value if isinstance(value, list) else []:
            if isinstance(point, (list, tuple)) and len(point) in (2, 3):
                lines.append(", ".join(self._text(c) for c in point))
        self.edit.setPlainText(chr(10).join(lines))

    def _text(self, millimetres: float, digits: int = 4) -> str:
        return _format_number(round(float(millimetres), digits)) if self.units is None else self.units.to_text(round(float(millimetres), digits + 2))

    def append(self, *coordinates: float) -> None:
        """Add a hole position: ``u, v`` on a plane, ``x, y, z`` on a curved face."""
        text = self.edit.toPlainText().rstrip()
        line = ", ".join(self._text(c, 3) for c in coordinates)
        self.edit.setPlainText(f"{text}{chr(10)}{line}" if text else line)


@dataclass
class _Field:
    key: str
    widget: QWidget
    read: Callable[[], Any]
    write: Callable[[Any], None]
    default: Any = _UNSET
    summary: bool = False


class PropertyPanel(KindSwitchMixin, QWidget):
    """Edit an existing feature, or fill in a new one; commands run through the controller."""

    #: A new feature was added; argument is its id.
    feature_created = Signal(str)
    #: The 編輯草圖 button was pressed; argument is the sketch feature id.
    edit_sketch_requested = Signal(str)
    #: The form was opened, closed or switched (the main window shows the confirmation corner).
    mode_changed = Signal()
    #: Hole placement by clicking on the face was switched on or off.
    placement_changed = Signal(bool)
    #: The result shape of the form as it stands now (None: no preview).
    preview_changed = Signal(object)
    #: Wave BB: what the selection boxes hold (or which box is active) changed: ``feature_highlight`` redraws.
    highlights_changed = Signal()

    #: Milliseconds after the last form change before the preview is rebuilt.
    PREVIEW_DELAY_MS = 350

    def __init__(self, controller: DocumentController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._mode = "idle"
        self._feature_id: str | None = None
        self._type_name: str | None = None
        self._original: dict = {}
        self._original_name = ""
        self._original_type: str | None = None
        self._fields: dict[str, _Field] = {}
        self._hidden: set[str] = set()
        self._busy = False
        self._required: set[str] = set()
        self._selection: SelectionModel | None = None
        self._active_box: ReferenceBox | None = None
        self._reselecting = False
        self.preview_error = ""
        #: Wave BB: ``feature_highlight`` builds the previews (``run_now(request)`` -> (shape, message) and
        #: ``start(request)``, which ends in ``finish_preview``); without it the controller does it synchronously.
        self.preview_runner = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(self.PREVIEW_DELAY_MS)
        self._preview_timer.timeout.connect(self._preview_timer_fired)

        layout = QVBoxLayout(self)
        # PropertyManager header: feature icon, title, and the ✓ / ✗ buttons.
        header = QHBoxLayout()
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(28, 28)
        self.icon_label.setScaledContents(True)
        header.addWidget(self.icon_label)
        self.title_label = QLabel(IDLE_HINT)
        self.title_label.setWordWrap(True)
        # its text length must not change the dock's width (the 3D view would be resized)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header.addWidget(self.title_label, 1)
        layout.addLayout(header)
        self.apply_button = QPushButton(icon("confirm"), "套用")
        self.cancel_button = QPushButton(icon("cancel"), "取消")
        confirm_row = QHBoxLayout()
        for button in (self.apply_button, self.cancel_button):
            button.setIconSize(QSize(20, 20))
            confirm_row.addWidget(button)
        confirm_row.addStretch(1)
        layout.addLayout(confirm_row)
        self._form_host = QWidget()
        self._form = QFormLayout(self._form_host)
        self._form.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._form_host)
        self.edit_sketch_button = QPushButton("編輯草圖")
        self.edit_sketch_button.setEnabled(False)
        self.edit_sketch_button.clicked.connect(self._on_edit_sketch)
        layout.addWidget(self.edit_sketch_button)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #c0392b;")
        layout.addWidget(self.error_label)
        self.apply_button.clicked.connect(self.apply)
        self.cancel_button.clicked.connect(self.cancel)
        layout.addStretch(1)

        self._sketch_editing_enabled = False
        controller.changed.connect(self._on_document_changed)
        controller.replaced.connect(self.clear)
        self.clear()

    # -- public API ---------------------------------------------------------------------

    @property
    def mode(self) -> str:
        """"idle", "edit" or "new"."""
        return self._mode

    @property
    def feature_id(self) -> str | None:
        return self._feature_id

    @property
    def feature_type_name(self) -> str | None:
        """Type of the feature the open form edits or creates (None while idle)."""
        return self._type_name

    def field_value(self, key: str) -> Any:
        """The current value of field ``key`` (None when the optional field is not set)."""
        value = self._fields[key].read()
        return None if value is _UNSET else value

    def set_selection_model(self, selection: SelectionModel) -> None:
        """Let reference fields take their values from the 3D / tree selection."""
        self._selection = selection
        selection.changed.connect(self._on_selection_changed)

    def reference_box(self, key: str) -> ReferenceBox:
        """The selection box of parameter ``key`` (tests and tooling)."""
        widget = self._fields[key].widget
        assert isinstance(widget, ReferenceBox)
        return widget

    def activate_reference(self, key: str) -> None:
        """Make the box of ``key`` the one the next selection fills."""
        self._activate_box(self.reference_box(key))

    def set_sketch_editing_enabled(self, enabled: bool) -> None:
        """Wave 3 hook: enables the 編輯草圖 button for sketch features."""
        self._sketch_editing_enabled = enabled
        self.edit_sketch_button.setEnabled(enabled)

    def clear(self) -> None:
        self._preview_timer.stop()
        self.preview_error = ""
        self.preview_changed.emit(None)
        self.stop_placement()
        self.controller.set_edit_context(None)
        self._mode = "idle"
        self._feature_id = None
        self._type_name = None
        self._clear_form()
        self.title_label.setText(IDLE_HINT)
        self.icon_label.clear()
        self.icon_label.setVisible(False)
        self.error_label.setText("")
        self.edit_sketch_button.setVisible(False)
        self.apply_button.setVisible(False)
        self.cancel_button.setVisible(False)
        self.highlights_changed.emit()
        self.mode_changed.emit()

    def edit_feature(self, feature_id: str) -> bool:
        part = self.controller.part
        if part is None:
            return False
        try:
            feature = part.find(feature_id)
        except KeyError:
            return False
        if not self._known_type(feature.type):
            self.clear()
            self.error_label.setText(f"找不到特徵型別 '{feature.type}'，無法編輯")
            return False
        self._preview_timer.stop()
        self.preview_changed.emit(None)  # no preview of an earlier form (or of the values just applied) stays
        self._mode = "edit"
        self._feature_id = feature_id
        # the model is shown as it was just before this feature, like SolidWorks does while editing
        self.controller.set_edit_context(feature_id)
        self._type_name = feature.type
        self._original = dict(feature.params)
        self._original_name = feature.name
        self._original_type = feature.type
        self._build_form(feature.type, feature.params, feature.name)
        self._reselect_boxes()
        self.title_label.setText(f"編輯特徵：{feature.name}")
        self._show_icon(feature.type, feature.params)
        self.apply_button.setText("套用")
        self._show_buttons(is_sketch=feature.type == "sketch")
        status = part.statuses.get(feature_id)
        self.error_label.setText(status.message if status is not None and status.state == "error" else "")
        self.highlights_changed.emit()
        return True

    def new_feature(self, type_name: str, initial: dict | None = None) -> bool:
        """Show an empty form for a feature to be added; ``initial`` overrides defaults."""
        if self.controller.part is None or not self._known_type(type_name):
            return False
        self._preview_timer.stop()
        self.preview_changed.emit(None)
        self._mode = "new"
        self._feature_id = None
        self.controller.set_edit_context(None)
        self._type_name = type_name
        self._original = {}
        self._original_name = ""
        self._original_type = None
        self._build_form(type_name, dict(initial or {}), "")
        if type_name == "hole":
            self._apply_hole_size(only_empty=True)
        if type_name != "draft":  # the neutral plane and the faces to draft are picked one after the other
            self._fill_from_selection(first_only=type_name in ("sweep", "loft", *surface_ui.FIRST_ONLY))  # profile first, then the path
        if type_name in AUTO_ACTIVATE_TYPES:
            boxes = [f.widget for f in self._fields.values() if isinstance(f.widget, ReferenceBox)]
            first = next((b for b in boxes if b.value() is None or b.spec.multi), boxes[0] if boxes else None)
            if first is not None:
                self._activate_box(first)
        self.title_label.setText(f"新增特徵：{type_label(type_name, initial)}")
        self._show_icon(type_name, initial or {})
        self.apply_button.setText("確定")
        self._show_buttons(is_sketch=False)
        self.error_label.setText("")
        self.highlights_changed.emit()
        return True

    def _show_icon(self, type_name: str, params: dict) -> None:
        name = feature_icon_name(type_name, params)
        self.icon_label.setPixmap(icon(name).pixmap(28, 28) if name else icon("part").pixmap(28, 28))
        self.icon_label.setVisible(True)
        self.mode_changed.emit()

    def field_widget(self, key: str) -> QWidget:
        return self._fields[key].widget

    def field_keys(self) -> list[str]:
        return list(self._fields)

    def visible_field_keys(self) -> list[str]:
        return [key for key in self._fields if key not in self._hidden]

    def set_field(self, key: str, value: Any) -> None:
        self._fields[key].write(value)

    def apply(self) -> bool:
        """Run feature_edit / feature_add; errors are shown inline. True on success."""
        if self._mode == "idle" or self.controller.part_id is None:
            return False
        if self._mode == "edit" and self._type_name != self._original_type:
            payload = self._retype_payload()  # 圓角 <-> 倒角 switched: one command, one undo step
            name = "feature_retype"
        elif self._mode == "edit":
            payload = self._edit_payload()
            name = "feature_edit"
            if payload is None:
                self.error_label.setText("")
                return True
        else:
            payload = self._add_payload()
            name = "feature_add"
        self._busy = True
        try:
            result = self.controller.execute_checked(name, payload)
        finally:
            self._busy = False
        if not result.ok:
            self.error_label.setText(result.message)
            return False
        if self._mode == "new":
            created = result.data.get("feature_id", "")
            self.clear()
            self.feature_created.emit(created)
        else:
            self.edit_feature(self._feature_id)
        return True

    def cancel(self) -> None:
        self.clear()

    # -- form construction ---------------------------------------------------------------

    @staticmethod
    def _known_type(type_name: str) -> bool:
        try:
            get_feature_type(type_name)
        except KeyError:
            return False
        return True

    def _show_buttons(self, *, is_sketch: bool) -> None:
        self.apply_button.setVisible(True)
        self.cancel_button.setVisible(True)
        self.edit_sketch_button.setVisible(is_sketch)
        self.edit_sketch_button.setEnabled(is_sketch and self._sketch_editing_enabled)

    def _clear_form(self) -> None:
        self._active_box = None
        self._fields = {}
        self._hidden = set()
        while self._form.rowCount():
            self._form.removeRow(0)

    def _build_form(self, type_name: str, values: dict, name: str) -> None:
        self._clear_form()
        feature_type = get_feature_type(type_name)
        schema = feature_type.schema
        required = set(schema.get("required", []))
        self._required = required
        if type_name in KIND_SWITCH_TYPES:
            self._add_kind_row(type_name, values)
        name_edit = QLineEdit(name)
        name_edit.setPlaceholderText("（自動命名）")
        self._add_row("__name__", "名稱", name_edit, _text_field("__name__", name_edit))
        for key, prop in schema.get("properties", {}).items():
            if not isinstance(prop, dict):
                prop = {}
            field = self._make_field(type_name, key, prop, values.get(key, _UNSET))
            label = LABEL_OVERRIDES.get((type_name, key)) or KEY_LABELS.get(key, key)
            label = units_ui.relabel(label, self._field_units(key, prop))
            label += " *" if key in required else ""
            self._add_row(key, label, field.widget, field, prop.get("description", ""))
        if type_name in ("revolve", "revolved_surface") and "axis" in self._fields and "sketch" in self._fields:
            self._add_axis_line_chooser()
        self._update_visibility()
        if type_name in KIND_SWITCH_TYPES:
            self._finish_kind_row()

    def _sketch_lines(self) -> list:
        """The lines of the sketch chosen in the revolve form's 草圖 field."""
        part = self.controller.part
        sketch_id = self._fields["sketch"].read()
        if part is None or not isinstance(sketch_id, str):
            return []
        try:
            record = part.find(sketch_id)
            data = effective_sketch_data(record.params, part.resolved.get(sketch_id))
            return list(Sketch.from_dict(data).lines)
        except Exception:  # noqa: BLE001  (a missing or unreadable sketch just has no lines to offer)
            return []

    def _add_axis_line_chooser(self) -> None:
        """A list of the lines inside the sketch under the axis box: picking one makes it the revolve axis."""
        combo = QComboBox()
        combo.setToolTip("選取草圖裡的一條線當旋轉軸（建構線或一般的線都可以）；選第一項＝自動使用草圖中唯一的建構線")
        box = self.reference_box("axis")

        def refill() -> None:
            current = box.value()
            chosen = current.get("line") if isinstance(current, dict) and current.get("kind") == "sketch_line" else None
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("（自動：草圖中唯一的建構線）", None)
            sketch_id = self._fields["sketch"].read()
            part = self.controller.part
            lines = self._sketch_lines()
            sketch = None
            if part is not None and isinstance(sketch_id, str) and lines:
                sketch = Sketch.from_dict(effective_sketch_data(part.find(sketch_id).params, part.resolved.get(sketch_id)))
            for line in lines:
                a, b = sketch.get(line.p1), sketch.get(line.p2)  # type: ignore[union-attr]
                tag = "（建構線）" if line.construction else ""
                combo.addItem(f"{line.id}：({a.x:g}, {a.y:g}) → ({b.x:g}, {b.y:g}){tag}", line.id)
            combo.setCurrentIndex(max(0, combo.findData(chosen)) if chosen else 0)
            combo.blockSignals(False)

        def picked(index: int) -> None:
            line = combo.itemData(index)
            if line is None:
                current = box.value()
                if isinstance(current, dict) and current.get("kind") == "sketch_line":
                    box.set_value(None)
            else:
                box.set_value({"kind": "sketch_line", "line": line})

        field = _Field("__axis_line__", combo, lambda: _UNSET, lambda _v: None, summary=True)
        self._add_row("__axis_line__", "草圖中的線", combo, field)
        combo.activated.connect(picked)
        box.value_changed.connect(refill)
        sketch_widget = self._fields["sketch"].widget
        if isinstance(sketch_widget, QComboBox):
            sketch_widget.currentIndexChanged.connect(lambda *_: refill())
        refill()

    def _add_row(self, key: str, label: str, widget: QWidget, field: _Field, tip: str = "") -> None:
        if tip:
            widget.setToolTip(tip)
        if key != "__name__":
            if isinstance(widget, QLineEdit):
                widget.textChanged.connect(self._schedule_preview)
            elif isinstance(widget, (ReferenceBox, PointsEdit)):
                (widget.value_changed if isinstance(widget, ReferenceBox) else widget.changed).connect(
                    self._schedule_preview
                )
        self._form.addRow(label, widget)
        self._fields[key] = field

    def _field_units(self, key: str, prop: dict) -> "units_ui.FieldUnits | None":
        """How a length or angle field converts between the document's units and mm / degrees (None: no conversion)."""
        return units_ui.field_units(self.controller, key, prop)

    def _make_field(self, type_name: str, key: str, prop: dict, value: Any) -> _Field:
        types = prop.get("type", [])
        types = [types] if isinstance(types, str) else list(types)
        default = prop.get("default", _UNSET)
        if key == "sketch" and type_name == "sketch":
            return self._summary_field(key, sketch_summary(value if value is not _UNSET else None))
        if key == "face_ref" and type_name == "sketch":
            text = "—" if value is _UNSET else self._describe(value)
            return self._summary_field(key, f"建立在：{text}")
        if type_name == "imported_body" and key in ("data", "source", "format"):
            return self._summary_field(key, body_ui.imported_summary(key, value if value is not _UNSET else None))
        if type_name == "forming_tool" and key in ("tool_name", "tool_data", "tool_faces", "tool_frame"):
            return self._summary_field(key, sheetmetal_ui.custom_tool_summary(key, value if value is not _UNSET else None))
        if type_name == "structural_member" and key in ("profile_type", "size", "groups"):
            return self._member_field(key, value)
        spec = REFERENCE_FIELDS.get((type_name, key))
        if spec is not None:
            return self._reference_box_field(key, spec, value)
        if type_name == "hole" and key == "points":
            return self._points_field(key, value, units_ui.length_units(self.controller))
        if key == "skip" and type_name in ("linear_pattern", "circular_pattern", "curve_pattern"):
            return self._skip_field(type_name, key, value)
        if key == "pieces" and type_name == "trim_surface":
            return self._points3_field(key, value, units_ui.length_units(self.controller))
        if key == "radii" and type_name == "fillet":
            return self._number_list_field(
                key, value, "例如 1, 2.5, 3（邊鏈上每個頂點一個）", units=units_ui.length_units(self.controller)
            )
        if key == "translate":
            converter = units_ui.length_units(self.controller)
            return self._number_list_field(key, value, f"dx, dy, dz（{converter.unit_name if converter else 'mm'}）", size=3, units=converter)
        if key in ("start_direction", "end_direction", "reference_point") or (type_name, key) in VECTOR3_FIELDS:
            # directions (pull direction, tangent directions) are unitless; points are lengths
            is_point = key == "reference_point" or (type_name, key) in LENGTH_VECTOR_FIELDS
            converter = units_ui.length_units(self.controller) if is_point else None
            unit = converter.unit_name if converter else "mm"
            return self._number_list_field(key, value, f"x, y, z（{unit} 或無單位向量）", size=3, units=converter)
        if key == "pins" and type_name == "cpoint":
            return self._pins_field(key, value)
        if key == "sketch" and "string" in types:
            return self._reference_field(key, value if value is not _UNSET else "")
        if "enum" in prop:
            return self._enum_field(key, prop["enum"], value, default)
        if "boolean" in types:
            return self._bool_field(key, value, default)
        if not types or set(types) <= {"number", "integer", "string"}:
            field = _text_field(key, QLineEdit(), self._field_units(key, prop))
            field.default = default
            initial = default if value is _UNSET else value
            if initial is not _UNSET:
                field.write(initial)
            return field
        summary = json.dumps(value, ensure_ascii=False) if value is not _UNSET else ""
        return self._summary_field(key, summary[:120] + ("…" if len(summary) > 120 else ""))

    def _describe(self, ref: Any) -> str:
        """zh-TW text of a reference, with feature names instead of ids."""
        part = self.controller.part

        def name_of(feature_id: str) -> str:
            if part is not None:
                for feature in part.features:
                    if feature.id == feature_id:
                        return feature.name
            return feature_id

        if isinstance(ref, dict) and ref.get("kind") == "body":
            return body_ui.describe_body(ref, self.controller.display_shape)
        if isinstance(ref, dict) and ref.get("kind") == "surface":
            return surface_ui.describe_surface(ref, self.controller.display_shape)
        return describe_reference(ref, name_of)

    def _reference_box_field(self, key: str, spec: RefSpec, value: Any) -> _Field:
        box = ReferenceBox(spec, self._describe)
        box.activated.connect(self._activate_box)
        box.value_changed.connect(self.highlights_changed)
        if spec.id_kind:
            # the parameter holds feature ids; the box shows them as references
            def write(v: Any) -> None:
                ids = [v] if isinstance(v, str) else [i for i in (v or []) if isinstance(i, str)]
                box.set_value([{"kind": spec.id_kind, "feature": i} for i in ids])

            def read() -> Any:
                ids = [r["feature"] for r in box.refs() if isinstance(r.get("feature"), str)]
                if not ids:
                    return _UNSET
                return ids if spec.multi else ids[0]

            if value is not _UNSET:
                write(value)
            return _Field(key, box, read, write)
        if value is not _UNSET:
            box.set_value(value)
        return _Field(
            key, box, lambda: _UNSET if box.value() is None else box.value(), box.set_value
        )

    def _member_field(self, key: str, value: Any) -> _Field:
        """Fields of 結構構件: the profile type, its sizes (follow the type) and the sketches of the groups."""
        if key == "profile_type":
            combo = QComboBox()
            for type_id, label in weldment_ui.profile_choices():
                combo.addItem(f"{label}（{type_id}）", type_id)
            if value is not _UNSET and combo.findData(value) < 0 and isinstance(value, str):
                combo.addItem(value, value)

            def write_type(v: Any) -> None:
                index = combo.findData(v)
                if index >= 0:
                    combo.setCurrentIndex(index)

            write_type("square_tube" if value is _UNSET else value)
            return _Field(key, combo, combo.currentData, write_type, default="square_tube")
        if key == "size":
            type_combo = self._fields["profile_type"].widget
            combo = QComboBox()
            combo.setEditable(True)

            def refill(keep: str | None = None) -> None:
                current = keep if keep is not None else combo.currentText()
                combo.blockSignals(True)
                combo.clear()
                type_id = type_combo.currentData() if isinstance(type_combo, QComboBox) else "square_tube"
                combo.addItems(weldment_ui.size_choices(str(type_id)))
                index = combo.findText(current)
                if index >= 0:
                    combo.setCurrentIndex(index)
                elif current:
                    combo.setEditText(current)
                combo.blockSignals(False)

            refill("40x40x3" if value is _UNSET else str(value))
            if isinstance(type_combo, QComboBox):
                type_combo.currentIndexChanged.connect(lambda *_: (refill(""), self._schedule_preview()))
            combo.currentTextChanged.connect(lambda *_: self._schedule_preview())

            def write_size(v: Any) -> None:
                refill(str(v))

            return _Field(key, combo, lambda: combo.currentText().strip() or _UNSET, write_size, default="40x40x3")
        spec = RefSpec(
            ("sketch",), multi=True, id_kind="sketch", hint="點選一或多個草圖（一般草圖或 3D 草圖）：每條線段放一根構件"
        )
        box = ReferenceBox(spec, self._describe)
        box.activated.connect(self._activate_box)
        box.value_changed.connect(self.highlights_changed)
        pool: dict[str, list[dict]] = {}

        def write_groups(v: Any) -> None:
            groups = [g for g in (v or []) if isinstance(g, dict) and isinstance(g.get("sketch"), str)]
            pool.clear()
            for g in groups:
                pool.setdefault(g["sketch"], []).append(dict(g))
            box.set_value([{"kind": "sketch", "feature": g["sketch"]} for g in groups])

        def read_groups() -> Any:
            ids = [r["feature"] for r in box.refs() if isinstance(r.get("feature"), str)]
            if not ids:
                return _UNSET
            spare = {k: list(v) for k, v in pool.items()}  # groups keep their options (entities, corner...) by sketch
            return [spare[i].pop(0) if spare.get(i) else {"sketch": i} for i in ids]

        if value is not _UNSET:
            write_groups(value)
        return _Field(key, box, read_groups, write_groups)

    def _pins_field(self, key: str, value: Any) -> _Field:
        """Pin names of a connection point: ``1, 2, 3`` (blank keeps the default single pin)."""
        edit = QLineEdit()
        edit.setPlaceholderText("例如 1, 2, 3, 4")

        def write(v: Any) -> None:
            edit.setText(", ".join(str(p) for p in v) if isinstance(v, list) else "")

        def read() -> Any:
            text = edit.text().replace("，", ",").strip()
            names = [n.strip() for n in text.replace(";", ",").split(",") if n.strip()]
            return names if names else _UNSET

        if value is not _UNSET:
            write(value)
        return _Field(key, edit, read, write)

    def _skip_field(self, type_name: str, key: str, value: Any) -> _Field:
        """Instances to leave out: ``i, j; i, j`` for a linear pattern, ``i, i`` for a circular one."""
        grid = type_name == "linear_pattern"
        edit = QLineEdit()
        edit.setPlaceholderText("例如 1,1; 2,0（方向 1 序號, 方向 2 序號）" if grid else "例如 2, 4（序號從 1 起，0 是原件）")

        def write(v: Any) -> None:
            if not isinstance(v, list):
                edit.setText("")
                return
            items = [", ".join(str(i) for i in item) if isinstance(item, (list, tuple)) else str(item) for item in v]
            edit.setText("; ".join(items) if grid else ", ".join(items))

        def read() -> Any:
            text = edit.text().replace("，", ",").replace("；", ";").strip()
            if not text:
                return _UNSET
            try:
                if grid:
                    return [[int(n) for n in chunk.replace(",", " ").split()] for chunk in text.split(";") if chunk.strip()]
                return [int(n) for n in text.replace(",", " ").replace(";", " ").split()]
            except ValueError:
                return [text]  # reported by the schema check

        if value is not _UNSET:
            write(value)
        return _Field(key, edit, read, write)

    def _number_list_field(
        self, key: str, value: Any, placeholder: str, size: int | None = None, units: "units_ui.FieldUnits | None" = None
    ) -> _Field:
        """A list of numbers typed as ``1, 2, 3`` (an item that is not a number, e.g. a parameter name, stays text).

        With ``units`` the numbers are lengths shown and typed in the document's unit (a ``2in`` suffix works too); the
        stored list stays in mm, and an untouched field gives back exactly what it was given.
        """
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        shown: list[Any] = []  # [stored list, its text]

        def write(v: Any) -> None:
            shown.clear()
            if not isinstance(v, list):
                edit.setText("")
                return
            if units is None:
                edit.setText(", ".join(_format_number(i) for i in v))
                return
            text = ", ".join(units.to_text(float(i)) if isinstance(i, (int, float)) and not isinstance(i, bool) else str(i) for i in v)
            shown.extend([v, text])
            edit.setText(text)

        def read() -> Any:
            text = edit.text().replace("，", ",").replace("；", ";").strip()
            if not text:
                return _UNSET
            if shown and edit.text() == shown[1]:
                return shown[0]
            items = [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]
            if units is None:
                parsed = [_parse_text(item) for item in items]
            else:
                parsed = [units.from_text(item) if units.from_text(item) is not None else _parse_text(item) for item in items]
            if size is not None and len(parsed) != size:
                return [text]  # reported by the schema check
            return parsed

        if value is not _UNSET:
            write(value)
        return _Field(key, edit, read, write)

    def _points3_field(self, key: str, value: Any, units: "units_ui.FieldUnits | None" = None) -> _Field:
        """Points typed as ``x, y, z; x, y, z`` (an unreadable item is passed on as text for the schema check)."""
        edit = QLineEdit()
        edit.setPlaceholderText(f"x, y, z; x, y, z …（曲面上的點，{units.unit_name if units else 'mm'}）")
        shown: list[Any] = []

        def number(c: Any) -> str:
            return units.to_text(float(c)) if units is not None else _format_number(c)

        def write(v: Any) -> None:
            shown.clear()
            if isinstance(v, list):
                text = "; ".join(", ".join(number(c) for c in p) for p in v if isinstance(p, list))
                edit.setText(text)
                shown.extend([v, text])
            else:
                edit.setText("")

        def read() -> Any:
            text = edit.text().replace("，", ",").replace("；", ";").strip()
            if not text:
                return _UNSET
            if units is not None and shown and edit.text() == shown[1]:
                return shown[0]
            points: list[Any] = []
            for chunk in text.split(";"):
                chunk = chunk.strip()
                if not chunk:
                    continue
                try:
                    parts = [float(p) if units is None else units.from_number(float(p)) for p in chunk.replace(",", " ").split()]
                except ValueError:
                    return [chunk]
                points.append(parts)
            return points if points else _UNSET

        if value is not _UNSET:
            write(value)
        return _Field(key, edit, read, write)

    def _points_field(self, key: str, value: Any, units: "units_ui.FieldUnits | None" = None) -> _Field:
        editor = PointsEdit(units=units)
        if value is not _UNSET:
            editor.set_value(value)
        editor.placement_toggled.connect(self.placement_changed)
        return _Field(key, editor, editor.value, editor.set_value)

    def _activate_box(self, box: ReferenceBox) -> None:
        if self._active_box is not None and self._active_box is not box:
            self._active_box.set_active(False)
        self._active_box = box
        box.set_active(True)
        self.highlights_changed.emit()
        # whatever is selected right now already counts
        self._on_selection_changed()

    def _fill_from_selection(self, *, first_only: bool = False) -> None:
        """New features start with the current selection in their first fitting boxes."""
        for key, field in self._fields.items():
            if key in self._hidden:
                continue
            if isinstance(field.widget, ReferenceBox) and field.widget.value() is None:
                self._take_selection(field.widget)
                if first_only:
                    break

    def _reference_for_pick(self, pick: Pick, box: ReferenceBox) -> dict | None:
        """The persistent reference ``pick`` stands for in ``box`` (None: it cannot become one)."""
        part = self.controller.part
        shape = self.controller.display_shape
        if part is None:
            return None
        try:
            ref = reference_from_pick(pick, shape)
            if "body" in box.spec.accepts and pick.kind == "face":
                ref = body_ui.body_ref_from_face_pick(pick, shape)  # a face stands for its body
            if "surface" in box.spec.accepts and pick.kind in ("face", "surface"):
                # a face of a surface body stands for that body; a solid's face stays a face where faces fit
                ref = ref if pick.kind == "surface" else surface_ui.surface_ref_from_face_pick(
                    pick, shape, ref, "face" in box.spec.accepts
                )
            if "feature" in box.spec.accepts and pick.kind == "face":
                # a face stands for the feature that made it (patterns repeat features)
                owner = feature_for_face(part, pick.index, shape, self.controller.edit_context)
                ref = {"kind": "feature", "feature": owner} if owner is not None else None
        except Exception:  # noqa: BLE001  (a pick that cannot become a reference is skipped)
            return None
        return ref

    def _take_selection(self, box: ReferenceBox) -> None:
        part = self.controller.part
        shape = self.controller.display_shape
        if self._selection is None or part is None:
            return
        found: list[dict] = []
        for pick in self._selection.items():
            ref = self._reference_for_pick(pick, box)
            if ref is not None and ref not in found:
                found.append(ref)
        box.accept(found)
        if box.spec.multi:
            self._reselect_boxes()
        elif self._type_name in AUTO_ACTIVATE_TYPES and box.value() is not None and found:
            self._advance_from(box)

    def _advance_from(self, box: ReferenceBox) -> None:
        """A single-reference box was filled: the next empty box becomes the active one."""
        boxes = [f.widget for key, f in self._fields.items() if isinstance(f.widget, ReferenceBox) and key not in self._hidden]
        later = boxes[boxes.index(box) + 1:]
        target = next((b for b in later if b.value() is None), None)
        if target is not None and self._selection is not None:
            self._selection.clear()
            self._activate_box(target)

    def _on_selection_changed(self) -> None:
        if self._active_box is not None and not self._reselecting:
            self._take_selection(self._active_box)

    def _reselect_boxes(self) -> None:
        """Keep everything the selection boxes hold highlighted (a plain click would replace it)."""
        part = self.controller.part
        shape = self.controller.display_shape
        if self._selection is None or part is None or shape is None:
            return
        picks: list[Pick] = []
        for field in self._fields.values():
            if not isinstance(field.widget, ReferenceBox) or not field.widget.spec.multi:
                continue
            for ref in field.widget.refs():
                pick = pick_for_reference(ref, shape)
                if pick is not None and pick not in picks:
                    picks.append(pick)
        if not picks:
            return
        self._reselecting = True
        try:
            self._selection.set(picks)
        finally:
            self._reselecting = False

    # -- live preview ---------------------------------------------------------------------------

    def _schedule_preview(self, *_args) -> None:  # type: ignore[no-untyped-def]
        self.highlights_changed.emit()  # e.g. another source sketch picked in a combo
        if self._mode != "idle" and self._type_name not in (None, "sketch"):
            if self.preview_runner is not None:
                self.preview_runner.invalidate()  # a preview still being built is out of date now
            self._preview_timer.start()

    def preview_request(self) -> tuple[str, dict, str | None] | None:
        """(type, parameters, feature id) of the form as it stands now; None when nothing can be previewed."""
        if self._mode == "idle" or self._type_name in (None, "sketch") or self._busy:
            return None
        params = {key: value for key, value in ((k, f.read()) for k, f in self._active_fields()) if value is not _UNSET}
        return self._type_name, params, self._feature_id

    def _preview_timer_fired(self) -> None:
        """A short delay after the last change: the runner builds the preview off the UI path (else right here)."""
        if self.preview_runner is None:
            self.refresh_preview()
            return
        request = self.preview_request()
        if request is not None:
            self.preview_runner.start(request)

    def refresh_preview(self) -> None:
        """Rebuild the preview now (normally a short delay after the last change)."""
        self._preview_timer.stop()
        request = self.preview_request()
        if request is None:
            return
        try:
            if self.preview_runner is not None:
                shape, message = self.preview_runner.run_now(request)
            else:
                shape, message = self.controller.preview_feature(*request)
        except Exception as exc:  # noqa: BLE001  (a preview must never break editing)
            shape, message = None, f"預覽失敗：{exc}"
        self.finish_preview(shape, message)

    def finish_preview(self, shape, message: str) -> None:  # type: ignore[no-untyped-def]
        """Show the outcome of a preview (``shape`` None and a message when the values do not build)."""
        if self._mode == "idle":
            return
        self.preview_error = message
        self.error_label.setText(f"預覽：{message}" if message else "")
        self.preview_changed.emit(shape)

    # -- what the selection boxes hold (Wave BB) -------------------------------------------------

    def highlight_entries(self) -> list[tuple[str, list[dict], bool]]:
        """(key, references, is the active box) of every selection box, in form order, plus the source sketch."""
        entries: list[tuple[str, list[dict], bool]] = []
        for key, field in self._fields.items():
            if key in self._hidden:
                continue
            widget = field.widget
            if isinstance(widget, ReferenceBox):
                entries.append((key, widget.refs(), widget is self._active_box))
            elif key == "sketch" and self._type_name not in (None, "sketch", "sketch3d"):
                value = field.read()
                if isinstance(value, str) and value:
                    entries.append((key, [{"kind": "sketch", "feature": value}], False))
        return entries

    def active_box_spec(self) -> RefSpec | None:
        """What the active selection box accepts (None: no box is active)."""
        return self._active_box.spec if self._active_box is not None and self._mode != "idle" else None

    def toggle_pick_in_active_box(self, pick: Pick) -> bool:
        """A click on something the active multi-box already holds takes it out again (like SolidWorks).

        True when the click was used for that; anything else is a normal selection click.
        """
        box = self._active_box
        if self._mode == "idle" or box is None or not box.spec.multi or self._selection is None:
            return False
        ref = self._reference_for_pick(pick, box)
        if ref is None or ref not in box.refs():
            return False
        box.set_value([r for r in box.refs() if r != ref])
        shape = self.controller.display_shape
        picks: list[Pick] = []
        for field in self._fields.values():
            if isinstance(field.widget, ReferenceBox) and field.widget.spec.multi:
                picks += [p for p in (pick_for_reference(r, shape) for r in field.widget.refs()) if p is not None]
        self._reselecting = True
        try:
            self._selection.set(picks)
        finally:
            self._reselecting = False
        return True

    # -- choices with side effects --------------------------------------------------------------

    def _on_choice_changed(self, key: str) -> None:
        self._update_visibility()
        if key == "fillet_type":
            self._sync_kind_combo()
        self._schedule_preview()
        if self._type_name == "hole" and key in ("size", "hole_type", "thread_size", "thread_series", "pipe_size"):
            self._apply_hole_size(only_empty=key == "hole_type")

    def _apply_hole_size(self, *, only_empty: bool = False) -> None:
        """Fill the diameters from the chosen screw size (the user can still overwrite them)."""
        hole_type = self._fields["hole_type"].read()
        if hole_type in ("tapped", "pipe_tapped"):
            self._apply_tap_drill(str(hole_type))
            return
        size = HOLE_SIZES.get(self._fields["size"].read())
        if size is None:
            return
        for key, value in (
            ("diameter", size.clearance),
            ("cbore_diameter", size.cbore_diameter),
            ("cbore_depth", size.cbore_depth),
            ("csk_diameter", size.csk_diameter),
        ):
            field = self._fields.get(key)
            if field is None or (only_empty and field.read() is not _UNSET):
                continue
            field.write(value)

    def _apply_tap_drill(self, hole_type: str) -> None:
        """A tapped hole drills the tap drill diameter of its thread (M6 -> Ø5); a size is picked when none is yet."""
        sizes = {"tapped": ("thread_size", "M6"), "pipe_tapped": ("pipe_size", "Rc1/4")}
        key, default = sizes[hole_type]
        field = self._fields.get(key)
        if field is not None and field.read() is _UNSET:
            field.write(default)
        values = {name: f.read() for name, f in self._fields.items() if name in ("thread_size", "thread_series", "pipe_size")}
        values["hole_type"] = hole_type
        drill = thread_ui.tap_drill_for({k: v for k, v in values.items() if v is not _UNSET})
        diameter = self._fields.get("diameter")
        if drill is not None and diameter is not None:
            diameter.write(drill)

    # -- hole placement ------------------------------------------------------------------------------

    def stop_placement(self) -> None:
        """Leave the click-to-place mode of the hole form."""
        field = self._fields.get("points")
        if field is not None and isinstance(field.widget, PointsEdit):
            field.widget.place_button.setChecked(False)

    def place_hole_point(self, face_index: int, point: tuple[float, float, float]) -> bool:
        """A click on face ``face_index`` at ``point`` while placing holes; True when a point was added."""
        part = self.controller.part
        field = self._fields.get("points")
        shape = self.controller.display_shape
        if part is None or shape is None or field is None or not isinstance(field.widget, PointsEdit):
            return False
        face_box = self.reference_box("face")
        try:
            if face_box.value() is None:
                face_box.set_value(reference_from_pick(Pick("face", face_index), shape))
            ref = face_box.value()
            picked = kernel_refs.resolve_face_reference(shape, ref.get("selector"))
            if picked != face_index:
                self.error_label.setText("請點在所選的面上（或先清除「孔所在的平面」）")
                return False
            if shape.Faces()[face_index].geomType() != "PLANE":
                # a curved face takes world positions; the build projects them onto the surface
                field.widget.append(*point)
                self.error_label.setText("")
                return True
            frame = kernel_refs.face_plane_frame(shape, face_index)
        except Exception as exc:  # noqa: BLE001  (a stale reference)
            self.error_label.setText(f"無法在這個面上放置孔：{exc}")
            return False
        delta = [point[i] - frame.origin[i] for i in range(3)]
        u = sum(delta[i] * frame.x_dir[i] for i in range(3))
        v = sum(delta[i] * frame.y_dir[i] for i in range(3))
        field.widget.append(u, v)
        self.error_label.setText("")
        return True

    @staticmethod
    def _summary_field(key: str, text: str) -> _Field:
        label = QLabel(text)
        label.setWordWrap(True)
        return _Field(key, label, lambda: _UNSET, lambda _v: None, summary=True)

    def _enum_field(self, key: str, choices: list, value: Any, default: Any) -> _Field:
        combo = QComboBox()
        labels = TYPE_VALUE_LABELS.get((self._type_name, key)) or VALUE_LABELS.get(key, {})
        optional = default is _UNSET and key not in self._required
        if optional:
            combo.addItem("（不指定）", _UNSET)
        for choice in choices:
            combo.addItem(labels.get(choice, str(choice)), choice)

        def write(v: Any) -> None:
            index = combo.findData(v)
            if index >= 0:
                combo.setCurrentIndex(index)

        initial = default if value is _UNSET else value
        if initial is not _UNSET:
            write(initial)
        combo.currentIndexChanged.connect(lambda *_: self._on_choice_changed(key))
        return _Field(key, combo, combo.currentData, write, default=default)

    def _bool_field(self, key: str, value: Any, default: Any) -> _Field:
        box = QCheckBox()
        initial = default if value is _UNSET else value
        box.setChecked(bool(initial) if initial is not _UNSET else False)
        box.toggled.connect(lambda *_: self._on_choice_changed(key))
        return _Field(key, box, box.isChecked, lambda v: box.setChecked(bool(v)),
                      default=False if default is _UNSET else default)

    def _reference_field(self, key: str, current: str) -> _Field:
        """Combo of the sketch features of the part (shows names, stores ids)."""
        combo = QComboBox()
        part = self.controller.part
        ids = []
        if part is not None:
            for feature in part.features:
                if feature.type == "sketch":
                    combo.addItem(feature.name, feature.id)
                    ids.append(feature.id)
        if current and current not in ids:
            combo.addItem(f"{current}（無效）", current)
        combo.setCurrentIndex(max(0, combo.findData(current)) if current else -1)

        def write(v: Any) -> None:
            combo.setCurrentIndex(combo.findData(v))

        return _Field(key, combo, lambda: combo.currentData() if combo.currentIndex() >= 0 else _UNSET, write)

    def _set_visible(self, key: str, visible: bool) -> None:
        field = self._fields.get(key)
        if field is None:
            return
        if visible:
            self._hidden.discard(key)
        else:
            self._hidden.add(key)
        self._form.setRowVisible(field.widget, visible)

    def _update_visibility(self) -> None:
        mode_field = self._fields.get("mode")
        by_mode = MODE_FIELDS.get(self._type_name or "")
        if mode_field is not None and by_mode is not None and mode_field.read() in by_mode:
            needed_keys = by_mode[mode_field.read()]
            for key in set().union(*by_mode.values()):
                self._set_visible(key, key in needed_keys)
        for controller, shown_by_value in CONDITIONAL_FIELDS.get(self._type_name or "", []):
            field = self._fields.get(controller)
            if field is None:
                continue
            value = field.read()
            shown = shown_by_value.get(value, set())
            for key in set().union(*shown_by_value.values()):
                self._set_visible(key, key in shown)

    # -- reading the form -------------------------------------------------------------------

    def _active_fields(self):  # type: ignore[no-untyped-def]
        for key, field in self._fields.items():
            if key == "__name__" or field.summary or key in self._hidden:
                continue
            yield key, field

    def _name_text(self) -> str:
        return self._fields["__name__"].widget.text().strip()  # type: ignore[attr-defined]

    def _add_payload(self) -> dict:
        params = {}
        for key, field in self._active_fields():
            value = field.read()
            if value is not _UNSET:
                params[key] = value
        payload: dict = {"part_id": self.controller.part_id, "type": self._type_name, "params": params}
        if self._name_text():
            payload["name"] = self._name_text()
        return payload

    def _edit_payload(self) -> dict | None:
        """feature_edit parameters holding only what the form changed; None when nothing did."""
        changed: dict = {}
        for key, field in self._active_fields():
            value = field.read()
            if value is _UNSET:
                if key in self._original:
                    changed[key] = None
            elif key in self._original:
                if value != self._original[key]:
                    changed[key] = value
            elif value != field.default:
                changed[key] = value
        payload: dict = {"part_id": self.controller.part_id, "feature_id": self._feature_id}
        if changed:
            payload["params"] = changed
        if self._name_text() and self._name_text() != self._original_name:
            payload["name"] = self._name_text()
        return payload if len(payload) > 2 else None

    # -- events -----------------------------------------------------------------------------

    def _on_edit_sketch(self) -> None:
        if self._feature_id is not None:
            self.edit_sketch_requested.emit(self._feature_id)

    def _on_document_changed(self) -> None:
        if self._busy or self._mode != "edit" or self._feature_id is None:
            return
        part = self.controller.part
        if part is None or all(f.id != self._feature_id for f in part.features):
            self.clear()
        else:
            self.edit_feature(self._feature_id)


def _text_field(key: str, edit: QLineEdit, units: "units_ui.FieldUnits | None" = None) -> _Field:
    """A line edit for a number or expression; with ``units`` the text is in the document's unit, the value stays mm / degrees."""
    stored: list[Any] = []  # (stored value, the text shown for it): an unedited field gives back exactly what it was given

    def read() -> Any:
        if key == "__name__":
            return edit.text()
        value = _parse_text(edit.text())
        if units is None or value is _UNSET:
            return value
        if stored and edit.text() == stored[1]:
            return stored[0]
        if isinstance(value, str):
            converted = units.from_text(value)
            return value if converted is None else converted
        return units.from_number(value)

    def write(value: Any) -> None:
        stored.clear()
        if units is not None and isinstance(value, (int, float)) and not isinstance(value, bool):
            text = units.to_text(float(value))
            stored.extend([value, text])
            edit.setText(text)
            return
        edit.setText("" if value is None or value is _UNSET else _format_number(value))

    return _Field(key, edit, read, write)
