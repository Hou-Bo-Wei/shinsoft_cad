"""組合件特徵: 除料 and 孔 that exist only in the assembly (the part files are not changed).

An :class:`~shincad.assembly.model.AsmFeature` describes one tool solid: a profile (circle, rectangle or polygon) on a
plane, pushed ``depth`` mm (or through all) in the cut direction. The plane is a datum plane of the assembly (+ offset) or
a planar face of a component, so the tool follows that component. The tool is subtracted from every component listed in
``feature.components``: :func:`effective_shapes` gives the cut part shapes (in the parts' own coordinates, so they can
be moved by the component poses like the plain shapes) that the display, the interference check, the mass properties and
the drawings use. Mates keep working on the uncut part (their references point at the part's own faces).

No Qt.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import cadquery
import numpy as np

from shincad.assembly import nested
from shincad.assembly import poses as P
from shincad.assembly.library import library
from shincad.assembly.model import Assembly, AsmFeature

if TYPE_CHECKING:
    from shincad.core.document import Document

__all__ = [
    "FeatureFrame",
    "affected_components",
    "effective_shapes",
    "feature_error",
    "feature_frame",
    "feature_tool",
    "propagate_feature",
    "validate_params",
]

PROFILES = ("circle", "rectangle", "polygon")
_CUT_TOLERANCE = 1e-6
_CACHE: dict[tuple, tuple[Any, cadquery.Shape | None]] = {}


@dataclass
class FeatureFrame:
    """Where the profile of a feature sits in the world: ``origin`` on the plane, in-plane ``x_dir`` and ``cut_dir``
    (the direction the tool is pushed, a unit normal of the plane)."""

    origin: np.ndarray
    x_dir: np.ndarray
    cut_dir: np.ndarray


# ---------------------------------------------------------------------------
# parameters


def validate_params(params: dict[str, Any]) -> str | None:
    """A zh-TW error text when the feature parameters are unusable, else None."""
    plane = params.get("plane")
    if not isinstance(plane, dict):
        return "組合件特徵需要 plane（基準面名稱或零組件的平面）"
    if plane.get("component"):
        if not isinstance(plane.get("selector"), dict):
            return "零組件的平面需要 selector（面的參考）"
    elif plane.get("name") not in ("top", "front", "right"):
        return "plane 的 name 必須是 top、front 或 right"
    center = params.get("center")
    if not (isinstance(center, (list, tuple)) and len(center) == 3):
        return "center 必須是三個數字"
    profile = params.get("profile")
    if not isinstance(profile, dict) or profile.get("type") not in PROFILES:
        return f"profile 的 type 必須是 {'、'.join(PROFILES)}"
    kind = profile["type"]
    if kind == "circle" and not float(profile.get("diameter", 0)) > 0:
        return "圓形輪廓需要大於 0 的 diameter"
    if kind == "rectangle" and not (float(profile.get("width", 0)) > 0 and float(profile.get("height", 0)) > 0):
        return "矩形輪廓需要大於 0 的 width 與 height"
    if kind == "polygon":
        points = profile.get("points")
        if not isinstance(points, list) or len(points) < 3 or not all(isinstance(p, (list, tuple)) and len(p) == 2 for p in points):
            return "多邊形輪廓需要至少三個 [u, v] 點"
    depth = params.get("depth")
    if depth is not None and not float(depth) > 0:
        return "depth 必須大於 0（省略表示貫穿）"
    return None


# ---------------------------------------------------------------------------
# frames and tool solids


def _local_shape(assembly: Assembly, shapes: dict, component_id: str) -> cadquery.Shape | None:
    shape = shapes.get(component_id)
    if shape is not None:
        return shape
    try:
        record = nested.component_record(assembly, component_id)
    except KeyError:
        return None
    return library.load(record.part_path, record.config)[0]


def feature_frame(
    assembly: Assembly, feature: AsmFeature, shapes: dict, poses: dict[str, np.ndarray] | None = None
) -> FeatureFrame:
    """World frame of ``feature``; ``ValueError`` (zh-TW) when its plane cannot be found."""
    from shincad.kernel import references as refs
    from shincad.kernel.errors import KernelError

    params = feature.params
    poses = poses if poses is not None else nested.stored_poses(assembly)
    plane = params["plane"]
    center = np.array(params["center"], dtype=float)
    reverse = bool(params.get("reverse", False))
    owner = plane.get("component")
    if owner:
        pose = poses.get(owner)
        if pose is None:
            pose = nested.world_pose(assembly, owner)
        shape = _local_shape(assembly, shapes, owner)
        if pose is None or shape is None:
            raise ValueError("特徵所依附的零組件已不存在")
        try:
            frame = refs.face_plane_frame(shape, refs.resolve_face_reference(shape, plane["selector"]))
        except KernelError as exc:
            raise ValueError(str(exc)) from None
        origin, x_dir, normal = np.array(frame.origin), np.array(frame.x_dir), np.array(frame.normal)
        center = pose[:3, :3] @ center + pose[:3, 3]
        origin = pose[:3, :3] @ origin + pose[:3, 3]
        x_dir, normal = pose[:3, :3] @ x_dir, pose[:3, :3] @ normal
        cut_dir = -normal  # into the material: against the outward normal of the face
    else:
        frame = refs.standard_plane_frame(plane["name"])
        origin = np.array(frame.origin) + float(plane.get("offset", 0.0)) * np.array(frame.normal)
        x_dir, normal = np.array(frame.x_dir), np.array(frame.normal)
        cut_dir = normal
    if reverse:
        cut_dir = -cut_dir
    foot = center - float((center - origin) @ normal) * normal
    return FeatureFrame(foot, x_dir / np.linalg.norm(x_dir), cut_dir / np.linalg.norm(cut_dir))


def _workplane(frame: FeatureFrame) -> cadquery.Workplane:
    plane = cadquery.Plane(
        origin=tuple(float(v) for v in frame.origin), xDir=tuple(float(v) for v in frame.x_dir),
        normal=tuple(float(v) for v in frame.cut_dir),
    )
    return cadquery.Workplane(plane)


def _profile_points(profile: dict[str, Any]) -> list[tuple[float, float]]:
    if profile["type"] == "polygon":
        return [(float(u), float(v)) for u, v in profile["points"]]
    half_w, half_h = float(profile["width"]) / 2.0, float(profile["height"]) / 2.0
    angle = math.radians(float(profile.get("angle", 0.0)))
    c, s = math.cos(angle), math.sin(angle)
    corners = [(-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h)]
    return [(c * u - s * v, s * u + c * v) for u, v in corners]


def feature_tool(frame: FeatureFrame, params: dict[str, Any], reach: float) -> cadquery.Shape:
    """The tool solid in world coordinates (``reach``: how far a through-all cut goes, mm)."""
    profile = params["profile"]
    depth = params.get("depth")
    length = float(reach if depth is None else depth)
    both = bool(params.get("both", False))
    work = _workplane(frame)
    if profile["type"] == "circle":
        sketch = work.circle(float(profile["diameter"]) / 2.0)
    else:
        sketch = work.polyline(_profile_points(profile)).close()
    tool = sketch.extrude(length, both=both).val()
    return tool


def _union_reach(assembly: Assembly, shapes: dict, poses: dict[str, np.ndarray]) -> float:
    lo = np.full(3, np.inf)
    hi = np.full(3, -np.inf)
    for cid, shape in shapes.items():
        pose = poses.get(cid)
        if shape is None or pose is None:
            continue
        box = shape.BoundingBox()
        corners = np.array([[x, y, z] for x in (box.xmin, box.xmax) for y in (box.ymin, box.ymax) for z in (box.zmin, box.zmax)])
        world = corners @ pose[:3, :3].T + pose[:3, 3]
        lo, hi = np.minimum(lo, world.min(axis=0)), np.maximum(hi, world.max(axis=0))
    if not np.all(np.isfinite(lo)):
        return 1000.0
    return float(np.linalg.norm(hi - lo)) * 1.2 + 10.0


def _world_tool(assembly: Assembly, feature: AsmFeature, shapes: dict, poses: dict[str, np.ndarray]) -> cadquery.Shape:
    from shincad.assembly.problem import world_shape  # noqa: F401  (imported for the side of the cycle)

    frame = feature_frame(assembly, feature, shapes, poses)
    return feature_tool(frame, feature.params, _union_reach(assembly, shapes, poses))


# ---------------------------------------------------------------------------
# which components a feature cuts


def _is_cuttable(assembly: Assembly, component_id: str) -> bool:
    """A part (a top-level one or a part of a flexible subassembly); rigid subassemblies are not cut."""
    try:
        record = nested.component_record(assembly, component_id)
    except KeyError:
        return False
    return not nested.is_subassembly(record.part_path)


def affected_components(
    assembly: Assembly, feature: AsmFeature, shapes: dict, poses: dict[str, np.ndarray] | None = None,
) -> list[str]:
    """Ids of the parts whose solid the feature's tool passes through (found with the current poses)."""
    from shincad.assembly.problem import world_shape
    from shincad.kernel import booleans

    poses = poses if poses is not None else nested.stored_poses(assembly)
    tool = _world_tool(assembly, feature, shapes, poses)
    box = tool.BoundingBox()
    found: list[str] = []
    for cid, shape in shapes.items():
        pose = poses.get(cid)
        if shape is None or pose is None or not _is_cuttable(assembly, cid):
            continue
        placed = world_shape(shape, pose)
        other = placed.BoundingBox()
        if (
            other.xmax < box.xmin or box.xmax < other.xmin or other.ymax < box.ymin
            or box.ymax < other.ymin or other.zmax < box.zmin or box.zmax < other.zmin
        ):
            continue
        if float(booleans.common_volume(placed, tool).value) > _CUT_TOLERANCE:
            found.append(cid)
    return found


