"""Assembly data model: components, mates and motors, stored as plain JSON in the Document.

``Document.assembly_data`` holds the dict form (so undo snapshots and files need nothing special);
:class:`Assembly` is the typed view the commands and the solver glue work on.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from shincad.assembly import poses as P
from shincad.assembly.keyframes import PROFILES, MotionTimeline
from shincad.assembly.routing_model import Routing

__all__ = [
    "Assembly",
    "AsmFeature",
    "ASM_FEATURE_TYPES",
    "Component",
    "ComponentPattern",
    "Curve",
    "PATTERN_KINDS",
    "EXPLODE_AXES",
    "ExplodeStep",
    "ExplodeView",
    "FEATURE_KINDS",
    "MATE_LABELS",
    "MATE_TYPES",
    "LIMIT_TYPES",
    "ref_count_range",
    "Mate",
    "MateRef",
    "Motor",
    "REF_KINDS",
    "empty_assembly_data",
    "get_assembly",
    "set_assembly",
]

#: Mate types in the order the PropertyManager lists them, and their zh-TW names (SolidWorks terms).
MATE_TYPES = (
    "coincident", "parallel", "perpendicular", "tangent", "concentric", "distance", "angle", "lock",
    "width", "symmetric", "path", "gear", "rack_pinion", "screw",
)
#: 距離／角度 mates can carry a minimum / maximum (SolidWorks 「限制距離」「限制角度」).
LIMIT_TYPES = ("distance", "angle")
MATE_LABELS = {
    "coincident": "重合",
    "parallel": "平行",
    "perpendicular": "垂直",
    "tangent": "相切",
    "concentric": "同軸心",
    "distance": "距離",
    "angle": "角度",
    "lock": "鎖定",
    "width": "寬度",
    "symmetric": "對稱",
    "path": "路徑",
    "gear": "齒輪",
    "rack_pinion": "齒條與小齒輪",
    "screw": "螺旋",
}


def ref_count_range(mate_type: str) -> tuple[int, int]:
    """How many references a mate takes: (min, max). 寬度 = 2 slot faces + 2 tab faces, 對稱 = 2 entities + a plane,
    路徑 = a point and one or more edges, everything else two."""
    if mate_type == "width":
        return 4, 4
    if mate_type == "symmetric":
        return 3, 3
    if mate_type == "path":
        return 2, 12
    return 2, 2
#: What a mate reference can point at: topology of a component's part, its datum planes/origin,
#: the whole component (lock) -- ``component`` None means the assembly's own origin and planes.
REF_KINDS = ("face", "edge", "vertex", "plane", "origin", "component", "ref_plane", "ref_axis", "curve")
#: ``ref_plane`` / ``ref_axis``: the reference geometry features (基準面 / 基準軸) of a component's part.
FEATURE_KINDS = ("ref_plane", "ref_axis")
PLANE_NAMES = ("top", "front", "right")
EXPLODE_AXES = ("x", "y", "z")


def _identity() -> list[list[float]]:
    return P.to_list(P.identity())


@dataclass
class Component:
    id: str
    name: str
    #: Absolute path of the part file (``.shcad``); the file stores ``rel_path`` as well.
    part_path: str
    transform: list[list[float]] = field(default_factory=_identity)
    fixed: bool = False
    suppressed: bool = False
    rel_path: str = ""
    #: Part configuration (組態) of the part file this component uses; empty = the configuration saved as active.
    config: str = ""
    #: Subassembly components only: 彈性 -- its internal mates are solved in this assembly, so its parts can move.
    flexible: bool = False
    #: Flexible subassemblies: where the parts inside are, relative to this component (key = id path below it).
    sub_poses: dict[str, list[list[float]]] = field(default_factory=dict)
    #: Id of the 零組件複製排列 / 鏡射 that places this instance (its pose follows the seed, the solver leaves it alone).
    derived: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "part_path": self.part_path,
            "transform": copy.deepcopy(self.transform),
            "fixed": self.fixed,
            "suppressed": self.suppressed,
        }
        if self.rel_path:
            data["rel_path"] = self.rel_path
        if self.config:
            data["config"] = self.config
        if self.flexible:
            data["flexible"] = True
        if self.sub_poses:
            data["sub_poses"] = copy.deepcopy(self.sub_poses)
        if self.derived:
            data["derived"] = self.derived
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Component":
        if not isinstance(d, dict):
            raise ValueError("零組件記錄必須是物件")
        for key in ("id", "name"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"零組件記錄缺少有效的 {key!r}")
        path = d.get("part_path", "")
        if not isinstance(path, str):
            raise ValueError("零組件的 part_path 必須是字串")
        transform = d.get("transform", _identity())
        P.from_list(transform)  # validates
        return cls(
            id=d["id"],
            name=d["name"],
            part_path=path,
            transform=copy.deepcopy(transform),
            fixed=bool(d.get("fixed", False)),
            suppressed=bool(d.get("suppressed", False)),
            rel_path=str(d.get("rel_path", "") or ""),
            config=str(d.get("config", "") or ""),
            flexible=bool(d.get("flexible", False)),
            sub_poses=_sub_poses_of(d.get("sub_poses")),
            derived=str(d.get("derived", "") or ""),
        )


def _sub_poses_of(raw: Any) -> dict[str, list[list[float]]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[list[float]]] = {}
    for key, value in raw.items():
        P.from_list(value)  # validates
        out[str(key)] = copy.deepcopy(value)
    return out


@dataclass
class MateRef:
    """One picked entity of a mate.

    ``face``/``edge``/``vertex``: ``selector`` is a persistent reference spec on the component's
    part (see ``kernel.references``). ``plane``: ``name`` is top/front/right. ``origin`` and
    ``component`` need nothing more. ``component`` None = the assembly's own origin / planes.
    ``ref_plane``/``ref_axis``: ``feature`` is the id of the part's reference geometry feature
    (``name`` then only caches its display name). ``curve``: ``name`` is the id of one of the assembly's own 3D
    curves (``Assembly.curves``), fixed in the world (only the 路徑 mate uses it).
    """

    kind: str
    component: str | None = None
    selector: dict[str, Any] | None = None
    name: str = ""
    feature: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind, "component": self.component}
        if self.selector is not None:
            data["selector"] = copy.deepcopy(self.selector)
        if self.name:
            data["name"] = self.name
        if self.feature:
            data["feature"] = self.feature
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "MateRef":
        if not isinstance(d, dict):
            raise ValueError("結合參考必須是物件")
        kind = d.get("kind")
        if kind not in REF_KINDS:
            raise ValueError(f"結合參考的種類 {kind!r} 不正確（可用：{'、'.join(REF_KINDS)}）")
        component = d.get("component")
        if component is not None and not isinstance(component, str):
            raise ValueError("結合參考的 component 必須是字串或 null")
        selector = d.get("selector")
        if selector is not None and not isinstance(selector, dict):
            raise ValueError("結合參考的 selector 必須是物件")
        name = d.get("name", "") or ""
        if kind == "curve" and (component is not None or not name):
            raise ValueError("曲線參考需要組合件曲線的 id（name），且不屬於任何零組件")
        if kind == "plane" and name not in PLANE_NAMES:
            raise ValueError(f"基準面名稱 {name!r} 不正確（可用：top、front、right）")
        if kind in ("face", "edge", "vertex") and selector is None:
            raise ValueError(f"{kind} 參考需要 selector")
        if kind in ("face", "edge", "vertex", "origin", "component") and component is None and kind != "origin":
            raise ValueError(f"{kind} 參考需要指定零組件")
        feature = d.get("feature", "") or ""
        if kind in FEATURE_KINDS:
            if component is None:
                raise ValueError(f"{kind} 參考需要指定零組件")
            if not isinstance(feature, str) or not feature:
                raise ValueError(f"{kind} 參考需要 feature（零件裡基準面／基準軸特徵的 id）")
        return cls(kind=kind, component=component, selector=copy.deepcopy(selector), name=name, feature=feature)

    def components(self) -> set[str]:
        return {self.component} if self.component else set()


@dataclass
class Mate:
    id: str
    type: str
    name: str
    refs: list[MateRef]
    #: True: same direction; False: opposite (resolved when the mate was made).
    aligned: bool = True
    #: mm for distance, degrees for angle.
    value: float = 0.0
    flip: bool = False
    suppressed: bool = False
    #: lock only: pose of the second component in the frame of the first (captured when made).
    relative: list[list[float]] | None = None
    #: angle only: the axis the angle is signed about, in the frame of the first reference's component
    #: (world when it has none). ``None`` = unsigned angle (files from before the signed angle mate).
    ref_dir: list[float] | None = None
    #: gear / rack_pinion / screw: what the coupling captured when the mate was made (world axes, sign, phase).
    data: dict[str, Any] | None = None
    #: distance / angle only: the 範圍 limits (``None`` = no limit on that side). Both ``None`` = an exact value.
    limit_min: float | None = None
    limit_max: float | None = None

    @property
    def limited(self) -> bool:
        return self.limit_min is not None or self.limit_max is not None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "type": self.type,
            "name": self.name,
            "refs": [r.to_dict() for r in self.refs],
            "aligned": self.aligned,
            "value": self.value,
            "flip": self.flip,
            "suppressed": self.suppressed,
        }
        if self.relative is not None:
            data["relative"] = copy.deepcopy(self.relative)
        if self.ref_dir is not None:
            data["ref_dir"] = list(self.ref_dir)
        if self.data is not None:
            data["data"] = copy.deepcopy(self.data)
        if self.limit_min is not None:
            data["limit_min"] = self.limit_min
        if self.limit_max is not None:
            data["limit_max"] = self.limit_max
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Mate":
        if not isinstance(d, dict):
            raise ValueError("結合記錄必須是物件")
        for key in ("id", "name"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"結合記錄缺少有效的 {key!r}")
        if d.get("type") not in MATE_TYPES:
            raise ValueError(f"結合類型 {d.get('type')!r} 不正確（可用：{'、'.join(MATE_TYPES)}）")
        refs = d.get("refs")
        low, high = ref_count_range(d["type"])
        if not isinstance(refs, list) or not low <= len(refs) <= high:
            raise ValueError("結合需要兩個參考" if low == high == 2 else f"「{MATE_LABELS[d['type']]}」結合需要 {low}{'' if low == high else f'～{high}'} 個參考")
        relative = d.get("relative")
        if relative is not None:
            P.from_list(relative)
        ref_dir = d.get("ref_dir")
        if ref_dir is not None:
            if not isinstance(ref_dir, list) or len(ref_dir) != 3 or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) for v in ref_dir
            ):
                raise ValueError("結合的 ref_dir 必須是三個數字")
            ref_dir = [float(v) for v in ref_dir]
        return cls(
            id=d["id"],
            type=d["type"],
            name=d["name"],
            refs=[MateRef.from_dict(r) for r in refs],
            aligned=bool(d.get("aligned", True)),
            value=float(d.get("value", 0.0)),
            flip=bool(d.get("flip", False)),
            suppressed=bool(d.get("suppressed", False)),
            relative=copy.deepcopy(relative),
            ref_dir=ref_dir,
            data=copy.deepcopy(d["data"]) if isinstance(d.get("data"), dict) else None,
            limit_min=None if d.get("limit_min") is None else float(d["limit_min"]),
            limit_max=None if d.get("limit_max") is None else float(d["limit_max"]),
        )

    def components(self) -> set[str]:
        found: set[str] = set()
        for ref in self.refs:
            found |= ref.components()
        return found


@dataclass
class Motor:
    """A rotary motor: turns ``axis`` (a cylindrical face or circular edge of its component)."""

    id: str
    name: str
    axis: MateRef
    #: degrees per second
    speed: float = 60.0
    #: angle range in degrees (mm for a linear motor); the animation runs start -> end (and stops, or loops)
    start: float = 0.0
    end: float = 360.0
    #: "rotary" (speed in degrees/s about the axis) or "linear" (speed in mm/s along the axis)
    kind: str = "rotary"
    #: how the distance is covered in time: see ``keyframes.PROFILES``
    profile: str = "constant"

    @property
    def component(self) -> str:
        assert self.axis.component is not None
        return self.axis.component

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "axis": self.axis.to_dict(),
            "speed": self.speed,
            "start": self.start,
            "end": self.end,
        }
        if self.kind != "rotary":
            data["kind"] = self.kind
        if self.profile != "constant":
            data["profile"] = self.profile
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Motor":
        if not isinstance(d, dict):
            raise ValueError("馬達記錄必須是物件")
        for key in ("id", "name"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"馬達記錄缺少有效的 {key!r}")
        axis = MateRef.from_dict(d.get("axis"))
        if axis.component is None:
            raise ValueError("馬達的旋轉軸必須屬於某個零組件")
        return cls(
            id=d["id"],
            name=d["name"],
            axis=axis,
            speed=float(d.get("speed", 60.0)),
            start=float(d.get("start", 0.0)),
            end=float(d.get("end", 360.0)),
            kind=_choice(d.get("kind", "rotary"), ("rotary", "linear"), "馬達種類"),
            profile=_choice(d.get("profile", "constant"), tuple(PROFILES), "馬達速度曲線"),
        )


def _choice(value: Any, allowed: tuple[str, ...], what: str) -> str:
    if value not in allowed:
        raise ValueError(f"{what}必須是 {'、'.join(allowed)} 之一，收到 {value!r}")
    return value


def _check_direction(direction: Any) -> dict[str, Any]:
    """A step direction: ``{"axis": "x"|"y"|"z"}``, ``{"vector": [x, y, z]}`` or ``{"ref": <MateRef>}``."""
    if not isinstance(direction, dict):
        raise ValueError("爆炸方向必須是物件")
    if "axis" in direction:
        if direction["axis"] not in EXPLODE_AXES:
            raise ValueError(f"爆炸方向的軸 {direction['axis']!r} 不正確（可用：x、y、z）")
        return {"axis": direction["axis"]}
    if "vector" in direction:
        vector = direction["vector"]
        if not isinstance(vector, (list, tuple)) or len(vector) != 3:
            raise ValueError("爆炸方向 vector 必須是 3 個數字")
        values = [float(v) for v in vector]
        if sum(v * v for v in values) < 1e-18:
            raise ValueError("爆炸方向 vector 不可為零向量")
        return {"vector": values}
    if "ref" in direction:
        return {"ref": MateRef.from_dict(direction["ref"]).to_dict()}
    raise ValueError("爆炸方向需要 axis、vector 或 ref 其中之一")


@dataclass
class ExplodeStep:
    """One 爆炸步驟: the components move ``distance`` mm along ``direction`` (display only, after the mates)."""

    id: str
    name: str
    components: list[str]
    direction: dict[str, Any]
    distance: float = 50.0
    reverse: bool = False
    #: Several components: spread them ``spacing`` mm further apart each, in order along the direction.
    auto_space: bool = False
    spacing: float = 20.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "components": list(self.components),
            "direction": copy.deepcopy(self.direction),
            "distance": self.distance,
            "reverse": self.reverse,
            "auto_space": self.auto_space,
            "spacing": self.spacing,
        }

    @classmethod
    def from_dict(cls, d: Any) -> "ExplodeStep":
        if not isinstance(d, dict):
            raise ValueError("爆炸步驟必須是物件")
        for key in ("id", "name"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"爆炸步驟缺少有效的 {key!r}")
        components = d.get("components")
        if not isinstance(components, list) or not components or not all(isinstance(c, str) for c in components):
            raise ValueError("爆炸步驟需要至少一個零組件")
        return cls(
            id=d["id"],
            name=d["name"],
            components=list(components),
            direction=_check_direction(d.get("direction")),
            distance=float(d.get("distance", 50.0)),
            reverse=bool(d.get("reverse", False)),
            auto_space=bool(d.get("auto_space", False)),
            spacing=float(d.get("spacing", 20.0)),
        )


@dataclass
class ExplodeView:
    """The 爆炸視圖: ordered steps and whether the assembly is shown exploded. Empty = not stored."""

    steps: list[ExplodeStep] = field(default_factory=list)
    active: bool = True

    def is_empty(self) -> bool:
        return not self.steps

    def step(self, step_id: str) -> ExplodeStep:
        for s in self.steps:
            if s.id == step_id:
                return s
        raise KeyError(f"找不到爆炸步驟 '{step_id}'")

    def to_dict(self) -> dict[str, Any]:
        return {"steps": [s.to_dict() for s in self.steps], "active": self.active}

    @classmethod
    def from_dict(cls, d: Any) -> "ExplodeView":
        if d is None:
            return cls()
        if not isinstance(d, dict) or not isinstance(d.get("steps", []), list):
            raise ValueError("爆炸視圖記錄不正確")
        return cls(steps=[ExplodeStep.from_dict(s) for s in d.get("steps", [])], active=bool(d.get("active", True)))


@dataclass
class Curve:
    """A 3D curve of the assembly itself (組合件的 3D 曲線), a polyline in world coordinates: a path for 路徑 mates."""

    id: str
    name: str
    points: list[list[float]]
    closed: bool = False

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "name": self.name, "points": [list(p) for p in self.points]}
        if self.closed:
            data["closed"] = True
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Curve":
        if not isinstance(d, dict):
            raise ValueError("曲線記錄必須是物件")
        for key in ("id", "name"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"曲線記錄缺少有效的 {key!r}")
        points = d.get("points")
        if not isinstance(points, list) or len(points) < 2:
            raise ValueError("曲線至少需要兩個點")
        clean = []
        for p in points:
            if not isinstance(p, (list, tuple)) or len(p) != 3 or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) for v in p
            ):
                raise ValueError("曲線的每個點必須是三個數字")
            clean.append([float(v) for v in p])
        return cls(d["id"], d["name"], clean, bool(d.get("closed", False)))

    def polyline(self) -> list[list[float]]:
        return self.points + [self.points[0]] if self.closed else list(self.points)

#: 組合件特徵: 除料 (cut) and 孔 (simple hole) that exist only in the assembly, not in the parts.
ASM_FEATURE_TYPES = ("cut", "hole")
#: 零組件複製排列: linear, circular, 特徵驅動 (follows the holes of a part), 鏡射 (mirror).
PATTERN_KINDS = ("linear", "circular", "feature", "mirror")


@dataclass
class AsmFeature:
    """An assembly cut or hole: one tool solid that is subtracted from the ``components`` it passes through.

    ``params`` (see ``asm_features``): ``plane`` (a datum plane name + offset, or a planar face of a component),
    ``center`` (a point on the profile, in that component's coordinates or the world's), ``profile``,
    ``depth`` (None = through all), ``reverse``, ``both``.
    """

    id: str
    type: str
    name: str
    components: list[str]
    params: dict[str, Any]
    suppressed: bool = False
    #: 傳播到零件: the cut was also written into the part files of these components (it is then not applied again here).
    propagated: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id, "type": self.type, "name": self.name, "components": list(self.components),
            "params": copy.deepcopy(self.params), "suppressed": self.suppressed,
        }
        if self.propagated:
            data["propagated"] = list(self.propagated)
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "AsmFeature":
        if not isinstance(d, dict):
            raise ValueError("組合件特徵記錄必須是物件")
        for key in ("id", "name"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"組合件特徵記錄缺少有效的 {key!r}")
        if d.get("type") not in ASM_FEATURE_TYPES:
            raise ValueError(f"組合件特徵的類型 {d.get('type')!r} 不正確（可用：{'、'.join(ASM_FEATURE_TYPES)}）")
        components = d.get("components", [])
        if not isinstance(components, list) or not all(isinstance(c, str) for c in components):
            raise ValueError("組合件特徵的 components 必須是字串清單")
        params = d.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("組合件特徵的 params 必須是物件")
        propagated = d.get("propagated", [])
        return cls(
            d["id"], d["type"], d["name"], list(components), copy.deepcopy(params), bool(d.get("suppressed", False)),
            [str(c) for c in propagated] if isinstance(propagated, list) else [],
        )


@dataclass
class ComponentPattern:
    """A 零組件複製排列 or 鏡射 of one seed component; the instances are components whose pose follows the seed."""

    id: str
    kind: str
    name: str
    seed: str
    instances: list[str]
    params: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "kind": self.kind, "name": self.name, "seed": self.seed,
            "instances": list(self.instances), "params": copy.deepcopy(self.params),
        }

    @classmethod
    def from_dict(cls, d: Any) -> "ComponentPattern":
        if not isinstance(d, dict):
            raise ValueError("零組件排列記錄必須是物件")
        for key in ("id", "name", "seed"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"零組件排列記錄缺少有效的 {key!r}")
        if d.get("kind") not in PATTERN_KINDS:
            raise ValueError(f"零組件排列的種類 {d.get('kind')!r} 不正確（可用：{'、'.join(PATTERN_KINDS)}）")
        instances = d.get("instances", [])
        if not isinstance(instances, list) or not all(isinstance(c, str) for c in instances):
            raise ValueError("零組件排列的 instances 必須是字串清單")
        params = d.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("零組件排列的 params 必須是物件")
        return cls(d["id"], d["kind"], d["name"], d["seed"], list(instances), copy.deepcopy(params))


@dataclass
class Assembly:
    components: list[Component] = field(default_factory=list)
    mates: list[Mate] = field(default_factory=list)
    motors: list[Motor] = field(default_factory=list)
    #: Electrical routes and wires (see ``routing_model``); empty for a mechanical-only assembly.
    routing: Routing = field(default_factory=Routing)
    #: Display-only explosion steps (stored only when there are steps).
    explode: ExplodeView = field(default_factory=ExplodeView)
    #: The assembly's own 3D curves (stored only when there are some).
    curves: list[Curve] = field(default_factory=list)
    #: 組合件特徵 (除料、孔); stored only when there are some.
    features: list[AsmFeature] = field(default_factory=list)
    #: 零組件複製排列 and 鏡射; stored only when there are some.
    patterns: list[ComponentPattern] = field(default_factory=list)
    #: 組態 of the assembly itself (see ``asm_configs``): raw dict, stored only when the assembly has more than one.
    configs: dict[str, Any] = field(default_factory=dict)
    #: 顯示狀態 (see ``asm_configs``): raw dict, stored only when the assembly has more than the default one.
    display_states: dict[str, Any] = field(default_factory=dict)
    #: 動作研究 keyframes (stored only when there are some); see ``assembly/keyframes.py``.
    timeline: MotionTimeline = field(default_factory=MotionTimeline)
    #: SpeedPak of this assembly when it is used as a subassembly (see ``speedpak``): raw dict, stored only when built.
    speedpak: dict[str, Any] = field(default_factory=dict)
    #: Revision tokens of the part files the assembly's commands rewrote (see ``filesnap``); what makes their undo work.
    file_revs: dict[str, str] = field(default_factory=dict)

    def feature(self, feature_id: str) -> AsmFeature:
        for f in self.features:
            if f.id == feature_id:
                return f
        raise KeyError(f"找不到組合件特徵 '{feature_id}'")

    def pattern(self, pattern_id: str) -> ComponentPattern:
        for p in self.patterns:
            if p.id == pattern_id:
                return p
        raise KeyError(f"找不到零組件排列 '{pattern_id}'")

    def curve(self, curve_id: str) -> Curve:
        for c in self.curves:
            if c.id == curve_id:
                return c
        raise KeyError(f"找不到組合件曲線 '{curve_id}'")

    def component(self, component_id: str) -> Component:
        for c in self.components:
            if c.id == component_id:
                return c
        raise KeyError(f"找不到零組件 '{component_id}'")

    def mate(self, mate_id: str) -> Mate:
        for m in self.mates:
            if m.id == mate_id:
                return m
        raise KeyError(f"找不到結合 '{mate_id}'")

    def motor(self, motor_id: str) -> Motor:
        for m in self.motors:
            if m.id == motor_id:
                return m
        raise KeyError(f"找不到馬達 '{motor_id}'")

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "components": [c.to_dict() for c in self.components],
            "mates": [m.to_dict() for m in self.mates],
            "motors": [m.to_dict() for m in self.motors],
        }
        if not self.routing.is_empty() or self.routing.extra_pct:
            data.update(self.routing.to_dict())
        if not self.explode.is_empty():
            data["explode"] = self.explode.to_dict()
        if self.curves:
            data["curves"] = [c.to_dict() for c in self.curves]
        if self.features:
            data["features"] = [f.to_dict() for f in self.features]
        if self.patterns:
            data["patterns"] = [p.to_dict() for p in self.patterns]
        if self.configs:
            data["configs"] = copy.deepcopy(self.configs)
        if self.display_states:
            data["display_states"] = copy.deepcopy(self.display_states)
        if not self.timeline.is_empty():
            data["motion"] = self.timeline.to_dict()
        if self.speedpak:
            data["speedpak"] = copy.deepcopy(self.speedpak)
        if self.file_revs:
            data["file_revs"] = dict(self.file_revs)
        return data

    @classmethod
    def from_dict(cls, d: Any) -> "Assembly":
        if not isinstance(d, dict):
            raise ValueError("組合件記錄必須是物件")
        out = cls()
        for key, parser, target in (
            ("components", Component.from_dict, out.components),
            ("mates", Mate.from_dict, out.mates),
            ("motors", Motor.from_dict, out.motors),
        ):
            raw = d.get(key, [])
            if not isinstance(raw, list):
                raise ValueError(f"組合件的 {key} 必須是清單")
            target.extend(parser(item) for item in raw)
        out.routing = Routing.from_assembly_dict(d)
        out.explode = ExplodeView.from_dict(d.get("explode"))
        raw_curves = d.get("curves", [])
        if not isinstance(raw_curves, list):
            raise ValueError("組合件的 curves 必須是清單")
        out.curves = [Curve.from_dict(c) for c in raw_curves]
        for key, parser, target in (
            ("features", AsmFeature.from_dict, out.features),
            ("patterns", ComponentPattern.from_dict, out.patterns),
        ):
            raw = d.get(key, [])
            if not isinstance(raw, list):
                raise ValueError(f"組合件的 {key} 必須是清單")
            target.extend(parser(item) for item in raw)
        for key in ("configs", "display_states"):
            raw = d.get(key, {})
            if not isinstance(raw, dict):
                raise ValueError(f"組合件的 {key} 必須是物件")
            setattr(out, key, copy.deepcopy(raw))
        out.timeline = MotionTimeline.from_dict(d.get("motion"))
        for key in ("speedpak", "file_revs"):
            raw = d.get(key, {})
            if not isinstance(raw, dict):
                raise ValueError(f"組合件的 {key} 必須是物件")
            setattr(out, key, copy.deepcopy(raw))
        ids = [
            x.id
            for x in (
                *out.components, *out.mates, *out.motors, *out.routing.routes, *out.routing.wires,
                *out.explode.steps, *out.curves, *out.features, *out.patterns,
            )
        ]
        if len(ids) != len(set(ids)):
            raise ValueError("組合件內有重複的 id")
        return out


def empty_assembly_data() -> dict[str, Any]:
    return Assembly().to_dict()


def get_assembly(document: Any) -> Assembly:
    """The typed assembly of ``document``; ``ValueError`` (zh-TW) when it is a part document."""
    data = getattr(document, "assembly_data", None)
    if data is None:
        raise ValueError("目前的文件不是組合件")
    return Assembly.from_dict(data)


def set_assembly(document: Any, assembly: Assembly) -> None:
    document.assembly_data = assembly.to_dict()
