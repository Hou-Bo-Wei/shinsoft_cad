"""External references to the *faces* of other components: a sketch on another component's face, a plane offset from it.

The reference is a plane reference of the owner part, ``{"kind": "asm_face", ...}`` (read by
``core.reference_features.resolve_plane_ref``): the persistent selector of the face in the source part, which
component it is, and the plane frame of the face in the owner part's coordinates (``frame``) so the part rebuilds
without the assembly. Like the edge references of ``ext_refs`` it follows the source when the assembly changes, can be
locked and can be broken.

It sits in the ``face_ref`` of a ``sketch`` feature (a sketch on the face) or in the ``base`` of a ``ref_plane`` (a
plane offset from the face); :func:`update_faces` finds both.
"""

from __future__ import annotations

from typing import Any

import cadquery
import numpy as np

from shincad.assembly import nested
from shincad.assembly import poses as P
from shincad.assembly.library import library
from shincad.assembly.model import Assembly
from shincad.kernel import references as refs
from shincad.kernel.references import StaleReferenceError
from shincad.kernel.topology import list_faces

__all__ = [
    "KIND", "SLOTS", "FaceRefError", "add_face_feature", "frame_matches", "list_face_refs", "make_face_source", "refresh_face_source",
    "transform_frame",
]

KIND = "asm_face"
#: Feature type -> the parameter that holds the plane reference.
SLOTS = {"sketch": "face_ref", "ref_plane": "base"}
_TOL = 1e-6


class FaceRefError(ValueError):
    """A face reference that cannot be made or followed (zh-TW message)."""


def local_frame(shape: cadquery.Shape, index: int) -> dict:
    """Plane frame of planar face ``index`` (origin = the face centre, normal = outward) in the part's coordinates."""
    faces = list_faces(shape)
    if not 0 <= index < len(faces):
        raise FaceRefError(f"面編號 {index} 超出範圍 [0, {len(faces) - 1}]")
    if faces[index].surface_type != "plane":
        raise FaceRefError("只能參考平面（外部參考的面要有平面可以畫草圖或偏移）")
    try:
        base = refs.face_plane_frame(shape, index)
    except StaleReferenceError as exc:
        raise FaceRefError(str(exc)) from None
    center = faces[index].center
    return {"origin": [float(c) for c in center], "x_dir": [float(c) for c in base.x_dir], "y_dir": [float(c) for c in base.y_dir]}


def transform_frame(frame: dict, matrix: np.ndarray) -> dict:
    rot, move = matrix[:3, :3], matrix[:3, 3]
    return {
        "origin": [float(c) for c in rot @ np.asarray(frame["origin"], dtype=float) + move],
        "x_dir": [float(c) for c in rot @ np.asarray(frame["x_dir"], dtype=float)],
        "y_dir": [float(c) for c in rot @ np.asarray(frame["y_dir"], dtype=float)],
    }


def frame_matches(a: dict, b: dict) -> bool:
    return all(
        len(a[k]) == len(b[k]) and all(abs(x - y) <= _TOL for x, y in zip(a[k], b[k])) for k in ("origin", "x_dir", "y_dir")
    )


def _relative_pose(assembly: Assembly, owner_id: str, source_id: str) -> np.ndarray:
    owner = nested.world_pose(assembly, owner_id)
    other = nested.world_pose(assembly, source_id)
    if owner is None or other is None:
        raise FaceRefError("找不到零組件的位置")
    return P.inverse(owner) @ other


def make_face_source(assembly: Assembly, owner_id: str, source_id: str, index: int) -> dict:
    """The ``asm_face`` plane reference of face ``index`` of component ``source_id``, seen from component ``owner_id``."""
    if owner_id == source_id:
        raise FaceRefError("外部參考必須指向另一個零組件")
    record = nested.component_record(assembly, source_id)
    shape, error = library.load(record.part_path, record.config)
    if shape is None:
        raise FaceRefError(error or "來源零組件沒有實體")
    try:
        selector = refs.face_reference(shape, index)
    except Exception as exc:  # noqa: BLE001  (KernelError and friends: not a face we can name)
        raise FaceRefError(str(exc)) from None
    frame = transform_frame(local_frame(shape, index), _relative_pose(assembly, owner_id, source_id))
    return {
        "kind": KIND, "component": source_id, "component_name": record.name, "part": record.part_path,
        "config": record.config, "selector": selector, "frame": frame,
    }


def refresh_face_source(assembly: Assembly, owner_id: str, source: dict) -> dict | None:
    """``source`` with its frame recomputed from where the source component is now; ``None`` when it cannot be found."""
    try:
        record = nested.component_record(assembly, source["component"])
    except KeyError:
        return None
    if record.suppressed:
        return None
    shape, _ = library.load(record.part_path, record.config)
    if shape is None:
        return None
    try:
        index = refs.resolve_face_reference(shape, source["selector"])
        frame = transform_frame(local_frame(shape, index), _relative_pose(assembly, owner_id, source["component"]))
    except (FaceRefError, StaleReferenceError):
        return None
    return {**source, "frame": frame}


def list_face_refs(part: Any) -> list[tuple[Any, str, dict]]:
    """``(feature, parameter name, reference)`` of every ``asm_face`` plane reference in the features of ``part``."""
    found: list[tuple[Any, str, dict]] = []
    for feature in part.features:
        slot = SLOTS.get(feature.type)
        ref = feature.params.get(slot) if slot else None
        if isinstance(ref, dict) and ref.get("kind") == KIND:
            found.append((feature, slot, ref))
    return found


def add_face_feature(session: Any, part: Any, ref: dict, kind: str, offset: float = 0.0, flip: bool = False, name: str = "") -> dict:
    """Add to ``part`` (through ``session``, so it can be undone there) a sketch on the face ``ref`` (``kind="sketch"``)
    or a plane offset from it (``kind="offset_plane"``); ``{"feature_id", "name", "type"}``."""
    from shincad.sketch.model import Sketch
    from shincad.sketch.plane import SketchPlane

    if kind == "offset_plane":
        params: dict[str, Any] = {"mode": "offset", "base": ref, "offset": float(offset)}
        if flip:
            params["flip"] = True
        feature_type, label = "ref_plane", name or "偏移基準面"
    else:
        frame = ref["frame"]
        plane = SketchPlane(tuple(frame["origin"]), tuple(frame["x_dir"]), tuple(frame["y_dir"]))  # type: ignore[arg-type]
        params = {"sketch": Sketch(plane).to_dict(), "face_ref": ref}
        feature_type, label = "sketch", name or "面上的草圖"
    result = session.execute("feature_add", {"part_id": part.id, "type": feature_type, "name": label, "params": params})
    if not result.ok:
        raise FaceRefError(result.message)
    if result.data.get("state") not in (None, "ok"):
        raise FaceRefError(f"特徵建立失敗：{result.data}")
    return {"feature_id": result.data["feature_id"], "name": label, "type": feature_type}