def feature_error(assembly: Assembly, feature: AsmFeature, shapes: dict | None = None) -> str | None:
    """Why ``feature`` cannot be built right now (zh-TW), or None."""
    problem = validate_params(feature.params)
    if problem is not None:
        return problem
    from shincad.assembly.problem import component_shapes

    shapes = shapes if shapes is not None else component_shapes(assembly)[0]
    try:
        feature_frame(assembly, feature, shapes)
    except ValueError as exc:
        return str(exc)
    except Exception as exc:  # noqa: BLE001
        return f"無法求得特徵的平面：{exc}"
    return None


# ---------------------------------------------------------------------------
# effective shapes


def _pose_key(pose: np.ndarray | None) -> tuple:
    return () if pose is None else tuple(np.round(pose, 7).ravel().tolist())


def effective_shapes(
    assembly: Assembly, shapes: dict[str, cadquery.Shape | None], poses: dict[str, np.ndarray] | None = None
) -> dict[str, cadquery.Shape | None]:
    """``shapes`` with the active assembly features cut out of the components they list (part coordinates).

    Components without a feature keep their shape object; a cut shape is cached, so an unchanged assembly returns the
    very same objects again (the display then does not tessellate anything).
    """
    active = [f for f in assembly.features if not f.suppressed]
    if not active:
        return dict(shapes)
    poses = poses if poses is not None else nested.stored_poses(assembly)
    out = dict(shapes)
    per_component: dict[str, list[AsmFeature]] = {}
    for feature in active:
        for cid in feature.components:
            if cid not in feature.propagated and shapes.get(cid) is not None and poses.get(cid) is not None:
                per_component.setdefault(cid, []).append(feature)
    tools: dict[str, cadquery.Shape | None] = {}
    for cid, features in per_component.items():
        base = shapes[cid]
        parts = []
        for feature in features:
            plane_owner = feature.params.get("plane", {}).get("component")
            parts.append((feature.id, json.dumps(feature.params, sort_keys=True), _pose_key(poses.get(plane_owner)) if plane_owner else ()))
        key = (cid, id(base), tuple(parts), _pose_key(poses[cid]))
        cached = _CACHE.get(key)
        if cached is not None and cached[0] is base:
            out[cid] = cached[1] if cached[1] is not None else base
            continue
        result: cadquery.Shape = base
        for feature in features:
            if feature.id not in tools:
                try:
                    tools[feature.id] = _world_tool(assembly, feature, shapes, poses)
                except Exception:  # noqa: BLE001  (a feature that cannot be built just does not cut)
                    tools[feature.id] = None
            tool = tools[feature.id]
            if tool is None:
                continue
            result = _cut_one(result, tool, poses[cid])
        if len(_CACHE) > 300:
            _CACHE.clear()
        _CACHE[key] = (base, None if result is base else result)
        out[cid] = result
    return out


def _cut_one(local: cadquery.Shape, tool_world: cadquery.Shape, pose: np.ndarray) -> cadquery.Shape:
    """``local`` (part coordinates) minus the world tool placed through the component's ``pose``."""
    from shincad.assembly.problem import world_shape
    from shincad.kernel import booleans

    tool = world_shape(tool_world, P.inverse(pose))
    if float(booleans.common_volume(local, tool).value) <= _CUT_TOLERANCE:
        return local
    try:
        return booleans.cut(local, tool)
    except Exception:  # noqa: BLE001  (an empty or invalid result: keep the part as it is)
        return local


# ---------------------------------------------------------------------------
# 傳播到零件


def propagate_feature(document: "Document", assembly: Assembly, feature: AsmFeature, component_id: str) -> str | None:
    """Write the cut into the part file of ``component_id`` as a sketch + extruded cut; an error text or None."""
    from pathlib import Path

    from shincad.assembly.problem import component_shapes
    from shincad.core.document import Document as PartDocument
    from shincad.core.features import Feature
    from shincad.core.fileio import load_document, save_document
    from shincad.kernel import references as refs
    from shincad.sketch.model import Sketch
    from shincad.sketch.plane import SketchPlane

    try:
        record = nested.component_record(assembly, component_id)
    except KeyError:
        return f"找不到零組件 {component_id}"
    if nested.is_subassembly(record.part_path):
        return "子組合件不能傳播特徵"
    shapes, _ = component_shapes(assembly)
    poses = nested.stored_poses(assembly)
    pose = poses.get(component_id)
    if pose is None:
        return f"找不到零組件 {component_id} 的位置"
    frame = feature_frame(assembly, feature, shapes, poses)
    inverse = P.inverse(pose)
    origin = inverse[:3, :3] @ frame.origin + inverse[:3, 3]
    x_dir = inverse[:3, :3] @ frame.x_dir
    cut_dir = inverse[:3, :3] @ frame.cut_dir
    y_dir = np.cross(cut_dir, x_dir)
    path = Path(record.part_path)
    try:
        part_doc: PartDocument = load_document(path)
    except Exception as exc:  # noqa: BLE001
        return f"無法讀取零件檔 '{path.name}'：{exc}"
    if not part_doc.parts:
        return f"零件檔 '{path.name}' 沒有零件"
    part = part_doc.parts[0]
    sketch = Sketch(SketchPlane.from_dict({
        "origin": [float(v) for v in origin], "x_dir": [float(v) for v in x_dir], "y_dir": [float(v) for v in y_dir],
    }))
    profile = feature.params["profile"]
    if profile["type"] == "circle":
        sketch.add_circle_xy(0.0, 0.0, float(profile["diameter"]) / 2.0)
    else:
        points = [sketch.add_point(u, v) for u, v in _profile_points(profile)]
        for i in range(len(points)):
            sketch.add_line(points[i], points[(i + 1) % len(points)])
    sketch_id = part_doc.new_id("f")
    part.insert_feature(Feature(id=sketch_id, type="sketch", name=f"{feature.name} 草圖", params={"sketch": sketch.to_dict()}))
    depth = feature.params.get("depth")
    params: dict[str, Any] = {"sketch": sketch_id, "mode": "cut"}
    if depth is None:
        params["end"] = "through_all_both" if feature.params.get("both") else "through_all"
    else:
        params["end"] = "symmetric" if feature.params.get("both") else "blind"
        params["depth"] = float(depth) * (2.0 if feature.params.get("both") else 1.0)
    part.insert_feature(Feature(id=part_doc.new_id("f"), type="extrude", name=feature.name, params=params))
    part_doc.rebuild_all()
    bad = [(f.name, s.message) for f in part.features if (s := part.statuses[f.id]).state == "error"]
    if bad:
        return f"傳播到零件失敗：{bad[0][1]}"
    save_document(part_doc, path)
    library.invalidate(path)
    return None
